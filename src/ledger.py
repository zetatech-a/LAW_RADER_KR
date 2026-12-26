"""발송 장부: 실행마다 보낸 글과 보내지 않고 넘긴 글을 남기고, 달마다 센다(네트워크·메일 없음).

    python -m src.ledger month            # 이번 달
    python -m src.ledger month 2026-12

장부는 상태 파일 옆 `ledger/<YYYY-MM>.jsonl`(KST 달)이고 한 줄이 글 하나다.

- 보낸 글(`sent`)과 고른 구독자가 없어 아무에게도 가지 않은 글(`no_recipient`)은 소스·식별자·
  게시일·업권만 남긴다. 저장소가 공개이므로 제목·링크를 쌓지 않는다.
- 발송 없이 seen 처리한 글(`skipped`)은 보충 발송을 정할 수 있게 이유·제목·링크도 남긴다.
- 받는 사람·구독자 식별자·인원수·본문은 어느 줄에도 없다.

신규 판별에는 쓰지 않는다. 그 기준은 seen 하나뿐이다. 장부를 쓰지 못해도 메일과 seen 은
그대로이고(main 이 예외를 삼킨다), 그날은 '불완전'으로 표시된다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import Post
from .sectors import classify

KST = timezone(timedelta(hours=9))

DIRNAME = "ledger"
# 장부를 쓰지 못한 날과 건수. 다음에 쓸 수 있을 때 장부로 옮기고 지운다.
GAP_NAME = "gap.json"

SENT = "sent"
NO_RECIPIENT = "no_recipient"
SKIPPED = "skipped"
GAP = "gap"

REASON_CAP = "cap"
REASON_BACKLOG = "backlog_guard"
REASON_ASSEMBLY = "assembly_guard"
REASON_TEXT = {
    REASON_CAP: "상한 초과",
    REASON_BACKLOG: "과거분 보호",
    REASON_ASSEMBLY: "의안 보호",
}

_MONTH = re.compile(r"\d{4}-(?:0[1-9]|1[0-2])")


def ledger_dir(state_path: str | Path) -> Path:
    return Path(state_path).parent / DIRNAME


def _read(path: Path) -> tuple[list[dict], int]:
    """장부 한 달치와 읽지 못한 줄 수."""
    rows, broken = [], 0
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        if isinstance(row, dict) and isinstance(row.get("result"), str):
            rows.append(row)
        else:
            broken += 1
    return rows, broken


def _read_all(folder: Path) -> list[dict]:
    return [row for path in sorted(folder.glob("*.jsonl")) for row in _read(path)[0]]


def _key(row: dict) -> tuple:
    return row.get("source"), row.get("id"), row["result"]


def _read_gap(folder: Path) -> dict[str, int]:
    try:
        value = json.loads((folder / GAP_NAME).read_text(encoding="utf-8"))
        return {str(day): int(count) for day, count in value.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def append(
    folder: Path,
    sent: Iterable[Post],
    skipped: Iterable[tuple[Post, str]],
    received: frozenset[str] | None = None,
    *,
    now: datetime | None = None,
    run_id: str = "",
) -> int:
    """이번 실행의 글을 장부에 더하고 더한 줄 수를 돌려준다.

    received 는 받는 사람이 있는 소스 key 묶음이다(None = 모든 소스). 같은 (소스, 식별자,
    결과)가 어느 달에든 이미 있으면 다시 쓰지 않는다.
    """
    now = now or datetime.now(timezone.utc)
    base = {"at": now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "run": run_id}

    def line(post: Post, result: str, **extra: str) -> dict:
        return {
            **base, "source": post.source_key, "id": post.post_id, "date": post.date.strip()[:20],
            "sectors": list(classify(post.title)), "result": result, **extra,
        }

    rows = [
        line(p, SENT if received is None or p.source_key in received else NO_RECIPIENT)
        for p in sent
    ]
    rows += [line(p, SKIPPED, reason=why, title=p.title, url=p.url) for p, why in skipped]
    gap = _read_gap(folder)
    if not rows and not gap:
        return 0

    known = {_key(row) for row in _read_all(folder)}
    fresh = [{**base, "result": GAP, "day": day, "count": n} for day, n in sorted(gap.items())]
    for row in rows:
        if _key(row) not in known:
            known.add(_key(row))
            fresh.append(row)
    if fresh:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{now.astimezone(KST):%Y-%m}.jsonl"
        text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in fresh)
        if path.exists() and path.stat().st_size and not path.read_bytes().endswith(b"\n"):
            text = "\n" + text  # 지난번에 쓰다 끊긴 줄과 섞이지 않게 한다
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    (folder / GAP_NAME).unlink(missing_ok=True)
    return len(fresh)


def mark_gap(folder: Path, count: int, *, now: datetime | None = None) -> None:
    """장부를 쓰지 못했음을 남긴다. 이것도 실패할 수 있다(호출자가 삼킨다)."""
    day = f"{(now or datetime.now(timezone.utc)).astimezone(KST):%Y-%m-%d}"
    gap = _read_gap(folder)
    gap[day] = gap.get(day, 0) + count
    folder.mkdir(parents=True, exist_ok=True)
    (folder / GAP_NAME).write_text(json.dumps(gap) + "\n", encoding="utf-8", newline="\n")


def month_text(folder: Path, month: str) -> str:
    """한 달의 소스별 건수."""
    path = folder / f"{month}.jsonl"
    rows, broken = _read(path) if path.exists() else ([], 0)
    # 넘긴 글을 되살려 보낸 달, 빠진 날을 옮겨 적은 달은 다를 수 있으므로 모든 달을 본다.
    everything = _read_all(folder)
    sent_ever = {_key(r)[:2] for r in everything if r["result"] == SENT}
    counts: dict[str, Counter] = defaultdict(Counter)
    gap_days: Counter = Counter()
    for row in rows:
        if row["result"] == GAP:
            continue
        source = counts[str(row.get("source"))]
        source[row["result"]] += 1
        if row["result"] == SKIPPED:
            source[str(row.get("reason"))] += 1
            source["later"] += _key(row)[:2] in sent_ever
    for row in everything:
        if row["result"] == GAP and str(row.get("day", "")).startswith(month):
            gap_days[row["day"]] += int(row.get("count") or 0)
    for day, count in _read_gap(folder).items():
        if day.startswith(month):
            gap_days[day] += count

    lines = [f"{month} 발송 장부"]
    if not counts and not gap_days and not broken:
        return "\n".join([*lines, "기록 없음"]) + "\n"
    for source, c in sorted(counts.items()):
        text = f"- {source}: 보냄 {c[SENT]} · 넘김 {c[SKIPPED]} · 받는 사람 없음 {c[NO_RECIPIENT]}"
        if c[SKIPPED]:
            why = [f"{label} {c[reason]}" for reason, label in REASON_TEXT.items() if c[reason]]
            text += f" (넘긴 이유: {', '.join(why)}; 나중에 보충 발송됨 {c['later']})"
        lines.append(text)
    total = sum(counts.values(), Counter())
    lines.append(f"합계: 보냄 {total[SENT]} · 넘김 {total[SKIPPED]}"
                 f"(보충 발송 안 됨 {total[SKIPPED] - total['later']}) · 받는 사람 없음 {total[NO_RECIPIENT]}")
    lines += [f"불완전: {day} — 장부에 남기지 못한 글 {n}건" for day, n in sorted(gap_days.items())]
    if broken:
        lines.append(f"불완전: 읽을 수 없는 줄 {broken}개")
    return "\n".join(lines) + "\n"


def _month(value: str) -> str:
    if not _MONTH.fullmatch(value):
        raise argparse.ArgumentTypeError("YYYY-MM 형식이어야 합니다")
    return value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="발송 장부를 달마다 센다(읽기만 한다).")
    commands = parser.add_subparsers(dest="command", required=True)
    month = commands.add_parser("month", help="한 달의 보냄·넘김·받는 사람 없음 수")
    month.add_argument("month", nargs="?", type=_month, help="YYYY-MM (기본: 이번 달, KST)")
    month.add_argument("--state", default="state/seen.json", help="상태 파일(장부는 그 옆 ledger/)")
    args = parser.parse_args(argv)
    sys.stdout.write(month_text(
        ledger_dir(args.state), args.month or f"{datetime.now(KST):%Y-%m}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
