"""라이브 검증 도구 — 각 소스의 파서/페이지 파라미터가 실제로 동작하는지 점검.

이 스크립트는 메일을 보내지 않고 상태(state)도 바꾸지 않습니다.
인터넷 접속이 되는 환경(개인 PC, 또는 GitHub Actions 러너)에서 실행하세요.

각 소스에 대해 보고:
  - 1페이지 목록 건수 + 상위 제목/날짜/URL 샘플
  - 2페이지가 1페이지와 다른지(= PAGE_PARAM 페이지네이션 작동 여부)
  - 첫 글 상세(enrich) 시 본문 길이 / 첨부 개수(추출 여부)
  - 목록 원본을 debug/<key>_list.txt 로 덤프(셀렉터 튜닝·실제 목록 fixture 용)
    · 기본 fetch_list 를 쓰는 HTML 게시판 9개: 1페이지 파싱이 성공해도 원본 HTML 을 남긴다
      (build_verify_scraper 가 dump_list_html 을 켠다. 운영 src/main.py 는 0건일 때만 덤프)
    · JSON 목록 소스(better_reply, assembly_bill): 기존대로 목록 0건일 때만 응답 JSON 을 남긴다

사용:
  python scripts/verify_sources.py                 # 전체
  python scripts/verify_sources.py --only fss_press,fsc_press
  python scripts/verify_sources.py --no-enrich     # 상세/첨부 점검 생략(빠름)
"""
import argparse
import os
import sys
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.config import load_config
from src.fetcher import Fetcher
from src.models import FSS_SECTION_TITLES_BY_SOURCE
from src.scrapers import build_scraper
from src.scrapers.base import BaseScraper

OK = "✅"
WARN = "⚠️"
FAIL = "❌"
# 목록은 됐지만 상세가 안 된 상태. '전체 성공'과 구분해야 한다 — 의안은 상세 본문이
# 곧 요약 입력이라, 목록만 되고 본문이 비면 메일에 제목·링크만 나간다.
PARTIAL = "🟠"

# 상세 본문(body)이 반드시 있어야 하는 소스.
# 다른 소스는 상세가 PDF 직접 다운로드(fss_mgmt_notice)거나, 상세 주소가 확인된 구분만
# 수집하는 소스(better_reply — 현장건의 과제 등은 목록 링크만)라 body 가 비는 것이
# 정상이므로 기존 판정 기준(본문·첨부·구조화항목 중 하나)을 유지한다.
_BODY_REQUIRED = {"assembly_bill"}

# 상세 본문에 반드시 들어 있어야 하는 표식(선언한 소스만 검사한다).
# 회신사례는 질의요지·회답이 모두 있을 때만 본문을 만들므로, 둘 중 하나라도 빠지면
# 본문이 통째로 비어 나간다. 그 상태를 초록불로 넘기면 상세 파서가 깨진 채 운영된다.
# 이유는 포털에서 비어 있는 회신이 있는 선택 항목이라 필수 표식에 넣지 않는다
# (넣으면 이유가 정상적으로 빈 표본이 거짓 부분 실패로 보고된다).
_REQUIRED_BODY_MARKERS = {"better_reply": ("[질의요지]", "[회답]")}

# 회신사례는 구분마다 상세 endpoint 가 다르다. 한쪽만 검증하고 초록불을 내면, 아직
# 라이브 확인 전인 'OpinionDetail.do + muNo=117' 조합이 통째로 실패해도 드러나지 않는다.
# 그래서 이 소스는 endpoint 유형별로 한 건씩 따로 검증한다(URL path basename 기준).
_REPLY_DETAIL_ENDPOINTS = {
    "lawreqdetail.do": "법령해석",
    "opiniondetail.do": "비조치의견서",
}
_REPLY_ENDPOINT_SOURCES = {"better_reply"}

# 의안은 여러 건을 표본으로 본다. 목록 맨 위는 갓 접수된 의안이라 원문이 아직 없을 수
# 있어(PENDING), 첫 건만 보면 '등록 대기'와 '수집 고장'을 구분할 수 없다.
_ASSEMBLY_SAMPLE = 3


def _sample(posts, n=5):
    lines = []
    for p in posts[:n]:
        lines.append(f"      - [{p.date or '날짜?'}] {p.title[:60]}")
        lines.append(f"        {p.url}")
    return "\n".join(lines)


def verify_source(scraper, list_limit, do_enrich, assembly_sample=_ASSEMBLY_SAMPLE):
    key = scraper.key
    report = {"key": key, "name": scraper.name}

    # --- 1페이지 ---
    try:
        page1 = scraper.fetch_list(list_limit, page=1)
    except Exception as e:  # noqa: BLE001
        report["status"] = FAIL
        report["detail"] = f"1페이지 수집 실패: {e}"
        return report, None

    report["page1_count"] = len(page1)
    if not page1:
        report["status"] = FAIL
        report["detail"] = "1페이지 파싱 0건 — 셀렉터/AJAX 확인 필요(debug 덤프 참고)"
        return report, page1

    # --- 2페이지(페이지네이션 작동 확인) ---
    # HTML(PAGE_PARAM)뿐 아니라 POST/API 로 page 인자 페이지네이션하는 소스(SUPPORTS_
    # PAGINATION=True)도 실제로 2페이지를 요청해 오프셋 무시 여부까지 검증한다.
    page2: list = []          # 상세 표본 풀로 재사용한다(추가 요청을 만들지 않는다)
    if scraper.paginates:
        how = getattr(scraper, "PAGE_PARAM", None) or "page/offset"
        try:
            page2 = scraper.fetch_list(list_limit, page=2)
            ids1 = {p.post_id for p in page1}
            ids2 = {p.post_id for p in page2}
            if not page2:
                report["pagination"] = f"{WARN} 2페이지 0건(1페이지만 있거나 파라미터 무시)"
            elif ids2 - ids1:
                report["pagination"] = f"{OK} 2페이지가 1페이지와 다름(작동)"
            else:
                report["pagination"] = f"{WARN} 2페이지가 1페이지와 동일({how} 무시된 듯)"
        except Exception as e:  # noqa: BLE001
            report["pagination"] = f"{WARN} 2페이지 수집 실패: {e}"
    else:
        report["pagination"] = "— (페이지네이션 미지원 소스)"

    # --- 상세/첨부(enrich) ---
    if do_enrich and key in _BODY_REQUIRED:
        return _verify_assembly_detail(scraper, page1, report, assembly_sample), page1

    if do_enrich and key in _REPLY_ENDPOINT_SOURCES:
        # 이미 받아 둔 2페이지를 표본 풀에 함께 넣는다(추가 HTTP 요청 없음).
        return _verify_reply_details(scraper, page1 + page2, report, key), page1

    if do_enrich:
        # 한 소스 안에 상세 수집 대상과 비대상이 섞일 수 있다(회신사례는 구분별로
        # 상세 endpoint 가 확인된 글만 상세 페이지가 있다). 비대상 글을 표본으로 잡으면
        # 상세 파서를 한 번도 검증하지 못한 채 초록불이 나가므로 대상인 글을 고른다.
        first = _enrichable_sample(scraper, page1)
        if first is None:
            report["status"] = PARTIAL
            report["list_ok"] = True
            report["body_len"] = 0
            report["enrich_ok"] = False
            report["detail_ok"] = False
            report["enrich"] = f"{WARN} 상세 검증 표본 없음(1페이지에 상세 수집 대상 글이 없음)"
            report["detail"] = (
                f"목록 수집 성공({len(page1)}건) / 1페이지에 상세 수집 대상 글이 없어 "
                "상세 파서를 검증하지 못했습니다. 지원 유형이 나올 때까지 "
                "fetch.list_limit 을 늘려 재확인하세요."
            )
            return report, page1
        enrich_error = None
        try:
            scraper.enrich(first)
            body_len = len(first.body or "")
            n_att = len(first.attachments)
            n_dl = sum(1 for a in first.attachments if a.data)
            # 구조화 항목만 채우는 소스(검사결과 제재)는 body 가 비어 있는 것이 정상이므로
            # details 도 '상세 수집 성공'으로 센다.
            n_details = len(first.details)
            detail_note = f" / 구조화 항목 {n_details}개" if n_details else ""
            report["body_len"] = body_len
            report["enrich"] = (
                f"본문 {body_len}자 / 첨부 {n_att}개(다운로드 {n_dl}개){detail_note}"
            )
            # 구조화 항목은 원문 그대로 옮긴 값이라, 개수만으로는 맞게 뽑았는지 알 수 없다
            # (세칙 예고 4개 항목 등). 라이브 검증 로그에서 값까지 확인할 수 있게 남긴다.
            report["sample_url"] = first.url
            report["details"] = list(first.details)
            # 성공 판정은 main.py 와 같은 기준을 쓴다(스크래퍼가 계약을 선언했으면
            # 그 판정). 두 곳이 어긋나면 운영 통계와 라이브 검증 결과가 달라진다.
            success_hook = getattr(scraper, "enrich_succeeded", None)
            report["enrich_ok"] = (
                bool(success_hook(first))
                if success_hook is not None
                else (body_len > 0 or n_att > 0 or n_details > 0)
            )
        except Exception as e:  # noqa: BLE001
            enrich_error = e
            report["body_len"] = 0
            report["enrich"] = f"{WARN} enrich 실패: {e}"
            report["enrich_ok"] = False

        # 본문 표식을 선언한 소스는 '본문이 비어도 OK' 예외를 적용하지 않는다.
        missing = [m for m in _REQUIRED_BODY_MARKERS.get(key, ()) if m not in (first.body or "")]
        if missing:
            report["status"] = PARTIAL
            report["list_ok"] = True
            report["detail_ok"] = False
            report["detail"] = (
                f"목록 수집 성공({len(page1)}건) / 상세 본문에 {' '.join(missing)} 가 "
                f"없습니다({first.url}) — 부분 본문은 요약 입력으로 쓰지 않아 본문이 통째로 "
                "비워집니다. 상세 마크업을 확인하세요."
            )
            return report, page1

        # 상세 수집이 **스크래퍼가 선언한 계약을 만족하지 못했으면** 초록불이 아니다.
        #
        # 예전에는 여기서 enrich_ok 를 계산해 놓고도 아래 `status = OK` 로 덮어써서,
        # enrich_succeeded() 가 False 인 소스가 ✅ 로 보고되고 exit code 도 0 이었다
        # (detail_ok 만 False 로 남아 요약 줄에도 드러나지 않았다). 상세 계약을 엄격히
        # 선언한 소스일수록 그 선언이 라이브 검증에서 아무 효과가 없는 셈이었다.
        #
        # 소스별 특례가 아니라 generic 계약으로 고친다 — 첨부만 남고 본문 파서가 깨진
        # 상태를 초록불로 넘기지 않는 것은 어느 소스에나 옳다. 기본 판정
        # (본문·구조화항목·첨부 중 하나)을 쓰는 소스는 종전과 똑같이 통과한다
        # (PDF 직접 다운로드 소스·구조화 항목 소스 등).
        if not report.get("enrich_ok", True):
            report["status"] = PARTIAL
            report["list_ok"] = True
            report["detail_ok"] = False
            report["detail"] = _enrich_contract_failure(
                key, first, len(page1), enrich_error
            )
            return report, page1

    report["status"] = OK
    report["list_ok"] = True
    report["detail_ok"] = report.get("enrich_ok", True)
    return report, page1


def _enrich_contract_failure(key, post, list_count, error) -> str:
    """상세 계약 미충족을 진단할 수 있는 한 줄 설명(소스 key·URL·본문 길이·첨부 수)."""
    body_len = len(getattr(post, "body", "") or "")
    n_att = len(getattr(post, "attachments", ()) or ())
    n_details = len(getattr(post, "details", ()) or ())
    cause = (
        f"enrich 가 {type(error).__name__} 예외로 중단됨({error})"
        if error is not None
        else "enrich 는 정상 종료했으나 스크래퍼의 enrich_succeeded() 계약을 만족하지 못함"
    )
    # 원문 항목 전용 소스(세칙·행정지도 예고)는 본문·AI 요약을 쓰지 않고, 못 뽑은 항목 자리에
    # 누락 안내를(전부 못 뽑으면 '상세 내용 추출 실패' 안내를) 싣는다(src/notifier.py).
    effect = (
        "원문 항목을 다 뽑지 못하면 메일에 누락 항목 안내가(전부 못 뽑으면 '상세 내용 추출 실패 "
        "— 원문 페이지에서 확인해 주세요.' 가) 실리고 AI 요약으로 대체하지 않습니다"
        if key in FSS_SECTION_TITLES_BY_SOURCE
        else "본문이 비면 AI 요약 입력이 없어 메일에 제목·링크만 실립니다"
    )
    return (
        f"[{key}] 목록 수집 성공({list_count}건) / 상세 수집 실패 — {cause}. "
        f"표본 {post.url} · 본문 {body_len}자 · 첨부 {n_att}개 · 구조화 항목 {n_details}개. "
        f"{effect} — debug/ 덤프로 상세 마크업을 확인하세요."
    )


def _enrichable_sample(scraper, page1):
    """상세 수집 대상인 첫 글. 대상이 하나도 없으면 None.

    per-post 훅(BaseScraper.supports_enrich)이 없는 스크래퍼는 기존대로 첫 글을 쓴다.
    """
    hook = getattr(scraper, "supports_enrich", None)
    if hook is None:
        return page1[0]
    for p in page1:
        if hook(p):
            return p
    return None


def _detail_endpoint(post) -> str:
    """상세 URL 의 파일명(소문자). 목록 URL 폴백이면 endpoint map 에 없는 값이 나온다."""
    return urlparse(post.url or "").path.rsplit("/", 1)[-1].lower()


def _verify_reply_details(scraper, pool, report, key):
    """회신사례 상세를 **endpoint 유형별로** 한 건씩 검증한다.

    첫 지원 글 하나만 보면 목록 앞머리가 전부 법령해석일 때 비조치의견서 경로가 통째로
    실패해도 초록불이 나간다. 두 유형은 endpoint 도 식별자 파라미터도 다르므로 따로
    센다. 표본을 찾지 못한 유형은 '성공'이 아니라 '검증하지 못함'이다.
    """
    supports = getattr(scraper, "supports_enrich", None)
    succeeded_hook = getattr(scraper, "enrich_succeeded", None)
    markers = _REQUIRED_BODY_MARKERS.get(key, ())

    # enrich 가 동일 게시물 확인에 실패하면 post.url 이 목록으로 되돌아간다.
    # 그래서 endpoint 유형은 **enrich 를 부르기 전에** 확정해 둔다.
    chosen: dict = {}
    for p in pool:
        if supports is not None and not supports(p):
            continue                      # 미지원 구분은 표본 수에 넣지 않는다
        endpoint = _detail_endpoint(p)
        if endpoint in _REPLY_DETAIL_ENDPOINTS and endpoint not in chosen:
            chosen[endpoint] = p

    lines, failures, no_sample = [], [], []
    max_body = 0
    for endpoint, gubun in _REPLY_DETAIL_ENDPOINTS.items():
        post = chosen.get(endpoint)
        if post is None:
            no_sample.append(f"{gubun}({endpoint})")
            lines.append(f"      - {WARN} {gubun} / {endpoint}: 표본 없음")
            continue
        candidate = post.url
        try:
            scraper.enrich(post)
        except Exception as e:  # noqa: BLE001 - enrich 는 원래 삼키지만 방어
            failures.append(f"{gubun}: enrich 실패({e})")
            lines.append(f"      - {FAIL} {gubun} / {endpoint}: enrich 실패 {e}")
            continue
        body_len = len(post.body or "")
        max_body = max(max_body, body_len)
        n_att = len(post.attachments)
        n_dl = sum(1 for a in post.attachments if a.data)
        if post.url != candidate:
            # 동일 게시물 확인 실패 — 스크래퍼가 사용자 링크를 목록으로 되돌린 상태.
            failures.append(f"{gubun}: 동일 게시물 확인 실패")
            lines.append(
                f"      - {FAIL} {gubun} / {endpoint}: 동일 게시물 확인 실패 {candidate}"
            )
            continue
        lack = [m for m in markers if m not in (post.body or "")]
        ok_detail = bool(succeeded_hook(post)) if succeeded_hook is not None else body_len > 0
        if not ok_detail or lack:
            failures.append(f"{gubun}: 본문 미완성({' '.join(lack) or '본문 없음'})")
            lines.append(
                f"      - {FAIL} {gubun} / {endpoint}: 본문 {body_len}자 / "
                f"누락 {' '.join(lack) or '-'}"
            )
            continue
        lines.append(
            f"      - {OK} {gubun} / {endpoint}: 본문 {body_len}자 / "
            f"첨부 {n_att}개(다운로드 {n_dl}개)"
        )

    all_ok = not failures and not no_sample
    report["body_len"] = max_body
    report["list_ok"] = True
    report["enrich_ok"] = all_ok
    report["detail_ok"] = all_ok
    report["enrich"] = "endpoint 유형별 검증\n" + "\n".join(lines)
    if all_ok:
        report["status"] = OK
        return report
    report["status"] = PARTIAL
    reasons = failures + [f"{n}: 상세 검증 표본 없음" for n in no_sample]
    report["detail"] = (
        "목록 수집 성공 / 상세 endpoint 검증 미완료 — " + " · ".join(reasons) +
        ". 표본이 없으면 fetch.list_limit 을 늘려 두 유형이 모두 나오도록 재확인하세요."
    )
    return report


def _verify_assembly_detail(scraper, page1, report, sample_size=_ASSEMBLY_SAMPLE):
    """의안 상세를 표본으로 검증한다 — available 과 pending 을 **따로** 판정한다.

    '원문이 아직 등록되지 않음(PENDING)'은 고장이 아니다. 그래서 두 질문을 나눠 묻는다:
      ① available 검증 — 원문이 있는 의안에서 실제로 본문을 뽑아내는가?
      ② pending 검증  — 원문이 없는 의안을 '실패'가 아니라 '등록 대기'로 판정하는가?

    표본 안에 ERROR 가 하나라도 있으면 구조·전송이 깨진 것이므로 실패다.
    ERROR 가 없는데 available 이 0이면 ①을 확인하지 못한 것이므로 부분 실패로 둔다
    (초록불로 넘기면 '전부 등록 대기'라는 말에 고장이 숨을 수 있다).
    """
    from src.models import ProposalContentStatus as S

    sample = page1[: max(1, sample_size)]
    counts = {S.AVAILABLE: 0, S.PENDING: 0, S.ERROR: 0, S.UNKNOWN: 0}
    lines = []
    for p in sample:
        try:
            scraper.enrich(p)
        except Exception as e:  # noqa: BLE001 - enrich 는 원래 삼키지만 방어
            p.proposal_status = S.ERROR
            p.proposal_note = f"{type(e).__name__}: {e}"
        counts[p.proposal_status] = counts.get(p.proposal_status, 0) + 1
        lines.append(
            f"      - {p.proposal_status.value:<9} 본문 {len(p.body or '')}자  "
            f"{p.post_id}  {p.proposal_note[:70]}"
        )

    available = counts[S.AVAILABLE]
    pending = counts[S.PENDING]
    failed = counts[S.ERROR] + counts[S.UNKNOWN]
    report["body_len"] = max((len(p.body or "") for p in sample), default=0)
    report["proposal_counts"] = {
        "sampled": len(sample),
        "available": available,
        "pending": pending,
        "failed": failed,
    }
    report["enrich"] = (
        f"표본 {len(sample)}건 — available {available} / pending {pending} / "
        f"failed {failed}\n" + "\n".join(lines)
    )
    report["enrich_ok"] = available > 0
    report["list_ok"] = True

    if failed:
        report["status"] = FAIL
        report["detail"] = (
            f"목록 수집 성공({len(page1)}건) / 제안이유 수집 실패 {failed}건 — "
            "구조·endpoint 확인 필요. scripts/capture_assembly_network.py 로 실제 "
            "XHR 계약을 확인하세요."
        )
        report["detail_ok"] = False
    elif available == 0:
        # 전부 등록 대기. 고장은 아니지만 available 을 확인하지 못했다.
        report["status"] = PARTIAL
        report["detail"] = (
            f"목록 수집 성공({len(page1)}건) / 표본 {len(sample)}건이 모두 등록 대기 — "
            "제안이유 추출 자체는 확인하지 못했습니다. 원문이 있는 오래된 의안으로 "
            "재확인하세요(--assembly-sample 로 표본을 늘릴 수 있습니다)."
        )
        report["detail_ok"] = False
    else:
        report["status"] = OK
        report["detail_ok"] = True
    return report


def build_verify_scraper(src, fetcher):
    """검증용 스크래퍼: 성공한 목록 1페이지 원본도 debug/ 에 남긴다.

    운영 경로(src/main.py)는 build_scraper 를 그대로 쓰므로 영향이 없다.
    """
    scraper = build_scraper(src, fetcher)
    if isinstance(scraper, BaseScraper):
        scraper.dump_list_html = True
    return scraper


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--only", default="")
    ap.add_argument("--no-enrich", action="store_true")
    ap.add_argument(
        "--assembly-sample",
        type=int,
        default=_ASSEMBLY_SAMPLE,
        help="의안 상세를 몇 건까지 표본으로 볼지(등록 대기와 고장을 구분하기 위함)",
    )
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    # 검증 중 첨부는 크게 받지 않도록 소폭 상한(2MB)
    fetcher = Fetcher(
        timeout=cfg.fetch.timeout_sec,
        delay=cfg.fetch.delay_sec,
        max_download_bytes=2 * 1024 * 1024,
    )
    only = {s.strip() for s in args.only.split(",") if s.strip()}

    print("=" * 70)
    print("LAW RADER KR — 소스 라이브 검증")
    print("=" * 70)

    reports = []
    for src in cfg.sources:
        if not src.enabled or (only and src.key not in only):
            continue
        scraper = build_verify_scraper(src, fetcher)
        print(f"\n[{src.key}] {src.name}")
        report, page1 = verify_source(
            scraper, cfg.fetch.list_limit, not args.no_enrich, args.assembly_sample
        )
        reports.append(report)
        # 목록 원본 덤프는 각 스크래퍼가 내부에서 처리한다(HTML 게시판은 성공해도, JSON 은 0건일 때만).

        print(f"  상태: {report['status']}")
        if "detail" in report:
            print(f"  {report['detail']}")
        if "page1_count" in report:
            print(f"  1페이지 건수: {report['page1_count']}")
        if page1:
            print(_sample(page1))
        if "pagination" in report:
            print(f"  페이지네이션: {report['pagination']}")
        if "enrich" in report:
            print(f"  상세/첨부: {report['enrich']}")
        if report.get("sample_url"):
            print(f"  상세 표본: {report['sample_url']}")
        for label, value in report.get("details", ()):
            print(f"    • {label}")
            for line in (value or "").split("\n"):
                print(f"        {line}" if line else "")

    # --- 요약 ---
    print("\n" + "=" * 70)
    print("요약")
    print("=" * 70)
    for r in reports:
        pg = r.get("page1_count", "-")
        line = f"  {r['status']} {r['key']:<20} 목록 {pg}건  {r.get('pagination','')}"
        pc = r.get("proposal_counts")
        if pc:
            line += (
                f"  [제안이유 available {pc['available']} / pending {pc['pending']}"
                f" / failed {pc['failed']}]"
            )
        elif r["status"] == PARTIAL:
            line += f"  [상세 본문 {r.get('body_len', 0)}자]"
        print(line)

    n_fail = sum(1 for r in reports if r["status"] == FAIL)
    n_partial = sum(1 for r in reports if r["status"] == PARTIAL)
    print(f"\n실패(수정 필요) 소스: {n_fail}/{len(reports)}")
    if n_partial:
        # 목록만 되는 상태를 초록불로 넘기면, 메일에 제목·링크만 실리는 채로 운영이 계속된다.
        print(f"부분 실패(목록 성공 / 상세 실패) 소스: {n_partial}/{len(reports)}")
        for r in reports:
            if r["status"] == PARTIAL:
                print(f"  {PARTIAL} {r['key']}: {r.get('detail', '')}")
    print("원본 HTML 은 debug/ 에 저장되었습니다. 0건 소스는 이 파일로 셀렉터를 확인하세요.")
    return 1 if (n_fail or n_partial) else 0


if __name__ == "__main__":
    sys.exit(main())
