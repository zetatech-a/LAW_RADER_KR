"""의안 신규 이월(carry-over) 회귀 — 2026-12-09 누락 사고(125건 중 50건 seen 처리) 재발 방지.

보호하는 계약:
  - 상한(max_new_per_run) 밖의 정상 신규는 seen 이 아니라 이월 큐(deferred_new)로 가고,
    다음 실행에서 먼저 발송된다. 중복·누락이 없다.
  - 상세 시간예산 소진으로 요청조차 못 한 신규는 ERROR 로 보내지 않고 이월한다.
    같은 의안은 최대 detail_budget_max_deferrals 번만 넘기고, 그 뒤에는 ERROR 로 보낸다.
  - 이상 대량·오래된 제안일은 이월하지 않는다(과거분 폭주 보호 유지, ::error).
  - 메일 실패·dry-run·--only 에서는 이월 큐를 바꾸지 않는다.
  - 시간예산 소진으로 건너뛴 재조회 큐 항목은 상태·시도 횟수가 그대로다.

실제 HTTP·SMTP·Gemini 는 부르지 않는다.
"""
import os
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.carry_over import (
    CarrySettings,
    build_notice,
    is_stale,
    load_carried,
    plan_batch,
    split_budget_skipped,
)
from src.detail_retry import QueuedBill, select_due
from src.models import ASSEMBLY_SOURCE_KEY, Post, ProposalContentStatus as S
from src.state import State
from tests import test_phase2_orchestration as orch
from tests.test_phase2_orchestration import OLD, _bill, _run, _seed_state

pytestmark = pytest.mark.usefixtures("legacy_delivery")

TODAY = datetime.now(timezone(timedelta(hours=9))).date()


def _fresh(pid: str) -> Post:
    b = _bill(pid)
    b.date = TODAY.isoformat()
    return b


def _fresh_bills(n: int, prefix: str = "PRC_") -> list[Post]:
    return [_fresh(f"{prefix}{i:03d}") for i in range(n)]


def _deferred(path) -> dict:
    return State(path).deferred_new(ASSEMBLY_SOURCE_KEY)


def _budget_enrich(monkeypatch, skip_ids):
    """skip_ids 에 든 의안은 '시간예산 소진 — 요청 없음'으로, 나머지는 AVAILABLE 로."""
    skip_ids = set(skip_ids)

    def enrich(self, post):
        if post.post_id in skip_ids:
            post.proposal_status = S.ERROR
            post.proposal_note = "상세 수집 시간예산(420초) 소진 — 남은 의안은 요청 없이 ERROR 로 둡니다."
            post.budget_skipped = True
            return
        self.enrich_calls.append(post.post_id)
        status, body = self.statuses.get(post.post_id, (S.AVAILABLE, "제안이유 본문"))
        post.proposal_status = status
        post.body = body
        post.proposal_note = f"note-{status.value}"
        post.budget_skipped = False

    monkeypatch.setattr(orch._FakeScraper, "enrich", enrich)


# ==========================================================================
# 1. 순수 함수
# ==========================================================================
def _p(pid, d=None):
    return Post(source_key=ASSEMBLY_SOURCE_KEY, source_name="n", post_id=pid,
                title=pid, url=f"https://x/{pid}", date=d or TODAY.isoformat())


def test_plan_takes_carried_first_then_new_and_defers_overflow():
    carried = [_p("C1"), _p("C2")]
    new = [_p(f"N{i}") for i in range(5)]
    plan = plan_batch(carried, new, cap=4, settings=CarrySettings(), today=TODAY)
    assert [p.post_id for p in plan.selected] == ["C1", "C2", "N0", "N1"]
    assert plan.carried_selected == 2
    assert [p.post_id for p in plan.deferred] == ["N2", "N3", "N4"]
    assert plan.dropped == [] and plan.anomaly is False


def test_plan_keeps_carried_overflow_deferred_even_in_anomaly():
    carried = [_p(f"C{i}") for i in range(3)]
    new = [_p(f"N{i}") for i in range(10)]
    s = CarrySettings(anomaly_threshold=5)
    plan = plan_batch(carried, new, cap=2, settings=s, today=TODAY)
    assert plan.anomaly is True
    assert [p.post_id for p in plan.deferred] == ["C2"]          # 이월분은 버리지 않는다
    assert [p.post_id for p in plan.dropped] == [f"N{i}" for i in range(10)]


def test_plan_drops_stale_overflow_and_respects_disabled():
    old = (TODAY - timedelta(days=31)).isoformat()
    new = [_p("N0"), _p("N1", old), _p("N2")]
    plan = plan_batch([], new, cap=1, settings=CarrySettings(), today=TODAY)
    assert [p.post_id for p in plan.deferred] == ["N2"]
    assert [p.post_id for p in plan.dropped] == ["N1"]

    off = plan_batch([], new, cap=1, settings=CarrySettings(enabled=False), today=TODAY)
    assert off.deferred == [] and [p.post_id for p in off.dropped] == ["N1", "N2"]


def test_is_stale_rules():
    assert is_stale((TODAY - timedelta(days=31)).isoformat(), TODAY, 30) is True
    assert is_stale((TODAY - timedelta(days=30)).isoformat(), TODAY, 30) is False
    assert is_stale("20261208", date(2027, 1, 20), 30) is True
    assert is_stale("", TODAY, 30) is False                       # 판독 불가 → 오래됨 아님
    assert is_stale("날짜미상", TODAY, 30) is False
    assert is_stale("2026-13-45", TODAY, 30) is False
    assert is_stale("2000-01-01", TODAY, 0) is False              # 0 = 끔


def test_split_budget_skipped_honours_the_deferral_cap():
    a, b, c = _p("A"), _p("B"), _p("C")
    b.budget_skipped = c.budget_skipped = True
    send, carry = split_budget_skipped([a, b, c], {"C": 2}, CarrySettings(max_budget_deferrals=2))
    assert [p.post_id for p in send] == ["A", "C"]                # C 는 이미 2번 넘겼다
    assert [p.post_id for p in carry] == ["B"]
    send, carry = split_budget_skipped([b], {}, CarrySettings(max_budget_deferrals=0))
    assert carry == [] and send == [b]


@pytest.mark.parametrize("raw", ["yes", 1, None])
def test_settings_invalid_enabled_falls_back_to_default(raw):
    assert CarrySettings.from_extra({"carry_over_enabled": raw}).enabled is True


def test_settings_parse_and_reject_bad_numbers():
    s = CarrySettings.from_extra({
        "carry_over_enabled": False,
        "carry_over_anomaly_threshold": 0,
        "carry_over_max_age_days": 7.0,
        "detail_budget_max_deferrals": -1,
    })
    assert s.enabled is False
    assert s.anomaly_threshold == 0
    assert s.max_age_days == 7
    assert s.max_budget_deferrals == 2                            # 음수 → 기본값
    assert CarrySettings.from_extra({"carry_over_anomaly_threshold": True}).anomaly_threshold == 400


def test_build_notice():
    assert build_notice(sent=3, carried_in=0, carried_out=0, dropped=0) == ""
    text = build_notice(sent=100, carried_in=5, carried_out=25, dropped=1)
    assert "100건" in text and "25건" in text and "5건" in text and "1건" in text


# ==========================================================================
# 2. State
# ==========================================================================
def test_state_defer_and_undefer(tmp_path):
    st = State(tmp_path / "s.json")
    st.defer_new(ASSEMBLY_SOURCE_KEY, "B1", title="t", url="u", date="d",
                 reason="cap", now="2026-12-09T00:00:00Z")
    st.defer_new(ASSEMBLY_SOURCE_KEY, "B1", title="t2", url="u", date="d",
                 reason="budget", budget_skipped=True, now="2026-12-09T00:15:00Z")
    entry = st.deferred_new(ASSEMBLY_SOURCE_KEY)["B1"]
    assert entry["first_deferred_at"] == "2026-12-09T00:00:00Z"   # 유지
    assert entry["last_deferred_at"] == "2026-12-09T00:15:00Z"
    assert entry["budget_deferrals"] == 1 and entry["reason"] == "budget" and entry["title"] == "t2"
    assert st.seen_ids(ASSEMBLY_SOURCE_KEY) == set()              # seen 은 건드리지 않는다
    st.undefer_new(ASSEMBLY_SOURCE_KEY, ["B1", "nope"])
    st.save()
    assert "deferred_new" not in State(tmp_path / "s.json")._data[ASSEMBLY_SOURCE_KEY]


def test_load_carried_orders_and_prunes(tmp_path):
    st = State(tmp_path / "s.json")
    st.defer_new(ASSEMBLY_SOURCE_KEY, "B2", url="u2", now="2026-12-09T00:15:00Z")
    st.defer_new(ASSEMBLY_SOURCE_KEY, "B1", url="u1", now="2026-12-09T00:00:00Z")
    st.defer_new(ASSEMBLY_SOURCE_KEY, "SEEN", url="u3", now="2026-12-09T00:00:00Z")
    st.defer_new(ASSEMBLY_SOURCE_KEY, "NOURL", url="", now="2026-12-09T00:00:00Z")
    items, orphans = load_carried(st, ASSEMBLY_SOURCE_KEY, exclude={"SEEN"})
    assert [i.bill_id for i in items] == ["B1", "B2"]
    assert set(orphans) == {"SEEN", "NOURL"}


def test_broken_deferred_shape_reads_as_empty(tmp_path):
    import json

    path = tmp_path / "s.json"
    path.write_text(json.dumps({ASSEMBLY_SOURCE_KEY: {"seen": [], "baselined": True,
                                                       "deferred_new": ["x"]}}))
    assert State(path).deferred_new(ASSEMBLY_SOURCE_KEY) == {}


# ==========================================================================
# 3. 재조회 큐 우선순위·장기 대기
# ==========================================================================
def _q(bid, first, last):
    return QueuedBill(bill_id=bid, first_seen_at=first, last_attempt_at=last, url="u")


def test_select_due_prefers_fresh_items_and_slows_long_waiters():
    now = datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc).timestamp()
    queue = [
        _q("OLD1", "2026-10-23T00:00:00Z", "2026-12-09T00:15:00Z"),   # 47일, 45분 전 → 늦춤
        _q("OLD2", "2026-11-20T00:00:00Z", "2026-12-08T00:00:00Z"),   # 19일, 25시간 전 → due
        _q("MID", "2026-12-01T00:00:00Z", "2026-12-08T23:00:00Z"),    # 8일, 2시간 전 → due
        _q("NEW", "2026-12-09T00:15:00Z", "2026-12-09T00:15:00Z"),    # 신규 실패 → 우선
    ]
    sel = select_due(queue, now_ts=now, interval_sec=1800, max_per_run=2,
                     fresh_sec=3 * 86400, long_wait_sec=14 * 86400,
                     long_wait_interval_sec=86400)
    assert [q.bill_id for q in sel.selected] == ["NEW", "OLD2"]
    assert sel.deferred_by_interval == 1                            # OLD1
    assert sel.due == 3


def test_select_due_defaults_keep_the_old_order():
    now = datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc).timestamp()
    queue = [_q("B", "2026-12-09T00:00:00Z", "2026-12-08T00:00:00Z"),
             _q("A", "2026-10-01T00:00:00Z", "2026-12-07T00:00:00Z")]
    sel = select_due(queue, now_ts=now, interval_sec=1800, max_per_run=0)
    assert [q.bill_id for q in sel.selected] == ["A", "B"]


# ==========================================================================
# 4. 스크래퍼: 시간예산 소진과 브레이커를 구분한다
# ==========================================================================
def test_scraper_marks_budget_skip_but_not_breaker(tmp_path, monkeypatch):
    from tests.test_assembly_enrich import _AlwaysDown, _Fetcher, _billinfo_response, _detail_page, _post, _scraper_with

    monkeypatch.chdir(tmp_path)
    clock = {"t": 1000.0}
    monkeypatch.setattr("src.scrapers.assembly.time.monotonic", lambda: clock["t"])
    sc = _scraper_with({"detail_budget_sec": 30, "detail_max_consecutive_failures": 0},
                       _Fetcher(_detail_page(), _billinfo_response()))
    first = _post()
    sc.enrich(first)
    assert first.budget_skipped is False
    clock["t"] += 31
    late = _post()
    sc.enrich(late)
    assert late.proposal_status is S.ERROR and late.budget_skipped is True

    down = _scraper_with({"detail_max_consecutive_failures": 2, "detail_budget_sec": 0}, _AlwaysDown())
    posts = [_post() for _ in range(3)]
    for p in posts:
        down.enrich(p)
    assert posts[2].proposal_status is S.ERROR
    assert posts[2].budget_skipped is False                       # 장애는 이월하지 않는다


# ==========================================================================
# 5. 오케스트레이션 — 실제 run() 경로
# ==========================================================================
def test_E1_125_bills_are_split_across_two_runs_without_loss(tmp_path, monkeypatch):
    """2026-12-09 사고 재현: 125건 → 1회차 100건, 2회차 25건. 누락·중복 없음."""
    bills = _fresh_bills(125)
    path = _seed_state(tmp_path, seen=["seed"])

    first = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills)
    assert first.rc == 0
    sent1 = [p.post_id for p in first.news]
    assert sent1 == [b.post_id for b in bills[:100]]
    assert set(_deferred(path)) == {b.post_id for b in bills[100:]}
    assert first.seen == {"seed"} | set(sent1)

    # 2회차: Open API 목록에는 125건이 그대로 있다.
    second = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills)
    assert second.rc == 0
    sent2 = [p.post_id for p in second.news]
    assert sent2 == [b.post_id for b in bills[100:]]
    assert set(sent1).isdisjoint(sent2)
    assert _deferred(path) == {}
    assert second.seen == {"seed"} | {b.post_id for b in bills}
    # 이월분은 목록에서 다시 신규로 잡히지 않는다(collect 의 '이미 아는 ID').
    assert {b.post_id for b in bills[100:]} <= second.assembly.collect_known

    third = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills)
    assert third.digests == []


def test_E2_budget_skipped_bills_are_carried_then_sent_with_detail(tmp_path, monkeypatch):
    bills = _fresh_bills(10)
    skipped = {b.post_id for b in bills[7:]}
    path = _seed_state(tmp_path, seen=["seed"])

    _budget_enrich(monkeypatch, skipped)
    first = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills)
    assert first.rc == 0
    assert [p.post_id for p in first.news] == [b.post_id for b in bills[:7]]
    deferred = _deferred(path)
    assert set(deferred) == skipped
    assert all(v["reason"] == "budget" and v["budget_deferrals"] == 1 for v in deferred.values())
    assert skipped.isdisjoint(first.seen)
    assert first.queue == {}                       # 요청 못 한 의안을 재조회 큐에 넣지 않는다

    _budget_enrich(monkeypatch, set())
    second = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills)
    assert {p.post_id for p in second.news} == skipped
    assert all(p.proposal_status is S.AVAILABLE for p in second.news)
    assert _deferred(path) == {}
    assert skipped <= second.seen


def test_E3_budget_deferral_cap_sends_as_error_and_queues(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed"])
    st = State(path)
    b = _fresh("PRC_X")
    for _ in range(2):
        st.defer_new(ASSEMBLY_SOURCE_KEY, b.post_id, title=b.title, url=b.url, date=b.date,
                     reason="budget", budget_skipped=True)
    st.save()

    _budget_enrich(monkeypatch, {"PRC_X"})
    ctx = _run(tmp_path, monkeypatch, state_path=path, new_assembly=[b])
    assert [p.post_id for p in ctx.news] == ["PRC_X"]
    assert ctx.news[0].proposal_status is S.ERROR
    assert "PRC_X" in ctx.seen
    assert ctx.queue["PRC_X"]["status"] == "error"   # 재조회 큐가 이어받는다
    assert _deferred(path) == {}


def test_E4_mail_failure_changes_nothing(tmp_path, monkeypatch):
    bills = _fresh_bills(105)
    path = _seed_state(tmp_path, seen=["seed"])
    st = State(path)
    st.defer_new(ASSEMBLY_SOURCE_KEY, "PRC_C", title="c", url="https://x/c", date=TODAY.isoformat())
    st.save()
    before = State(path).deferred_new(ASSEMBLY_SOURCE_KEY)

    ctx = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills,
               send_error=RuntimeError("smtp down"))
    assert ctx.rc == 1
    assert _deferred(path) == before
    assert ctx.seen == {"seed"}


def test_E5_dry_run_does_not_touch_state(tmp_path, monkeypatch):
    bills = _fresh_bills(105)
    path = _seed_state(tmp_path, seen=["seed"])
    raw = path.read_text()
    ctx = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills,
               argv_extra=["--dry-run"])
    assert ctx.rc == 0
    assert path.read_text() == raw


def test_E6_only_other_source_leaves_carried_untouched(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed"])
    st = State(path)
    st.defer_new(ASSEMBLY_SOURCE_KEY, "PRC_C", title="c", url="https://x/c", date=TODAY.isoformat())
    st.save()
    ctx = _run(tmp_path, monkeypatch, state_path=path, only=orch.PRESS_KEY,
               new_press=[orch._press("p-new")])
    assert ctx.rc == 0
    assert all(p.source_key != ASSEMBLY_SOURCE_KEY for p in ctx.news)
    assert set(_deferred(path)) == {"PRC_C"}
    assert ASSEMBLY_SOURCE_KEY not in ctx.scrapers


def test_E7_anomaly_keeps_old_protection_and_reports_error(tmp_path, monkeypatch, capsys):
    bills = _fresh_bills(401)
    path = _seed_state(tmp_path, seen=["seed"])
    ctx = _run(tmp_path, monkeypatch, state_path=path, new_assembly=bills)
    assert ctx.rc == 0
    assert len(ctx.news) == 100
    assert _deferred(path) == {}
    assert len(ctx.seen) == 402
    out = capsys.readouterr().out
    assert "::error" in out and "301건" in out


def test_E8_carried_item_already_seen_is_pruned_not_resent(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed", "PRC_DONE"])
    st = State(path)
    st.defer_new(ASSEMBLY_SOURCE_KEY, "PRC_DONE", title="d", url="https://x/d", date=TODAY.isoformat())
    st.save()
    ctx = _run(tmp_path, monkeypatch, state_path=path, new_assembly=[_fresh("PRC_NEW")])
    assert [p.post_id for p in ctx.news] == ["PRC_NEW"]
    assert _deferred(path) == {}


def test_E9_budget_skipped_queue_items_keep_status_and_attempts(tmp_path, monkeypatch):
    path = _seed_state(tmp_path, seen=["seed", "PRC_Q"], queue=[("PRC_Q", OLD)])
    before = State(path).pending_detail(ASSEMBLY_SOURCE_KEY)["PRC_Q"]

    _budget_enrich(monkeypatch, {"PRC_Q"})
    ctx = _run(tmp_path, monkeypatch, state_path=path)
    after = ctx.queue["PRC_Q"]
    assert after["status"] == before["status"] == "pending"
    assert after["attempts"] == before["attempts"]
    assert after["last_attempt_at"] == before["last_attempt_at"]
    assert ctx.updates == []


def test_E10_step_summary_and_warning_are_written(tmp_path, monkeypatch, capsys):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    path = _seed_state(tmp_path, seen=["seed"])
    _run(tmp_path, monkeypatch, state_path=path, new_assembly=_fresh_bills(110))
    text = summary.read_text(encoding="utf-8")
    assert "의안 신규 처리" in text and "| 다음 실행 이월 — 상한 초과 | 10 |" in text
    assert "::warning" in capsys.readouterr().out


def test_E11_notice_reaches_the_email_config(tmp_path, monkeypatch):
    """main 이 채운 안내가 send_digest 에 넘어가는 EmailConfig 에 실린다."""
    from src import main as main_mod

    seen_cfgs = []
    path = _seed_state(tmp_path, seen=["seed"])

    def _send(cfg, posts_by_source, detail_updates_by_source=None):
        seen_cfgs.append(cfg)

    monkeypatch.setenv("SMTP_USER", "s@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "pw")
    monkeypatch.setenv("MAIL_TO", "to@example.com")
    bills = _fresh_bills(103)
    monkeypatch.setattr(main_mod, "build_scraper",
                        lambda src, f: orch._FakeScraper(src.key, src.name, bills))
    monkeypatch.setattr(main_mod, "send_digest", _send)
    monkeypatch.setattr(main_mod, "verify_smtp_login", lambda cfg: None)
    monkeypatch.setattr(main_mod, "summarize_posts", lambda cfg, posts: 0)
    assert main_mod.run(["--state", str(path), "--only", ASSEMBLY_SOURCE_KEY]) == 0
    assert seen_cfgs
    assert "나머지 3건" in seen_cfgs[0].carry_over_notice


# ==========================================================================
# 6. 메일 렌더링
# ==========================================================================
def test_notice_renders_only_with_assembly_posts():
    from src.notifier import build_html, build_text

    notice = "신규 의안이 많아 이번 메일에 100건을 싣고, 나머지 25건은 다음 메일로 이어서 보냅니다."
    bill = _p("B1")
    other = Post(source_key="fss_press", source_name="금감원 · 보도자료", post_id="x",
                 title="t", url="https://e/x")
    with_bill = {"의안정보시스템 · 계류의안": [bill]}
    without = {"금감원 · 보도자료": [other]}
    assert notice in build_text(with_bill, carry_over_notice=notice)
    assert notice in build_html(with_bill, carry_over_notice=notice)
    assert notice not in build_text(without, carry_over_notice=notice)
    assert notice not in build_html(without, carry_over_notice=notice)
    # 안내가 없으면 기존 출력과 같다.
    assert build_text(with_bill) == build_text(with_bill, carry_over_notice="")
