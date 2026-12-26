#!/usr/bin/env python3
"""게이트 운영: 사실 조회, 재판정, 대체 리뷰 요청, 룰셋 없는 저장소의 병합 (v4).

결정: decisions/2026-12-26-automation-v4-unattended-merge.md

판정은 하지 않는다. 판정은 `merge_gate.py`가 한다.
- `facts --pr N`: 판정에 쓸 GitHub 사실을 JSON으로 출력한다(`merge-gate`와 `ai-review` 워크플로).
- `rerun [--pr N] [--force]`: 마지막 판정 뒤에 바뀐 것이 있는 PR의 merge-gate를 다시 돌린다. N부터 열린
  PR 전부를 본다. `--force`면 N은 바뀐 것이 없어도 돌린다. 필수 리뷰어(Codex)가 못 한 head에는
  `ai-review`를 부른다(비밀값이 있는 저장소만).
- `merge`: 운영 워크플로가 main에 직접 push해 룰셋을 켤 수 없는 저장소(LAW_RADER_KR,
  finance-news-monitor)에서 GitHub 자동 병합을 대신한다. `merge-gate`와 `ci`가 현재 head에서 모두
  성공했고 해결 안 된 리뷰 스레드가 없는 PR을, 운영 실행이 없을 때 squash로 병합한다.
PR 하나에서 오류가 나도 나머지를 계속하고, 끝에 종료 코드 1로 알린다.

원본은 HQ `scripts/gate_ops.py`, 각 저장소에는 `.github/merge-gate/gate_ops.py`로 복사한다.
표준 라이브러리와 `gh`만 쓴다. PR 코드를 체크아웃하거나 실행하지 않는다.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import merge_gate as mg

POLL_SEC = 20
GATE_TRIES = 20  # 판정 하나는 보통 1분 안에 끝난다
IDLE_TRIES = 36  # 운영 실행이 끝나기를 기다리는 시간: 12분
# GitHub는 실행 하나를 첫 실행 뒤 30일 안에 50번까지만 다시 돌리게 한다 (2026-12-26 확인)
# https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs
RERUN_LIMIT, RERUN_AGE = 50, timedelta(days=30)
ACTIVE = ("in_progress", "queued", "waiting", "requested", "pending")
THREADS_QUERY = """query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    reviewThreads(first: 100) { totalCount nodes { isResolved } } } } }"""
CLOSES_RE = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+#(\d+)\b", re.IGNORECASE)


class GhError(Exception):
    pass


def gh(method: str, path: str, fields: dict[str, object]) -> object:
    cmd = ["gh", "api", "-X", method, path]
    for key, value in fields.items():
        cmd += ["-F" if isinstance(value, int) else "-f", f"{key}={value}"]
    for wait in (3, 15, 0):
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=False)
        if proc.returncode == 0:
            return json.loads(proc.stdout) if proc.stdout.strip() else None
        error = f"{proc.stderr.strip()} {proc.stdout.strip()}".strip()
        # 읽기만 다시 시도한다. 쓰기는 서버가 이미 처리했을 수 있다
        if method != "GET" or not wait or re.search(r"HTTP 4\d\d", error):
            break
        time.sleep(wait)
    raise GhError(error)


class Repo:
    def __init__(self, name: str, call=gh, sleep=time.sleep, now=lambda: datetime.now(timezone.utc)):
        self.name, self.call, self.sleep, self.now = name, call, sleep, now

    def get(self, path: str) -> object:
        return self.call("GET", f"repos/{self.name}/{path}", {})

    def send(self, method: str, path: str, **fields: object) -> object:
        return self.call(method, f"repos/{self.name}/{path}", fields)

    def pages(self, path: str) -> list[dict]:
        items: list[dict] = []
        page = 1
        while True:
            batch = self.get(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            items += batch
            if len(batch) < 100:
                return items
            page += 1

    def runs(self, workflow: str, query: str) -> list[dict]:
        return self.get(f"actions/workflows/{workflow}/runs?{query}")["workflow_runs"]

    def newest_run(self, workflow: str, event: str, sha: str) -> dict | None:
        """이 head의 마지막 실행. 같은 초에 둘이 생기기도 해서 목록 순서를 믿지 않고 시작 시각과 번호로 고른다."""
        # pull_request_target 실행의 head_sha는 PR head다 (2026-12-07 sentinel-agent#14 실행 47784466503에서 확인)
        return max(self.runs(workflow, f"event={event}&head_sha={sha}&per_page=20"),
                   key=lambda r: (started(r), r["id"]), default=None)

    def active(self, workflow: str) -> bool:
        """워크플로가 있고 켜져 있는지."""
        try:
            return self.get(f"actions/workflows/{workflow}")["state"] == "active"
        except GhError as e:
            if "404" in str(e):
                return False
            raise

    def dispatch(self, workflow: str, **inputs: object) -> None:
        self.send("POST", f"actions/workflows/{workflow}/dispatches", ref="main",
                  **{f"inputs[{k}]": str(v) for k, v in inputs.items()})  # 입력값은 문자열만 받는다

    def open_prs(self) -> list[dict]:
        """게이트가 통과시킬 수 있는 열린 PR. 초안·포크·`hold`는 뺀다. 오래된 것부터."""
        prs = [p for p in self.pages("pulls?state=open&base=main")
               if not p["draft"] and (p["head"].get("repo") or {}).get("full_name") == self.name
               and mg.HOLD_LABEL not in [x["name"] for x in p["labels"]]]
        return sorted(prs, key=lambda p: p["number"])


def started(run: dict) -> datetime:
    """마지막 시도가 시작한 시각."""
    return (mg.parse_time(run.get("run_started_at")) or mg.parse_time(run["created_at"])
            or datetime.min.replace(tzinfo=timezone.utc))


def gather(repo: Repo, pr: dict) -> dict:
    """merge_gate.py가 읽는 사실. 리뷰와 코멘트는 모든 페이지를 읽는다."""
    number, sha = pr["number"], pr["head"]["sha"]

    def login(item: dict) -> str | None:
        return (item.get("user") or {}).get("login")

    def app(comment: dict) -> str | None:
        # 앱(에이전트 세션, 봇)으로 쓴 코멘트면 앱 이름, 사람이 화면에서 쓴 것이면 None.
        # 이 정보가 없으면 사람이 쓴 것으로 보지 않는다 (소유자 `/승인` 확인용).
        if "performed_via_github_app" not in comment:
            return "모름"
        via = comment["performed_via_github_app"]
        return via["slug"] if via else None

    # 리뷰 대기 시간의 기준: 이 head에 대한 merge-gate 첫 실행 시각 (서버 시각, 커밋 날짜는 쓰지 않음)
    checks = repo.get(f"commits/{sha}/check-runs?check_name=merge-gate&filter=all&per_page=100")["check_runs"]
    return {
        "repository": repo.name,
        "pr": {
            "number": number, "draft": pr.get("draft"), "head_sha": sha, "author": login(pr),
            "head_repo": (pr["head"].get("repo") or {}).get("full_name"),
            "labels": [x["name"] for x in pr.get("labels") or []],
            "head_first_seen_at": min((c["started_at"] for c in checks if c.get("started_at")), default=None),
        },
        "reviews": [{"user": login(r), "submitted_at": r.get("submitted_at"), "body": r.get("body") or ""}
                    for r in repo.pages(f"pulls/{number}/reviews")],
        # commit_id는 새 커밋을 따라 바뀐다. 처음 단 커밋을 쓴다
        "review_comments": [{"user": login(c), "commit_id": c.get("original_commit_id"),
                             "path": c.get("path"), "line": c.get("original_line"),
                             "created_at": c.get("created_at"), "body": c.get("body") or ""}
                            for c in repo.pages(f"pulls/{number}/comments")],
        "issue_comments": [{"user": login(c), "app": app(c), "created_at": c.get("created_at"),
                            "updated_at": c.get("updated_at"), "body": c.get("body") or ""}
                           for c in repo.pages(f"issues/{number}/comments")],
    }


def stale(run: dict, facts: dict, config: dict, now: datetime) -> str:
    """마지막 판정 뒤에 판정이 달라질 수 있는 일이 있었으면 그 이유, 없으면 빈 문자열."""
    since = started(run)
    if run["conclusion"] not in ("success", "failure"):
        return f"판정이 끝나지 않음: {run['conclusion']}"
    said = [mg.parse_time(x) for x in (  # 게이트가 소유자에게 보낸 알림은 판정을 바꾸지 않는다
        *(c["updated_at"] for c in facts["issue_comments"] if mg.NOTICE_MARK not in c["body"]),
        *(r["submitted_at"] for r in facts["reviews"]))]
    if any(t and t > since for t in said):
        return "새 리뷰나 코멘트"
    if run["conclusion"] == "success":
        return ""
    seen = mg.parse_time(facts["pr"]["head_first_seen_at"])
    for hours in (mg.SILENT_HOURS, config.get("review_timeout_hours")):
        if seen and hours is not None and since < seen + timedelta(hours=hours) <= now:
            return f"{hours}시간 지남"
    # 설정이 바뀌었거나 조회 오류로 판정하지 못했을 수 있다
    return "하루 지남" if now - since >= timedelta(days=1) else ""


def wants_substitute(repo: Repo, facts: dict, config: dict, retry: bool) -> bool:
    """필수 리뷰어가 이 head를 못 봤다고 했거나 오래 답이 없고, ai-review도 아직이면 True."""
    number, sha = facts["pr"]["number"], facts["pr"]["head_sha"]
    seen = mg.parse_time(facts["pr"]["head_first_seen_at"])
    silent = seen is not None and repo.now() - seen >= timedelta(hours=mg.SILENT_HOURS)
    found = [mg.reviewer_state(facts, r, sha, mg.Verdict()) for r in config.get("required_reviewers") or []]
    states = [x[1].get("status") if x else None for x in found]
    if not any(s == "failed" or (s != "completed" and silent) for s in states):
        return False
    done = mg.marked_review(facts["issue_comments"], [mg.AI_REVIEWER], mg.AI_REVIEW_RE, sha)
    # 실패한 ai-review는 정기 점검에서만 다시 부르고, 다시 해도 같은 실패(diff가 너무 큼)는 부르지 않는다
    if done and (done[1].get("status") == "completed" or not retry or done[1].get("retry") is False):
        return False
    title = f"ai-review #{number} {sha}"
    return not any(r["display_title"] == title and r["status"] != "completed"
                   for r in repo.runs("ai-review.yml", "event=workflow_dispatch&per_page=50"))


def settled(repo: Repo, sha: str, after: int = 0) -> dict | None:
    """이 head의 마지막 merge-gate 실행. 도는 중이거나 after번째 시도까지만 끝났으면 기다린다."""
    for _ in range(GATE_TRIES):
        run = repo.newest_run("merge-gate.yml", "pull_request_target", sha)
        if run is None or (run["status"] == "completed" and run["run_attempt"] > after):
            return run
        repo.sleep(POLL_SEC)
    raise GhError("merge-gate가 제때 끝나지 않음")


def refresh(repo: Repo, pr: dict, config: dict, number: int | None, force: bool,
            reviewer_ready: bool) -> tuple[str, int]:
    """이 PR에 필요한 리뷰와 재판정을 부른다. (한 일, 다시 돌린 실행의 지금까지 시도 수. 안 돌렸으면 0)."""
    sha, named = pr["head"]["sha"], pr["number"] == number
    # 도는 중인 판정은 방금 온 코멘트를 못 읽었을 수 있다. 부른 PR은 끝나기를 기다렸다가 본다
    run = settled(repo, sha) if named else repo.newest_run("merge-gate.yml", "pull_request_target", sha)
    facts = gather(repo, pr)
    if reviewer_ready and wants_substitute(repo, facts, config, retry=number is None):
        repo.dispatch("ai-review.yml", pr=pr["number"], sha=sha)
        print(f"#{pr['number']}: ai-review 요청 ({sha[:7]})")
    if run is None:
        return "merge-gate 실행 없음", 0
    if run["status"] != "completed":
        return "판정 중", 0
    why = "지정" if named and force else stale(run, facts, config, repo.now())
    if not why:
        return f"그대로 {run['conclusion']}", 0
    if run["run_attempt"] > RERUN_LIMIT or repo.now() - mg.parse_time(run["created_at"]) >= RERUN_AGE:
        return f"새 실행 필요 ({why}): 다시 돌릴 수 있는 횟수나 기간이 지남. 라벨을 붙였다 떼면 새로 돈다", 0
    try:
        repo.send("POST", f"actions/runs/{run['id']}/rerun")
    except GhError as e:
        # Codex는 리뷰와 코멘트를 거의 동시에 남겨 이 작업이 두 번 뜬다. 다른 쪽이 방금 다시 돌렸으면
        # 그 판정은 지금부터 사실을 읽으므로 우리가 본 것을 놓치지 않는다
        if "already running" not in str(e):
            raise
    return f"merge-gate 재실행 ({why})", run["run_attempt"]


def rerun(repo: Repo, config: dict, number: int | None, force: bool, reviewer_ready: bool) -> bool:
    prs = sorted(repo.open_prs(), key=lambda p: p["number"] != number)  # 부른 PR부터
    if number is not None and number not in [p["number"] for p in prs]:
        print(f"#{number}: 열려 있지 않거나 초안·포크·hold")
    ok = True
    asked: dict[str, int] = {}
    for pr in prs:
        sha = pr["head"]["sha"]
        try:
            result, asked[sha] = refresh(repo, pr, config, number, force, reviewer_ready)
        except GhError as e:
            ok, result = False, f"실패: {e}"
        print(f"#{pr['number']} ({sha[:7]}): {result}")
    if not repo.active("gate-merge.yml"):
        return ok
    green = False
    for sha, attempt in asked.items():
        try:
            run = settled(repo, sha, attempt)
            green |= run is not None and run["conclusion"] == "success"
        except GhError as e:
            ok = False
            print(f"{sha[:7]}: {e}")
    if green:
        repo.dispatch("gate-merge.yml")
        print("gate-merge 요청")
    return ok


def operating(repo: Repo, config: dict) -> list[str]:
    """지금 돌거나 곧 시작할 운영 실행. 한 시간 넘게 시작하지 못한 실행은 멈춘 것으로 보고 뺀다."""
    if repo.now().minute in (config.get("operating_minutes") or []):
        return ["곧 시작할 시각"]
    return [f"{w} {r['id']} {status}" for w in config["operating_workflows"] for status in ACTIVE
            for r in repo.runs(w, f"status={status}&per_page=20")
            if status == "in_progress" or repo.now() - mg.parse_time(r["created_at"]) < timedelta(hours=1)]


def unready(repo: Repo, number: int, sha: str) -> str:
    """지금 병합하면 안 되는 이유. 없으면 빈 문자열."""
    pr = repo.get(f"pulls/{number}")
    if (pr["state"] != "open" or pr["draft"] or pr["head"]["sha"] != sha
            or mg.HOLD_LABEL in [x["name"] for x in pr["labels"]]):
        return "닫힘·초안·hold이거나 새 커밋이 올라옴"
    for workflow, event in (("merge-gate.yml", "pull_request_target"), ("ci.yml", "pull_request")):
        run = repo.newest_run(workflow, event, sha)
        if not run or run["status"] != "completed" or run["conclusion"] != "success":
            return f"{workflow}이 통과하지 않음"
    return "해결 안 된 리뷰 스레드가 있음" if threads_open(repo, number) else ""


def threads_open(repo: Repo, number: int) -> bool:
    """해결 안 된 리뷰 스레드가 있으면 True. 룰셋의 "대화 해결 필수"를 대신한다."""
    owner, name = repo.name.split("/")
    data = repo.call("POST", "graphql", {"query": THREADS_QUERY, "owner": owner, "name": name, "number": number})
    threads = data["data"]["repository"]["pullRequest"]["reviewThreads"]
    return threads["totalCount"] > len(threads["nodes"]) or not all(t["isResolved"] for t in threads["nodes"])


def close_issues(repo: Repo, pr: dict) -> None:
    """본문의 `Closes #N` 이슈를 닫는다. 워크플로 토큰으로 병합하면 GitHub가 닫아 주지 않는다."""
    for n in sorted({int(x) for x in CLOSES_RE.findall(pr["body"] or "")}):
        try:
            issue = repo.get(f"issues/{n}")
            if issue["state"] == "open" and "pull_request" not in issue:
                repo.send("PATCH", f"issues/{n}", state="closed", state_reason="completed")
                print(f"이슈 #{n} 닫음")
        except GhError as e:  # 병합은 이미 끝났다. 나머지 PR을 계속 처리한다
            print(f"이슈 #{n}: 닫지 못함 ({e})")


def merge_one(repo: Repo, config: dict, pr: dict) -> str:
    """병합했으면 "병합", 운영 실행이 끝나지 않으면 "대기", 아니면 병합하지 않은 이유.

    운영 실행이 main을 받은 뒤 병합이 끼어들면 그 실행의 상태 저장 push가 거부된다. 그래서 운영 실행은
    병합 바로 앞에서 본다. 기다리는 동안 hold·지적·새 커밋이 올 수 있어 PR도 매번 다시 본다.
    """
    number, sha = pr["number"], pr["head"]["sha"]
    for _ in range(IDLE_TRIES):
        why = unready(repo, number, sha)
        if why:
            return why
        busy = operating(repo, config)
        if not busy:
            repo.send("PUT", f"pulls/{number}/merge", sha=sha, merge_method="squash")
            return "병합"
        print(f"운영 실행을 기다림: {', '.join(busy)}")
        repo.sleep(POLL_SEC)
    return "대기"


def merge(repo: Repo, config: dict) -> tuple[list[int], bool]:
    """(병합한 PR, 조회·병합 오류가 없었는지)."""
    if not config.get("operating_workflows"):
        raise mg.InputError("operating_workflows가 비어 있음: 룰셋이 있는 저장소는 GitHub 자동 병합을 쓴다")
    merged: list[int] = []
    ok = True
    try:
        for pr in repo.open_prs():
            try:
                result = merge_one(repo, config, pr)
            except GhError as e:
                # 충돌(405)과 워크플로 파일 변경(403, 이 토큰으로는 병합 불가)은 대기열이 처리한다
                ok &= bool(re.search(r"HTTP 40[359]", str(e)))
                result = f"병합 못 함: {e}"
            print(f"#{pr['number']} ({pr['head']['sha'][:7]}): {result}")
            if result == "대기":
                break
            if result == "병합":
                merged.append(pr["number"])
                close_issues(repo, pr)
    finally:
        if merged:  # 워크플로 토큰으로 한 병합은 push 이벤트를 일으키지 않는다
            repo.dispatch("ci.yml")
            print("main CI 요청")
    return merged, ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("facts", "rerun", "merge"))
    ap.add_argument("--repo", required=True, help="소유자/저장소")
    ap.add_argument("--pr", type=int, help="facts: 조회할 PR, rerun: 먼저 볼 PR")
    ap.add_argument("--force", action="store_true", help="rerun: --pr은 바뀐 것이 없어도 다시 돌린다")
    args = ap.parse_args()
    repo = Repo(args.repo)
    if args.command == "facts":
        print(json.dumps(gather(repo, repo.get(f"pulls/{args.pr}")), ensure_ascii=False))
        return 0
    config = json.loads(Path(mg.CONFIG_PATH).read_text(encoding="utf-8"))
    if args.command == "merge":
        ok = merge(repo, config)[1]
    else:
        ok = rerun(repo, config, args.pr, args.force, os.environ.get("AI_REVIEW_READY") == "true")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
