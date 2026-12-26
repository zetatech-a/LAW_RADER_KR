#!/usr/bin/env python3
"""에이전트 PR 게이트 병합 판정기 (v4: 무인 병합).

결정: decisions/2026-12-26-automation-v4-unattended-merge.md (v3의 게이트 조건을 대체).

기본은 병합이다. 파일 이름이 아니라 변경의 종류로 세 등급을 나눈다.
- 일반: 리뷰 하나. 필수 리뷰어(Codex)가 못 하면 대체 리뷰(`ai-review` 워크플로), 그것도 없으면
  다른 세션이 쓴 대리 리뷰 기록, 아무것도 없으면 `review_timeout_hours` 뒤 리뷰 없이 통과한다.
- 감시: `guarded_paths`, 줄을 더하기만 한 안전 테스트(`safety_tests`), 권한이 늘지 않는 워크플로.
  작성 세션과 다른 계정이 남긴 리뷰(Codex 또는 `ai-review`)가 현재 head에서 끝나야 한다.
  시간이 지나거나 대리 기록이 있어도 통과하지 않는다. `review_timeout_hours`가 지나도 리뷰가 없으면
  소유자에게 알릴 일로 표시한다.
- 소유자: 게이트 자신, `protected_paths`, `protected_sections`, 제안이 아닌 결정 기록(`confirmed_records`),
  안전 테스트의 있던 문장을 지우거나 고친 변경과 테스트를 끄는 변경, 감시 파일을 없애거나 옮긴 변경,
  권한·비밀값·바깥 코드가 늘어나는 워크플로. 소유자가 GitHub 화면에서 직접 쓴 `/승인` 코멘트가 있으면
  통과한다(병합은 서버가 한다).
- 리뷰가 현재 head에 미해결 지적을 남기면 등급과 무관하게 고칠 때까지 막는다. 다른 리뷰어가 깨끗하다고
  해도 막는다.
- `hold` 라벨은 소유자의 거부권이다. 승인보다 앞선다.
`decision`은 다음에 움직일 쪽이다: merge(서버), wait(작성 세션이나 리뷰어), owner(소유자만 풀 수 있음).
PR 본문 표지(plan-unit 등)와 계획의 파일 목록은 진척 기록용이며 병합을 막지 않는다.

원본은 HQ `scripts/merge_gate.py`, 제품 저장소에는 `.github/merge-gate/merge_gate.py`로 복사해
`merge-gate` 워크플로(룰셋 필수 검사)가 실행한다.

표준 라이브러리만 쓴다. 네트워크에 접근하지 않는다. PR 쪽 코드를 실행하지 않는다
(git으로 diff와 파일 내용만 읽는다). 설정은 PR 쪽이 아니라 기준 브랜치(base)에서 읽는다.
GitHub 사실(PR·라벨·리뷰·코멘트·head 최초 판정 시각)은 `gate_ops.py facts`가 조회해 --facts JSON으로 넘긴다.
CI 통과와 리뷰 스레드 해결은 저장소 룰셋이, 룰셋이 없는 저장소에서는 `gate-merge`가 확인한다.

종료 코드: 0 = 통과(자동 병합), 1 = 차단, 2 = 입력·실행 오류. 표준 출력: 판정 JSON.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import re
import subprocess
import sys
import tokenize
from collections import Counter
from datetime import datetime, timezone

CONFIG_PATH = ".github/merge-gate.json"
WORKFLOW_DIR = ".github/workflows"
# 설정으로 뺄 수 없는 소유자 몫: 게이트와 필수 검사 자체 (게이트가 스스로를 고치지 못하게)
# merge-gate-rerun은 판정하지 않고 재실행만 하므로 여기 없다. 다른 워크플로처럼 늘어난 권한만 본다.
GATE_FILES = [
    CONFIG_PATH, ".github/merge-gate/**",
    *(f"{WORKFLOW_DIR}/{name}.y*ml" for name in ("merge-gate", "gate-merge", "ai-review", "ci")),
]
# `.github/` 아래지만 실행되지 않는 서식
TEMPLATE_FILES = [".github/pull_request_template.md", ".github/ISSUE_TEMPLATE/**"]
REQUIRED_CHECKS = ("merge-gate", "test")
HOLD_LABEL = "hold"
# 첫 줄에 이 말만 있어야 승인이다. "/승인 보류" 같은 문장을 승인으로 읽지 않는다.
APPROVE_RE = re.compile(r"[\s*_`>]*/(?:승인|approve)(?:합니다|함|d)?[\s.!*_`]*")
APPROVE_LIKE_RE = re.compile(r"[\s*_`>]*/(?:승인|approve)")
# 필수 리뷰어가 답이 없을 때 대리 리뷰 기록을 인정하기 시작하는 시간. 살아 있으면 보통 10분 안에 답한다.
SILENT_HOURS = 1
CODEX_STATE_RE = re.compile(r"codex-review-state:v1\s+(\{.*?\})\s*-->", re.DOTALL)
# 대체 리뷰와 소유자 알림은 워크플로 토큰으로, 대리 리뷰는 에이전트 세션(작성자 계정)으로 남긴다.
AI_REVIEWER = "github-actions[bot]"
AI_REVIEW_RE = re.compile(r"<!--\s*ai-review:v1\s+(\{.*?\})\s*-->", re.DOTALL)
STAND_IN_RE = re.compile(r"<!--\s*stand-in-review:v1\s+(\{.*?\})\s*-->", re.DOTALL)
NOTICE_MARK = "<!-- owner-needed:v1 "
# 결정 기록은 상태가 제안일 때만 소유자 몫이 아니다. "제안 (소유자 병합으로 확정)"은 병합이 곧 확정이라 제안으로
# 보지 않는다. 서식의 "제안 | 확정 | …"은 제안이다.
PROPOSED_RE = re.compile(r"^\s*-?\s*상태\s*:\s*제안(?![^|\n]*확정)", re.MULTILINE)
# 더하기만 해도 테스트를 끄거나 모으지 않게 하는 줄
TEST_OFF_RE = re.compile(
    r"mark\.(?:skip|xfail)|pytest\.(?:skip|xfail|importorskip)|unittest\.skip|\bskipTest\b|\bSkipTest\b"
    r"|import\b.*\b(?:skip|xfail|importorskip)\b|\b(?:__test__|collect_ignore\w*|load_tests|pytest_plugins)\b"
    r"|\bpytest_(?:ignore_collect|collection_modifyitems|collect_\w+|pycollect_\w+|runtest_\w+)\b")
# pytest가 설정을 읽는 파일. safety_tests가 있는 저장소에서는 여기의 pytest 절도 안전 테스트처럼 본다.
PYTEST_FILES = ("pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "pyproject.toml",
                "setup.cfg", "tox.ini")
CODEX_BLOCKING_RE = re.compile(r"!\[P[01] Badge\]")
# 비밀값과 함께 밖의 코드나 글을 받을 일이 없는 트리거. 나머지(pull_request_target, issue_comment,
# workflow_run 등)를 새로 쓰면 소유자 몫.
SAFE_TRIGGERS = {"schedule", "workflow_dispatch", "push", "pull_request"}
WRITE_RE = re.compile(r"([\w-]+)[\"']?\s*:\s*[\"']?write(?:-all)?\b")
SECRET_RE = re.compile(r"\bsecrets\s*\.\s*([A-Za-z_]\w*)", re.IGNORECASE)
ALL_SECRETS_RE = re.compile(r"\bsecrets\b(?!\s*\.\s*[A-Za-z_])", re.IGNORECASE)
USES_RE = re.compile(r"\buses[\"']?\s*:\s*[\"']?([^\s\"']+)")
IMAGE_RE = re.compile(r"\b(container|services)[\"']?\s*:")
# 별칭(`*w`)과 태그(`!!str`)를 쓰면 글만 보고는 무엇이 늘었는지 알 수 없다
ALIAS_RE = re.compile(r"(?::|-)\s+([*&!]!?[A-Za-z_][\w-]*)")
# 필수 검사와 같은 job 이름. 한 줄로 쓴 job(`{test: …}`)과 식으로 만든 이름도 같게 될 수 있다.
_CHECKS = "|".join(REQUIRED_CHECKS)
CHECK_NAME_RE = re.compile(rf"^\s+(?:name\s*:\s*)?[\"']?({_CHECKS})[\"']?\s*:?\s*$"
                           rf"|[{{,]\s*[\"']?({_CHECKS})[\"']?\s*:|^\s+name\s*:\s*[\"']?(\$\{{\{{)", re.MULTILINE)


class InputError(Exception):
    """판정에 필요한 입력이 없거나 형식이 틀림."""


def git(repo_dir: str, *args: str) -> str:
    proc = subprocess.run(["git", "-C", repo_dir, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=False)
    if proc.returncode != 0:
        raise InputError(f"git {' '.join(args)} 실패: {proc.stderr.strip()}")
    return proc.stdout


def git_show(repo_dir: str, ref: str, path: str) -> str | None:
    proc = subprocess.run(["git", "-C", repo_dir, "show", f"{ref}:{path}"], capture_output=True,
                          text=True, encoding="utf-8", errors="replace", check=False)
    return proc.stdout if proc.returncode == 0 else None


def changed_files(repo_dir: str, old: str, new: str) -> list[str]:
    # -z: 특수 문자·비ASCII 경로를 따옴표로 감싸지 않은 원래 경로로 받는다.
    # --no-renames: 보호 경로 밖으로 옮긴 파일도 원래 경로(삭제)로 잡힌다.
    return [p for p in git(repo_dir, "diff", "--name-only", "--no-renames", "-z",
                           old, new).split("\0") if p]


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """`**`는 `/`를 포함한 모든 문자, `*`·`?`는 `/`를 넘지 않는다. 디렉터리 `x/**`는 x 아래 전부."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def matches_any(path: str, patterns: list[str]) -> bool:
    return any(glob_to_regex(p).match(path) for p in patterns)


def markdown_section(text: str, title: str) -> str | None:
    """`## title`(또는 `# title`)부터 같은 수준 이상의 다음 제목 전까지. 같은 제목이 또 있으면 모두 잇는다.

    없으면 None. 코드 블록 안의 `#` 줄은 제목으로 보지 않는다.
    """
    out: list[str] = []
    level = 0  # 0이면 찾는 절 밖
    fence = ""
    for line in text.splitlines():
        mark = re.match(r"^\s*(`{3,}|~{3,})", line)
        if mark and (not fence or line.strip().startswith(fence)):
            fence = "" if fence else mark.group(1)
        m = None if fence or mark else re.match(r"^(#{1,2})\s+(.*?)\s*#*\s*$", line)
        if m and m.group(2) == title and not level:
            level = len(m.group(1))
        elif m and level and len(m.group(1)) <= level:
            level = len(m.group(1)) if m.group(2) == title else 0
        if level:
            out.append(line)
    return "\n".join(out) if out else None


def yaml_blocks(text: str, key: str) -> list[str]:
    """최상위 키 `key:`부터 다음 최상위 키 전까지를 나올 때마다 하나씩. 끝의 빈 줄·주석은 뺀다."""
    own = re.compile(rf"^(?:\?\s*)?([\"']?){re.escape(key)}\1\s*(?::|$)")
    blocks: list[list[str]] = []
    inside = False
    for line in text.splitlines():
        if re.match(r"^[^\s#-]", line):
            inside = own.match(line) is not None
            if inside:
                blocks.append([])
        if inside:
            blocks[-1].append(line)
    for block in blocks:
        while not block[-1].strip() or block[-1].lstrip().startswith("#"):
            block.pop()
    return ["\n".join(block) for block in blocks]


def yaml_block(text: str, key: str) -> str | None:
    """최상위 키 `key:`의 내용. 같은 키를 또 쓰면 YAML은 뒤의 것을 쓰므로 모두 이어 돌려준다. 없으면 None."""
    return "\n".join(yaml_blocks(text, key)) or None


def section(path: str, text: str, title: str) -> str | None:
    """보호 절: 마크다운은 제목, YAML은 최상위 키."""
    if path.endswith((".yml", ".yaml")):
        return yaml_block(text, title)
    return markdown_section(text, title)


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


class Verdict:
    def __init__(self) -> None:
        self.checks: list[dict] = []
        self.tier = "ordinary"
        self.reviewer_out = False  # 필수 리뷰어가 실패했거나 답이 없음
        self.ignored_approval = ""
        self.owner = ""
        self.owner_mark = ""  # 소유자에게 한 번만 알리려고 코멘트에 붙이는 표지
        self.owner_told = False

    def add(self, cid: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"id": cid, "ok": ok, "detail": detail})
        return ok

    @property
    def passed(self) -> bool:
        return all(c["ok"] for c in self.checks)


def codex_states(items: list, reviewer: str, time_key: str, v: Verdict) -> list[tuple[str, dict]]:
    """reviewer가 쓴 본문에서 codex-review-state 표지를 모두 꺼낸다. 해석 실패는 차단으로 기록."""
    out = []
    for item in items:
        if not isinstance(item, dict) or item.get("user") != reviewer:
            continue
        for raw in CODEX_STATE_RE.findall(item.get("body") or ""):
            try:
                state = json.loads(raw).get("code_review") or {}
            except (json.JSONDecodeError, AttributeError):
                v.add("review", False, f"{reviewer} 리뷰 상태 표지 해석 실패")
                continue
            out.append((str(item.get(time_key) or ""), state))
    return out


def latest(states: list[tuple[str, dict]], head_sha: str) -> tuple[str, dict] | None:
    return max((x for x in states if x[1].get("commit_sha") == head_sha), key=lambda x: x[0], default=None)


def marked_review(comments: list, authors: list[str], pattern: re.Pattern[str],
                  head_sha: str) -> tuple[str, dict] | None:
    """authors가 쓴 코멘트의 리뷰 표지 중 이 head에 대한 가장 최근 것. 읽을 수 없는 표지는 없는 것으로 본다.

    끝난 리뷰가 그 뒤에 실패한 실행보다 앞선다: 다시 돌리다 실패해도 먼저 나온 지적은 남는다.
    """
    states = []
    for c in comments:
        if not isinstance(c, dict) or c.get("user") not in authors:
            continue
        for raw in pattern.findall(c.get("body") or ""):
            try:
                state = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(state, dict):
                states.append((str(c.get("updated_at") or ""), state))
    done = [x for x in states if x[1].get("status") == "completed"]
    return latest(done, head_sha) or latest(states, head_sha)


def reviewer_state(facts: dict, reviewer: str, head_sha: str, v: Verdict) -> tuple[str, dict] | None:
    """필수 리뷰어가 이 head에 대해 남긴 가장 최근 상태."""
    return latest(codex_states(facts["reviews"], reviewer, "submitted_at", v)
                  + codex_states(facts["issue_comments"], reviewer, "updated_at", v), head_sha)


def line_findings(facts: dict, reviewer: str, head_sha: str) -> list[dict]:
    """필수 리뷰어가 이 head의 줄에 단 P0·P1 지적.

    Codex의 상태 표지는 요약 코멘트 하나를 제자리에서 고친다. 다시 보다가 실패하면 앞의 지적이 표지에서
    사라지므로 줄에 단 지적을 따로 센다. 옛 워크플로가 넘긴 사실에는 없다(빈 목록).
    """
    return [c for c in facts.get("review_comments") or [] if isinstance(c, dict)
            and c.get("user") == reviewer and c.get("commit_id") == head_sha
            and CODEX_BLOCKING_RE.search(c.get("body") or "")]


def workflow_triggers(text: str) -> set[str]:
    blocks = yaml_blocks(text, "on")
    if len(blocks) != 1:
        return set()
    first, _, rest = blocks[0].partition("\n")
    inline = first.partition(":")[2].strip()
    if inline:  # 한 줄로 시작한 목록이 다음 줄로 이어질 수 있다
        return set(re.findall(r"[a-z_]+", f"{inline} {rest}"))
    lines = [line for line in rest.splitlines() if line.strip()]
    indent = min((len(line) - len(line.lstrip()) for line in lines), default=0)
    out = set()
    for line in lines:
        if len(line) - len(line.lstrip()) == indent:
            m = re.match(r"\s*(?:-\s*)?[\"']?([a-z_]+)[\"']?\s*(?::|$)", line)
            out.add(m.group(1) if m else line.strip())
    return out


def workflow_growth(before: str | None, after: str, base_texts: list[str]) -> list[str]:
    """이 워크플로가 기준 브랜치보다 더 갖게 되는 것. 빈 목록이면 소유자 승인이 필요 없다.

    읽기 권한으로 도는 새 워크플로와 저장소가 이미 쓰던 바깥 액션은 늘어난 것이 아니다. 비밀값은 파일마다
    본다: 다른 워크플로가 쓰던 메일 비밀번호를 새 워크플로가 쓰면 메일을 보내는 길이 하나 늘어난 것이다.
    """
    def plain(text: str) -> str:
        # 주석처럼 보여도 `run` 안이면 식(${{ }})은 계산된다. 식이 든 줄은 그대로 본다.
        return "\n".join(re.sub(r"(^|\s)#(?!.*\$\{\{).*$", "", line) for line in text.splitlines())

    def secret_names(text: str) -> set[str]:
        return {name.upper() for name in SECRET_RE.findall(text)}

    new, old = plain(after), plain(before or "")
    base = "\n".join(plain(t) for t in base_texts)
    grown = []
    triggers = workflow_triggers(new)
    if not triggers:
        grown.append("트리거를 읽을 수 없음")
    grown += [f"트리거 {t}" for t in sorted(triggers - workflow_triggers(old) - SAFE_TRIGGERS)]
    if yaml_block(new, "permissions") is None and (before is None
                                                   or yaml_block(old, "permissions") is not None):
        grown.append("최상위 permissions 없음")
    more = Counter(WRITE_RE.findall(new)) - Counter(WRITE_RE.findall(old))
    grown += [f"쓰기 권한 {name}" for name in sorted(more)]
    grown += [f"비밀값 {name}" for name in sorted(secret_names(new) - secret_names(old) - {"GITHUB_TOKEN"})]
    if len(ALL_SECRETS_RE.findall(new)) > len(ALL_SECRETS_RE.findall(old)):
        grown.append("비밀값 전체 참조")
    grown += [f"바깥 액션 {ref}" for ref in sorted(set(USES_RE.findall(new)) - set(USES_RE.findall(base)))
              if not ref.startswith("actions/")]
    images = Counter(IMAGE_RE.findall(new)) - Counter(IMAGE_RE.findall(old))
    grown += [f"바깥 이미지 {name}" for name in sorted(images)]
    if Counter(ALIAS_RE.findall(new)) - Counter(ALIAS_RE.findall(old)):
        grown.append("YAML 별칭·태그")
    if "self-hosted" in new and "self-hosted" not in old:
        grown.append("self-hosted 러너")
    names = Counter(CHECK_NAME_RE.findall(new)) - Counter(CHECK_NAME_RE.findall(old))
    grown += [f"필수 검사와 같은 이름 {''.join(name)}" for name in sorted(names)]
    return grown


def code_lines(path: str, text: str) -> list[str]:
    """비교할 줄. 빈 줄·주석과 파일 맨 위의 import는 뺀다(import는 definitions가 본다).

    파이썬은 여러 줄에 걸친 문장을 한 줄로 잇는다: 허용 목록에 줄만 더해도 그 문장이 바뀐 것이다.
    parametrize만 줄마다 본다: 사례를 더하는 것은 테스트를 강하게 한다.
    """
    if not path.endswith(".py"):
        return [x.strip() for x in text.splitlines() if x.strip() and not x.lstrip().startswith("#")]
    out: list[str] = []
    words: list[tokenize.TokenInfo] = []
    depth = 0
    for tok in tokenize.generate_tokens(io.StringIO(text).readline):
        if tok.type in (tokenize.INDENT, tokenize.DEDENT):
            depth += 1 if tok.type == tokenize.INDENT else -1
        elif tok.type not in (tokenize.NEWLINE, tokenize.ENDMARKER, tokenize.NL, tokenize.COMMENT):
            words.append(tok)
        elif words and tok.type in (tokenize.NEWLINE, tokenize.ENDMARKER):
            if depth or words[0].string not in ("import", "from"):
                case = words[0].string == "@" and any(w.string == "parametrize" for w in words)
                rows: dict[int, list[str]] = {}
                for w in words:
                    rows.setdefault(w.start[0] if case else 0, []).append(w.string)
                out += [f"{depth} {' '.join(row)}".rstrip(" ,") for row in rows.values()]
            words = []
    return out


def definitions(text: str) -> dict[str, list]:
    """이름마다 그 뜻을 정하는 것들: 함수(데코레이터, return 수), 클래스, 값을 넣은 문장, import한 곳.

    다시 정의하면 앞의 테스트가 소리 없이 사라지고, `return`을 더하면 뒤의 판정이 돌지 않는다.
    """
    found: dict[str, list] = {}

    def returns(node: ast.AST) -> int:
        inner = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        return sum(isinstance(x, ast.Return) + returns(x) for x in ast.iter_child_nodes(node)
                   if not isinstance(x, inner))

    def walk(body: list[ast.stmt], prefix: str) -> None:
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                how = [d.split("(")[0] if "parametrize" in d else d for d in map(ast.unparse, node.decorator_list)]
                found.setdefault(prefix + node.name, []).append((how, returns(node)))
            elif isinstance(node, ast.ClassDef):
                found.setdefault(prefix + node.name, []).append("class")
                walk(node.body, f"{prefix}{node.name}.")
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    found.setdefault(prefix + ast.unparse(target), []).append(ast.unparse(node))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                source = "." * getattr(node, "level", 0) + (getattr(node, "module", None) or "")
                for name in node.names:
                    found.setdefault(prefix + (name.asname or name.name), []).append(f"{source} {name.name}")
            elif (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                  and isinstance(node.value.func, ast.Attribute)
                  and (name := prefix + ast.unparse(node.value.func.value)) in found):
                found[name].append(ast.unparse(node))  # ALLOWED.add(...)

    walk(ast.parse(text).body, "")
    return found


def weakened(path: str, before: str, after: str) -> str:
    """안전 테스트가 약해졌을 수 있으면 이유, 아니면 빈 문자열.

    무엇이 판정이고 무엇이 허용 목록인지 가르지 않는다. 있던 문장은 순서대로 그대로 남아 있어야 하고, 더한
    줄이 테스트를 끄거나 있던 이름의 뜻을 바꾸지 않아야 한다.
    """
    def plain(text: str) -> Counter:
        return Counter(x.strip() for x in text.splitlines() if not x.lstrip().startswith("#"))

    try:
        old, new = code_lines(path, before), iter(code_lines(path, after))
        if not all(line in new for line in old):
            return "있던 문장을 지우거나 고침"
        if any(TEST_OFF_RE.search(x) for x in plain(after) - plain(before)):
            return "테스트를 끄는 줄을 더함"
        if path.endswith(".py"):
            had, has = definitions(before), definitions(after)
            moved = sorted(name for name, how in had.items() if has.get(name) != how)
            if moved:
                return f"있던 이름의 뜻을 바꿈: {', '.join(moved)}"
    except (SyntaxError, ValueError, tokenize.TokenError):
        return "파이썬으로 읽을 수 없음"
    return ""


def pytest_settings(text: str) -> str:
    """설정 파일에서 pytest 절만."""
    keep, out = False, []
    for line in text.splitlines():
        head = re.match(r"^\[{1,2}\s*([^\]]+?)\s*\]{1,2}\s*(?:[#;].*)?$", line)
        if head:
            keep = re.match(r"(?:tool[.:])?pytest\b", head.group(1).replace('"', "")) is not None
        if keep and line.strip() and not line.lstrip().startswith(("#", ";")):
            out.append(line.strip())
    return "\n".join(out)


def safety_change(path: str, before: str | None, after: str | None, listed: list[str]) -> str | None:
    """안전 테스트나 테스트를 모으는 설정을 바꿨으면 소유자에게 가는 이유(없으면 빈 문자열), 상관없으면 None."""
    name = path.rsplit("/", 1)[-1]
    # 새 안전 테스트 파일은 일반 변경이지만, conftest.py는 새로 생겨도 있던 테스트에 손을 댄다
    if listed and name == "conftest.py" or before is not None and matches_any(path, listed):
        return weakened(path, before or "", after or "")
    if listed and name in PYTEST_FILES and pytest_settings(before or "") != pytest_settings(after or ""):
        return "테스트 설정을 바꿈"
    return None


def classify(repo_dir: str, old: str, new: str, changed: list[str],
             config: dict) -> tuple[list[tuple[str, str]], list[str]]:
    """(소유자 몫 [(사유 id, 설명)], 감시 대상 경로). 둘 다 비면 일반 변경이다."""
    owner: list[tuple[str, str]] = []
    guarded: list[str] = []
    listed = {key: list(config.get(key) or []) for key in
              ("protected_paths", "guarded_paths", "safety_tests", "confirmed_records")}
    base_texts: list[str] | None = None
    for path in changed:
        before, after = git_show(repo_dir, old, path), git_show(repo_dir, new, path)
        if matches_any(path, GATE_FILES):
            owner.append(("protected_paths", f"{path} (게이트·필수 검사)"))
        elif path.startswith(".github/"):
            if matches_any(path, TEMPLATE_FILES):
                pass
            elif not matches_any(path, [f"{WORKFLOW_DIR}/*.yml", f"{WORKFLOW_DIR}/*.yaml"]):
                owner.append(("protected_paths", path))
            else:
                if base_texts is None:
                    names = git(repo_dir, "ls-tree", "-r", "-z", "--name-only", old, "--",
                                WORKFLOW_DIR).split("\0")
                    base_texts = [git_show(repo_dir, old, n) or "" for n in names if n]
                grown = [] if after is None else workflow_growth(before, after, base_texts)
                if grown:
                    owner.append(("workflow", f"{path}: {', '.join(grown)}"))
                else:
                    guarded.append(path)
        elif matches_any(path, listed["protected_paths"]):
            owner.append(("protected_paths", path))
        elif (why := safety_change(path, before, after, listed["safety_tests"])) is not None:
            if why:
                owner.append(("safety_tests", f"{path}: {why}"))
            else:
                guarded.append(path)
        elif matches_any(path, listed["confirmed_records"]):
            if after is None or not all(PROPOSED_RE.search(x) for x in (before, after) if x is not None):
                owner.append(("confirmed_record", path))
        elif matches_any(path, listed["guarded_paths"]):
            if after is None:  # 옮긴 파일은 목록 밖이라 다음 PR부터 감시가 풀린다. 목록을 같이 고친다
                owner.append(("guarded_moved", f"{path}: 감시 목록의 파일이 없어짐(옮겼으면 {CONFIG_PATH}도 고친다)"))
            else:
                guarded.append(path)
    for pattern, titles in (config.get("protected_sections") or {}).items():
        for path in (p for p in changed if matches_any(p, [pattern])):
            before, after = git_show(repo_dir, old, path) or "", git_show(repo_dir, new, path) or ""
            for title in titles:
                old_text, new_text = section(path, before, title), section(path, after, title)
                if old_text != new_text:
                    owner.append(("protected_section", f"{path} § {title}"))
                elif old_text is None and path == pattern:  # 설정과 제목이 어긋나면 보호가 소리 없이 풀린다
                    owner.append(("protected_section", f"{path} § {title} (이 제목의 절이 없음: 설정을 맞춘다)"))
    return owner, guarded


def owner_approval(facts: dict, config: dict) -> tuple[str | None, str]:
    """(소유자가 GitHub 화면(웹·앱·메일)에서 직접 쓴 `/승인` 코멘트의 시각, 세지 않은 `/승인`이 있으면 그 이유).

    에이전트와 소유자는 같은 계정이다. 에이전트가 앱으로 쓴 코멘트에는 GitHub가 앱 이름을 남기므로
    (`performed_via_github_app`) 앱 이름이 있거나 그 정보가 없는 코멘트는 세지 않는다. 고친 코멘트와
    이 head가 처음 판정되기 전에 쓴 코멘트도 세지 않는다(승인 뒤 바뀐 내용은 승인된 것이 아니다).
    """
    seen = parse_time((facts.get("pr") or {}).get("head_first_seen_at"))
    ignored = ""
    for c in facts["issue_comments"]:
        first = next(iter((c.get("body") or "").strip().splitlines()), "") if isinstance(c, dict) else ""
        if not APPROVE_LIKE_RE.match(first):
            continue
        created = parse_time(c.get("created_at"))
        if not config.get("owner") or c.get("user") != config["owner"]:
            ignored = "소유자가 쓰지 않음"
        elif c.get("app", "모름") is not None:
            ignored = "Claude 같은 앱으로 썼거나 앱 정보가 없음"
        elif not APPROVE_RE.fullmatch(first):
            ignored = "첫 줄에 `/승인`만 있어야 함"
        elif not created or not seen or created <= seen:
            ignored = "지금 커밋이 올라오기 전에 씀"
        elif c.get("created_at") != c.get("updated_at"):
            ignored = "쓴 뒤에 고침"
        else:
            return c["created_at"], ""
    return None, ignored


def check_reviews(facts: dict, head_sha: str, config: dict, now: datetime, guarded: bool,
                  approved: bool, v: Verdict) -> None:
    """현재 head의 리뷰를 등급에 맞게 본다.

    막는 것이 먼저다. 끝난 리뷰 가운데 하나라도 미해결 지적이 있으면, 또는 필수 리뷰어가 이 head의 줄에
    단 P0·P1을 그 뒤에 끝난 리뷰가 다시 보지 않았으면 소유자 승인이 있어도 막는다.
    통과: 필수 리뷰어(Codex)나 ai-review가 끝남 → 소유자 승인 → (일반 변경만) 대리 리뷰 → 시간 초과.
    대기 시간의 기준은 이 head에 대한 첫 merge-gate 판정 시각(서버 시각)이다.
    """
    timeout = config.get("review_timeout_hours")
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
                                or timeout < 0):
        raise InputError("review_timeout_hours는 0 이상의 숫자여야 함")
    reviewers = config.get("required_reviewers") or []
    if guarded and not reviewers:
        raise InputError("감시 변경인데 required_reviewers가 비어 있음")
    seen = parse_time((facts.get("pr") or {}).get("head_first_seen_at"))
    waited = (now - seen).total_seconds() / 3600 if seen else None
    wait_txt = "대기 시작 시각 모름" if waited is None else f"{waited:.1f}시간 대기"
    overdue = timeout is not None and waited is not None and waited >= timeout

    comments = facts["issue_comments"]
    substitute = marked_review(comments, [AI_REVIEWER], AI_REVIEW_RE, head_sha)
    stand_in = marked_review(comments, config.get("allowed_authors") or [], STAND_IN_RE, head_sha)

    for reviewer in reviewers:
        found = reviewer_state(facts, reviewer, head_sha, v)
        done = {name: x for name, x in ((reviewer, found), ("ai-review", substitute), ("대리 리뷰", stand_in))
                if x and x[1].get("status") == "completed"}
        blocking = {name: x for name, x in done.items() if x[1].get("has_unresolved_findings") is not False}
        if blocking:
            v.add("findings", False, ", ".join(f"{name}: 미해결 지적 ({x[0]})" for name, x in blocking.items()))
            continue
        # 줄에 단 지적보다 나중에 끝난 리뷰만 그 지적을 다시 본 것이다
        asked = max((str(c.get("created_at") or "") for c in line_findings(facts, reviewer, head_sha)),
                    default="")
        done = {name: x for name, x in done.items() if x[0] > asked}
        status = found[1].get("status") if found else "없음"
        summary = f"{reviewer}: 현재 커밋({head_sha[:7]}) 리뷰 {status}, {wait_txt}"
        outside = next((name for name in (reviewer, "ai-review") if name in done), None)
        out = status == "failed" or (waited is not None and waited >= SILENT_HOURS)
        v.reviewer_out |= out
        if outside:
            v.add("review", True, f"{outside}: {done[outside][0]} 미해결 지적 없음")
        elif not guarded and out and "대리 리뷰" in done:
            v.add("review", True, f"{summary} → 대리 리뷰 {stand_in[0]} 미해결 지적 없음")
        elif asked:
            v.add("findings", False, f"{summary}. {asked}에 단 P0·P1을 다시 본 리뷰가 없음")
        elif approved:
            v.add("review", True, f"{summary} → 소유자 승인으로 통과")
        elif guarded:
            v.add("no_reviewer" if overdue else "review", False,
                  f"{summary}. 감시 변경은 {reviewer}나 ai-review가 끝나야 한다")
        elif overdue:
            v.add("review", True, f"{summary} ≥ {timeout}시간 → 리뷰 없이 통과")
        else:
            v.add("review", False, f"{summary} (기준 {timeout}시간)")


def judge(repo_dir: str, base: str, head: str, facts: dict, config: dict | None = None) -> Verdict:
    v = Verdict()
    pr = facts.get("pr")
    if not isinstance(pr, dict):
        raise InputError("facts.pr가 없음")
    labels = pr.get("labels")
    if not isinstance(labels, list):
        raise InputError("facts.pr.labels가 목록이 아님 (빈 목록 []이라도 넘길 것)")
    for key in ("reviews", "issue_comments"):
        if not isinstance(facts.get(key), list):
            raise InputError(f"facts.{key}가 목록이 아님 (빈 목록 []이라도 넘길 것)")

    if config is None:
        config_text = git_show(repo_dir, base, CONFIG_PATH)
        if config_text is None:
            raise InputError(f"기준 브랜치에 {CONFIG_PATH} 없음")
        try:
            config = json.loads(config_text)
        except json.JSONDecodeError as e:
            raise InputError(f"{CONFIG_PATH} JSON 오류: {e}") from e

    now = parse_time(facts.get("now")) or datetime.now(timezone.utc)
    head_sha = git(repo_dir, "rev-parse", head).strip()
    v.add("head_sha", pr.get("head_sha") == head_sha,
          f"facts={pr.get('head_sha')} local={head_sha}")
    v.add("draft", pr.get("draft") is False, "초안 PR은 병합하지 않음")
    v.add("same_repository", bool(facts.get("repository"))
          and pr.get("head_repo") == facts.get("repository"),
          f"head={pr.get('head_repo')} base={facts.get('repository')}")
    authors = config.get("allowed_authors") or []
    v.add("author", pr.get("author") in authors, f"author={pr.get('author')}")
    v.add("hold", HOLD_LABEL not in labels, f"`{HOLD_LABEL}` 라벨 = 소유자 거부권" if HOLD_LABEL in labels
          else "hold 라벨 없음")

    merge_base = git(repo_dir, "merge-base", base, head).strip()
    changed = changed_files(repo_dir, merge_base, head)
    v.add("non_empty", bool(changed), f"변경 파일 {len(changed)}개")
    owner, guarded = classify(repo_dir, merge_base, head, changed, config)
    v.tier = "owner" if owner else "guarded" if guarded else "ordinary"
    approved, ignored = owner_approval(facts, config)
    v.ignored_approval, v.owner = ignored, config.get("owner") or ""
    v.owner_mark = f"{NOTICE_MARK}{head_sha} {ignored or '-'} -->"
    v.owner_told = any(isinstance(c, dict) and c.get("user") == AI_REVIEWER and v.owner_mark in (c.get("body") or "")
                       for c in facts["issue_comments"])
    for cid, detail in owner:
        v.add(cid, approved is not None, f"{detail} → 소유자 승인 {approved}" if approved else detail)
    if guarded:
        v.add("guarded", True, ", ".join(guarded))
    check_reviews(facts, head_sha, config, now, bool(guarded), approved is not None, v)
    return v


# 소유자의 `/승인`으로만 풀리는 사유와 소유자에게 보일 말
OWNER_REASONS = {
    "protected_paths": "소유자 목록의 파일", "protected_section": "소유자 목록의 절",
    "confirmed_record": "확정된 결정 기록", "safety_tests": "안전 테스트를 바꾸거나 끔",
    "guarded_moved": "감시 파일을 없애거나 옮김", "workflow": "워크플로의 권한·비밀값·바깥 코드가 늘어남",
    "no_reviewer": "감시 변경인데 리뷰어가 답이 없음",
}


def conclude(v: Verdict) -> dict:
    """누가 무엇을 하면 풀리는지. `notice`는 워크플로가 소유자에게 남길 코멘트다.

    `notice`는 지금 소유자만 풀 수 있을 때, 커밋마다 한 번(세지 않은 `/승인`이 있으면 그 이유마다 한 번) 만든다.
    에이전트는 소유자 계정으로 글을 써서 소유자에게 알림이 가지 않는다. 봇이 이름을 불러야 간다.
    """
    failed = [c for c in v.checks if not c["ok"]]
    ids = {c["id"] for c in failed}
    # 소유자 몫이 있고 리뷰어가 답이 없으면 리뷰를 기다리지 않고 묻는다
    owned = ids - {"review"} if v.reviewer_out else ids
    notice = ""
    if not ids:
        decision, todo = "merge", "없음"
    elif "hold" in ids:
        decision, todo = "owner", "소유자가 `hold` 라벨을 떼면 다시 판정한다"
    elif owned and owned <= OWNER_REASONS.keys():
        decision, todo = "owner", "소유자가 이 PR에 `/승인`만 적어 댓글을 쓰면 통과한다"
        if not v.owner_told:
            why = ", ".join(text for cid, text in OWNER_REASONS.items() if cid in ids)
            notice = (f"@{v.owner} 소유자만 정할 수 있는 PR입니다 ({why}). 병합하려면 `/승인`만 적어 댓글을 써 주세요. "
                      "반대면 `hold` 라벨을 붙이거나 PR을 닫으면 됩니다.")
            if "review" in ids:
                notice += " 아직 끝난 리뷰가 없습니다."
            if v.ignored_approval:
                notice += f" 앞의 `/승인`은 세지 않았습니다: {v.ignored_approval}."
            notice += f" {v.owner_mark}"
    elif "findings" in ids:
        decision, todo = "wait", "지적을 고쳐 push하거나, 틀린 지적이면 근거를 남기고 다시 리뷰를 부른다"
    elif ids <= {"review", *OWNER_REASONS}:
        decision, todo = "wait", "리뷰가 끝나면 다시 판정한다. 소유자의 `/승인` 댓글로도 통과한다"
    else:
        decision, todo = "wait", "PR 상태를 고친다(초안 해제, 이 저장소의 브랜치 등. failed 참조)"
    if ids and v.ignored_approval:
        todo += f". `/승인` 댓글을 세지 않은 이유: {v.ignored_approval}"
    return {"decision": decision, "tier": v.tier, "next": todo, "notice": notice, "failed": failed,
            "checks": v.checks}


def run(argv: list[str]) -> tuple[int, dict]:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo-dir", default=".")
    ap.add_argument("--base", required=True, help="기준 브랜치 ref (예: origin/main)")
    ap.add_argument("--head", required=True, help="PR head ref 또는 SHA")
    ap.add_argument("--facts", required=True, help="GitHub 사실 JSON 파일")
    args = ap.parse_args(argv)
    try:
        with open(args.facts, encoding="utf-8") as f:
            facts = json.load(f)
        if not isinstance(facts, dict):
            raise InputError("facts가 객체가 아님")
        v = judge(args.repo_dir, args.base, args.head, facts)
    except (InputError, OSError, json.JSONDecodeError) as e:
        return 2, {"decision": "error", "error": str(e)}
    return (0 if v.passed else 1), conclude(v)


def main() -> int:
    code, out = run(sys.argv[1:])
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
