# 계획: 출처 신뢰성 — 검증 기록 정리와 장애 가시화

<!--
원본: zetatech-development-hq standards/plans/_template.md
위치: 제품 저장소 docs/plans/<slug>.md (slug는 영문 소문자·숫자·.-_)
작성: 에이전트(issue-to-pr 8절, HQ 수신함) 또는 본인. 게이트를 통과하면 자동 병합된다 (v3: 소유자 승인 불필요).
진행 상황은 이 파일이 아니라 병합된 PR의 plan-unit 표지로 센다. 바꾸려면 새 PR로 고치거나 새 계획을 연다.
-->

- 작성: 2026-12-09 (에이전트 초안, 계획 대기열 예약 실행)
- 목표: 11개 출처의 실제 검증 상태를 증거와 함께 문서에 남기고, 출처 장애·상한 초과 폐기가 운영 로그에 묻히지 않고 Actions 화면(주석·실행 요약)과 정기 검증으로 드러나게 한다.
- 근거:
  - HQ `products/law-rader.md` 3장 "출처 신뢰성: 전 출처 실검증 + 장애 알림"(우선순위 상), 6장 "개인정보위 2개 출처 실검증", "실행당 Actions 소요 시간 실측"
  - README `## 알려진 한계`("PIPC 두 소스 라이브 미검증", "신규 상한 초과분"), `## 개인정보보호위원회(PIPC) 두 소스 — 라이브 미검증 범위`(페이지네이션·첨부 endpoint "확인 필요"), `## 소스 점검`(`OpinionDetail.do` + `muNo=117` "아직 라이브 확인 전")
  - `AGENTS.md` `## Lessons` 2026-12-09 (상한 초과분을 `seen` 처리해 66건 이상 유실, `::error`로 드러내라)
  - `verify.yml` 실행 기록(계획 작성 시 `gh api`로 로그 확인): 전체 검증 run `35074915921`(2026-09-16) — `better_reply` 비조치의견서 `OpinionDetail.do` 상세 ✅, 10개 출처 ✅·PIPC 2개 🟠(본문 0자); PIPC 재검증 run `35171956642`(2026-09-17) — `pipc_notice`·`pipc_press` 모두 ✅, 페이지네이션 ✅, 첨부 다운로드 각 1·2개 성공
  - 열린 Issue 없음(2026-12-09 확인), 이전 계획 없음(첫 계획)
- 종료 조건: U1~U5의 `plan-unit` 표지를 단 PR이 모두 병합되어 있다.

## 의존 관계

- U1, U2, U3, U4 서로 독립. U1을 가장 먼저 한다(근거 로그의 보존 기한이 임박, U1 메모).
- U5(정기 검증)는 독립이지만 U1이 판정 기준 문서를 정리한 뒤가 읽기 좋다(차단 의존 아님).
- U4 결과는 다음 계획 후보 "의안 외 소스 이월"의 근거가 된다.

## U1. 2026-09 라이브 검증 결과 기록과 PIPC·회신사례 "미검증" 표기 정리 (조사)

- 의존: 없음
- 파일: `docs/verification/2026-09-verify-runs.md`(신규), `README.md`(모니터링 대상 아래 PIPC 경고, PIPC 절 표·"검증된 것", `## 알려진 한계`, `## 소스 점검`의 `OpinionDetail.do` 문장), `AGENTS.md` `### Unverified sources`(보호 섹션 아님)
- 보호 경로: 없음
- 종료 조건: `docs/verification/2026-09-verify-runs.md`에 run `35074915921`·`35171956642`의 소스별 판정·페이지네이션·본문/첨부 수치가 run ID와 함께 기록되고, README·AGENTS.md의 PIPC·`OpinionDetail.do` 표기가 그 기록과 모순되지 않는다.
- 검증: `python -m pytest -q`(문서 변경이라 회귀 없음 확인), `git diff --check`, `grep -n "미검증\|확인 필요\|확인 전" README.md AGENTS.md`로 남은 표기가 기록과 맞는지 대조
- 메모:
  - 출처: README PIPC 절·알려진 한계, HQ `products/law-rader.md` 6장, 위 두 run의 job 로그(`gh api repos/zetatech-a/LAW_RADER_KR/actions/jobs/<job_id>/logs`). 클라우드 세션에서도 GitHub API로 읽을 수 있다(국내망 불필요).
  - **로그 보존 기한**: GitHub 기본 보존 90일이면 두 run의 로그는 2026-12-15~16경 만료된다. 아티팩트(`verify-results`, 원본 HTML)는 이미 만료됐다. 이 단위를 먼저 처리해 요약 수치를 문서에 옮긴다. 만료되어 읽을 수 없으면 계획 작성 시 확인한 수치(위 근거)를 "계획 PR 작성 시 확인, 원 로그 만료"로 표기해 기록한다.
  - 표기 원칙: GitHub 러너(해외 IP)에서 2026-09-17 1회 확인된 것과 국내 IP 확인을 구분한다. "검증됨"이 아니라 "GitHub 러너 verify 1회 통과(2026-09-17, run ID)"처럼 범위를 적는다. 남은 항목(제목 배지 정리, 게시일 셀 우선 규칙)은 로그 표본에서 확인된 만큼만 적는다.
  - 로그에서 본 관찰: `pipc_notice` 1페이지 상단에 2024-01-10·2026-05-26 게시일 글이 섞여 있다(고정 공지로 보임). 파서 변경은 하지 않고 기록만 한다. 영향 판단은 다음 계획 후보로 넘긴다.
  - 코드(`src/scrapers/pipc.py` 주석 "미검증 후보")는 바꾸지 않는다. 본문 셀렉터 후보 목록은 개편 대비로 남겨 둔 것이므로 그대로 둔다.

## U2. 실행당 Actions 소요 시간 실측 (조사)

- 의존: 없음
- 파일: `docs/operations/actions-usage.md`(신규), `README.md` `## 알려진 한계` 또는 `## Cloudflare 예약 실행 설정` 아래 한 줄 링크
- 보호 경로: 없음
- 종료 조건: 최근 4주 이상의 `monitor.yml` 실행 시간(중앙값·p90·최대, 하루·월 합계 분)과 `ci`·`verify`·`fallback-check` 실행 시간 합계가 측정 명령·기간과 함께 `docs/operations/actions-usage.md`에 기록되어 있다.
- 검증: 문서에 적은 `gh api "repos/zetatech-a/LAW_RADER_KR/actions/workflows/monitor.yml/runs?..."` 명령을 다시 실행하면 같은 기간 값이 재현된다. `python -m pytest -q`, `git diff --check`
- 메모:
  - 출처: HQ `products/law-rader.md` 4장(비공개 전환 시 월 2,000분 한도 초과 가능성, "실행당 소요 시간 실측 필요")·6장.
  - 실행 시간은 run의 `run_started_at`~`updated_at` 또는 jobs API의 job별 `started_at`~`completed_at`으로 잰다. 과금 분은 job 단위 올림이므로 둘을 구분해 적는다.
  - 측정만 한다. 비공개 전환·저장소 분리 판단은 HQ 결정 사안이므로 권고를 쓰지 않고 수치와 계산만 남긴다.
  - 워크플로를 dispatch하지 않는다. 이미 끝난 run만 읽는다.

## U3. 소스별 실행 결과를 Actions 주석·실행 요약으로 드러내기

- 의존: 없음
- 파일: `src/main.py`(목록 수집 실패·파싱 0건·의안 외 상한 초과 폐기를 집계해 `::warning`/`::error` 주석과 `GITHUB_STEP_SUMMARY` 표로 출력), `tests/test_run_summary.py` 또는 신규 `tests/test_source_report.py`, `README.md` `## 동작 방식`
- 보호 경로: 없음 (`src/notifier.py`·`src/state.py`는 건드리지 않는다)
- 종료 조건: 목록 수집 예외·파싱 0건·의안 외 소스 상한 초과 폐기가 각각 있을 때 해당 소스 key와 건수만 담은 주석과 실행 요약 행이 출력되고, 실행 결과(종료 코드·메일 발송·`seen`)는 변경 전과 같다는 것이 오프라인 테스트로 확인된다.
- 검증: `python -m pytest -q`, `python -m src.main --dry-run --no-llm`(오프라인에서 연결 실패가 나도 주석 출력 형식을 눈으로 확인; 메일·state 변경 없음)
- 메모:
  - 출처: HQ `products/law-rader.md` 3장 "장애 알림", `AGENTS.md` Lessons 2026-12-09(폐기가 로그에 묻혀 유실을 늦게 알았다), README 알려진 한계 "신규 상한 초과분"·"해외 IP 접속 제한". 의안 쪽 `_report_carry`(`src/main.py`)의 주석·요약 방식을 그대로 따른다.
  - 해외 IP 연결 실패(`ConnectTimeout`)는 평소에도 생기므로 `::warning`으로, 의안 외 상한 초과 `seen` 폐기는 유실이므로 `::error`로 둔다. 실행을 실패로 바꾸지 않는다(종료 코드 계약 유지, 전 소스 실패 가드는 기존 그대로).
  - 주석에는 소스 key·건수·예외 클래스 이름만 쓴다. 예외 메시지 전체·URL 쿼리·수신자·구독자 식별자는 쓰지 않는다(Hard boundaries).
  - 폐기 동작 자체(상한 밖 `seen` 처리)는 바꾸지 않는다. 바꾸는 것은 U4 결과를 본 다음 계획의 일이다.

## U4. 의안 외 소스의 신규 상한 초과 빈도 실측 (조사)

- 의존: 없음
- 파일: `docs/operations/source-cap-overflow.md`(신규)
- 보호 경로: 없음
- 종료 조건: 보존 기간 안의 모든 `monitor.yml` 로그에서 "비정상적 대량(상태 불일치 의심)" 경고와 소스별 신규 건수 최대치를 집계한 결과(기간, 발생 횟수, 소스별 최대 신규 건수, 상한 50 대비 여유)가 측정 명령과 함께 문서에 기록되어 있다.
- 검증: 문서에 적은 `gh api` 로그 수집·`grep` 명령을 다시 실행하면 같은 집계가 나온다. `python -m pytest -q`, `git diff --check`
- 메모:
  - 출처: README 알려진 한계 "신규 상한 초과분"(의안 외 소스는 50건 초과분을 상세 수집 없이 `seen` 처리), `AGENTS.md` Lessons 2026-12-09, `src/main.py`의 `elif len(new_posts) > cap` 분기.
  - 읽기 전용이다. 로그는 GitHub API로 내려받아 세션 임시 디렉터리에만 두고 저장소에 커밋하지 않는다(로그에 게시물 제목이 있을 수 있으므로 문서에는 건수·소스 key·날짜만 적는다).
  - 상한 초과가 실제로 있었다면 날짜·소스·건수를 적고, 누락분 보충 여부는 `## 결정 대기`로 올린다(보충 발송은 소유자 승인 작업, README "누락분 보충 발송").

## U5. 전 출처 정기 라이브 검증(`verify.yml` 주간 예약)

- 의존: 없음 (U1 이후가 읽기 좋음)
- 파일: `.github/workflows/verify.yml`(`schedule` 추가, 예약 실행 시 입력 기본값으로 전체 검증), `tests/test_verify_workflow.py`, `README.md` `## 소스 점검`
- 보호 경로: 있음 (`.github/**` — 구현·PR은 대기열, 병합은 소유자)
- 종료 조건: `verify.yml`에 주 1회 평일 `schedule`이 있고, 예약 실행에서는 캡처 모드가 꺼진 채 전체 출처를 검증한다는 것이 `tests/test_verify_workflow.py`의 워크플로 구조 테스트로 확인된다.
- 검증: `python -m pytest -q tests/test_verify_workflow.py`, `python -m pytest -q`
- 메모:
  - 출처: HQ `products/law-rader.md` 3장 "전 출처 실검증 + 장애 알림". 마지막 전체 검증은 2026-09-16(run `35074915921`)으로, 이후 3개월 가까이 전체 검증이 없다.
  - `verify.yml`은 메일을 보내지 않고 state를 바꾸지 않는다(워크플로 머리 주석). 실패(🟠·❌)는 job 실패로 드러나 GitHub 알림이 간다. 이것이 "장애 알림"의 최소 형태다.
  - `monitor.yml`과 같은 시각을 피한다(예: 월요일 UTC 9시 30분대, `monitor.yml`의 마지막 예약 `7 9 * * 1-5` 이후). 요청 빈도는 기존 `fetch.delay_sec`를 그대로 따른다.
  - 예약 실행에서 `inputs.*`는 비어 있으므로 `assembly_sample` 기본값 처리(빈 값 → 3)를 확인한다.
  - 이 단위 PR은 merge-gate가 막는다(소유자 병합). 대기열은 PR을 연 뒤 다른 단위를 계속한다.

## 결정 대기

1. **PIPC·회신사례의 "미검증" 표기 범위 (U1)**
   - 결정할 것: GitHub 러너 verify 1회 통과(2026-09-17)를 근거로 README·AGENTS.md의 "라이브 미검증" 표기를 "GitHub 러너에서 1회 확인됨"으로 낮춰도 되는가.
   - 추천: 낮춘다. 다만 "검증 완료"라고 쓰지 않고 날짜·run ID·확인 범위(목록·페이지네이션·본문 길이·첨부 다운로드 수)를 함께 적는다. 국내 IP 확인 여부는 따로 표기한다.
   - 근거: run `35171956642` 로그(위 근거 절). HQ `products/law-rader.md` 6장 "개인정보위 2개 출처 실검증" 항목이 이 기록으로 닫힐 수 있다.
   - 되돌리는 법: U1 PR revert(문서만 바뀜).
2. **정기 검증 주기 (U5)**
   - 결정할 것: `verify.yml` 예약 주기와 시각.
   - 추천: 주 1회 평일(월요일) `monitor.yml` 예약이 끝난 뒤. 공개 저장소라 Actions 비용이 없고 요청량은 출처당 목록 2페이지·상세 1~3건 수준이다.
   - 근거: HQ `products/law-rader.md` 3장, 마지막 전체 검증 2026-09-16.
   - 되돌리는 법: `schedule` 블록 삭제 PR.
3. **조사 단위에서 `verify.yml` 수동 실행 허용 여부**
   - 결정할 것: 로그가 만료되었거나 새 증거가 필요할 때, 에이전트가 조사 단위 중에 `verify.yml`을 `workflow_dispatch`로 돌려도 되는가(메일·state 변경 없는 읽기 전용 워크플로).
   - 추천: 허용. 이 계획은 허용을 전제로 하지 않는다(U1·U2·U4는 기존 run만 읽는다). 허용되면 다음 계획부터 쓴다.
   - 근거: `verify.yml` 머리 주석(메일·state 불변), `AGENTS.md` `## Autonomy`의 비가역 행위 목록에 해당하지 않음.
   - 되돌리는 법: 다음 계획에서 해당 단계를 빼면 된다.

## 다음 계획 후보

- 의안 외 소스의 상한 초과분 이월: U4에서 실제 초과가 확인되면, 의안 `deferred_new`(`src/carry_over.py`) 방식을 다른 소스에 넓힐지 검토. `src/state.py`·`state/**`를 건드리므로 보호 경로(소유자 병합). 근거: README 알려진 한계 "신규 상한 초과분", Lessons 2026-12-09.
- 소스별 연속 실패 추적과 경보: U3은 실행 단위만 본다. 여러 실행에 걸쳐 같은 소스가 계속 실패할 때 `::error`로 올리려면 실행 간 상태가 필요하다(`src/state.py`, 보호 경로). 근거: HQ `products/law-rader.md` 3장 "장애 알림".
- `pipc_notice` 고정 공지(오래된 게시일 글이 1페이지 상단에 섞임)가 신규 판정·페이지네이션 경계에 주는 영향 확인과 fixture 회귀 테스트(U1 관찰 기록 기반, 실제 HTML은 `verify.yml` 아티팩트로 다시 받아야 함 → 결정 대기 3).
- HQ 쪽 정리(이 저장소 밖): `products/law-rader.md`의 "테스트 63개, 워크플로 3개"·"구독자 관리: `MAIL_TO` 단일 목록" 등 낡은 서술은 HQ 주간 기록 W49 "소유자 확인" 항목으로 이미 올라가 있다.
