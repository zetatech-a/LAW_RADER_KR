"""src/backlog_guard.py — 일반 소스 과거분 보호장치 단위 테스트(네트워크 없음)."""
from __future__ import annotations

from datetime import date

import pytest

from src.backlog_guard import (
    DEFAULT_MAX_AGE_DAYS,
    DEFAULT_THRESHOLD,
    REASON_NO_BOUNDARY,
    REASON_OVER_THRESHOLD,
    GuardSettings,
    parse_post_date,
    screen,
)
from src.models import Post

TODAY = date(2026, 12, 11)


def _post(pid: str, d: str) -> Post:
    return Post(source_key="s", source_name="s", post_id=pid, title=pid, url=f"http://x/{pid}", date=d)


def test_no_signal_changes_nothing_even_for_old_or_undated_posts():
    posts = [_post("a", "2020-01-01"), _post("b", ""), _post("c", "2026-12-11")]
    r = screen(posts, reached_boundary=True, today=TODAY)
    assert not r.triggered
    assert r.kept == posts and r.dropped == []


def test_no_boundary_keeps_only_recent_posts_in_order():
    posts = [
        _post("new", "2026-12-11"),
        _post("old1", "2026-06-12"),
        _post("edge", "2026-11-27"),   # 정확히 14일 전 → 허용
        _post("past", "2026-11-26"),   # 15일 전 → 오래됨
        _post("nodate", ""),
    ]
    r = screen(posts, reached_boundary=False, today=TODAY)
    assert r.reasons == (REASON_NO_BOUNDARY,)
    assert [p.post_id for p in r.kept] == ["new", "edge"]
    assert [p.post_id for p in r.stale] == ["old1", "past"]
    assert [p.post_id for p in r.undated] == ["nodate"]


def test_over_threshold_triggers_even_when_boundary_reached():
    posts = [_post(f"p{i}", "2026-01-01") for i in range(DEFAULT_THRESHOLD + 1)]
    r = screen(posts, reached_boundary=True, today=TODAY)
    assert r.reasons == (REASON_OVER_THRESHOLD,)
    assert r.kept == [] and len(r.stale) == DEFAULT_THRESHOLD + 1


def test_threshold_is_exclusive():
    posts = [_post(f"p{i}", "2026-01-01") for i in range(DEFAULT_THRESHOLD)]
    assert not screen(posts, reached_boundary=True, today=TODAY).triggered


def test_both_reasons_are_reported():
    posts = [_post(f"p{i}", "2026-12-10") for i in range(DEFAULT_THRESHOLD + 5)]
    r = screen(posts, reached_boundary=False, today=TODAY)
    assert r.reasons == (REASON_NO_BOUNDARY, REASON_OVER_THRESHOLD)
    assert len(r.kept) == DEFAULT_THRESHOLD + 5


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2026-12-11", date(2026, 12, 11)),
        ("2026.12.11", date(2026, 12, 11)),
        ("2026/12/11", date(2026, 12, 11)),
        ("20261211", date(2026, 12, 11)),
        ("2026. 12. 11.", date(2026, 12, 11)),
        ("등록일 2026-1-5", date(2026, 1, 5)),
        ("", None),
        ("어제", None),
        ("2026-13-45", None),
    ],
)
def test_parse_post_date(raw, expected):
    assert parse_post_date(raw) == expected


def test_future_date_is_kept():
    r = screen([_post("f", "2026-12-12")], reached_boundary=False, today=TODAY)
    assert [p.post_id for p in r.kept] == ["f"]


@pytest.mark.parametrize("bad", [0, -3, "x", None, True, 1.5j])
def test_invalid_settings_fall_back_to_defaults(bad):
    s = GuardSettings.from_extra(
        {"backlog_guard_threshold": bad, "backlog_guard_max_age_days": bad}, "s"
    )
    assert s == GuardSettings(DEFAULT_THRESHOLD, DEFAULT_MAX_AGE_DAYS)


def test_settings_override():
    s = GuardSettings.from_extra({"backlog_guard_threshold": 5, "backlog_guard_max_age_days": "30"})
    assert s == GuardSettings(5, 30)
    r = screen(
        [_post(f"p{i}", "2026-11-15") for i in range(6)],
        reached_boundary=True, today=TODAY, settings=s,
    )
    assert r.triggered and len(r.kept) == 6


@pytest.mark.parametrize("key", ["fss_sanction", "better_reply"])
def test_decision_date_sources_get_a_wider_default_window(key):
    s = GuardSettings.from_extra({}, key)
    assert s.max_age_days == 90
    # 제재조치일·회신일이 두 달 전인 글은 이상 신호가 있어도 발송된다.
    r = screen([_post("p", "2026-10-11")], reached_boundary=False, today=TODAY, settings=s)
    assert [p.post_id for p in r.kept] == ["p"]
    # 반년 전(2026-12-11 사고의 과거 글과 같은 나이)은 여전히 막는다.
    r = screen([_post("q", "2026-06-12")], reached_boundary=False, today=TODAY, settings=s)
    assert [p.post_id for p in r.stale] == ["q"]


def test_other_sources_keep_the_14_day_default():
    assert GuardSettings.from_extra({}, "pipc_notice").max_age_days == DEFAULT_MAX_AGE_DAYS == 14
