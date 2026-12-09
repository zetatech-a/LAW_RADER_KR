#!/usr/bin/env python3
"""누락분 보충 발송 준비: 지정한 id 를 state 의 seen 목록에서 뺀다.

왜 이렇게 하는가
----------------
예전 코드는 실행당 상한을 넘는 의안을 발송 없이 seen 처리했다(영구 누락). 그 글들을
다시 보내는 가장 안전한 방법은 **seen 에서만 빼는 것**이다. 그러면 다음 정기 실행의
목록 수집이 이 글들을 다시 '신규'로 잡아, 평소와 같은 경로(상세 수집 → AI 요약 →
구독 그룹별 발송 → 메일 성공 후 seen 확정)로 보낸다. 별도 발송 코드가 없으므로
구독 fail-closed, 이월(carry-over), 과거분 보호 장치가 그대로 적용된다.

이 스크립트는 메일을 보내지 않고 네트워크에 접속하지 않는다. state 파일만 바꾼다.
보충 발송은 명시적인 작업이다(AGENTS.md: 과거 seen 을 자동으로 되살리지 않는다) —
대상 id 목록 파일을 PR 로 남기고, 소유자 승인 후에만 적용한다.

사용
----
  # 확인만(기본): 바뀔 내용을 건수로만 출력
  python scripts/backfill_unsee.py --source assembly_bill \
      --ids-file backfill/2026-12-09-assembly_bill.txt
  # 적용: state/seen.json 을 원자적으로 저장
  python scripts/backfill_unsee.py --source assembly_bill \
      --ids-file backfill/2026-12-09-assembly_bill.txt --apply

거절하는 경우(아무것도 바꾸지 않고 종료 코드 1)
  - 소스가 state 에 없거나 기준선(baselined)이 없다.
  - id 가 하나라도 seen 에 없다(이미 적용했거나 목록이 틀림).
  - id 가 상세 재조회 큐·영구 제외·이월 큐에 있다(이미 알린 글이거나 처리 중).
  - id 수가 --max 를 넘는다(기본 100 = 의안 실행당 상한. 넘으면 이월되지만, 한 번에
    되살리는 양을 상한 안으로 묶어 실수 범위를 줄인다).
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.state import State  # noqa: E402

DEFAULT_MAX = 100


def read_ids(path: str) -> list[str]:
    """한 줄에 id 하나. 빈 줄과 '#' 주석은 무시, 순서 유지·중복 제거."""
    ids: list[str] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            s = line.split("#", 1)[0].strip()
            if s:
                ids.append(s)
    return list(dict.fromkeys(ids))


def check(state: State, source: str, ids: list[str], max_ids: int) -> list[str]:
    """적용을 막는 문제를 사람이 읽을 문장(건수만)으로 돌려준다. 빈 목록이면 통과."""
    problems: list[str] = []
    if not ids:
        problems.append("id 목록이 비어 있음")
    if len(ids) > max_ids:
        problems.append(f"id {len(ids)}건이 상한 {max_ids}건을 넘음")
    if not state.is_baselined(source):
        problems.append(f"소스 '{source}' 가 state 에 없거나 기준선이 없음")
        return problems
    seen = state.seen_ids(source)
    missing = [x for x in ids if x not in seen]
    if missing:
        problems.append(f"seen 에 없는 id {len(missing)}건(이미 적용했거나 목록 오류)")
    busy = (
        set(state.pending_detail(source))
        | state.excluded_detail_ids(source)
        | set(state.deferred_new(source))
    )
    clash = [x for x in ids if x in busy]
    if clash:
        problems.append(f"재조회 큐·영구 제외·이월 큐에 있는 id {len(clash)}건")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", required=True, help="소스 key (예: assembly_bill)")
    ap.add_argument("--ids-file", required=True, help="한 줄에 id 하나")
    ap.add_argument("--state", default="state/seen.json")
    ap.add_argument("--max", type=int, default=DEFAULT_MAX, dest="max_ids")
    ap.add_argument("--apply", action="store_true", help="지정하지 않으면 확인만 한다")
    args = ap.parse_args(argv)

    ids = read_ids(args.ids_file)
    state = State(args.state)
    problems = check(state, args.source, ids, args.max_ids)
    if problems:
        for p in problems:
            print(f"거절: {p}")
        return 1

    before = len(state.seen_ids(args.source))
    removed = state.unsee(args.source, ids)
    after = len(state.seen_ids(args.source))
    print(f"[{args.source}] seen {before} → {after} (보충 발송 대상 {len(removed)}건)")
    if not args.apply:
        print("확인만 했습니다(--apply 없음). state 파일은 바뀌지 않았습니다.")
        return 0
    state.save()
    print(f"저장 완료: {args.state} — 다음 정기 실행이 {len(removed)}건을 신규로 발송합니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
