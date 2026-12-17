"""검증 도구는 성공한 목록 1페이지 원본도 debug/ 에 남기고, 운영 경로는 그대로인지(네트워크 없음).

정기 검증(verify.yml) 아티팩트로 실제 목록 fixture 를 만들려면 파싱이 성공한 목록의 원본이
있어야 한다. 운영(src/main.py)은 기존처럼 0건일 때만 덤프한다.
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.verify_sources import build_verify_scraper
from src.config import load_config
from src.models import Post
from src.scrapers import build_scraper
from src.scrapers.base import BaseScraper

ROOT = Path(__file__).resolve().parent.parent

HTML_SOURCES = [
    "fsc_press",
    "fsc_legislation",
    "fss_press",
    "fss_admin_guidance",
    "fss_rule_amendment",
    "fss_sanction",
    "fss_mgmt_notice",
    "pipc_notice",
    "pipc_press",
]


class _FakeFetcher:
    """get/text 만 흉내낸다. 요청 URL 을 기록한다."""

    def __init__(self, html):
        self.html = html
        self.requested = []

    def get(self, url, **kwargs):
        self.requested.append(url)
        return url

    def text(self, resp):
        return self.html


def _sources():
    cfg = load_config(ROOT / "config.yaml")
    return {s.key: s for s in cfg.sources}


def _post(key):
    return Post(source_key=key, source_name=key, post_id="1", title="제목", url="https://example.invalid/1")


@pytest.fixture
def parse_ok(monkeypatch):
    """모든 스크래퍼의 _parse_list 를 '1건 성공'으로 바꾼다(마크업과 무관하게 경로만 본다)."""

    def install(scraper):
        monkeypatch.setattr(type(scraper), "_parse_list", lambda self, soup: [_post(self.key)])

    return install


@pytest.mark.parametrize("key", HTML_SOURCES)
def test_html_sources_use_base_fetch_list(key):
    scraper = build_scraper(_sources()[key], _FakeFetcher(""))
    assert type(scraper).fetch_list is BaseScraper.fetch_list


@pytest.mark.parametrize("key", HTML_SOURCES)
def test_verify_dumps_successful_page1(key, tmp_path, monkeypatch, parse_ok):
    monkeypatch.chdir(tmp_path)
    html = f"<html><body>list {key}</body></html>"
    fetcher = _FakeFetcher(html)
    scraper = build_verify_scraper(_sources()[key], fetcher)
    parse_ok(scraper)
    posts = scraper.fetch_list(30, page=1)
    assert len(posts) == 1
    assert len(fetcher.requested) == 1  # 요청 수는 그대로
    dump = tmp_path / "debug" / f"{key}_list.txt"
    assert dump.read_text(encoding="utf-8") == html


@pytest.mark.parametrize("key", HTML_SOURCES)
def test_operating_path_does_not_dump_successful_list(key, tmp_path, monkeypatch, parse_ok):
    monkeypatch.chdir(tmp_path)
    scraper = build_scraper(_sources()[key], _FakeFetcher("<html>ok</html>"))
    parse_ok(scraper)
    assert len(scraper.fetch_list(30, page=1)) == 1
    assert not (tmp_path / "debug").exists()


def test_page2_does_not_overwrite_page1_dump(tmp_path, monkeypatch, parse_ok):
    monkeypatch.chdir(tmp_path)
    fetcher = _FakeFetcher("<html>page1</html>")
    scraper = build_verify_scraper(_sources()["fss_press"], fetcher)
    parse_ok(scraper)
    scraper.fetch_list(30, page=1)
    fetcher.html = "<html>page2</html>"
    scraper.fetch_list(30, page=2)
    assert (tmp_path / "debug" / "fss_press_list.txt").read_text(encoding="utf-8") == "<html>page1</html>"


@pytest.mark.parametrize("builder", [build_scraper, build_verify_scraper])
def test_zero_posts_still_dumped_on_both_paths(builder, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    scraper = builder(_sources()["fsc_press"], _FakeFetcher("<html>empty</html>"))
    monkeypatch.setattr(type(scraper), "_parse_list", lambda self, soup: [])
    assert scraper.fetch_list(30, page=1) == []
    assert (tmp_path / "debug" / "fsc_press_list.txt").read_text(encoding="utf-8") == "<html>empty</html>"


def test_operating_main_does_not_enable_list_dump():
    src = (ROOT / "src" / "main.py").read_text(encoding="utf-8")
    assert "dump_list_html" not in src
    assert "build_verify_scraper" not in src
    assert BaseScraper.dump_list_html is False
