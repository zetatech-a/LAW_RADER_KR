"""'고정 공지 반복' 목록 경계 회귀 테스트 — 의안 외 10개 소스 공통.

2026-12-11 pipc_notice 사고(AGENTS.md Lessons): 새 글이 고정 공지로 걸려 모든 목록
페이지 상단에 반복되자, 어느 페이지도 '전부 seen' 이 아니어서 max_pages 까지 훑고
seen 영역 아래의 과거 글을 신규로 잡아 발송했다. 경계 판정은 '이 페이지에서 처음 본
글'(new_on_page)만으로 한다(`src/scrapers/base.py` `BaseScraper.collect`).

이 파일은 같은 성질을 10개 소스 각각의 **실제 파서**(`_parse_list`, better_reply 는
`fetch_list`)를 거쳐 확인한다. 합성 목록 마크업은 U1 점검표
(`docs/verification/list-boundary-audit.md` ⑤열)를 따른다. 네트워크 없이 가짜
fetcher 가 페이지를 돌려준다. 실제 목록에 고정 공지가 있는지는 소스마다 다르며
(`pipc_notice` 만 근거 있음), 여기서는 '있어도 경계 판정이 깨지지 않는다'를 지킨다.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
import yaml

from src.config import SourceConfig
from src.scrapers import build_scraper

_CONFIG = Path(__file__).resolve().parent.parent / "config.yaml"

PAGES = 10          # 합성 목록 페이지 수(= max_pages)
PER_PAGE = 10       # 페이지당 일반 글 수(고정 공지 2행 포함 12행 < list_limit 30)
LIMIT = 30          # config.yaml fetch.list_limit
NEW_PINNED = 9000   # 새로 올라와 고정 공지로 걸린 글(seen 아님)
OLD_PINNED = 8000   # 예전부터 있던 고정 공지(seen)
REGULAR = list(range(5000, 5000 - PAGES * PER_PAGE, -1))  # 최신순 일반 글
SEEN_REGULAR = REGULAR[:25]  # state 에 남은 상위 일반 글. 그 아래는 state 밖(과거 글)


# ---------------------------------------------------------------- 소스별 마크업
# (행 마크업, 페이지 감싸기, 기대 post_id) — U1 점검표 ⑤열.

def _fsc_row(board):
    def row(n):
        return (
            f'<li><div class="subject"><a href="/{board}/{n}" title="보도 {n}">'
            f"보도 {n}</a></div></li>"
        )

    return row


def _fsc_legislation_row(n):
    return (
        f'<li><div class="subject"><a href="/po040301/view?noticeId={n}" '
        f'title="입법예고 {n}">입법예고 {n}</a></div></li>'
    )


def _fss_title_row(path, key, menu):
    def row(n):
        return (
            f'<tr><td>{n}</td><td class="title"><a href="{path}?{key}={n}&amp;menuNo={menu}">'
            f"게시글 {n}</a></td><td>2026-12-01</td></tr>"
        )

    return row


def _fss_sanction_row(n):
    return (
        f"<tr><td>{n}</td><td>회사 {n}</td><td>2026-12-01</td>"
        '<td><a href="/fss/job/openInfo/view.do?menuNo=200476'
        f'&amp;examMgmtNo={n}&amp;emOpenSeq=1">내용보기</a></td></tr>'
    )


def _fss_mgmt_row(n):
    return (
        f"<tr><td>{n}</td><td>회사 {n}</td><td>2026-12-01</td>"
        '<td><a href="/fss.hpdownload?path=/dtm/opn/'
        f'&amp;file=mgmt_{n}.pdf">내용보기</a></td></tr>'
    )


def _pipc_row(bbs, mcode):
    def row(n):
        return (
            '<tr><td class="subject"><a href="/np/cop/bbs/selectBoardArticle.do?'
            f'bbsId={bbs}&amp;mCode={mcode}&amp;nttId={n}">공지 {n}</a></td>'
            '<td class="date">2026-12-01</td></tr>'
        )

    return row


def _ul(rows):
    return "<html><body><ul>" + "".join(rows) + "</ul></body></html>"


def _table(rows):
    return "<html><body><table><tbody>" + "".join(rows) + "</tbody></table></body></html>"


# key -> (row 함수, 페이지 감싸기, post_id 함수)
HTML_SOURCES = {
    "fsc_press": (_fsc_row("no010101"), _ul, lambda n: f"path:{n}"),
    "fsc_legislation": (_fsc_legislation_row, _ul, lambda n: f"noticeId:{n}"),
    "fss_press": (
        _fss_title_row("/fss/bbs/B0000188/view.do", "nttId", "200218"),
        _table,
        lambda n: f"nttId:{n}",
    ),
    "fss_admin_guidance": (
        _fss_title_row("/fss/job/admnPrvntc/view.do", "seqno", "200491"),
        _table,
        lambda n: f"seqno:{n}",
    ),
    "fss_rule_amendment": (
        _fss_title_row("/fss/job/lrgRegItnPrvntc/view.do", "lrgSlno", "200489"),
        _table,
        lambda n: f"lrgSlno:{n}",
    ),
    "fss_sanction": (_fss_sanction_row, _table, lambda n: f"exam:{n}_1"),
    "fss_mgmt_notice": (_fss_mgmt_row, _table, lambda n: f"file:mgmt_{n}.pdf"),
    "pipc_notice": (_pipc_row("BS061", "C010010000"), _table, lambda n: f"nttId:{n}"),
    "pipc_press": (_pipc_row("BS074", "C020010000"), _table, lambda n: f"nttId:{n}"),
}
ALL_SOURCES = sorted([*HTML_SOURCES, "better_reply"])


# ---------------------------------------------------------------- 가짜 fetcher

class _HtmlListFetcher:
    """페이지 번호를 URL 쿼리(PAGE_PARAM)에서 읽어 해당 페이지 HTML 을 돌려준다."""

    def __init__(self, pages: dict[int, str], page_param: str):
        self.pages = pages
        self.page_param = page_param
        self.requested: list[int] = []

    def get(self, url, referer=None, **kw):
        page = int(parse_qs(urlparse(url).query).get(self.page_param, ["1"])[0])
        self.requested.append(page)
        return self.pages.get(page, "<html><body></body></html>")

    def text(self, resp):
        return resp


class _Resp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


class _JsonListFetcher:
    """better_reply 용 — DataTables POST 의 start/length 로 페이지를 고른다."""

    def __init__(self, pages: dict[int, list[dict]]):
        self.pages = pages
        self.requested: list[int] = []

    def post(self, url, *, data=None, referer=None, **kw):
        page = int(data["start"]) // int(data["length"]) + 1
        self.requested.append(page)
        return _Resp({"data": self.pages.get(page, [])})


def _better_record(n):
    return {
        "dataIdx": n,
        "title": f"회신 {n}",
        "pastreqType": "법령해석",
        "replyRegDate": "2026-12-01",
    }


# ---------------------------------------------------------------- 공통 구성

def _config_sources() -> dict[str, dict]:
    raw = yaml.safe_load(_CONFIG.read_text(encoding="utf-8"))
    return {s["key"]: s for s in raw["sources"]}


def _source_config(key: str) -> SourceConfig:
    s = _config_sources()[key]
    return SourceConfig(key=s["key"], name=s["name"], type=s["type"], list_url=s["list_url"])


def _page_ids(page: int, top_new: int | None) -> list[int]:
    """한 페이지의 글 번호: 고정 공지 2건(매 페이지 반복) + 일반 글."""
    ids = [NEW_PINNED, OLD_PINNED]
    regular = REGULAR[(page - 1) * PER_PAGE : page * PER_PAGE]
    if top_new is not None and page == 1:
        regular = [top_new, *regular[:-1]]
    return ids + regular


def _run(key: str, *, top_new: int | None = None):
    source = _source_config(key)
    if key == "better_reply":
        fetcher = _JsonListFetcher(
            {p: [_better_record(n) for n in _page_ids(p, top_new)] for p in range(1, PAGES + 1)}
        )
        post_id = lambda n: f"dataIdx:{n}"  # noqa: E731
    else:
        row, wrap, post_id = HTML_SOURCES[key]
        scraper_cls_param = build_scraper(source, fetcher=None).PAGE_PARAM
        fetcher = _HtmlListFetcher(
            {p: wrap(row(n) for n in _page_ids(p, top_new)) for p in range(1, PAGES + 1)},
            scraper_cls_param,
        )
    scraper = build_scraper(source, fetcher=fetcher)
    seen = {post_id(OLD_PINNED)} | {post_id(n) for n in SEEN_REGULAR}
    result = scraper.collect(LIMIT, seen_ids=seen, max_pages=PAGES)
    return result, fetcher, post_id


# ---------------------------------------------------------------- 테스트

def test_covers_every_non_assembly_source_in_config():
    """config.yaml 의 의안 외 소스가 늘거나 바뀌면 이 파일에 케이스를 추가하게 한다."""
    non_assembly = sorted(
        k for k, s in _config_sources().items() if s["type"] != "assembly_bill"
    )
    assert non_assembly == ALL_SOURCES
    assert len(ALL_SOURCES) == 10


@pytest.mark.parametrize("key", ALL_SOURCES)
def test_synthetic_page_parses_through_real_parser(key, monkeypatch, tmp_path):
    """전제 확인: 합성 1페이지가 실제 파서에서 12건(고정 공지 2 + 일반 10)으로 읽힌다.
    마크업이 파서와 어긋나 0건이 되면 아래 경계 테스트가 엉뚱한 이유로 통과할 수 있다."""
    monkeypatch.chdir(tmp_path)  # 0건이면 debug/ 덤프가 생기므로 격리
    _, fetcher, post_id = _run(key)
    source = _source_config(key)
    scraper = build_scraper(source, fetcher=fetcher)
    ids = [p.post_id for p in scraper.fetch_list(LIMIT, page=1)]
    assert ids == [post_id(n) for n in _page_ids(1, None)]


@pytest.mark.parametrize("key", ALL_SOURCES)
def test_new_pinned_repeated_on_every_page_does_not_sweep_old_posts(key, monkeypatch, tmp_path):
    """새 고정 공지가 모든 페이지 상단에 반복되고 나머지는 이미 본 글:
    2페이지에서 경계에 닿고, 신규는 고정 공지 1건뿐이다."""
    monkeypatch.chdir(tmp_path)
    result, fetcher, post_id = _run(key)

    assert [p.post_id for p in result.posts] == [post_id(NEW_PINNED)]
    assert result.reached_boundary is True
    assert fetcher.requested == [1, 2]  # 1페이지는 새 고정 공지가 있어 경계 아님


@pytest.mark.parametrize("key", ALL_SOURCES)
def test_new_regular_post_alongside_repeated_new_pinned(key, monkeypatch, tmp_path):
    """같은 상황에 1페이지 일반 글 1건이 새로 올라와도 둘 다 한 번씩만 잡고 2페이지에서 멈춘다."""
    monkeypatch.chdir(tmp_path)
    result, fetcher, post_id = _run(key, top_new=5001)

    assert [p.post_id for p in result.posts] == [post_id(NEW_PINNED), post_id(5001)]
    assert result.reached_boundary is True
    assert fetcher.requested == [1, 2]
