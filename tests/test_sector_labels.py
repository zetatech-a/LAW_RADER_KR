"""매일 메일의 업권 표시 (계획 weekly-sector-digest U3). 표시만 붙고 글·순서는 그대로다."""
import re

import pytest

from src import notifier
from src.models import Post
from src.notifier import build_html, build_text

LABEL = "업권(제목 기준): "


def post(title, key="fsc_press", n="1"):
    return Post(key, "금융위 · 보도자료", n, title, f"https://example.org/{n}", "2026-12-24")


def both(*posts):
    grouped = {"금융위 · 보도자료": list(posts)}
    return build_html(grouped), build_text(grouped)


def test_the_sector_is_shown_in_both_parts():
    for part in both(post("대부업자와 은행의 채무조정")):
        assert LABEL + "대부, 은행" in part


def test_a_source_with_a_fixed_sector_is_labelled_without_the_word_in_the_title():
    for part in both(post("제12회 전체회의 결과", key="pipc_press")):
        assert LABEL + "개인정보" in part


def test_an_unread_title_goes_out_exactly_as_before():
    for part in both(post("2026년 업무계획")):
        assert "업권" not in part and "2026년 업무계획" in part


def test_only_the_label_differs_and_order_and_count_stay(monkeypatch):
    posts = [post("은행 건전성", n="a"), post("업무계획", n="b"), post("보험 제도 개선", n="c")]
    html, text = both(*posts)
    monkeypatch.setattr(notifier, "sectors_of", lambda p: ())
    plain_html, plain_text = both(*posts)
    assert re.sub(r"<div style='[^']*'>업권\(제목 기준\)[^<]*</div>", "", html) == plain_html
    assert "\n".join(x for x in text.split("\n") if LABEL not in x) == plain_text
    assert html.count(LABEL) == text.count(LABEL) == 2


@pytest.mark.parametrize("error", [RuntimeError("제목 원문"), KeyError("x"), TypeError()])
def test_a_failing_classifier_never_stops_the_mail(monkeypatch, caplog, error):
    def boom(_):
        raise error

    monkeypatch.setattr(notifier, "sectors_of", boom)
    for part in both(post("은행 건전성")):
        assert "은행 건전성" in part and LABEL not in part
    assert type(error).__name__ in caplog.text and "제목 원문" not in caplog.text


def test_bill_updates_are_labelled_too():
    bill = post("보험업법 일부개정법률안", key="assembly_bill")
    updates = {"의안정보시스템 · 계류의안": [bill]}
    assert LABEL + "보험" in build_html({}, updates) and LABEL + "보험" in build_text({}, updates)
