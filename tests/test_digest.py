"""지난주 정리 메일 (계획 all-sector-digest-mail U1). 목록과 장부는 모두 가짜다."""
import ast
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from src import digest, digest_mail, ledger
from src.deadlines import Deadline
from src.digest import Period, Told, last_week, monday_of, send_day
from src.digest_kinds import ENACTED, NOTICE, OTHER, PLAN, REPLY, SANCTION, kind_of
from src.models import Post
from src.weekly import SourceWeek

ROOT = Path(__file__).resolve().parents[1]
SAVED = ROOT / "tests/fixtures/synthetic/weekly_posts.json"
MONDAY = date(2027, 1, 11)            # 보내는 날. 지난주는 1-4 ~ 1-10
NAMES = {"fsc_press": "금융위 · 보도자료", "fss_press": "금감원 · 보도자료", "fss_sanction": "금감원 · 검사결과 제재",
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
    digest._closed.cache_clear()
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
    assert heads == ["■ 다가오는 날짜", "■ 업권 이름이 적힌 규정·방안 3건", "■ 지난주 글 전체", "[은행] 3", "[저축은행] 1",
                     "[보험] 2", "[업권 이름이 없는 글] 1"]
    picked = text.split("■")[2]
    assert picked.index("은행·보험·저축은행") < picked.index("은행 대출 관리 방안")   # 여러 업권이 먼저
    assert "은행 통계 공표" not in picked
    assert "1. 20. 의견 마감" in text and "그 뒤에 마감하는 예고가 1건 더" in text
    html = digest_mail.html(made)
    assert html.index("다가오는 날짜") < html.index("업권 이름이 적힌") < html.index("지난주 글 전체")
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
])
def test_kinds_come_from_the_source_and_the_title(key, title, kind):
    assert kind_of(post(key, title, "2027-01-05")) == kind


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


def test_on_another_day_nothing_is_written(tmp_path):
    code, out = _run(tmp_path, {}, today="2026-12-29")
    assert code == digest.NOT_TODAY and not out.exists()


def test_the_list_is_read_far_enough_back():
    since = digest.read_from(last_week(MONDAY), MONDAY)
    assert since("fsc_press") == date(2026, 12, 28) and since("assembly_bill") == date(2026, 12, 21)
    assert since("fss_sanction") == MONDAY - timedelta(days=90)


def test_no_mail_is_sent_and_the_ledger_is_only_read():
    for name in ("digest", "digest_mail", "digest_kinds"):
        tree = ast.parse((ROOT / f"src/{name}.py").read_text(encoding="utf-8"))
        names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        assert not names & {"smtplib", "notifier", "subscription", "state", "send_digest"}
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "ledger"}
        assert not used & {"append", "mark_gap", "mark_lists"}
