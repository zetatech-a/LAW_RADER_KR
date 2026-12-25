"""한 주 요약 워크플로의 경계 (계획 weekly-sector-digest U4). 파일만 읽는다."""
import re
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
TEXT = (WORKFLOWS / "weekly.yml").read_text(encoding="utf-8")
FLOW = yaml.safe_load(TEXT)
MONITOR = yaml.safe_load((WORKFLOWS / "monitor.yml").read_text(encoding="utf-8"))
ON = FLOW[True]  # YAML 1.1 은 on 을 True 로 읽는다
JOB = FLOW["jobs"]["weekly"]
RUNS = [s["run"] for s in JOB["steps"] if "run" in s]


def test_it_follows_the_operating_run_on_main_and_has_no_schedule():
    assert ON["workflow_run"] == {"workflows": [MONITOR["name"]], "types": ["completed"], "branches": ["main"]}
    assert set(ON) == {"workflow_run", "workflow_dispatch"}


def test_only_the_last_run_of_the_day_and_never_a_skipped_one():
    last = MONITOR[True]["schedule"][-1]["cron"]
    minute, hour = last.split()[:2]
    assert (minute, hour) == ("7", "9")
    assert f"contains(github.event.workflow_run.created_at, 'T{int(hour):02d}:')" in JOB["if"]
    assert "conclusion != 'skipped'" in JOB["if"]


@pytest.mark.parametrize("event, started, runs", [
    ("workflow_run", "2026-12-25T09:07:19Z", True),
    ("workflow_run", "2026-12-24T09:07:19Z", False),
    ("workflow_dispatch", "", True),
])
def test_only_on_friday_unless_started_by_hand(tmp_path, event, started, runs):
    out = tmp_path / "out"
    out.touch()
    subprocess.run(["bash", "-e", "-c", RUNS[0]], check=True, capture_output=True,
                   env={"PATH": "/usr/bin:/bin", "EVENT_NAME": event, "STARTED": started, "GITHUB_OUTPUT": str(out)})
    assert (out.read_text() == "run=true\n") is runs
    assert all("steps.day.outputs.run == 'true'" in s["if"] for s in JOB["steps"][1:])


def test_one_secret_read_only_no_mail_no_ai_no_push():
    assert re.findall(r"secrets\.(\w+)", TEXT) == ["ASSEMBLY_API_KEY"]
    assert "vars." not in TEXT and "inputs." not in TEXT
    assert FLOW["permissions"] == {"contents": "read"} and "permissions" not in JOB
    assert not any(re.search(r"\bgit\b|\bgh\b|src\.main|push_state|\$\{\{", run) for run in RUNS)
    assert RUNS[-1] == "python -m src.weekly --out weekly.html"


def test_it_never_blocks_the_operating_run():
    assert FLOW["concurrency"]["group"] != MONITOR["concurrency"]["group"]
    assert JOB["timeout-minutes"] <= 20


def test_the_page_is_kept_30_days_even_when_too_few_sources_answered():
    upload = JOB["steps"][-1]
    assert upload["with"]["path"] == "weekly.html" and upload["with"]["retention-days"] == 30
    assert "!cancelled()" in upload["if"]
