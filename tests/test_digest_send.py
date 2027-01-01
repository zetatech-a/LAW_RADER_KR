"""정리 메일 보내기 (계획 all-sector-digest-mail U4·U5). SMTP 와 GitHub 는 모두 가짜다."""
import logging
import smtplib
import ssl
from datetime import date
from types import SimpleNamespace

import pytest
import requests

from src import digest_send, notifier
from src.config import EmailConfig
from src.digest import Digest, Mail
from src.digest_days import last_week
from src.digest_send import NotSent, SendMark
from src.subscription import RecipientGroup, SubscriptionError

MONDAY = date(2027, 1, 11)
TAG = "digest-owner/2027-01-11"
ME = "owner@example.com"
CONFIG = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "config.yaml")


class GitHub:
    """태그만 기억하는 가짜 GitHub. fail 에 넣은 메서드는 그 상태나 예외로 답한다."""

    def __init__(self, tags=()):
        self.tags, self.calls, self.fail = set(tags), [], {}

    def __call__(self, method, url, headers=None, timeout=None, json=None):
        self.calls.append(method)
        assert timeout and headers["Authorization"] == "Bearer gh-token"
        if method in self.fail:
            if isinstance(self.fail[method], Exception):
                raise self.fail[method]
            return SimpleNamespace(status_code=self.fail[method])
        if method == "POST":
            name = json["ref"].removeprefix("refs/tags/")
            assert json["sha"] == "abc123"
            status = 422 if name in self.tags else 201
            self.tags.add(name)
        else:
            name = url.split("/tags/")[1]
            status = (200 if method == "GET" else 204) if name in self.tags else 404
            if method == "DELETE":
                self.tags.discard(name)
        return SimpleNamespace(status_code=status)


class SMTP:
    """보낸 메일과 순서를 남기는 가짜 서버. error 는 그 단계에서 던질 예외다."""

    sent, steps, error, refused = [], [], {}, {}

    def __init__(self, host, port, timeout=None):
        self._step("connect")

    def _step(self, name):
        SMTP.steps.append(name)
        if name in SMTP.error:
            raise SMTP.error[name]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def starttls(self, context=None):
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        self._step("starttls")

    def login(self, user, password):
        self._step("login")

    def send_message(self, msg, to_addrs=None):
        self._step("send")
        SMTP.sent.append((msg, list(to_addrs)))
        return SMTP.refused


@pytest.fixture(autouse=True)
def world(monkeypatch):
    """보낼 준비가 모두 된 상태. 시험마다 하나씩 망가뜨린다."""
    SMTP.sent, SMTP.steps, SMTP.error, SMTP.refused = [], [], {}, {}
    hub = GitHub()
    monkeypatch.setattr(smtplib, "SMTP", SMTP)
    monkeypatch.setattr(requests, "request", hub)
    monkeypatch.setattr(digest_send, "make", lambda cfg, today, **_: made(today))
    for name, value in {"DIGEST_AUDIENCE": "owner", "DIGEST_TO": ME, "GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": "abc123",
                        "GITHUB_TOKEN": "gh-token", "SMTP_USER": "sender@example.com", "SMTP_PASSWORD": "pw",
                        "SMTP_HOST": "smtp.example.com", "SMTP_PORT": "587", "MAIL_TO": "a@example.com, b@example.com"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("MAIL_FROM", raising=False)
    return hub


def made(today, received=11):
    return Mail("[LAW RADER] 지난주 정리", "<p>본문</p>", "본문", Digest(today, last_week(today), received=received, sources=11))


def run(tmp_path, today=MONDAY):
    return digest_send.run(tmp_path / "digest.html", today, CONFIG)


# --- 보내지 않는 경우 -----------------------------------------------------------

def test_with_no_audience_only_the_file_is_made(tmp_path, monkeypatch, world, capsys):
    monkeypatch.delenv("DIGEST_AUDIENCE")
    assert run(tmp_path) == 0
    assert (tmp_path / "digest.html").exists() and "보낸 메일은 없습니다" in capsys.readouterr().out
    assert SMTP.steps == [] and world.calls == []


@pytest.mark.parametrize("value", ["ALL", "All", "Owner", "true", "owner,all", "everyone"])
def test_any_other_audience_stops_before_anything_is_read(tmp_path, monkeypatch, world, value):
    monkeypatch.setenv("DIGEST_AUDIENCE", value)
    monkeypatch.setattr(digest_send, "make", lambda *_a, **_k: pytest.fail("목록을 읽었다"))
    with pytest.raises(NotSent):
        run(tmp_path)
    assert SMTP.steps == [] and world.calls == []


@pytest.mark.parametrize("to", ["", "주소 아님", "a@example.com, b@example.com"])
def test_the_owner_address_must_be_exactly_one(tmp_path, monkeypatch, to):
    monkeypatch.setenv("DIGEST_TO", to)
    with pytest.raises(NotSent) as stop:
        run(tmp_path)
    assert SMTP.steps == [] and "example.com" not in str(stop.value)


def test_another_day_does_nothing(tmp_path, world):
    assert run(tmp_path, date(2027, 1, 12)) == 0
    assert not (tmp_path / "digest.html").exists() and SMTP.steps == [] and world.calls == []


def test_too_few_sources_make_the_file_but_send_nothing(tmp_path, monkeypatch, world):
    monkeypatch.setattr(digest_send, "make", lambda cfg, today, **_: made(today, received=7))
    assert run(tmp_path) == 1
    assert (tmp_path / "digest.html").exists() and SMTP.steps == [] and world.tags == set()


def test_a_day_with_a_mark_stops_before_the_lists_are_read(tmp_path, monkeypatch, world):
    world.tags.add(TAG)
    monkeypatch.setattr(digest_send, "make", lambda *_a, **_k: pytest.fail("목록을 읽었다"))
    assert run(tmp_path) == 0 and SMTP.steps == []


# --- 보내는 경우 ---------------------------------------------------------------

def test_one_mail_goes_to_the_owner_only_and_leaves_a_mark(tmp_path, world):
    assert run(tmp_path) == 0
    (msg, to), = SMTP.sent
    assert to == [ME] and world.tags == {TAG}
    assert ME not in msg.as_string() and "a@example.com" not in msg.as_string()      # 봉투에만 있다
    assert [p.get_content_type() for p in msg.walk()] == ["multipart/alternative", "text/plain", "text/html"]
    assert run(tmp_path) == 0 and len(SMTP.sent) == 1


def test_two_runs_at_once_send_one_mail(tmp_path, monkeypatch, world):
    """둘 다 목록을 읽은 뒤 표시를 만들려고 해도 하나만 만든다(같은 커밋이어도)."""
    real, inner = digest_send.verify_smtp_login, []

    def other_run_first(cfg):
        real(cfg)
        if not inner:
            inner.append(1)
            assert run(tmp_path) == 0

    monkeypatch.setattr(digest_send, "verify_smtp_login", other_run_first)
    assert run(tmp_path) == 0
    assert len(SMTP.sent) == 1 and world.calls.count("POST") == 2


@pytest.mark.parametrize("fail", [
    {"GET": 500}, {"GET": requests.ConnectionError()}, {"POST": 403}, {"POST": 500}, {"POST": requests.Timeout()}, {"POST": 422},
])
def test_without_a_sure_mark_nothing_is_sent(tmp_path, world, fail):
    world.fail = fail
    with pytest.raises(NotSent):
        run(tmp_path)
    assert SMTP.sent == []


def test_a_failed_login_leaves_no_mark_so_the_next_run_can_try(tmp_path, world):
    SMTP.error = {"login": smtplib.SMTPAuthenticationError(535, b"owner@example.com")}
    with pytest.raises(NotSent) as stop:
        run(tmp_path)
    assert world.tags == set() and ME not in str(stop.value)
    SMTP.error = {}
    assert run(tmp_path) == 0 and len(SMTP.sent) == 1


@pytest.mark.parametrize("error", [
    smtplib.SMTPRecipientsRefused({ME: (550, b"no")}), smtplib.SMTPSenderRefused(550, b"no", "sender@example.com"),
    smtplib.SMTPDataError(554, b"no"),
])
def test_when_surely_nobody_got_it_the_mark_is_taken_back(tmp_path, world, error):
    SMTP.error = {"send": error}
    with pytest.raises(NotSent) as stop:
        run(tmp_path)
    assert world.tags == set() and "아무도 받지 않음" in str(stop.value)
    assert "example.com" not in str(stop.value)


@pytest.mark.parametrize("error", [
    smtplib.SMTPServerDisconnected("closed"), TimeoutError("timed out"), smtplib.SMTPResponseException(421, b"bye"),
])
def test_when_it_is_not_sure_the_mark_stays_and_no_second_mail_goes(tmp_path, world, error):
    SMTP.error = {"send": error}
    with pytest.raises(NotSent, match="확실하지 않아"):
        run(tmp_path)
    SMTP.error = {}
    assert world.tags == {TAG} and run(tmp_path) == 0 and SMTP.sent == []


def test_a_mail_that_some_refused_is_not_sent_again(world):
    email = EmailConfig(["a@example.com", "b@example.com"], "LAW RADER", "[L]", 1, "h", 587, "u", "p", "s@example.com")
    SMTP.refused = {"b@example.com": (550, b"no")}
    mark = SendMark("digest-owner/x", repository="o/r", sha="abc123", token="gh-token")
    with pytest.raises(NotSent, match="확실하지 않아") as stop:
        digest_send.send_once(email, made(MONDAY), mark)
    assert world.tags == {"digest-owner/x"} and "example.com" not in str(stop.value)


def test_the_mark_that_cannot_be_taken_back_is_told(tmp_path, world, caplog):
    SMTP.error, world.fail = {"send": smtplib.SMTPDataError(554, b"no")}, {"DELETE": 500}
    with pytest.raises(NotSent):
        run(tmp_path)
    assert "손으로 지우세요" in caplog.text


def test_the_command_fails_loudly_without_addresses(tmp_path, monkeypatch, capsys, caplog):
    monkeypatch.setattr(digest_send, "is_send_day", lambda _day: True)
    SMTP.error = {"send": smtplib.SMTPServerDisconnected(f"lost {ME}")}
    with caplog.at_level(logging.DEBUG):
        assert digest_send.main(["--out", str(tmp_path / "d.html"), "--config", CONFIG]) == 1
    shown = "".join(capsys.readouterr()) + caplog.text
    assert "::error title=정리 메일을 보내지 않음::" in shown and "@" not in shown


def test_subscribers_are_never_asked_when_only_the_owner_gets_it(tmp_path, monkeypatch):
    monkeypatch.setattr(digest_send, "resolve_recipient_groups", lambda *_: pytest.fail("구독 서버를 불렀다"))
    assert run(tmp_path) == 0 and SMTP.sent[0][1] == [ME]


def test_nothing_is_pushed():
    source = (__import__("pathlib").Path(digest_send.__file__)).read_text(encoding="utf-8")
    assert "push_state" not in source.replace("scripts/push_state.py", "")


# --- 전원에게 (U5) --------------------------------------------------------------

ALL_TAG = "digest/2027-01-11"
EVERYONE = ["all@example.com", "fss@example.com", "paused@example.com"]


@pytest.fixture
def to_all(monkeypatch):
    """전체 수신 한 명, 금감원만 고른 한 명, 일시중지한 한 명. 구독 서버가 받은 주소와 부른 때를 남긴다."""
    asked = []

    def resolve(_sub, email, meta=None):
        asked.append((list(email.recipients), list(SMTP.steps)))
        return [RecipientGroup(None, (), (EVERYONE[0],)), RecipientGroup(frozenset({"fss_press"}), ("fss",), (EVERYONE[1],)),
                RecipientGroup(frozenset(), (), (EVERYONE[2],))]

    monkeypatch.setattr(digest_send, "resolve_recipient_groups", resolve)
    monkeypatch.delenv("DIGEST_TO")
    for name, value in {"DIGEST_AUDIENCE": "all", "MAIL_TO": ", ".join(EVERYONE), "SUBSCRIPTION_API_URL": "https://api.example.com/x",
                        "SUBSCRIPTION_API_TOKEN": "t", "SUBSCRIBER_HASH_KEY": "k" * 40, "SUBSCRIPTION_REQUIRED": "true",
                        "SUBSCRIPTION_PAGE_URL": "https://page.example.com/", "SUBSCRIPTION_DB_INSTANCE": "a" * 32}.items():
        monkeypatch.setenv(name, value)
    return asked


def test_everyone_but_the_paused_gets_the_same_one_mail(tmp_path, world, to_all):
    assert run(tmp_path) == 0
    (msg, to), = SMTP.sent
    assert to == EVERYONE[:2]                       # 기관을 고른 사람도 전체를 받고, 일시중지한 사람은 빠진다
    assert world.tags == {ALL_TAG} and not any(a in msg.as_string() for a in EVERYONE)
    assert [asked for asked, _ in to_all] == [EVERYONE, EVERYONE]      # 일부만 넘기면 나머지가 비활성이 된다
    (_, before), (_, last) = to_all
    assert before == [] and "login" in last and "send" not in last      # 목록을 읽기 전과 표시 직전
    assert run(tmp_path) == 0 and len(SMTP.sent) == 1 and len(to_all) == 2


def test_who_paused_while_the_lists_were_read_is_left_out(tmp_path, monkeypatch, to_all):
    def resolve(_sub, _email, meta=None):
        to_all.append(1)
        paused = EVERYONE[1:] if len(to_all) > 1 else EVERYONE[2:]
        return [RecipientGroup(None, (), tuple(a for a in EVERYONE if a not in paused)), RecipientGroup(frozenset(), (), tuple(paused))]

    monkeypatch.setattr(digest_send, "resolve_recipient_groups", resolve)
    assert run(tmp_path) == 0 and SMTP.sent[0][1] == EVERYONE[:1]


@pytest.mark.parametrize("error", [SubscriptionError("HTTP 503"), RuntimeError("all@example.com")])
def test_when_the_settings_cannot_be_checked_nobody_gets_it(tmp_path, monkeypatch, world, to_all, error):
    def fail(*_):
        raise error
    monkeypatch.setattr(digest_send, "resolve_recipient_groups", fail)
    monkeypatch.setattr(digest_send, "make", lambda *_a, **_k: pytest.fail("목록을 읽었다"))
    with pytest.raises(NotSent, match="아무에게도 보내지 않습니다") as stop:
        run(tmp_path)
    assert SMTP.sent == [] and world.tags == set() and "@" not in str(stop.value)


def test_a_failure_right_before_sending_also_sends_nothing(tmp_path, monkeypatch, world, to_all):
    good = digest_send.resolve_recipient_groups

    def second_time_down(*args):
        if to_all:
            raise SubscriptionError("HTTP 503")
        return good(*args)

    monkeypatch.setattr(digest_send, "resolve_recipient_groups", second_time_down)
    with pytest.raises(NotSent, match="아무에게도 보내지 않습니다"):
        run(tmp_path)
    assert SMTP.sent == [] and world.tags == set()


@pytest.mark.parametrize("name, value", [
    ("SUBSCRIPTION_API_URL", ""), ("SUBSCRIPTION_API_TOKEN", ""), ("SUBSCRIBER_HASH_KEY", "short"),
    ("SUBSCRIPTION_PAGE_URL", ""), ("SUBSCRIPTION_DB_INSTANCE", ""),
])
def test_a_missing_setting_stops_before_the_lists_are_read(tmp_path, monkeypatch, to_all, name, value):
    monkeypatch.setenv(name, value)
    monkeypatch.setattr(digest_send, "make", lambda *_a, **_k: pytest.fail("목록을 읽었다"))
    with pytest.raises(NotSent, match="구독 설정 누락"):
        run(tmp_path)
    assert SMTP.steps == [] and to_all == []


def test_with_subscription_off_nobody_gets_it(tmp_path, monkeypatch, to_all):
    real = digest_send.load_config

    def off(path):
        cfg = real(path)
        cfg.subscription = __import__("dataclasses").replace(cfg.subscription, enabled=False)
        return cfg

    monkeypatch.setattr(digest_send, "load_config", off)
    with pytest.raises(NotSent, match="구독 설정이 꺼져"):
        run(tmp_path)
    assert SMTP.steps == [] and to_all == []


def test_when_everyone_paused_nothing_is_sent(tmp_path, monkeypatch, world, to_all):
    monkeypatch.setattr(digest_send, "resolve_recipient_groups", lambda *_: [RecipientGroup(frozenset(), (), tuple(EVERYONE))])
    with pytest.raises(NotSent, match="받을 사람이 없습니다"):
        run(tmp_path)
    assert SMTP.sent == [] and world.tags == set()


def test_without_recipients_the_subscription_server_is_not_asked(tmp_path, monkeypatch, to_all):
    monkeypatch.setenv("MAIL_TO", "")
    with pytest.raises(NotSent, match="메일 설정 누락"):
        run(tmp_path)
    assert to_all == [] and SMTP.sent == []


def test_the_owner_mark_does_not_stop_the_mail_to_everyone(tmp_path, world, to_all):
    world.tags.add(TAG)
    assert run(tmp_path) == 0 and world.tags == {TAG, ALL_TAG}


# --- 매일 메일은 그대로 -----------------------------------------------------------

@pytest.mark.parametrize("step, nobody", [("login", True), ("send", False)])
def test_the_daily_mail_still_fails_with_the_same_words(step, nobody):
    from src.models import Post
    email = EmailConfig([ME], "LAW RADER", "[L]", 1, "h", 587, "u", "p", "s@example.com")
    SMTP.error = {step: smtplib.SMTPServerDisconnected("closed")}
    with pytest.raises(RuntimeError, match="^SMTP 발송 실패: SMTPServerDisconnected$") as stop:
        notifier.send_digest(email, {"x": [Post("fsc_press", "금융위", "1", "글", "https://example.org")]})
    assert stop.value.nobody is nobody
