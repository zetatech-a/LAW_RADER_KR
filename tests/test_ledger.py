"""발송 장부(src/ledger.py): 무엇을 남기고, 무엇을 남기지 않고, 실패가 어디까지 가는가.

계획 docs/plans/sent-ledger.md U1. 메일·네트워크 없이 가짜 scraper 로 main.run 을 돌린다.
"""
from __future__ import annotations

import json
import re
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from src import ledger
from src.models import ASSEMBLY_SOURCE_KEY, Post
from src.sectors import sectors_of
from src.state import State
from tests import test_subscription_orchestration as subs
from tests.test_phase2_orchestration import PRESS_KEY, _bill, _run, _seed_state

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    from src import main as main_mod

    monkeypatch.setattr(main_mod, "_today_kst", lambda: date(2026, 12, 11))
    monkeypatch.setenv("GITHUB_RUN_ID", "777")


def _press(n: int, day: str = "2026-12-10", prefix: str = "P") -> list[Post]:
    return [
        Post(source_key=PRESS_KEY, source_name="금감원 · 보도자료", post_id=f"{prefix}{i:03d}",
             title=f"저축은행 점검 결과 {i}", url=f"https://www.fss.or.kr/x?id={prefix}{i}", date=day,
             body="본문 비밀 010-1234-5678")
        for i in range(n)
    ]


def _rows(state_path) -> list[dict]:
    folder = ledger.ledger_dir(state_path)
    return [row for row in _all_rows(folder) if row["result"] not in (ledger.LISTED, ledger.UNLISTED)]


def _all_rows(folder) -> list[dict]:
    return [json.loads(line) for path in sorted(folder.glob("*.jsonl"))
            for line in path.read_text(encoding="utf-8").splitlines()]


def _month() -> str:
    return f"{datetime.now(ledger.KST):%Y-%m}"


# --- 실행이 남기는 것 ---------------------------------------------------------


@pytest.mark.usefixtures("legacy_delivery")
def test_sent_posts_leave_no_title_link_or_recipient(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed"])
    assert _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=_press(2)).rc == 0
    rows = _rows(path)
    assert [(r["source"], r["id"], r["date"], r["sectors"], r["result"], r["run"]) for r in rows] == [
        (PRESS_KEY, f"P00{i}", "2026-12-10", ["저축은행"], "sent", "777") for i in (0, 1)]
    assert all(r.keys() == {"at", "run", "source", "id", "date", "sectors", "result"} for r in rows)


@pytest.mark.usefixtures("legacy_delivery")
def test_posts_marked_seen_unsent_keep_the_reason_title_and_link(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed"])
    # 53건이라 과거분 보호장치가 켜지고(오래된 1건), 남은 52건은 상한 50을 넘는다.
    posts = _press(52) + _press(1, "2026-01-02", "OLD")
    assert _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=posts).rc == 0
    skipped = [r for r in _rows(path) if r["result"] == "skipped"]
    assert {(r["id"], r["reason"]) for r in skipped} == {
        ("OLD000", "backlog_guard"), ("P050", "cap"), ("P051", "cap")}
    assert all(r["title"] and r["url"].startswith("https://") for r in skipped)
    text = ledger.month_text(ledger.ledger_dir(path), _month())
    assert (f"- {PRESS_KEY}: 보냄 50 · 넘김 3 · 받는 사람 없음 0 "
            "(넘긴 이유: 상한 초과 2, 과거분 보호 1; 나중에 보충 발송됨 0)") in text
    # 장부에 적힌 것과 seen 으로 확정된 것이 같다.
    assert {r["id"] for r in _rows(path)} == State(path).seen_ids(PRESS_KEY) - {"old"}


@pytest.mark.usefixtures("legacy_delivery")
def test_dropped_bill_is_recorded_as_skipped(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed"])
    old = _bill("OLD")
    old.date = "2020-01-01"
    # 상한 100건을 채우고 남은 오래된 의안만 보호장치가 버린다.
    bills = [_bill(f"B{i}") for i in range(100)] + [old]
    assert _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills).rc == 0
    rows = _rows(path)
    assert len(rows) == 101
    (row,) = [r for r in rows if r["result"] == "skipped"]
    assert (row["source"], row["id"], row["reason"]) == (ASSEMBLY_SOURCE_KEY, "OLD", "assembly_guard")


@pytest.mark.usefixtures("legacy_delivery")
def test_failed_mail_leaves_no_post_and_dry_run_leaves_nothing(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed"])
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=_press(1),
               send_error=RuntimeError("smtp down"))
    assert ctx.rc == 1
    assert _rows(path) == []  # 목록은 받았고 메일은 나가지 않았다
    assert [r["result"] for r in _all_rows(ledger.ledger_dir(path))] == ["listed"]
    other = _seed_state(tmp_path / "dry", seen=["seed"])
    _run(tmp_path, monkeypatch, state_path=other, only=PRESS_KEY, new_press=_press(1),
         argv_extra=("--dry-run",))
    assert not ledger.ledger_dir(other).exists()


@pytest.mark.usefixtures("legacy_delivery")
def test_run_with_another_state_file_does_not_touch_the_repository(tmp_path, monkeypatch):
    before = sorted(str(p) for p in (ROOT / "state").rglob("*"))
    path = _seed_state(tmp_path, seen=["seed"])
    _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=_press(1))
    assert ledger.ledger_dir(path).is_dir()
    assert sorted(str(p) for p in (ROOT / "state").rglob("*")) == before


def _prefs_without_everyone(monkeypatch):
    """모두 기관을 골라 받는 상태로 바꾼다(전체 수신이 없어야 '받는 사람 없음'이 생긴다)."""
    prefs = {addr: ("selected", ["assembly"]) for addr in subs.RECIPIENTS}
    monkeypatch.setattr(subs, "PREFS", prefs)


def test_post_no_subscriber_chose_is_no_recipient_and_names_nobody(tmp_path, monkeypatch):
    _prefs_without_everyone(monkeypatch)
    ctx = subs._run(tmp_path, monkeypatch, news=subs.MIXED_NEWS)
    assert ctx.rc == 0
    assert {(r["source"], r["result"]) for r in _rows(ctx.state_path)} == {
        (subs.FSC, "no_recipient"), (subs.FSS, "no_recipient"), (ASSEMBLY_SOURCE_KEY, "sent")}
    text = "".join(p.read_text(encoding="utf-8") for p in ledger.ledger_dir(ctx.state_path).iterdir())
    assert "@" not in text and subs.TOKEN not in text
    assert not any(subs.subscriber_hash(a, subs.KEY) in text for a in subs.RECIPIENTS)


def test_one_subscriber_of_everything_makes_every_post_sent(tmp_path, monkeypatch):
    ctx = subs._run(tmp_path, monkeypatch, news=subs.MIXED_NEWS)
    assert {r["result"] for r in _rows(ctx.state_path)} == {"sent"}


# --- 장부의 실패는 장부에서 끝난다 --------------------------------------------


@pytest.mark.usefixtures("legacy_delivery")
@pytest.mark.parametrize("broken", ["sectors_of", "_read_all"])
def test_ledger_failure_keeps_mail_and_seen_and_is_shown_later(tmp_path, monkeypatch, capsys, broken):
    path = _seed_state(tmp_path, seen=["seed"])

    def boom(*args):
        raise RuntimeError("SECRET title")

    with monkeypatch.context() as m:
        m.setattr(ledger, broken, boom)
        ctx = _run(tmp_path, m, state_path=path, only=PRESS_KEY, new_press=_press(3))
    out = capsys.readouterr().out
    assert ctx.rc == 0 and len(ctx.digests) == 1
    assert {"P000", "P001", "P002"} <= State(path).seen_ids(PRESS_KEY)
    assert "::error title=발송 장부 기록 실패::글 3건" in out and "SECRET" not in out
    assert _rows(path) == []
    folder, day = ledger.ledger_dir(path), f"{datetime.now(ledger.KST):%Y-%m-%d}"
    assert f"불완전: {day} — 장부에 남기지 못한 글 3건" in ledger.month_text(folder, _month())

    # 다음에 쓸 수 있을 때 장부로 옮겨지고, 그 뒤로도 불완전으로 남는다.
    _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=_press(1, prefix="Q"))
    assert not (folder / ledger.GAP_NAME).exists()
    assert [r["result"] for r in _rows(path)] == ["gap", "sent"]
    assert f"불완전: {day} — 장부에 남기지 못한 글 3건" in ledger.month_text(folder, _month())


@pytest.mark.usefixtures("legacy_delivery")
def test_ledger_folder_that_cannot_be_made_does_not_stop_the_run(tmp_path, monkeypatch, capsys):
    path = _seed_state(tmp_path, seen=["seed"])
    ledger.ledger_dir(path).write_text("파일이 자리를 막음", encoding="utf-8")
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=_press(1))
    assert ctx.rc == 0 and "P000" in State(path).seen_ids(PRESS_KEY)
    assert "발송 장부 기록 실패::글 1건" in capsys.readouterr().out


# --- 파일 ---------------------------------------------------------------------


def test_same_post_is_written_once_across_months(tmp_path):
    jan = datetime(2027, 1, 5, tzinfo=timezone.utc)
    assert ledger.append(tmp_path, _press(1), [], now=NOW) == 1
    assert ledger.append(tmp_path, _press(2), [], now=jan) == 1
    assert ledger.append(tmp_path, _press(2), [], now=jan) == 0
    assert [p.name for p in sorted(tmp_path.iterdir())] == ["2026-12.jsonl", "2027-01.jsonl"]


def test_skipped_post_sent_after_backfill_counts_as_supplemented(tmp_path):
    posts = _press(2)
    ledger.append(tmp_path, [], [(p, ledger.REASON_CAP) for p in posts], now=NOW)
    ledger.append(tmp_path, posts[:1], [], now=datetime(2027, 1, 5, tzinfo=timezone.utc))
    text = ledger.month_text(tmp_path, "2026-12")
    assert "나중에 보충 발송됨 1" in text and "보충 발송 안 됨 1" in text


def test_month_is_the_korean_month(tmp_path):
    ledger.append(tmp_path, _press(1), [], now=datetime(2026, 11, 30, 21, 15, tzinfo=timezone.utc))
    assert [p.name for p in tmp_path.iterdir()] == ["2026-12.jsonl"]
    assert "보냄 1" in ledger.month_text(tmp_path, "2026-12")
    assert ledger.month_text(tmp_path, "2026-11").endswith("기록 없음\n")


def test_line_cut_off_by_a_crash_is_counted_and_does_not_eat_the_next_one(tmp_path):
    ledger.append(tmp_path, _press(1), [], now=NOW)
    path = tmp_path / "2026-12.jsonl"
    path.write_bytes(path.read_bytes() + '{"at": "2026-12-11T03:0'.encode())
    ledger.append(tmp_path, _press(2), [], now=NOW)
    text = ledger.month_text(tmp_path, "2026-12")
    assert "보냄 2" in text and "불완전: 읽을 수 없는 줄 1개" in text
    assert b"\r" not in path.read_bytes()


def test_month_command_reads_only(tmp_path, capsys):
    state = tmp_path / "seen.json"
    ledger.append(ledger.ledger_dir(state), _press(1), [], now=NOW)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert ledger.main(["month", "2026-12", "--state", str(state)]) == 0
    assert "합계: 보냄 1 · 넘김 0" in capsys.readouterr().out
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    with pytest.raises(SystemExit):
        ledger.main(["month", "2026-13"])


def test_git_keeps_lf_for_the_ledger_on_every_runner():
    out = subprocess.run(["git", "check-attr", "eol", "state/ledger/2026-12.jsonl"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    assert out.strip().endswith("eol: lf")


def test_the_ledger_and_the_mail_card_read_the_same_sectors(tmp_path):
    posts = [Post("pipc_press", "개인정보위", "1", "위원회 회의 결과", "https://example.org/1", "2026-12-10"),
             Post("pipc_press", "개인정보위", "2", "은행 앱 점검", "https://example.org/2", "2026-12-10")]
    ledger.append(ledger.ledger_dir(tmp_path / "seen.json"), posts, [])
    assert [r["sectors"] for r in _rows(tmp_path / "seen.json")] == [list(sectors_of(p)) for p in posts] == [
        ["개인정보"], ["은행", "개인정보"]]


# --- 받지 못한 날과 글이 없던 날 -----------------------------------------------


def _at(day: int, hour: int = 3) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=timezone.utc)


def test_a_source_that_failed_all_day_is_not_zero_posts(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed"])
    for _ in range(3):  # 전 소스 실패라 실행도 실패로 끝나지만 기록은 남는다
        assert _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, collect_error=TimeoutError("x")).rc == 1
    folder, day = ledger.ledger_dir(path), f"{datetime.now(ledger.KST):%Y-%m-%d}"
    assert _all_rows(folder) == [{"day": day, "source": PRESS_KEY, "result": "unlisted"}]  # 하루 한 줄
    text = ledger.month_text(folder, _month())
    assert f"- {PRESS_KEY}: 목록을 받지 못함 · 받지 못한 날 1일({day[5:]})" in text
    assert f"{PRESS_KEY}: 보냄" not in text
    # 같은 날 뒤 회차에 받으면 받은 날이다.
    assert _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY).rc == 0
    assert _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, collect_error=TimeoutError("x")).rc == 1
    assert [r["result"] for r in _all_rows(folder)] == ["unlisted", "listed"]
    text = ledger.month_text(folder, _month())
    assert "받지 못한 날" not in text and "보냄 0" in text and "새 글 없던 날 1일" in text


def test_a_list_of_nothing_counts_as_not_received(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed"])
    _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, scanned_zero=True)
    assert [r["result"] for r in _all_rows(ledger.ledger_dir(path))] == ["unlisted"]


@pytest.mark.usefixtures("legacy_delivery")
def test_a_failure_to_mark_changes_nothing_else(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed"])
    monkeypatch.setattr(ledger, "mark_lists", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=PRESS_KEY, new_press=_press(1))
    assert ctx.rc == 0 and len(ctx.digests) == 1 and "P000" in State(path).seen_ids(PRESS_KEY)
    assert [r["result"] for r in _rows(path)] == ["sent"]


def test_the_month_tells_no_record_not_received_and_no_posts_apart(tmp_path):
    ledger.append(tmp_path, _press(1), [], now=_at(2))  # 목록 기록이 생기기 전의 글
    assert "목록을 받은 날 기록 없음" in ledger.month_text(tmp_path, "2026-12")
    ledger.mark_lists(tmp_path, [PRESS_KEY], ["fsc_press"], now=_at(10))
    ledger.append(tmp_path, _press(2), [], now=_at(10))
    ledger.mark_lists(tmp_path, [PRESS_KEY, "fsc_press"], [], now=_at(11))
    ledger.mark_lists(tmp_path, [PRESS_KEY], ["fsc_press"], now=_at(14, 16))  # KST 12-15
    text = ledger.month_text(tmp_path, "2026-12")
    assert "- fsc_press: 보냄 0 · 넘김 0 · 받는 사람 없음 0 · 받지 못한 날 2일(12-10, 12-15) · 새 글 없던 날 1일" in text
    assert f"- {PRESS_KEY}: 보냄 2 · 넘김 0 · 받는 사람 없음 0 · 새 글 없던 날 2일" in text
    assert "2026-12-10부터 기록 — 그 전 날은 기록 없음" in text
    assert "실행 기록 없는 날 3일(12-12, 12-13, 12-14)" in text


def test_skipped_posts_are_listed_with_link_and_reason(tmp_path):
    post = Post(PRESS_KEY, "금감원", "X", "<b>제목</b>", "https://example.org/?a=1&b=2", "2026-12-10")
    bad = Post(PRESS_KEY, "금감원", "Y", "나쁜 주소", "javascript:alert(1)", "")
    ledger.append(tmp_path, [], [(post, ledger.REASON_CAP), (bad, ledger.REASON_BACKLOG)], now=NOW)
    text = ledger.month_text(tmp_path, "2026-12")
    assert "<b>제목</b> (2026-12-10, 상한 초과) https://example.org/?a=1&b=2" in text and "과거분 보호" in text
    page = ledger.month_html(tmp_path, "2026-12")
    assert '<a href="https://example.org/?a=1&amp;b=2" rel="noreferrer">&lt;b&gt;제목&lt;/b&gt;</a>' in page
    assert "<b>제목" not in page and "javascript:" not in page


# --- 업권별 한 장 -------------------------------------------------------------


def _cells(page: str, row: str) -> list[str]:
    found = re.search(rf"<tr><th>{row}</th>(.*?)</tr>", page)
    return re.findall(r"<td>(.*?)</td>", found[1])


def test_the_sheet_counts_sectors_by_source_and_leaves_bills_out_of_the_rate(tmp_path, capsys):
    def post(key, n, title):
        return Post(key, key, f"{key}{n}", title, "https://example.org", "2026-12-10")

    sent = [post(PRESS_KEY, 1, "저축은행 점검"), post(PRESS_KEY, 2, "은행·보험 점검"), post(PRESS_KEY, 3, "회의 개최"),
            *(post(ASSEMBLY_SOURCE_KEY, n, "아무 법률안") for n in range(5))]
    state = tmp_path / "seen.json"
    ledger.append(ledger.ledger_dir(state), sent, [], now=NOW)
    out = tmp_path / "month.html"
    assert ledger.main(["month", "2026-12", "--state", str(state), "--out", str(out)]) == 0
    assert f"HTML: {out}" in capsys.readouterr().out
    page = out.read_text(encoding="utf-8")
    assert _cells(page, "저축은행") == ["1", "", "1"]
    assert _cells(page, "업권 표시 없음") == ["6", "5", "1"]
    assert "의안을 뺀 보낸 글 3건 가운데 업권 표시 없음 1건(33%). 기준 70% 이하." in page
    assert "<script" not in page and "default-src 'none'" in page
    few = tmp_path / "few"
    ledger.append(few, [post(PRESS_KEY, n, "회의 개최") for n in range(4)], [], now=NOW)
    assert "업권 표시 없음 4건(100%). 기준 70%를 넘음." in ledger.month_html(few, "2026-12")
    assert "기록 없음" in ledger.month_html(tmp_path / "none", "2026-12")
