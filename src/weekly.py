"""한 주 글을 업권별로 묶은 HTML 한 장.

    python -m src.weekly --out weekly.html
    python -m src.weekly --out weekly.html --posts 저장한목록.json --today 2026-12-24   # 네트워크 없이

켜진 소스의 **목록만** 읽는다(상세·첨부·AI 없음). 메일을 보내지 않고 state/ 를 읽지도
쓰지도 않는다. 요청 간격과 최대 페이지 수는 운영 수집과 같은 설정(fetch.*)을 따른다.

보여 주지 못한 것을 숨기지 않는다: 목록을 받지 못한 소스, 도중에 끊긴 소스, 날짜나
업권을 읽지 못한 글이 건수와 함께 나온다. 목록을 받은 소스가 MIN_SOURCES 개보다 적으면
HTML 은 쓰되 종료 코드 1 로 끝난다.
"""
from __future__ import annotations

import argparse
import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from .backlog_guard import SOURCE_DEFAULT_MAX_AGE_DAYS, parse_post_date
from .config import SourceConfig, load_config
from .fetcher import Fetcher
from .models import ASSEMBLY_SOURCE_KEY, Post
from .scrapers import build_scraper
from .sectors import SECTORS, classify

log = logging.getLogger(__name__)

_KST = timezone(timedelta(hours=9))
# 오늘과 그 앞 7일. 매주 같은 요일에 만들면 하루가 겹쳐, 지난번을 만든 뒤에 올라온 글도 들어온다.
WINDOW_DAYS = 7
MIN_SOURCES = 8
# 목록 날짜가 게시일이 아니라 결정일인 소스(backlog_guard 와 같은 표). 결정 뒤 몇 주~몇 달
# 지나 게시되므로 7일로 자르면 새 글이 사라진다. 따로 모아 '결정일 기준'으로 싣는다.
DECISION_DAYS = SOURCE_DEFAULT_MAX_AGE_DAYS
# 상시 붙이는 업권: 제목에 업권 낱말이 없어도 소관이 정해진 소스.
_SOURCE_SECTORS = {"pipc_notice": ("개인정보",), "pipc_press": ("개인정보",)}


class ListSource(Protocol):
    def fetch_list(self, limit: int, page: int = 1) -> list[Post]: ...


@dataclass
class SourceWeek:
    """한 소스에서 읽은 결과. problem 이 있으면 목록을 받지 못했거나 끝까지 읽지 못한 것이다."""

    key: str
    name: str
    received: bool = False
    problem: str = ""
    posts: list[Post] = field(default_factory=list)      # 기간 안
    undated: list[Post] = field(default_factory=list)    # 날짜를 읽지 못함


def sectors_of(post: Post) -> tuple[str, ...]:
    found = {*classify(post.title), *_SOURCE_SECTORS.get(post.source_key, ())}
    return tuple(s for s in SECTORS if s in found)


def read_source(source: SourceConfig, scraper: ListSource, *, today: date, limit: int,
                max_pages: int) -> SourceWeek:
    """기간 안의 글이 더 없을 때까지 목록을 읽는다. 어떤 실패도 밖으로 던지지 않는다."""
    week = SourceWeek(source.key, source.name)
    oldest = today - timedelta(days=DECISION_DAYS.get(source.key, WINDOW_DAYS))
    seen: set[str] = set()
    all_days: list[date] = []
    for page in range(1, max(1, max_pages) + 1):
        try:
            batch = scraper.fetch_list(limit, page=page)
        except Exception as e:  # noqa: BLE001 — 한 소스 실패가 나머지를 막지 않도록
            # 예외 문자열에는 주소나 인증키가 섞일 수 있어 종류만 남긴다.
            week.problem = (f"{page}쪽에서 끊김" if page > 1 else "목록 수집 실패") + f"({type(e).__name__})"
            log.warning("[%s] %s", source.key, week.problem)
            return week
        # 고정 공지는 쪽마다 되풀이되므로 처음 본 글만 센다(base.collect 와 같은 이유).
        fresh = list({p.post_id: p for p in batch if p.post_id not in seen}.values())
        if not fresh:
            if page == 1:  # 1쪽 0건은 '글 없음'이 아니라 파서·인증키 문제다
                week.problem = "목록 0건"
            return week
        week.received = True
        seen.update(p.post_id for p in fresh)
        dated = [(p, parse_post_date(p.date)) for p in fresh]
        week.undated += [p for p, d in dated if d is None]
        inside = [p for p, d in dated if d is not None and d >= oldest]
        week.posts += inside
        if source.key == ASSEMBLY_SOURCE_KEY:
            all_days += [d for _, d in dated if d is not None]
            # 의안 목록에는 고정 공지가 없다. 오래된 제안일이 기간 안의 의안보다 위에 있으면 늦게 오른 것이다.
            last = max((i for i, d in enumerate(all_days) if d >= oldest), default=0)
            if late := sum(d < oldest for d in all_days[:last]):
                week.problem = f"제안일이 {WINDOW_DAYS}일보다 오래된 의안 {late}건이 새 의안 사이에 있음(늦게 목록에 오른 것일 수 있음)"
        if not inside:
            return week
    week.problem = f"{max_pages}쪽까지만 읽음(더 오래된 글이 남아 있을 수 있음)"
    return week


def collect(sources: list[SourceConfig], build, *, today: date, limit: int,
            max_pages: int) -> list[SourceWeek]:
    """켜진 소스를 차례로 읽는다. ``build(source)`` 가 목록 읽는 객체를 만든다."""
    weeks = []
    for source in sources:
        if not source.enabled:
            continue
        try:
            scraper = build(source)
        except Exception as e:  # noqa: BLE001
            weeks.append(SourceWeek(source.key, source.name, problem=f"목록 수집 실패({type(e).__name__})"))
            continue
        weeks.append(read_source(source, scraper, today=today, limit=limit, max_pages=max_pages))
    return weeks


# --- 화면 -------------------------------------------------------------------

_STYLE = (
    "body{font:16px/1.6 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#1c2430;background:#fff}"
    "h1{font-size:1.5rem}h2{font-size:1.15rem;margin-top:2rem;border-bottom:1px solid #d9dee6}"
    "ul{padding-left:1.2rem}li{margin:.4rem 0}.meta{color:#566072;font-size:.9rem}"
    ".warn{border-left:4px solid #a3261b;padding:.2rem .8rem;background:#fdf3f2}summary{cursor:pointer}"
)


def _item(post: Post, *, tags: bool = False) -> str:
    title = escape(post.title)
    if urlsplit(post.url).scheme in ("http", "https"):
        title = f'<a href="{escape(post.url)}" rel="noreferrer">{title}</a>'
    found = ", ".join(sectors_of(post)) if tags else ""
    meta = " · ".join(escape(x) for x in (post.date or "날짜 없음", post.source_name, found) if x)
    return f'<li>{title}<br><span class="meta">{meta}</span></li>'


def _list(posts: list[Post], *, tags: bool = False) -> str:
    def newest(p: Post) -> tuple[int, str, str]:
        d = parse_post_date(p.date)
        return (-d.toordinal() if d else 0, p.source_name, p.title)
    return "<ul>" + "".join(_item(p, tags=tags) for p in sorted(posts, key=newest)) + "</ul>"


def render(weeks: list[SourceWeek], today: date) -> str:
    """한 장짜리 HTML. 제목·날짜·링크만 싣는다(본문·담당자 연락처 없음)."""
    recent = [p for w in weeks if w.key not in DECISION_DAYS for p in w.posts]
    decided = [p for w in weeks if w.key in DECISION_DAYS for p in w.posts]
    undated = [p for w in weeks for p in w.undated]
    by_sector: dict[str, list[Post]] = {s: [] for s in SECTORS}
    unread: list[Post] = []
    bills = 0
    for post in recent:
        sectors = sectors_of(post)
        for sector in sectors:
            by_sector[sector].append(post)
        if not sectors and post.source_key == ASSEMBLY_SOURCE_KEY:
            bills += 1
        elif not sectors:
            unread.append(post)

    received = sum(w.received for w in weeks)
    body = [f"<h1>금융 규제 한 주 요약 ({today - timedelta(days=WINDOW_DAYS)} ~ {today})</h1>",
            f"<p>새 글 {len(recent)}건, 목록을 받은 소스 {received}/{len(weeks)}곳</p>"]
    if problems := [w for w in weeks if w.problem]:
        body.append('<div class="warn"><p><b>확인이 필요한 소스 '
                    f"{len(problems)}곳</b> — 아래 목록에 이 소스의 글이 빠져 있을 수 있습니다.</p><ul>"
                    + "".join(f"<li>{escape(w.name)}: {escape(w.problem)}</li>" for w in problems) + "</ul></div>")
    body.append('<p class="meta">업권은 제목에 나온 낱말로 나눈 것이라 틀리거나 빠질 수 있습니다. '
                "한 글이 여러 업권에 나올 수 있습니다. 내용은 원문에서 확인하세요.</p>")
    for sector, posts in by_sector.items():
        if posts:
            body.append(f"<h2>{sector} {len(posts)}건</h2>{_list(posts)}")
    if empty := [s for s, posts in by_sector.items() if not posts]:
        body.append(f'<p class="meta">이번 주 글이 없는 업권: {", ".join(empty)}</p>')
    body.append(f"<h2>업권을 읽지 못한 글 {len(unread)}건</h2>" + (_list(unread) if unread else "<p>없음</p>"))
    if bills:
        body.append(f'<p class="meta">이 밖에 업권을 읽지 못한 계류의안 {bills}건은 건수만 적습니다.</p>')
    if any(w.key == ASSEMBLY_SOURCE_KEY for w in weeks):
        body.append(f'<p class="meta">계류의안은 제안일 기준입니다. 제안하고 {WINDOW_DAYS}일 넘게 지나 목록에 오른 의안은 '
                    "여기에 나오지 않습니다(매일 메일에는 나옵니다).</p>")
    if decided:
        days = max(DECISION_DAYS.values())
        body.append(f"<h2>제재·회신사례 (결정일 기준 최근 {days}일) {len(decided)}건</h2>"
                    '<p class="meta">목록에 게시일이 없고 결정일만 있어 이번 주에 올라온 글만 가려낼 수 없습니다.</p>'
                    f"<details><summary>펼쳐 보기</summary>{_list(decided, tags=True)}</details>")
    if undated:
        body.append(f"<h2>날짜를 읽지 못한 글 {len(undated)}건</h2>"
                    f'<p class="meta">이번 주 글인지 알 수 없습니다.</p>{_list(undated, tags=True)}')
    return ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            f"<title>금융 규제 한 주 요약 {today}</title><style>{_STYLE}</style></head>"
            f"<body>{''.join(body)}</body></html>\n")


# --- 실행 -------------------------------------------------------------------

class _SavedLists:
    """--posts 파일로 도는 가짜 목록. 파일에 없는 소스는 '받지 못함'이 된다."""

    def __init__(self, source: SourceConfig, rows: list[dict]):
        self.posts = [Post(source.key, source.name, str(r.get("id") or r["url"]), r["title"], r["url"],
                           r.get("date", "")) for r in rows]

    def fetch_list(self, limit: int, page: int = 1) -> list[Post]:
        return self.posts[(page - 1) * limit:page * limit]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="한 주 글을 업권별로 묶은 HTML 한 장(메일·state 변경 없음)")
    parser.add_argument("--out", type=Path, required=True, help="만들 HTML 파일")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--posts", type=Path,
                        help='네트워크 대신 읽을 JSON: {"소스 key": [{"title", "url", "date"}, …]}')
    parser.add_argument("--today", type=date.fromisoformat, help="기준일(기본: 오늘, KST)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    cfg = load_config(args.config)
    if args.posts:
        saved = json.loads(args.posts.read_text(encoding="utf-8"))

        def build(source: SourceConfig) -> ListSource:
            return _SavedLists(source, saved.get(source.key, []))
    else:
        fetcher = Fetcher(timeout=cfg.fetch.timeout_sec, delay=cfg.fetch.delay_sec)

        def build(source: SourceConfig) -> ListSource:
            return build_scraper(source, fetcher)

    today = args.today or datetime.now(_KST).date()
    weeks = collect(cfg.sources, build, today=today, limit=cfg.fetch.list_limit,
                    max_pages=cfg.fetch.max_pages)
    args.out.write_text(render(weeks, today), encoding="utf-8")
    received = sum(w.received for w in weeks)
    print(f"{args.out}: 목록을 받은 소스 {received}/{len(weeks)}곳")
    if received < min(MIN_SOURCES, len(weeks)) or not weeks:
        print(f"목록을 받은 소스가 {MIN_SOURCES}곳보다 적습니다. 요약이 온전하지 않습니다.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
