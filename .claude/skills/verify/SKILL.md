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

Good: both runs end with `결과: 4개 항목 모두 추출` and `exit=0`, each post has an `업권(제목 기준): …` line under its title when the title names a sector, and the text files read like the email a subscriber gets.

## A week of posts by sector

Reaches: `src/sectors.py`, `src/deadlines.py`, the 7-day window, `src/weekly.py` HTML. Reads a saved, made-up list and made-up notice pages instead of the sites.

```bash
D=$(mktemp -d)
python -m src.weekly --posts tests/fixtures/synthetic/weekly_posts.json --today 2026-12-24 --out "$D/weekly.html"; echo "exit=$?"
grep -o '<h2>[^<]*' "$D/weekly.html"
```

Good: `목록을 받은 소스 10/11곳`, `exit=0`, `의견 제출 마감 4건` first (nearest `2026-12-27`, one `날짜 확인 필요` row at the end), then `대부 1건` and the other sectors, `업권을 읽지 못한 글 1건`, and the 90-day decision section. Add `--sectors 대부,저축은행`: the page says `다른 업권의 글 10건은 뺐고`, keeps `대부 1건`, `저축은행 1건`, and `업권을 읽지 못한 글 1건`, and drops the other sectors. Without `--posts` it reads the real sites: leave that to a workflow.

## Sectors named in the body

Reaches: `read` in `src/sectors.py` and `scripts/read_sectors.py`. Opens made-up detail pages with the operating parser. The mail does not use it yet.

```bash
python scripts/read_sectors.py --posts tests/fixtures/synthetic/sector_bodies.json --only fsc_press --today 2026-12-30; echo "exit=$?"
```

Good: `저축은행` and `여신전문` with the sentence they stand in, nothing for the post that names a sector only among attendees and attachments, `제목·소스에서 읽음 1, 본문에서만 읽음 1, 읽지 못함 1`, and `exit=0`. Without `--posts` it reads the real sites: read the Monday log of `verify.yml` instead.

## The digest mail of last week and last month

Reaches: `src/digest.py` (sending day, which week a post belongs to), `src/digest_kinds.py`, `src/digest_mail.py`. Run it without `GEMINI_API_KEY`; the phrases of `src/phrases.py` are covered by `tests/test_phrases.py`. Sends nothing; an empty ledger folder stands in for `state/ledger/`.

```bash
D=$(mktemp -d)
python -m src.digest week --posts tests/fixtures/synthetic/weekly_posts.json --ledger "$D" --today 2026-12-28 --out "$D/week.html"; echo "exit=$?"
cat "$D/week.txt"
python -m src.digest --posts tests/fixtures/synthetic/weekly_posts.json --ledger "$D" --today 2027-01-04 --out "$D/month.html"; echo "exit=$?"
grep -E "^(■|◆)" "$D/month.txt"
python -m src.digest week --today 2026-12-29 --out "$D/no.html"; echo "exit=$?"   # not a sending day
```

Good: `지난주 정리 12. 21.~27. | 새 글 5건`, `exit=0`; the text has two dates ahead, `규정·방안 2건`, every post under its sector, `업권 이름이 없는 글`, and no sentence about what a sector must do; the first Monday gives `12월 정리와 지난주 정리` with the groups `시행·확정`, `의견을 받는 규정`, `방안·가이드라인` before `◆ 지난주 정리` and one date table; the last run prints the sending day and `exit=3`. Open `week.html` in a browser: it has no `<style>`, so it looks the same in a mail program.

## Law names on a card

Reaches: `src/lawlinks.py` and the mail card. Builds addresses only; it never opens law.go.kr.

```bash
python - <<'EOF'
from src.models import Post
from src.notifier import build_text
print(build_text({"금융위 · 보도자료": [Post("fsc_press", "금융위 · 보도자료", "1", "은행법 시행세칙 없는 이름 점검",
    "https://example.org/1", "2026-12-24", "「은행법」 제34조의2와 저축은행법인, 은행업감독규정 제3조를 고친다.")]}))
EOF
```

Good: under `제목·본문에 나온 법령:` stand `은행법 제34조의2` and `은행업감독규정 제3조`, each with a `https://www.law.go.kr/` address, and nothing for `저축은행법인`. To add a name, open its address first and check that the page title is that name.

## The sent ledger

Reaches: `src/ledger.py` files and the monthly count. Uses made-up posts in a temporary folder.

```bash
D=$(mktemp -d)
python - "$D" <<'EOF'
import sys
from datetime import datetime, timezone
from pathlib import Path
from src import ledger
from src.models import Post
def post(i): return Post("fss_press", "보도자료", f"P{i}", f"저축은행 점검 {i}", f"https://example.com/{i}", "2026-12-10")
day = datetime(2026, 12, 11, tzinfo=timezone.utc)
folder = ledger.ledger_dir(Path(sys.argv[1]) / "seen.json")
ledger.append(folder, [post(1), post(2)], [(post(3), ledger.REASON_CAP), (post(4), ledger.REASON_CAP)], now=day)
ledger.append(folder, [post(3)], [], now=day)   # sent later by a backfill
ledger.mark_lists(folder, ["fss_press"], ["fsc_press"], now=day)
EOF
python -m src.ledger month 2026-12 --state "$D/seen.json" --out "$D/month.html"
python -m src.ledger month --out "$D/real.html"   # the ledger of this checkout
head -1 "$D/ledger/2026-12.jsonl"
```

Good: `보냄 3 · 넘김 2`, `나중에 보충 발송됨 1`, `보충 발송 안 됨 1`, `fsc_press: 목록을 받지 못함`, the two skipped posts with title and link, and the first line of the file has no title or link. Open the HTML files in a browser: posts by sector and source, and the share without a sector.

## Checks on all

- **See it fail once.** Point `--source fss_rule_amendment` at the `seqno_280.html` file: the exit code is no longer 0, because the four sections do not match.
- Email layout changes: open the `.html` file in the browser tool and look at it.
- Other sources (FSC, better.fsc, PIPC, Assembly) have no offline preview yet. Use their fixture tests, say so in the PR, and add a preview here when a unit builds one.
- Never run `python -m src.main` without `--dry-run`. Live checks belong to the `verify.yml` workflow.

Add a command here when a unit adds something a person can run or see.
