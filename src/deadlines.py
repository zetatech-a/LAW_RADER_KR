"""예고 글의 의견 제출 마감일을 상세 페이지에서 읽는다(본문 한 번 열기, 첨부·AI 없음).

- 금감원 세칙·행정지도 예고: '5. 의견제출시한(도착기준)' 항목. 매일 메일과 같은 추출기를 쓴다.
- 금융위 입법예고·규정변경예고: '예고기간'의 끝 날짜나 '…까지 의견을 제출' 문장. 실제 상세
  페이지로 확인한 적이 없다(저장된 표본 없음).

확신할 수 없으면 날짜를 만들지 않는다. 날짜가 서로 다르게 둘 이상 나오거나, 범위의 끝을 읽지
못하거나, 게시일보다 앞서면 date 를 비우고 원문(raw)과 이유(note)를 남긴다. 틀린 마감일은
빈칸보다 나쁘다.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from bs4 import BeautifulSoup

from .backlog_guard import parse_post_date
from .models import FSS_ADMIN_GUIDANCE_SOURCE_KEY, FSS_RULE_SOURCE_KEY, Post
from .scrapers.fss_admin_guidance import extract_admin_guidance_sections
from .scrapers.fss_rule import extract_rule_sections

log = logging.getLogger(__name__)

FSC_NOTICE_KEY = "fsc_legislation"
_FSS_EXTRACTORS = {
    FSS_RULE_SOURCE_KEY: extract_rule_sections,
    FSS_ADMIN_GUIDANCE_SOURCE_KEY: extract_admin_guidance_sections,
}
NOTICE_SOURCES = frozenset({FSC_NOTICE_KEY, *_FSS_EXTRACTORS})
# 예고는 20~40일 열려 있으므로, 한 주보다 앞서 게시됐어도 마감이 남은 글이 있다.
NOTICE_DAYS = 60
# 한 소스에서 여는 상세 페이지 수의 상한. 넘는 글은 열지 않고 '확인 필요'로 남긴다.
MAX_DETAILS = 30
# 사이트가 통째로 막혔을 때 글마다 시간 초과를 기다리지 않는다.
MAX_FAILURES = 3

DATE = r"(?<!\d)(?:20\d{2}|['‘’`]\d{2})\s*[-./년]\s*\d{1,2}\s*[-./월]\s*\d{1,2}(?!\d)\s*일?\.?"
_WEEKDAY = r"(?:\s*[(（][월화수목금토일](?:요일)?[)）])?"
# 끝 날짜는 연도나 월을 줄여 적기도 한다: '2026.12.1. ~ 12.21.', '2026.12.1.부터 12.21.까지'
_SPAN = re.compile(rf"(?P<start>{DATE}){_WEEKDAY}(?P<range>\s*(?:[~∼〜～]|부터)\s*(?P<end>{DATE}|\d{{1,2}}\s*[-./월]\s*\d{{1,2}}(?!\d))?)?")
_FSC_LABEL = re.compile(r"(?:예고\s*기간|의견\s*(?:제출|접수)\s*(?:기간|기한|시한))\s*[:：)\]]?\s*(?=['‘’`2])")
# '까지' 뒤가 의견 제출로 바로 이어질 때만 마감이다. '…까지 한시 적용하려는 것으로 … 의견'은 시행 기간이다.
_FSC_SENTENCE = re.compile(
    rf"(?P<date>{DATE}){_WEEKDAY}\s*(?:\d{{1,2}}:\d{{2}}\s*)?까지\s*"
    r"(?:(?:다음|아래|통합입법예고|국민참여입법|금융위원회)[^.]{0,80}?)?의견[^.]{0,80}?제출"
)
# 화면에는 날짜 원문만 싣는다. 담당자 연락처가 이어지면 그 앞에서 자른다.
CONTACT = re.compile(r"담당|전화|팩스|연락처|이메일|e-?mail|fax|tel|☎|\S+@|\d{2,4}-\d{3,4}-\d{4}", re.I)


@dataclass(frozen=True)
class Deadline:
    post: Post
    date: date | None
    raw: str = ""    # 페이지에 적힌 그대로
    note: str = ""   # 날짜를 읽지 못한 이유
    about: str = ""  # 금감원 예고의 '내용' 항목 원문. 같은 내용의 예고를 묶는 데만 쓰고 화면에 싣지 않는다


def day_of_text(text: str, start: date | None = None) -> date | None:
    parts = [int(n) for n in re.findall(r"\d+", text)]
    if len(parts) == 2 and start is not None:
        parts = [start.year + ((parts[0], parts[1]) < (start.month, start.day)), *parts]
    if len(parts) != 3:
        return None
    try:
        return date(parts[0] + 2000 if parts[0] < 100 else parts[0], parts[1], parts[2])
    except ValueError:
        return None


def _last_day(match: re.Match[str]) -> date | None:
    """날짜 하나 또는 범위의 끝. 범위인데 끝을 읽지 못하면 None(시작일을 마감으로 쓰지 않는다)."""
    start = day_of_text(match["start"])
    if not match["range"]:
        return start
    return day_of_text(match["end"], start) if match["end"] else None


def _shown(text: str) -> str:
    text = " ".join(text.split())
    if contact := CONTACT.search(text):
        text = text[:contact.start()]
    return text.strip(" -·,(（")[:60]


def _from_value(value: str) -> tuple[date | None, str, str]:
    days = {_last_day(m) for m in _SPAN.finditer(value)}
    if len(days) == 1 and None not in days:
        return days.pop(), _shown(value), ""
    return None, _shown(value), "날짜가 여럿이거나 모양이 다름" if days else "날짜가 없음"


def _from_fsc(text: str) -> tuple[date | None, str, str]:
    days: set[date | None] = set()
    raw = ""
    for label in _FSC_LABEL.finditer(text):
        if span := _SPAN.match(text, label.end()):
            # '예고기간'에 날짜가 하나뿐이면 시작일인지 끝인지 모른다.
            unclear = "기간" in label[0] and not span["range"] and not text[span.end():].lstrip().startswith("까지")
            days.add(None if unclear else _last_day(span))
            raw = raw or span[0]
    for sentence in _FSC_SENTENCE.finditer(text):
        days.add(day_of_text(sentence["date"]))
        raw = raw or sentence[0]
    if len(days) == 1 and None not in days:
        return days.pop(), _shown(raw), ""
    return None, _shown(raw), "날짜가 여럿이거나 모양이 다름" if days else "예고기간을 찾지 못함"


def read_deadline(post: Post, html: str) -> Deadline:
    soup = BeautifulSoup(html, "lxml")
    about = ""
    if extract := _FSS_EXTRACTORS.get(post.source_key):
        sections = extract(soup).sections
        value = next((v for title, v in sections if title.startswith("의견제출시한")), "")
        about = " ".join(next((v for title, v in sections if title.endswith("내용")), "").split())
        day, raw, note = _from_value(value) if value else (None, "", "의견제출시한 항목을 찾지 못함")
    else:
        for tag in soup(["script", "style"]):
            tag.decompose()
        page = soup.select_one(".board-view-wrap") or soup.body or soup
        day, raw, note = _from_fsc(" ".join(page.get_text(" ").split()))
    posted = parse_post_date(post.date)
    if day and posted and day < posted:
        return Deadline(post, None, raw, "마감이 게시일보다 앞섬", about)
    return Deadline(post, day, raw, note, about)


def read_deadlines(posts: list[Post], open_page: Callable[[Post], str]) -> list[Deadline]:
    """한 소스의 예고 글마다 마감일을 읽는다. 읽지 못한 글도 이유와 함께 돌려준다."""
    found: list[Deadline] = []
    failures = 0
    for n, post in enumerate(posts):
        if n >= MAX_DETAILS or failures >= MAX_FAILURES:
            found.append(Deadline(post, None, note="상세를 열지 않음"))
            continue
        try:
            found.append(read_deadline(post, open_page(post)))
            failures = 0
        except Exception as e:  # noqa: BLE001 — 한 글 실패가 나머지를 막지 않도록
            failures += 1
            log.warning("[%s] 마감일 읽기 실패(%s)", post.source_key, type(e).__name__)
            found.append(Deadline(post, None, note=f"상세를 열지 못함({type(e).__name__})"))
    return found
