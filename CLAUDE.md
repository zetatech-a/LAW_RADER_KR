@AGENTS.md

## Claude Code only

- Scheduled, queue, and label runs never enter plan mode or wait for approval: follow `.claude/skills/issue-to-pr/SKILL.md` to the PR. This repository has no ruleset, so auto-merge stays off and the `gate-merge` workflow merges the PR once the gate passes (`AGENTS.md` `Autonomy`).
- Live source verification needs domestic network access; in cloud sessions rely on fixtures and the `verify.yml` workflow instead of hitting sites directly.
