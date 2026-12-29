"""카드의 법령 링크 (계획 pick-sectors U1). 확인한 이름만 열고, 실패해도 메일은 나간다."""
from __future__ import annotations

import logging
from urllib.parse import unquote

import pytest

from src import lawlinks, notifier
from src import main as main_mod
from src.models import ASSEMBLY_SOURCE_KEY, Post
from src.notifier import build_html, build_text
from src.weekly import _item

LABEL = "제목·본문에 나온 법령"


def post(title, body="", n="1", key="fsc_press", **more):
    return Post(key, "금융위 · 보도자료", n, title, f"https://example.org/{n}", "2026-12-24", body, **more)


def labels(text):
    return [link.label for link in lawlinks.find(text)]


@pytest.mark.parametrize("text, expected", [
    ("은행법 일부개정법률안", ["은행법"]),
    ("「은행법」 제34조제1항에 따라", ["은행법 제34조"]),
    ("은행법 제52조의2 위반", ["은행법 제52조의2"]),
    ("은행법상 한도와 보험업법에 따른 한도", ["은행법", "보험업법"]),
    ("금융소비자보호에관한 법률 개정", ["금융소비자 보호에 관한 법률"]),                       # 띄어쓰기가 달라도 같은 이름
    ("은행업감독규정 일부개정고시안", ["은행업감독규정"]),
    ("은행법과 은행법 제34조", ["은행법 제34조"]),                       # 같은 법령은 한 번
])
def test_names_on_the_list_are_read(text, expected):
    assert labels(text) == expected


@pytest.mark.parametrize("text", [
    "은행법인 대출", "은행법인세", "은행법안", "지역은행법 제정 건의", "없는금융법 제3조", "",
    "은행법 시행규칙 개정", "은행업감독규정 시행세칙",                    # 확인하지 않은 하위 규정
])
def test_other_words_and_unlisted_names_are_not_linked(text):
    assert labels(text) == []


def test_part_of_another_act_is_not_read_as_that_act():
    assert "은행법" not in labels("저축은행법 개정, 상호저축은행법, 한국은행법, 한국산업은행법")


def test_a_decree_never_opens_the_act():
    assert "은행법" not in labels("은행법 시행령 제3조, 은행법시행령 개정")


def test_the_address_is_the_first_page_of_the_official_name():
    (link,) = lawlinks.find("자본시장법 제178조의2")
    assert link.label == "자본시장과 금융투자업에 관한 법률 제178조의2"
    assert unquote(link.url) == "https://www.law.go.kr/법령/자본시장과 금융투자업에 관한 법률"
    (rule,) = lawlinks.find("은행업감독규정 제3조")
    assert unquote(rule.url) == "https://www.law.go.kr/행정규칙/은행업감독규정"


def test_every_listed_name_is_found_as_itself():
    for name in lawlinks._KIND:
        assert [link.name for link in lawlinks.find(f"「{name}」 개정")] == [name]
    assert set(lawlinks._SHORT.values()) <= set(lawlinks._KIND)


def test_a_card_shows_three_at_most_title_first_in_both_parts():
    p = post("보험업법 개정", "은행법, 보험업법 제3조, 새마을금고법, 전자금융거래법")
    assert [x.label for x in lawlinks.of(p)] == ["보험업법 제3조", "은행법", "새마을금고법"]
    grouped = {"금융위 · 보도자료": [p]}
    html, text = build_html(grouped), build_text(grouped)
    for part in (html, text):
        assert part.count(LABEL) == 1
        assert part.count("https://www.law.go.kr/") == 3
    assert f"    {LABEL}:\n      보험업법 제3조 (https://www.law.go.kr/" in text


def test_names_are_read_from_the_original_sections_too():
    p = post("행정지도 예고", key="fss_admin_guidance", details=[("내용", "보험업법 제3조에 따른다")])
    assert [x.label for x in lawlinks.of(p)] == ["보험업법 제3조"]


def test_a_post_without_a_listed_name_goes_out_as_before():
    grouped = {"금융위 · 보도자료": [post("2026년 업무계획", "일반 안내")]}
    assert LABEL not in build_html(grouped) and "law.go.kr" not in build_text(grouped)


def test_a_failing_link_never_stops_the_mail_or_the_log(monkeypatch, caplog):
    def boom(_):
        raise RuntimeError("제목 원문")

    monkeypatch.setattr(notifier.lawlinks, "find", boom)
    grouped = {"금융위 · 보도자료": [post("은행법 개정")]}
    for part in (build_html(grouped), build_text(grouped)):
        assert "은행법 개정" in part and LABEL not in part
    main_mod._log_law_links(grouped)
    assert "RuntimeError" in caplog.text and "제목 원문" not in caplog.text


def test_the_run_log_counts_each_post_once(caplog):
    titled, in_body, none = post("은행법 개정", "보험업법", n="1"), post("안내", "보험업법", n="2"), post("안내", n="3")
    bill = post("보험업법 일부개정법률안", n="4", key=ASSEMBLY_SOURCE_KEY)
    with caplog.at_level(logging.INFO, logger=main_mod.log.name):
        main_mod._log_law_links({"가": [titled, in_body, none], "나": [titled, bill]})
    assert "법령 링크: 제목 2건, 본문 1건" in [r.getMessage() for r in caplog.records]


def test_the_weekly_page_opens_the_law_too():
    assert 'href="https://www.law.go.kr/' in _item(post("은행법 개정"))
    assert "law.go.kr" not in _item(post("업무계획"))
