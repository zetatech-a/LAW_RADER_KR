"""이미 발송한 게시글 ID + 상세 재조회 대기열 저장소(State), 소스별 연속 장애 카운터(SourceHealth).

state/seen.json 구조:
{
  "<source_key>": {
    "seen": ["id1", "id2", ...],   # 최근 것부터. 소스별 보관 상한은 seen_limit() 참조
    "baselined": true,              # 최초 1회 기준선 수립 완료 여부
    "excluded_detail_ids": ["id"],  # (선택) 상세 재조회 영구 제외 목록 — 상한·만료 없음
    "pending_detail": {             # (선택) 상세를 아직 확보하지 못한 항목의 재조회 큐
      "<post_id>": {
        "title": "...", "url": "...", "date": "...",
        "status": "pending", "attempts": 1,
        "first_seen_at": "...", "last_attempt_at": "...", "note": "..."
      }
    },
    "deferred_new": {               # (선택) 아직 알리지 않은 신규의 이월 큐(의안 전용)
      "<post_id>": {
        "title": "...", "url": "...", "date": "...",
        "reason": "cap" | "budget", "budget_deferrals": 0,
        "first_deferred_at": "...", "last_deferred_at": "..."
      }
    }
  },
  ...
}

- 특정 소스가 처음 등장(baselined 없음)하면: 현재 목록을 모두 seen 으로 기록하되
  메일은 보내지 않는다(= 백로그 전체를 첫 실행에 쏟아내지 않기 위한 기준선 수립).
- 이후 실행부터 seen 에 없는 항목만 '신규'로 판정한다.

seen 과 pending_detail 은 **다른 질문에 답한다.**
  seen           = "이 의안의 존재를 사용자에게 이미 알렸다"
  pending_detail = "그런데 제안이유 및 주요내용은 아직 확보하지 못했다"
둘을 한 상태로 묶으면(= 예전 동작) 최초 알림이 나간 순간 그 의안은 영원히 신규가
아니게 되어, 나중에 제안이유가 등록돼도 다시 조회할 기회가 사라진다.

pending_detail 은 **선택 키**다. 이 키가 없는 기존 seen.json 도 migration 없이 그대로
읽히며 빈 큐로 취급된다. 항목에 우리가 모르는 필드가 있어도 지우지 않고 보존한다
(앞으로 늘어날 진단 필드를 이전 버전이 지워버리는 사고를 막는다).

excluded_detail_ids 도 **선택 키**다(없으면 빈 목록). 운영자가 "더 이상 상세를
재조회하지 않는다"고 명시한 의안 ID 를 담으며 자동 만료·상한이 없다. 여기 있는 ID 는
  - pending_detail 스냅샷에 나타나지 않고(재조회 대상 선정에서 빠짐),
  - queue_detail() 로 다시 큐에 들어가지 않으며,
  - main 의 신규 판정에서 '이미 아는 ID' 로 취급된다(seen 에서 빠져도 재알림되지 않음).
등록은 exclude_detail() 하나로만 한다 — 제외 등록과 큐 제거를 한 번에 처리해
'제외됐는데 큐에는 남은' 불일치 상태를 만들지 않기 위함이다.

deferred_new 는 pending_detail 과 **반대 방향**의 큐다.
  pending_detail = "알렸지만(seen) 상세가 아직 없다"
  deferred_new   = "아직 알리지 않았다(seen 아님) — 다음 실행에서 신규로 보낸다"
의안은 하루치가 다음 날 아침 한 번에 들어오므로, 실행당 상한(max_new_per_run)이나
상세 시간예산을 넘는 신규를 seen 으로 버리지 않고 여기 남겨 다음 실행이 먼저
처리한다. seen 에 넣지 않으므로 '알렸다'는 의미는 그대로 지켜지고, 메일 성공 후에만
seen 으로 옮겨진다(undefer_new). 이 키도 선택 키라 없는 파일은 빈 큐로 읽힌다.

큐에는 상세 재조회에 필요한 최소 스냅샷(title/url/date)만 담는다. 본문·첨부·요약은
넣지 않는다 — state 파일은 매 실행 커밋되는 저장소 파일이고, 알림에 필요한 것은
'다시 조회할 주소'와 '복구 알림에 쓸 원래 제목/날짜'뿐이다.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .models import ASSEMBLY_SOURCE_KEY

# 소스별 seen ID 보관 상한(짧은 문자열이라 용량 부담은 작다).
MAX_PER_SOURCE = 5000

# seen 을 상한 없이 누적하는 소스. 의안은 계류 기간이 길어 오래된 BILL_ID 가 목록에
# 다시 나타날 수 있고, 상한에서 밀려나면 '신규'로 오인되어 최초 알림이 중복되고 상세
# 재조회 큐가 다시 생긴다. 그래서 의안만 상한을 두지 않는다(다른 소스는 그대로 5000).
UNCAPPED_SEEN_SOURCES = frozenset({ASSEMBLY_SOURCE_KEY})

# 상세 재조회 큐가 들어가는 source entry 키.
PENDING_DETAIL_KEY = "pending_detail"

# 상세 재조회 영구 제외 목록이 들어가는 source entry 키.
EXCLUDED_DETAIL_KEY = "excluded_detail_ids"

# 아직 알리지 않은 신규의 이월 큐가 들어가는 source entry 키.
DEFERRED_NEW_KEY = "deferred_new"


def seen_limit(source_key: str) -> int | None:
    """소스의 seen 보관 상한. None 이면 상한 없음."""
    return None if source_key in UNCAPPED_SEEN_SOURCES else MAX_PER_SOURCE


def utcnow_iso() -> str:
    """저장용 UTC 타임스탬프(초 단위, 'Z' 접미).

    테스트가 시계를 주입할 수 있도록 상태 변경 API 는 모두 now 인자를 받는다
    (실제 sleep 으로 시간을 흘려보내는 테스트를 쓰지 않기 위함).
    """
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def parse_ts(value) -> float | None:
    """저장된 ISO-8601 문자열 → epoch 초. 읽을 수 없으면 None.

    None 은 '시각을 알 수 없음'이며, 재조회 판정에서는 **즉시 due** 로 다룬다
    (판독 불가를 이유로 재조회를 영구히 미루면 누락 방지라는 목적에 반한다).
    """
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


class State:
    def __init__(self, path: str | Path = "state/seen.json"):
        self.path = Path(path)
        self._data: dict[str, dict] = {}
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                loaded = {}
            # 최상위가 dict 가 아니면(손상) 빈 상태로 시작한다 — 아래 접근이
            # 전부 dict 를 전제하므로 여기서 한 번만 방어한다.
            self._data = loaded if isinstance(loaded, dict) else {}

    # --- seen / baseline (기존 계약 그대로) ---
    def is_baselined(self, source_key: str) -> bool:
        return self._entry_ro(source_key).get("baselined", False)

    def seen_ids(self, source_key: str) -> set[str]:
        seen = self._entry_ro(source_key).get("seen", [])
        return set(seen) if isinstance(seen, list) else set()

    def is_new(self, source_key: str, post_id: str) -> bool:
        return post_id not in self.seen_ids(source_key)

    def mark_seen(self, source_key: str, post_ids: list[str], *, baselined: bool = True) -> None:
        entry = self._entry(source_key)
        existing = entry.get("seen")
        if not isinstance(existing, list):
            existing = []
        # 새 id 를 앞쪽에 추가하고 중복 제거, 소스별 상한 유지(상한 없는 소스는 전부 보존)
        merged = list(dict.fromkeys(list(post_ids) + existing))
        limit = seen_limit(source_key)
        entry["seen"] = merged if limit is None else merged[:limit]
        if baselined:
            entry["baselined"] = True

    def unsee(self, source_key: str, post_ids: list[str]) -> list[str]:
        """seen 목록에서 id 를 뺀다 — **명시적 보충 발송 전용**(scripts/backfill_unsee.py).

        다음 실행의 목록 수집이 이 글들을 다시 '신규'로 잡아 일반 경로(상세 수집 →
        AI 요약 → 발송 → seen 확정)로 보낸다. 자동 경로에서 부르지 않는다
        (AGENTS.md: 과거 seen 을 자동으로 되살리지 않는다). 실제로 뺀 id 를 돌려준다.
        """
        entry = self._entry_ro(source_key)
        existing = entry.get("seen")
        if not isinstance(existing, list):
            return []
        drop = set(post_ids)
        removed = [x for x in existing if x in drop]
        if removed:
            entry["seen"] = [x for x in existing if x not in drop]
        return removed

    # --- 상세 재조회 큐 ---
    def pending_detail(self, source_key: str) -> dict[str, dict]:
        """소스의 재조회 큐 스냅샷(복사본).

        키가 없거나 형태가 깨졌으면 빈 dict 를 돌려준다 — 큐 하나가 망가졌다고
        State 로드 전체(=신규 판별 기준선)를 잃으면 그 편이 훨씬 큰 사고다.
        """
        raw = self._entry_ro(source_key).get(PENDING_DETAIL_KEY)
        if not isinstance(raw, dict):
            return {}
        # 영구 제외 ID 는 파일에 큐 항목이 남아 있어도(수동 편집 등) 재조회 대상이 아니다.
        excluded = self.excluded_detail_ids(source_key)
        return {
            k: dict(v)
            for k, v in raw.items()
            if isinstance(k, str) and k and isinstance(v, dict) and k not in excluded
        }

    def excluded_detail_ids(self, source_key: str) -> set[str]:
        """상세 재조회 영구 제외 ID. 키가 없거나 형태가 깨졌으면 빈 집합."""
        raw = self._entry_ro(source_key).get(EXCLUDED_DETAIL_KEY)
        if not isinstance(raw, list):
            return set()
        return {v for v in raw if isinstance(v, str) and v}

    def exclude_detail(self, source_key: str, post_ids: list[str]) -> None:
        """post_ids 를 상세 재조회에서 영구 제외한다(제외 등록 + 큐 제거를 한 번에).

        seen 은 건드리지 않는다 — '알렸다'는 사실은 그대로이고, 상세를 더 찾지 않을
        뿐이다. 기존 목록 순서를 유지한 채 새 ID 를 뒤에 덧붙이며 상한·만료는 없다.
        """
        entry = self._entry(source_key)
        existing = entry.get(EXCLUDED_DETAIL_KEY)
        if not isinstance(existing, list):
            existing = []
        entry[EXCLUDED_DETAIL_KEY] = list(
            dict.fromkeys(existing + [i for i in post_ids if isinstance(i, str) and i])
        )
        for post_id in post_ids:
            self.unqueue_detail(source_key, post_id)

    def queue_detail(
        self,
        source_key: str,
        post_id: str,
        *,
        title: str = "",
        url: str = "",
        date: str = "",
        status: str = "",
        note: str = "",
        now: str | None = None,
    ) -> None:
        """최초 알림을 보낸 뒤 상세가 미확보인 항목을 큐에 등록한다.

        이미 큐에 있으면 스냅샷과 상태만 갱신하고 first_seen_at 은 유지한다
        (얼마나 오래 미확보 상태인지가 운영 판단의 근거이므로 덮어쓰지 않는다).

        attempts 를 1 로 시작하는 이유: 이 항목은 이번 실행에서 이미 한 번 상세를
        시도했고(그 결과가 PENDING/ERROR/UNKNOWN 이라 큐에 들어온 것) last_attempt_at
        도 그 시도 시각이다. 0 으로 두면 방금 두드린 사이트를 다음 실행에서 곧바로
        다시 두드리게 된다.

        영구 제외 ID 는 등록하지 않는다(exclude_detail 참조).
        """
        if post_id in self.excluded_detail_ids(source_key):
            return
        ts = now or utcnow_iso()
        queue = self._queue(source_key)
        entry = queue.get(post_id)
        if not isinstance(entry, dict):
            entry = {"first_seen_at": ts, "attempts": 0}
            queue[post_id] = entry
        entry.setdefault("first_seen_at", ts)
        entry["title"] = title
        entry["url"] = url
        entry["date"] = date
        entry["status"] = status
        entry["note"] = note
        entry["attempts"] = _as_int(entry.get("attempts")) + 1
        entry["last_attempt_at"] = ts

    def record_detail_attempt(
        self,
        source_key: str,
        post_id: str,
        *,
        status: str,
        note: str = "",
        now: str | None = None,
    ) -> None:
        """기존 큐 항목의 재시도 결과(진단 메타데이터)를 기록한다.

        큐에 없는 항목은 만들지 않는다 — 재시도는 큐에 있는 것에만 일어나고,
        여기서 새로 만들면 '알림을 보낸 적 없는 의안'이 큐에 생길 수 있다.
        """
        queue = self._queue(source_key)
        entry = queue.get(post_id)
        if not isinstance(entry, dict):
            return
        entry["status"] = status
        entry["note"] = note
        entry["attempts"] = _as_int(entry.get("attempts")) + 1
        entry["last_attempt_at"] = now or utcnow_iso()

    # --- 신규 이월 큐(아직 알리지 않은 신규) ---
    def deferred_new(self, source_key: str) -> dict[str, dict]:
        """이월 큐 스냅샷(복사본, 저장 순서 유지). 깨져 있으면 빈 dict."""
        raw = self._entry_ro(source_key).get(DEFERRED_NEW_KEY)
        if not isinstance(raw, dict):
            return {}
        return {
            k: dict(v)
            for k, v in raw.items()
            if isinstance(k, str) and k and isinstance(v, dict)
        }

    def defer_new(
        self,
        source_key: str,
        post_id: str,
        *,
        title: str = "",
        url: str = "",
        date: str = "",
        reason: str = "",
        budget_skipped: bool = False,
        now: str | None = None,
    ) -> None:
        """아직 알리지 않은 신규를 다음 실행으로 넘긴다(seen 은 건드리지 않는다).

        이미 있으면 스냅샷·사유만 갱신하고 first_deferred_at 은 유지한다.
        budget_deferrals 는 '시간예산 소진으로 요청조차 못 하고 넘긴 횟수'다 — 이 값이
        상한에 닿으면 main 이 더 넘기지 않고 ERROR 로 발송한다(무한 이월 방지).
        """
        ts = now or utcnow_iso()
        queue = self._entry(source_key).get(DEFERRED_NEW_KEY)
        if not isinstance(queue, dict):
            queue = {}
            self._entry(source_key)[DEFERRED_NEW_KEY] = queue
        entry = queue.get(post_id)
        if not isinstance(entry, dict):
            entry = {"first_deferred_at": ts, "budget_deferrals": 0}
            queue[post_id] = entry
        entry.setdefault("first_deferred_at", ts)
        entry["title"] = title
        entry["url"] = url
        entry["date"] = date
        entry["reason"] = reason
        entry["budget_deferrals"] = _as_int(entry.get("budget_deferrals")) + (
            1 if budget_skipped else 0
        )
        entry["last_deferred_at"] = ts

    def undefer_new(self, source_key: str, post_ids) -> None:
        """이월 큐에서 제거(발송 완료 또는 의도적 폐기). 비면 키를 지운다."""
        entry = self._data.get(source_key)
        if not isinstance(entry, dict):
            return
        queue = entry.get(DEFERRED_NEW_KEY)
        if not isinstance(queue, dict):
            return
        for post_id in post_ids:
            queue.pop(post_id, None)
        if not queue:
            entry.pop(DEFERRED_NEW_KEY, None)

    def unqueue_detail(self, source_key: str, post_id: str) -> None:
        """상세를 사용자에게 전달 완료 → 큐에서 제거."""
        entry = self._data.get(source_key)
        if not isinstance(entry, dict):
            return
        queue = entry.get(PENDING_DETAIL_KEY)
        if isinstance(queue, dict):
            queue.pop(post_id, None)
            if not queue:
                # 빈 dict 는 남겨도 무해하지만, 기존 파일 모양(키 없음)으로 되돌려
                # 이 기능을 쓰지 않는 소스의 entry 가 불필요하게 커지지 않게 한다.
                entry.pop(PENDING_DETAIL_KEY, None)

    # --- 내부 ---
    def _entry_ro(self, source_key: str) -> dict:
        entry = self._data.get(source_key)
        return entry if isinstance(entry, dict) else {}

    def _entry(self, source_key: str) -> dict:
        entry = self._data.get(source_key)
        if not isinstance(entry, dict):
            entry = {"seen": [], "baselined": False}
            self._data[source_key] = entry
        entry.setdefault("seen", [])
        entry.setdefault("baselined", False)
        return entry

    def _queue(self, source_key: str) -> dict:
        entry = self._entry(source_key)
        queue = entry.get(PENDING_DETAIL_KEY)
        if not isinstance(queue, dict):
            queue = {}
            entry[PENDING_DETAIL_KEY] = queue
        return queue

    def save(self) -> None:
        # 원자적 저장: 임시파일에 먼저 쓰고 flush/fsync 후 os.replace 로 교체한다.
        # (도중 취소·오류로 대상 파일이 잘린 JSON 으로 남아 다음 실행이 전체 소스를
        #  재기준선 잡는 일을 막는다)
        _atomic_write_json(self.path, self._data)


# 목록 수집이 이만큼 연속으로 실패하면 '연속 장애'로 알린다. 근거: 4주 실측에서 일시
# 실패는 모두 2회 이하로 끝났다(docs/operations/consecutive-failure-alert.md ③).
SOURCE_OUTAGE_THRESHOLD = 3


class SourceHealth:
    """소스별 연속 목록 실패 횟수(state/source_health.json).

    {"<source_key>": {"failures": 3, "since": "2026-12-22T00:07:19Z"}} — 실패 중인 소스만 있다.

    seen.json 과 **다른 파일**이다. 이 파일이 깨지거나 저장에 실패해도 신규 판정·발송에
    영향이 없어야 하기 때문이다. 읽을 수 없으면 0 부터 다시 세고(경보가 늦어질 뿐이다),
    저장 실패는 호출자가 경고만 남긴다.
    """

    FILENAME = "source_health.json"

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._data: dict[str, dict] = {}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            loaded = {}
        if isinstance(loaded, dict):
            for key, entry in loaded.items():
                failures = _as_int(entry.get("failures")) if isinstance(entry, dict) else 0
                if failures > 0:
                    self._data[key] = {
                        "failures": failures, "since": str(entry.get("since") or "")
                    }

    def update(self, *, failed, succeeded, now: str | None = None) -> bool:
        """이번 실행 결과를 반영한다. 바뀐 것이 있으면 True.

        failed·succeeded 어느 쪽에도 없는 소스(비활성·--only 제외)는 건드리지 않는다.
        """
        changed = False
        for key in succeeded:
            changed |= self._data.pop(key, None) is not None
        for key in failed:
            entry = self._data.setdefault(key, {"failures": 0, "since": now or utcnow_iso()})
            entry["failures"] += 1
            changed = True
        return changed

    def outages(self, keys) -> list[tuple[str, int, str]]:
        """keys 가운데 임계값에 닿은 소스의 (key, 연속 횟수, 첫 실패 시각)."""
        return [
            (k, self._data[k]["failures"], self._data[k]["since"])
            for k in keys
            if k in self._data and self._data[k]["failures"] >= SOURCE_OUTAGE_THRESHOLD
        ]

    def save(self) -> None:
        _atomic_write_json(self.path, self._data)


def _atomic_write_json(path: Path, data) -> None:
    """임시파일에 쓰고 fsync 후 교체한다(도중에 끊겨도 잘린 JSON 이 남지 않는다)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _as_int(value) -> int:
    """attempts 처럼 숫자여야 하는 필드를 안전하게 읽는다(깨져 있으면 0)."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
