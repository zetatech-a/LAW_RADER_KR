"""의안 신규 이월(carry-over).

왜 필요한가
-----------
계류의안 Open API 는 그날 접수분을 다음 날 아침 첫 실행에 **한꺼번에** 내놓는다
(2026-12-09: 하루치 125건). 예전에는 실행당 상한(max_new_per_run)을 넘는 부분을
'상태 불일치 의심'으로 보고 seen 처리해 영구히 버렸고(2026-10-30 13건, 2026-11-23
3건, 2026-12-09 50건 누락), 상세 시간예산이 끝난 의안은 제안이유·AI 요약 없이
발송했다.

이 모듈은 두 경우 모두 의안을 **버리지 않고 다음 실행(15분 뒤)으로 넘긴다.**
넘긴 의안은 seen 이 아니므로 '알렸다'는 의미는 그대로이고, state 의 deferred_new
큐(src/state.py)에 최소 스냅샷만 남는다.

무엇을 하지 않는가
------------------
- 과거분(backlog)을 내보내지 않는다. 한 번에 비정상적으로 많은 신규가 잡히거나
  (anomaly_threshold) 제안일이 오래된 의안(max_age_days)은 이월하지 않고 기존
  보호 동작(상한 밖은 seen 처리)을 따른다 — state 가 손상돼 옛 의안이 신규로 보이는
  사고를 이월로 여러 실행에 걸쳐 흘려보내지 않기 위해서다.
- 연속실패 브레이커(전면 장애)로 막힌 의안은 넘기지 않는다. 장애는 기존처럼 ERROR 로
  발송하고 재조회 큐가 이어받는다. 넘기는 것은 '시간예산 소진으로 요청조차 못 한'
  의안뿐이며, 같은 의안은 최대 max_budget_deferrals 번만 넘긴다(무한 이월 방지).
- 다른 소스에는 적용하지 않는다(전역 max_new_per_source 안전장치는 그대로).

여기 함수들은 state 를 직접 바꾸지 않는다. 메일 성공 후에만 확정하는 트랜잭션은
main 이 담당한다(seen 확정과 같은 규칙).
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import date

from .models import Post
from .state import State

log = logging.getLogger("law_rader")

# 기본값은 여기 한 곳에만 둔다. config.yaml 의 assembly 소스 항목에서 덮어쓸 수 있다.
DEFAULT_ENABLED = True
# 한 실행에서 잡힌 신규(이월분 제외)가 이 수를 넘으면 정상적인 '하루치'가 아니라
# 상태 불일치로 보고 이월하지 않는다(0 = 끔). 과거 최대 하루치는 125건이었다.
DEFAULT_ANOMALY_THRESHOLD = 400
# 제안일이 오늘(KST)보다 이 일수 넘게 오래된 의안은 이월하지 않는다(0 = 끔).
DEFAULT_MAX_AGE_DAYS = 30
# 시간예산 소진으로 같은 의안을 넘길 수 있는 최대 횟수. 이 횟수에 닿은 뒤 또 예산이
# 모자라면 기존처럼 ERROR 로 발송하고 재조회 큐에 넣는다(0 = 예산 이월 끔).
DEFAULT_MAX_BUDGET_DEFERRALS = 2

REASON_CAP = "cap"
REASON_BUDGET = "budget"

_DATE_RE = re.compile(r"(\d{4})[-./]?(\d{2})[-./]?(\d{2})")


@dataclass(frozen=True)
class CarrySettings:
    enabled: bool = DEFAULT_ENABLED
    anomaly_threshold: int = DEFAULT_ANOMALY_THRESHOLD
    max_age_days: int = DEFAULT_MAX_AGE_DAYS
    max_budget_deferrals: int = DEFAULT_MAX_BUDGET_DEFERRALS

    @classmethod
    def from_extra(cls, extra: dict | None, source_key: str = "") -> "CarrySettings":
        """config 의 소스 항목에서 읽는다. 잘못된 값은 경고 후 기본값을 쓴다.

        잘못된 한 줄 때문에 이월이 꺼지면 곧바로 영구 누락이 되므로, 해석할 수 없는
        값은 '끔'이 아니라 **기본값**으로 되돌린다. 끄려면 명시적으로 false / 0 을 쓴다.
        """
        ex = extra or {}
        enabled_raw = ex.get("carry_over_enabled", DEFAULT_ENABLED)
        if isinstance(enabled_raw, bool):
            enabled = enabled_raw
        else:
            log.warning(
                "[%s] carry_over_enabled 값이 bool 이 아니라 기본값(%s)을 씁니다(%r)",
                source_key, DEFAULT_ENABLED, enabled_raw,
            )
            enabled = DEFAULT_ENABLED
        return cls(
            enabled=enabled,
            anomaly_threshold=_non_negative_int(
                ex, "carry_over_anomaly_threshold", DEFAULT_ANOMALY_THRESHOLD, source_key
            ),
            max_age_days=_non_negative_int(
                ex, "carry_over_max_age_days", DEFAULT_MAX_AGE_DAYS, source_key
            ),
            max_budget_deferrals=_non_negative_int(
                ex, "detail_budget_max_deferrals", DEFAULT_MAX_BUDGET_DEFERRALS, source_key
            ),
        )


def _non_negative_int(ex: dict, key: str, default: int, source_key: str) -> int:
    raw = ex.get(key, default)
    value: int | None = None
    if isinstance(raw, bool):
        value = None
    elif isinstance(raw, int):
        value = raw
    elif isinstance(raw, float) and math.isfinite(raw) and raw.is_integer():
        value = int(raw)
    if value is None or value < 0:
        log.warning("[%s] %s 값이 올바르지 않아 기본값 %d 을 씁니다(%r)", source_key, key, default, raw)
        return default
    return value


@dataclass(frozen=True)
class CarriedBill:
    """state 의 deferred_new 항목 하나(읽기 전용 뷰)."""

    bill_id: str
    title: str = ""
    url: str = ""
    date: str = ""
    reason: str = ""
    budget_deferrals: int = 0
    first_deferred_at: str = ""

    def to_post(self, *, source_key: str, source_name: str) -> Post:
        return Post(
            source_key=source_key,
            source_name=source_name,
            post_id=self.bill_id,
            title=self.title or self.bill_id,
            url=self.url,
            date=self.date,
        )


def load_carried(
    state: State, source_key: str, *, exclude: set[str]
) -> tuple[list[CarriedBill], list[str]]:
    """이월 큐를 (유효 항목, 정리할 ID) 로 읽는다.

    exclude(이미 seen·영구 제외·재조회 큐에 있는 ID)에 든 항목은 이미 알렸거나 더
    다루지 않기로 한 의안이므로 다시 보내지 않는다 — 다음 확정 때 큐에서 지운다.
    URL 이 없는 항목도 보낼 수 없으므로 정리 대상이다.
    순서는 '처음 이월된 시각 → 저장 순서'로 결정적이다.
    """
    valid: list[tuple[str, int, CarriedBill]] = []
    orphans: list[str] = []
    for idx, (bill_id, raw) in enumerate(state.deferred_new(source_key).items()):
        url = _text(raw.get("url"))
        if bill_id in exclude or not url:
            orphans.append(bill_id)
            continue
        item = CarriedBill(
            bill_id=bill_id,
            title=_text(raw.get("title")),
            url=url,
            date=_text(raw.get("date")),
            reason=_text(raw.get("reason")),
            budget_deferrals=_int(raw.get("budget_deferrals")),
            first_deferred_at=_text(raw.get("first_deferred_at")),
        )
        valid.append((item.first_deferred_at, idx, item))
    valid.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in valid], orphans


@dataclass
class CarryPlan:
    """이번 실행에서 무엇을 보내고, 넘기고, 버릴지."""

    selected: list[Post] = field(default_factory=list)   # 상세 수집 + 발송 대상(이월분 먼저)
    deferred: list[Post] = field(default_factory=list)   # 상한 초과 → 다음 실행으로
    dropped: list[Post] = field(default_factory=list)    # 보호장치 → seen 처리, 발송 안 함
    anomaly: bool = False
    carried_selected: int = 0                            # selected 중 이월분 수


def plan_batch(
    carried: list[Post],
    new_posts: list[Post],
    *,
    cap: int,
    settings: CarrySettings,
    today: date,
) -> CarryPlan:
    """이월분 + 이번 신규를 상한(cap)에 맞춰 나눈다.

    - 순서: 이월분(오래된 것 먼저) → 이번 신규(목록 순서). 앞에서부터 cap 건을 고른다.
    - 상한 밖:
        이월분           → 계속 이월(이미 정상으로 판정해 넘긴 의안이다)
        이월 꺼짐·이상 대량 → 기존 보호 동작(dropped: seen 처리, 발송 안 함)
        제안일이 오래됨    → dropped
        그 밖             → deferred(다음 실행)
    """
    plan = CarryPlan()
    carried_ids = {p.post_id for p in carried}
    candidates = list(carried) + list(new_posts)
    limit = max(cap, 0)
    plan.selected = candidates[:limit]
    plan.carried_selected = sum(1 for p in plan.selected if p.post_id in carried_ids)
    overflow = candidates[limit:]

    plan.anomaly = settings.anomaly_threshold > 0 and len(new_posts) > settings.anomaly_threshold
    for p in overflow:
        if p.post_id in carried_ids:
            plan.deferred.append(p)
        elif not settings.enabled or plan.anomaly:
            plan.dropped.append(p)
        elif is_stale(p.date, today, settings.max_age_days):
            plan.dropped.append(p)
        else:
            plan.deferred.append(p)
    return plan


def split_budget_skipped(
    posts: list[Post],
    prior_budget_deferrals: dict[str, int],
    settings: CarrySettings,
) -> tuple[list[Post], list[Post]]:
    """상세 수집 후: (이번에 보낼 것, 시간예산 소진으로 다음 실행에 넘길 것).

    넘기는 조건: 이월이 켜져 있고, 요청을 한 번도 보내지 못했으며(budget_skipped),
    그 의안을 시간예산 때문에 넘긴 횟수가 상한 미만일 때. 나머지는 이번에 보낸다.
    """
    send: list[Post] = []
    carry: list[Post] = []
    for p in posts:
        if (
            settings.enabled
            and settings.max_budget_deferrals > 0
            and p.budget_skipped
            and prior_budget_deferrals.get(p.post_id, 0) < settings.max_budget_deferrals
        ):
            carry.append(p)
        else:
            send.append(p)
    return send, carry


def is_stale(raw_date: str, today: date, max_age_days: int) -> bool:
    """제안일이 오늘보다 max_age_days 넘게 오래됐는가. 읽을 수 없으면 False.

    판독 불가를 '오래됨'으로 보면 날짜 형식이 바뀐 날 정상 의안이 전부 버려진다.
    그런 경우는 anomaly_threshold 가 따로 막는다.
    """
    if max_age_days <= 0:
        return False
    m = _DATE_RE.search(raw_date or "")
    if not m:
        return False
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return False
    return (today - d).days > max_age_days


def build_notice(*, sent: int, carried_in: int, carried_out: int, dropped: int) -> str:
    """메일 의안 구역에 붙일 한 줄 안내. 알릴 것이 없으면 빈 문자열."""
    parts: list[str] = []
    if carried_out > 0:
        parts.append(
            f"신규 의안이 많아 이번 메일에 {sent}건을 싣고, 나머지 {carried_out}건은 "
            "다음 메일(약 15분 뒤)로 이어서 보냅니다."
        )
    if carried_in > 0:
        parts.append(f"이전 실행에서 이월된 의안 {carried_in}건이 포함되어 있습니다.")
    if dropped > 0:
        parts.append(
            f"의안 {dropped}건은 비정상 대량 유입 보호장치로 발송되지 않았습니다(운영자 확인 중)."
        )
    return " ".join(parts)


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
