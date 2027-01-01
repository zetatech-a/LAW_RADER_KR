"""정리 메일 워크플로의 경계 (계획 all-sector-digest-mail U4·U5). 파일만 읽는다."""
import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
TEXT = (WORKFLOWS / "digest.yml").read_text(encoding="utf-8")
FLOW = yaml.safe_load(TEXT)
MONITOR = yaml.safe_load((WORKFLOWS / "monitor.yml").read_text(encoding="utf-8"))
ON = FLOW[True]  # YAML 1.1 은 on 을 True 로 읽는다
JOB = FLOW["jobs"]["digest"]
STEPS = JOB["steps"]
DAY = next(s for s in STEPS if s.get("id") == "day")
FOR_EVERYONE = ("MAIL_TO", "SUBSCRIPTION_API_URL", "SUBSCRIPTION_API_TOKEN", "SUBSCRIBER_HASH_KEY")
SEND = next(s for s in STEPS if "digest_send" in s.get("run", ""))


def test_it_starts_before_the_operating_runs_and_follows_them():
    assert [c["cron"] for c in ON["schedule"]] == ["13 23 * * 0-4", "43 23 * * 0-4"]     # 월~금 08:13, 08:43 KST
    assert ON["workflow_run"] == {"workflows": [MONITOR["name"]], "types": ["completed"], "branches": ["main"]}
    assert set(ON) == {"schedule", "workflow_run", "workflow_dispatch"}
    assert ON["workflow_dispatch"] is None          # 값을 받지 않는다


def test_turned_off_it_makes_one_file_a_day_and_never_retries():
    condition = " ".join(JOB["if"].split())
    first, rest = condition.split("(vars.DIGEST_AUDIENCE != '' &&")
    assert "github.event.schedule == '13 23 * * 0-4'" in first and "workflow_run" not in first
    assert "conclusion != 'skipped'" in rest
    assert re.findall(r"'(T\d\d:)'", rest) == ["T00:", "T01:", "T02:"]                 # 09~11시 KST


def test_the_audience_comes_only_from_the_variable_and_the_address_only_from_its_secret():
    assert SEND["env"]["DIGEST_AUDIENCE"] == "${{ vars.DIGEST_AUDIENCE }}"
    assert SEND["env"]["DIGEST_TO"] == "${{ secrets.DIGEST_TO }}"
    assert set(re.findall(r"secrets\.(\w+)", TEXT)) == {
        "DIGEST_TO", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM", "ASSEMBLY_API_KEY", "GEMINI_API_KEY",
        *FOR_EVERYONE}
    assert all("secrets." not in json.dumps(s, ensure_ascii=False) for s in STEPS if s is not SEND)


def test_subscribers_are_handed_over_only_when_everyone_gets_it():
    """켜기 전과 소유자에게만 보낼 때는 구독자의 주소와 구독 비밀값을 쥐지 않는다."""
    for name in FOR_EVERYONE:
        assert SEND["env"][name] == f"${{{{ vars.DIGEST_AUDIENCE == 'all' && secrets.{name} || '' }}}}"
        assert TEXT.count(f"secrets.{name}") == 1
    settings = {k: v for k, v in SEND["env"].items() if k.startswith(("SUBSCRI", "MAIL_TO"))}
    monitor = next(s for s in MONITOR["jobs"]["monitor"]["steps"] if "src.main" in s.get("run", ""))["env"]
    assert set(settings) == {k for k in monitor if k.startswith(("SUBSCRI", "MAIL_TO"))}


def test_it_never_pushes_to_main_and_never_blocks_the_operating_run():
    runs = [s["run"] for s in STEPS if "run" in s]
    assert not any(re.search(r"git (?:push|commit)|push_state|src\.main|\$\{\{", run) for run in runs)
    assert FLOW["permissions"] == {"contents": "write"} and "permissions" not in JOB
    checkout = STEPS[0]
    assert checkout["with"] == {"ref": "main", "persist-credentials": False}
    assert FLOW["concurrency"] == {"group": "law-rader-digest", "cancel-in-progress": False}
    assert MONITOR["concurrency"]["group"] != "law-rader-digest" and JOB["timeout-minutes"] <= 20


@pytest.mark.parametrize("today, audience, marked, runs", [
    ("2027-01-11", "owner", False, True),
    ("2027-01-11", "owner", True, False),
    ("2027-01-11", "", True, True),          # 꺼져 있으면 표시를 보지 않고 파일을 만든다
    ("2027-01-12", "owner", False, False),
    ("2027-02-08", "owner", False, False),   # 설 연휴
    ("2027-02-10", "owner", False, True),
    ("2027-01-11", "all", False, True),
    ("2027-01-11", "all", True, False),
    ("2027-01-12", "all", False, False),
])
def test_the_first_step_lets_only_an_unsent_sending_day_through(tmp_path, today, audience, marked, runs):
    out = tmp_path / "out"
    out.touch()
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "gh").write_text(f'#!/bin/sh\necho "$2" >> "{tmp_path}/asked"\nexit {0 if marked else 1}\n')
    (tools / "python").write_text(f'#!/bin/sh\nexec python3 "$@" --today {today}\n')
    for tool in tools.iterdir():
        tool.chmod(0o755)
    copy = tmp_path / "src"
    copy.mkdir()
    (copy / "__init__.py").touch()
    (copy / "digest_days.py").write_bytes((ROOT / "src/digest_days.py").read_bytes())    # 의존성 없이 돈다
    subprocess.run(["bash", "-e", "-c", DAY["run"]], check=True, capture_output=True, cwd=tmp_path,
                   env={"PATH": f"{tools}:/usr/local/bin:/usr/bin:/bin", "AUDIENCE": audience, "GITHUB_REPOSITORY": "o/r", "GITHUB_OUTPUT": str(out)})
    assert ("run=true" in out.read_text()) is runs
    asked = tmp_path / "asked"
    assert not asked.exists() or asked.read_text() == f"repos/o/r/git/ref/tags/{'digest' if audience == 'all' else 'digest-owner'}/{today}\n"
    after = STEPS[STEPS.index(DAY) + 1:]
    assert all("steps.day.outputs.run == 'true'" in s["if"] for s in after)


def test_sending_code_and_its_tests_are_watched_by_the_gate():
    gate = json.loads((ROOT / ".github/merge-gate.json").read_text(encoding="utf-8"))
    assert {"src/digest_send.py", "src/digest_days.py", "src/notifier.py"} <= set(gate["guarded_paths"])
    assert {"tests/test_digest_send.py", "tests/test_digest_workflow.py"} <= set(gate["safety_tests"])
