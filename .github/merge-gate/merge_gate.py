#!/usr/bin/env python3
"""에이전트 PR 게이트 병합 판정기 (v3: 자율 우선).

결정: decisions/2026-12-08-automation-v3-autonomy-first.md (v2·v2.1의 게이트 조건을 대체).

v3 원칙: 기본은 병합이다. 막는 것은 실제로 바뀐 내용뿐이다.
- 보호 경로(`.github/**` + 설정 `protected_paths`)를 건드림 → 소유자 병합
- 보호 절(설정 `protected_sections`, 마크다운 제목 단위)을 바꿈 → 소유자 병합
- `hold` 라벨 → 소유자의 거부권. 라벨을 떼면 다시 판정
- 필수 리뷰어(Codex)가 현재 head에 미해결 지적을 남김 → 고칠 때까지 차단.
  리뷰가 오지 않거나 실패한 채 `review_timeout_hours`가 지나면 리뷰 없이 통과(설정이 없으면 기다림)
- 초안·포크·허용되지 않은 작성자·head 불일치
PR 본문 표지(plan-unit 등)와 계획의 파일 목록은 진척 기록용이며 병합을 막지 않는다.

원본은 HQ `scripts/merge_gate.py`, 제품 저장소에는 `.github/merge-gate/merge_gate.py`로 복사해
`merge-gate` 워크플로(룰셋 필수 검사)가 실행한다.

표준 라이브러리만 쓴다. 네트워크에 접근하지 않는다. PR 쪽 코드를 실행하지 않는다
(git으로 diff와 파일 내용만 읽는다). 설정은 PR 쪽이 아니라 기준 브랜치(base)에서 읽는다.
GitHub 사실(PR·라벨·리뷰·PR 코멘트·head 최초 판정 시각)은 워크플로가 조회해 --facts JSON으로 넘긴다.
CI 통과와 리뷰 스레드 해결은 이 스크립트가 아니라 저장소 룰셋(필수 검사·대화 해결)이 강제한다.

종료 코드: 0 = 통과(자동 병합), 1 = 차단, 2 = 입력·실행 오류. 표준 출력: 판정 JSON.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone

CONFIG_PATH = ".github/merge-gate.json"
# 설정으로 뺄 수 없는 보호 경로: 게이트·워크플로 자체 (게이트가 스스로를 고치지 못하게)
ALWAYS_PROTECTED = [".github/**"]
HOLD_LABEL = "hold"
CODEX_STATE_RE = re.compile(r"codex-review-state:v1\s+(\{.*?\})\s*-->", re.DOTALL)


class InputError(Exception):
    """판정에 필요한 입력이 없거나 형식이 틀림."""


def git(repo_dir: str, *args: str) -> str:
    proc = subprocess.run(["git", "-C", repo_dir, *args], capture_output=True, text=True,
                          encoding="utf-8", check=False)
    if proc.returncode != 0:
        raise InputError(f"git {' '.join(args)} 실패: {proc.stderr.strip()}")
    return proc.stdout


def git_show(repo_dir: str, ref: str, path: str) -> str | None:
    proc = subprocess.run(["git", "-C", repo_dir, "show", f"{ref}:{path}"], capture_output=True,
                          text=True, encoding="utf-8", check=False)
    return proc.stdout if proc.returncode == 0 else None


def changed_files(repo_dir: str, old: str, new: str) -> list[str]:
    # -z: 특수 문자·비ASCII 경로를 따옴표로 감싸지 않은 원래 경로로 받는다.
    # --no-renames: 보호 경로 밖으로 옮긴 파일도 원래 경로(삭제)로 잡힌다.
    return [p for p in git(repo_dir, "diff", "--name-only", "--no-renames", "-z",
                           old, new).split("\0") if p]


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """`**`는 `/`를 포함한 모든 문자, `*`·`?`는 `/`를 넘지 않는다. 디렉터리 `x/**`는 x 아래 전부."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def matches_any(path: str, patterns: list[str]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)


def markdown_section(text: str, title: str) -> str | None:
    """`## title`(또는 `# title`)부터 같은 수준 이상의 다음 제목 전까지. 없으면 None."""
    lines = text.splitlines()
    start = None
    level = 0
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,2})\s+(.*?)\s*#*\s*$", line)
        if start is None:
            if m and m.group(2) == title:
                start, level = i, len(m.group(1))
        elif m and len(m.group(1)) <= level:
            return "\n".join(lines[start:i])
    return "\n".join(lines[start:]) if start is not None else None


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


class Verdict:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def add(self, cid: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"id": cid, "ok": ok, "detail": detail})
        return ok

    @property
    def passed(self) -> bool:
        return all(c["ok"] for c in self.checks)


def codex_states(items: list, reviewer: str, time_key: str, v: Verdict) -> list[tuple[str, dict]]:
    """reviewer가 쓴 본문에서 codex-review-state 표지를 모두 꺼낸다. 해석 실패는 차단으로 기록."""
    out = []
    for item in items:
        if not isinstance(item, dict) or item.get("user") != reviewer:
            continue
        for raw in CODEX_STATE_RE.findall(item.get("body") or ""):
            try:
                state = json.loads(raw).get("code_review") or {}
            except (json.JSONDecodeError, AttributeError):
                v.add("review", False, f"{reviewer} 리뷰 상태 표지 해석 실패")
                continue
            out.append((str(item.get(time_key) or ""), state))
    return out


def check_reviews(facts: dict, head_sha: str, config: dict, now: datetime, v: Verdict) -> None:
    """필수 리뷰어마다 현재 head 기준 가장 최근 상태 표지를 본다.

    - 완료 + 미해결 지적 없음 → 통과
    - 완료 + 미해결 지적 있음 → 차단 (대기 시간과 무관)
    - 표지 없음·완료 아님(실패·진행 중) → `review_timeout_hours`가 지났으면 통과, 아니면 차단.
      대기 시간 기준은 이 head에 대한 첫 merge-gate 판정 시각(서버 시각, facts.pr.head_first_seen_at)이다.
    """
    reviews = facts.get("reviews")
    comments = facts.get("issue_comments")
    if not isinstance(reviews, list):
        raise InputError("facts.reviews가 목록이 아님")
    if not isinstance(comments, list):
        raise InputError("facts.issue_comments가 목록이 아님 (빈 목록 []이라도 넘길 것)")
    timeout = config.get("review_timeout_hours")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                                or timeout < 0):
        raise InputError("review_timeout_hours는 0 이상의 숫자여야 함")
    seen = parse_time((facts.get("pr") or {}).get("head_first_seen_at"))
    waited = (now - seen).total_seconds() / 3600 if seen else None
    timed_out = timeout is not None and waited is not None and waited >= timeout

    for reviewer in config.get("required_reviewers") or []:
        states = (codex_states(reviews, reviewer, "submitted_at", v)
                  + codex_states(comments, reviewer, "updated_at", v))
        current = [(ts, st) for ts, st in states if st.get("commit_sha") == head_sha]
        if current:
            ts, st = max(current, key=lambda x: x[0])
            if st.get("status") == "completed":
                ok = st.get("has_unresolved_findings") is False
                v.add("review", ok, f"{reviewer}: {ts} unresolved={st.get('has_unresolved_findings')}")
                continue
            summary = f"{reviewer}: 현재 커밋 리뷰 status={st.get('status')}"
        else:
            summary = f"{reviewer}: 현재 커밋({head_sha[:7]}) 리뷰 없음 (표지 {len(states)}개)"
        wait_txt = "대기 시작 시각 모름" if waited is None else f"{waited:.1f}시간 대기"
        if timed_out:
            v.add("review", True, f"{summary}, {wait_txt} ≥ {timeout}시간 → 리뷰 없이 통과")
        else:
            v.add("review", False, f"{summary}, {wait_txt} (기준 {timeout}시간)")


def judge(repo_dir: str, base: str, head: str, facts: dict) -> Verdict:
    v = Verdict()
    pr = facts.get("pr")
    if not isinstance(pr, dict):
        raise InputError("facts.pr가 없음")
    labels = pr.get("labels")
    if not isinstance(labels, list):
        raise InputError("facts.pr.labels가 목록이 아님 (빈 목록 []이라도 넘길 것)")

    config_text = git_show(repo_dir, base, CONFIG_PATH)
    if config_text is None:
        raise InputError(f"기준 브랜치에 {CONFIG_PATH} 없음")
    try:
        config = json.loads(config_text)
    except json.JSONDecodeError as e:
        raise InputError(f"{CONFIG_PATH} JSON 오류: {e}") from e

    now = parse_time(facts.get("now")) or datetime.now(timezone.utc)
    head_sha = git(repo_dir, "rev-parse", head).strip()
    v.add("head_sha", pr.get("head_sha") == head_sha,
          f"facts={pr.get('head_sha')} local={head_sha}")
    v.add("draft", pr.get("draft") is False, "초안 PR은 병합하지 않음")
    v.add("same_repository", bool(facts.get("repository"))
          and pr.get("head_repo") == facts.get("repository"),
          f"head={pr.get('head_repo')} base={facts.get('repository')}")
    authors = config.get("allowed_authors") or []
    v.add("author", pr.get("author") in authors, f"author={pr.get('author')}")
    v.add("hold", HOLD_LABEL not in labels, f"`{HOLD_LABEL}` 라벨 = 소유자 거부권" if HOLD_LABEL in labels
          else "hold 라벨 없음")

    merge_base = git(repo_dir, "merge-base", base, head).strip()
    changed = changed_files(repo_dir, merge_base, head)
    v.add("non_empty", bool(changed), f"변경 파일 {len(changed)}개")
    protected = list(ALWAYS_PROTECTED) + list(config.get("protected_paths") or [])
    hit = [p for p in changed if matches_any(p, protected)]
    v.add("protected_paths", not hit, ", ".join(hit) or "없음")

    sections = config.get("protected_sections") or {}
    for path, titles in sections.items():
        if path not in changed:
            continue
        before = git_show(repo_dir, merge_base, path) or ""
        after = git_show(repo_dir, head, path) or ""
        for title in titles:
            same = markdown_section(before, title) == markdown_section(after, title)
            v.add("protected_section", same, f"{path} § {title}")

    check_reviews(facts, head_sha, config, now, v)
    return v


OWNER_REASONS = {"protected_paths", "protected_section", "hold"}


def run(argv: list[str]) -> tuple[int, dict]:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo-dir", default=".")
    ap.add_argument("--base", required=True, help="기준 브랜치 ref (예: origin/main)")
    ap.add_argument("--head", required=True, help="PR head ref 또는 SHA")
    ap.add_argument("--facts", required=True, help="GitHub 사실 JSON 파일")
    args = ap.parse_args(argv)
    try:
        with open(args.facts, encoding="utf-8") as f:
            facts = json.load(f)
        if not isinstance(facts, dict):
            raise InputError("facts가 객체가 아님")
        v = judge(args.repo_dir, args.base, args.head, facts)
    except (InputError, OSError, json.JSONDecodeError) as e:
        return 2, {"decision": "error", "error": str(e)}
    failed = [c for c in v.checks if not c["ok"]]
    if v.passed:
        decision = "merge"
    elif any(c["id"] in OWNER_REASONS for c in failed):
        decision = "owner"  # 소유자 병합 또는 hold 해제가 필요
    else:
        decision = "wait"  # 리뷰·수정·시간이 지나면 풀리는 차단
    return (0 if v.passed else 1), {"decision": decision, "failed": failed, "checks": v.checks}


def main() -> int:
    code, out = run(sys.argv[1:])
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
