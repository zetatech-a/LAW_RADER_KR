"""한 주 글을 업권별로 묶은 HTML (계획 weekly-sector-digest U1). 목록은 모두 가짜 응답이다."""
import ast
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from src import sectors, weekly
from src.config import SourceConfig, load_config
from src.deadlines import Deadline
from src.models import Post
from src.sectors import SECTORS, classify

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / "tests/fixtures/synthetic/weekly_posts.json"
TODAY = date(2026, 12, 24)


@pytest.mark.parametrize("title, sectors", [
    ("대부업 등의 등록 및 금융이용자 보호에 관한 법률 시행령", ("대부",)),
    ("불법 대부 광고 차단", ("대부",)),
    ("대부분의 금융회사가 참여", ()),
    ("불법 대부분 근절", ()),
    ("국유재산 대부료 감면", ()),
    ("은행 가계대출 관리 방안", ("은행",)),
    ("저축은행 건전성 현황", ("저축은행",)),
    ("은행·저축은행 예금보호", ("은행", "저축은행")),
    ("농협은행 검사결과", ("은행",)),
    ("농협·수협 조합 연체율", ("상호금융",)),
    ("학점은행제, 혈액은행, 인체유래물은행", ()),
    ("한국은행법 일부개정법률안", ()),
    ("보험업감독규정 일부개정고시안", ("보험",)),
    ("자동차보험 제도 개선", ("보험",)),
    ("국민건강보험법 일부개정법률안", ()),
    ("고용보험 및 산업재해보상보험의 보험료징수 등에 관한 법률", ()),
    ("예금보험공사 사장 공모", ()),
    ("「온투업권 스탁론 리스크 관리 방안」 연장 예고", ("온라인투자연계금융",)),
    ("온라인투자연계금융업 감독규정", ("온라인투자연계금융",)),
    ("증권사의 사모 신기술사업투자조합 투자 권유", ("금융투자", "여신전문")),
    ("전자금융거래법 일부개정법률안", ("전자금융",)),
    ("가상자산사업자 신고 현황", ("가상자산",)),
    ("개인정보 보호법 시행령", ("개인정보",)),
    ("", ()),
])
def test_sector_words(title, sectors):
    assert classify(title) == sectors


def test_every_planned_sector_is_known():
    assert SECTORS == ("대부", "은행", "저축은행", "상호금융", "보험", "금융투자", "여신전문",
                       "온라인투자연계금융", "전자금융", "가상자산", "개인정보")


class Pages:
    """쪽마다 (제목, 날짜) 목록을 돌려주고 부른 쪽을 기록한다. 예외가 들어 있으면 던진다."""

    def __init__(self, *pages, key="fsc_press"):
        self.pages, self.key, self.asked = pages, key, []

    def fetch_list(self, limit, page=1):
        self.asked.append(page)
        if page > len(self.pages):
            return []
        if isinstance(self.pages[page - 1], Exception):
            raise self.pages[page - 1]
        return [Post(self.key, "소스", title, title, "https://example.org/" + title, day)
                for title, day in self.pages[page - 1]]


def source(key="fsc_press", **kw):
    return SourceConfig(key=key, name=key, type="x", list_url="https://example.org", **kw)


def read(pages, key="fsc_press", max_pages=10):
    return weekly.read_source(source(key), pages, today=TODAY, limit=30, max_pages=max_pages)


def day(ago):
    return (TODAY - timedelta(days=ago)).isoformat()


def test_seven_days_back_is_in_and_eight_is_out():
    pages = Pages([("오늘", day(0)), ("경계", day(7).replace("-", ".")), ("밖", day(8))], [("더 옛날", day(20))])
    week = read(pages)
    assert [p.title for p in week.posts] == ["오늘", "경계"]
    assert pages.asked == [1, 2]  # 기간 안의 글이 없는 쪽에서 멈춘다
    assert (week.received, week.problem) == (True, "")


def test_a_pinned_notice_on_every_page_neither_repeats_nor_hides_the_rest():
    pinned = ("고정 공지", day(1))
    pages = Pages([pinned, ("가", day(2))], [pinned, ("나", day(3))], [pinned, ("다", day(30))], [pinned, ("라", day(40))])
    assert [p.title for p in read(pages).posts] == ["고정 공지", "가", "나"]
    assert pages.asked == [1, 2, 3]


def test_a_bill_listed_long_after_it_was_proposed_is_not_dropped_silently():
    late = [("늦게 오른 의안", day(9)), ("은행법 개정안", day(2)), ("지난 의안", day(12))]
    week = read(Pages(late, key="assembly_bill"), "assembly_bill")
    assert [p.title for p in week.posts] == ["은행법 개정안"]
    assert "1건" in week.problem and "제안일" in week.problem
    assert week.problem in weekly.render([week], TODAY)
    # 제안일 순서대로면 경고가 없다. 고정 공지가 맨 위에 오는 다른 소스도 마찬가지다.
    assert read(Pages(late[1:], key="assembly_bill"), "assembly_bill").problem == ""
    assert read(Pages(late)).problem == ""


def test_the_page_says_bills_are_counted_by_the_day_they_were_proposed():
    bills = weekly.SourceWeek("assembly_bill", "계류의안", True)
    assert "제안일 기준" in weekly.render([bills], TODAY)
    assert "제안일 기준" not in weekly.render([weekly.SourceWeek("fsc_press", "x", True)], TODAY)


def test_a_page_without_dates_is_shown_and_does_not_read_the_whole_board():
    pages = Pages([("날짜 없음", ""), ("이상함", "어제")], [("뒤쪽", day(1))])
    week = read(pages)
    assert [p.title for p in week.undated] == ["날짜 없음", "이상함"]
    assert pages.asked == [1]


def test_a_sanction_decided_a_month_ago_does_not_disappear():
    for key, kept in (("fss_sanction", ["제재"]), ("better_reply", ["제재"]), ("fss_press", [])):
        week = read(Pages([("제재", day(30)), ("오래된 제재", day(91))], key=key), key)
        assert [p.title for p in week.posts] == kept
    html = weekly.render([weekly.SourceWeek("fss_sanction", "제재", True, posts=[
        Post("fss_sanction", "제재", "1", "가나은행 제재", "https://example.org/1", day(30))])], TODAY)
    assert "결정일 기준 최근 90일) 1건" in html and "가나은행 제재" in html
    assert "새 글 0건" in html  # 이번 주 글로 세지 않는다


@pytest.mark.parametrize("pages, received, problem", [
    ([ConnectionError("https://example.org/?KEY=secret")], False, "목록 수집 실패(ConnectionError)"),
    ([[]], False, "목록 0건"),
    ([[("가", day(1))], TimeoutError()], True, "2쪽에서 끊김(TimeoutError)"),
])
def test_a_source_that_was_not_read_to_the_end_says_why(pages, received, problem):
    week = read(Pages(*pages))
    assert (week.received, week.problem) == (received, problem)
    html = weekly.render([week], TODAY)
    assert problem in html and "secret" not in html


def test_the_page_limit_is_kept_and_told():
    pages = Pages(*[[(f"{n}", day(1))] for n in range(9)])
    week = read(pages, max_pages=3)
    assert pages.asked == [1, 2, 3] and "3쪽까지만 읽음" in week.problem


def test_one_failing_source_does_not_stop_the_others_and_a_disabled_one_is_not_asked():
    asked = []

    def build(src):
        asked.append(src.key)
        if src.key == "a":
            raise ValueError("no parser")
        return Pages(RuntimeError()) if src.key == "b" else Pages([("은행 소식", day(1))], key=src.key)

    weeks = weekly.collect([source("a"), source("b"), source("off", enabled=False), source("c")], build,
                           today=TODAY, limit=30, max_pages=2)
    assert asked == ["a", "b", "c"]
    assert [w.received for w in weeks] == [False, False, True]
    assert "은행 소식" in weekly.render(weeks, TODAY)


def test_outside_text_is_escaped_and_only_web_links_are_links():
    post = Post("fsc_press", "<i>소스</i>", "1", "<script>은행</script>", "javascript:alert(1)", day(0))
    html = weekly.render([weekly.SourceWeek("fsc_press", "x", True, posts=[post])], TODAY)
    assert "<script" not in html and "<i>" not in html and "javascript:" not in html
    assert "&lt;script&gt;은행" in html


def test_chosen_sectors_keep_their_posts_and_every_post_without_a_sector():
    def post(n, title, ago=1, key="fsc_press"):
        return Post(key, "소스", str(n), title, f"https://example.org/{n}", day(ago) if ago is not None else "")

    old_bank, past_bank = post(6, "은행업감독규정 예고", 30), post(7, "은행법 시행령 예고", 50)
    lending = post(8, "대부업법 시행령 예고", 30)
    week = weekly.SourceWeek(
        "fsc_legislation", "예고", True,
        posts=[post(1, "대부업 점검"), post(2, "은행 점검"), post(3, "설명회 개최"), post(4, "대부업·보험 점검")],
        undated=[post(5, "보험 소식", None), post(9, "채용 안내", None)],
        deadlines=[Deadline(old_bank, TODAY), Deadline(past_bank, TODAY - timedelta(days=1)), Deadline(lending, TODAY)])
    html = weekly.render([week], TODAY, ("대부",))
    for title in ("대부업 점검", "설명회 개최", "대부업·보험 점검", "채용 안내", "대부업법 시행령 예고"):
        assert title in html
    for title in ("은행 점검", "보험 소식", "은행업감독규정 예고", "은행법 시행령 예고", "<h2>보험"):
        assert title not in html
    # 은행 점검·보험 소식·아직 남은 은행업감독규정 예고. 마감이 지난 예고는 원래 나오지 않아 세지 않는다.
    assert "고른 업권: <b>대부</b>. 다른 업권의 글 3건은 뺐고" in html
    assert "고른 업권" not in weekly.render([week], TODAY)


def test_a_source_with_a_fixed_sector_is_judged_like_the_mail_card():
    week = weekly.SourceWeek("pipc_press", "개인정보위", True, posts=[
        Post("pipc_press", "개인정보위", "1", "위원회 회의 결과", "https://example.org/1", day(1))])
    assert "위원회 회의 결과" in weekly.render([week], TODAY, ("개인정보",))
    assert "위원회 회의 결과" not in weekly.render([week], TODAY, ("은행",))


def test_an_unknown_sector_stops_and_names_the_known_ones(tmp_path, capsys):
    out = tmp_path / "weekly.html"
    for value in ("대부,코인", " , "):
        with pytest.raises(SystemExit) as stop:
            weekly.main(["--posts", str(SAVED), "--out", str(out), "--sectors", value])
        assert stop.value.code == 2 and "저축은행, 상호금융" in capsys.readouterr().err
    assert not out.exists()


def test_the_command_takes_sectors_in_any_order(tmp_path):
    saved = json.loads(SAVED.read_text(encoding="utf-8"))
    code, html = _run(tmp_path, saved, "--sectors", "저축은행, 대부")
    assert code == 0
    assert "고른 업권: <b>대부, 저축은행</b>" in html
    assert re.findall(r"<h2>(.*?)</h2>", html)[:3] == ["의견 제출 마감 1건", "대부 1건", "저축은행 1건"]


def _run(tmp_path, saved, *options):
    posts, out = tmp_path / "posts.json", tmp_path / "weekly.html"
    posts.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    code = weekly.main(["--config", str(ROOT / "config.yaml"), "--posts", str(posts), "--out", str(out),
                        "--today", TODAY.isoformat(), *options])
    return code, out.read_text(encoding="utf-8")


def test_the_command_writes_a_page_and_fails_when_too_few_sources_answer(tmp_path):
    saved = json.loads(SAVED.read_text(encoding="utf-8"))
    code, html = _run(tmp_path, saved)
    assert code == 0
    heads = re.findall(r"<h2>(.*?)</h2>", html)
    assert heads[:5] == ["의견 제출 마감 4건", "대부 1건", "은행 1건", "저축은행 1건", "상호금융 1건"]
    assert "업권을 읽지 못한 글 1건" in heads and "날짜를 읽지 못한 글 1건" in heads
    assert "국민건강보험법" not in html and "업권을 읽지 못한 계류의안 1건" in html
    assert "지난달 보도자료" not in html
    assert "개인정보위 · 공지사항: 목록 0건" in html
    few = {k: saved[k] for k in list(saved)[:7]}
    code, html = _run(tmp_path, few)
    assert code == 1 and "목록을 받은 소스 7/" in html


def test_no_mail_no_state_no_ai_and_no_attachments():
    tree = ast.parse((ROOT / "src/weekly.py").read_text(encoding="utf-8"))
    used = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level}
    assert used == {"backlog_guard", "config", "deadlines", "fetcher", "lawlinks", "models", "scrapers", "sectors"}
    called = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not called & {"enrich", "download", "collect"}


def test_every_enabled_source_builds_and_decision_sources_exist():
    keys = {s.key for s in load_config(ROOT / "config.yaml").sources}
    assert set(weekly.DECISION_DAYS) <= keys and set(sectors._SOURCE_SECTORS) <= keys
