"""일반 소스(의안 외)의 과거분 발송 보호장치.

신규 판정이 깨지면(고정 공지 경계 판정 실패 — 2026-12-11 pipc_notice, 사이트 정렬·게시글
ID 형식 변경, 파서 변경 등) 이미 지난 글 수십 건이 '신규'로 잡힌다. 기존에는
`max_new_per_source`(50) 상한만 있어 상한 안의 과거 글이 그대로 발송됐다.

이 모듈은 **이상 신호가 있을 때만** 게시일로 한 번 더 거른다.

이상 신호(둘 중 하나):
  - 목록 수집이 max_pages 안에 이미 본 글 경계에 닿지 못함(reached_boundary=False)
  - 신규가 threshold 건을 넘음(기본 20 — 운영 이력상 일반 소스 한 실행 최대는 11건)

이상 신호가 있으면 게시일이 최근 max_age_days 일 이내인 글만 남기고, 나머지(오래된 글,
게시일을 읽을 수 없는 글)는 발송하지 않는다. 버린 글은 다른 상한 초과분과 같이 메일
성공 후 seen 으로 확정하고(매 실행 같은 경보가 반복되지 않도록) Actions 에 ::error 로
드러낸다. 진짜 신규가 섞였다면 `scripts/backfill_unsee.py` 로 보충 발송한다.

이상 신호가 없으면 아무것도 바꾸지 않는다 — 회신사례처럼 게시일(회신일)이 등록일보다
오래 전인 글이 정상적으로 소수 올라오는 소스가 있으므로, 평상시에 날짜로 거르면 정상
알림을 잃는다.

게시일을 읽을 수 없는 글을 '오래됨'으로 보는 이유: 이상 신호가 있는 실행은 신규 판정
자체를 믿을 수 없다. 이때 판독 불가를 통과시키면 날짜 파서까지 함께 깨진 경우(마크업
개편) 과거 글이 그대로 나간다. 과거분 발송은 되돌릴 수 없고, 누락은 보충 발송으로
되돌릴 수 있다(AGENTS.md Hard boundaries: 과거분을 메일로 보내지 않는다).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date

from .models import Post

log = logging.getLogger(__name__)

# 이 건수를 넘는 신규는 이상 신호. 운영 이력(2026-07~12) 일반 소스 한 실행 최대 11건.
DEFAULT_THRESHOLD = 20
# 이상 신호가 있을 때 발송을 허용하는 게시일 범위(오늘 포함, KST 기준 일수).
DEFAULT_MAX_AGE_DAYS = 14

# 목록 날짜가 게시일이 아니라 '결정일'인 소스. 결정 뒤 몇 주~몇 달 지나 게시되는 것이
# 정상이므로 기본 범위를 넓힌다(검사결과 제재 = 제재조치일, 회신사례 = 회신일).
SOURCE_DEFAULT_MAX_AGE_DAYS = {"fss_sanction": 90, "better_reply": 90}

# '2026-12-11', '2026.12.11', '2026/12/11', '20261211', '2026. 12. 11.' 를 읽는다.
_DATE_RE = re.compile(r"(\d{4})\s*[-./]?\s*(\d{1,2})\s*[-./]?\s*(\d{1,2})")

REASON_NO_BOUNDARY = "no_boundary"
REASON_OVER_THRESHOLD = "over_threshold"


@dataclass(frozen=True)
class GuardSettings:
    threshold: int = DEFAULT_THRESHOLD
    max_age_days: int = DEFAULT_MAX_AGE_DAYS

    @classmethod
    def from_extra(cls, extra: dict | None, source_key: str = "") -> "GuardSettings":
        """소스별 config 확장값(backlog_guard_threshold / backlog_guard_max_age_days).

        잘못된 값은 기본값으로 되돌리고 경고한다(보호장치가 설정 오타로 꺼지지 않도록).
        """
        ex = extra or {}
        default_age = SOURCE_DEFAULT_MAX_AGE_DAYS.get(source_key, DEFAULT_MAX_AGE_DAYS)
        return cls(
            threshold=_positive_int(ex, "backlog_guard_threshold", DEFAULT_THRESHOLD, source_key),
            max_age_days=_positive_int(ex, "backlog_guard_max_age_days", default_age, source_key),
        )


def _positive_int(ex: dict, key: str, default: int, source_key: str) -> int:
    raw = ex.get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 0
    if isinstance(raw, bool) or value <= 0:
        log.warning("[%s] %s=%r 은 양의 정수가 아님 — 기본값 %d 사용", source_key, key, raw, default)
        return default
    return value


@dataclass
class GuardResult:
    kept: list[Post] = field(default_factory=list)
    stale: list[Post] = field(default_factory=list)     # 게시일이 범위 밖
    undated: list[Post] = field(default_factory=list)   # 게시일 판독 불가
    reasons: tuple[str, ...] = ()

    @property
    def triggered(self) -> bool:
        return bool(self.reasons)

    @property
    def dropped(self) -> list[Post]:
        return self.stale + self.undated


def parse_post_date(raw: str) -> date | None:
    m = _DATE_RE.search(raw or "")
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def screen(
    posts: list[Post],
    *,
    reached_boundary: bool,
    today: date,
    settings: GuardSettings = GuardSettings(),
) -> GuardResult:
    """이상 신호가 있으면 최근 게시일 글만 남긴다. 순서는 입력 순서를 유지한다."""
    reasons: list[str] = []
    if not reached_boundary:
        reasons.append(REASON_NO_BOUNDARY)
    if len(posts) > settings.threshold:
        reasons.append(REASON_OVER_THRESHOLD)
    if not reasons:
        return GuardResult(kept=list(posts))

    result = GuardResult(reasons=tuple(reasons))
    for p in posts:
        d = parse_post_date(p.date)
        if d is None:
            result.undated.append(p)
        elif (today - d).days > settings.max_age_days:
            result.stale.append(p)
        else:
            result.kept.append(p)
    return result


def describe_reasons(reasons: tuple[str, ...]) -> str:
    labels = {
        REASON_NO_BOUNDARY: "이미 본 글 경계 미도달",
        REASON_OVER_THRESHOLD: "신규 건수 이상",
    }
    return ", ".join(labels.get(r, r) for r in reasons)
