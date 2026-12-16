# 계획: 정기 검증 결과로 출처 신뢰성 근거 쌓기와 연속 장애 알림

<!--
원본: zetatech-development-hq standards/plans/_template.md
위치: 제품 저장소 docs/plans/<slug>.md (slug는 영문 소문자·숫자·.-_)
작성: 에이전트(issue-to-pr 8절, HQ 수신함) 또는 본인. 게이트를 통과하면 자동 병합된다 (v3: 소유자 승인 불필요). 작성 절차: 회고 → 증거 → 방향 → 단위 → 독립 검토 (2026-12-09 계획 품질 계층 결정).
진행 상황은 이 파일이 아니라 병합된 PR의 plan-unit 표지로 센다. 바꾸려면 새 PR로 고치거나 새 계획을 연다.
-->

- 작성: 2026-12-16 (에이전트 초안, 계획 대기열 예약 실행)
- 목표: 2026-12-15에 생긴 주간 예약 검증(`verify.yml`, 매주 월 09:37 UTC)의 결과를 아티팩트 보존 기간(7일) 밖에 남기고, 그 실행이 받은 실제 목록 마크업으로 목록 파서 회귀 테스트를 만든다. 같은 소스가 여러 실행에 걸쳐 계속 실패할 때 "연속 장애"로 드러나게 설계·구현한다. 유료화 준비도 "출처 신뢰성"(상: "전 출처 실검증 + 장애 알림") 가운데 두 조각(정기 실검증 기록, 장애 알림)을 다룬다. 국내 IP 실검증(HQ 6장 미완료 "개인정보위 2개 출처 실검증 … 국내 IP 확인 없음")은 이 계획에서 다루지 않는다(다음 계획 후보).
- 근거:
  - HQ `products/law-rader.md` § 헌장 v1.0.0 성공 지표 "장애 가시성", 3장 "출처 신뢰성"(우선순위 상, 유료화 수준 "전 출처 실검증 + 장애 알림")
  - `source-reliability` U5 PR #65(2026-12-15 병합): `.github/workflows/verify.yml`에 `cron: "37 9 * * 1"` 추가, 아티팩트 `verify-results`(`debug/`, `verify_report.txt` 등) `retention-days: 7`. 예약 실행은 아직 0회(2026-12-16 조회: 최근 verify run은 2026-10-21 `workflow_dispatch` 39526780308)
  - `docs/operations/failure-visibility.md`(source-reliability U6, PR #69): "B는 4일·74 run뿐이라 표본이 작다. 다음 측정은 U5 병합 뒤 4주 이상을 잡는다", "정기 검증: 기간 중 예약 verify run 0개"
  - 이전 계획 `docs/plans/boundary-and-misses.md` `## 다음 계획 후보`: "정기 verify 아티팩트(`debug/<key>_list.txt`)로 실제 목록 fixture 만들기: `source-reliability` U5 병합 뒤", "소스별 연속 실패 추적과 경보"
  - 목록 원본 덤프는 **파싱 0건일 때만** 남는다: `src/scrapers/base.py` `fetch_list`의 `if not posts: … self._dump_debug("list", html)`(계획 검토 4). `scripts/verify_sources.py` 머리 주석 "목록 원본 HTML 을 debug/<key>_list.txt 로 덤프"는 실제 동작과 다르다. `tests/fixtures/` 아래 실제 목록 페이지 fixture는 0개(`find tests/fixtures -iname '*list*'` 결과 없음). `tests/test_parsers.py`는 "라이브 HTML 구조를 압축한 … 최소 HTML"(2026-07 캡처 기준)
  - README `## 알려진 한계` "금감원 세칙 제·개정 예고 상세": "현재 `main` 코드로 돌린 라이브 검증은 아직 없습니다"
  - 지난 4주(2026-11-18~) 실패 run 12개: `merge-gate` 8·`merge-gate-rerun` 3·`monitor.yml` 1(run 46816697585, 2026-12-02, `Commit updated state` 단계의 `remote branch advanced; refusing unsafe push` — 신규 0건 회차, 누락 없음). 열린 Issue 0개(2026-12-16 조회)
  - HQ `weekly/2026-W50.md` 구조화 후보(LAW)는 "고정 공지 fixture 공통 회귀 테스트"로, `boundary-and-misses` U2가 이미 다룬다
- 성공 기준: 2027-01-31까지 `docs/verification/scheduled-verify-log.md`에 `event=schedule`인 `verify.yml` run **4개** 이상(2026-12-21·12-28·2027-01-04·01-11 예정) 각각의 11개 소스 판정(✅/🟠/❌, run ID·head SHA)이 있다.
- 중단 기준: 2026-12-29까지 `event=schedule`인 `verify.yml` run이 0개면(예약이 돌지 않음) U2에 원인을 적고 U3·U6의 방향을 다시 본다. 첫 예약 run에서 목록 ❌(연결 실패)가 HTML 9개 소스 중 5개 이상이면 U3 범위를 목록 ✅ 소스로 줄이고, 국내 IP 실행(`docs/plans/boundary-and-misses.md` 결정 대기 2)을 다음 계획 후보 맨 앞으로 올린다.
- 종료 조건: U1~U6의 `plan-unit` 표지를 단 PR이 모두 병합되어 있다.

## 이전 계획 회고

`docs/plans/boundary-and-misses.md` (2026-12-15, 판정 시점 2026-12-16)

| 기준 | 판정 | 증거 |
|---|---|---|
| 종료 조건(U1~U4 병합) | **판단 불가(진행 중)** | 병합 0. 이번 대기열 실행에서 U1·U3 PR 작업 중, U2는 U1 대기, U4 미착수. 작성 하루 뒤 판정이라 진척을 말할 수 없다 |
| 성공 기준(2027-01-31까지 고정 공지 회귀 테스트 10/10, 월별 누락 2개월 행, 재배포 조건 기관 5곳) | **판단 불가(기한 전)** | 현재 0/10(`tests/test_list_boundary_pinned.py` 없음), `docs/operations/missed-posts-monthly.md` 없음, `docs/legal/` 없음 |
| 중단 기준(U1 최소 마크업 미확정 소스 3개 이상 / U4 정책 페이지 0개) | 해당 없음 | U1·U4 결과 전 |

- 남은 단위는 이 계획으로 옮기지 않는다. `docs/plans/boundary-and-misses.md` U1~U4는 그 계획에 남아 대기열이 계속 처리한다.
- 그 전 계획 `docs/plans/source-reliability.md`는 2026-12-15에 U4(#67)·U6(#69)·U5(#65)가 병합되어 6단위가 모두 병합되었다(종료 조건 달성). 성공 기준(2026-12-31까지 U1~U4 병합, 11/11 출처 판정 기록)도 달성.
- 이 계획이 `boundary-and-misses`와 겹치지 않게 한 선: 그 계획 U2는 **합성** 목록으로 경계 판정을 지키고, 이 계획 U3은 **실제** 목록 마크업으로 목록 파서(`_parse_list`)를 지킨다. 그 계획 U3은 월별 누락 건수를, 이 계획 U6은 장애 가시성 비율을 잰다.

## 방향 메모

- 헌장: HQ `products/law-rader.md` § 헌장 v1.0.0
  - 사명(인용): "금융 규제 출처의 새 글을 **하나도 놓치지 않고** 빠르게, 본문·첨부·정확한 요약과 함께 실무자에게 전달하는 금융 규제 레이더. 개인 업무 도구에서 유료 구독 서비스로 전환한다."
  - 비목표(인용): "법률 자문·해석을 제공하지 않는다. AI 요약은 원문을 대체하지 않으며 면책 문구를 유지한다" · "수집기를 비공개로 돌리지 않는다. 유료 계층(구독자 관리·개인화·아카이브)만 비공개 저장소로 분리한다" · "가격·결제 방식은 베타 피드백 전에 정하지 않는다"
  - 성공 지표: 누락 0건(월) · 장애 가시성("출처 장애·0건 파싱이 Actions 주석이나 정기 검증 실패로 드러나는 비율") · 유료화 준비도(3장 "상" 항목 완료 수/전체: 구독자 관리·발송·출처 신뢰성·법무 4개)
- 증거: 위 근거 절. 요약하면 (1) 정기 검증은 이제 매주 돌지만 결과는 7일 뒤 사라진다. (2) 목록 파서 테스트에 실제 목록 마크업이 하나도 없고, 지금 코드로는 성공한 목록의 원본이 아티팩트에 남지도 않는다. (3) 장애 주석(#58)은 실행 단위라, 같은 소스가 며칠째 실패해도 "연속"으로는 드러나지 않는다. (4) 장애 가시성 실측 B 구간은 4일·74 run(장애 run 6개)이라 다시 재야 한다.

| 대안 | 움직이는 헌장 지표 | 기대효과 | 비용 | 위험 |
|---|---|---|---|---|
| **A. 정기 검증 기록 + 실제 목록 fixture + 연속 장애 알림 (채택)** | 장애 가시성, 유료화 준비도("출처 신뢰성" 상), 누락 0건(파서 회귀 예방) | 주간 검증이 남는 근거가 되고, 사이트 개편으로 목록 파싱이 깨지면 테스트와 연속 장애 경보로 드러남 | 단위 6개. 보호 경로는 U5 하나(가능성, `src/state.py`, 소유자 병합) | 중간. 예약 run이 실제로 도는지, 해외 IP에서 몇 소스가 닿는지가 미확인(U2) |
| B. 유료화 준비도 "발송": 전용 발송 도메인 + 발송 서비스 | 유료화 준비도(발송 상) | 대량 구독 시 도달률 | `src/notifier.py` 보호 경로, DNS·서비스 가입(비가역 외부 작업, 소유자) | 근거 약함: 지난 4주 발송 실패 run 0개(실패 run은 상태 push 1건뿐). 베타 전에는 수신자 5명(2026-12-02 로그 "수신자 5명") |
| C. 유료화 준비도 "구독자 관리": 유료 계층 저장소 경계 설계(어떤 모듈이 비공개로 가는가) | 유료화 준비도(구독자 관리 상) | 베타 준비의 구조 결정 | 설계 문서 1~2단위, 결정은 HQ `decisions/`(소유자 확정) | 유료 계층 코드가 아직 없어 설계가 추측이 됨. 비목표("수집기를 비공개로 돌리지 않는다")와 경계를 잘못 그으면 헌장 위반 |

- 선택: A, 범위 모드 **선택 확장** — `source-reliability`가 만든 측정 수단(U3 주석, U5 예약 검증, U6 정의)을 "남는 기록"과 "연속 장애 경보"로 한 걸음 넓힌다. 헌장 유료화 준비도 3장 "출처 신뢰성"의 문구("전 출처 실검증 + 장애 알림")에 바로 대응한다. B는 발송 실패 근거가 생기거나 베타 일정이 잡히면, C는 소유자가 HQ 6장 "유료 계층 저장소 구조 설계"를 시작할 때(다음 계획 후보).
- 성공 기준·중단 기준: 위 머리말.
- 위험한 전제:
  1. 주간 예약 `verify.yml`이 실제로 돈다(첫 예정 2026-12-21 09:37 UTC) → **확인 안 됨**. 예약 run은 아직 0회다. **U2**가 첫 run으로 확인하고, 중단 기준이 이 전제에 걸린다(날짜에 묶여 있어 지금 확인할 수 없다).
  2. 아티팩트에 성공한 목록의 원본이 남는다 → **반증됨**(계획 검토 4). 덤프는 파싱 0건일 때만 남는다. **U1**이 `scripts/verify_sources.py` 경로에서만 성공한 목록 원본도 남기게 고친다. U1이 2026-12-21 전에 병합되면 첫 예약 run부터 원본이 남는다.
  3. 해외 IP 러너에서 대부분의 소스 목록이 열린다 → 부분 확인. README "해외 IP 접속 제한": `fsc.go.kr`·`better.fsc.go.kr`·`open.assembly.go.kr`은 시간대에 따라 안 열림, `fss.or.kr` 5개는 안정. U2가 소스별로 기록하고, 중단 기준(❌ 5개 이상)이 걸린다.
  4. 아티팩트의 목록 HTML을 개인정보 없이 fixture로 줄일 수 있다 → 확인 안 됨. 담당자 연락처가 있으면 가짜 값으로 바꾼다(`AGENTS.md` "Replace real personal contact details in captured fixtures with fake values"). U3에서 소스별로 확인한다.
  5. 연속 장애를 실행 간에 기억하려면 상태가 필요하다 → `src/state.py`·`state/**`는 보호 경로(`.github/merge-gate.json`). U4가 보호 경로 밖 대안(예: Actions API 조회)까지 비교하고, U5는 U4가 고른 방식으로 구현한다.

## 의존 관계

- U1 → U3, U2 → U3 (U3은 U1이 남기는 목록 원본과 U2가 확인한 소스별 목록 판정을 쓴다)
- U2 독립 (착수 조건: 예약 run 1개 이상)
- U4 → U5 (U5는 U4가 고른 방식·임계값을 구현한다)
- U6 독립, 단 측정 기간이 끝난 2027-01-12 이후에만 착수한다
- 열린 소유자 병합 PR이 현재 0개라 보호 경로 단위(U5)를 뒤에 두는 순서 제약은 없다. 지금 바로 할 수 있는 에이전트 병합 단위 U1·U4를 앞에 둔다

## U1. 검증 실행에서 성공한 목록의 원본도 남기기

- 의존: 없음
- 파일: `scripts/verify_sources.py`, 필요하면 `src/scrapers/base.py`(기본값이 꺼진 옵션만), `tests/test_verify_sources.py`, README `## 소스 점검 (파서가 깨졌을 때)`
- 보호 경로: 없음
- 종료 조건: `BaseScraper.fetch_list`를 쓰는 HTML 9개 소스(`fsc_press`, `fsc_legislation`, `fss_press`, `fss_admin_guidance`, `fss_rule_amendment`, `fss_sanction`, `fss_mgmt_notice`, `pipc_notice`, `pipc_press`)에 대해 `scripts/verify_sources.py`가 목록 1페이지를 성공적으로 파싱해도 `debug/<key>_list.txt`에 원본을 남긴다는 것과, 같은 스크레이퍼를 `src/main.py` 경로(운영 `monitor.yml`)로 돌리면 성공한 목록은 덤프하지 않는다(기존 동작 그대로)는 것을 테스트가 확인한다. `scripts/verify_sources.py` 머리 주석이 실제 동작과 맞다.
- 검증: `python -m pytest -q tests/test_verify_sources.py`, `python -m pytest -q`, `git diff --check`
- 메모:
  - 출처: 계획 검토 4(`src/scrapers/base.py` `fetch_list`), 이전 계획 `다음 계획 후보` "정기 verify 아티팩트(`debug/<key>_list.txt`)로 실제 목록 fixture 만들기".
  - 요청 수는 늘리지 않는다(이미 받은 HTML을 파일로 쓰기만). 테스트는 가짜 `Fetcher`로 하고 네트워크를 쓰지 않는다.
  - `verify.yml`(`.github/**`, 소유자 병합)은 건드리지 않는다. 아티팩트 경로에 `debug/`가 이미 있다.
  - JSON 목록 소스 `better_reply`(`src/scrapers/better_fsc.py` `fetch_list`)·`assembly_bill`(`src/scrapers/assembly.py` `fetch_list`)은 이 계획 범위 밖(다음 계획 후보).

## U2. 예약 검증 run 결과 기록 (조사)

- 의존: 없음 (착수 조건: `event=schedule`인 `verify.yml` run이 하나 이상 있음. 첫 예정 2026-12-21 09:37 UTC)
- 파일: `docs/verification/scheduled-verify-log.md`(신규), README `## 알려진 한계` "PIPC 두 소스 라이브 확인 범위" 줄에 링크 1개(결과가 바뀐 경우만)
- 보호 경로: 없음
- 종료 조건: 문서에 착수 시점까지의 `event=schedule` run 전부(1개 이상)의 run ID·생성 시각(UTC)·head SHA와, run마다 11개 소스(위 9개 + `better_reply`, `assembly_bill`) 각각의 ① 판정(✅/🟠/❌) ② 목록 건수 ③ 페이지네이션 결과 ④ 본문 길이·첨부 개수 ⑤ 아티팩트에 `debug/<key>_list.txt`가 있는지가 적힌 11행 표가 있고, "다음 run 행 추가 방법"(명령 포함)이 함께 적혀 있다.
- 검증: `python -m pytest -q`, `git diff --check`, 표의 run ID를 `gh api repos/zetatech-a/LAW_RADER_KR/actions/runs/<id> --jq .event`로 대조(`schedule`)
- 메모:
  - 출처: `source-reliability` U5(#65), `docs/operations/failure-visibility.md` "정기 검증" 줄.
  - 읽기 전용: `gh api .../actions/runs/<id>/logs`와 `.../artifacts`를 세션 임시 경로에만 받는다. 아티팩트 원본(HTML·로그)은 커밋하지 않는다(게시물 제목·상세 페이지 연락처 포함 가능). 판정 표는 로그의 `verify_report` 출력으로도 채울 수 있다(로그 보존 90일).
  - 착수 시점에 예약 run이 없으면 이 단위를 건너뛰고 다른 단위를 고른다. `verify.yml`을 수동 실행해 대신하지 않는다(전제 1은 "예약이 도는가"이므로).
  - 2026-12-29까지 예약 run이 0개면, 워크플로 상태(`gh api repos/zetatech-a/LAW_RADER_KR/actions/workflows/verify.yml --jq .state`)를 확인해 원인을 이 문서에 적는다(중단 기준).

## U3. 실제 목록 마크업 fixture로 목록 파서 회귀 테스트

- 의존: U1, U2
- 파일: `tests/fixtures/live_list/<key>.html`(신규, 소스당 1개), `tests/test_live_list_fixtures.py`(신규), `tests/fixtures/README.md`(출처 run·치환 기록)
- 보호 경로: 없음
- 종료 조건: HTML 9개 소스 중 U1 병합 뒤 예약 run에서 목록 ✅이고 `debug/<key>_list.txt`가 있는 소스 각각에 대해 `python -m pytest -q tests/test_live_list_fixtures.py`가 그 소스의 실제 목록 fixture로 ① `_parse_list` 결과 1건 이상 ② 돌려받은 모든 `Post`의 `post_id`·`title`·`url`이 비어 있지 않음 ③ 돌려받은 모든 `Post`의 `date`가 비어 있지 않음을 확인하는 케이스를 갖고, 빠진 소스는 `tests/fixtures/README.md`에 사유(❌·🟠·원본 없음)와 함께 적혀 있다.
- 검증: `python -m pytest -q tests/test_live_list_fixtures.py`, `python -m pytest -q`, `git diff --check`
- 메모:
  - 출처: 이전 계획 `다음 계획 후보` "정기 verify 아티팩트로 실제 목록 fixture 만들기", `tests/test_parsers.py` 머리 주석(2026-07 캡처 기반 압축 HTML).
  - 아티팩트는 7일 뒤 사라지므로, 착수 시점의 가장 최근 예약 run 아티팩트를 쓰고 어느 run인지 `tests/fixtures/README.md`에 적는다. U1 병합 뒤 예약 run이 아직 없으면 이 단위를 건너뛴다.
  - fixture는 목록 표·페이지네이션 부분만 남기고 줄인다(머리·바닥·스크립트 제거). 담당자 이름·연락처·이메일이 있으면 가짜 값으로 바꾼다. 원본 HAR·쿠키는 넣지 않는다(`AGENTS.md` Secrets and personal data).
  - `boundary-and-misses` U2의 합성 fixture와 겹치지 않는다. 그 단위가 병합되어 있으면, 그 합성 마크업이 실제 fixture와 같은 선택자를 쓰는지 한 줄로 대조해 PR에 적는다.

## U4. 연속 장애 경보 방식 비교와 실측 (조사)

- 의존: 없음
- 파일: `docs/operations/consecutive-failure-alert.md`(신규)
- 보호 경로: 없음
- 종료 조건: 문서에 ① 2026-11-16~2026-12-14 `monitor.yml` run(`failure-visibility.md` 측정과 같은 집합)에서 소스별 **최장 연속 실패 run 수와 그 시작·끝 run ID**(목록 수집 실패·파싱 0건 기준) 11행 표 ② 연속 장애를 실행 간에 기억하는 방식 3개 이상(예: `state/` 안 카운터, 보호 경로 밖 별도 파일, Actions API로 최근 run 주석 조회)을 보호 경로 여부·비용·실패 시 동작(fail-soft인가)·필요 권한으로 비교한 표 ③ 임계값 N의 추천과 그 근거(①의 분포에서 해외 IP 일시 실패를 몇 run까지 정상으로 볼지), 그리고 그 N이면 ① 기간에 경보가 몇 번 울렸을지 ④ 경보를 누가 어떻게 보게 되는지(GitHub Actions 실패 알림의 수신자 규칙은 공식 문서 URL과 확인일, 확인 못 하면 `[미확인]`)가 있다.
- 검증: `python -m pytest -q`, `git diff --check`, ①의 run ID 몇 개를 로그 grep으로 재확인한 명령을 문서에 남김
- 메모:
  - 출처: HQ `products/law-rader.md` 3장 "출처 신뢰성"("장애 알림"), 이전 계획 `다음 계획 후보` "소스별 연속 실패 추적과 경보", `docs/operations/failure-visibility.md` 측정 명령(재사용).
  - 읽기 전용. 로그는 세션 임시 경로에만 두고 커밋하지 않는다. 로그 보존(90일) 안이므로 2026-11-16부터 다시 받을 수 있다.
  - 이메일로 운영자에게 알리는 방식은 비교만 한다(새 발송 경로는 `src/notifier.py` 보호 경로이며, 실제 발송 시험은 하지 않는다).

## U5. 소스별 연속 실패 경보 구현

- 의존: U4
- 파일: U4가 고른 방식에 따른다. `state/` 카운터 방식이면 `src/state.py`, `src/main.py`(`_report_sources` 주변), `tests/test_source_report.py`·`tests/test_state.py`, README `## 동작 방식`·`## 주요 설정값`
- 보호 경로: 있음 가능성 높음(`src/state.py`·`state/**`·`config.yaml`이면 구현·PR은 대기열, 병합은 소유자)
- 종료 조건: 같은 소스의 목록 수집 실패·파싱 0건이 U4의 임계값 N회 연속이면 그 실행에서 `::error` 주석(제목 `연속 장애`)과 실행 요약 행이 나오고, 한 번이라도 성공하면 카운터가 0으로 돌아가며, 비활성(`enabled: false`)·`--only`로 제외된 소스는 세지 않는다는 것을 테스트가 확인한다. 카운터 저장·조회가 실패해도 메일 발송과 `seen` 처리는 기존과 같다(fail-soft)는 테스트가 있다.
- 검증: `python -m pytest -q`, `python -m src.main --dry-run --no-llm`(오프라인에서 돌 수 없으면 `실행 확인: 테스트로 대체 (<사유>)`), `git diff --check`
- 메모: 출처: U4 결과. AGENTS.md "Respect `enabled: false` and `--only`", "Connection failures are isolated per source … Never turn one source's timeout into a global failure"(경보 때문에 job 전체를 실패시키는 방식은 U4가 이 규칙과 대조한 뒤에만 고른다). 설정 키를 새로 만들면 `AGENTS.md`·README 같은 PR에서 갱신.

## U6. 장애 가시성 4주 재측정과 예약 검증 기록 보강 (2026-12-15~2027-01-11)

- 의존: 없음 (착수 조건: 2027-01-12 이후)
- 파일: `docs/operations/failure-visibility.md`(실측 표에 C 행 추가), `docs/verification/scheduled-verify-log.md`(빠진 예약 run 행 추가, U2 병합 뒤)
- 보호 경로: 없음
- 종료 조건: `failure-visibility.md` 실측 표에 C 행(2026-12-15 00:00 ~ 2027-01-11 23:59 UTC, run 수·분모·분자·비율과 분모 run ID 목록)이 있고, "정기 검증" 줄에 같은 기간의 예약 verify run 수와 그중 실패 수(run ID 포함)가 적혀 있으며, `scheduled-verify-log.md`에 같은 기간의 예약 run이 모두 행으로 있다(성공 기준의 4개).
- 검증: `python -m pytest -q`, `git diff --check`, 문서의 측정 명령을 기간만 바꿔 다시 돌린 출력과 표 값 대조
- 메모: 출처: `failure-visibility.md` "다음 측정은 U5 병합 뒤 4주 이상을 잡는다". 정의는 바꾸지 않는다(바꾸려면 그 문서를 고치는 별도 PR). U5가 병합되어 `연속 장애` 주석이 생겼으면 분자 주석 제목 목록에 넣을지는 정의 변경이므로 하지 않고 따로 센다. 예약 run 행은 아티팩트가 지났으면 로그(90일)의 검증 출력으로 채우고, ⑤ 칸은 "아티팩트 만료"로 적는다.

## 계획 검토

2026-12-16. 이 실행 환경에는 서브에이전트(Agent) 도구가 없어, 같은 세션에서 대화 맥락 없이 새로 띄운 headless Claude Code(`claude -p`, 읽기 도구만 허용)에게 이 계획 파일, 헌장(HQ `products/law-rader.md` § 헌장), HQ `standards/plans/review-rubric.md` 세 경로만 주어 제품 → 일관성 → 엔지니어링 순으로 검토시켰다. 지적 7건과 헌장 신호 1건 모두 인용이나 `grep` 확인을 붙였고, 4번은 작성자가 `src/scrapers/base.py`를 다시 읽어 확인했다. 아래 단위 번호는 수정 뒤 번호다(검토 당시 U1~U5 → 지금 U2~U6, 새 U1 추가).

| 번호 | 분류 | 항목 | 지적 | 처리 |
|---|---|---|---|---|
| 1 | 취향 | P1 | 연속 장애는 실제 연속 실패 사례 없이 구조상 빈틈만 근거로 한다. U4 ①에서 임계 이상 소스가 없을 때 U5를 보류하는 조건이 없다 | U5는 조건 없이 둔다: 헌장 3장 "출처 신뢰성" 유료화 수준 문구가 "장애 알림"을 요구하고, 12-11 사고처럼 사이트 변경은 예고 없이 온다. 대신 U4 ③에 "그 N이면 ① 기간에 경보가 몇 번 울렸을지"를 넣어 소유자가 U5 PR에서 판단할 근거를 남긴다 |
| 2 | 취향 | P5·K2 | 성공 기준이 첫 run 1개 기록(U1)만으로 채워져 "7일 밖에 남긴다"는 목표를 재지 못한다 | 성공 기준을 "예약 run 4개 이상"으로 올리고, U6이 같은 기간의 빠진 run 행을 채우게 했다 |
| 3 | 기계적 | K2 | 목표의 "출처 신뢰성의 남은 두 조각"은 HQ 6장 미완료 "국내 IP 확인 없음"을 빠뜨린다 | 목표 문구를 "두 조각(정기 실검증 기록, 장애 알림) … 국내 IP 실검증은 다루지 않는다"로 고침 |
| 4 | 전제 도전 | K5·E1 | `debug/<key>_list.txt`는 목록 파싱 0건일 때만 생긴다(`src/scrapers/base.py` `if not posts: … self._dump_debug("list", html)`, `better_fsc.py`·`assembly.py`도 같음). `verify_sources.py`의 머리 주석은 실제와 다르다. 따라서 옛 U2(지금 U3)는 fixture 없이 끝날 수 있다 | 보수적 변형으로 진행: 전제 2를 "반증됨"으로 고치고, 운영 경로는 그대로 둔 채 `scripts/verify_sources.py` 경로에서만 성공한 목록 원본을 남기는 새 U1(에이전트 병합, 보호 경로 없음)을 넣고 U3을 그 뒤로 미뤘다. 결정 대기 1 |
| 5 | 기계적 | K5 | `better_reply`(JSON POST)·`assembly_bill`(Open API JSON)은 `_parse_list` HTML 파서가 아니다 | U1·U3 범위를 `BaseScraper.fetch_list`를 쓰는 HTML 9개 소스로 명시, JSON 두 소스는 다음 계획 후보 |
| 6 | 기계적 | K5 | 방향 메모 "4일·6 run"은 문서의 "4일·74 run"과 다르다 | "4일·74 run(장애 run 6개)"으로 고침 |
| 7 | 기계적 | K3 | 옛 U2 ③ "fixture의 행 수"가 무엇인지 모호하다(고정 공지·머리 행) | "돌려받은 모든 `Post`의 `date`가 비어 있지 않음"으로 바꿈 |

- 헌장 신호: **C3 후보** — 헌장 성공 지표 "장애 가시성"의 데이터 출처 칸이 "측정 수단 미구축: `source-reliability` U3·U5"인데, 정의와 실측은 이미 `docs/operations/failure-visibility.md`(PR #69)에 있다. 이 실행은 HQ PR을 열지 않으므로 `## 결정 대기` 3(`헌장`)에 올린다. 계획은 현행 헌장대로 진행한다.
- 지적 없음으로 본 관점: P2·P3·P4·P6(대안 B·C는 다른 방향이고 지표와 연결됨), K1(비목표와 충돌 없음), K4(`boundary-and-misses`와의 경계 명시), E2(단위 크기), E3(`--dry-run` 대체 문구), E4(소유자 병합 단위 1개), E5(fail-soft·제외 소스·원본 미커밋).

## 결정 대기

1. **검증 경로에서 성공한 목록 원본 저장(U1, 계획 검토 4)**
   - 결정할 것: `scripts/verify_sources.py` 실행에서만 성공한 목록 1페이지 원본을 `debug/<key>_list.txt`로 남겨 7일 보존 아티팩트에 올릴지.
   - 추천: 한다. 요청 수는 같고, 운영 `monitor.yml` 경로의 동작은 테스트로 고정한다. 아티팩트는 저장소 Actions 화면에서만 받을 수 있고 7일 뒤 지워진다(공개 저장소라 누구나 받을 수 있다는 점은 기존 0건 덤프와 같다).
   - 근거: `src/scrapers/base.py` `fetch_list`(0건일 때만 덤프), `tests/fixtures/`에 실제 목록 fixture 0개.
   - 되돌리는 법: `hold` 라벨로 U1 PR을 막거나, 병합 뒤 되돌리기 PR. 그러면 U3은 "원본 없음"으로 끝난다.
2. **연속 장애 경보 채널(U4·U5)**
   - 결정할 것: `::error` 주석·실행 요약만 둘지, 운영자 메일(새 발송 경로, `src/notifier.py` 보호 경로)이나 job 실패 알림까지 쓸지.
   - 추천: U5는 `::error` 주석과 실행 요약까지만 구현한다. 메일·job 실패는 U4 비교표를 본 뒤 소유자가 정한다(AGENTS.md "Never turn one source's timeout into a global failure").
   - 근거: U4 종료 조건 ②·④.
   - 되돌리는 법: U5 PR에서 방식을 바꾸거나 다음 계획 단위로 올린다.
3. **[헌장] "장애 가시성" 데이터 출처 칸 갱신 (C3 후보)**
   - 결정할 것: HQ `products/law-rader.md` § 헌장 성공 지표 표의 "장애 가시성" 데이터 출처를 "측정 수단 미구축: `source-reliability` U3·U5"에서 "`monitor.yml` check-run 주석, 주간 예약 `verify.yml`, 정의·실측 LAW_RADER_KR `docs/operations/failure-visibility.md`"로 바꿀지. "누락 0건" 줄의 "측정 수단 보강은 계획 `source-reliability` U3·U4"도 같은 이유로 낡았다(두 단위 병합 완료, `docs/operations/source-cap-overflow.md`).
   - 추천: 바꾼다(버전 1.0.1, 지표 정의는 그대로 두고 출처 칸만 갱신). 대안: 유지(낡은 문구 남음) / 지표 제거(근거 없음).
   - 근거: `source-reliability` U3 #58·U4 #67·U5 #65·U6 #69 병합(2026-12-10~15).
   - 열린 계획에 미치는 영향: 없음(이 계획과 `boundary-and-misses`는 현행 지표 정의로 잰다).
   - 되돌리는 법: 헌장 개정 PR을 닫거나 되돌린다. 이 실행은 HQ PR을 열지 않았다(계획 대기열 지시: 헌장 신호는 `결정 대기`로).

## 다음 계획 후보

- 국내 IP 실행 환경(`docs/plans/boundary-and-misses.md` 결정 대기 2)과 PIPC 국내 IP 실검증(HQ 6장 미완료): U2에서 해외 IP 목록 ❌가 많으면 근거가 된다. 비가역 외부 작업(러너·서버 배포)이라 소유자 결정.
- JSON 목록 소스(`better_reply`, `assembly_bill`)의 실제 응답 fixture: U1 방식을 JSON 응답으로 넓힌다. 의안 Open API 응답에 개인정보가 있는지 먼저 본다.
- 유료 계층 저장소 경계 설계(대안 C): HQ `products/law-rader.md` 6장 미완료 "유료 계층 저장소 구조 설계 (decisions/ 기록)". 결정 기록은 HQ `decisions/`(소유자 확정).
- 전용 발송 도메인·발송 서비스(대안 B): 발송 실패 근거가 생기거나 베타 일정이 잡힐 때. `src/notifier.py` 보호 경로, 가입·DNS는 소유자 작업.
- 의안 상세 재조회 큐에 오래 남은 `PENDING` 항목 기준: 2026-12-02 run 46816697585 로그에 "오래 남은 항목 6건(가장 오래된 등록 2026-10-23…) — 자동 삭제하지 않습니다", 재조회 시도 횟수 최대 379회. 설계상 경고이나(README "상세 재조회 큐") 재조회 요청 수(Network etiquette)와 함께 볼 만하다.
- 의안 외 소스 상한 초과분 이월(`boundary-and-misses` 다음 계획 후보 이어받음): 그 계획 U3 월별 기록이 근거.
