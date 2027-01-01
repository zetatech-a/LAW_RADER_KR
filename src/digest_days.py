"""정리 메일을 보내는 날과 다루는 기간. 표준 라이브러리만 쓴다.

    python -m src.digest_days                  # 오늘이 보내는 날이면 run=true, day=<날짜>
    python -m src.digest_days --today 2027-02-10

워크플로가 의존성을 설치하기 전에 부른다. 출력은 GITHUB_OUTPUT 의 모양이다.
"""
from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

log = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))

# 월요일이 쉬는 날이면 다음 영업일에 보낸다. 그 판단에 필요한 날만 둔다(월요일과 이어지는 평일).
# 근거: 「관공서의 공휴일에 관한 규정」 제2조·제3조(시행 2026-05-11), 2027년 월력요항. 해마다 더한다.
_CLOSED: dict[int, frozenset[date]] = {
    2026: frozenset(),   # 이 메일을 만든 12월 말부터는 쉬는 월요일이 없다
    2027: frozenset({
        date(2027, 2, 8), date(2027, 2, 9), date(2027, 3, 1), date(2027, 5, 3), date(2027, 7, 19),
        date(2027, 8, 16), date(2027, 10, 4), date(2027, 10, 11), date(2027, 12, 27),
    }),
}


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    def __contains__(self, day: date | None) -> bool:
        return day is not None and self.start <= day <= self.end


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


@lru_cache(maxsize=None)
def _closed(year: int) -> frozenset[date]:
    if year not in _CLOSED:
        log.warning("%d년 공휴일 표가 없어 쉬는 월요일에도 보냅니다(src/digest_days.py _CLOSED)", year)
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


def is_send_day(day: date) -> bool:
    return day == send_day(monday_of(day))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="오늘이 정리 메일을 보내는 날인지")
    parser.add_argument("--today", type=date.fromisoformat, help="기준일(기본: 오늘, KST)")
    today = parser.parse_args(argv).today or datetime.now(KST).date()
    print(f"run={str(is_send_day(today)).lower()}")
    print(f"day={today}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
