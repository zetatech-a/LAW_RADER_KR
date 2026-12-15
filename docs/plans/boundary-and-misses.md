# 계획: 목록 경계 회귀 방지와 월별 누락 기록

<!--
원본: zetatech-development-hq standards/plans/_template.md
위치: 제품 저장소 docs/plans/<slug>.md (slug는 영문 소문자·숫자·.-_)
작성: 에이전트(issue-to-pr 8절, HQ 수신함) 또는 본인. 게이트를 통과하면 자동 병합된다 (v3: 소유자 승인 불필요). 작성 절차: 회고 → 증거 → 방향 → 단위 → 독립 검토 (2026-12-09 계획 품질 계층 결정).
진행 상황은 이 파일이 아니라 병합된 PR의 plan-unit 표지로 센다. 바꾸려면 새 PR로 고치거나 새 계획을 연다.
-->

- 작성: 2026-12-15 (에이전트 초안, 계획 대기열 예약 실행 화 3회차)
- 목표: 2주 연속 누락·과거분 발송 사고를 낸 "목록 경계 판정"을 의안 외 10개 소스 모두에서 같은 회귀 테스트로 지키고, 헌장 지표 "누락 0건"을 로그 보존 기간(90일) 밖에서도 월별로 볼 수 있게 기록한다. 유료화 준비도 "법무"(상)의 첫 조사로 출처별 재배포 조건을 확인한다.
- 근거:
  - `AGENTS.md` `## Lessons` 2026-12-09(의안 66건 이상 유실), 2026-12-11(고정 공지가 매 페이지 반복돼 과거 PIPC 공지 50건 발송)
  - HQ `weekly/2026-W50.md` 구조화 후보(LAW): "반복: 목록 경계·백로그 판정 오류로 누락(12-09)·과거분 발송(12-11) → #63 backlog 가드로 1차 구조화. 추가 제안: 고정 공지가 매 페이지 반복되는 fixture를 전 소스 공통 회귀 테스트로"
  - 이전 계획 `docs/plans/source-reliability.md` `## 다음 계획 후보`("월별 누락 건수의 영속 기록", "`pipc_notice` 고정 공지 영향 확인과 fixture 회귀 테스트")
  - `docs/operations/source-cap-overflow.md`(source-reliability U4, PR #67 미병합 — 브랜치 `claude/law-u4-cap-overflow`): 2026-11-16~12-14 의안 외 상한 초과 1회(`pipc_notice` 51건, 경계 결함 원인)
  - HQ `products/law-rader.md` 3장 "법무"(우선순위 상, 출시 전 필수): "공공기관 게시물·첨부 재배포 범위"
  - 지난 4주 실패 workflow run: `monitor.yml` 1회(run 46816697585, 2026-12-02), 나머지는 `merge-gate`·`merge-gate-rerun`(리뷰 대기). 열린 Issue: 이번 실행의 단위 Issue #64·#66·#68뿐
- 성공 기준: 2027-01-31까지 의안 외 10개 소스 중 **10개**가 "고정 공지 반복" 회귀 테스트 케이스를 갖고(`python -m pytest -q tests/test_list_boundary_pinned.py`의 케이스 수), `docs/operations/missed-posts-monthly.md`에 2026-11·2026-12 두 달 행이 있으며, `docs/legal/source-redistribution.md`에 기관 5곳 행이 모두 있다(못 읽은 칸은 `[미확인]`과 사유).
- 중단 기준: U1에서 합성 목록 페이지를 만들 최소 마크업을 정하지 못한 소스(U1 표 ⑤가 빈 소스)가 3개 이상이면 U2 범위를 나머지 소스로 줄이고, 빠진 소스는 다음 계획 후보 "실제 목록 fixture"로 넘긴다. U4에서 출처 정책 페이지를 하나도 읽지 못하면(해외 IP 차단 등) U4를 "확인 불가 목록"으로 끝내고 다음 계획 후보로 넘긴다.
- 종료 조건: U1~U4의 `plan-unit` 표지를 단 PR이 모두 병합되어 있다.

## 이전 계획 회고

`docs/plans/source-reliability.md` (2026-12-09, 판정 시점 2026-12-15)

| 기준 | 판정 | 증거 |
|---|---|---|
| 종료 조건(U1~U6 병합) | **미달(진행 중)** | 병합: U1 #56·U2 #60·U3 #58. 열림: U4 #67·U6 #69(룰셋 없음, 다음 대기열 실행이 게이트 통과 후 병합), U5 #65(`.github/**`, 소유자 병합 필요) |
| 성공 기준(2026-12-31까지 U1~U4 병합, 11/11 출처 판정 기록) | **판단 불가(기한 전)** | `docs/verification/2026-09-verify-runs.md` 소스별 표 11행(11/11, run ID·head_sha 포함) 충족. U4 #67 미병합 |
| 중단 기준(2026-12-16까지 U1 미병합 / U4 의안 외 경고 0건) | 해당 없음 | U1은 2026-12-10 병합. U4 의안 외 경고 1건 |

- 남은 단위 U4·U5·U6은 이 계획으로 옮기지 않는다. 이전 계획에 남아 대기열이 계속 처리한다. 이 계획의 U3은 `source-reliability` U4의 집계 형식을 월 단위로 이어 쓴다.
- 배운 것: 측정 단위(U2·U4·U6)는 대기열 1회에 끝났다. 로그 777 run 내려받기·집계가 1분 안팎이었다. 측정 결과 상한 초과 1건도 실제 대량 신규가 아니라 경계 결함이었다. 그래서 이번 계획은 "경계 결함 재발 방지"를 앞에 둔다.

## 방향 메모

- 헌장: HQ `products/law-rader.md` § 헌장 v1.0.0
  - 사명(인용): "금융 규제 출처의 새 글을 **하나도 놓치지 않고** 빠르게, 본문·첨부·정확한 요약과 함께 실무자에게 전달하는 금융 규제 레이더. 개인 업무 도구에서 유료 구독 서비스로 전환한다."
  - 비목표(인용): "법률 자문·해석을 제공하지 않는다. AI 요약은 원문을 대체하지 않으며 면책 문구를 유지한다" · "수집기를 비공개로 돌리지 않는다. 유료 계층(구독자 관리·개인화·아카이브)만 비공개 저장소로 분리한다" · "가격·결제 방식은 베타 피드백 전에 정하지 않는다"
  - 성공 지표: 누락 0건(월) · 장애 가시성 · 유료화 준비도(3장 "상" 항목 완료 수/전체)
- 증거: 위 근거 절. 경계 판정 결함이 12-09(의안)·12-11(PIPC) 두 번 났고, 두 번 모두 고친 뒤에야 테스트가 생겼다(#62는 `tests/test_pipc.py`에만 고정 공지 회귀 테스트를 넣었다). "누락 0건"은 run 로그에서만 셀 수 있어 90일이 지나면 사라진다.

| 대안 | 움직이는 헌장 지표 | 기대효과 | 비용 | 위험 |
|---|---|---|---|---|
| **A. 경계 회귀 테스트 전 소스 확대 + 월별 누락 기록 + 재배포 조건 조사 (채택)** | 누락 0건(예방·측정), 유료화 준비도(법무 조사 착수) | 같은 결함의 세 번째 재발을 테스트가 막음. 누락을 월별로 남김 | 단위 4개, 모두 보호 경로 없음 | 낮음. U4는 출처 사이트 접속이 해외 IP에서 막힐 수 있음 |
| B. 의안 외 소스에도 상한 초과분 이월(`deferred_new`) | 누락 0건 | 상한 초과 유실을 구조적으로 막음 | `src/state.py` 보호 경로(소유자 병합) | 근거 약함: 4주 실측 1건, 원인은 경계 결함(`source-cap-overflow.md`) |
| C. 국내 IP 실행(self-hosted runner·국내 서버) | 누락 0건(해외 IP 건너뜀 제거), 장애 가시성 | `ConnectTimeout` 건너뜀 해소, PIPC 국내 확인 | 인프라·비용, 소유자 작업(배포) | 비가역 외부 작업이라 대기열이 할 수 없음. 건너뛴 글은 다음 회차에 잡혀 누락은 아님(README 알려진 한계) |

- 선택: A, 범위 모드 **선택 확장** — 사명("하나도 놓치지 않고")의 실제 사고 원인을 먼저 막고, 유료화 준비도에서 아직 0인 "법무"에 조사 1단위만 더한다. B는 근거가 쌓이면, C는 소유자 결정(결정 대기 2) 뒤.
- 성공 기준·중단 기준: 위 머리말.
- 위험한 전제:
  1. 의안 외 10개 소스가 모두 `BaseScraper.collect`의 같은 경계 로직을 쓴다 → **확인됨**(계획 검토 3): `def collect`는 `src/scrapers/base.py`에만 있고, 하위 클래스 `FscBoardScraper`·`FssBoardScraper`·`BetterReplyScraper`·`PipcBoardScraper`는 재정의하지 않으며, 호출 지점은 `src/main.py`의 `scraper.collect(` 하나다.
  2. 합성(synthetic) 목록 HTML(또는 `better_reply`의 JSON)로 소스별 파서를 통과시킬 수 있다 → 확인 안 됨. 소스마다 `_parse_list` 마크업이 다르다. **U1 조사**가 소스별 최소 마크업을 기록하고, 중단 기준이 이 전제에 걸린다.
  3. 출처 정책 페이지를 클라우드 세션에서 읽을 수 있다 → 해외 IP 차단 가능(README). U4 중단 기준.

## 의존 관계

- U1 → U2 (U2는 U1 표의 소스별 경계 경로·최소 마크업을 쓴다)
- U3 독립 (`source-reliability` U4 PR #67의 집계 형식을 쓰지만 차단 의존 아님)
- U4 독립

## U1. 의안 외 10개 소스의 목록 경계 판정 경로 점검 (조사)

- 의존: 없음
- 파일: `docs/verification/list-boundary-audit.md`(신규)
- 보호 경로: 없음
- 종료 조건: (경계 경로는 모두 `BaseScraper.collect`로 확인됨, 계획 검토 3. ①은 확인 열이다) 의안 외 10개 소스(`fsc_press`, `fsc_legislation`, `fss_press`, `fss_admin_guidance`, `fss_rule_amendment`, `fss_sanction`, `fss_mgmt_notice`, `better_reply`, `pipc_notice`, `pipc_press`) 각각에 대해 ① 경계 판정 경로(`BaseScraper.collect` 사용 여부, 아니면 `파일:함수`) ② 고정 공지·상단 공지 처리 위치 ③ `max_pages`·`list_limit` 설정값 ④ 기존 경계·고정 공지 테스트(`tests/파일::함수` 또는 "없음") ⑤ 합성 목록 페이지에 필요한 최소 마크업(선택자)이 적힌 10행 표가 문서에 있다.
- 검증: `python -m pytest -q`, `git diff --check`, 표의 `파일:함수`를 `grep -n`으로 대조
- 메모: 코드와 기존 fixture만 읽는다(라이브 사이트 접속 없음). 출처: Lessons 2026-12-11, `src/scrapers/base.py` `collect` 주석("경계 판정은 '이 페이지에서 처음 본 글'(new_on_page)만으로 한다").

## U2. "고정 공지 반복" 공통 회귀 테스트를 의안 외 10개 소스로

- 의존: U1
- 파일: `tests/test_list_boundary_pinned.py`(신규), 필요하면 `tests/fixtures/synthetic/`
- 보호 경로: 없음
- 종료 조건: `python -m pytest -q tests/test_list_boundary_pinned.py`가 의안 외 10개 소스 각각에 대해 "새 고정 공지가 모든 페이지 상단에 반복되고 나머지는 이미 본 글"인 합성 목록에서 ① 2페이지에서 경계에 도달하고(`reached_boundary=True`, 요청 페이지 2: 1페이지에는 새 고정 공지가 있어 경계가 아니고, 고정 공지를 뺀 2페이지 새 글이 모두 seen. `tests/test_pipc.py`의 `assert len(fetcher.requested) == 2`와 같다) ② 신규가 고정 공지 1건뿐인 케이스를 통과하며, `src/scrapers/base.py`의 경계 판정을 #62 이전(배치 전체 기준)으로 임시로 되돌리면 실패한다는 것을 PR 본문에 명령·출력으로 남긴다.
- 검증: `python -m pytest -q tests/test_list_boundary_pinned.py`, `python -m pytest -q`
- 메모: 네트워크 없이 가짜 `Fetcher`로 페이지를 돌려준다(`tests/test_pipc.py::test_collect_new_pinned_notice_does_not_sweep_old_posts_as_new` 방식). U1에서 공통 경로를 쓰지 않는 소스는 그 소스의 경로로 같은 성질을 테스트한다. 중단 기준(3개 이상이면 축소) 참고.

## U3. 월별 누락 기록 (2026-11·2026-12)

- 의존: 없음
- 파일: `docs/operations/missed-posts-monthly.md`(신규), `README.md` `## 알려진 한계`("신규 상한 초과분" 줄에 링크 1개)
- 보호 경로: 없음
- 종료 조건: 문서에 2026-11(2026-11-01~11-30)과 2026-12(2026-12-01~작성일 전날) 두 행이 있고, 각 행에 ① 의안 외 상한 초과 폐기 건수 ② 과거분 보호장치로 발송 없이 `seen` 처리한 건수 ③ 의안 보호장치 폐기 건수 ④ 해당 run ID 목록 ⑤ 집계 기간(시작일~종료일)이 있으며, 측정 명령과 "다음 달 행 추가 방법"이 함께 적혀 있다.
- 검증: `python -m pytest -q`, `git diff --check`, 2026-11-16~12-14 구간 값이 `docs/operations/source-cap-overflow.md`(PR #67 병합본, 미병합이면 브랜치 `claude/law-u4-cap-overflow`의 파일)와 같은지 대조
- 메모: 읽기 전용. 로그는 세션 임시 경로에만 두고 커밋하지 않는다(게시물 제목 포함). 로그 문구: `src/main.py`의 `비정상적 대량`, `과거분 보호장치 작동`, `의안 발송 누락(보호장치)`. 실제로 내려받지 못한 run만 "로그 만료"로 적는다(2026-12-15 기준 11-01은 44일 전이라 보존 90일 안).

## U4. 출처별 게시물·첨부 재배포 조건 조사 (조사, 법무)

- 의존: 없음
- 파일: `docs/legal/source-redistribution.md`(신규)
- 보호 경로: 없음
- 종료 조건: 11개 소스를 운영하는 기관 5곳(금융위원회 `fsc.go.kr`, 금융규제·법령해석포털 `better.fsc.go.kr`, 금융감독원 `fss.or.kr`, 개인정보보호위원회 `pipc.go.kr`, 국회 의안정보시스템·Open API)별로 저작권 정책·이용약관 페이지 URL과 확인일, 본문·첨부 재배포에 관한 문구 요지, 관련 법령 조문(법령명·조문·시행일, 국가법령정보센터 기준)이 표로 있고, 확인하지 못한 칸은 `[미확인]`과 사유(접속 실패·문구 없음)로 표시되어 있다.
- 검증: `python -m pytest -q`, `git diff --check`, 표의 조문 표기 형식(법령명 제N조, 시행일) 확인
- 메모:
  - 출처: HQ `products/law-rader.md` 3장 "법무"(상, "근거 조문은 검증 후 기재"), HQ `AGENTS.md`("Legal citations must include statute name, article pinpoint, and effective date; mark anything unverified as `[미확인]`").
  - 조사 기록이지 법률 판단이 아니다(헌장 비목표: 법률 자문 제공 안 함). 문서 머리에 "소유자·전문가 확인 전 결론 아님"을 적고, "재배포 가능" 같은 결론 대신 문구 요지와 근거만 남긴다.
  - 정책·약관 페이지만 읽는다(게시물 본문 수집 없음). 해외 IP 차단 등으로 못 읽은 기관은 `[미확인]`(중단 기준). 접속에 실패한 URL은 시도 시각(UTC)과 오류 종류(DNS·TLS·타임아웃·HTTP 코드)를 적는다. 조문을 국가법령정보센터에서 확인하지 못하면 그 조문 칸은 `[미확인]`으로 둔다(기억이나 2차 자료로 채우지 않는다).

## 계획 검토

2026-12-15. 맥락 없는 서브에이전트가 이 계획, 헌장 v1.0.0, HQ `standards/plans/review-rubric.md`만 받아 제품 → 일관성 → 엔지니어링 순으로 검토했다. 지적은 모두 인용이나 `grep`·`ls` 확인을 붙였다.

| 번호 | 분류 | 항목 | 지적 | 처리 |
|---|---|---|---|---|
| 1 | 기계적 | E3·K5 | U2 종료 조건 "요청 페이지 1"은 현재 코드와 다르다. 새 고정 공지가 있는 1페이지는 경계가 아니고 2페이지에서 판정된다(`base.py` `all(p.post_id in seen_ids for p in new_on_page)`, `tests/test_pipc.py` `len(fetcher.requested) == 2`) | "요청 페이지 2"로 정정 |
| 2 | 기계적 | K5 | `source-cap-overflow.md`·`failure-visibility.md`는 `main`에 없고 미병합 PR #67·#69 브랜치에만 있다 | 인용마다 PR 번호·미병합 표기, U3 대조 기준 명시 |
| 3 | 취향 | E1·P5 | 전제 1(공통 `collect`)은 이미 `grep`으로 답이 나와 중단 기준이 걸릴 수 없다 | 전제 1을 "확인됨"으로, 중단 기준을 "최소 마크업을 못 정한 소스 3개 이상"으로 바꿈. U1 ①은 확인 열로 둠 |
| 4 | 기계적 | K2 | 목표의 U4(재배포 조건)가 성공 기준에 없다 | 성공 기준에 기관 5곳 행 추가 |
| 5 | 기계적 | K3 | U3의 "로그가 남은 날부터"가 모호하다. 11-01도 보존 90일 안이다 | 기간을 2026-11-01~11-30으로 고정 |
| 6 | 취향 | E3 | U4는 클라우드 세션에서 기관 사이트를 읽어야 한다(`CLAUDE.md` "Live source verification needs domestic network access"). 일부만 읽힌 경우의 처리가 약하다 | U4 메모에 실패 URL의 시각·오류 종류 기록과 조문 미확인 처리 규칙 추가 |

- 전제 도전: 없음. 헌장 신호(C1~C6): 없음. 인용한 사명·비목표·지표는 헌장 원문과 같다.

## 결정 대기

1. **`pipc_notice` 2026-12-11 폐기 1건 보충 여부**는 `source-reliability` U4 PR #67의 결정 대기에 있다. 이 계획은 그 결정을 기다리지 않는다.
2. **국내 IP 실행 환경(대안 C)**
   - 결정할 것: self-hosted runner나 국내 서버 cron을 둘지.
   - 추천: 이 계획에서는 하지 않는다. 해외 IP 건너뜀은 다음 회차에 잡혀 누락이 아니고(README 알려진 한계), 장애 가시성 실측(`docs/operations/failure-visibility.md`)(PR #69)에서 화면에 드러난다. 유료 베타 전에 다시 본다.
   - 근거: `docs/operations/failure-visibility.md`(source-reliability U6, PR #69 미병합) B 기간 장애 run 6개 중 5개가 해외 IP 연결 실패.
   - 되돌리는 법: 다음 계획 후보에서 단위로 올린다.

## 다음 계획 후보

- 의안 외 소스 상한 초과분 이월(대안 B): U3 월별 기록에서 경계 결함이 아닌 상한 초과가 나오면 근거가 된다. `src/state.py` 보호 경로.
- 소스별 연속 실패 추적과 경보(이전 계획 후보 이어받음): 실행 간 상태가 필요해 `src/state.py` 보호 경로.
- 정기 verify 아티팩트(`debug/<key>_list.txt`)로 실제 목록 fixture 만들기: `source-reliability` U5 병합 뒤. 담당자 연락처 등 개인정보는 가짜 값으로 바꾼다(`AGENTS.md` Secrets and personal data).
- 법무 2단계: U4 결과로 이용약관·개인정보처리방침 초안 범위 정하기(유료화 준비도 "법무").
- 국내 IP 실행 환경(대안 C, 결정 대기 2).
