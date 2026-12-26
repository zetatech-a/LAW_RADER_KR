---
name: verify
description: Run LAW RADER for real, offline, and read the resulting email. Use before opening a PR that changes scrapers, excerpts, or the email body, and whenever a PR needs its `실행 확인` line.
---

# Run it for real

These commands send no email, call no Gemini, contact no site, and leave `state/` alone. If imports fail, run `pip install -r requirements.txt pytest` first.

## Saved page -> parsed fields -> email preview

Reaches: FSS detail parsing, excerpts, `src/notifier.py` HTML and text email.

```bash
D=$(mktemp -d)
python scripts/preview_fss_rule.py --source fss_rule_amendment \
  --html-file tests/fixtures/fss_rule/live/lrgSlno_4405.html --out-dir "$D"; echo "exit=$?"
python scripts/preview_fss_rule.py --source fss_admin_guidance \
  --html-file tests/fixtures/fss_admin_guidance/live/seqno_280.html --out-dir "$D"; echo "exit=$?"
head -40 "$D"/*.txt
git status --short state/   # must print nothing
```

Good: both runs end with `결과: 4개 항목 모두 추출` and `exit=0`, and the text files read like the email a subscriber gets.

## A week of posts by sector

Reaches: `src/sectors.py`, `src/deadlines.py`, the 7-day window, `src/weekly.py` HTML. Reads a saved, made-up list and made-up notice pages instead of the sites.

```bash
D=$(mktemp -d)
python -m src.weekly --posts tests/fixtures/synthetic/weekly_posts.json --today 2026-12-24 --out "$D/weekly.html"; echo "exit=$?"
grep -o '<h2>[^<]*' "$D/weekly.html"
```

Good: `목록을 받은 소스 10/11곳`, `exit=0`, `의견 제출 마감 4건` first (nearest `2026-12-27`, one `날짜 확인 필요` row at the end), then `대부 1건` and the other sectors, `업권을 읽지 못한 글 1건`, and the 90-day decision section. Without `--posts` it reads the real sites: leave that to a workflow.

## Checks on both

- **See it fail once.** Point `--source fss_rule_amendment` at the `seqno_280.html` file: the exit code is no longer 0, because the four sections do not match.
- Email layout changes: open the `.html` file in the browser tool and look at it.
- Other sources (FSC, better.fsc, PIPC, Assembly) have no offline preview yet. Use their fixture tests, say so in the PR, and add a preview here when a unit builds one.
- Never run `python -m src.main` without `--dry-run`. Live checks belong to the `verify.yml` workflow.

Add a command here when a unit adds something a person can run or see.
