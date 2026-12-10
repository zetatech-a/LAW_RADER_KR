# GitHub Actions 실행 시간 실측

- 작성: 2026-12-11 (계획 대기열, `docs/plans/source-reliability.md` U2)
- 목적: HQ `products/law-rader.md` 4장·6장의 "실행당 Actions 소요 시간 실측". **측정만 한다.** 비공개 전환·저장소 분리 판단은 HQ 결정 사안이라 권고는 쓰지 않는다.
- 측정 기간: 생성 시각(UTC) 2026-11-10 ~ 2026-12-09, **30일**(KST로 2026-11-10 09:07 첫 실행 ~ 2026-12-10 08:57 마지막 실행).
- 방법: 이미 끝난 run만 읽었다(워크플로 dispatch 없음). 저장소는 공개라 현재 과금은 0분이며, 아래 "과금 환산 분"은 비공개였다면 적용될 job 단위 올림 값이다.

## 두 가지 시간

| 이름 | 정의 | 용도 |
|---|---|---|
| job 실행 분 | jobs API의 job별 `completed_at − started_at` 합(초 단위, 분으로 환산) | 실제로 러너를 쓴 시간 |
| 과금 환산 분 | job마다 `max(1, ceil(job 분))`의 합, `conclusion=skipped` job 제외 | 비공개 저장소의 월 한도(2,000분) 대비 계산 |

run의 `run_started_at`~`updated_at`은 쓰지 않았다: `updated_at`이 실행 뒤에도 갱신돼(최대 41,881분으로 찍힌 run이 있음) 실행 시간을 나타내지 않는다.

## `monitor.yml` (15분 주기 운영 실행)

| 항목 | 값 |
|---|---|
| run 수(API `total_count`) | 873 — 완료 872, 미완료 1(`queued`로 멈춘 run 47273452499, 2026-12-04) |
| 실제 실행 run | 814 (`workflow_dispatch`, Cloudflare 예약 요청) — 성공 813, 실패 1 |
| 건너뛴 run | 58 (`schedule` 이벤트, job이 `skipped` — 과금 0) |
| 실행 run당 job 실행 분 | 중앙값 **1.02분**, p90 **1.82분**, 최대 **9.02분**(run 43778517315, 2026-11-16 09:07 KST) |
| 하루 첫 실행(UTC 00:0x = KST 09:0x) 22회 | 중앙값 **5.93분** (밤사이 쌓인 신규·의안 처리) |
| 30일 합계 | job 실행 분 **1,032.7분**, 과금 환산 **1,380분** (814 run 중 415 run이 1분을 넘어 2분 이상으로 올림) |
| 실행이 있는 날(27일) 하루 | run 수 중앙값 39(최대 41), job 실행 분 중앙값 45.0(최대 57.0), 과금 환산 중앙값 61(최대 73) |

## 기타 워크플로 (같은 30일)

| 워크플로 | run 수 | job 실행 분 합 | 과금 환산 분 합 | 비고 |
|---|---|---|---|---|
| `ci.yml` | 19 | 10.8 | 19 | push 8 · pull_request 11, 중앙값 0.57분 |
| `fallback-check.yml` | 6 | 3.3 | 6 | pull_request |
| `merge-gate.yml` | 11 | 1.4 | 10 | 2026-12-08 도입, `startup_failure` 1회(job 없음) |
| `merge-gate-rerun.yml` | 29 | 2.2 | 20 | 2026-12-08 도입, skipped 9회 |
| `verify.yml` | 0 | 0 | 0 | 기간 중 실행 없음 |
| **합계(기타)** | 65 | 17.7 | 55 | |

## 계산

- 30일 과금 환산 합계: `monitor.yml` 1,380 + 기타 55 = **1,435분**. 비공개 저장소 무료 한도 2,000분(HQ 제품 문서 4장 전제) 대비 **71.8%**.
- `monitor.yml`만: 1,380분 = 한도의 69.0%. job 실행 분(1,032.7분)과의 차이 347분(25%)은 job 단위 1분 올림에서 온다.
- 기간 30일 중 평일은 22일인데, 실행이 있는 KST 날짜는 27일이다(평일 밖 실행의 원인은 이 문서에서 확인하지 않았다). 평일 수가 많은 달이나 PR이 많은 달은 늘어난다. 기타 워크플로는 PR 수에 비례한다(이 기간 PR 활동은 2026-12-08~09에 몰림).

## 재현

로그가 아니라 run·job 메타데이터라 보존 기간(기본 90일, 2027-02-07경까지) 안에서는 같은 값이 나온다.

```bash
# run 목록 (워크플로마다, per_page=100으로 page=1..9)
gh api "repos/zetatech-a/LAW_RADER_KR/actions/workflows/monitor.yml/runs?created=2026-11-10..2026-12-09&per_page=100&page=1" \
  --jq '.total_count, (.workflow_runs[] | [.id, .event, .status, .conclusion, .created_at] | @tsv)'
# run별 job 시간
gh api "repos/zetatech-a/LAW_RADER_KR/actions/runs/<run_id>/jobs?per_page=100" \
  --jq '.jobs[] | [.name, .conclusion, .started_at, .completed_at] | @tsv'
```

집계: run마다 job (`completed_at − started_at`)을 더해 job 실행 분, `max(1, ceil(분))`을 더해 과금 환산 분(`skipped` job 제외). 중앙값·p90은 `status=completed`이고 `conclusion != skipped`인 run만으로 계산(p90은 정렬 후 0.9 위치에 가장 가까운 값). 수집 스크립트는 저장소에 커밋하지 않았다(계획 U2 메모).
