# 2026-09 이후 `verify.yml` 라이브 검증 기록

- 작성: 2026-12-11 (계획 대기열, `docs/plans/source-reliability.md` U1)
- 범위: 2026-09-01 이후 `Verify sources (live)`(`.github/workflows/verify.yml`) 실행 **전부**(7회). 그 이전 run(2026-07~08, 22회)은 이 기록에 넣지 않았다.
- 출처: 각 run의 job 로그(`gh api repos/zetatech-a/LAW_RADER_KR/actions/jobs/<job_id>/logs`), 2026-12-11 06시(KST)에 읽음. GitHub 기본 로그 보존 90일이면 2026-09 run 로그는 2026-12-15~16경, 2026-10 run 로그는 2027-01-11~19경 만료된다. 아티팩트(`verify-results`, 원본 HTML)는 이미 만료됐다.
- 실행 환경: 모두 **GitHub-hosted 러너(해외 IP)**, `workflow_dispatch`. **국내 IP에서 확인한 기록은 없다.**
- 기록 원칙: 로그에 찍힌 수치만 옮긴다. 게시물 제목·URL·본문은 옮기지 않는다(표본 식별자만 필요하면 run 로그를 본다).

## 판정 기호

`scripts/verify_sources.py` 판정 그대로다(README "라이브 검증 판정 규칙"): ✅ 목록 성공 + 상세 계약 충족 / 🟠 목록 성공 + 상세 계약 미충족 / ❌ 목록 수집 실패.

## run 목록

| run ID | 시각(UTC) | 브랜치 · head_sha | 관련 PR | `only` | 결과 |
|---|---|---|---|---|---|
| 35073840461 | 2026-09-16 08:27 | `claude/youthful-mendel-ailr5w` · `840b05df` | #32 | (전체) | 실패: ❌ 6 / ✅ 5 — `fsc_press`·`fsc_legislation`·`better_reply`·`pipc_notice`·`pipc_press`·`assembly_bill` 1페이지 `ConnectTimeout` |
| 35074915921 | 2026-09-16 08:38 | 같은 브랜치 · `840b05df` | #32 | (전체) | 실패: ✅ 9 / 🟠 2 (`pipc_notice`·`pipc_press` 본문 0자) — ❌ 0 / 11 |
| 35075413596 | 2026-09-16 08:44 | 같은 브랜치 · `840b05df` | #32 | `pipc_notice,pipc_press` | 실패: 🟠 2 (본문 0자, 위와 같음) |
| 35170922921 | 2026-09-17 01:32 | 같은 브랜치 · `840b05df` | #32 | `pipc_notice,pipc_press` | 실패: ❌ 2 (`pipc.go.kr` `ConnectTimeout`) |
| 35171956642 | 2026-09-17 01:48 | 같은 브랜치 · `a75701ff` | #32 | `pipc_notice,pipc_press` | 성공: ✅ 2 |
| 38333681058 | 2026-10-13 01:45 | `claude/jolly-mendel-efz61e` · `44b63244` | #37 | `fss_rule_amendment` | 성공: ✅ 1 |
| 39526780308 | 2026-10-21 01:20 | `claude/blissful-wozniak-tf5jo9` · `f270e9d9` | #40 | `fss_admin_guidance` | 성공: ✅ 1 |

전체 head_sha: `840b05df5c8758b00ee8bef11c248457c41226f2`, `a75701ff7b1f771d1160088a5ad8b2d412b17b5e`, `44b63244971cbd169c24fe93f507579423bafbf2`, `f270e9d9de0b94b52660ad4c5056958d58912f6c`.

## 소스별 최신 판정

"최신"은 그 소스가 목록 수집에 성공한 가장 최근 run이다. 모든 run이 PR 브랜치에서 돌았으므로, 마지막 열에 그 head와 현재 `main`의 해당 코드가 같은지 적었다(`git diff --stat <head> origin/main -- <파일>`, 2026-12-11 기준).

| 소스 | 최신 판정 run | 판정 | 목록 1페이지 | 페이지네이션 | 상세/첨부(표본 1건) | 그 run 이후 `main`의 해당 코드 |
|---|---|---|---|---|---|---|
| `fsc_press` | 35074915921 | ✅ | 10건 | ✅ 2페이지≠1페이지 | 본문 4837자 · 첨부 3개(다운로드 2) | `src/scrapers/fsc.py` 무변경 |
| `fsc_legislation` | 35074915921 | ✅ | 10건 | ✅ | 본문 2442자 · 첨부 15개(다운로드 13) | `fsc.py` 무변경 |
| `fss_press` | 35074915921 | ✅ | 10건 | ✅ | 본문 196자 · 첨부 2개(다운로드 2) | `src/scrapers/fss.py` 변경됨(#37·#40) |
| `fss_admin_guidance` | 39526780308 | ✅ | 10건 | ✅ | 본문 0자 · 첨부 1개(다운로드 1) · 구조화 항목 4개 | `fss_admin_guidance.py`·`fss.py`·`fss_rule.py` 무변경(#40 squash와 같음) |
| `fss_rule_amendment` | 38333681058 | ✅ | 10건 | ✅ | 본문 0자 · 첨부 2개(다운로드 2) · 구조화 항목 4개 | `src/scrapers/fss_rule.py` 변경됨: #37의 중간 head에서 돌았고 #37 squash·#40에서 123줄 추가·42줄 삭제 |
| `fss_sanction` | 35074915921 | ✅ | 10건 | ✅ | 본문 0자 · 첨부 2개(다운로드 2) · 구조화 항목 3개 | `fss.py` 변경됨 |
| `fss_mgmt_notice` | 35074915921 | ✅ | 10건 | ✅ | 본문 0자 · 첨부 2개(다운로드 1) — PDF 직접 다운로드 소스라 본문 0자가 정상 | `fss.py` 변경됨 |
| `better_reply` | 35074915921 | ✅ | 30건 | ✅ | 법령해석 `LawreqDetail.do` 본문 792자 · 첨부 1개(다운로드 1) / 비조치의견서 `OpinionDetail.do` 본문 1242자 · 첨부 1개(다운로드 1) | `src/scrapers/better_fsc.py` 변경됨(#46: 이유 없는 회신사례 요약) |
| `pipc_notice` | 35171956642 | ✅ | 12건 | ✅ | 본문 97자 · 첨부 1개(다운로드 1) | `src/scrapers/pipc.py` 무변경(#32 squash `af96efd`와 같음, `git log -- src/scrapers/pipc.py`에 그 뒤 커밋 없음) |
| `pipc_press` | 35171956642 | ✅ | 10건 | ✅ | 본문 1494자 · 첨부 2개(다운로드 2) | `pipc.py` 무변경 |
| `assembly_bill` | 35074915921 | ✅ | 100건 | ✅ | 표본 3건: available 3 / pending 0 / failed 0 (본문 2109·691·582자, `billInfo.do` 응답) | `src/scrapers/assembly.py` 변경됨 |

11개 출처 모두 2026-09-16 이후 GitHub 러너에서 ✅ 판정을 1회 이상 받았다. 다만 **같은 시점·같은 코드로 11개를 한 번에 통과한 run은 없다**(마지막 전체 검증 35074915921은 PIPC 2개가 🟠). 2026-10-21 이후 `verify.yml` 실행은 없다.

## PIPC 두 소스 — 무엇이 확인되었나

- 🟠 → ✅ 경위: 35074915921·35075413596에서 두 소스 모두 목록·페이지네이션은 성공했지만 상세 본문 셀렉터를 찾지 못해 본문 0자였다(로그: `상세 본문 selector 를 찾지 못함`). #32 브랜치가 그 run의 아티팩트 HTML로 본문 컨테이너(`td.tbl_cnts`)를 반영한 뒤(head `a75701ff`), 35171956642에서 두 소스 모두 ✅.
- 확인된 것(35171956642, GitHub 러너 1회): 목록 1페이지 건수(12·10), `pageIndex` 페이지네이션(2페이지가 1페이지와 다름), 상세 본문 추출(97자·1494자), 첨부 다운로드(1/1개, 2/2개 성공). 첨부 다운로드 endpoint는 "다운로드 성공"까지만 로그에 있고, 실제 요청 URL 형태는 로그에 없다.
- 확인되지 않은 것: 국내 IP에서의 동작, 표본 1건 밖의 상세 페이지, 제목 배지 정리·게시일 셀 우선 규칙의 전 범위(로그 표본 5건의 제목·날짜는 정상으로 보였다).
- 관찰: `pipc_notice` 1페이지 상단에 게시일 2024-01-10·2026-05-26 글이 최신 글보다 먼저 나온다(고정 공지로 보임). 파서는 바꾸지 않았다. 신규 판정·페이지네이션 경계에 주는 영향은 계획의 다음 계획 후보로 남아 있다. → 2026-12-11 운영에서 실제 영향이 확인됐다: 새 글이 고정 공지로 걸리자 경계 판정이 실패해 과거 공지 50건이 발송됐고, `BaseScraper.collect` 의 경계 판정을 '그 페이지에서 처음 본 글'로 고쳤다(README '고정 공지와 경계 판정').
- 접속 안정성: 같은 이틀 동안 PIPC 목록 수집이 2회 `ConnectTimeout`(35073840461, 35170922921), 3회 성공했다. 해외 IP 접속 제한(README 알려진 한계)과 같은 양상이다.

## 금융규제포털 `OpinionDetail.do`

- 35074915921에서 비조치의견서 표본 1건이 `OpinionDetail.do`로 상세 수집에 성공했다(본문 1242자, 첨부 1/1). `verify_sources.py`는 상세 응답이 목록의 그 글인지(제목·회신일·구분↔endpoint) 확인한 뒤에만 성공으로 센다.
- 범위: GitHub 러너 1회 · 표본 1건 · 2026-09-16 코드(`840b05df`). 그 뒤 `better_fsc.py`는 #46에서 바뀌었고(이유 없는 회신사례), 그 코드로 라이브 검증한 run은 없다.

## 재현과 갱신

```bash
gh api "repos/zetatech-a/LAW_RADER_KR/actions/workflows/verify.yml/runs?per_page=100" \
  --jq '.workflow_runs[] | "\(.id) \(.head_sha[0:8]) \(.created_at) \(.conclusion)"'
gh api repos/zetatech-a/LAW_RADER_KR/actions/runs/<run_id>/jobs --jq '.jobs[].id'
gh api repos/zetatech-a/LAW_RADER_KR/actions/jobs/<job_id>/logs | grep -E "목록 [0-9-]+건|상세/첨부|실패\(수정 필요\)"
```

로그가 만료된 뒤에는 이 문서가 유일한 기록이다. 새 `verify.yml` 실행(정기 검증은 계획 U5)이 생기면 표에 행을 더하고 "소스별 최신 판정"을 갱신한다.
