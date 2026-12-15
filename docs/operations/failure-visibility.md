# "장애 가시성" 측정 정의와 실측

- 작성: 2026-12-15 (계획 대기열, `docs/plans/source-reliability.md` U6)
- 근거: HQ `products/law-rader.md` § 헌장 v1.0.0 성공 지표 "장애 가시성(출처 장애·0건 파싱이 주석·정기 검증 실패로 드러나는 비율)". 헌장 표에는 측정 수단이 "미구축"으로 되어 있었다(계획 검토 9, 결정 대기 4).
- 이 문서는 정의를 정하고 한 기간을 잰다. 정의를 바꾸려면 이 문서를 고치는 PR을 연다(헌장 문구 자체는 HQ 헌장 개정 제안).

## 정의

**장애 가시성 = 분자 ÷ 분모** (기간을 날짜로 박아 잰다)

- **분모 — 출처 장애가 있었던 run 수.** 기간 안에 job이 실제로 돈 `monitor.yml` run 가운데, job 로그에 아래 신호가 하나 이상 있는 run.
  - 목록 수집 예외: `[<key>] 목록 수집 실패` (`src/main.py` `log.error`)
  - 목록 파싱 0건: `[<key>] HTTP 성공했으나 파싱 0건` (`log.warning`)
  - 의안 외 소스의 상한 초과 폐기: `[<key>] 신규 N건 — 비정상적 대량` 중 `<key>`가 `assembly_bill`이 아닌 것
- **분자 — 그중 화면에 드러난 run 수.** 분모 run 가운데 job의 check-run 주석(Actions 화면 Annotations)에 출처 장애 주석이 하나 이상 있는 run. 주석 제목: `목록 수집 실패`, `목록 파싱 0건`, `신규 상한 초과 폐기`, `과거분 보호장치` (U3, `src/main.py` `_report_sources`).
- 한 run에 소스 여러 개가 실패해도 1로 센다(run 단위). 소스 단위 비율이 필요하면 같은 자료로 `(run, key)` 쌍을 세면 된다.
- 정기 검증(`verify.yml` 주간 예약, U5)의 실패는 이 비율에 넣지 않고 따로 적는다: "기간 중 예약 verify run 수 / 그중 실패 수". U5가 병합되어 예약 run이 생긴 뒤부터 잰다.

로그는 보존 기간(90일)이 지나면 사라지므로 분모는 그 안에서만 다시 잴 수 있다. 주석은 check-run에 붙어 로그보다 오래 남는다.

## 실측 (2026-11-16 ~ 2026-12-14, run 생성 시각 UTC)

job이 실제로 돈 run 777개를 U3 병합 시각(PR #58, 2026-12-10 21:27 UTC) 앞뒤로 나눴다. `queued`로 멈춘 run 47273452499(로그 없음)와 `skipped` run은 뺐다.

| 기간 | run 수 | 분모(장애 run) | 분자(주석 run) | 장애 가시성 |
|---|---|---|---|---|
| A. 2026-11-16 00:00 ~ 2026-12-10 21:27 (U3 전) | 703 | 13 | 0 | **0%** (0/13) |
| B. 2026-12-10 21:27 ~ 2026-12-14 23:59 (U3 후) | 74 | 6 | 6 | **100%** (6/6) |

- A의 분자가 0인 것은 U3 전에는 출처 장애 주석이 없었기 때문이다(계획 U6 종료 조건대로 그대로 적는다).
- B의 6개 run: 48697603951, 48709023895, 48739919350, 49186232668, 49194575214, 49226474966. 5개는 해외 IP 연결 실패(`ConnectTimeout` 등, README 알려진 한계), 1개(48739919350)는 `pipc_notice` 상한 초과 폐기(`docs/operations/source-cap-overflow.md`).
- A의 13개 run: 43996938249, 44040099334, 44215324489, 44247268496, 44249032276, 44268618766, 45306413920, 45319065790, 45767769443, 47027212062, 47991784420, 48197694245, 48473362136. 모두 목록 수집 예외였고 파싱 0건은 기간 전체에 없었다.
- 정기 검증: 기간 중 예약 verify run 0개(U5 미병합).

B는 4일·74 run뿐이라 표본이 작다. 다음 측정은 U5 병합 뒤 4주 이상을 잡는다.

## 측정 명령

```bash
R=zetatech-a/LAW_RADER_KR
FROM=2026-11-16; TO=2026-12-14
# 1) run 목록 (--paginate 대신 page를 넘긴다)
for p in $(seq 1 10); do
  gh api "repos/$R/actions/workflows/monitor.yml/runs?per_page=100&page=$p&created=$FROM..$TO" \
    --jq '.workflow_runs[] | select(.conclusion!="skipped" and .conclusion!=null) | .id'
done > ids.txt
# 2) 분모: 로그에서 장애 신호가 있는 run (로그는 임시 디렉터리에만)
while read id; do
  gh api repos/$R/actions/runs/$id/logs > $id.zip && unzip -p $id.zip "0_*.txt" > $id.txt
  if grep -qE '\] (목록 수집 실패|HTTP 성공했으나 파싱 0건)|\[(fsc|fss|better|pipc)[a-z_]*\] 신규 [0-9]+건 — 비정상적 대량' $id.txt; then
    echo $id
  fi
done < ids.txt > denominator.txt
# 3) 분자: 분모 run 중 출처 장애 주석이 있는 run (check-run annotations API)
while read id; do
  for j in $(gh api repos/$R/actions/runs/$id/jobs --jq '.jobs[].id'); do
    gh api "repos/$R/check-runs/$j/annotations?per_page=100" --jq '.[].title'
  done | grep -qE '^(목록 수집 실패|목록 파싱 0건|신규 상한 초과 폐기|과거분 보호장치)$' && echo $id
done < denominator.txt > numerator.txt
wc -l denominator.txt numerator.txt
```

이 실측은 같은 신호를 내려받은 로그의 `##[warning]`·`##[error]` 줄로 셌고, 주석 API가 같은 값을 주는지는 B 기간 run 49226474966 하나로 확인했다(주석 6개, 모두 제목 `목록 수집 실패`).
