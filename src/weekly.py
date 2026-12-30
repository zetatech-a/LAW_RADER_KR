"""한 주 글을 업권별로 묶은 HTML 한 장.

    python -m src.weekly --out weekly.html
    python -m src.weekly --out weekly.html --sectors 대부,저축은행   # 고른 업권과 업권을 읽지 못한 글만
    python -m src.weekly --out weekly.html --posts 저장한목록.json --today 2026-12-24   # 네트워크 없이

켜진 소스의 **목록만** 읽는다(첨부·AI 없음). 예외는 의견 제출 마감이 있는 예고 3개 소스로,
마감일을 알려면 상세 페이지를 열어야 한다(src/deadlines.py, 소스당 30건까지). 메일을 보내지 않고 state/ 를 읽지도
쓰지도 않는다. 요청 간격과 최대 페이지 수는 운영 수집과 같은 설정(fetch.*)을 따른다.

보여 주지 못한 것을 숨기지 않는다: 목록을 받지 못한 소스, 도중에 끊긴 소스, 날짜나
업권을 읽지 못한 글이 건수와 함께 나온다. 목록을 받은 소스가 MIN_SOURCES 개보다 적으면
HTML 은 쓰되 종료 코드 1 로 끝난다.
"""
from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from .backlog_guard import SOURCE_DEFAULT_MAX_AGE_DAYS, parse_post_date
from .config import Config, SourceConfig, load_config
from .deadlines import NOTICE_DAYS, NOTICE_SOURCES, Deadline, read_deadlines
from .fetcher import Fetcher
from .lawlinks import of as law_links
from .models import ASSEMBLY_SOURCE_KEY, Post
from .scrapers import build_scraper
from .sectors import SECTORS, sectors_of

log = logging.getLogger(__name__)

_KST = timezone(timedelta(hours=9))
# 오늘과 그 앞 7일. 매주 같은 요일에 만들면 하루가 겹쳐, 지난번을 만든 뒤에 올라온 글도 들어온다.
WINDOW_DAYS = 7
MIN_SOURCES = 8
# 목록 날짜가 게시일이 아니라 결정일인 소스(backlog_guard 와 같은 표). 결정 뒤 몇 주~몇 달
# 지나 게시되므로 7일로 자르면 새 글이 사라진다. 따로 모아 '결정일 기준'으로 싣는다.
DECISION_DAYS = SOURCE_DEFAULT_MAX_AGE_DAYS


class ListSource(Protocol):
    def fetch_list(self, limit: int, page: int = 1) -> list[Post]: ...
    def open_page(self, post: Post) -> str: ...


@dataclass
class SourceWeek:
    """한 소스에서 읽은 결과. problem 이 있으면 목록을 받지 못했거나 끝까지 읽지 못한 것이다."""

    key: str
    name: str
    received: bool = False
    problem: str = ""
    posts: list[Post] = field(default_factory=list)      # 기간 안
    undated: list[Post] = field(default_factory=list)    # 날짜를 읽지 못함
    notices: list[Post] = field(default_factory=list)    # 마감일을 읽을 예고(최근 NOTICE_DAYS 일, 날짜 없는 글 포함)
    deadlines: list[Deadline] = field(default_factory=list)


def read_source(source: SourceConfig, scraper: ListSource, *, today: date, limit: int,
                max_pages: int, since: date | None = None) -> SourceWeek:
    """기간 안의 글이 더 없을 때까지 목록을 읽는다. 어떤 실패도 밖으로 던지지 않는다.

    ``since`` 를 주면 기본 기간 대신 그날부터의 글을 모은다(src/digest.py 가 쓴다).
    """
    week = SourceWeek(source.key, source.name)
    shown_from = since or today - timedelta(days=DECISION_DAYS.get(source.key, WINDOW_DAYS))
    is_notice = source.key in NOTICE_SOURCES
    oldest = min(shown_from, today - timedelta(days=NOTICE_DAYS)) if is_notice else shown_from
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
        week.posts += [p for p, d in dated if d is not None and d >= shown_from]
        if is_notice:
            week.notices += [p for p, d in dated if d is None or d >= oldest]
        if source.key == ASSEMBLY_SOURCE_KEY and since is None:
            all_days += [d for _, d in dated if d is not None]
            # 의안 목록에는 고정 공지가 없다. 오래된 제안일이 기간 안의 의안보다 위에 있으면 늦게 오른 것이다.
            last = max((i for i, d in enumerate(all_days) if d >= oldest), default=0)
            if late := sum(d < oldest for d in all_days[:last]):
                week.problem = f"제안일이 {WINDOW_DAYS}일보다 오래된 의안 {late}건이 새 의안 사이에 있음(늦게 목록에 오른 것일 수 있음)"
        if not inside:
            return week
    week.problem = f"{max_pages}쪽까지만 읽음(더 오래된 글이 남아 있을 수 있음)"
    return week


def collect(sources: list[SourceConfig], build, *, today: date, limit: int, max_pages: int,
            since: Callable[[str], date] | None = None) -> list[SourceWeek]:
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
        week = read_source(source, scraper, today=today, limit=limit, max_pages=max_pages,
                           since=since(source.key) if since else None)
        if week.notices:
            week.deadlines = read_deadlines(week.notices, scraper.open_page)
        weeks.append(week)
    return weeks


# --- 화면 -------------------------------------------------------------------

_STYLE = (
    "body{font:16px/1.6 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#1c2430;background:#fff}"
    "h1{font-size:1.5rem}h2{font-size:1.15rem;margin-top:2rem;border-bottom:1px solid #d9dee6}"
    "ul{padding-left:1.2rem}li{margin:.4rem 0}.meta{color:#566072;font-size:.9rem}"
    "table{border-collapse:collapse;width:100%}th,td{text-align:left;vertical-align:top;padding:.4rem .6rem .4rem 0;border-bottom:1px solid #d9dee6}"
    ".day{white-space:nowrap}.warn{border-left:4px solid #a3261b;padding:.2rem .8rem;background:#fdf3f2}summary{cursor:pointer}"
)


def _title(post: Post) -> str:
    title = escape(post.title)
    if urlsplit(post.url).scheme in ("http", "https"):
        title = f'<a href="{escape(post.url)}" rel="noreferrer">{title}</a>'
    return title


def _item(post: Post, *, tags: bool = False) -> str:
    found = ", ".join(sectors_of(post)) if tags else ""
    meta = " · ".join(escape(x) for x in (post.date or "날짜 없음", post.source_name, found) if x)
    laws = "".join(f' · <a href="{escape(x.url)}" rel="noreferrer">{escape(x.label)}</a>'
                   for x in law_links(post))
    return f'<li>{_title(post)}<br><span class="meta">{meta}{laws}</span></li>'


def _list(posts: list[Post], *, tags: bool = False) -> str:
    def newest(p: Post) -> tuple[int, str, str]:
        d = parse_post_date(p.date)
        return (-d.toordinal() if d else 0, p.source_name, p.title)
    return "<ul>" + "".join(_item(p, tags=tags) for p in sorted(posts, key=newest)) + "</ul>"


def pick(weeks: list[SourceWeek], chosen: tuple[str, ...], today: date) -> tuple[list[SourceWeek], int]:
    """고른 업권의 글과 업권을 읽지 못한 글만 남긴 결과와 뺀 글 수(같은 글은 한 번만 센다)."""
    def keep(post: Post) -> bool:
        found = sectors_of(post)
        return not found or bool(set(found) & set(chosen))

    left_out: set[tuple[str, str]] = set()
    kept = []
    for week in weeks:
        # 화면에 나왔을 글만 센다: 마감이 지난 예고는 고르지 않아도 나오지 않는다.
        shown = [*week.posts, *week.undated, *(d.post for d in week.deadlines if d.date is None or d.date >= today)]
        left_out |= {(p.source_key, p.post_id) for p in shown if not keep(p)}
        kept.append(replace(week, posts=[p for p in week.posts if keep(p)], undated=[p for p in week.undated if keep(p)],
                            deadlines=[d for d in week.deadlines if keep(d.post)]))
    return kept, len(left_out)


def _deadline_table(weeks: list[SourceWeek], today: date) -> str:
    """아직 남은 마감을 가까운 순서로. 날짜를 읽지 못한 예고는 맨 아래에 이유와 함께 남긴다."""
    found = [d for w in weeks for d in w.deadlines]
    ahead = sorted((d for d in found if d.date and d.date >= today), key=lambda d: (d.date, d.post.title))
    unclear = [d for d in found if d.date is None]
    head = f"<h2>의견 제출 마감 {len(ahead)}건</h2>"
    if not ahead and not unclear:
        return head + '<p class="meta">읽은 예고 가운데 마감이 남은 것이 없습니다.</p>'
    rows = []
    for d in ahead + unclear:
        if d.date:
            left = (d.date - today).days
            when = f"<b>{d.date}</b><br>" + ("오늘 마감" if not left else f"{left}일 남음")
        else:
            when = "<b>날짜 확인 필요</b>"
        why = f"{d.note}: {d.raw}" if d.note and d.raw else d.note
        meta = " · ".join(escape(x) for x in (
            d.post.source_name, f"{d.post.date or '날짜 없음'} 게시", ", ".join(sectors_of(d.post)), why) if x)
        rows.append(f'<tr><td class="day">{when}</td><td>{_title(d.post)}<br><span class="meta">{meta}</span></td></tr>')
    note = f" 날짜를 읽지 못한 예고 {len(unclear)}건은 아래쪽에 있습니다." if unclear else ""
    return (f'{head}<p class="meta">최근 {NOTICE_DAYS}일 안에 게시된 예고를 읽었습니다.{note}</p>'
            f'<table><thead><tr><th>마감</th><th>예고</th></tr></thead><tbody>{"".join(rows)}</tbody></table>')


def render(weeks: list[SourceWeek], today: date, chosen: tuple[str, ...] = ()) -> str:
    """한 장짜리 HTML. 제목·날짜·링크만 싣는다(본문·담당자 연락처 없음). ``chosen`` 이 있으면 그 업권만."""
    left_out = 0
    if chosen:
        weeks, left_out = pick(weeks, chosen, today)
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
    if chosen:
        body.append(f"<p>고른 업권: <b>{', '.join(chosen)}</b>. 다른 업권의 글 {left_out}건은 뺐고, "
                    "업권을 읽지 못한 글은 모두 남겼습니다.</p>")
    if problems := [w for w in weeks if w.problem]:
        body.append('<div class="warn"><p><b>확인이 필요한 소스 '
                    f"{len(problems)}곳</b> — 아래 목록에 이 소스의 글이 빠져 있을 수 있습니다.</p><ul>"
                    + "".join(f"<li>{escape(w.name)}: {escape(w.problem)}</li>" for w in problems) + "</ul></div>")
    body.append('<p class="meta">업권은 제목에 나온 낱말로 나눈 것이라 틀리거나 빠질 수 있습니다. '
                "한 글이 여러 업권에 나올 수 있습니다. 내용은 원문에서 확인하세요.</p>")
    if any(w.key in NOTICE_SOURCES for w in weeks):
        body.append(_deadline_table(weeks, today))
    for sector, posts in by_sector.items():
        if posts and (not chosen or sector in chosen):
            body.append(f"<h2>{sector} {len(posts)}건</h2>{_list(posts)}")
    if empty := [s for s, posts in by_sector.items() if not posts and (not chosen or s in chosen)]:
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

class _LiveLists:
    """운영 수집기의 목록 읽기에 상세 한 쪽 열기를 더한 것(첨부는 받지 않는다)."""

    def __init__(self, source: SourceConfig, fetcher: Fetcher):
        self.source, self.fetcher = source, fetcher
        self.fetch_list = build_scraper(source, fetcher).fetch_list

    def open_page(self, post: Post) -> str:
        return self.fetcher.text(self.fetcher.get(post.url, referer=self.source.list_url))


class _SavedLists:
    """--posts 파일로 도는 가짜 목록. 파일에 없는 소스는 '받지 못함'이 된다."""

    def __init__(self, source: SourceConfig, rows: list[dict]):
        self.posts = [Post(source.key, source.name, str(r.get("id") or r["url"]), r["title"], r["url"],
                           r.get("date", "")) for r in rows]
        self.pages = {p.post_id: r["detail"] for p, r in zip(self.posts, rows) if "detail" in r}

    def fetch_list(self, limit: int, page: int = 1) -> list[Post]:
        return self.posts[(page - 1) * limit:page * limit]

    def open_page(self, post: Post) -> str:
        return self.pages[post.post_id]


def _sectors(value: str) -> tuple[str, ...]:
    """쉼표로 나눈 업권 이름. 모르는 이름은 고를 수 있는 이름을 보이고 멈춘다."""
    names = {n.strip() for n in value.split(",") if n.strip()}
    if unknown := sorted(names - set(SECTORS)):
        raise argparse.ArgumentTypeError(f"모르는 업권: {', '.join(unknown)}. 고를 수 있는 업권: {', '.join(SECTORS)}")
    if not names:
        raise argparse.ArgumentTypeError(f"업권을 하나 이상 고르세요: {', '.join(SECTORS)}")
    return tuple(s for s in SECTORS if s in names)


def list_builder(cfg: Config, saved: Path | None) -> Callable[[SourceConfig], ListSource]:
    """소스마다 목록 읽는 객체를 만드는 함수. ``saved`` 가 있으면 네트워크 대신 그 JSON 을 읽는다."""
    if saved:
        rows = json.loads(saved.read_text(encoding="utf-8"))
        return lambda source: _SavedLists(source, rows.get(source.key, []))
    fetcher = Fetcher(timeout=cfg.fetch.timeout_sec, delay=cfg.fetch.delay_sec)
    return lambda source: _LiveLists(source, fetcher)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="한 주 글을 업권별로 묶은 HTML 한 장(메일·state 변경 없음)")
    parser.add_argument("--out", type=Path, required=True, help="만들 HTML 파일")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--posts", type=Path,
                        help='네트워크 대신 읽을 JSON: {"소스 key": [{"title", "url", "date", "detail"(예고의 상세 HTML)}, …]}')
    parser.add_argument("--sectors", type=_sectors, default=(), help="볼 업권(쉼표로 구분). 업권을 읽지 못한 글은 늘 싣는다")
    parser.add_argument("--today", type=date.fromisoformat, help="기준일(기본: 오늘, KST)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    cfg = load_config(args.config)
    today = args.today or datetime.now(_KST).date()
    weeks = collect(cfg.sources, list_builder(cfg, args.posts), today=today, limit=cfg.fetch.list_limit,
                    max_pages=cfg.fetch.max_pages)
    args.out.write_text(render(weeks, today, args.sectors), encoding="utf-8")
    received = sum(w.received for w in weeks)
    print(f"{args.out}: 목록을 받은 소스 {received}/{len(weeks)}곳")
    if received < min(MIN_SOURCES, len(weeks)) or not weeks:
        print(f"목록을 받은 소스가 {MIN_SOURCES}곳보다 적습니다. 요약이 온전하지 않습니다.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
