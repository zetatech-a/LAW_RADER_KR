"""발송 장부: 실행마다 보낸 글과 보내지 않고 넘긴 글을 남기고, 달마다 센다(네트워크·메일 없음).

    python -m src.ledger month            # 이번 달
    python -m src.ledger month 2026-12
    python -m src.ledger month --out month.html   # 업권별 글 수까지 한 장으로

장부는 상태 파일 옆 `ledger/<YYYY-MM>.jsonl`(KST 달)이고 한 줄이 글 하나나 그날의 목록 결과 하나다.

- 보낸 글(`sent`)과 고른 구독자가 없어 아무에게도 가지 않은 글(`no_recipient`)은 소스·식별자·
  게시일·업권만 남긴다. 저장소가 공개이므로 제목·링크를 쌓지 않는다.
- 발송 없이 seen 처리한 글(`skipped`)은 보충 발송을 정할 수 있게 이유·제목·링크도 남긴다.
- 목록 결과(`listed`·`unlisted`)는 날짜와 소스만 남긴다. '글 없음'과 '받지 못함'을 가르는 기록이다.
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
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path

from .models import ASSEMBLY_SOURCE_KEY, Post
from .sectors import SECTORS, sectors_of

KST = timezone(timedelta(hours=9))

DIRNAME = "ledger"
# 장부를 쓰지 못한 날과 건수. 다음에 쓸 수 있을 때 장부로 옮기고 지운다.
GAP_NAME = "gap.json"

SENT = "sent"
NO_RECIPIENT = "no_recipient"
SKIPPED = "skipped"
GAP = "gap"
LISTED = "listed"  # 그날 목록을 받았다
UNLISTED = "unlisted"  # 그날 목록을 받으려다 실패했다

UNREAD_LIMIT = 0.7  # 업권 표시가 쓸 만한지 보는 기준(docs/plans/weekly-sector-digest.md 중단 기준)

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


def _write(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    if path.exists() and path.stat().st_size and not path.read_bytes().endswith(b"\n"):
        text = "\n" + text  # 지난번에 쓰다 끊긴 줄과 섞이지 않게 한다
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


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
            "sectors": list(sectors_of(post)), "result": result, **extra,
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
    _write(folder / f"{now.astimezone(KST):%Y-%m}.jsonl", fresh)
    (folder / GAP_NAME).unlink(missing_ok=True)
    return len(fresh)


def mark_gap(folder: Path, count: int, *, now: datetime | None = None) -> None:
    """장부를 쓰지 못했음을 남긴다. 이것도 실패할 수 있다(호출자가 삼킨다)."""
    day = f"{(now or datetime.now(timezone.utc)).astimezone(KST):%Y-%m-%d}"
    gap = _read_gap(folder)
    gap[day] = gap.get(day, 0) + count
    folder.mkdir(parents=True, exist_ok=True)
    (folder / GAP_NAME).write_text(json.dumps(gap) + "\n", encoding="utf-8", newline="\n")


def mark_lists(folder: Path, received: Iterable[str], failed: Iterable[str], *, now: datetime | None = None) -> int:
    """오늘(KST) 소스마다 목록을 받았는지 남기고 더한 줄 수를 돌려준다.

    하루의 첫 성공과 첫 실패만 남기므로 소스마다 하루 많아야 두 줄이다. 한 번이라도 받은 날은 받은 날이다.
    """
    today = (now or datetime.now(timezone.utc)).astimezone(KST)
    day, path = f"{today:%Y-%m-%d}", folder / f"{today:%Y-%m}.jsonl"
    known = {(r.get("source"), r["result"]) for r in (_read(path)[0] if path.exists() else ())
             if r["result"] in (LISTED, UNLISTED) and r.get("day") == day}
    wanted = [(key, LISTED) for key in received]
    # 이미 받은 날의 실패는 남길 것이 없다. 글은 받은 회차에 잡혔다.
    wanted += [(key, UNLISTED) for key in failed if (key, LISTED) not in known]
    fresh = [{"day": day, "source": key, "result": result} for key, result in wanted if (key, result) not in known]
    _write(path, fresh)
    return len(fresh)


@dataclass
class SourceMonth:
    """한 소스의 한 달. 날짜는 모두 KST ``YYYY-MM-DD``."""

    counts: Counter = field(default_factory=Counter)  # 결과와 넘긴 이유별 건수
    sectors: Counter = field(default_factory=Counter)  # 보낸 글의 업권. 읽지 못한 글은 ""
    listed: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)
    posted: set[str] = field(default_factory=set)

    @property
    def missed(self) -> list[str]:
        """목록을 한 번도 받지 못한 날."""
        return sorted(self.failed - self.listed)

    @property
    def quiet(self) -> list[str]:
        """목록은 받았고 새 글이 없던 날."""
        return sorted(self.listed - self.posted)

    @property
    def posts(self) -> int:
        return self.counts[SENT] + self.counts[SKIPPED] + self.counts[NO_RECIPIENT]


@dataclass
class Month:
    name: str
    sources: dict[str, SourceMonth]
    skipped: list[dict]  # 넘긴 글. later 는 나중에 보충 발송됐는가
    gap_days: dict[str, int]
    broken: int
    since: str | None  # 이 달에 목록 기록이 시작된 날. 없으면 목록 기록이 없다
    idle: list[str]  # 시작한 뒤 아무 소스의 목록 기록도 없는 날(주말·공휴일이거나 실행이 없었다)

    @property
    def total(self) -> Counter:
        return sum((s.counts for s in self.sources.values()), Counter())


def summarize(folder: Path, month: str) -> Month:
    """한 달을 센다(읽기만 한다)."""
    path = folder / f"{month}.jsonl"
    rows, broken = _read(path) if path.exists() else ([], 0)
    # 넘긴 글을 되살려 보낸 달, 빠진 날을 옮겨 적은 달은 다를 수 있으므로 모든 달을 본다.
    everything = _read_all(folder)
    sent_ever = {_key(r)[:2] for r in everything if r["result"] == SENT}
    sources: dict[str, SourceMonth] = defaultdict(SourceMonth)
    skipped: list[dict] = []
    for row in rows:
        result = row["result"]
        if result == GAP:
            continue
        source = sources[str(row.get("source"))]
        if result in (LISTED, UNLISTED):
            (source.listed if result == LISTED else source.failed).add(str(row.get("day")))
            continue
        source.counts[result] += 1
        if day := _day(row.get("at")):
            source.posted.add(day)
        if result == SKIPPED:
            later = _key(row)[:2] in sent_ever
            source.counts[str(row.get("reason"))] += 1
            source.counts["later"] += later
            skipped.append({**row, "later": later})
        elif result == SENT:
            source.sectors.update(row.get("sectors") or [""])
    gap_days: Counter = Counter()
    for row in everything:
        if row["result"] == GAP and str(row.get("day", "")).startswith(month):
            gap_days[row["day"]] += int(row.get("count") or 0)
    for day, count in _read_gap(folder).items():
        if day.startswith(month):
            gap_days[day] += count

    marked = sorted(set().union(*(s.listed | s.failed for s in sources.values())))
    idle: list[str] = []
    if marked:
        first, last = date.fromisoformat(marked[0]), date.fromisoformat(marked[-1])
        between = ((first + timedelta(days=n)).isoformat() for n in range((last - first).days))
        idle = [d for d in between if d not in marked]
    return Month(month, dict(sorted(sources.items())), skipped, dict(sorted(gap_days.items())), broken,
                 marked[0] if marked else None, idle)


def _day(at: object) -> str | None:
    try:
        return f"{datetime.fromisoformat(str(at)).astimezone(KST):%Y-%m-%d}"
    except ValueError:
        return None


def _days(days: list[str]) -> str:
    return f"{len(days)}일({', '.join(d[5:] for d in days)})"


def _coverage(m: Month) -> list[str]:
    """목록 기록이 어디까지 있는지. 없는 날을 '글 없음'으로 읽지 않게 한다."""
    if m.since is None:
        return ["목록을 받은 날 기록 없음 — 받지 못한 날과 글이 없던 날을 구분할 수 없습니다"]
    lines = [] if m.since.endswith("-01") else [f"목록을 받은 날은 {m.since}부터 기록 — 그 전 날은 기록 없음"]
    return lines + ([f"실행 기록 없는 날 {_days(m.idle)}"] if m.idle else [])


def _incomplete(m: Month) -> list[str]:
    lines = [f"불완전: {day} — 장부에 남기지 못한 글 {n}건" for day, n in m.gap_days.items()]
    return lines + ([f"불완전: 읽을 수 없는 줄 {m.broken}개"] if m.broken else [])


def _reason(row: dict) -> str:
    return REASON_TEXT.get(str(row.get("reason")), str(row.get("reason"))) + (", 나중에 보충 발송됨" if row["later"] else "")


def month_text(folder: Path, month: str) -> str:
    """한 달의 소스별 건수와 받지 못한 날, 넘긴 글."""
    m = summarize(folder, month)
    lines = [f"{month} 발송 장부"]
    if not m.sources and not m.gap_days and not m.broken:
        return "\n".join([*lines, "기록 없음"]) + "\n"
    for key, source in m.sources.items():
        c = source.counts
        if source.posts or source.listed:
            text = f"- {key}: 보냄 {c[SENT]} · 넘김 {c[SKIPPED]} · 받는 사람 없음 {c[NO_RECIPIENT]}"
        else:
            text = f"- {key}: 목록을 받지 못함"
        if c[SKIPPED]:
            why = [f"{label} {c[reason]}" for reason, label in REASON_TEXT.items() if c[reason]]
            text += f" (넘긴 이유: {', '.join(why)}; 나중에 보충 발송됨 {c['later']})"
        if source.missed:
            text += f" · 받지 못한 날 {_days(source.missed)}"
        if source.quiet:
            text += f" · 새 글 없던 날 {len(source.quiet)}일"
        lines.append(text)
    total = m.total
    lines.append(f"합계: 보냄 {total[SENT]} · 넘김 {total[SKIPPED]}"
                 f"(보충 발송 안 됨 {total[SKIPPED] - total['later']}) · 받는 사람 없음 {total[NO_RECIPIENT]}")
    lines += _coverage(m) + _incomplete(m)
    if m.skipped:
        lines.append(f"넘긴 글 {len(m.skipped)}건")
        lines += [f"  - [{r.get('source')}] {r.get('title')} ({r.get('date') or '날짜 없음'}, {_reason(r)}) {r.get('url')}"
                  for r in m.skipped]
    return "\n".join(lines) + "\n"


def _unread(sources: dict[str, SourceMonth]) -> tuple[int, int]:
    """의안을 뺀 보낸 글 가운데 업권을 읽지 못한 수와 전체 수."""
    chosen = [s for key, s in sources.items() if key != ASSEMBLY_SOURCE_KEY]
    return sum(s.sectors[""] for s in chosen), sum(s.counts[SENT] for s in chosen)


def month_html(folder: Path, month: str) -> str:
    """한 달을 HTML 한 장으로. 바깥 파일을 부르지 않는다."""
    from .weekly import _STYLE  # 수집기까지 읽는 모듈이라 이 화면을 만들 때만 부른다

    m = summarize(folder, month)
    total, names = m.total, list(m.sources)
    body = [f"<h1>{month} 발송 장부</h1>"]
    if not m.sources and not m.gap_days and not m.broken:
        body.append("<p>기록 없음</p>")
    if warn := _incomplete(m):
        body.append('<div class="warn">' + "".join(f"<p>{escape(line)}</p>" for line in warn) + "</div>")
    if m.sources:
        body.append(f"<p>보냄 {total[SENT]}건, 넘김 {total[SKIPPED]}건(보충 발송 안 됨 {total[SKIPPED] - total['later']}건), "
                    f"받는 사람 없음 {total[NO_RECIPIENT]}건</p>")
        body += [f'<p class="meta">{escape(line)}</p>' for line in _coverage(m)]
        rows = "".join(
            f"<tr><th>{escape(key)}</th><td>{s.counts[SENT]}</td><td>{s.counts[SKIPPED]}</td><td>{s.counts[NO_RECIPIENT]}</td>"
            f"<td>{escape(_days(s.missed)) if s.missed else '0일' if s.listed else '기록 없음'}</td>"
            f"<td>{f'{len(s.quiet)}일' if s.listed else '기록 없음'}</td></tr>" for key, s in m.sources.items())
        body.append('<h2>소스별</h2><div class="wide"><table><tr><th>소스</th><th>보냄</th><th>넘김</th><th>받는 사람 없음</th>'
                    f"<th>받지 못한 날</th><th>새 글 없던 날</th></tr>{rows}</table></div>")
    if m.skipped:
        body.append(f"<h2>넘긴 글 {len(m.skipped)}건</h2><ul>" + "".join(
            f'<li>{_linked(r)} <span class="meta">{escape(str(r.get("source")))}, {escape(str(r.get("date") or "날짜 없음"))}, '
            f"{escape(_reason(r))}</span></li>" for r in m.skipped) + "</ul>")
    if total[SENT]:
        shown = [k for k in names if m.sources[k].counts[SENT]]
        rows = "".join(
            f"<tr><th>{label}</th><td>{sum(m.sources[k].sectors[sector] for k in shown)}</td>"
            + "".join(f"<td>{m.sources[k].sectors[sector] or ''}</td>" for k in shown) + "</tr>"
            for sector, label in [*((s, s) for s in SECTORS), ("", "업권 표시 없음")])
        unread, posts = _unread(m.sources)
        rate = (f"의안을 뺀 보낸 글 {posts}건 가운데 업권 표시 없음 {unread}건({unread / posts:.0%}). "
                f"기준 {UNREAD_LIMIT:.0%}{'를 넘음' if unread / posts > UNREAD_LIMIT else ' 이하'}." if posts else "의안을 뺀 보낸 글이 없습니다.")
        body.append(f"<h2>업권별 보낸 글</h2><p>{rate}</p>"
                    '<p class="meta">한 글이 여러 업권에 들 수 있어 세로 합은 보낸 수와 다를 수 있습니다. 업권은 제목의 낱말로 읽은 것입니다.</p>'
                    '<div class="wide"><table><tr><th>업권</th><th>합계</th>' + "".join(f"<th>{escape(k)}</th>" for k in shown)
                    + f"</tr>{rows}</table></div>")
    return ('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
            f"<title>{month} 발송 장부</title><style>{_STYLE}.wide{{overflow-x:auto}}.wide td,.wide th{{white-space:nowrap}}</style></head>"
            f"<body>{''.join(body)}</body></html>\n")


def _linked(row: dict) -> str:
    title, url = escape(str(row.get("title"))), str(row.get("url") or "")
    return f'<a href="{escape(url)}" rel="noreferrer">{title}</a>' if url.startswith(("https://", "http://")) else title


def _month(value: str) -> str:
    if not _MONTH.fullmatch(value):
        raise argparse.ArgumentTypeError("YYYY-MM 형식이어야 합니다")
    return value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="발송 장부를 달마다 센다(읽기만 한다).")
    commands = parser.add_subparsers(dest="command", required=True)
    month = commands.add_parser("month", help="한 달의 보냄·넘김·받는 사람 없음 수")
    month.add_argument("month", nargs="?", type=_month, help="YYYY-MM (기본: 이번 달, KST)")
    month.add_argument("--out", type=Path, help="업권별 글 수까지 담은 HTML 한 장을 쓸 파일")
    month.add_argument("--state", default="state/seen.json", help="상태 파일(장부는 그 옆 ledger/)")
    args = parser.parse_args(argv)
    folder, chosen = ledger_dir(args.state), args.month or f"{datetime.now(KST):%Y-%m}"
    sys.stdout.write(month_text(folder, chosen))
    if args.out:
        args.out.write_text(month_html(folder, chosen), encoding="utf-8", newline="\n")
        print(f"HTML: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
