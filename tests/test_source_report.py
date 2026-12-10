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
