"""지난주(와 지난달) 글을 정리한 메일 한 통을 파일로 만든다(메일을 보내지 않는다).

    python -m src.digest --out digest.html                    # 오늘 보낼 메일. 첫 월요일이면 지난달까지 한 통
    python -m src.digest week --out week.html                 # 지난주만. 둘 다 보내는 날에만 만든다
    python -m src.digest week --out week.html --today 2027-01-11
    python -m src.digest week --out week.html --posts 저장한목록.json --today 2026-12-28   # 네트워크 없이

`GEMINI_API_KEY` 가 있으면 보도자료의 본문을 열어 대상과 시점을 적은 문구를 찾는다(src/phrases.py).
없으면 제목만으로 만든다.

받는 사람 모두에게 같은 내용이다. 업권은 글을 빼는 조건이 아니라 나누어 보여 주는 표시다.
HTML 옆에 같은 내용의 글자 본문(.txt, 첫 줄은 제목)을 함께 쓴다.

어느 주의 글인가: 게시일이 든 주다. 다만 목록 날짜가 게시일이 아니거나(제재·회신은 결정일, 의안은
제안일) 그 주의 메일이 나간 뒤에 처음 알린 글은 발송 장부의 '처음 알린 날'로 정한다. 날짜 하나가
한 글에 정해지므로 같은 글이 두 주에 나오지 않는다. 장부는 읽기만 한다.

종료 코드: 0 만들었다 / 1 목록을 받은 소스가 weekly.MIN_SOURCES 곳보다 적다(메일로 쓰면 안 된다) /
3 보내는 날이 아니다(파일을 쓰지 않는다).
"""
from __future__ import annotations

import argparse
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from . import digest_mail, ledger
from .backlog_guard import SOURCE_DEFAULT_MAX_AGE_DAYS, parse_post_date
from .config import load_config
from .deadlines import Deadline
from .digest_kinds import ENACTED, NOTICE, PLAN, REPLY, is_aside, kind_of
from .models import ASSEMBLY_SOURCE_KEY, Post
from .phrases import Key, Phrases, key, read_bodies
from .phrases import find as find_phrases
from .sectors import SECTORS, classify, sectors_of
from .weekly import MIN_SOURCES, SourceWeek, collect, list_builder

log = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
NOT_TODAY = 3
GMAIL_CLIP = 102_000

# 월요일이 쉬는 날이면 다음 영업일에 보낸다. 그 판단에 필요한 날만 둔다(월요일과 이어지는 평일).
# 근거: 「관공서의 공휴일에 관한 규정」 제2조·제3조(시행 2026-05-11), 2027년 월력요항. 해마다 더한다.
_CLOSED: dict[int, frozenset[date]] = {
    2026: frozenset(),   # 이 메일을 만든 12월 말부터는 쉬는 월요일이 없다
    2027: frozenset({
        date(2027, 2, 8), date(2027, 2, 9), date(2027, 3, 1), date(2027, 5, 3), date(2027, 7, 19),
        date(2027, 8, 16), date(2027, 10, 4), date(2027, 10, 11), date(2027, 12, 27),
    }),
}

# 목록 날짜가 게시일이 아닌 소스. 언제 알린 글인지는 장부로만 안다.
_DATE_IS_NOT_POSTING = frozenset({*SOURCE_DEFAULT_MAX_AGE_DAYS, ASSEMBLY_SOURCE_KEY})
# 운영 수집의 첫 실행(09:07)이 끝나는 때. 이보다 늦게 처음 알린 글은 그 아침의 목록에 없었다고 본다.
_FIRST_RUN_ENDS = time(9, 30)
# 과거 글 보호로 보내지 않고 넘긴 글은 새 소식이 아니다.
_OLD_POSTS = frozenset({ledger.REASON_BACKLOG, ledger.REASON_ASSEMBLY})
_LOOK_BACK_DAYS = 7     # 늦게 오른 글을 찾으려고 기간보다 앞서 읽는 날수
_BILL_LOOK_BACK_DAYS = 14
AHEAD_DAYS = 14         # '다가오는 날짜'에 싣는 범위
MONTH_AHEAD_DAYS = 31
MONTH_PAGES = 40        # 지난달 1일까지 읽을 때의 쪽 수 상한. 금감원 보도자료가 한 달에 100건쯤이다
_SAME_CONTENT = 60      # 내용 항목이 이보다 짧으면 같아도 묶지 않는다


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    def __contains__(self, day: date | None) -> bool:
        return day is not None and self.start <= day <= self.end


@dataclass(frozen=True)
class Entry:
    """메일의 한 항목. 두 기관이 함께 낸 글과 내용이 같은 예고는 하나로 묶는다."""

    posts: tuple[Post, ...]
    deadlines: tuple[Deadline, ...] = ()   # 예고일 때만
    phrases: Phrases = Phrases()           # 본문에서 확인한 문구(src/phrases.py). 없으면 모두 비어 있다

    @property
    def title(self) -> str:
        return self.posts[0].title

    @property
    def sectors(self) -> tuple[str, ...]:
        """제목과, 본문에서 확인한 대상 문구에 이름이 적힌 업권."""
        found = {s for p in self.posts for s in sectors_of(p)} | set(classify(self.phrases.target))
        return tuple(s for s in SECTORS if s in found)

    @property
    def kind(self) -> str:
        return kind_of(self.posts[0], self.phrases.kind)


@dataclass
class Month:
    """지난달 정리. 글을 모두 늘어놓지 않고 종류마다 모은다."""

    period: Period
    groups: dict[str, list[Entry]]             # 종류 -> 항목(업권이 많이 적힌 것부터)
    replies: list[Post]
    counts: list[tuple[str, int]]              # 소스 이름, 지난달 글 수
    lost: int = 0


@dataclass
class Digest:
    """메일 한 통에 담을 것. 화면은 src/digest_mail.py 가 그린다."""

    today: date
    week: Period
    entries: list[Entry] = field(default_factory=list)
    deadlines: list[Deadline] = field(default_factory=list)   # 가까운 순서, AHEAD_DAYS 안
    starts: list[tuple[date, Entry]] = field(default_factory=list)   # 본문에서 확인한 시행·시작일
    later_deadlines: int = 0
    unread_deadlines: list[Deadline] = field(default_factory=list)  # 이번 주 예고 가운데 날짜를 못 읽은 것
    bills_without_sector: int = 0
    undated: int = 0
    lost: int = 0             # 장부에는 있는데 목록에서 다시 찾지 못한 글
    no_ledger_before: date | None = None   # 기간이 장부보다 앞서면 장부가 시작한 날
    received: int = 0
    sources: int = 0
    problems: list[tuple[str, str]] = field(default_factory=list)
    month: Month | None = None

    @property
    def ahead_days(self) -> int:
        return MONTH_AHEAD_DAYS if self.month else AHEAD_DAYS

    @property
    def complete_enough(self) -> bool:
        return bool(self.sources) and self.received >= min(MIN_SOURCES, self.sources)


# --- 언제 보내나 --------------------------------------------------------------

def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


@lru_cache(maxsize=None)
def _closed(year: int) -> frozenset[date]:
    if year not in _CLOSED:
        log.warning("%d년 공휴일 표가 없어 쉬는 월요일에도 보냅니다(src/digest.py _CLOSED)", year)
    return _CLOSED.get(year, frozenset())


def send_day(monday: date) -> date:
    """그 주에 메일을 보내는 날. 월요일이 쉬는 날이면 다음 영업일이다."""
    day = monday
    while day in _closed(day.year) or day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def last_week(day: date) -> Period:
    monday = monday_of(day)
    return Period(monday - timedelta(days=7), monday - timedelta(days=1))


def last_month(day: date) -> Period | None:
    """그 주가 이번 달의 첫 월요일로 시작하면 지난달, 아니면 None."""
    monday = monday_of(day)
    if monday.day > 7:
        return None
    end = monday.replace(day=1) - timedelta(days=1)
    return Period(end.replace(day=1), end)


# --- 어느 주의 글인가 -----------------------------------------------------------

@dataclass(frozen=True)
class Told:
    """발송 장부에서 읽은 '처음 알린 때'."""

    at: dict[tuple[str, str], datetime]
    dates: dict[tuple[str, str], str]
    began: date | None

    @classmethod
    def read(cls, folder: Path) -> "Told":
        at: dict[tuple[str, str], datetime] = {}
        dates: dict[tuple[str, str], str] = {}
        for row in ledger.read_all(folder):
            if row["result"] not in (ledger.SENT, ledger.NO_RECIPIENT, ledger.SKIPPED) or row.get("reason") in _OLD_POSTS:
                continue
            try:
                when = datetime.strptime(row["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(KST)
            except (KeyError, TypeError, ValueError):
                continue
            post = (str(row.get("source")), str(row.get("id")))
            if post not in at or when < at[post]:
                at[post], dates[post] = when, str(row.get("date") or "")
        return cls(at, dates, min(at.values()).date() if at else None)

    def day_of(self, source_key: str, post_id: str, raw_date: str) -> date | None:
        """이 글이 속하는 날. 아직 정할 수 없으면 None(다음 메일에서 정해진다)."""
        told = self.at.get((source_key, post_id))
        posted = parse_post_date(raw_date)
        if posted is None:
            return told.date() if told else None
        if source_key in _DATE_IS_NOT_POSTING:
            if told:
                return told.date()
            # 장부가 있기 전의 글은 적힌 날짜밖에 모른다.
            return posted if self.began is None or posted < self.began else None
        mailed = datetime.combine(send_day(monday_of(posted) + timedelta(days=7)), _FIRST_RUN_ENDS, KST)
        return told.date() if told and told > mailed else posted

    def in_period(self, period: Period) -> set[tuple[str, str]]:
        return {key for key in self.at if self.day_of(*key, self.dates[key]) in period}


# --- 모으기 -------------------------------------------------------------------

def _same(title: str) -> str:
    """띄어쓰기와 문장부호만 다른 제목은 같은 글로 본다."""
    return re.sub(r"[\W_]+", "", title)


def group(posts: Iterable[Post], phrases: dict[Key, Phrases] | None = None) -> list[Entry]:
    """금융위와 금감원이 함께 낸 보도자료(제목이 같음)를 한 항목으로 묶는다."""
    known = phrases or {}
    joint: dict[str, list[Post]] = {}
    alone: list[Post] = []
    for post in posts:
        if post.source_key in ("fsc_press", "fss_press") and len(_same(post.title)) >= 8:
            same = joint.setdefault(_same(post.title), [])
            if all(p.source_key != post.source_key for p in same):
                same.append(post)
                continue
        alone.append(post)
    entries = [Entry(tuple(v), phrases=next((known[key(p)] for p in v if key(p) in known), Phrases()))
               for v in (*joint.values(), *([p] for p in alone))]
    return sorted(entries, key=lambda e: (-(parse_post_date(e.posts[0].date) or date.min).toordinal(), e.title))


def group_notices(posts: Iterable[Post], found: dict[tuple[str, str], Deadline]) -> list[Entry]:
    """내용 항목이 글자까지 같은 예고를 묶는다(업권마다 따로 내는 시행세칙이 그렇다)."""
    same: dict[object, list[Post]] = {}
    for post in posts:
        read = found.get((post.source_key, post.post_id))
        about = re.sub(r"\s+", "", read.about) if read else ""
        same.setdefault(about if len(about) >= _SAME_CONTENT else (post.source_key, post.post_id), []).append(post)
    return [Entry(tuple(v), tuple(found[k] for p in v if (k := (p.source_key, p.post_id)) in found)) for v in same.values()]


def read_from(period: Period, today: date):
    """소스마다 목록을 어디까지 거슬러 읽을지."""
    def since(key: str) -> date:
        if key in SOURCE_DEFAULT_MAX_AGE_DAYS:
            return min(today - timedelta(days=SOURCE_DEFAULT_MAX_AGE_DAYS[key]), period.start)
        return period.start - timedelta(days=_BILL_LOOK_BACK_DAYS if key == ASSEMBLY_SOURCE_KEY else _LOOK_BACK_DAYS)
    return since


def _month(period: Period, chosen: dict[tuple[str, str], Post], found: dict[tuple[str, str], Deadline],
           lists: list[SourceWeek], phrases: dict[Key, Phrases]) -> Month:
    entries = group(chosen.values(), phrases)
    groups = {ENACTED: [e for e in entries if e.kind == ENACTED],
              NOTICE: group_notices((p for p in chosen.values() if kind_of(p) == NOTICE), found),
              PLAN: [e for e in entries if e.kind == PLAN]}
    for same_kind in groups.values():
        same_kind.sort(key=lambda e: -len(e.sectors))
    replies = sorted((p for e in entries if e.kind == REPLY for p in e.posts), key=lambda p: p.date, reverse=True)
    counts = [(w.name, sum(key == w.key for key, _ in chosen)) for w in lists if w.received]
    return Month(period, groups, replies, counts)


def press_to_read(lists: list[SourceWeek], told: Told, periods: Iterable[Period]) -> list[Post]:
    """본문을 열어 볼 보도자료. 두 기관이 함께 낸 글은 하나만, 행사·인사·개별 처분은 빼고, 새 글부터."""
    spans = tuple(periods)
    posts = {key(p): p for w in lists if w.key in ("fsc_press", "fss_press") for p in w.posts
             if any(told.day_of(*key(p), p.date) in span for span in spans) and not is_aside(p)}
    return [e.posts[0] for e in group(posts.values())]


def build(lists: list[SourceWeek], told: Told, today: date, month: Period | None = None,
          phrases: dict[Key, Phrases] | None = None) -> Digest:
    phrases = phrases or {}
    period = last_week(today)
    digest = Digest(today, period, received=sum(w.received for w in lists), sources=len(lists),
                    problems=[(w.name, w.problem) for w in lists if w.problem])
    if told.began is None or min(period.start, month.start if month else period.start) < told.began:
        digest.no_ledger_before = told.began or today

    posts: dict[tuple[str, str], Post] = {}
    for week in lists:
        digest.undated += sum(told.day_of(p.source_key, p.post_id, p.date) is None for p in week.undated)
        for post in (*week.posts, *week.undated):
            posts.setdefault((post.source_key, post.post_id), post)
    chosen = {k: p for k, p in posts.items() if told.day_of(*k, p.date) in period}
    received = {w.key for w in lists if w.received}

    def lost(span: Period) -> int:
        return sum(key not in posts and key[0] in received for key in told.in_period(span))

    digest.lost = lost(period)

    bills = [p for p in chosen.values() if p.source_key == ASSEMBLY_SOURCE_KEY and not sectors_of(p)]
    digest.bills_without_sector = len(bills)
    digest.entries = group((p for p in chosen.values() if p not in bills), phrases)

    found = [d for w in lists for d in w.deadlines]
    if month:
        in_month = {k: p for k, p in posts.items() if told.day_of(*k, p.date) in month}
        digest.month = _month(month, in_month, {(d.post.source_key, d.post.post_id): d for d in found}, lists, phrases)
        digest.month.lost = lost(month)
    ahead = sorted((d for d in found if d.date and d.date >= today), key=lambda d: (d.date, d.post.title))
    digest.deadlines = [d for d in ahead if d.date and d.date <= today + timedelta(days=digest.ahead_days)]
    digest.later_deadlines = len(ahead) - len(digest.deadlines)
    entries = [e for es in digest.month.groups.values() for e in es] if digest.month else digest.entries
    digest.starts = sorted(((e.phrases.starts, e) for e in entries if e.phrases.starts
                            and today <= e.phrases.starts <= today + timedelta(days=digest.ahead_days)), key=lambda s: s[0])
    digest.unread_deadlines = [d for d in found if d.date is None and (d.post.source_key, d.post.post_id) in chosen]
    return digest


# --- 실행 ---------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="지난주·지난달 정리 메일을 파일로 만든다(메일을 보내지 않음)")
    parser.add_argument("what", nargs="?", choices=("week",), help="week: 지난주만. 없으면 첫 월요일에 지난달까지")
    parser.add_argument("--out", type=Path, required=True, help="만들 HTML 파일. 옆에 같은 이름의 .txt 도 쓴다")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--ledger", type=Path, default=Path("state") / ledger.DIRNAME, help="발송 장부 폴더(읽기만 함)")
    parser.add_argument("--posts", type=Path, help="네트워크 대신 읽을 JSON(src/weekly.py 와 같은 모양)")
    parser.add_argument("--today", type=date.fromisoformat, help="보내는 날(기본: 오늘, KST)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    today = args.today or datetime.now(KST).date()
    due = send_day(monday_of(today))
    if today != due:
        print(f"{today}은 보내는 날이 아닙니다. 이번 주에 보내는 날: {due}")
        return NOT_TODAY

    cfg = load_config(args.config)
    week, month = last_week(today), None if args.what == "week" else last_month(today)
    reach = Period(min(week.start, month.start), week.end) if month else week
    build_list = list_builder(cfg, args.posts)
    lists = collect(cfg.sources, build_list, today=today, limit=cfg.fetch.list_limit,
                    max_pages=MONTH_PAGES if month else cfg.fetch.max_pages, since=read_from(reach, today))
    told = Told.read(args.ledger)
    found: dict[Key, Phrases] = {}
    if cfg.llm.enabled and cfg.llm.api_key:
        press = press_to_read(lists, told, (week, month) if month else (week,))
        found = find_phrases(cfg.llm, press, read_bodies(press, {s.key: s for s in cfg.sources}, build_list))
    digest = build(lists, told, today, month, found)
    subject = f"{cfg.email.subject_prefix} {digest_mail.subject(digest)}"
    html = digest_mail.html(digest)
    if len(html.encode()) > GMAIL_CLIP:
        log.warning("메일이 %dKB 라 Gmail 에서 뒷부분이 접힙니다('전체 메일 보기'로 열림)", len(html.encode()) // 1000)
    args.out.write_text(html, encoding="utf-8")
    args.out.with_suffix(".txt").write_text(f"{subject}\n\n{digest_mail.text(digest)}", encoding="utf-8")
    print(f"{args.out}: {subject} (목록을 받은 소스 {digest.received}/{digest.sources}곳)")
    if not digest.complete_enough:
        print(f"목록을 받은 소스가 {MIN_SOURCES}곳보다 적습니다. 이 메일은 보내지 않아야 합니다.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
