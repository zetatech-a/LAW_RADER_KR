"""지난주 정리 메일 (계획 all-sector-digest-mail U1). 목록과 장부는 모두 가짜다."""
import ast
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from src import digest, digest_days, digest_mail, ledger
from src.deadlines import Deadline
from src.digest import Period, Told, last_week, monday_of, send_day
from src.digest_kinds import ENACTED, NOTICE, OTHER, PLAN, REPLY, SANCTION, kind_of
from src.models import Post
from src.weekly import SourceWeek

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / "tests/fixtures/synthetic/weekly_posts.json"
MONDAY = date(2027, 1, 11)            # 보내는 날. 지난주는 1-4 ~ 1-10
NAMES = {"pipc_press": "개인정보위 · 보도자료", "fss_rule_amendment": "금감원 · 세칙 제·개정 예고", "fsc_press": "금융위 · 보도자료", "fss_press": "금감원 · 보도자료", "fss_sanction": "금감원 · 검사결과 제재",
         "better_reply": "금융규제포털 · 회신사례", "fsc_legislation": "금융위 · 입법예고/규정변경예고",
         "assembly_bill": "의안정보시스템 · 계류의안", "fss_mgmt_notice": "금감원 · 경영유의사항 등 공시"}


def post(key, title, day, n=None):
    n = n or title
    return Post(key, NAMES[key], n, title, f"https://example.org/{key}/{n}", day)


def kst(day, clock="10:07"):
    return datetime.fromisoformat(f"{day}T{clock}:00+09:00")


def told(*rows, began="2026-12-28"):
    """(글, 처음 알린 KST 날, 시각) 으로 만든 장부."""
    at = {(p.source_key, p.post_id): kst(day, clock) for p, day, clock in rows}
    return Told(at, {(p.source_key, p.post_id): p.date for p, _, _ in rows}, date.fromisoformat(began))


def make(posts, told_=None, today=MONDAY, deadlines=(), problems=(), undated=()):
    lists = {}
    for p in posts:
        lists.setdefault(p.source_key, SourceWeek(p.source_key, p.source_name, True)).posts.append(p)
    weeks = [*lists.values(), *(SourceWeek(k, k, problem=w) for k, w in problems)]
    weeks[0].deadlines = list(deadlines)
    weeks[0].undated = list(undated)
    return digest.build(weeks, told_ or told(), today)


# --- 보내는 날 ----------------------------------------------------------------

def test_the_eight_closed_mondays_of_2027_move_to_the_next_working_day():
    mondays = [date(2027, 1, 4) + timedelta(weeks=n) for n in range(52)]
    moved = {m.isoformat(): send_day(m).isoformat() for m in mondays if send_day(m) != m}
    assert moved == {
        "2027-02-08": "2027-02-10", "2027-03-01": "2027-03-02", "2027-05-03": "2027-05-04", "2027-07-19": "2027-07-20",
        "2027-08-16": "2027-08-17", "2027-10-04": "2027-10-05", "2027-10-11": "2027-10-12", "2027-12-27": "2027-12-28"}


def test_a_moved_mail_still_covers_monday_to_sunday():
    assert last_week(date(2027, 2, 10)) == last_week(date(2027, 2, 8)) == Period(date(2027, 2, 1), date(2027, 2, 7))


def test_a_year_without_a_holiday_table_warns_and_keeps_monday(caplog):
    digest_days._closed.cache_clear()
    assert send_day(date(2031, 1, 6)) == date(2031, 1, 6)
    assert "2031년 공휴일 표가 없어" in caplog.text


# --- 어느 주의 글인가 -----------------------------------------------------------

def test_a_sanction_decided_earlier_and_a_bill_listed_later_come_in_the_week_they_were_told():
    sanction = post("fss_sanction", "가나은행", "2026-12-22")
    bill = post("assembly_bill", "은행법 일부개정법률안", "2027-01-01")   # 금요일 제안, 월요일 아침 목록
    book = told((sanction, "2027-01-06", "11:07"), (bill, "2027-01-04", "09:12"))
    assert {e.title for e in make([sanction, bill], book).entries} == {"가나은행", "은행법 일부개정법률안"}
    assert make([sanction, bill], book, today=date(2027, 1, 4)).entries == []
    assert make([sanction, bill], book, today=date(2027, 1, 18)).entries == []


def test_a_decision_not_told_yet_waits_for_the_next_mail():
    assert make([post("better_reply", "[법령해석] 은행 문의", "2027-01-08")]).entries == []


def test_a_post_told_after_the_mail_went_out_moves_to_the_next_week():
    weekend = post("fss_press", "일요일 글", "2027-01-10")
    late = post("fss_press", "늦게 오른 글", "2027-01-08")
    book = told((weekend, "2027-01-11", "09:12"), (late, "2027-01-12", "13:07"))
    assert [e.title for e in make([weekend, late], book).entries] == ["일요일 글"]
    assert [e.title for e in make([weekend, late], book, today=date(2027, 1, 18)).entries] == ["늦게 오른 글"]


@pytest.mark.parametrize("key", ["fss_press", "fss_sanction", "assembly_bill"])
def test_every_told_post_belongs_to_exactly_one_week_and_was_listed_by_then(key):
    first = date(2027, 1, 25)          # 2-8(설 연휴)로 옮긴 주까지 지난다
    for posted in range(21):
        for delay in range(18):
            day, seen = first + timedelta(days=posted), first + timedelta(days=posted + delay)
            if seen.weekday() > 4:      # 운영 수집은 평일에만 돈다
                continue
            p = post(key, "글", day.isoformat())
            for clock in ("09:12", "17:55"):
                belongs = told((p, seen.isoformat(), clock)).day_of(key, p.post_id, p.date)
                mail = send_day(monday_of(belongs) + timedelta(days=7))
                assert belongs in last_week(mail)
                assert kst(seen, clock) <= kst(mail, "09:30")


def test_before_the_ledger_only_the_date_is_known_and_the_mail_says_so():
    old = post("fss_sanction", "가나은행", "2026-12-22")
    made = make([old], today=date(2026, 12, 28))
    assert [e.title for e in made.entries] == ["가나은행"]
    assert "발송 기록이 2026. 12. 28.(월)에 시작되어" in digest_mail.text(made)
    assert "발송 기록이" not in digest_mail.text(make([post("fsc_press", "글", "2027-01-05")]))


def test_the_ledger_file_is_read_without_the_posts_that_were_held_back(tmp_path):
    held, cap, sent = (post("fss_press", t, "2027-01-05") for t in ("옛 글", "상한 넘은 글", "보낸 글"))
    ledger.append(tmp_path, [sent], [(held, ledger.REASON_BACKLOG), (cap, ledger.REASON_CAP)],
                  now=datetime(2027, 1, 5, 16, tzinfo=timezone.utc))
    ledger.mark_lists(tmp_path, ["fss_press"], [], now=datetime(2027, 1, 5, tzinfo=timezone.utc))
    book = Told.read(tmp_path)
    assert set(book.at) == {("fss_press", "상한 넘은 글"), ("fss_press", "보낸 글")}
    assert book.began == date(2027, 1, 6)          # KST 날짜
    assert Told.read(tmp_path / "없음") == Told({}, {}, None)


def test_a_told_post_that_is_gone_from_the_list_is_counted():
    here, gone = post("fsc_press", "있는 글", "2027-01-05"), post("fsc_press", "지워진 글", "2027-01-05")
    unread = post("fss_press", "목록을 못 받은 소스의 글", "2027-01-05")
    made = make([here], told(*((p, "2027-01-05", "10:07") for p in (here, gone, unread))))
    assert made.lost == 1 and "1건은 기관 목록에서 다시 찾지 못했습니다" in digest_mail.text(made)


# --- 담는 방식 ----------------------------------------------------------------

def test_a_press_release_of_two_agencies_is_one_item_with_two_links():
    made = make([post("fsc_press", "은행권 대출 관리 방안 발표", "2027-01-05", "1"),
                 post("fss_press", "은행권 대출 관리방안 발표", "2027-01-05", "2"),
                 post("fss_press", "참고", "2027-01-05", "3"), post("fsc_press", "참고", "2027-01-05", "4")])
    assert sorted(len(e.posts) for e in made.entries) == [1, 1, 2]     # 짧은 제목은 묶지 않는다
    html = digest_mail.html(made)
    assert "https://example.org/fsc_press/1" in html and "https://example.org/fss_press/2" in html
    assert "새 글 3건 (기관이 함께 낸 1건은 묶음)" in html


def test_the_order_is_dates_then_changes_then_every_post_by_sector():
    notice = post("fsc_legislation", "보험업감독규정 규정변경예고", "2027-01-05")
    made = make([post("fsc_press", "은행 대출 관리 방안", "2027-01-07"),
                 post("fsc_press", "은행·보험·저축은행 건전성 강화", "2027-01-04"), notice,
                 post("fsc_press", "은행 통계 공표", "2027-01-06"), post("fsc_press", "설명회", "2027-01-06")],
                deadlines=[Deadline(notice, date(2027, 1, 20)), Deadline(notice, date(2027, 2, 20))])
    text = digest_mail.text(made)
    heads = re.findall(r"^(?:■|\[).*", text, re.M)
    assert heads == ["■ 다가오는 날짜", "■ 규정·방안 3건", "■ 지난주 글 전체", "[은행] 3", "[저축은행] 1",
                     "[보험] 2", "[업권 이름이 없는 글] 1"]
    picked = text.split("■")[2]
    assert picked.index("은행·보험·저축은행") < picked.index("은행 대출 관리 방안")   # 여러 업권이 먼저
    assert "은행 통계 공표" not in picked
    assert "1. 20. 의견 마감" in text and "그 뒤에 마감하는 예고가 1건 더" in text
    html = digest_mail.html(made)
    assert html.index("다가오는 날짜") < html.index("규정·방안 3건") < html.index("지난주 글 전체")
    for title in ("설명회", "은행 통계 공표", "보험업감독규정 규정변경예고"):
        assert title in html and title in text


def test_only_named_sectors_are_marked():
    html = digest_mail.html(make([post("fsc_press", "은행·보험 규제 개선", "2027-01-05")]))
    strip = re.search(r'<div style="margin:3px 0[^>]*>(.*?)</div>', html)[1]
    assert re.findall(r"<b [^>]*>(.*?)</b>", strip) == ["은행", "보험"]
    assert "적용되지 않는다는 뜻은 아닙니다" in html


def test_sanctions_share_one_line_and_say_which_date_they_show():
    rows = [post("fss_sanction", name, "2026-12-22") for name in ("가나은행", "다라은행")]
    made = make(rows, told(*((p, "2027-01-06", "10:07") for p in rows)))
    html = digest_mail.html(made)
    assert html.count("검사결과 제재:") == 1 and html.count("결정일 12. 22.") == 2


def test_bills_without_a_sector_are_only_counted():
    bills = [post("assembly_bill", t, "2027-01-05") for t in ("은행법 일부개정법률안", "국민건강보험법 일부개정법률안")]
    made = make(bills, told(*((p, "2027-01-06", "09:12") for p in bills)))
    text = digest_mail.text(made)
    assert "은행법 일부개정법률안" in text and "국민건강보험법" not in text and "계류의안 1건은 건수만" in text


def test_what_could_not_be_read_is_told_first():
    made = make([post("fsc_press", "글", "2027-01-05")], problems=[("pipc_notice", "목록 0건")],
                undated=[post("fsc_press", "날짜 없는 글", "")])
    for shown in (digest_mail.html(made), digest_mail.text(made)):
        assert shown.index("pipc_notice: 목록 0건") < shown.index("다가오는 날짜")
        assert "알 수 없는 글 1건은 싣지 않았습니다" in shown and "날짜 없는 글" not in shown


def test_outside_text_is_escaped_and_only_web_links_are_links():
    bad = Post("fsc_press", "<i>금융위</i>", "1", "<script>은행</script> 개선", "javascript:alert(1)", "2027-01-05")
    html = digest_mail.html(make([bad]))
    assert "<script" not in html and "<i>" not in html and "javascript:" not in html and "&lt;script&gt;은행" in html


def test_no_sentence_says_what_a_sector_must_do():
    shown = digest_mail.text(make([post("fsc_press", "은행 규제 개선", "2027-01-05")]))
    assert not re.search(r"대응이 필요|준수해야|적용됩니다|적용된다", shown)
    assert "법률 자문이나 해석이 아니며" in shown


def test_a_busy_week_stays_under_the_size_where_gmail_cuts_the_mail():
    posts = [post("fss_press" if n % 2 else "fsc_press", f"은행·보험 제{n}차 금융시장 안정과 소비자 보호를 위한 제도 개선 방안 발표", "2027-01-05")
             for n in range(60)]
    assert len(digest_mail.html(make(posts)).encode()) < 102_000


@pytest.mark.parametrize("key, title, kind", [
    ("fsc_legislation", "보험업감독규정 시행 방안", NOTICE),
    ("better_reply", "[법령해석] 은행 시행일 문의", REPLY),
    ("fss_sanction", "가나은행", SANCTION),
    ("fsc_press", "「은행법」 개정안 국회 본회의 통과", ENACTED),
    ("fsc_press", "보험업법 시행령 개정안 국무회의 의결", ENACTED),
    ("fsc_press", "부동산 PF 한시적 규제 완화 연장", ENACTED),
    ("fsc_press", "보험업감독업무시행세칙 정비 추진", PLAN),
    ("fsc_press", "새 제도 시행 방안 논의", PLAN),
    ("fsc_press", "금융위원회 인사보도", OTHER),
    ("fsc_press", "가계대출 동향", OTHER),
    ("pipc_press", "가나다에 과징금 부과 의결", OTHER),
])
def test_kinds_come_from_the_source_and_the_title(key, title, kind):
    assert kind_of(post(key, title, "2027-01-05")) == kind


# 2026-12-21~27 에 금융위·금감원·개인정보위가 낸 보도자료의 실제 제목
@pytest.mark.parametrize("title, kind", [
    ("새도약기금 대부업권 참여를 확대하여 지원의 사각지대를 해소하겠습니다.", PLAN),
    ("제6차 「생산적 금융 협의체」 개최 - 지주, 보험, 증권, 정책금융과 ’26년 추진 경과, ’27년 계획 등 논의", PLAN),
    ("금투산업 모험자본 공급 활성화를 위해 모험자본 의무규제를 합리적으로 개선합니다", PLAN),
    ("에이전트에 일 맡겨도 내 개인정보는 안전하게 개인정보위, ｢에이전틱 AI 개인정보 처리 안내서｣ 발간", PLAN),
    ("「개인정보 다크패턴 사례집」 초안 공개 및 의견수렴", PLAN),
    ("개인정보위, 공공‧민간 CPO와 함께 개인정보 유출 대응체계 강화 나선다", PLAN),
    ("세계적 수준의 자금세탁방지 체계를 구축하고, 민생침해범죄에 대한 대응 역량을 강화해 나가겠습니다", PLAN),
    ("소비자 의견을 반영하여 금융상품 비교공시시스템을 개선하겠습니다", PLAN),
    ("K-IFRS 제1118호 시행에 대비하여 실무 적용지원 자료와 주석공시 사례를 안내합니다.", OTHER),
    ("’26년 4분기 혁신금융서비스 지정 정기신청 개시", OTHER),
    ("부실징후기업의 신속하고 효율적인 정상화를 지원하는 워크아웃 제도가 공백기간 없이 운영됩니다.", OTHER),
    ("27년부터 저축은행, 카드, 캐피탈社도 복지 위기 가구 발굴 함께 나선다", OTHER),
    ("개인정보위, 안전조치 의무 위반한 델인터내셔널에 6억 3,400만 원 과징금 부과", OTHER),
    ("공정위‧금융위‧국세청‧금감원, 민생침해 불법행위 공동대응을 위한 MOU 체결", OTHER),
    ("퇴직공무원 전문성으로 개인정보 지킨 10개월, ‘개인정보 안전 지킴이’ 해단식 개최", OTHER),
    ("이억원 금융위원장, 포용금융을 확산하는 ‘사람 살리는 금융’ 릴레이 캠페인 동참", OTHER),
    ("제4회 ‘금융위人상’, 혁신적인 성과에 파격포상", OTHER),
    ("2026년 D-테스트베드 시상식 및 현장 간담회 개최", OTHER),
    ("금융위원회 인사보도(금정국장)", OTHER),
    ("최근 민원사례로 알아보는 생명보험 가입유지시 유의사항", OTHER),
])
def test_kinds_of_real_december_titles(title, kind):
    assert kind_of(post("fsc_press", title, "2026-12-22")) == kind


# --- 지난달과 첫 월요일 합본 ------------------------------------------------------

FIRST = date(2027, 2, 1)              # 첫 월요일. 지난달은 1월, 지난주는 1-25 ~ 1-31
RULE = "업무보고서와 경영공시의 손익 표시 방식을 새 회계기준에 맞추어 고친다. " * 3


def monthly(posts, deadlines=(), book=None, today=FIRST):
    lists = {}
    for p in posts:
        lists.setdefault(p.source_key, SourceWeek(p.source_key, p.source_name, True)).posts.append(p)
    weeks = list(lists.values())
    weeks[0].deadlines = list(deadlines)
    return digest.build(weeks, book or told(), today, digest.last_month(today))


def test_the_month_comes_with_the_week_that_starts_on_its_first_monday():
    january = Period(date(2027, 1, 1), date(2027, 1, 31))
    assert digest.last_month(FIRST) == january
    assert digest.last_month(date(2027, 3, 2)) == Period(date(2027, 2, 1), date(2027, 2, 28))   # 삼일절로 옮긴 날
    assert digest.last_month(date(2027, 1, 4)) == Period(date(2026, 12, 1), date(2026, 12, 31))
    assert digest.last_month(date(2027, 2, 10)) is None
    months = [digest.last_month(send_day(date(2027, 1, 4) + timedelta(weeks=n))) for n in range(52)]
    assert [m.start.month for m in months if m] == [12, *range(1, 12)]


def test_the_month_is_grouped_and_what_has_no_group_is_only_counted():
    made = monthly([post("fsc_press", "은행법 개정안 국회 본회의 통과", "2027-01-05"),
                    post("fsc_press", "은행 건전성 관리 방안", "2027-01-06"),
                    post("fsc_press", "은행·보험 건전성 관리 방안", "2027-01-04"),
                    post("fsc_press", "가계대출 동향", "2027-01-07"),
                    post("fsc_press", "지난해 글 개선", "2026-12-31"),
                    post("fsc_legislation", "보험업감독규정 규정변경예고", "2027-01-08")])
    month = made.month
    assert {k: [e.title for e in v] for k, v in month.groups.items()} == {
        ENACTED: ["은행법 개정안 국회 본회의 통과"], NOTICE: ["보험업감독규정 규정변경예고"],
        PLAN: ["은행·보험 건전성 관리 방안", "은행 건전성 관리 방안"]}
    assert month.counts == [("금융위 · 보도자료", 4), ("금융위 · 입법예고/규정변경예고", 1)]
    text = digest_mail.text(made)
    heads = re.findall(r"^(?:■|◆).*", text, re.M)
    assert heads == ["■ 다가오는 날짜", "◆ 1월 정리", "■ 시행·확정 1건", "■ 의견을 받는 규정 1건", "■ 방안·가이드라인 2건",
                     "■ 업권별로 다시 보기", "■ 1월에 올라온 글", "◆ 지난주 정리", "■ 지난주 글 전체"]
    for shown in (text, digest_mail.html(made)):
        assert "가계대출 동향" not in shown and "지난해 글" not in shown and "금융위 · 보도자료 4건" in shown
    assert digest_mail.subject(made) == "1월 정리 | 시행·확정 1건, 의견 받는 규정 1건 (지난주 정리 포함)"


def test_notices_with_the_same_content_are_one_item_with_every_sector():
    rules = [post("fss_rule_amendment", f"{name}감독업무시행세칙 예고", "2027-01-12") for name in ("은행업", "보험업", "금융투자업")]
    ends = (date(2027, 2, 5), date(2027, 2, 8), date(2027, 2, 5))
    read = [Deadline(p, end, about=about) for p, end, about in zip(rules, ends, (RULE, RULE.replace(" ", "  "), "다른 내용 " * 20))]
    made = monthly(rules, read)
    items = made.month.groups[NOTICE]
    assert [(len(e.posts), e.sectors) for e in items] == [(2, ("은행", "보험")), (1, ("금융투자",))]
    html, text = digest_mail.html(made), digest_mail.text(made)
    assert "의견 마감 2. 5.~2. 8." in html and "의견 마감 2. 5.~2. 8." in text
    assert "같은 내용: " in html and "같은 내용: 보험업감독업무시행세칙 예고" in text
    assert RULE[:20] not in html                      # 묶는 데만 쓴다
    unread = monthly(rules, [Deadline(p, None, note="항목을 찾지 못함") for p in rules])
    assert len(unread.month.groups[NOTICE]) == 3       # 내용을 읽지 못한 예고끼리 묶지 않는다


def test_the_real_notice_page_gives_the_text_used_for_grouping():
    from src.deadlines import read_deadline
    page = (ROOT / "tests/fixtures/fss_rule/live/lrgSlno_4405.html").read_text(encoding="utf-8")
    read = read_deadline(post("fss_rule_amendment", "예고", "2026-10-01"), page)
    assert read.date and len(read.about) >= digest._SAME_CONTENT


def test_a_post_is_once_in_the_month_and_once_in_the_week_with_one_date_table():
    notice = post("fsc_legislation", "보험업감독규정 규정변경예고", "2027-01-26")
    made = monthly([notice], [Deadline(notice, date(2027, 2, 25))])
    text = digest_mail.text(made)
    assert text.count("■ 다가오는 날짜") == 1 and "2. 25. 의견 마감" in text      # 합본은 한 달 앞까지 본다
    before, month, week = re.split(r"◆ ", text)
    assert month.count(notice.url) == 1
    assert week.split("■ 지난주 글 전체")[1].count(notice.url) == 1


def test_replies_of_the_month_come_by_the_day_they_were_told():
    reply = post("better_reply", "[비조치의견서] 은행 문의", "2026-12-20")
    book = told((reply, "2027-01-08", "10:07"))
    made = monthly([reply], book=book)
    assert "■ 회신 사례 1건" in digest_mail.text(made) and "법적 구속력이 없습니다" in digest_mail.html(made)
    assert "회신일 12. 20." in digest_mail.text(made)


def test_a_told_post_of_the_month_that_is_gone_is_counted():
    here, gone = post("fsc_press", "있는 글", "2027-01-05"), post("fsc_press", "지워진 글", "2027-01-06")
    made = monthly([here], book=told((here, "2027-01-05", "10:07"), (gone, "2027-01-06", "10:07")))
    assert (made.month.lost, made.lost) == (1, 0)
    assert "지난달에 알린 글 가운데 1건도" in digest_mail.text(made)


def test_a_busy_month_with_its_last_week_stays_under_the_gmail_limit():
    # 12월처럼 보도자료 170건. 다섯 가운데 둘은 규정·방안이고 업권 이름이 있다.
    posts = [post("fss_press" if n % 2 else "fsc_press",
                  f"{'은행권' if n % 5 < 2 else '금융'} 제{n}차 금융시장 안정과 소비자 보호를 위한 제도 {'개선 방안' if n % 5 < 2 else '운영 결과'} 발표",
                  f"2027-01-{n % 31 + 1:02d}") for n in range(170)]
    assert len(digest_mail.html(monthly(posts)).encode()) < 102_000


# --- 명령 --------------------------------------------------------------------

def _run(tmp_path, saved, today="2026-12-28"):
    posts, out = tmp_path / "posts.json", tmp_path / "week.html"
    posts.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    code = digest.main(["week", "--config", str(ROOT / "config.yaml"), "--posts", str(posts), "--out", str(out),
                        "--ledger", str(tmp_path / "ledger"), "--today", today])
    return code, out


def test_the_command_writes_both_parts_and_fails_when_too_few_sources_answer(tmp_path, capsys):
    saved = json.loads(SAVED.read_text(encoding="utf-8"))
    code, out = _run(tmp_path, saved)
    assert code == 0 and "10/11곳" in capsys.readouterr().out
    text = out.with_suffix(".txt").read_text(encoding="utf-8")
    assert text.startswith("[LAW RADER] 지난주 정리 12. 21.~27. | 새 글 5건\n")
    assert "은행 가계대출 관리 방안" in out.read_text(encoding="utf-8")
    code, _ = _run(tmp_path, {k: saved[k] for k in list(saved)[:7]})
    assert code == 1 and "보내지 않아야 합니다" in capsys.readouterr().out


def test_without_a_word_the_first_monday_takes_the_month_too_and_reads_deeper(tmp_path, monkeypatch):
    asked = {}

    def lists(sources, build, *, today, limit, max_pages, since):
        asked.update(pages=max_pages, since=since("fsc_press"))
        return [SourceWeek("fsc_press", "금융위 · 보도자료", True)]

    monkeypatch.setattr(digest, "collect", lists)
    base = ["--config", str(ROOT / "config.yaml"), "--ledger", str(tmp_path), "--out", str(tmp_path / "d.html")]
    assert digest.main([*base, "--today", "2027-02-01"]) == 0
    assert asked == {"pages": digest.MONTH_PAGES, "since": date(2026, 12, 25)}
    assert "1월 정리와 지난주 정리" in (tmp_path / "d.html").read_text(encoding="utf-8")
    assert digest.main(["week", *base, "--today", "2027-02-01"]) == 0
    assert asked == {"pages": 10, "since": date(2027, 1, 18)}
    assert digest.main([*base, "--today", "2027-02-10"]) == 0
    assert "1월 정리" not in (tmp_path / "d.html").read_text(encoding="utf-8")


def test_on_another_day_nothing_is_written(tmp_path):
    code, out = _run(tmp_path, {}, today="2026-12-29")
    assert code == digest.NOT_TODAY and not out.exists()


def test_the_list_is_read_far_enough_back():
    since = digest.read_from(last_week(MONDAY), MONDAY)
    assert since("fsc_press") == date(2026, 12, 28) and since("assembly_bill") == date(2026, 12, 21)
    assert since("fss_sanction") == MONDAY - timedelta(days=90)


def test_the_mail_says_that_picked_agencies_do_not_apply_and_where_to_pause():
    made = make([post("fsc_press", "글", "2027-01-05")])
    for shown in (digest_mail.html(made), digest_mail.text(made)):
        assert "기관 고르기는 매일 보내는 새 글 메일에만 적용" in shown and "기관을 모두 해제한 뒤 저장" in shown and "href" not in shown.split("적용")[-1]
    made.settings_url = 'https://page.example.com/?a=1&b="2'
    assert 'href="https://page.example.com/?a=1&amp;b=&quot;2"' in digest_mail.html(made)
    assert made.settings_url in digest_mail.text(made)
    made.settings_url = "javascript:alert(1)"
    assert "javascript" not in digest_mail.html(made) + digest_mail.text(made)


def test_no_mail_is_sent_and_the_ledger_is_only_read():
    for name in ("digest", "digest_days", "digest_mail", "digest_kinds"):
        tree = ast.parse((ROOT / f"src/{name}.py").read_text(encoding="utf-8"))
        names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        assert not names & {"smtplib", "notifier", "subscription", "state", "send_digest"}
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "ledger"}
        assert not used & {"append", "mark_gap", "mark_lists"}
