"""의견 제출 마감 표 (계획 weekly-sector-digest U2). 금감원 두 페이지는 저장한 실제 상세다."""
import ast
from datetime import date, timedelta
from pathlib import Path

import pytest

from src import deadlines, weekly
from src.config import SourceConfig
from src.deadlines import Deadline, read_deadline, read_deadlines
from src.models import Post

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures"
TODAY = date(2026, 12, 24)


def notice(key="fsc_legislation", n="1", day="2026-12-01", title="은행업감독규정 변경예고"):
    return Post(key, "소스", n, title, f"https://example.org/{n}", day)


def fsc(text, **kw):
    return read_deadline(notice(**kw), f'<div class="board-view-wrap"><div class="body">{text}</div></div>')


@pytest.mark.parametrize("key, page, posted, expected", [
    ("fss_rule_amendment", "fss_rule/live/lrgSlno_4405.html", "2026-10-13", date(2026, 11, 23)),
    ("fss_admin_guidance", "fss_admin_guidance/live/seqno_280.html", "2026-10-20", date(2026, 11, 9)),
])
def test_real_fss_pages(key, page, posted, expected):
    found = read_deadline(notice(key, day=posted), (FIXTURES / page).read_text(encoding="utf-8"))
    assert (found.date, found.note) == (expected, "")


@pytest.mark.parametrize("text, expected", [
    ("<b>예고기간</b> : 2026-12-01 ~ 2027-01-10", date(2027, 1, 10)),
    ("예고기간 2026. 12. 1.(화) ~ 12. 21.(월)", date(2026, 12, 21)),
    ("예고기간 '26.12.1. ~ 1.9.", date(2027, 1, 9)),
    ("의견제출기한: 2026년 12월 30일", date(2026, 12, 30)),
    ("이 고시안에 의견이 있는 단체는 2026년 12월 30일(수)까지 다음 사항을 적은 의견서를 제출", date(2026, 12, 30)),
    ("의견제출기간 2026.12.1.부터 12.21.까지", date(2026, 12, 21)),
    ("의견제출기한: 2026.12.1.(화)부터 2027.1.9.(토)까지", date(2027, 1, 9)),
    ("2026년 12월 30일까지 통합입법예고센터를 통하여 온라인으로 의견을 제출", date(2026, 12, 30)),
    ("2026년 12월 30일 18:00까지 의견서를 금융위원회에 제출", date(2026, 12, 30)),
    ("예고기간 2026.12.1 ~ 2026.12.30 … 2026년 12월 30일까지 의견을 제출", date(2026, 12, 30)),
])
def test_fsc_period_and_sentence(text, expected):
    assert fsc(text).date == expected


@pytest.mark.parametrize("text, note", [
    ("첨부파일 참고", "예고기간을 찾지 못함"),
    ("예고기간 2026.12.1. ~ 20일간", "날짜가 여럿이거나 모양이 다름"),
    ("예고기간 2026.12.1.", "날짜가 여럿이거나 모양이 다름"),
    ("예고기간 2026.12.1 ~ 2026.12.21 … 2026년 12월 30일까지 의견을 제출", "날짜가 여럿이거나 모양이 다름"),
    ("의견제출기한 2026.12.1.부터 20일간", "날짜가 여럿이거나 모양이 다름"),
    ("2027년 6월 30일까지 한시 적용하려는 것으로 이에 대해 의견을 듣고자", "예고기간을 찾지 못함"),
    ("2027년 6월 30일까지 한시 적용하려는 것으로 의견을 제출", "예고기간을 찾지 못함"),
    ("의견제출기한 2026-13-45", "날짜가 여럿이거나 모양이 다름"),
    ("의견제출기한 2026-10-01", "마감이 게시일보다 앞섬"),
])
def test_an_uncertain_date_is_not_guessed(text, note):
    found = fsc(text)
    assert (found.date, found.note) == (None, note)
    assert "날짜 확인 필요" in weekly.render([week([found])], TODAY)


def test_the_text_as_written_is_shown_without_the_contact_that_follows():
    form = "<dl><dt>1. 규정의 명칭</dt><dd>가</dd><dt>5. 의견제출시한(도착기준)</dt><dd>공고 후 20일 (담당 홍길동 02-0000-0001)</dd></dl>"
    found = read_deadline(notice("fss_rule_amendment"), form)
    assert (found.date, found.raw) == (None, "공고 후 20일")


def week(found, key="fsc_legislation"):
    return weekly.SourceWeek(key, "소스", True, deadlines=found)


def test_nearest_first_today_kept_past_dropped_unclear_last():
    def row(title, day):
        return Deadline(notice(n=title, title=title), day)
    html = weekly.render([week([row("모름", None), row("먼 글", date(2027, 1, 9)), row("지난 글", date(2026, 12, 23)),
                                row("오늘 글", TODAY)])], TODAY)
    assert "의견 제출 마감 2건" in html and "오늘 마감" in html and "16일 남음" in html
    assert "지난 글" not in html
    assert html.index("오늘 글") < html.index("먼 글") < html.index("모름")
    assert "의견 제출 마감" not in weekly.render([week([], key="fsc_press")], TODAY)


class Site:
    def __init__(self, posts, page="의견제출기한 2026-12-27"):
        self.posts, self.page, self.opened = posts, page, []

    def fetch_list(self, limit, page=1):
        return self.posts if page == 1 else []

    def open_page(self, post):
        self.opened.append(post.post_id)
        if isinstance(self.page, Exception):
            raise self.page
        return self.page


def collect(site, key="fsc_legislation"):
    source = SourceConfig(key=key, name=key, type="x", list_url="https://example.org")
    return weekly.collect([source], lambda _: site, today=TODAY, limit=30, max_pages=3)


def ago(days):
    return (TODAY - timedelta(days=days)).isoformat()


def test_posted_twenty_days_ago_and_due_in_three_days_is_listed():
    site = Site([notice(n="새 글", day=ago(1)), notice(n="20일 전", day=ago(20)), notice(n="너무 오래", day=ago(61))])
    weeks = collect(site)
    assert site.opened == ["새 글", "20일 전"]
    assert [p.post_id for p in weeks[0].posts] == ["새 글"]  # 업권 목록은 그대로 7일이다
    html = weekly.render(weeks, TODAY)
    assert "의견 제출 마감 2건" in html and "3일 남음" in html and "새 글 1건" in html


def test_a_notice_without_a_posting_date_is_opened_too():
    assert collect(Site([notice(n="날짜 없음", day="")]))[0].deadlines[0].date == date(2026, 12, 27)


def test_other_sources_are_never_opened():
    site = Site([notice("fsc_press", day=ago(1))])
    assert collect(site, "fsc_press")[0].deadlines == [] and site.opened == []


def test_detail_requests_are_capped_and_a_dead_site_is_not_asked_again_and_again():
    posts = [notice(n=str(n)) for n in range(40)]
    site = Site(posts)
    found = read_deadlines(posts, site.open_page)
    assert len(site.opened) == deadlines.MAX_DETAILS == 30
    assert len(found) == 40 and found[-1].note == "상세를 열지 않음"
    dead = Site(posts, ConnectionError("https://example.org/?KEY=secret"))
    found = read_deadlines(posts, dead.open_page)
    assert len(dead.opened) == deadlines.MAX_FAILURES and len(found) == 40
    assert found[0].note == "상세를 열지 못함(ConnectionError)"


def test_no_mail_no_state_no_ai():
    tree = ast.parse((ROOT / "src/deadlines.py").read_text(encoding="utf-8"))
    used = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level}
    assert used == {"backlog_guard", "models", "scrapers.fss_admin_guidance", "scrapers.fss_rule"}


def test_the_live_reader_opens_only_the_page_itself():
    asked = []

    class FakeFetcher:
        def get(self, url, referer=None):
            asked.append((url, referer))
            return "page"

        def text(self, resp):
            return resp

    source = SourceConfig(key="fsc_legislation", name="x", type="fsc_board", list_url="https://example.org/list")
    assert weekly._LiveLists(source, FakeFetcher()).open_page(notice()) == "page"
    assert asked == [("https://example.org/1", "https://example.org/list")]
