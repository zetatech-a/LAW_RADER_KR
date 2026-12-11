"""소스별 이상(목록 예외·파싱 0건·의안 외 상한 초과 폐기)을 Actions 주석·실행 요약으로
드러내는지, 그리고 실행 결과(종료 코드·메일·seen)는 그대로인지 확인한다.

계획 docs/plans/source-reliability.md U3. 네트워크 없이 가짜 scraper 로만 돈다.
"""
from __future__ import annotations

import pytest

from src.models import Post
from src.state import State
from tests.test_phase2_orchestration import PRESS_KEY, _run, _seed_state

# 전체 발송 경로(구독 끔)로 돈다 — tests/conftest.py legacy_delivery.
pytestmark = pytest.mark.usefixtures("legacy_delivery")


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch):
    """_press 의 게시일(2026-12-10)이 과거분 보호장치 기준으로 '최근'이 되도록 시계를 고정."""
    from datetime import date

    from src import main as main_mod

    monkeypatch.setattr(main_mod, "_today_kst", lambda: date(2026, 12, 11))


def _press(n: int, prefix: str = "P") -> list[Post]:
    return [
        Post(
            source_key=PRESS_KEY,
            source_name="금감원 · 보도자료",
            post_id=f"{prefix}{i:03d}",
            title=f"보도자료 {i}",
            url=f"https://www.fss.or.kr/x?id={i}",
            date="2026-12-10",
        )
        for i in range(n)
    ]


def _press_seen(path) -> set[str]:
    return State(path).seen_ids(PRESS_KEY)


def test_list_error_emits_warning_and_summary_row(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    path = _seed_state(tmp_path, seen=["seed"])
    err = ConnectionError("HTTPSConnectionPool(host='www.fss.or.kr') secret-query=abc")
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, collect_error=err)

    out = capsys.readouterr().out
    assert "::warning title=목록 수집 실패::[fss_press] 목록 수집 실패(ConnectionError)" in out
    # 예외 메시지 전체(URL·쿼리)는 주석·요약에 싣지 않는다.
    assert "secret-query" not in out
    text = summary.read_text(encoding="utf-8")
    assert "### 소스별 이상" in text
    assert "| `fss_press` | 목록 수집 실패 | ConnectionError |" in text
    assert "secret-query" not in text
    # 기존 계약: 선택된 소스가 모두 목록 수집에 실패하면 실행은 실패(1)로 보고된다.
    assert ctx.rc == 1
    assert ctx.digests == []


def test_parse_zero_emits_warning(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    path = _seed_state(tmp_path, seen=["seed"])
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, scanned_zero=True)

    out = capsys.readouterr().out
    assert "::warning title=목록 파싱 0건::[fss_press]" in out
    assert "| `fss_press` | 목록 파싱 0건 | - |" in summary.read_text(encoding="utf-8")
    assert ctx.rc == 1          # 전 소스 0건 = 기존 all-failed 가드 그대로
    assert ctx.digests == []


def test_cap_overflow_emits_error_and_keeps_old_drop_behavior(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    path = _seed_state(tmp_path, seen=["seed"])
    posts = _press(53)
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=posts)

    out = capsys.readouterr().out
    assert "::error title=신규 상한 초과 폐기::[fss_press] 신규 53건 중 상한 50건 밖 3건" in out
    assert "| `fss_press` | 신규 상한 초과 — 발송 없이 seen | 3 |" in summary.read_text(encoding="utf-8")
    # 실행 결과는 변경 전과 같다: 성공, 최신 50건 발송, 53건 모두 seen.
    assert ctx.rc == 0
    assert len(ctx.digests) == 1
    sent = [p for v in ctx.digests[0][0].values() for p in v]
    assert len(sent) == 50
    assert {p.post_id for p in posts} <= _press_seen(path)


def test_normal_run_prints_no_source_annotations(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    path = _seed_state(tmp_path, seen=["seed"])
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=_press(2))

    out = capsys.readouterr().out
    assert "::warning" not in out and "::error" not in out
    assert not summary.exists() or "소스별 이상" not in summary.read_text(encoding="utf-8")
    assert ctx.rc == 0
    assert len(ctx.digests) == 1


def test_summary_write_failure_does_not_change_the_run(tmp_path, monkeypatch, capsys):
    # 디렉터리를 요약 파일 경로로 주면 open() 이 OSError — 실행은 그대로여야 한다.
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path))
    path = _seed_state(tmp_path, seen=["seed"])
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=_press(53))
    assert ctx.rc == 0
    assert "::error title=신규 상한 초과 폐기" in capsys.readouterr().out


def _no_boundary(monkeypatch):
    """가짜 scraper 가 '경계 미도달'(reached_boundary=False)을 돌려주게 한다."""
    import tests.test_phase2_orchestration as orch

    original = orch._FakeScraper.collect

    def _collect(self, limit, seen_ids, max_pages):
        result = original(self, limit, seen_ids, max_pages)
        result.reached_boundary = False
        return result

    monkeypatch.setattr(orch._FakeScraper, "collect", _collect)


def test_backlog_guard_replays_2026_12_11_pipc_incident(tmp_path, monkeypatch, capsys):
    """경계 미도달 + 신규 51건(오늘 1건, 나머지 반년 전) → 오늘 글 1건만 발송.

    2026-12-11 pipc_notice 사고와 같은 모양이다. 과거 글 50건은 발송하지 않고 seen 으로
    확정(다음 실행에 같은 경보가 반복되지 않음)하며 ::error 로 드러낸다.
    """
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    _no_boundary(monkeypatch)
    path = _seed_state(tmp_path, seen=["seed"])
    today = _press(1, prefix="NEW")
    today[0].date = "2026-12-11"
    old = _press(50, prefix="OLD")
    for p in old:
        p.date = "2026-06-12"
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=today + old)

    out = capsys.readouterr().out
    assert "::error title=과거분 보호장치::[fss_press] 신규 51건 중 50건을 발송 없이 seen" in out
    assert "신규 상한 초과 폐기" not in out
    assert "| `fss_press` | 과거분 보호장치(이미 본 글 경계 미도달, 신규 건수 이상) — 발송 없이 seen | 50 |" in (
        summary.read_text(encoding="utf-8")
    )
    assert ctx.rc == 0
    assert len(ctx.digests) == 1
    sent = [p.post_id for v in ctx.digests[0][0].values() for p in v]
    assert sent == ["NEW000"]
    assert {p.post_id for p in today + old} <= _press_seen(path)


def test_backlog_guard_all_stale_sends_nothing_but_marks_seen(tmp_path, monkeypatch, capsys):
    _no_boundary(monkeypatch)
    path = _seed_state(tmp_path, seen=["seed"])
    old = _press(5, prefix="OLD")
    for p in old:
        p.date = "2025-01-02"
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=old)

    assert "::error title=과거분 보호장치::[fss_press] 신규 5건 중 5건" in capsys.readouterr().out
    assert ctx.rc == 0
    assert ctx.digests == []                      # 보낼 글이 없으면 메일도 없다
    assert {p.post_id for p in old} <= _press_seen(path)


def test_backlog_guard_not_triggered_keeps_old_dated_posts(tmp_path, monkeypatch, capsys):
    """이상 신호가 없으면 게시일이 오래돼도 그대로 발송한다(회신사례처럼 회신일이 오래된
    글이 정상적으로 소수 올라오는 소스가 있다)."""
    path = _seed_state(tmp_path, seen=["seed"])
    posts = _press(3)
    for p in posts:
        p.date = "2025-01-02"
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=posts)

    assert "::error" not in capsys.readouterr().out
    assert len(ctx.digests) == 1
    assert len([p for v in ctx.digests[0][0].values() for p in v]) == 3


def test_backlog_guard_mail_failure_confirms_nothing(tmp_path, monkeypatch):
    """메일이 실패하면 보호장치가 버린 글도 seen 으로 확정하지 않는다(기존 규칙 그대로)."""
    _no_boundary(monkeypatch)
    path = _seed_state(tmp_path, seen=["seed"])
    fresh = _press(1, prefix="NEW")
    fresh[0].date = "2026-12-11"
    old = _press(30, prefix="OLD")
    for p in old:
        p.date = "2026-06-12"
    ctx = _run(
        tmp_path, monkeypatch, state_path=path, only=PRESS_KEY,
        new_press=fresh + old, send_error=RuntimeError("smtp down"),
    )
    assert ctx.rc == 1
    seen = _press_seen(path)
    assert not ({p.post_id for p in fresh + old} & seen)
