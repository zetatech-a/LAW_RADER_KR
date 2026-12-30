"""LAW_RADER_KR 실행 진입점.

흐름:
  1) config + state 로드 (+ 의안 상세 재조회 큐 스냅샷)
  2) 소스별로 목록 수집 → 신규 판별
     - 해당 소스가 처음이면(baseline 미수립) 신규를 메일로 보내지 않고 기준선만 기록
  3) 신규 게시글의 상세/첨부 수집(enrich)
  4) 발송 가능성이 있으면 SMTP 선점검(요약에 할당량을 쓰기 전에)
  5) 기존 의안 상세 재조회 큐 처리(제안이유가 등록됐는지 다시 확인)
  6) 신규 + 복구분을 한 번의 LLM 경로로 요약
  7) 신규/상세 업데이트를 다이제스트 메일 **1통**으로 발송
  8) 발송 성공 후 state 확정 저장(seen / 재조회 큐 등록·제거)

의안 상세 재조회(Phase 2):
  최초 알림 시점에 '제안이유 및 주요내용'이 아직 등록되지 않았거나(PENDING) 수집이
  실패한(ERROR/UNKNOWN) 의안은 seen 으로 확정되는 동시에 state 의 pending_detail
  큐에 등록된다. seen 이므로 다음 실행의 목록 수집에는 신규로 잡히지 않지만, 이 큐를
  통해 저장된 스냅샷으로 상세만 다시 조회한다. 나중에 원문이 등록되면 '신규'가 아닌
  '의안 상세 업데이트'로 정확히 한 번 알리고 큐에서 지운다. 자세한 배경은
  src/detail_retry.py 와 src/state.py 참고.

사용:
  python -m src.main            # 정상 실행(메일 발송)
  python -m src.main --dry-run  # 수집만 하고 메일은 보내지 않음(출력만)
  python -m src.main --debug    # 상세 로그
  python -m src.main --only fss_press,fsc_press   # 특정 소스만
"""
from __future__ import annotations

import argparse
import dataclasses
import logging
import math
import os
import sys
import time

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import lawlinks, ledger
from .backlog_guard import GuardSettings
from .backlog_guard import describe_reasons as describe_guard_reasons
from .backlog_guard import screen as screen_backlog
from .carry_over import (
    REASON_BUDGET,
    REASON_CAP,
    CarrySettings,
    build_notice,
    load_carried,
    plan_batch,
    split_budget_skipped,
)
from .config import SourceConfig, load_config
from .detail_retry import (
    NOTE_MAX_CHARS,
    DueSelection,
    RetryOutcome,
    load_queue,
    log_long_waiters,
    retry_bills,
    retry_limits,
    retry_priorities,
    select_due,
)
from .fetcher import Fetcher
from .models import (
    ASSEMBLY_SOURCE_KEY,
    FSS_SECTION_TITLES_BY_SOURCE,
    Post,
    ProposalContentStatus,
)
from .notifier import missing_email_settings, send_digest, verify_smtp_login
from .scrapers import build_scraper
from .snippet import BodyKind, classify_body, clean_body_text
from .state import SourceHealth, State, utcnow_iso
from .subscription import SubscriptionError, resolve_recipient_groups, send_grouped
from .summarizer import ai_target_count, summarize_posts

log = logging.getLogger("law_rader")

# 이월 판단(제안일이 오래됐는가)의 '오늘'은 한국 날짜로 본다(의안 제안일이 KST).
_KST = timezone(timedelta(hours=9))

# 이보다 오래 큐에 남은 항목은 경고로 드러낸다. **삭제하지는 않는다** — 자동 만료는
# 명시적 운영 정책이 정해지기 전까지 하지 않는다(알림 기회를 조용히 지우지 않는다).
_QUEUE_WARN_AFTER_SEC = 7 * 24 * 3600


@dataclass
class _DetailStats:
    """상세(enrich) 수집 집계.

    '등록 대기(pending)'는 실패가 아니다. 갓 접수된 의안은 원문이 아직 공개되지
    않아 본문이 비는 것이 정상이고, 그것을 실패로 세면 매 실행마다 거짓 실패가
    쌓여 진짜 고장을 가린다. 그래서 succeeded/pending/failed 를 따로 센다.
    """

    attempted: int = 0
    succeeded: int = 0
    pending: int = 0

    @property
    def failed(self) -> int:
        return self.attempted - self.succeeded - self.pending

    def count(self, ok: bool, pending: bool = False) -> None:
        self.attempted += 1
        if pending:
            self.pending += 1
        elif ok:
            self.succeeded += 1


# 소스별 이상 종류. Actions 주석·실행 요약에 쓰는 고정 코드다.
SOURCE_LIST_ERROR = "list_error"     # 목록 수집 예외(연결 실패 등)
SOURCE_PARSE_ZERO = "parse_zero"     # HTTP 성공·목록 파싱 0건
SOURCE_CAP_DROPPED = "cap_dropped"   # 의안 외 소스의 신규 상한 초과분을 발송 없이 seen 처리
SOURCE_OUTAGE = "outage"             # 목록 실패(예외·0건)가 여러 실행에 걸쳐 연속됨
SOURCE_BACKLOG_GUARDED = "backlog_guarded"  # 의안 외 소스의 과거분 보호장치가 발송 없이 seen 처리


@dataclass
class _SourceIssue:
    """한 소스의 이번 실행 이상. 주석·요약에는 소스 key·건수·예외 클래스 이름만 쓴다.

    예외 메시지 전체(URL 쿼리가 섞일 수 있음)·게시물 제목·수신자 정보는 담지 않는다.
    """

    key: str
    kind: str
    count: int = 0      # cap_dropped: 발송 없이 seen 처리한 수 / outage: 연속 실패 횟수
    found: int = 0      # cap_dropped: 이번 신규 수
    cap: int = 0        # cap_dropped: 적용된 상한
    exc: str = ""       # list_error: 예외 클래스 이름
    reason: str = ""    # backlog_guarded: 작동 사유(고정 문구) / outage: 첫 실패 시각(UTC)


@dataclass
class _CarryRun:
    """이번 실행의 의안 이월 결과. state 반영은 메일 성공 후에만 한다(seen 과 같은 규칙).

    메일이 실패하면 아무것도 반영하지 않는다 — 이번 신규는 seen 이 아니므로 다음 실행의
    목록 수집에 다시 잡히고, 기존 이월분은 큐에 그대로 남아 같은 판단을 다시 받는다.
    """

    # (Post, 사유, 시간예산 소진 여부) — 다음 실행으로 넘길 것
    defer: list[tuple[Post, str, bool]] = field(default_factory=list)
    # 이월 큐에서 지울 ID(이번에 발송됐거나, 보호장치로 버렸거나, 이미 알린 고아 항목)
    undefer: list[str] = field(default_factory=list)
    found_new: int = 0          # 이번 목록에서 잡힌 신규(이월분 제외)
    carried_in: int = 0         # 이번 발송에 포함된 이월분
    carried_out_cap: int = 0    # 상한 초과로 넘긴 수
    carried_out_budget: int = 0 # 시간예산 소진으로 넘긴 수
    dropped: int = 0            # 보호장치로 발송 없이 seen 처리한 수
    anomaly: bool = False
    sent: int = 0               # 이번 메일에 실린 의안 수

    @property
    def carried_out(self) -> int:
        return self.carried_out_cap + self.carried_out_budget

    @property
    def active(self) -> bool:
        return bool(
            self.found_new or self.carried_in or self.carried_out or self.dropped
            or self.defer or self.undefer
        )


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="한국 금융 규제·입법 모니터링")
    p.add_argument("--config", default="config.yaml")
    p.add_argument("--state", default="state/seen.json")
    p.add_argument("--dry-run", action="store_true", help="메일 발송 없이 수집 결과만 출력")
    p.add_argument("--debug", action="store_true", help="디버그 로그")
    p.add_argument("--only", default="", help="쉼표로 구분한 소스 key 만 실행")
    p.add_argument(
        "--no-llm", action="store_true", help="LLM 본문 요약을 건너뛴다(원문 발췌로 발송)"
    )
    return p.parse_args(argv)


def run(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    cfg = load_config(args.config)
    _log_llm_settings(cfg.llm)
    # 운영 보호장치: 구독 기능을 정식으로 켠 뒤(SUBSCRIPTION_REQUIRED=true) 설정 실수로
    # enabled 가 false 가 되면 사용자 선택을 무시한 전체 발송이 재개된다. 수집·발송·state
    # 변경 전에 멈춘다(--dry-run 은 원래 발송하지 않으므로 경고만).
    if cfg.subscription.required and not cfg.subscription.enabled:
        if not args.dry_run:
            log.error(
                "SUBSCRIPTION_REQUIRED=true 인데 config.yaml subscription.enabled 가 false 입니다 — "
                "구독자 선택을 무시한 전체 발송을 막기 위해 실행을 중단합니다(수집·발송·state 변경 없음)."
            )
            return 1
        log.warning("SUBSCRIPTION_REQUIRED=true 인데 subscription.enabled=false — dry-run 이라 계속합니다.")
    state = State(args.state)
    fetcher = Fetcher(
        timeout=cfg.fetch.timeout_sec,
        delay=cfg.fetch.delay_sec,
        max_download_bytes=cfg.email.max_attach_bytes,
    )

    only = {s.strip() for s in args.only.split(",") if s.strip()}

    # 의안 상세 재조회 큐는 **실행 시작 시점의 스냅샷**을 쓴다. 이번 실행에서 새로
    # 등록될 항목(최초 알림이 성공한 PENDING/ERROR)은 이 목록에 없으므로, 방금 상세를
    # 조회한 의안을 같은 실행에서 곧바로 다시 조회하는 일이 구조적으로 일어나지 않는다.
    assembly_queue = load_queue(state, ASSEMBLY_SOURCE_KEY)
    # 재조회는 이번 실행에서 신규 의안 상세를 수집한 것과 **같은 스크래퍼 인스턴스**로
    # 수행한다 — detail_budget_sec 와 연속실패 브레이커가 '신규 + 재조회'를 합친 의안
    # 상세 작업 전체를 제한해야 하기 때문이다(따로 만들면 예산을 두 배로 쓴다).
    assembly_scraper = None
    assembly_source_name = ""
    assembly_selected = False

    # 아직 알리지 않은 의안 신규의 이월 큐(상한·시간예산 초과분). 이미 알렸거나(seen)
    # 더 다루지 않기로 했거나(영구 제외) 재조회 큐에 있는 ID 는 다시 보내지 않는다.
    carried_bills, carry_orphans = load_carried(
        state,
        ASSEMBLY_SOURCE_KEY,
        exclude=(
            state.seen_ids(ASSEMBLY_SOURCE_KEY)
            | state.excluded_detail_ids(ASSEMBLY_SOURCE_KEY)
            | {item.bill_id for item in assembly_queue}
        ),
    )
    carry = _CarryRun(undefer=list(carry_orphans))
    if carry_orphans:
        log.info("의안 이월 큐 정리 대상 %d건(이미 알린 의안·주소 없음)", len(carry_orphans))

    posts_by_source: dict[str, list[Post]] = {}
    # 발송 대상 신규 ID (소스별). 메일 성공 후에만 seen 처리한다. 발송 전에 미리
    # 기록하면, 뒤 소스의 기준선 즉시저장이 이 ID들까지 디스크에 써버려 메일 실패 시
    # 재발송 없이 영구 누락된다.
    pending_seen: list[tuple[str, list[str]]] = []
    # 발송 없이 seen 처리할 글과 이유. 발송 장부(src/ledger.py)에만 쓴다.
    skipped_posts: list[tuple[Post, str]] = []
    errors: list[str] = []
    selected = 0   # 실행 대상(활성+선택) 소스 수
    succeeded = 0  # 목록 수집에 성공한 소스 수
    # 상세(enrich) 집계 — 실행 종료 시 한 번에 보고한다. 상세 수집이 전멸하면
    # 메일은 제목·링크만 남은 채로 계속 나가므로, 로그를 보지 않으면 알아채기 어렵다.
    #
    # 의안은 따로 센다. 의안 상세(제안이유)는 폼을 발견해 되쏘는 방식이라 다른 소스와
    # 독립적으로 깨질 수 있는데, 전체 합계만 보면 금융위·금감원이 성공하는 한 의안
    # 전면 실패가 묻힌다.
    detail = _DetailStats()
    assembly_detail = _DetailStats()
    # 소스별 이상(목록 예외·파싱 0건·상한 초과 폐기). 실행 결과는 바꾸지 않고
    # Actions 주석·실행 요약으로만 드러낸다(_report_sources).
    source_issues: list[_SourceIssue] = []
    selected_keys: list[str] = []

    for src in cfg.sources:
        if not src.enabled:
            continue
        if only and src.key not in only:
            continue
        selected += 1
        selected_keys.append(src.key)
        if src.key == ASSEMBLY_SOURCE_KEY:
            # 사용자가 의안을 실행 대상에 포함했다는 사실 자체를 기록한다. 이것이
            # 거짓이면 재조회 큐도 건드리지 않는다(--only/disabled 존중).
            assembly_selected = True
            assembly_source_name = src.name

        log.info("[%s] 수집 시작 (%s)", src.key, src.name)
        try:
            scraper = build_scraper(src, fetcher)
            if src.key == ASSEMBLY_SOURCE_KEY:
                # 목록 수집이 실패해도 상세 재조회는 할 수 있다(목록은 Open API,
                # 상세는 의안정보시스템으로 서로 다른 서비스다). 그래서 collect 성패와
                # 무관하게 스크래퍼를 먼저 잡아 둔다.
                assembly_scraper = scraper
            baselined = state.is_baselined(src.key)
            if baselined:
                # 운영: 이미 아는 것과 대조해 신규만, 경계까지 최대 max_pages 페이지 훑음.
                result = scraper.collect(
                    cfg.fetch.list_limit,
                    _known_ids(state, src.key, assembly_queue, carried_bills),
                    cfg.fetch.max_pages,
                )
            else:
                # 최초 기준선: 얕게(baseline_pages) 기록. 이미 있는 글을 신규로 오인하지
                # 않을 버퍼면 충분하고, 전체 아카이브를 훑어 실행이 폭주하지 않도록 한다.
                result = scraper.collect(
                    cfg.fetch.list_limit, set(), cfg.fetch.baseline_pages
                )
        except Exception as e:  # noqa: BLE001  — 한 소스 실패가 전체를 막지 않도록
            log.error("[%s] 목록 수집 실패: %s", src.key, e)
            errors.append(f"{src.key}: {e}")
            source_issues.append(
                _SourceIssue(src.key, SOURCE_LIST_ERROR, exc=type(e).__name__)
            )
            continue

        # HTTP 는 성공했지만 파서가 0건을 반환하면(마크업/AJAX 변경 등) '성공'으로 세지
        # 않는다. 그래야 전 소스가 빈 결과인 파싱 전면장애를 all-failed 가드가 잡아낸다.
        if result.scanned > 0:
            succeeded += 1
        else:
            log.warning("[%s] HTTP 성공했으나 파싱 0건 — 파서/마크업 확인 필요", src.key)
            source_issues.append(_SourceIssue(src.key, SOURCE_PARSE_ZERO))

        # 최초 실행: 기준선만 기록하고 메일 생략. 단, 0건이면(일시 오류·셀렉터 불일치·
        # AJAX 미로딩 가능) 기준선을 잡지 않는다(잘못된 빈 기준선은 이후 폭탄이 된다).
        if not baselined:
            if result.scanned == 0:
                log.warning(
                    "[%s] 최초 실행인데 0건 — 기준선 보류(다음 실행에 재시도). "
                    "지속되면 debug 덤프로 셀렉터/AJAX 확인 필요.",
                    src.key,
                )
            else:
                log.info("[%s] 최초 실행 — 기준선 %d건 기록(메일 생략)", src.key, result.scanned)
                state.mark_seen(
                    src.key, [p.post_id for p in result.posts], baselined=True
                )
                # 기준선은 메일과 무관하므로 소스마다 즉시 저장한다(뒤 소스가 실패·취소돼도
                # 앞 기준선 보존 → 최초 실행 반복 방지). 단 dry-run 에서는 저장하지 않는다.
                if not args.dry_run:
                    state.save()
            continue

        new_posts = result.posts  # collect 가 이미 seen 과 대조해 신규만 반환

        is_assembly = src.key == ASSEMBLY_SOURCE_KEY
        carried_posts = (
            [c.to_post(source_key=src.key, source_name=src.name) for c in carried_bills]
            if is_assembly
            else []
        )

        if not new_posts and not carried_posts:
            log.info("[%s] 신규 없음 (조회 %d건)", src.key, result.scanned)
            continue

        # 폭주 안전장치: 한 번에 비정상적으로 많은 신규가 잡히면(상태 불일치 등) 수백 건의
        # 상세/첨부를 내려받아 실행이 폭주하는 것을 막는다. 최신 cap 건만 상세수집·발송하고,
        # 나머지는 seen 처리한다(전부 seen 처리하므로 다음 실행에 재발생하지 않음).
        #
        # 의안은 예외다: 하루치가 다음 날 아침 한 번에 들어오는 것이 정상이므로 상한 밖을
        # 버리지 않고 다음 실행으로 넘긴다(src/carry_over.py). 과거분 폭주 보호는
        # 이상 대량(anomaly_threshold)·오래된 제안일(max_age_days) 기준으로 유지한다.
        cap = _source_new_cap(src, cfg.fetch.max_new_per_source)
        all_new_ids = [p.post_id for p in new_posts]
        carry_settings = CarrySettings.from_extra(src.extra, src.key) if is_assembly else None
        if is_assembly:
            plan = plan_batch(
                carried_posts,
                new_posts,
                cap=cap,
                settings=carry_settings,
                today=datetime.now(_KST).date(),
            )
            carry.found_new = len(new_posts)
            carry.anomaly = plan.anomaly
            carry.dropped = len(plan.dropped)
            skipped_posts.extend((p, ledger.REASON_ASSEMBLY) for p in plan.dropped)
            carry.carried_out_cap = len(plan.deferred)
            carried_ids = {p.post_id for p in carried_posts}
            for p in plan.deferred:
                if p.post_id not in carried_ids:
                    carry.defer.append((p, REASON_CAP, False))
            # 이월분이 상한 밖에 남으면 큐에 그대로 둔다(defer 불필요 — 갱신할 것이 없다).
            carry.undefer.extend(p.post_id for p in plan.dropped if p.post_id in carried_ids)
            log.info(
                "[%s] 신규 %d건 + 이월 %d건 → 이번 실행 %d건(이월분 %d건), 다음 실행 이월 %d건, "
                "보호장치 폐기 %d건 (상한 %d)",
                src.key,
                len(new_posts),
                len(carried_posts),
                len(plan.selected),
                plan.carried_selected,
                len(plan.deferred),
                len(plan.dropped),
                cap,
            )
            if plan.dropped:
                log.error(
                    "[%s] 의안 %d건을 발송 없이 seen 처리합니다(%s) — 상태 불일치·과거분 유입 "
                    "여부를 확인하세요. 필요하면 별도 보충 발송으로 처리합니다.",
                    src.key,
                    len(plan.dropped),
                    "이상 대량 유입" if plan.anomaly else (
                        "이월 꺼짐" if not carry_settings.enabled else "제안일이 오래됨"
                    ),
                )
            new_posts = plan.selected
            # 메일 성공 후 seen 으로 확정할 ID: 이번에 상세 수집·발송할 것 + 보호장치로
            # 버린 것. 다음 실행으로 넘긴 것은 seen 이 아니다(그래야 알림이 남는다).
            # 아래에서 시간예산 소진으로 넘기는 의안은 다시 빼낸다.
            all_new_ids = [p.post_id for p in plan.selected] + [
                p.post_id for p in plan.dropped
            ]
        else:
            # 과거분 보호장치(src/backlog_guard.py): 경계 미도달·신규 건수 이상 같은 이상
            # 신호가 있을 때만 게시일로 거른다. 오래된 글·게시일 판독 불가 글은 발송하지
            # 않고, 아래 상한 초과분과 같이 메일 성공 후 seen 으로 확정한다(all_new_ids).
            guard = screen_backlog(
                new_posts,
                reached_boundary=result.reached_boundary,
                today=_today_kst(),
                settings=GuardSettings.from_extra(src.extra, src.key),
            )
            if guard.triggered:
                log.warning(
                    "[%s] 과거분 보호장치 작동(%s) — 신규 %d건 중 최근 게시일 %d건만 "
                    "발송 대상, 오래된 글 %d건·게시일 판독 불가 %d건은 발송하지 않습니다.",
                    src.key,
                    describe_guard_reasons(guard.reasons),
                    len(new_posts),
                    len(guard.kept),
                    len(guard.stale),
                    len(guard.undated),
                )
                if guard.dropped:
                    source_issues.append(
                        _SourceIssue(
                            src.key, SOURCE_BACKLOG_GUARDED,
                            count=len(guard.dropped), found=len(new_posts),
                            reason=describe_guard_reasons(guard.reasons),
                        )
                    )
                skipped_posts.extend((p, ledger.REASON_BACKLOG) for p in guard.dropped)
                new_posts = guard.kept
            if len(new_posts) > cap:
                log.warning(
                    "[%s] 신규 %d건 — 비정상적 대량(상태 불일치 의심). 최신 %d건만 발송하고 "
                    "나머지는 seen 처리합니다.",
                    src.key,
                    len(new_posts),
                    cap,
                )
                source_issues.append(
                    _SourceIssue(
                        src.key, SOURCE_CAP_DROPPED,
                        count=len(new_posts) - cap, found=len(new_posts), cap=cap,
                    )
                )
                skipped_posts.extend((p, ledger.REASON_CAP) for p in new_posts[cap:])
                new_posts = new_posts[:cap]
            if not new_posts:
                # 전부 보호장치로 걸렀다. 보낼 글은 없지만 버린 글은 seen 으로 확정한다.
                pending_seen.append((src.key, all_new_ids))
                continue

        # 상세를 수집할 수 없는 소스(회신사례처럼 상세가 JS 팝업인 곳)는 본문이 비는
        # 것이 정상이다. 이런 소스를 '시도했으나 실패'로 세면, 그 소스만 신규가 들어온
        # 실행이 성공률 0% 로 잡혀 파서 장애 경보가 거짓으로 울린다.
        supports_enrich = getattr(scraper, "SUPPORTS_ENRICH", True)
        if not supports_enrich:
            log.info(
                "[%s] 신규 %d건 발견 — 상세 수집 대상 아님(제목·링크만 통지)",
                src.key,
                len(new_posts),
            )
            pending_seen.append((src.key, all_new_ids))
            posts_by_source[src.name] = new_posts
            continue

        log.info("[%s] 신규 %d건 발견 — 상세 수집", src.key, len(new_posts))
        # 시간예산 이월 판단에 쓸 '이미 시간예산 때문에 넘긴 횟수'(이월분만 0 이 아니다).
        prior_budget = (
            {c.bill_id: c.budget_deferrals for c in carried_bills} if is_assembly else {}
        )
        # 소스 전체는 상세 수집이 가능해도 개별 글은 아닐 수 있다(회신사례는 구분별로
        # 상세 endpoint 가 확인된 글만 상세 페이지가 있다). 그런 글은 본문이 비는 것이
        # 정상이므로 시도 자체를 세지 않는다 — 실패로 세면 그런 글만 신규인 실행이
        # '성공률 0%' 로 잡혀 파서 장애 경보가 거짓으로 울린다.
        per_post_hook = getattr(scraper, "supports_enrich", None)
        # 성공 판정도 스크래퍼가 계약대로 정한다(기본은 아래 bool(...) 과 같은 의미).
        success_hook = getattr(scraper, "enrich_succeeded", None)
        skipped = 0
        for p in new_posts:
            if per_post_hook is not None and not per_post_hook(p):
                skipped += 1
                continue
            try:
                scraper.enrich(p)
            except Exception as e:  # noqa: BLE001
                log.warning("[%s] enrich 실패 %s: %s", src.key, p.url, e)
            # 스크래퍼 대부분은 실패를 내부에서 삼키므로(한 건 실패가 나머지를 막지
            # 않도록) 예외 유무가 아니라 '무언가 채워졌는지'로 성공을 센다. 소스가 더
            # 엄격한 계약을 선언했으면(enrich_succeeded) 그 판정을 따른다.
            # verify_sources.py 의 enrich_ok 와 같은 기준이다.
            ok_detail = bool(
                success_hook(p)
                if success_hook is not None
                else (p.body or p.details or p.attachments)
            )
            # 시간예산 소진으로 요청조차 못 한 의안은 시도가 아니다. 다음 실행으로 넘기면
            # 거기서 세고, 이번에 그대로 보내게 되면 아래 split 뒤에 실패로 센다.
            if is_assembly and getattr(p, "budget_skipped", False):
                continue
            # 등록 대기는 실패가 아니다(원문이 아직 공개되지 않았을 뿐).
            is_pending = (
                p.source_key == ASSEMBLY_SOURCE_KEY
                and p.proposal_status is ProposalContentStatus.PENDING
            )
            detail.count(ok_detail, pending=is_pending)
            # 의안 통계는 의안 게시물로만 만든다. 다른 소스(상세가 원래 비는 게시판
            # 등)의 실패가 섞이면 있지도 않은 의안 장애를 보고하게 된다.
            if p.source_key == ASSEMBLY_SOURCE_KEY:
                assembly_detail.count(ok_detail, pending=is_pending)
        if skipped:
            log.info(
                "[%s] 신규 %d건 중 %d건은 상세 수집 대상 아님(제목·링크만 통지)",
                src.key,
                len(new_posts),
                skipped,
            )

        if is_assembly:
            send_now, budget_carry = split_budget_skipped(
                new_posts, prior_budget, carry_settings
            )
            # 넘기지 않고 이번에 그대로 보내는 '요청 없음' 의안(이월 상한 도달·이월 꺼짐)은
            # 기존 계약대로 실패(ERROR)로 센다.
            for p in send_now:
                if getattr(p, "budget_skipped", False):
                    detail.count(False)
                    assembly_detail.count(False)
            if budget_carry:
                carry_ids = {p.post_id for p in budget_carry}
                carry.carried_out_budget = len(budget_carry)
                for p in budget_carry:
                    carry.defer.append((p, REASON_BUDGET, True))
                all_new_ids = [i for i in all_new_ids if i not in carry_ids]
                log.warning(
                    "[%s] 상세 시간예산 소진 — 요청하지 못한 의안 %d건을 다음 실행으로 이월합니다"
                    "(제안이유·AI 요약을 갖춰 발송).",
                    src.key,
                    len(budget_carry),
                )
            new_posts = send_now
            carried_now = {c.bill_id for c in carried_bills}
            sent_carried = [p.post_id for p in new_posts if p.post_id in carried_now]
            carry.carried_in = len(sent_carried)
            carry.undefer.extend(sent_carried)
            carry.sent = len(new_posts)

        # 신규(초과분 포함)는 '메일 성공 후'에만 seen 처리하도록 보류한다.
        pending_seen.append((src.key, all_new_ids))
        if new_posts:
            posts_by_source[src.name] = new_posts

    total = sum(len(v) for v in posts_by_source.values())
    log.info("총 신규 %d건", total)

    # 수집 집계는 여기서 남긴다. 아래에는 조기 종료가 여럿(전 소스 실패, 메일 설정
    # 누락, SMTP 인증 실패) 있고, 그 상황일수록 수집 진단이 필요하기 때문이다.
    _log_detail_summary(detail, assembly_detail)
    _report_carry(carry)
    if not args.dry_run:
        # 아래 조기 종료(전 소스 실패·메일 설정 누락)보다 먼저 센다. 장애일수록 필요하다.
        source_issues.extend(
            _track_outages(
                Path(args.state).with_name(SourceHealth.FILENAME), selected_keys, source_issues
            )
        )
        _mark_lists(Path(args.state), selected_keys, source_issues)
    _report_sources(source_issues)

    # 선택된 소스가 있는데 하나도 목록 수집에 성공하지 못했는가.
    # (전면 장애를 초록불로 숨기지 않기 위함. 부분 실패는 그대로 격리·진행)
    #
    # **여기서 곧바로 종료하지 않는다.** 목록(열린국회 Open API)과 상세 재조회
    # (의안정보시스템 LIKMS)는 서로 다른 서비스이고, 재조회는 저장된 스냅샷만으로
    # 기존 enrich() 를 부르므로 목록에 의존하지 않는다. 즉시 return 하면 목록 쪽
    # 장애나 설정 오류가 지속되는 동안 due 상태인 큐가 **영구히** 처리되지 않는다.
    # 그래서 '전면 실패'를 control flow 가 아니라 실행의 최종 상태로 기억하고,
    # 할 수 있는 운영 작업은 계속 수행한 뒤 마지막 반환값에 반영한다.
    collection_failed_globally = selected > 0 and succeeded == 0
    if collection_failed_globally:
        log.error(
            "선택된 소스 %d개가 모두 목록 수집 실패 — 실행 결과는 실패로 보고합니다. 오류: %s",
            selected,
            "; ".join(errors),
        )

    # ── 기존 의안 상세 재조회 큐: 이번 실행에서 처리할 대상 선정 ────────────────
    #
    # 사용자가 --only 나 enabled:false 로 의안을 실행 대상에서 제외했다면 큐도 건드리지
    # 않는다. 제외했는데 배경에서 몰래 의안정보시스템을 두드리면 안 된다.
    selection = DueSelection()
    if assembly_selected and assembly_scraper is not None:
        now_ts = time.time()
        interval_sec, max_per_run = retry_limits(assembly_scraper)
        selection = select_due(
            assembly_queue,
            now_ts=now_ts,
            interval_sec=interval_sec,
            max_per_run=max_per_run,
            **retry_priorities(assembly_scraper),
        )
        log_long_waiters(
            assembly_queue, now_ts=now_ts, warn_after_sec=_QUEUE_WARN_AFTER_SEC
        )
    elif assembly_queue:
        if assembly_selected:
            # 소스는 선택했지만 스크래퍼를 만들지 못했다(설정 오류 등). 이때는 재조회할
            # 수단 자체가 없다 — 큐는 그대로 두고 다음 실행에 다시 시도한다.
            log.warning(
                "의안 스크래퍼를 만들지 못해 상세 재조회 큐 %d건을 처리하지 못했습니다.",
                len(assembly_queue),
            )
        else:
            log.info(
                "의안이 이번 실행 대상이 아니므로(--only/enabled) 상세 재조회 큐 "
                "%d건을 건너뜁니다.",
                len(assembly_queue),
            )

    if collection_failed_globally and not selection.selected:
        # 목록이 전멸했고 이번에 처리할 상세 재조회도 없다 — 더 할 수 있는 일이 없으므로
        # 예전과 똑같이 즉시 실패 종료한다(SMTP·Gemini 를 불필요하게 부르지 않는다).
        log.error("처리할 상세 재조회도 없어 실패 종료합니다.")
        return 1

    # 어차피 못 보낼 메일이면 LLM 을 호출하기 전에 멈춘다. 발송 실패는 신규를 seen 으로
    # 확정하지 않으므로, 발송이 막힌 채 방치되면 매 실행이 같은 글을 다시 요약하며
    # 무료 할당량과 시간예산만 반복 소모한다. (--dry-run 은 원래 발송하지 않으므로 제외)
    #
    # 신규가 하나도 없어도 재조회 대상이 있으면 이번 실행에서 '의안 상세 업데이트'가
    # 만들어질 수 있으므로 같은 선점검을 거친다. 메일을 못 보내는 상태에서 재조회를
    # 강행하면 복구된 본문을 전달하지 못한 채 사이트만 두드리게 된다(그리고 본문을
    # state 에 쌓아 두는 우회는 하지 않는다).
    #
    # 구독 기능이 켜져 있으면 구독 API 도 여기서(LLM 전에) 한 번 조회한다. 실패하면
    # SMTP 선점검 실패와 같은 경로로 끝낸다 — MAIL_TO 전체 발송으로 되돌아가지 않는다.
    # --dry-run 은 이 블록을 타지 않으므로 구독 API(=운영 D1 동기화)를 부르지 않는다.
    recipient_groups = None
    if (total > 0 or selection.selected) and not args.dry_run:
        missing = missing_email_settings(cfg.email)
        if missing:
            log.error(
                "메일 설정 누락(%s) — 발송이 불가능하므로 요약·발송·상세 재조회를 "
                "건너뜁니다. 신규 %d건과 재조회 대상 %d건은 미확정으로 남아 설정 후 "
                "다음 실행에 처리됩니다.",
                ", ".join(missing),
                total,
                len(selection.selected),
            )
            return 1
        # 값이 채워져 있어도 앱 비밀번호 폐기·호스트 도달 불가면 발송은 실패한다.
        # 요약에 할당량을 쓰기 전에 실제로 로그인해 본다.
        try:
            verify_smtp_login(cfg.email)
        except Exception as e:  # noqa: BLE001
            log.error(
                "SMTP 연결/인증 실패(%s: %s) — 발송이 불가능하므로 요약·발송·상세 "
                "재조회를 건너뜁니다. 신규 %d건과 재조회 대상 %d건은 미확정으로 남아 "
                "복구 후 다음 실행에 처리됩니다.",
                type(e).__name__,
                e,
                total,
                len(selection.selected),
            )
            return 1
        if cfg.subscription.enabled:
            try:
                recipient_groups = resolve_recipient_groups(cfg.subscription, cfg.email)
            except SubscriptionError as e:
                log.error(
                    "구독 설정 조회 실패(%s) — 메일을 보내지 않습니다(전체 발송으로 되돌아가지 "
                    "않음). 신규 %d건과 재조회 대상 %d건은 미확정으로 남아 복구 후 다음 "
                    "실행에 처리됩니다.",
                    e,
                    total,
                    len(selection.selected),
                )
                return 1
    elif cfg.subscription.enabled and not args.dry_run:
        # 보낼 것이 없는 실행에서도 MAIL_TO 를 구독 API 에 동기화한다 — MAIL_TO 에서 뺀 사람의
        # 설정 페이지 접근을 다음 '발송 있는' 실행까지 기다리지 않고 막기 위해서다.
        _sync_subscribers_quietly(cfg)

    # ── 큐 재조회 실행 ─────────────────────────────────────────────────────────
    retry = RetryOutcome()
    if selection.selected:
        # 신규 의안 상세수집이 끝난 뒤 여기까지 흘러간 시간은 의안 상세 작업이 아니다 —
        # config 순서에 따라 뒤 소스의 목록/상세 수집, 집계 로깅, 큐 선정, SMTP 선점검이
        # 끼어든다. 그 시간이 상세 시간예산을 갉아먹으면 LIKMS 요청을 한 번도 보내지
        # 않았는데 예산이 소진되어 큐 항목이 전부 요청 없이 ERROR 로 떨어진다.
        # 마지막 상세 작업 이후의 간격 전체를 여기서 한 번에 뺀다(예산 재시작이 아니라
        # 마감시각을 그만큼 뒤로 미는 것이며, 실제 상세 작업 시간은 그대로 누적된다).
        #
        # 스크래퍼가 교체되어 이 API 가 없으면(테스트 대역 등) 조용히 건너뛴다 —
        # 시간예산 보정이 없다고 실행을 실패시킬 이유는 없다.
        resume_budget = getattr(assembly_scraper, "resume_detail_budget", None)
        if callable(resume_budget):
            resume_budget()
        retry = retry_bills(
            assembly_scraper,
            selection,
            source_key=ASSEMBLY_SOURCE_KEY,
            source_name=assembly_source_name,
        )

    # 복구된 의안은 '신규'가 아니라 별도 카테고리로 싣는다(이미 알린 의안이다).
    detail_updates: dict[str, list[Post]] = (
        {assembly_source_name: retry.recovered} if retry.recovered else {}
    )

    # 본문이 있는 글은 LLM 으로 3줄 요약해 메일에 싣는다. 요약이 실패하면 summary 가
    # 빈 채로 남고 notifier 가 기존 원문 발췌로 되돌아가므로, 발송 자체는 막지 않는다.
    #
    # 신규 의안과 복구 의안을 **하나의** 요약 입력으로 합친다. 따로 부르면 같은 실행에서
    # 의안 배치 경로가 두 번 돌아 Gemini 요청이 불필요하게 늘어난다.
    llm_input = _llm_input(posts_by_source, detail_updates)
    if (total > 0 or retry.recovered) and not args.no_llm:
        try:
            summarize_posts(cfg.llm, llm_input)
        except Exception as e:  # noqa: BLE001
            log.warning("LLM 요약 단계 실패 — 원문 발췌로 발송합니다: %s", e)
    elif args.no_llm:
        log.info("--no-llm: LLM 요약 생략")

    # AI 집계는 요약 단계를 지난 뒤, 발송 직전에 남긴다(발송 성패와 무관하게 기록).
    _log_body_kinds(llm_input)
    _log_ai_summary(cfg, llm_input)
    _log_law_links(llm_input)

    if args.dry_run:
        _print_dry_run(posts_by_source, detail_updates)
        log.info("--dry-run: 메일 미발송, state 미저장")
        # dry-run 이라고 목록 전면 장애를 0 으로 덮어쓰지 않는다.
        return 1 if collection_failed_globally else 0

    log.info(
        "다이제스트 — new=%d detail_updates=%d", total, len(retry.recovered)
    )
    # 의안 구역 안내(이월·보호장치). 의안이 실린 메일에만 표시된다(notifier).
    notice = build_notice(
        sent=carry.sent,
        carried_in=carry.carried_in,
        carried_out=carry.carried_out,
        dropped=carry.dropped,
    )
    if notice:
        cfg.email = dataclasses.replace(cfg.email, carry_over_notice=notice)

    if total > 0 or detail_updates:
        try:
            if cfg.subscription.enabled:
                # 선점검을 거치지 않은 경로로 여기 오면(그럴 수 없어야 한다) 사용자 선택을
                # 무시한 전체 발송이 되지 않도록 발송 없이 실패로 끝낸다.
                if recipient_groups is None:
                    raise SubscriptionError("구독 설정을 조회하지 않은 상태로 발송 단계에 도달")
                # 그룹마다 source_key 로 걸러 보낸다. 한 그룹이라도 실패하면 아래 실패
                # 경로로 가서 seen·큐를 확정하지 않는다(먼저 성공한 그룹은 중복 수신 가능).
                send_grouped(
                    send_digest, cfg.email, recipient_groups, posts_by_source, detail_updates
                )
            # 상세 업데이트가 없으면 기존과 **완전히 같은 호출**을 유지한다.
            elif detail_updates:
                send_digest(
                    cfg.email, posts_by_source, detail_updates_by_source=detail_updates
                )
            else:
                send_digest(cfg.email, posts_by_source)
        except Exception as e:  # noqa: BLE001
            log.error(
                "메일 발송 실패 — 신규·복구분 미확정, 다음 실행에 재시도: %s", e
            )
            # 사용자에게 전달했다고 간주하는 변화(seen 확정, 신규 큐 등록, 복구분 큐
            # 제거)는 하나도 하지 않는다. 다만 '여전히 미확보'인 항목의 재시도 진단
            # 메타데이터는 알림 트랜잭션과 무관하므로 남긴다 — 그러지 않으면 발송이
            # 막힌 동안 같은 의안을 매 실행 무제한으로 다시 두드리게 된다.
            if _record_retry_metadata(state, retry):
                state.save()
            return 1

    # 메일 성공(또는 보낼 것이 없음) 후에 비로소 사용자 알림과 state 를 일치시킨다.
    for key, ids in pending_seen:
        state.mark_seen(key, ids)
    # 의안 이월 큐 확정: 발송·폐기된 이월분을 지우고, 이번에 넘긴 의안을 남긴다.
    _commit_carry(state, carry)
    # 최초 알림을 실제로 보낸 신규 의안 중 상세 미확보분을 큐에 등록한다(§ 발송 성공
    # 후에만 확정). max_new_per_source 초과로 애초에 발송되지 않은 항목과 baseline 으로
    # seen 처리된 과거 의안은 posts_by_source 에 없으므로 자연히 대상이 아니다.
    _queue_new_pending(state, posts_by_source)
    _record_retry_metadata(state, retry)
    # 복구되어 이번 다이제스트에 실린 항목만 큐에서 지운다.
    #
    # **seen 갱신이 큐 제거보다 먼저다.** 큐에서만 빠지고 seen 에도 없으면(의안 seen 에
    # 상한이 있던 시기에 밀려났거나 state 가 수동 편집된 경우) 그 의안이 목록에 남아
    # 있는 한 다음 실행에서 '신규'로 다시 잡혀 최초 알림이 중복된다. mark_seen 은 기존 중복 제거·
    # 상한 규칙을 그대로 쓰며, 재등록이므로 목록 앞쪽으로 올라간다.
    recovered_ids = [p.post_id for p in retry.recovered]
    if recovered_ids:
        state.mark_seen(ASSEMBLY_SOURCE_KEY, recovered_ids)
        for post_id in recovered_ids:
            state.unqueue_detail(ASSEMBLY_SOURCE_KEY, post_id)
    state.save()
    # '로컬'을 명시한다 — 이 시점에 확정된 것은 러너 안의 파일뿐이고, 다음 실행이
    # 실제로 참조하는 원격 state 는 워크플로가 커밋·push 에 성공해야 갱신된다.
    # (2026-08-26 장애에서 이 로그가 '원격까지 저장됐다'로 읽혀 원인 판단을 늦췄다.)
    log.info("state 로컬 저장 완료")
    _write_ledger(Path(args.state), posts_by_source, skipped_posts, recipient_groups)

    if errors:
        log.warning("일부 소스 오류: %s", "; ".join(errors))
    # 상세 재조회·업데이트 발송이 성공했더라도 목록 전면 장애는 그대로 실패로 보고한다
    # (Actions 를 초록불로 만들어 list 쪽 장애를 숨기지 않는다).
    return 1 if collection_failed_globally else 0


def _mark_lists(state_path: Path, selected_keys: list[str], issues) -> None:
    """오늘 목록을 받은 소스와 받지 못한 소스를 장부에 남긴다. 실패해도 실행에 영향이 없다."""
    try:
        bad = {it.key for it in issues if it.kind in (SOURCE_LIST_ERROR, SOURCE_PARSE_ZERO)}
        ledger.mark_lists(
            ledger.ledger_dir(state_path),
            [k for k in selected_keys if k not in bad],
            [k for k in selected_keys if k in bad],
        )
    except Exception as e:  # noqa: BLE001
        log.warning("목록 받은 날 기록 실패: %s", type(e).__name__)


def _write_ledger(state_path: Path, posts_by_source, skipped, groups) -> None:
    """보낸 글과 넘긴 글을 발송 장부에 남긴다. 어떤 실패도 메일·seen·종료 코드를 바꾸지 않는다."""
    sent = [p for posts in posts_by_source.values() for p in posts]
    folder = ledger.ledger_dir(state_path)
    try:
        received = None  # 구독 기능이 꺼져 있거나 전체 수신 그룹이 있으면 모든 소스
        if groups is not None and all(g.sources is not None for g in groups):
            received = frozenset().union(*(g.sources for g in groups))
        ledger.append(
            folder, sent, skipped, received, run_id=os.environ.get("GITHUB_RUN_ID", "")
        )
    except Exception as e:  # noqa: BLE001
        count = len(sent) + len(skipped)
        log.warning("발송 장부 기록 실패: %s", type(e).__name__)
        if not count:
            return
        print(f"::error title=발송 장부 기록 실패::글 {count}건을 장부에 남기지 못했습니다"
              "(메일과 seen 은 정상)", flush=True)
        try:
            ledger.mark_gap(folder, count)
        except Exception as e2:  # noqa: BLE001
            log.warning("발송 장부 빠짐 표시 실패: %s", type(e2).__name__)


def _sync_subscribers_quietly(cfg) -> None:
    """발송 없는 실행의 구독자 동기화. 메일·state 와 무관하므로 실패해도 실행 결과를 바꾸지 않는다.

    발송이 있는 실행은 지금처럼 같은 API 를 fail-closed 로 부르므로, 여기서 실패를 삼켜도
    장애가 가려지지 않는다(다음 발송 실행이 실패로 드러낸다). 로그에는 주소·식별자를 남기지 않는다.
    """
    try:
        resolve_recipient_groups(cfg.subscription, cfg.email)
    except SubscriptionError as e:
        log.warning("구독자 목록 동기화 실패(%s) — 메일·state 영향 없음, 다음 실행에 다시 시도합니다.", e)
    except Exception as e:  # noqa: BLE001 — 동기화 오류가 모니터링을 멈추면 안 된다
        log.warning(
            "구독자 목록 동기화 중 예외(%s) — 메일·state 영향 없음, 다음 실행에 다시 시도합니다.",
            type(e).__name__,
        )


def _positive_int_or_zero(raw) -> int:
    """설정값을 양의 정수로 해석한다. 정수가 아니면 0(= 무효)을 돌려준다.

    int(raw) 에만 맡기면 안 되는 이유가 세 가지다.
      - bool 은 int 의 하위형이라 int(True) == 1 이 '상한 1건'으로 통한다.
      - int() 는 실수를 **절단**하므로 1.9 가 1 이 된다.
      - int(float("inf")) 는 OverflowError 를 던지는데, 이는 ValueError 도
        TypeError 도 아니라서 기존 핸들러를 그대로 통과해 실행을 죽인다.
    이 상한은 '몇 건을 발송할지'를 정하고 초과분은 seen 으로 확정되므로, 잘못
    해석된 값 하나가 곧바로 영구 알림 누락이 된다. 그래서 정수임이 분명할 때만
    받아들인다(문자열 해석 범위는 넓히지 않는다 — 기존과 같이 int() 에 맡긴다).
    """
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, float):
        # 75.0 처럼 값이 실제로 정수인 실수는 기존처럼 받아들이고, 1.9·inf·NaN 은
        # 거절한다. 절단은 하지 않는다.
        if not math.isfinite(raw) or not raw.is_integer():
            return 0
        return int(raw)
    try:
        return int(raw)
    except (TypeError, ValueError, OverflowError):
        return 0


def _source_new_cap(src: SourceConfig, global_cap: int) -> int:
    """이 소스의 신규 상한. 소스별 max_new_per_run 이 있으면 그것, 없으면 전역값.

    전역 fetch.max_new_per_source 는 '어느 게시판이든 갑자기 수백 건이 잡히면
    비정상'이라는 안전장치라 낮게 유지해야 한다. 반면 계류의안은 대량 등록일에
    하루 60건대가 **정상**이라 같은 상한을 쓰면 매번 잘려 나간다. 그래서 소스가
    자기 상한을 선언할 수 있게 하되, 다른 소스의 기본값은 건드리지 않는다.

    값이 정수·양수가 아니면 설정 오타로 보고 전역값으로 되돌린다(잘못된 한 줄 때문에
    수집이 통째로 멈추는 것보다, 기존 안전장치로 계속 도는 편이 낫다).
    """
    raw = src.extra.get("max_new_per_run")
    if raw is None:
        return global_cap
    cap = _positive_int_or_zero(raw)
    if cap <= 0:
        log.warning(
            "[%s] max_new_per_run 값이 올바르지 않아 무시합니다(%r) — 전역 상한 %d 사용",
            src.key,
            raw,
            global_cap,
        )
        return global_cap
    return cap


def _known_ids(
    state: State, source_key: str, assembly_queue: list, carried: list | None = None
) -> set[str]:
    """목록 수집에 넘길 '이미 아는' ID 집합.

    의안만 재조회 큐의 BILL_ID 를 함께 넘긴다. 큐에 있다는 것은 **최초 알림을 이미
    보냈다**는 뜻이므로 신규가 아니다. 의안 seen 은 이제 상한 없이 누적되지만, 상한이
    있던 시기의 state 나 수동 편집으로 seen 에서 빠진 큐 항목이 계류의안 목록에 남아
    있으면 신규로 오인되어 최초 알림이 중복된다(같은 실행에서 큐가 만든 상세 업데이트와
    겹칠 수도 있다).

    상세 재조회 영구 제외 ID(excluded_detail_ids)도 함께 넘긴다. 운영자가 재조회를
    끝내기로 한 의안이 어떤 이유로든 seen 에 없더라도 신규로 재알림되거나
    _queue_new_pending() 을 거쳐 큐에 다시 들어가는 일을 막는다.

    다른 소스의 신규 판정 의미는 건드리지 않는다. State.seen_ids() 자체가 모든 소스에서
    큐를 암묵적으로 합치게 만들지도 않는다 — 큐는 의안 전용 개념이다.
    """
    known = state.seen_ids(source_key)
    if source_key == ASSEMBLY_SOURCE_KEY:
        known = known | state.excluded_detail_ids(source_key)
        if assembly_queue:
            known = known | {item.bill_id for item in assembly_queue}
        # 이월 큐의 의안은 이번 실행에서 이월분으로 따로 처리한다. 목록에서 다시 신규로
        # 잡히면 같은 의안이 두 번 실리거나 신규 건수(이상 대량 판단)가 부풀려진다.
        if carried:
            known = known | {item.bill_id for item in carried}
    return known


def _llm_input(
    posts_by_source: dict[str, list[Post]],
    detail_updates: dict[str, list[Post]],
) -> dict[str, list[Post]]:
    """신규 + 복구를 합친 요약 입력.

    Post 는 mutable 이고 요약 결과는 객체에 채워지므로, 여기서 합쳐 한 번만 요약해도
    notifier 는 각 카테고리의 원래 리스트를 그대로 쓰면 된다.

    신규를 앞에 둔다 — 배치 상한(max_bills)에 걸릴 때 이번에 처음 알리는 의안이
    먼저 요약되는 편이 낫다.
    """
    if not detail_updates:
        return posts_by_source
    merged = dict(posts_by_source)
    for source_name, posts in detail_updates.items():
        if not posts:
            continue
        merged[source_name] = list(merged.get(source_name, [])) + list(posts)
    return merged


def _queue_new_pending(state: State, posts_by_source: dict[str, list[Post]]) -> None:
    """최초 알림에 성공한 의안 중 제안이유를 확보하지 못한 것을 재조회 큐에 넣는다.

    AVAILABLE 이 아닌 모든 상태(PENDING/ERROR/UNKNOWN)를 등록한다. UNKNOWN 을 버리면
    main 단계의 예상 못 한 예외로 상태가 판정되지 않은 채 남은 의안이 그대로 영구
    누락된다 — 그런 것이야말로 다시 확인해야 할 대상이다.
    """
    now = utcnow_iso()
    queued = 0
    for posts in posts_by_source.values():
        for p in posts:
            if p.source_key != ASSEMBLY_SOURCE_KEY:
                continue
            if p.proposal_status is ProposalContentStatus.AVAILABLE:
                continue
            state.queue_detail(
                ASSEMBLY_SOURCE_KEY,
                p.post_id,
                title=p.title,
                url=p.url,
                date=p.date,
                status=p.proposal_status.value,
                note=_note(p.proposal_note),
                now=now,
            )
            queued += 1
    if queued:
        log.info("의안 상세 재조회 큐 등록 %d건(최초 알림 성공, 제안이유 미확보)", queued)


def _commit_carry(state: State, carry: "_CarryRun") -> None:
    """메일 성공(또는 보낼 것이 없음) 후 의안 이월 큐를 확정한다."""
    if carry.undefer:
        state.undefer_new(ASSEMBLY_SOURCE_KEY, carry.undefer)
    if not carry.defer:
        return
    now = utcnow_iso()
    for p, reason, budget_skipped in carry.defer:
        state.defer_new(
            ASSEMBLY_SOURCE_KEY,
            p.post_id,
            title=p.title,
            url=p.url,
            date=p.date,
            reason=reason,
            budget_skipped=budget_skipped,
            now=now,
        )
    log.info(
        "의안 이월 큐 등록 %d건(상한 초과 %d / 시간예산 %d) — 다음 실행에서 먼저 발송합니다.",
        len(carry.defer),
        carry.carried_out_cap,
        carry.carried_out_budget,
    )


def _report_carry(carry: "_CarryRun") -> None:
    """의안 이월 결과를 Actions 화면에 드러낸다(로그만 보면 묻히기 쉽다).

    - GITHUB_STEP_SUMMARY 가 있으면 실행 요약 표를 남긴다.
    - 보호장치로 버린 의안이 있으면 ::error, 이월이 있으면 ::warning 주석을 남긴다.
    건수만 쓴다(의안 제목·수신자 정보 없음). 실패해도 실행에 영향을 주지 않는다.
    """
    if not carry.active:
        return
    if carry.dropped:
        print(
            f"::error title=의안 발송 누락(보호장치)::의안 {carry.dropped}건을 발송 없이 "
            "seen 처리했습니다. 상태 불일치·과거분 유입을 확인하세요.",
            flush=True,
        )
    if carry.carried_out:
        print(
            f"::warning title=의안 이월::이번 실행 {carry.sent}건 발송 예정, "
            f"다음 실행으로 {carry.carried_out}건 이월(상한 {carry.carried_out_cap} / "
            f"시간예산 {carry.carried_out_budget}).",
            flush=True,
        )
    path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if not path:
        return
    rows = [
        ("이번 목록 신규", carry.found_new),
        ("이번 메일 의안(발송 예정)", carry.sent),
        ("└ 이전 실행 이월분", carry.carried_in),
        ("다음 실행 이월 — 상한 초과", carry.carried_out_cap),
        ("다음 실행 이월 — 시간예산 소진", carry.carried_out_budget),
        ("보호장치로 발송 없이 seen 처리", carry.dropped),
    ]
    lines = ["### 의안 신규 처리", "", "| 항목 | 건수 |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in rows]
    if carry.anomaly:
        lines += ["", "> 이상 대량 유입으로 판단해 이월하지 않았습니다(carry_over_anomaly_threshold)."]
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError as e:
        log.warning("실행 요약(GITHUB_STEP_SUMMARY) 기록 실패: %s", type(e).__name__)


def _today_kst():
    """과거분 보호장치의 기준일(KST). 테스트가 시계를 주입할 수 있도록 함수로 둔다."""
    return datetime.now(_KST).date()


def _track_outages(path: Path, selected_keys: list[str], issues) -> list["_SourceIssue"]:
    """소스별 연속 목록 실패를 세고, 임계값에 닿은 소스를 이상 목록으로 돌려준다.

    알림용 기록일 뿐이라 어떤 실패도 실행(메일·seen·종료 코드)에 영향을 주지 않는다.
    """
    try:
        bad = {it.key for it in issues if it.kind in (SOURCE_LIST_ERROR, SOURCE_PARSE_ZERO)}
        failed = [k for k in selected_keys if k in bad]
        health = SourceHealth(path)
        changed = health.update(
            failed=failed, succeeded=[k for k in selected_keys if k not in bad]
        )
        found = [
            _SourceIssue(k, SOURCE_OUTAGE, count=n, reason=since)
            for k, n, since in health.outages(failed)
        ]
    except Exception as e:  # noqa: BLE001
        log.warning("연속 장애 집계 실패: %s", type(e).__name__)
        return []
    if changed:
        try:
            health.save()
        except OSError as e:
            log.warning("연속 장애 기록 저장 실패: %s", type(e).__name__)
    return found


def _report_sources(issues: list["_SourceIssue"]) -> None:
    """소스별 이상을 Actions 화면에 드러낸다(운영 로그에 묻히지 않도록).

    - 목록 수집 예외·파싱 0건: ::warning (해외 IP 연결 실패는 평소에도 생긴다)
    - 연속 장애(목록 실패가 임계값만큼 연속): ::error
    - 의안 외 소스의 상한 초과 폐기: ::error (발송 없이 seen 처리 = 유실)
    - GITHUB_STEP_SUMMARY 가 있으면 소스별 표를 남긴다.
    소스 key·건수·예외 클래스 이름만 쓴다. 종료 코드·메일·seen 은 바꾸지 않으며,
    기록 실패도 실행에 영향을 주지 않는다. 이상이 없으면 아무것도 출력하지 않는다.
    """
    if not issues:
        return
    rows: list[tuple[str, str, str]] = []
    for it in issues:
        if it.kind == SOURCE_LIST_ERROR:
            print(
                f"::warning title=목록 수집 실패::[{it.key}] 목록 수집 실패({it.exc}). "
                "이번 실행에서 이 소스를 건너뛰었습니다.",
                flush=True,
            )
            rows.append((it.key, "목록 수집 실패", it.exc))
        elif it.kind == SOURCE_PARSE_ZERO:
            print(
                f"::warning title=목록 파싱 0건::[{it.key}] HTTP 는 성공했으나 목록 파싱이 "
                "0건입니다. 파서·마크업을 확인하세요.",
                flush=True,
            )
            rows.append((it.key, "목록 파싱 0건", "-"))
        elif it.kind == SOURCE_OUTAGE:
            print(
                f"::error title=연속 장애::[{it.key}] 목록 수집이 {it.count}회 연속 실패했습니다"
                f"(첫 실패 {it.reason}). 그동안 이 소스의 새 글은 발송되지 않았습니다 — "
                "사이트 접속과 파서를 확인하세요.",
                flush=True,
            )
            rows.append((it.key, f"연속 장애(첫 실패 {it.reason})", f"{it.count}회"))
        elif it.kind == SOURCE_CAP_DROPPED:
            print(
                f"::error title=신규 상한 초과 폐기::[{it.key}] 신규 {it.found}건 중 상한 "
                f"{it.cap}건 밖 {it.count}건을 발송 없이 seen 처리했습니다.",
                flush=True,
            )
            rows.append((it.key, "신규 상한 초과 — 발송 없이 seen", str(it.count)))
        elif it.kind == SOURCE_BACKLOG_GUARDED:
            print(
                f"::error title=과거분 보호장치::[{it.key}] 신규 {it.found}건 중 {it.count}건을 "
                f"발송 없이 seen 처리했습니다({it.reason}). 최근 게시일이 아니거나 게시일을 "
                "읽을 수 없는 글입니다 — 진짜 신규가 섞였다면 backfill 로 보충 발송하세요.",
                flush=True,
            )
            rows.append((it.key, f"과거분 보호장치({it.reason}) — 발송 없이 seen", str(it.count)))
    path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if not path:
        return
    lines = ["### 소스별 이상", "", "| 소스 | 종류 | 건수·예외 |", "|---|---|---|"]
    lines += [f"| `{k}` | {kind} | {v} |" for k, kind, v in rows]
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError as e:
        log.warning("실행 요약(GITHUB_STEP_SUMMARY) 기록 실패: %s", type(e).__name__)


def _record_retry_metadata(state: State, retry: RetryOutcome) -> bool:
    """재조회 후에도 미확보인 항목의 진단 메타데이터를 갱신한다(큐에는 남긴다).

    반환값은 '갱신한 항목이 있는지'. 알림 없이 이것만 저장해야 하는 경우가 있다.
    """
    now = utcnow_iso()
    for p in retry.still_queued:
        state.record_detail_attempt(
            ASSEMBLY_SOURCE_KEY,
            p.post_id,
            status=p.proposal_status.value,
            note=_note(p.proposal_note),
            now=now,
        )
    return bool(retry.still_queued)


def _note(raw: str) -> str:
    """state 에 남길 진단 문구 — 한 줄로 접고 길이를 제한한다."""
    text = " ".join((raw or "").split())
    return text[:NOTE_MAX_CHARS]


def _log_llm_settings(llm) -> None:
    """실행 초기에 '어느 모델을 부를 것인가'를 INFO 로 못박는다.

    장애가 났을 때 Actions 로그만 보고 실제 호출 모델을 확인할 수 있어야 한다.
    예전에는 성공한 뒤에야 모델명이 INFO 로 찍혀서, 전 요청이 실패한 실행에서는
    어느 모델을 불렀는지 로그에 남지 않았다.

    API key 는 절대 찍지 않는다 — 설정 여부만 남긴다.
    """
    if not llm.enabled:
        log.info("LLM 요약 비활성(config.yaml llm.enabled=false)")
        return
    log.info(
        "LLM 설정 — primary=%s, fallback=%s (primary 출처: %s, API key %s)",
        llm.model,
        ", ".join(llm.fallback_models) or "없음",
        llm.model_source,
        "설정됨" if llm.api_key else "없음",
    )


def _log_detail_summary(
    detail: "_DetailStats", assembly_detail: "_DetailStats"
) -> None:
    """상세 수집(전체/의안) 집계. **수집 루프가 끝나면 무조건** 남긴다.

    AI 집계와 분리한 이유: 메일 설정 누락·SMTP 인증 실패로 run() 이 조기 종료하면
    집계가 통째로 사라졌다. 상세 요청은 이미 다 돌아 통계가 손에 있는데, 하필 장애
    상황에서 진단 로그가 없어지는 셈이었다. 수집 결과는 발송 성패와 무관하므로
    발송 판단보다 먼저 기록한다.

    상세 수집 성공률 0% 는 파서·마크업이 통째로 어긋났다는 뜻이라 ERROR 로 남긴다.
    전체와 의안을 따로 판정하는 이유는, 금융위·금감원이 정상이면 합계는 멀쩡해 보여
    의안 전면 실패가 묻히기 때문이다.

    어느 ERROR 도 발송을 막지 않는다 — 본문 없이라도 제목·링크가 담긴 알림이 나가는
    편이 알림 자체가 끊기는 것보다 낫다(전체 설계 원칙).
    """
    log.info(
        "상세 수집 집계(전체) — 시도 %d건 / 성공 %d건 / 등록대기 %d건 / 실패 %d건",
        detail.attempted,
        detail.succeeded,
        detail.pending,
        detail.failed,
    )
    # 의안은 요구된 이름 그대로 attempted / available / pending / failed 를 남긴다.
    log.info(
        "의안 제안이유 집계 — attempted %d / available %d / pending %d / failed %d",
        assembly_detail.attempted,
        assembly_detail.succeeded,
        assembly_detail.pending,
        assembly_detail.failed,
    )
    # 등록 대기는 애초에 성공할 수 없는 시도이므로 분모에서 뺀 뒤 성공률을 본다.
    # 'pending 이 하나라도 있으면 판정하지 않는다'로 두면, 갓 접수된 의안 한 건 때문에
    # 나머지 소스의 전면 파서 장애가 통째로 묻힌다(등록 대기와 무관한 실패인데도).
    expected = detail.attempted - detail.pending
    if expected > 0 and detail.succeeded == 0:
        log.error(
            "상세 수집 성공률 0%% (등록 대기를 뺀 시도 %d건 전부 실패) — 파서/마크업 "
            "확인 필요. 메일은 제목·링크만으로 계속 발송합니다. debug/ 덤프를 확인하세요.",
            expected,
        )
    # 전체 ERROR 와 별개로 판정한다. 다른 소스가 성공해 위 조건이 거짓이어도
    # 의안만 전멸했다면 반드시 드러나야 한다.
    if (
        assembly_detail.attempted > 0
        and assembly_detail.succeeded == 0
        and assembly_detail.pending == 0
    ):
        log.error(
            "의안 제안이유 수집 available 0건 (시도 %d건 전부 실패, 등록대기 0건) — "
            "상세 페이지 구조/endpoint 변경 의심. 의안은 요약 없이 제목·링크만 "
            "발송됩니다. debug/assembly_bill_detail_*.txt 를 확인하고 "
            "scripts/capture_assembly_network.py 로 실제 XHR 계약을 확인하세요.",
            assembly_detail.attempted,
        )
    elif assembly_detail.failed > 0:
        # available=0 이어도 pending>0 이면 전면 실패로 보지 않는다(요구사항).
        # 다만 실패가 섞여 있다면 조용히 넘기지 않고 경고로 남긴다.
        log.warning(
            "의안 제안이유 수집 실패 %d건 (available %d / pending %d) — "
            "debug/assembly_bill_detail_*.txt 확인.",
            assembly_detail.failed,
            assembly_detail.succeeded,
            assembly_detail.pending,
        )


def _log_body_kinds(posts_by_source: dict[str, list[Post]]) -> None:
    """일반 게시물 본문 판정 집계(src/snippet.py classify_body). 관찰용이다.

    첨부 참조 안내뿐인 글은 요약 대상에서 빠지므로 AI 집계에 잡히지 않는다 — 그 수를
    여기서 따로 남긴다. 첨부 목록이 비어 있는데 첨부 안내만 있으면 수집 쪽 이상일 수
    있어 경고로 남긴다. 본문 자체는 로그에 싣지 않는다.
    """
    counts = {kind: 0 for kind in BodyKind}
    for posts in posts_by_source.values():
        for p in posts:
            # 의안·세칙/행정지도 예고(원문 항목 전용)와 구조화 항목이 있는 글은 본문 발췌
            # 경로를 타지 않는다.
            if (
                p.source_key == ASSEMBLY_SOURCE_KEY
                or p.source_key in FSS_SECTION_TITLES_BY_SOURCE
                or p.details
            ):
                continue
            kind = classify_body(p.body, p.title)
            counts[kind] += 1
            if kind is not BodyKind.ATTACHMENT_REFERENCE_ONLY:
                continue
            (log.warning if not p.attachments else log.info)(
                "[%s] body_kind=%s raw_chars=%d cleaned_chars=%d attachments=%d %s",
                p.source_key,
                kind.value,
                len(p.body or ""),
                len(clean_body_text(p.body, p.title)),
                len(p.attachments),
                p.url,
            )
    log.info(
        "본문 판정(일반) — content=%d / attachment_reference_only=%d / empty=%d",
        counts[BodyKind.CONTENT],
        counts[BodyKind.ATTACHMENT_REFERENCE_ONLY],
        counts[BodyKind.EMPTY],
    )


def _log_ai_summary(cfg, posts_by_source: dict[str, list[Post]]) -> None:
    """AI 요약 집계. 요약 단계를 실제로 지난 뒤에만 의미가 있어 따로 남긴다."""
    targets = ai_target_count(cfg.llm, posts_by_source)
    summarized = sum(
        1 for posts in posts_by_source.values() for p in posts if p.summary
    )
    log.info(
        "AI 요약 집계 — 대상 %d건 / 요약 %d건 / 발췌 폴백 %d건",
        targets,
        summarized,
        max(targets - summarized, 0),
    )


def _log_law_links(posts_by_source: dict[str, list[Post]]) -> None:
    """법령 링크가 붙은 글 수(받는 묶음과 상관없이 같은 글은 한 번). 관찰용이라 실패해도 실행을 막지 않는다."""
    try:
        posts = {p.uid: p for group in posts_by_source.values() for p in group}.values()
        titled = sum(1 for p in posts if lawlinks.in_title(p))
        linked = sum(1 for p in posts if lawlinks.of(p))
        log.info("법령 링크: 제목 %d건, 본문 %d건", titled, linked - titled)
    except Exception as e:  # noqa: BLE001
        log.warning("법령 링크 집계 실패(%s)", type(e).__name__)


def _print_dry_run(
    posts_by_source: dict[str, list[Post]],
    detail_updates: dict[str, list[Post]] | None = None,
) -> None:
    """수집 결과 출력. 신규(NEW)와 상세 업데이트(DETAIL UPDATE)를 구분해 보여준다."""
    _print_group("NEW", posts_by_source)
    if detail_updates:
        _print_group("DETAIL UPDATE", detail_updates)


def _print_group(label: str, posts_by_source: dict[str, list[Post]]) -> None:
    for source_name, posts in posts_by_source.items():
        print(f"\n=== [{label}] {source_name} ({len(posts)}건) ===")
        for p in posts:
            print(f"  [{p.date or '날짜미상'}] {p.title}")
            if p.details:
                for label_, value in p.details:
                    print(f"      {label_}: {value}")
            elif p.summary:
                for s in p.summary:
                    print(f"      · {s}")
            elif p.body:
                print(f"      (요약 없음) {p.body[:120]}")
            print(f"    {p.url}")
            if p.attachments:
                print(f"    첨부 {len(p.attachments)}개: " + ", ".join(a.filename for a in p.attachments))


if __name__ == "__main__":
    sys.exit(run())
