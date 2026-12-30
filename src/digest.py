"""지난주 글을 정리한 메일 한 통을 파일로 만든다(메일을 보내지 않는다).

    python -m src.digest week --out week.html                 # 보내는 날에만 만든다
    python -m src.digest week --out week.html --today 2027-01-11
    python -m src.digest week --out week.html --posts 저장한목록.json --today 2026-12-28   # 네트워크 없이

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
from .models import ASSEMBLY_SOURCE_KEY, Post
from .sectors import SECTORS, sectors_of
from .weekly import MIN_SOURCES, SourceWeek, collect, list_builder

log = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))
NOT_TODAY = 3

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


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    def __contains__(self, day: date | None) -> bool:
        return day is not None and self.start <= day <= self.end


@dataclass(frozen=True)
class Entry:
    """메일의 한 항목. 두 기관이 함께 낸 글은 하나로 묶고 링크를 둘 단다."""

    posts: tuple[Post, ...]

    @property
    def title(self) -> str:
        return self.posts[0].title

    @property
    def sectors(self) -> tuple[str, ...]:
        found = {s for p in self.posts for s in sectors_of(p)}
        return tuple(s for s in SECTORS if s in found)


@dataclass
class Digest:
    """메일 한 통에 담을 것. 화면은 src/digest_mail.py 가 그린다."""

    today: date
    week: Period
    entries: list[Entry] = field(default_factory=list)
    deadlines: list[Deadline] = field(default_factory=list)   # 가까운 순서, AHEAD_DAYS 안
    later_deadlines: int = 0
    unread_deadlines: list[Deadline] = field(default_factory=list)  # 이번 주 예고 가운데 날짜를 못 읽은 것
    bills_without_sector: int = 0
    undated: int = 0
    lost: int = 0             # 장부에는 있는데 목록에서 다시 찾지 못한 글
    no_ledger_before: date | None = None   # 기간이 장부보다 앞서면 장부가 시작한 날
    received: int = 0
    sources: int = 0
    problems: list[tuple[str, str]] = field(default_factory=list)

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
            key = (str(row.get("source")), str(row.get("id")))
            if key not in at or when < at[key]:
                at[key], dates[key] = when, str(row.get("date") or "")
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


def group(posts: Iterable[Post]) -> list[Entry]:
    """금융위와 금감원이 함께 낸 보도자료(제목이 같음)를 한 항목으로 묶는다."""
    joint: dict[str, list[Post]] = {}
    alone: list[Post] = []
    for post in posts:
        if post.source_key in ("fsc_press", "fss_press") and len(_same(post.title)) >= 8:
            same = joint.setdefault(_same(post.title), [])
            if all(p.source_key != post.source_key for p in same):
                same.append(post)
                continue
        alone.append(post)
    entries = [Entry(tuple(v)) for v in joint.values()] + [Entry((p,)) for p in alone]
    return sorted(entries, key=lambda e: (-(parse_post_date(e.posts[0].date) or date.min).toordinal(), e.title))


def read_from(period: Period, today: date):
    """소스마다 목록을 어디까지 거슬러 읽을지."""
    def since(key: str) -> date:
        if key in SOURCE_DEFAULT_MAX_AGE_DAYS:
            return min(today - timedelta(days=SOURCE_DEFAULT_MAX_AGE_DAYS[key]), period.start)
        return period.start - timedelta(days=_BILL_LOOK_BACK_DAYS if key == ASSEMBLY_SOURCE_KEY else _LOOK_BACK_DAYS)
    return since


def build(lists: list[SourceWeek], told: Told, today: date) -> Digest:
    period = last_week(today)
    digest = Digest(today, period, received=sum(w.received for w in lists), sources=len(lists),
                    problems=[(w.name, w.problem) for w in lists if w.problem])
    if told.began is None or period.start < told.began:
        digest.no_ledger_before = told.began or today

    posts: dict[tuple[str, str], Post] = {}
    for week in lists:
        digest.undated += sum(told.day_of(p.source_key, p.post_id, p.date) is None for p in week.undated)
        for post in (*week.posts, *week.undated):
            posts.setdefault((post.source_key, post.post_id), post)
    chosen = {k: p for k, p in posts.items() if told.day_of(*k, p.date) in period}
    received = {w.key for w in lists if w.received}
    digest.lost = sum(key not in posts and key[0] in received for key in told.in_period(period))

    bills = [p for p in chosen.values() if p.source_key == ASSEMBLY_SOURCE_KEY and not sectors_of(p)]
    digest.bills_without_sector = len(bills)
    digest.entries = group(p for p in chosen.values() if p not in bills)

    found = [d for w in lists for d in w.deadlines]
    ahead = sorted((d for d in found if d.date and d.date >= today), key=lambda d: (d.date, d.post.title))
    digest.deadlines = [d for d in ahead if d.date and d.date <= today + timedelta(days=AHEAD_DAYS)]
    digest.later_deadlines = len(ahead) - len(digest.deadlines)
    digest.unread_deadlines = [d for d in found if d.date is None and (d.post.source_key, d.post.post_id) in chosen]
    return digest


# --- 실행 ---------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="지난주 정리 메일을 파일로 만든다(메일을 보내지 않음)")
    parser.add_argument("what", choices=("week",), help="week: 지난주 월~일")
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
    lists = collect(cfg.sources, list_builder(cfg, args.posts), today=today, limit=cfg.fetch.list_limit,
                    max_pages=cfg.fetch.max_pages, since=read_from(last_week(today), today))
    digest = build(lists, Told.read(args.ledger), today)
    subject = f"{cfg.email.subject_prefix} {digest_mail.subject(digest)}"
    args.out.write_text(digest_mail.html(digest), encoding="utf-8")
    args.out.with_suffix(".txt").write_text(f"{subject}\n\n{digest_mail.text(digest)}", encoding="utf-8")
    print(f"{args.out}: {subject} (목록을 받은 소스 {digest.received}/{digest.sources}곳)")
    if not digest.complete_enough:
        print(f"목록을 받은 소스가 {MIN_SOURCES}곳보다 적습니다. 이 메일은 보내지 않아야 합니다.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
