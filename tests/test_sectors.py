"""본문에서 업권과 근거 문구 찾기 (계획 sectors-from-body U1)."""
import json
import time
from pathlib import Path

import pytest

from scripts import read_sectors
from src.models import Post
from src.sectors import (BODY, HEAD_CHARS, MIN_TIMES, QUOTE_CHARS, SOURCE, TITLE, read, read_body, sectors_of)

FIXTURES = Path(__file__).parent / "fixtures"
FILLER = "금융위원회는 제도를 고친다. " * (HEAD_CHARS // 10)


def post(title="업무계획", body="", key="fsc_press"):
    return Post(key, "보도자료", "1", title, "https://example.org/1", "2026-12-30", body)


def names(body):
    return [r.sector for r in read_body(body)]


def test_a_name_in_the_body_comes_with_the_words_around_it():
    body = "금융위는 안내를 강화한다.\n저축은행 및\n여신전문금융회사는\n연체 전에 알려야 한다. 2월에 시행한다."
    saving, credit = read(post(body=body))
    assert (saving.sector, saving.basis, credit.sector) == ("저축은행", BODY, "여신전문")
    assert saving.quote == "저축은행 및 여신전문금융회사는 연체 전에 알려야 한다"


def test_quotes_are_the_letters_of_the_body_and_short():
    for file in ("fsc_posts", "press_audit"):
        for row in json.loads((FIXTURES / "excerpts" / f"{file}.json").read_text(encoding="utf-8")):
            for r in read_body(row["body"]):
                assert r.quote and r.quote in " ".join(row["body"].split()) and len(r.quote) <= QUOTE_CHARS
    long = "가" * 90 + "은행" + "나" * 90
    assert len(read_body(long)[0].quote) <= QUOTE_CHARS and "은행" in read_body(long)[0].quote


@pytest.mark.parametrize("body", ["", "   \n "])
@pytest.mark.parametrize("title, key", [("대부업자와 은행의 채무조정", "fsc_press"), ("전체회의 결과", "pipc_press"), ("업무계획", "fsc_press")])
def test_without_a_body_it_is_what_the_title_says(title, key, body):
    p = post(title, body, key)
    assert tuple(r.sector for r in read(p)) == sectors_of(p)
    assert all(r.basis in (TITLE, SOURCE) and not r.quote for r in read(p))


def test_the_title_is_the_basis_when_both_name_it():
    found = {r.sector: r.basis for r in read(post("은행 점검", "은행과 보험사를 점검했다."))}
    assert found == {"은행": TITLE, "보험": BODY}
    assert read(post("전체회의", "개인정보를 다룬다.", "pipc_press"))[0].basis == SOURCE


@pytest.mark.parametrize("text", ["건강보험 가입자의 대부분", "한국은행 통계", "혈액은행 운영", "대부료 감면", "예금보험공사 공고", "국민성장펀드 투자"])
def test_words_that_only_look_like_a_sector(text):
    assert names(text) == []


@pytest.mark.parametrize("text", [
    "「은행법」과 ｢보험업법 시행령｣을 고친다", "자본시장법, 은행법, 보험업법, 개인정보 보호법에 따른다", "은행업감독규정과 금융투자업규정",
    "자본시장국장이 주재했다", "보험감독국 가상자산조사단", "은행과 (02-0000-0000)", "은행과장 가상인", "은행회관에서 열었다",
    "금융투자협회와 보험연구원, 한국거래소", "증권선물위원회 의결", "유가증권과 채무증권 발행"])
def test_laws_offices_places_and_associations_are_no_basis(text):
    assert names(text) == []


@pytest.mark.parametrize("text", [
    "담당 부서 금융정책과 은행 담당", "담당자: 보험 가상인", "첨부파일 (2) 보험업권 자료.pdf", "(참석자) 은행장, 증권사 대표",
    "▪ (유관기관) 신협, 새마을금고", "(일시/장소) 12.30. 저축은행 본점"])
def test_places_that_do_not_say_whom_it_is_about(text):
    assert names("금융위는 제도를 고친다. " + text) == []


def test_reading_goes_on_after_the_attendees():
    assert names("(참석자) 은행장, 증권사 대표 □ 저축은행의 건전성을 논의했다.") == ["저축은행"]
    assert names("금융회사 담당자 교육을 저축은행부터 한다.") == ["저축은행"]


def test_and_is_not_an_office():
    assert names("은행과 보험사가 참여한다") == ["은행", "보험"]


def test_a_late_name_counts_only_when_it_is_repeated():
    assert names(FILLER + "보험사 사례도 있다.") == []
    assert names(FILLER + "보험사는 알린다. " * MIN_TIMES) == ["보험"]


def test_a_bill_is_read_by_its_title_only():
    assert read(post("근로기준법 일부개정법률안", "은행과 보험사", "assembly_bill")) == ()


def test_a_long_body_is_read_quickly():
    start = time.perf_counter()
    for piece in ("(참석자) ", "「은행", "가", "은행과 보험사, ", "금융투자"):
        read_body(piece * 40_000)
    assert time.perf_counter() - start < 3


def test_the_command_shows_both_readings_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("requests.Session.request", lambda *a, **k: pytest.fail("네트워크"))
    before = sorted((p, p.stat().st_mtime_ns) for p in Path("state").rglob("*"))
    code = read_sectors.main(["--posts", str(FIXTURES / "synthetic" / "sector_bodies.json"), "--only", "fsc_press", "--today", "2026-12-30"])
    out = capsys.readouterr().out
    assert code == 0 and before == sorted((p, p.stat().st_mtime_ns) for p in Path("state").rglob("*"))
    assert "글 3건 (본문을 읽음 3건): 제목·소스에서 읽음 1, 본문에서만 읽음 1, 읽지 못함 1" in out
    assert '본문: 저축은행 (26자/1번) "저축은행 및 여신전문금융회사는' in out and "0000" not in out


def test_the_command_keeps_the_request_interval_and_refuses_a_closed_source(monkeypatch):
    asked = {}

    def lists(cfg, saved):
        asked["delay"] = cfg.fetch.delay_sec
        return lambda source: pytest.fail("열지 않는다")

    monkeypatch.setattr(read_sectors, "list_builder", lists)
    monkeypatch.setattr(read_sectors, "collect", lambda sources, *a, **k: [])
    assert read_sectors.main(["--only", "fsc_press"]) == 1 and asked["delay"] > 0
    with pytest.raises(SystemExit):
        read_sectors.main(["--only", "nothing"])
