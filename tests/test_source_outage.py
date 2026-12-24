"""소스별 연속 목록 실패가 임계값에 닿으면 '연속 장애'로 드러나는지, 그리고 그 기록이
신규 판정·발송에 영향을 주지 않는지 확인한다(네트워크 없음).

계획 docs/plans/scheduled-verify-evidence.md U5.
"""
from __future__ import annotations

import json

import pytest

from src.state import SOURCE_OUTAGE_THRESHOLD, SourceHealth, State
from tests.test_phase2_orchestration import PRESS_KEY, _press, _run, _seed_state

pytestmark = pytest.mark.usefixtures("legacy_delivery")

TITLE = "::error title=연속 장애::"


def _health(path) -> dict:
    return json.loads(path.with_name(SourceHealth.FILENAME).read_text(encoding="utf-8"))


def _fail(tmp_path, monkeypatch, path, **kw):
    kw = kw or {"collect_error": ConnectionError("secret-query=abc")}
    return _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, **kw)


def test_third_consecutive_failure_raises_error_and_summary_row(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    path = _seed_state(tmp_path)
    # 연결 실패와 파싱 0건은 같은 연속으로 센다.
    _fail(tmp_path, monkeypatch, path)
    _fail(tmp_path, monkeypatch, path, scanned_zero=True)
    assert TITLE not in capsys.readouterr().out

    _fail(tmp_path, monkeypatch, path)
    out = capsys.readouterr().out
    assert f"{TITLE}[{PRESS_KEY}] 목록 수집이 3회 연속 실패했습니다" in out
    assert "secret-query" not in out
    text = summary.read_text(encoding="utf-8")
    assert f"| `{PRESS_KEY}` | 연속 장애(첫 실패 " in text and "| 3회 |" in text


def test_one_success_resets_the_count(tmp_path, monkeypatch, capsys):
    path = _seed_state(tmp_path)
    for _ in range(2):
        _fail(tmp_path, monkeypatch, path)
    _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY)
    assert _health(path) == {}
    for _ in range(2):
        _fail(tmp_path, monkeypatch, path)
    assert TITLE not in capsys.readouterr().out
    assert _health(path)[PRESS_KEY]["failures"] == 2


def test_excluded_sources_are_not_counted(tmp_path, monkeypatch):
    path = _seed_state(tmp_path)
    before = {"assembly_bill": {"failures": 2, "since": "2026-12-22T00:00:00Z"}}
    path.with_name(SourceHealth.FILENAME).write_text(json.dumps(before), encoding="utf-8")
    _fail(tmp_path, monkeypatch, path)          # --only 로 의안 제외
    data = _health(path)
    assert data["assembly_bill"] == before["assembly_bill"]
    assert data[PRESS_KEY]["failures"] == 1


def test_normal_run_writes_no_health_file(tmp_path, monkeypatch):
    path = _seed_state(tmp_path)
    _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY)
    assert not path.with_name(SourceHealth.FILENAME).exists()


def test_dry_run_does_not_count(tmp_path, monkeypatch):
    path = _seed_state(tmp_path)
    _fail(tmp_path, monkeypatch, path, collect_error=ConnectionError("x"), argv_extra=["--dry-run"])
    assert not path.with_name(SourceHealth.FILENAME).exists()


@pytest.mark.parametrize("broken", ["{", "[]", '{"fss_press": 3}', '{"fss_press": {"failures": "x"}}'])
def test_broken_health_file_does_not_affect_delivery(tmp_path, monkeypatch, broken):
    path = _seed_state(tmp_path)
    path.with_name(SourceHealth.FILENAME).write_text(broken, encoding="utf-8")
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=[_press("p1")])
    assert ctx.rc == 0 and len(ctx.digests) == 1
    assert "p1" in State(path).seen_ids(PRESS_KEY)


def test_failure_to_save_health_does_not_affect_delivery(tmp_path, monkeypatch):
    path = _seed_state(tmp_path)
    path.with_name(SourceHealth.FILENAME).write_text(
        json.dumps({PRESS_KEY: {"failures": 2, "since": "x"}}), encoding="utf-8"
    )

    def _boom(self):
        raise OSError("disk full")

    monkeypatch.setattr(SourceHealth, "save", _boom)
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=[_press("p1")])
    assert ctx.rc == 0 and len(ctx.digests) == 1
    assert "p1" in State(path).seen_ids(PRESS_KEY)


def test_threshold_matches_the_measured_recommendation():
    assert SOURCE_OUTAGE_THRESHOLD == 3
