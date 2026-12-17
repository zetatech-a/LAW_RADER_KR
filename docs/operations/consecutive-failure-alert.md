# 소스별 연속 장애 경보: 방식 비교와 실측

- 작성: 2026-12-18 (계획 대기열, `docs/plans/scheduled-verify-evidence.md` U4)
- 근거: HQ `products/law-rader.md` 3장 "출처 신뢰성"(상, "전 출처 실검증 + 장애 알림"), 이전 계획 `docs/plans/boundary-and-misses.md` `## 다음 계획 후보` "소스별 연속 실패 추적과 경보", [`failure-visibility.md`](failure-visibility.md) 측정 명령(재사용)
- 이 문서는 조사 기록이다. 구현은 U5가 여기서 고른 방식과 임계값으로 한다. 로그는 세션 임시 경로에만 받았고 커밋하지 않았다(게시물 제목 포함).

## ① 소스별 최장 연속 실패 (2026-11-16 ~ 2026-12-14, run 생성 시각 UTC)

- 대상: `monitor.yml` run 가운데 job이 실제로 돈 777개(`failure-visibility.md`와 같은 집합: 성공 776 + 실패 1(46816697585, state push 거부). `skipped` 51개와 `queued`로 멈춘 47273452499는 뺐다). 첫 run 2026-11-16T00:07:43Z, 마지막 run 2026-12-14T09:07:58Z.
- 실패 정의: 그 run 로그에 `[<key>] 목록 수집 실패` 또는 `[<key>] HTTP 성공했으나 파싱 0건`이 있다. 시도 정의: `[<key>] 수집 시작`이 있다(11개 소스 모두 777/777 run에서 시도됨).
- 연속: run 생성 시각 순으로 같은 소스가 실패한 run이 이어진 수. 성공 1회로 0이 된다. 밤·주말 공백(18:07 → 다음 평일 09:07 KST)도 이어진 것으로 센다.
- 파싱 0건은 기간 전체에 0회였다. 실패는 모두 목록 수집 예외(해외 IP 연결 실패 `ConnectTimeout` 등)였다.

| 소스 | 시도 run | 실패 run | 최장 연속 | 시작 run | 끝 run | 연속 구간 길이 분포 |
|---|---|---|---|---|---|---|
| `fsc_press` | 777 | 9 | 1 | 43996938249 | 43996938249 | 1×9 |
| `fsc_legislation` | 777 | 12 | **2** | 44247268496 | 44249032276 | 1×10, 2×1 |
| `fss_press` | 777 | 5 | 1 | 44040099334 | 44040099334 | 1×5 |
| `fss_admin_guidance` | 777 | 5 | 1 | 44040099334 | 44040099334 | 1×5 |
| `fss_rule_amendment` | 777 | 4 | 1 | 44040099334 | 44040099334 | 1×4 |
| `fss_sanction` | 777 | 4 | 1 | 44040099334 | 44040099334 | 1×4 |
| `fss_mgmt_notice` | 777 | 4 | 1 | 44040099334 | 44040099334 | 1×4 |
| `pipc_notice` | 777 | 8 | 1 | 43996938249 | 43996938249 | 1×8 |
| `pipc_press` | 777 | 8 | 1 | 43996938249 | 43996938249 | 1×8 |
| `better_reply` | 777 | 8 | 1 | 43996938249 | 43996938249 | 1×8 |
| `assembly_bill` | 777 | 8 | 1 | 43996938249 | 43996938249 | 1×8 |

- 최장 연속이 1인 소스는 같은 길이의 구간이 여러 개라, 시작·끝 run은 그중 첫 구간이다.
- 유일한 2연속: `fsc_legislation` 2026-11-18 05:52Z(44247268496) → 06:07Z(44249032276). 같은 날 01:22Z(44215324489)·08:37Z(44268618766)에도 1회씩 실패했다(그 사이 run은 성공).
- 장애 run 18개(소스가 하나 이상 실패한 run)는 `failure-visibility.md`의 분모 19개에서 상한 초과 폐기 run 48739919350을 뺀 것과 같다.
- 실패는 두 묶음으로 함께 난다: `fsc.go.kr`·`better.fsc.go.kr`·`pipc.go.kr`·`open.assembly.go.kr` 6개 소스(같은 run에서 6개 동시 실패 8회)와 `fss.or.kr` 5개 소스(5개 동시 실패 4회). 러너 IP 단위의 일시 차단으로 보인다(README `## 알려진 한계` "해외 IP 접속 제한"과 같은 양상, 원인 확인은 아님).

재확인 명령(로그를 받은 임시 디렉터리에서):

```bash
# 2연속 구간 두 run과 그 앞뒤 성공 run
for id in 44215324489 44247268496 44249032276 44268618766; do
  printf '%s ' $id; grep -c '\[fsc_legislation\] 목록 수집 실패' $id.txt
done
# 기간 전체에서 파싱 0건이 없음
grep -l 'HTTP 성공했으나 파싱 0건' *.txt | wc -l   # 0
# 목록 수집 실패가 있는 run 수
grep -l '목록 수집 실패' *.txt | wc -l            # 18
```

run 목록과 로그는 `failure-visibility.md` `## 측정 명령`의 1)·2) 단계 그대로 받았다(`FROM=2026-11-16; TO=2026-12-14`). 연속 계산은 run을 `created_at` 순으로 정렬한 뒤 소스별로 위 정의를 적용했다(로그 보존 90일 안에서 다시 잴 수 있다).

## ② 실행 간 기억 방식 비교

`monitor.yml`은 매 run 새 러너에서 돈다. 연속을 세려면 앞 run의 결과를 어딘가에서 읽어야 한다.

| 방식 | 내용 | 보호 경로 | 비용 | 실패 시 동작 | 필요 권한 |
|---|---|---|---|---|---|
| A. `state/` 안 카운터 | `state/` 아래(예: `seen.json` 옆 별도 키·파일)에 소스별 연속 실패 수를 두고, 기존 "Commit updated state" 단계가 함께 커밋 | 있음(`src/state.py`, `state/**`) → 소유자 병합 | 코드 소량. 커밋은 카운터가 바뀌는 run(실패와 그 다음 회복 run)에만 늘어남(기간 중 장애 run 18개, 추가 커밋 수는 미측정) | 읽기 실패 → 0으로 보고 진행, 쓰기 실패 → 경보만 놓침. 기존 원자적 쓰기·`push_state.py` 경로를 그대로 탐 | 추가 없음(`contents: write` 기존) |
| B. 보호 경로 밖 별도 파일 | 예: `ops/source_health.json`을 워크플로가 커밋 | 파일 자체는 밖이지만 `monitor.yml`의 `git add state/`를 넓혀야 함(`.github/**`, 소유자 병합). `push_state.py`의 "state 커밋" 전제도 바꿔야 함 | A와 같고, 커밋 경로가 둘로 갈라짐 | A와 같음. state 커밋과 별도로 push하면 `remote branch advanced` 경합(2026-12-02 run 46816697585)이 늘 수 있음 | 추가 없음 |
| C. Actions API로 앞 run 조회 | run 시작 시 최근 `N-1`개 `monitor.yml` run의 check-run 주석(`목록 수집 실패`·`목록 파싱 0건`)을 읽어 연속을 계산 | 코드는 밖(`src/` 새 모듈). 단 `monitor.yml` `permissions`에 `actions: read`·`checks: read` 추가 필요(`.github/**`, 소유자 병합) | run당 API 호출 `1 + (N-1)×job 수`. 저장소 커밋 없음 | API 실패·속도 제한 → 경보 생략(fail-soft). 앞 run이 `skipped`·멈춤이면 건너뛰어야 함. U3(PR #58, 2026-12-10) 전 run에는 주석이 없음 | `actions: read`, `checks: read`(현재 `permissions`는 `contents: write`만이라 나머지는 없음) |
| D. Actions cache | `actions/cache`에 카운터 파일 저장 | `monitor.yml`(`.github/**`, 소유자 병합) | 작음 | 캐시는 7일 미사용 시 제거·용량 초과 시 축출되어 연속이 조용히 0으로 돌아갈 수 있음 | 추가 없음 |

- 어느 방식이든 소유자 병합이 하나는 필요하다(A·B는 보호 경로, C·D는 `.github/`).
- **추천: A.** 이미 원자적으로 쓰고 커밋 성공을 확인하는 단일 경로(`state/` + `push_state.py`)를 그대로 쓰고, 권한을 넓히지 않으며, API 속도 제한이나 캐시 축출 같은 조용한 0 초기화가 없다. 카운터는 `seen`과 분리된 키로 두어, 카운터 문제로 `seen` 판정이 바뀌지 않게 한다.
- C는 저장소 커밋이 없다는 장점이 있어 차선으로 둔다(A가 소유자 검토에서 막히면 C).

## ③ 임계값 N 추천

①의 분포에서 연속 구간 길이별로, 그 N이었다면 기간 중 경보가 몇 번 울렸을지(구간당 1회):

| N | 울렸을 경보 | 비고 |
|---|---|---|
| 1 | 74 | 지금의 `::warning`(U3)과 같은 수준 |
| 2 | 1 | `fsc_legislation` 2026-11-18 06:07Z |
| **3** | **0** | |
| 4 이상 | 0 | |

- **추천: N = 3.** 기간 중 해외 IP 일시 실패는 모두 2 run 이하로 끝났다. 3이면 4주 동안 오경보 0회이고, 평일 15분 간격이라 실제 장애는 약 45분(3 run) 안에 드러난다. N = 2는 위 1회를 울렸고 그 뒤 08:37Z까지 같은 소스가 간헐 실패했으므로 "진짜였을 수도 있는" 경보지만, 다음 run에 회복했다.
- 한계: 기간에 실제 장시간 장애가 0건이라, N = 3이 실제 장애를 늦지 않게 잡는지는 이 자료로 보이지 않는다(분포의 위쪽 꼬리가 없다). 밤·주말 공백을 이어 세므로, 18:07 KST 실패 2회 뒤 다음 날 첫 run 실패로 울릴 수 있다. 4주 재측정(U6)에서 다시 본다.

## ④ 경보를 누가 어떻게 보는가

- 지금(U3): 소스 실패는 job 주석 `::warning`과 실행 요약 표로만 나온다. 기간 중 로그에 `##[error]` 0개(예: 49226474966은 `##[warning]` 6개). 주석만으로는 run이 성공(초록)으로 끝난다.
- GitHub Actions 알림(공식 문서 [Notifications for workflow runs](https://docs.github.com/en/actions/concepts/workflows-and-actions/notifications-for-workflow-runs), 2026-12-18 확인):
  - "you'll receive a notification when any workflow runs that you've triggered have completed", 실패만 받도록 고를 수 있다("only when a workflow run has failed"). 이메일·웹 알림 설정이 켜져 있어야 한다.
  - 예약(`schedule`) 워크플로는 "sent to the user who initially created the workflow", cron을 다른 사람이 바꾸면 그 사람에게 간다.
  - `workflow_dispatch`에 대한 별도 문구는 없다. 기간의 실행 run 777개는 모두 `workflow_dispatch`(Cloudflare 스케줄러, README `## Cloudflare 예약 실행 설정`의 PAT)였고 `schedule` run 51개는 전부 `skipped`였다. 따라서 알림은 "실행한 사용자" = PAT 소유 계정에게 간다고 **추정**한다 `[미확인]`(문서에 dispatch 명시 없음, 실제 수신 확인 안 함).
  - 알림은 run 완료 상태(성공·실패)에 붙는다. **주석(`::error` 포함)은 run을 실패로 만들지 않으므로, 주석만으로는 알림이 가지 않는다.** 문서에 주석 알림 문구는 없다.
- 따라서 U5가 `::error`(제목 `연속 장애`)와 실행 요약 행만 내면, 사람이 Actions 화면을 열어야 보인다. 알림까지 가려면 선택지:

| 선택지 | 보는 사람 | 비고 |
|---|---|---|
| a. 주석·요약만 | Actions 화면을 연 사람 | 가장 안전. 알림 없음 |
| b. 연속 장애가 있으면 메일 발송·state 커밋이 **끝난 뒤** 마지막 단계에서 job을 실패로 끝냄 | PAT 소유 계정(실패 알림 설정 시) `[미확인]` | `AGENTS.md` "Never turn one source's timeout into a global failure"와 대조 필요: 발송·`seen` 처리에는 영향이 없어야 하고, N 미만의 일시 실패로는 실패하지 않는다. `monitor.yml` 변경이면 `.github/**` |
| c. 운영자에게 경보 메일 | 운영자 메일 | 새 발송 경로(`src/notifier.py`, 보호 경로). 실제 발송 시험은 하지 않았다 |
| d. Issue 자동 생성 | 저장소 watch 사용자 | `issues: write` 권한 추가(`.github/**`). 이번에 비교만 |

- 추천: U5는 a(주석·요약)로 구현하고, b를 쓸지는 소유자 결정으로 둔다(실패 표시가 운영 알림 의미를 바꾸므로).

## 다시 재는 법

`failure-visibility.md` `## 측정 명령` 1)·2) 단계로 run 목록과 로그를 임시 디렉터리에 받은 뒤, run을 `created_at` 순으로 놓고 소스별로 `[<key>] 수집 시작`이 있는 run 가운데 `[<key>] 목록 수집 실패`·`[<key>] HTTP 성공했으나 파싱 0건`이 이어진 수를 센다. 1)단계 jq에 `.created_at`을 함께 뽑아 정렬한다.
