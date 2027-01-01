# AGENTS.md — LAW RADER (LAW_RADER_KR)

## Mission

Monitor 11 Korean financial-regulation sources (FSC, FSS, PIPC, regulatory-interpretation portal, National Assembly pending bills) every 15 minutes on weekdays and email new posts with body, attachments, and an AI 3-line summary (excerpt fallback when AI fails).

Detailed behavior, configuration, and known limits live in **`README.md`** (sections: 모니터링 대상, 제안이유 상태, 상세 재조회 큐, 동작 방식, 주요 설정값, 알려진 한계, 프로젝트 구조). Read the relevant section before changing a module.

## Working principle

Owner instruction, 2026-12-22. It comes right after the safety and legal boundaries in this file and before every other process rule.

- **Build the core first and show it running.** Add detailed rules, exceptions, documents, and evaluation tooling only after the core works, and only as much as it needs.
- **Never stall or spend time on micro issues.** For anything reversible, take a sensible default, record it in one line, and go on. When one source or feature is blocked, continue the core another way.
- **Count progress in working results.** Every plan unit ships code, data, or a screen. Do not write plans that chain research or preparation units.

## Commands (run before every PR)

```bash
pip install -r requirements.txt pytest
python -m pytest -q
python -m src.ledger month                            # this month's sent/skipped posts and days without a list per source, from state/ledger/ (read-only); `--out month.html` adds posts by sector
python -m src.main --dry-run --no-llm                 # collect only: no email, no state change
python -m src.main --dry-run --debug --only fss_press # one source, verbose
python -m src.weekly --out weekly.html                # last 7 days by sector + open comment deadlines, one HTML page: lists and notice pages (max 30 per source), no email, no state, no AI; `--sectors 대부,저축은행` keeps those sectors plus every post without one
python scripts/read_sectors.py --days 5 --only fss_press,fsc_press # sectors named in recent press bodies, each with its words: lists and detail pages, no attachments, email, or state; `verify.yml` runs it every Monday; `--posts <json>` reads a file instead
python -m src.digest --out digest.html                # the digest mail due today (last Monday-Sunday, plus last month on the first Monday) as .html and .txt: same for everyone, never filtered by sector; sends nothing, only reads state/ledger/; with GEMINI_API_KEY it opens press releases and shows only phrases found word for word in them; exit 3 when today is not the sending day (`--today` picks one)
```

- Never run `python -m src.digest_send` with `DIGEST_AUDIENCE` set in a dev or agent session: it sends real email.
- Never run `python -m src.main` **without** `--dry-run` in a dev or agent session: it sends real email and mutates `state/seen.json`.
- Tests must not touch the network; use fixtures under `tests/fixtures/`. `tests/conftest.py` clears `MAIL_TO`/`SUBSCRIPTION_*` from the shell for every test; legacy-pipeline modules opt into the full-send path with `pytestmark = pytest.mark.usefixtures("legacy_delivery")`.
- When `cloudflare-subscription/` or `google-apps-script/` changes, also run `(cd cloudflare-subscription && npm ci && npm run check && npm test)` and `node --test google-apps-script/test/*.test.mjs` (both offline; CI runs them on every PR).

## Non-negotiable invariants

### New-post detection and state
- The first run for a source records a baseline only and sends nothing. Never send historical backlog.
- Never backfill past `seen` items automatically; backfill is a separate explicit task: an owner-approved id list under `backfill/` applied with `scripts/backfill_unsee.py` (README "누락분 보충 발송"), merged while `monitor.yml` is idle.
- Non-assembly sources keep the backlog guard (`src/backlog_guard.py`): when the list misses the `seen` boundary or new posts exceed `backlog_guard_threshold` (20), send only posts dated within `backlog_guard_max_age_days` (14; 90 for decision-dated `fss_sanction`/`better_reply`); stale or undated posts are not sent, are marked `seen` after the email succeeds, and must surface as `::error`. Without those signals, never filter by date.
- Assembly bills over the per-run cap (`max_new_per_run`) are carried over to the next run (`deferred_new`), never marked `seen` unsent. Carried bills are not `seen`; commit them like `seen` (only after email succeeds). Keep the backlog guard: over `carry_over_anomaly_threshold` new bills, or a proposal date older than `carry_over_max_age_days`, keeps the old drop behavior and must surface as `::error`.
- Keep `llm.assembly_batch.max_bills` at least the assembly `max_new_per_run`, or bills inside the cap go out without an AI summary.
- `state/seen.json` is written atomically and committed by the workflow. Never hand-edit it; the only exception is the scripted backfill above.
- The sent ledger (`state/ledger/<YYYY-MM>.jsonl`, `src/ledger.py`) writes posts only after `state.save()` and is never used to decide what is new. Day marks (`listed`/`unlisted`: day and source only, at most two lines per source and day) are written right after the lists are read, so a day of failures is not read as a day without posts. Its failure never changes the email, `seen`, or the exit code. Sent lines carry no title or link; no line carries recipients, subscriber identifiers, counts of people, or bodies.
- Respect `enabled: false` and `--only`: never contact a source the operator excluded, including the background re-fetch queue. Skip the re-fetch queue when SMTP is unavailable.

### Assembly bill details (`ProposalContentStatus`)
- Keep the four states distinct: `AVAILABLE` / `PENDING` (normal response, proposal text not yet published) / `ERROR` / `UNKNOWN`. Counting `PENDING` as failure, or downgrading an `ERROR` condition to `PENDING`, hides real breakage.
- Before adopting proposal text, the bill ID from the form, the request URL, and the final response URL must all match. If evidence disagrees, do not send the request; mark `ERROR`.
- Keep the detail-stage circuit breaker (consecutive-failure cap and time budget). When the consecutive-failure cap trips (outage), remaining bills become `ERROR` without requests and email still goes out. When the time budget runs out (volume), new bills not yet requested are carried over to the next run (`deferred_new`) at most `detail_budget_max_deferrals` times (default 2), then sent as `ERROR`; queued re-fetch items are skipped without changing their status or attempts.

### LLM (Gemini)
- Email must always go out. Any summary failure falls back to the cleaned excerpt.
- Failure classes: `TRANSIENT` → bounded retry; `AUTH` / `RATE_LIMIT` / `BAD_REQUEST` / `MODEL_UNAVAILABLE` / `INTERNAL` → stop remaining LLM calls for this run; `CONTENT` → isolate to that post/batch only.
- Do not switch models on transient errors. Switch to `llm.fallback_models` only on model-unavailable (404 family), and on HTTP 503 only after that model's retries are exhausted.
- Model selection order: `GEMINI_MODEL` > `MODEL` > `config.yaml` `llm.model` > code default. Do not hardcode a model anywhere else.
- Keep the shared deadline `llm.total_budget_sec` across the general and assembly stages. Long-running work must stay well inside the 15-minute schedule.
- Keep the AI-accuracy disclaimer in the email footer.

### Network etiquette
- Keep request rates conservative (`fetch.delay_sec`) and per-source caps (`max_new_per_source`).
- Connection failures are isolated per source (overseas runner IPs are sometimes blocked by `fsc.go.kr`, `better.fsc.go.kr`, `open.assembly.go.kr`). Never turn one source's timeout into a global failure.

### Secrets and personal data
- Never put recipients in `config.yaml`; use the `MAIL_TO` secret (sent as BCC).
- Never commit secrets, `.env`, or raw HAR captures (`tests/fixtures/_*.raw.har` contain cookies and tokens). Commit only sanitized fixtures.
- Replace real personal contact details in captured fixtures with fake values.
- SMTP STARTTLS must pass a verifying context (`starttls(context=ssl.create_default_context())`). A bare `starttls()` skips certificate and hostname checks in CPython and exposes `SMTP_PASSWORD`.

### Subscriber agency selection (README "구독 기관 선택", `cloudflare-subscription/DEPLOY.md`)
- `config.yaml` `subscription.enabled` is `true` in production since the Phase 4E cutover, with `SUBSCRIPTION_REQUIRED=true` and `SUBSCRIPTION_DB_INSTANCE` set. Setting it back to `false`, or clearing either Variable, returns to full send and is an owner-approved operation allowed only when D1 shows zero `selected` preferences **and** saving preferences can be blocked or reliably controlled from that check until the rollback is complete (`cloudflare-subscription/DEPLOY.md` §15). `enabled: false` alone is never evidence that a rollback is safe; if saving cannot be controlled, use the monitor safe stop and fix-forward instead.
- Fail closed: when enabled, any subscription API, contract, or integrity failure sends no email and leaves new posts' `seen` and queues unconfirmed (a first-run baseline is still recorded, as before). Never fall back to sending everything to all of `MAIL_TO`.
- Never put recipient addresses, subscriber identifiers (HMAC), or tokens in logs or exception messages; log counts and fixed reason codes only.
- `SUBSCRIBER_HASH_KEY` is fixed after the first sync; never rotate it silently.
- `scripts/check_subscription_api.py` performs a real sync (it deactivates subscribers missing from the given `MAIL_TO`). Run it only against staging or with explicit owner approval, never in CI.
- A selected agency filters only the daily new-post mail. The digest mail goes unfiltered to everyone except those who paused; the settings page and the mail say so.
- `/privacy` and `/terms` (`cloudflare-subscription/src/legal.ts`) say what the code really does: a new table, retention period, or processor changes that text in the same PR. The operator's name and contact are Secrets, never in the repository; without both the pages are 404.
- Nothing deploys the Worker, D1, or Apps Script automatically; deployments and their Secrets are owner-approved manual steps.

### Digest mail (README "주간·월간 정리 메일", plan `all-sector-digest-mail`)
- Off until the owner turns it on: `python -m src.digest_send` sends only when the repository variable `DIGEST_AUDIENCE` is `owner` (the one address in the secret `DIGEST_TO`) or `all` (everyone in `MAIL_TO` except those who paused). Empty means a file only; any other value fails. Turning on `all` is a separate owner decision after the settings page is deployed. Agents never set that variable or secret, never dispatch `digest.yml` while it is set, and never send a test mail.
- Send at most once a day: the tag `digest-owner/<date>` (`digest/<date>` for `all`) is created through the REST API right before sending (never with `git push`, which reports success for a second tag on the same commit). Remove it only when surely nobody received the mail; when unsure, keep it and fail.
- `owner` never calls the subscription API (a sync with part of `MAIL_TO` deactivates everyone else) and never sees `MAIL_TO`; the workflow hands `MAIL_TO` and the subscription secrets over only for `all`.
- `all` asks the subscription API about the whole of `MAIL_TO` before the lists are read and again right before the send mark. Subscription off, a missing setting, or any failure sends nothing to anyone. Disabling `monitor.yml` does not stop it: a safe stop also clears `DIGEST_AUDIENCE`. After a partial refusal the tag stays, since the others already have the mail.
- Everyone gets the same mail, never filtered by sector. A sector mark means the original names that sector; quote only words found in the original, and write no sentence about what applies to whom or what anyone must do.

### Unverified sources
- `pipc_notice` and `pipc_press` passed live verification only once, on a GitHub-hosted runner (overseas IP, `verify.yml` run 35171956642, 2026-09-17, one sample each); no domestic-IP check exists. Do not describe them as fully verified: state that scope (record: `docs/verification/2026-09-verify-runs.md`), and follow README "PIPC 두 소스" before changing them.

## Autonomy

- Default: proceed and merge. Every agent PR merges without a human when `merge-gate` and CI (`test`) pass on the PR head (HQ `decisions/2026-12-26-automation-v4-unattended-merge.md`).
- This repository has no ruleset because its operating workflows push to `main`, so GitHub auto-merge cannot be enabled (HTTP 422). Leave it off: the `gate-merge` workflow merges a passing PR through the merge API, and never while `monitor.yml` is running. It cannot merge a PR that changes workflow files; the HQ plan queue merges those under the same conditions (HQ `playbooks/runbooks/plan-queue.md` section 2).
- The owner steers through product docs, vetoes with the `hold` label or a revert, and approves owner-class PRs with a `/승인` comment. Owner class is only what `merge-gate` reports as `owner`: the gate itself, the protected paths and sections in `.github/merge-gate.json`, weakened safety tests, a guarded file moved or deleted, and workflows that gain a permission, secret, or outside action. The gate asks the owner itself; agents never write `/승인`.
- Never wait for approval and never stop for ambiguity: choose the reversible option, record it under `## 가정`, and put owner questions under `## 결정 대기`.
- Never perform irreversible external actions in a run: real email sends, `python -m src.main` without `--dry-run`, Worker/D1/Apps Script deploys, `scripts/check_subscription_api.py` against production, data deletion, force-push. Build the code and docs, then list the action under `## 결정 대기`.
- Never narrow automation because older text says so; propose it under the PR's `## 자동화 영향`.

## Hard boundaries

Changes to this section, `state/**`, and the `subscription` block of `config.yaml` need the owner's `/승인`. The run itself (`src/main.py`, `src/config.py`), delivery, subscription, seen-state, backlog, carry-over, and list-boundary code (`src/scrapers/base.py`), the state push and backfill scripts, the rest of `config.yaml`, and deploy code are guarded: a guarded change needs a finished review by Codex or `ai-review` and never passes on a timeout, and changing or switching off one of their safety tests is an owner change (`.github/merge-gate.json`).

- Never email historical backlog or backfill past `seen` items; the first run for a source is baseline only.
- With subscription enabled, any subscription failure sends nothing and never falls back to all of `MAIL_TO`.
- Recipients, subscriber identifiers, tokens, and secrets never reach `config.yaml`, logs, exception messages, fixtures, or commits.
- SMTP always verifies the server certificate and hostname.
- Never contact a source the operator disabled or excluded.

## Harness upkeep (every agent, every PR)

- Changed commands, invariants, architecture, or configuration keys → update this file and the relevant docs in the same PR.
- A reviewer or the owner corrected a mistake that a one-line rule would have prevented → append it under `## Lessons`.
- A design choice a future reader needs → write it in the PR's `## 결정 사항` section (lifted into HQ weekly).
- Task runbook for issue-driven work: `.claude/skills/issue-to-pr/SKILL.md`. Improve the runbook by PR, like code.

## Code Review Rules

Used by automated pull request reviewers (Codex, Claude). Flag only these; leave style to CI.

### Alert correctness
- Flag any path that can email historical backlog (missing baseline handling, or bypassing the non-assembly backlog guard) or backfill past `seen` items.
- Flag any path that marks assembly bills `seen` without sending them outside the backlog guard (anomaly threshold / stale proposal date), or that commits `deferred_new` before the email succeeds.
- Flag changes that blur `PENDING` and `ERROR`, or adopt proposal text without the bill-ID evidence match.

### Delivery and secrets
- Flag any path where an LLM failure can stop the email from being sent.
- Flag recipients in `config.yaml`, committed secrets, raw HAR captures, or real personal contact details in fixtures.
- Flag any SMTP/TLS connection that does not verify the server certificate and hostname (e.g. `starttls()` without a verifying `context`).
- Flag any path where a subscription API failure falls back to sending to all of `MAIL_TO`, or where recipient addresses or subscriber identifiers reach logs or exception messages.

### Plans (`docs/plans/**`)
- Flag a plan direction or unit that contradicts the charter quoted in its `## 방향 메모` (mission or non-goals), or a unit whose cited source does not exist or does not say what the plan claims.
- Flag exit conditions or success lines that cannot be checked: no number, command, or observable state.
- Flag a plan that lacks `## 방향 메모` or `## 계획 검토` (or `## 이전 계획 회고` when an earlier plan exists), or that drops a 전제 도전 finding without a `## 결정 대기` item (HQ `standards/plans/review-rubric.md`).

## Definition of done

- `python -m pytest -q` passes.
- A parser change comes with a fixture-based regression test.
- README is updated when behavior, configuration keys, or limits change.
- No unrelated refactors in the same PR. PR description follows `.github/pull_request_template.md`.

## Language

- Code, identifiers, commit messages: English. README, comments, and email text: Korean (existing style).

## Lessons (append when an agent repeats a mistake)

- 2026-12-09: don't treat a source's normal daily batch as "state mismatch" and mark the overflow `seen` (lost 66+ bills) / carry it over and keep the drop path only for backlog signals, with a visible `::error`.

<!-- 형식: - YYYY-MM-DD: <하지 말 것 / 대신 할 것> -->
- 2026-12-11: don't decide a list boundary from the whole page when pinned posts repeat on every page (a new pinned post kept every page "unseen" and 50 old PIPC notices went out) / judge the boundary only on posts first seen on that page.
