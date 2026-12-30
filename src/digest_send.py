"""정리 메일을 만들어 보낸다. **기본은 보내지 않고 파일만 만든다.**

    python -m src.digest_send --out digest.html      # .github/workflows/digest.yml 이 부른다

보내는 조건(모두 맞아야 한다):
- 오늘이 보내는 날이다(src/digest_days.py).
- 저장소 변수 DIGEST_AUDIENCE 가 `owner` 이고 Secret DIGEST_TO 가 있다. 지금은 이 값만 받는다.
  비어 있으면 파일만 만들고, 다른 값이면 아무것도 하지 않고 실패한다.
- 목록을 받은 소스가 8곳 이상이다.
- 그날의 발송 표시(태그 `digest-owner/<날짜>`)를 이번 실행이 새로 만들었다.

발송 표시는 보내기 **직전**에 만든다. 이미 있거나 만들었는지 확인하지 못하면 보내지 않는다. 아무도
받지 않은 것이 확실할 때만 지워서 같은 날 다시 시도하게 하고, 일부만 받았거나 알 수 없으면 남긴다
(두 번 가는 것보다 낫다). 같은 날 다시 보내려면 사람이 태그를 지운다.

state/ 가 아니라 태그에 남기는 까닭: main 에 push 하면 그 사이 운영 수집의 저장이 실패하고 같은
알림이 다시 나갈 수 있다(scripts/push_state.py). `git push` 가 아니라 REST 로 만드는 까닭: 같은
커밋을 가리키는 태그를 두 번 push 하면 두 번째도 성공으로 끝나 잠금이 되지 않는다.

구독 서버를 부르지 않는다. 받는 사람 일부만 넘기면 나머지 구독자가 비활성이 되기 때문이다.
로그와 예외에 주소를 남기지 않는다(저장소와 실행 로그가 공개다).
"""
from __future__ import annotations

import argparse
import logging
import os
import re
from dataclasses import replace
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

import requests

from .config import EmailConfig, load_config
from .digest import Mail, make, write
from .digest_days import KST, is_send_day
from .notifier import DeliveryError, deliver, missing_email_settings, verify_smtp_login

log = logging.getLogger(__name__)

OWNER = "owner"
TAG_PREFIX = {OWNER: "digest-owner"}
_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+")
_TIMEOUT_SEC = 20


class NotSent(RuntimeError):
    """보내지 않았다. 문구에 주소를 넣지 않는다."""


# --- 발송 표시 -----------------------------------------------------------------

class SendMark:
    """GitHub 태그 하나로 두는 '그날 보냈음' 표시. 만들기는 원자적이고 이미 있으면 실패한다."""

    def __init__(self, name: str, *, repository: str, sha: str, token: str, api: str = "https://api.github.com"):
        if not (repository and sha and token):
            raise NotSent("발송 표시를 만들 GitHub 설정이 없습니다(GITHUB_REPOSITORY, GITHUB_SHA, GITHUB_TOKEN)")
        self.name, self.sha = name, sha
        self._git = f"{api}/repos/{repository}/git"
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}

    def _call(self, method: str, path: str, **kwargs) -> int:
        try:
            return requests.request(method, f"{self._git}{path}", headers=self._headers, timeout=_TIMEOUT_SEC, **kwargs).status_code
        except requests.RequestException as e:
            raise NotSent(f"발송 표시 {self.name} 을 확인하지 못함({type(e).__name__})") from None

    def exists(self) -> bool:
        status = self._call("GET", f"/ref/tags/{self.name}")
        if status in (200, 404):
            return status == 200
        raise NotSent(f"발송 표시 {self.name} 을 확인하지 못함(HTTP {status})")

    def claim(self) -> bool:
        """이번 실행이 새로 만들었으면 True, 이미 있으면 False. 그 밖에는 NotSent."""
        status = self._call("POST", "/refs", json={"ref": f"refs/tags/{self.name}", "sha": self.sha})
        if status == 201:
            return True
        if status == 422 and self.exists():
            return False
        raise NotSent(f"발송 표시 {self.name} 을 만들지 못함(HTTP {status})")

    def release(self) -> None:
        try:
            status = self._call("DELETE", f"/refs/tags/{self.name}")
        except NotSent:
            status = 0
        if status != 204:
            log.error("발송 표시 %s 을 지우지 못했습니다. 오늘 다시 보내려면 손으로 지우세요", self.name)


# --- 보내기 -------------------------------------------------------------------

def audience() -> str:
    """누구에게 보내나. 비어 있으면 '' (파일만). 모르는 값은 오타일 수 있어 멈춘다."""
    value = os.environ.get("DIGEST_AUDIENCE", "").strip()
    if value and value not in TAG_PREFIX:
        raise NotSent("DIGEST_AUDIENCE 는 비워 두거나 owner 여야 합니다")
    return value


def owner_address(email: EmailConfig) -> EmailConfig:
    """DIGEST_TO 한 사람에게만 가는 설정. MAIL_TO 는 보지 않는다."""
    addresses = _ADDRESS.findall(os.environ.get("DIGEST_TO", ""))
    if len(addresses) != 1:
        raise NotSent(f"DIGEST_TO 에는 주소가 하나 있어야 합니다(지금 {len(addresses)}개)")
    return replace(email, recipients=addresses)


def message(email: EmailConfig, mail: Mail) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = mail.subject
    msg["From"] = msg["To"] = formataddr((email.from_name, email.mail_from))   # 받는 사람은 봉투로만 전달한다
    msg.set_content(mail.text)
    msg.add_alternative(mail.html, subtype="html")
    return msg


def send_once(email: EmailConfig, mail: Mail, mark: SendMark) -> bool:
    """표시를 만들고 한 번 보낸다. 이미 표시가 있으면 False."""
    if missing := missing_email_settings(email):
        raise NotSent("메일 설정 누락: " + ", ".join(missing))
    msg = message(email, mail)
    try:
        verify_smtp_login(email)      # 연결·로그인 실패는 표시를 만들기 전에 드러나야 다시 시도할 수 있다
    except Exception as e:  # noqa: BLE001 — 예외 문구에 주소가 있을 수 있어 종류만 남긴다
        raise NotSent(f"SMTP 로그인 확인 실패({type(e).__name__})") from None
    if not mark.claim():
        return False
    try:
        deliver(email, msg)
    except DeliveryError as e:
        if e.nobody:
            mark.release()
            raise NotSent(f"아무도 받지 않음: {e}") from None
        raise NotSent(f"누가 받았는지 확실하지 않아 표시를 남기고 다시 보내지 않습니다: {e}") from None
    except Exception as e:  # noqa: BLE001
        raise NotSent(f"누가 받았는지 확실하지 않아 표시를 남기고 다시 보내지 않습니다({type(e).__name__})") from None
    return True


def run(out: Path, today: date, config: str, posts: Path | None = None, ledger_dir: Path | None = None) -> int:
    if not is_send_day(today):
        print(f"{today}은 보내는 날이 아닙니다.")
        return 0
    who = audience()
    cfg = load_config(config)
    mark = email = None
    if who:
        email = owner_address(cfg.email)
        mark = SendMark(f"{TAG_PREFIX[who]}/{today}", repository=os.environ.get("GITHUB_REPOSITORY", ""),
                        sha=os.environ.get("GITHUB_SHA", ""), token=os.environ.get("GITHUB_TOKEN", ""))
        if mark.exists():             # 목록을 읽기 전에 본다
            print(f"발송 표시가 있어 다시 보내지 않습니다({mark.name}).")
            return 0
    mail = make(cfg, today, ledger_dir=ledger_dir, posts=posts)
    write(mail, out)
    if not mail.digest.complete_enough:
        return 1
    if mark is None or email is None:
        print("DIGEST_AUDIENCE 가 비어 있어 파일만 만들었습니다. 보낸 메일은 없습니다.")
        return 0
    print(f"보냈습니다({mark.name})." if send_once(email, mail, mark) else f"다른 실행이 먼저 표시를 만들어 보내지 않았습니다({mark.name}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="정리 메일을 만들고, 켜져 있을 때만 보낸다")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--config", default="config.yaml")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        return run(args.out, datetime.now(KST).date(), args.config)
    except NotSent as e:
        print(f"::error title=정리 메일을 보내지 않음::{e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
