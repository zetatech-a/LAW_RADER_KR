#!/usr/bin/env python3
"""최근 글의 본문에서 업권을 읽어 본다. 글마다 제목에서 읽은 것과 본문에서 더 읽은 것, 그 문구를 보인다.

    python scripts/read_sectors.py --days 5 --only fss_press,fsc_press
    python scripts/read_sectors.py --posts tests/fixtures/synthetic/sector_bodies.json --today 2026-12-30

메일을 보내지 않고 state 를 읽거나 쓰지 않는다. 첨부는 받지 않고, 요청 간격은 config.yaml 의
fetch.delay_sec 를 쓴다. 문구의 (자리/횟수)는 읽는 기준(src/sectors.py HEAD_CHARS, MIN_TIMES)을 고칠 때 본다.
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import load_config  # noqa: E402
from src.models import Post  # noqa: E402
from src.phrases import key, read_bodies  # noqa: E402
from src.sectors import BODY, read  # noqa: E402
from src.weekly import collect, list_builder  # noqa: E402


def line(post: Post) -> str:
    found = read(post)
    said = ", ".join(r.sector for r in found if r.basis != BODY) or "없음"
    more = [f'    본문: {r.sector} ({r.at}자/{r.times}번) "{r.quote}"' for r in found if r.basis == BODY]
    return "\n".join([f"[{post.source_key}] {post.date} {post.title}",
                      f"    제목·소스: {said}" + ("" if post.body else " · 본문을 읽지 못함"), *more])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="최근 글의 업권을 제목과 본문에서 읽어 본다(메일·state 변경 없음)")
    parser.add_argument("--days", type=int, default=5, help="오늘부터 거슬러 볼 날 수")
    parser.add_argument("--only", default="fss_press,fsc_press", help="소스 key(쉼표로 구분)")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--posts", type=Path, help="네트워크 대신 읽을 JSON(src/weekly.py 와 같은 모양, detail 이 상세 HTML)")
    parser.add_argument("--today", type=date.fromisoformat, help="기준일(기본: 오늘, KST)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    cfg = load_config(args.config)
    today = args.today or datetime.now(timezone(timedelta(hours=9))).date()
    wanted = {k.strip() for k in args.only.split(",") if k.strip()}
    if unknown := wanted - {s.key for s in cfg.sources if s.enabled}:
        parser.error(f"모르거나 꺼진 소스: {', '.join(sorted(unknown))}")
    sources = [s for s in cfg.sources if s.key in wanted]
    build = list_builder(cfg, args.posts)
    weeks = collect(sources, build, today=today, limit=cfg.fetch.list_limit, max_pages=cfg.fetch.max_pages,
                    since=lambda _: today - timedelta(days=args.days))
    posts = [p for w in weeks for p in w.posts]
    bodies = read_bodies(posts, {s.key: s for s in sources}, build)
    for post in posts:
        post.body = bodies.get(key(post), "")
        print(line(post))
    for week in weeks:
        if week.problem:
            print(f"확인 필요: {week.key} {week.problem}")
    found = [read(p) for p in posts]
    by_title = sum(any(r.basis != BODY for r in f) for f in found)
    print(f"글 {len(posts)}건 (본문을 읽음 {len(bodies)}건): 제목·소스에서 읽음 {by_title}, "
          f"본문에서만 읽음 {sum(bool(f) for f in found) - by_title}, 읽지 못함 {sum(not f for f in found)}")
    return 0 if posts and len(bodies) * 2 >= len(posts) else 1


if __name__ == "__main__":
    raise SystemExit(main())
