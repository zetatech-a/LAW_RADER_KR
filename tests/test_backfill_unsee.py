"""누락분 보충 발송(scripts/backfill_unsee.py) 회귀.

보호하는 계약:
  - 스크립트는 지정한 id 를 seen 에서만 뺀다. 다른 소스·다른 id·큐는 그대로다.
  - 확인 모드(기본)는 파일을 바꾸지 않는다. 문제가 하나라도 있으면 아무것도 바꾸지 않는다.
  - 뺀 id 는 다음 실행의 목록 수집이 다시 신규로 잡아 일반 경로로 발송되고,
    발송 성공 후 seen 으로 돌아온다(두 번 보내지 않는다).
  - 저장소에 남긴 2026-12-09 대상 목록은 50건, 중복 없음.

실제 HTTP·SMTP·Gemini 는 부르지 않는다.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts import backfill_unsee as bf
from src.models import ASSEMBLY_SOURCE_KEY
from src.state import State
from tests.test_carry_over import _fresh_bills
from tests.test_phase2_orchestration import PRESS_KEY, _run, _seed_state
from tests.test_review_fixes import _PagedScraper

pytestmark = pytest.mark.usefixtures("legacy_delivery")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IDS_2026_12_09 = os.path.join(ROOT, "backfill", "2026-12-09-assembly_bill.txt")


def _ids_file(tmp_path, ids, name="ids.txt"):
    p = tmp_path / name
    p.write_text("# 주석\n\n" + "\n".join(ids) + "\n", encoding="utf-8")
    return str(p)


def _seen(path, key=ASSEMBLY_SOURCE_KEY):
    return json.loads(open(path, encoding="utf-8").read())[key]["seen"]


# --------------------------------------------------------------------------
# State.unsee
# --------------------------------------------------------------------------
def test_unsee_removes_only_given_ids_and_keeps_order(tmp_path):
    path = _seed_state(tmp_path, seen=["a", "b", "c", "d"])
    st = State(path)
    assert st.unsee(ASSEMBLY_SOURCE_KEY, ["c", "a", "zzz"]) == ["a", "c"]
    st.save()
    assert _seen(path) == ["b", "d"]
    assert State(path).is_baselined(ASSEMBLY_SOURCE_KEY)
    assert _seen(path, PRESS_KEY) == ["old"]


def test_unsee_on_missing_source_is_a_no_op(tmp_path):
    st = State(tmp_path / "none.json")
    assert st.unsee("nope", ["a"]) == []
    assert "nope" not in st._data


# --------------------------------------------------------------------------
# 스크립트
# --------------------------------------------------------------------------
def test_read_ids_skips_comments_blanks_and_duplicates(tmp_path):
    p = tmp_path / "i.txt"
    p.write_text("# head\nA\n\nB  # tail\nA\n", encoding="utf-8")
    assert bf.read_ids(str(p)) == ["A", "B"]


def test_check_mode_does_not_write(tmp_path, capsys):
    path = _seed_state(tmp_path, seen=["a", "b", "c"])
    before = open(path, encoding="utf-8").read()
    rc = bf.main(["--source", ASSEMBLY_SOURCE_KEY, "--ids-file",
                  _ids_file(tmp_path, ["b"]), "--state", str(path)])
    assert rc == 0
    assert open(path, encoding="utf-8").read() == before
    assert "확인만" in capsys.readouterr().out


def test_apply_writes_and_second_apply_is_refused(tmp_path):
    path = _seed_state(tmp_path, seen=["a", "b", "c"])
    args = ["--source", ASSEMBLY_SOURCE_KEY, "--ids-file",
            _ids_file(tmp_path, ["b", "c"]), "--state", str(path), "--apply"]
    assert bf.main(args) == 0
    assert _seen(path) == ["a"]
    # 같은 목록을 다시 적용하면 거절(이미 적용됨) — 파일은 그대로.
    before = open(path, encoding="utf-8").read()
    assert bf.main(args) == 1
    assert open(path, encoding="utf-8").read() == before


@pytest.mark.parametrize(
    "ids, setup, reason",
    [
        (["a", "x"], None, "seen 에 없는 id 1건"),
        (["a"], "queue", "재조회 큐"),
        ([], None, "비어 있음"),
    ],
)
def test_refusals_change_nothing(tmp_path, capsys, ids, setup, reason):
    path = _seed_state(tmp_path, seen=["a", "b"], queue=["a"] if setup == "queue" else ())
    if setup == "queue":
        # 재조회 큐 항목은 알림이 이미 나간 글이다 — seen 에도 있다.
        st = State(path)
        st.mark_seen(ASSEMBLY_SOURCE_KEY, ["a"])
        st.save()
    before = open(path, encoding="utf-8").read()
    rc = bf.main(["--source", ASSEMBLY_SOURCE_KEY, "--ids-file", _ids_file(tmp_path, ids),
                  "--state", str(path), "--apply"])
    assert rc == 1
    assert reason in capsys.readouterr().out
    assert open(path, encoding="utf-8").read() == before


def test_refuses_over_max_and_unbaselined_source(tmp_path, capsys):
    path = _seed_state(tmp_path, seen=[f"s{i}" for i in range(5)])
    f = _ids_file(tmp_path, [f"s{i}" for i in range(5)])
    assert bf.main(["--source", ASSEMBLY_SOURCE_KEY, "--ids-file", f, "--state", str(path),
                    "--max", "4", "--apply"]) == 1
    assert "상한 4건" in capsys.readouterr().out
    assert bf.main(["--source", "unknown", "--ids-file", f, "--state", str(path),
                    "--apply"]) == 1
    assert "기준선" in capsys.readouterr().out
    assert len(_seen(path)) == 5


def test_refuses_ids_in_carry_over_queue(tmp_path, capsys):
    path = _seed_state(tmp_path, seen=["a", "b"])
    st = State(path)
    st.defer_new(ASSEMBLY_SOURCE_KEY, "a", title="t", url="https://x/a", date="2026-12-08")
    st.save()
    assert bf.main(["--source", ASSEMBLY_SOURCE_KEY, "--ids-file", _ids_file(tmp_path, ["a"]),
                    "--state", str(path), "--apply"]) == 1
    assert "이월 큐" in capsys.readouterr().out


# --------------------------------------------------------------------------
# 다음 실행이 실제로 다시 잡아 보내는지
# --------------------------------------------------------------------------
def test_collect_finds_unseen_ids_in_the_middle_of_the_list():
    """2026-12-09 모양: 하루치 125건 중 앞 75건 seen, 뒤 50건 unseen, 그 아래는 과거분.

    페이지(100건)마다 unseen 이 섞여 있으므로 경계(전부 seen 인 페이지)까지 훑어 50건을
    모두 잡는다.
    """
    day = [f"D{i:03d}" for i in range(125)]
    old = [f"O{i:03d}" for i in range(175)]
    listing = day + old
    pages = [listing[i:i + 100] for i in range(0, len(listing), 100)]
    seen = set(day[:75]) | set(old)
    r = _PagedScraper(pages).collect(limit=100, seen_ids=seen, max_pages=10)
    assert [p.post_id for p in r.posts] == day[75:]
    assert r.reached_boundary is True


def test_next_run_sends_unseen_bills_once(tmp_path, monkeypatch):
    bills = _fresh_bills(125)
    ids = [b.post_id for b in bills]
    path = _seed_state(tmp_path, seen=ids)
    # 앞 75건은 이미 발송, 뒤 50건은 누락 — 뒤 50건만 되살린다.
    assert bf.main(["--source", ASSEMBLY_SOURCE_KEY, "--ids-file",
                    _ids_file(tmp_path, ids[75:]), "--state", str(path), "--apply"]) == 0

    first = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills)
    assert first.rc == 0
    assert [p.post_id for p in first.news] == ids[75:]
    assert all(p.body for p in first.news)  # 일반 경로: 상세 수집을 거쳤다
    assert first.seen == set(ids)

    second = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills)
    assert second.digests == []


def test_mail_failure_keeps_bills_unseen_for_retry(tmp_path, monkeypatch):
    bills = _fresh_bills(10)
    ids = [b.post_id for b in bills]
    path = _seed_state(tmp_path, seen=ids)
    assert bf.main(["--source", ASSEMBLY_SOURCE_KEY, "--ids-file",
                    _ids_file(tmp_path, ids[5:]), "--state", str(path), "--apply"]) == 0
    r = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills,
             send_error=RuntimeError("smtp down"))
    assert r.rc != 0
    assert set(_seen(path)) == set(ids[:5])


# --------------------------------------------------------------------------
# 저장소에 남긴 대상 목록
# --------------------------------------------------------------------------
def test_committed_2026_12_09_list_is_50_unique_bill_ids():
    ids = bf.read_ids(IDS_2026_12_09)
    assert len(ids) == 50
    assert all(i.startswith("PRC_") for i in ids)
    raw = [ln.strip() for ln in open(IDS_2026_12_09, encoding="utf-8")
           if ln.strip() and not ln.startswith("#")]
    assert len(raw) == 50  # 파일 안에서도 중복 없음
