# 의안 외 10개 소스의 목록 경계 판정 경로 점검

- 작성: 2026-12-16 (계획 대기열, `docs/plans/boundary-and-misses.md` U1)
- 목적: U2("고정 공지 반복" 공통 회귀 테스트)가 소스별로 어떤 경로를 테스트하고, 합성 목록 페이지를 어떻게 만들어야 하는지 정한다. **조사만 한다.** 코드 변경 없음.
- 방법: `main` 의 코드·테스트·fixture 만 읽었다(라이브 사이트 접속 없음). 표의 `파일:함수`·`파일:줄`은 작성 시점에 `grep -n` 으로 대조했다(아래 "대조 명령").
- 출처: `AGENTS.md` `## Lessons` 2026-12-11, `src/scrapers/base.py` `BaseScraper.collect` 주석("경계 판정은 '이 페이지에서 처음 본 글'(new_on_page)만으로 한다"), README "고정 공지와 경계 판정".

## 공통 사실 (10개 소스 모두)

- **경계 판정 경로는 하나다.** `src/main.py:280`(운영)·`:288`(기준선)의 `scraper.collect(` 가 유일한 호출 지점이고, `def collect` 는 `src/scrapers/base.py:130` `BaseScraper.collect` 에만 있다. 10개 소스의 스크래퍼 클래스 4개(`FscBoardScraper`·`FssBoardScraper`·`BetterReplyScraper`·`PipcBoardScraper`, 등록은 `src/scrapers/__init__.py` `_REGISTRY`)는 `collect` 를 재정의하지 않는다. 소스별로 다른 것은 페이지 하나를 `Post` 목록으로 바꾸는 부분(`_parse_list`, `better_reply` 는 `fetch_list`)뿐이다.
- **고정 공지 처리의 두 층.**
  1. 페이지 안: 각 파서가 같은 `post_id` 를 한 번만 담는다(파서 지역 변수 `seen`). 고정 공지 행을 따로 알아보는 코드(클래스 `notice`·'공지' 배지 판별 등)는 **어느 파서에도 없다.**
  2. 페이지 사이: `BaseScraper.collect` 가 `scanned_ids` 로 앞 페이지에서 본 글을 빼고(`new_on_page`), 경계는 `all(p.post_id in seen_ids for p in new_on_page)` 로 판정한다(`src/scrapers/base.py:172`). 반복되는 고정 공지는 1페이지에서 한 번 신규로 잡히고, 2페이지부터 경계 판정에 끼지 않는다.
  3. 경계 밖 안전망(경계 판정 자체는 아님): `src/main.py:401` `screen_backlog(...)`(`src/backlog_guard.py:111` `screen`)가 경계 미도달·신규 20건 초과일 때 게시일로 거른다. 기본 14일, `fss_sanction`·`better_reply` 는 90일.
- **설정값은 전역 하나다.** `config.yaml` `fetch.list_limit: 30`(28행)·`fetch.max_pages: 10`(31행)·`fetch.baseline_pages: 3`(34행)을 `src/config.py:490-492` 가 읽는다. 10개 소스 항목(`config.yaml` 184~254행)에 소스별 덮어쓰기 키는 없다(`max_new_per_run` 은 의안만, `src/main.py` `_source_new_cap`).
- **공통 경계 테스트(파서를 거치지 않음).** `tests/test_review_fixes.py` 의 `_PagedScraper` 는 `fetch_list` 를 가짜로 바꿔 `post_id` 문자열만 돌려준다. 그래서 아래 테스트는 10개 소스 공통 로직을 지키지만, 소스별 파서가 고정 공지 행을 실제로 어떻게 읽는지는 보지 않는다.
  - `tests/test_review_fixes.py::test_collect_stops_when_only_repeated_pinned_item_is_new` (12-11 사고 회귀)
  - `tests/test_review_fixes.py::test_collect_does_not_stop_on_pinned_seen`
  - `tests/test_review_fixes.py::test_collect_stops_when_no_progress`
  - `tests/test_backfill_unsee.py::test_collect_finds_unseen_ids_in_the_middle_of_the_list`

## 소스별 표

열: ① 경계 판정 경로 ② 고정 공지·상단 공지 처리 위치 ③ `max_pages`·`list_limit` ④ 기존 경계·고정 공지 테스트(실제 파서를 거치는 것) ⑤ 합성 목록 페이지 최소 마크업(이 마크업을 `fetcher.get`/`text` 가 돌려주면 파서가 `Post` 를 만든다).

| 소스 | ① 경계 경로 | ② 고정 공지 처리 위치 | ③ max_pages / list_limit | ④ 기존 테스트 (파서 경유) | ⑤ 합성 목록 최소 마크업 |
|---|---|---|---|---|---|
| `fsc_press` | `BaseScraper.collect` 사용 (`src/scrapers/fsc.py` `FscBoardScraper` 재정의 없음) | 페이지 안: `src/scrapers/fsc.py:FscBoardScraper._parse_list` 의 `seen`(post_id 중복 제거). 고정 공지 전용 처리 없음. 페이지 사이: `base.py:BaseScraper.collect` | 10 / 30 (전역) | 없음 (목록 파싱만: `tests/test_parsers.py::test_fsc_press_path_id_title_and_attachments`) | `<div class="subject"><a href="/no010101/{번호}" title="{제목}">{제목}</a></div>` 반복. ID=`path:{번호}`(`_extract_id`, 경로가 `list_url` 경로로 시작해야 함). 페이지: `?curPage={n}`(`PAGE_PARAM`) |
| `fsc_legislation` | `BaseScraper.collect` 사용 | `fsc.py:FscBoardScraper._parse_list` `seen` / `collect` | 10 / 30 | 없음 (목록 파싱만: `tests/test_parsers.py::test_fsc_legislation_noticeid_and_sibling_filename`) | `<div class="subject"><a href="/po040301/view?noticeId={번호}" title="{제목}">{제목}</a></div>`. ID=`noticeId:{번호}`. 페이지: `curPage` |
| `fss_press` | `BaseScraper.collect` 사용 (`src/scrapers/fss.py` `FssBoardScraper` 재정의 없음) | 페이지 안: `src/scrapers/fss.py:FssBoardScraper._parse_list` 의 `seen`. 고정 공지 전용 처리 없음. 페이지 사이: `collect` | 10 / 30 | 없음 (목록 파싱만: `tests/test_parsers.py::test_fss_title_link_board_nttid`) | `<table><tbody><tr><td class="title"><a href="/fss/bbs/B0000188/view.do?nttId={번호}&menuNo=200218">{제목}</a></td></tr>…</tbody></table>`. ID=`nttId:{번호}`(`_post_id`). 페이지: `pageIndex` |
| `fss_admin_guidance` | `BaseScraper.collect` 사용 | `fss.py:FssBoardScraper._parse_list` `seen` / `collect` | 10 / 30 | 없음 (목록 파싱 테스트도 없음. 상세 테스트만 `tests/test_fss_admin_guidance.py`) | `fss_press` 와 같은 표 구조, `<a href="/fss/job/admnPrvntc/view.do?seqno={번호}&menuNo=200491">`. ID=`seqno:{번호}` |
| `fss_rule_amendment` | `BaseScraper.collect` 사용 | `fss.py:FssBoardScraper._parse_list` `seen` / `collect` | 10 / 30 | 없음 (목록 파싱 테스트도 없음. 상세 테스트만 `tests/test_fss_rule_amendment.py`) | 같은 표 구조, `<a href="/fss/job/lrgRegItnPrvntc/view.do?lrgSlno={번호}&menuNo=200489">`. ID=`lrgSlno:{번호}` |
| `fss_sanction` | `BaseScraper.collect` 사용 | `fss.py:FssBoardScraper._parse_list` `seen` / `collect` | 10 / 30 | 없음 (목록 파싱만: `tests/test_parsers.py::test_fss_sanction_title_from_cell_and_examno_and_yyyymmdd`) | `<tr><td>{번호}</td><td>{회사명}</td><td><a href="/fss/job/openInfo/view.do?menuNo=200476&examMgmtNo={번호}&emOpenSeq=1">내용보기</a></td></tr>`. `td.title` 이 없어 `_primary_link`·`_text_title`(숫자·날짜가 아닌 첫 셀=제목). ID=`exam:{examMgmtNo}_{emOpenSeq}` |
| `fss_mgmt_notice` | `BaseScraper.collect` 사용 | `fss.py:FssBoardScraper._parse_list` `seen` / `collect` | 10 / 30 | 없음 (목록 파싱만: `tests/test_parsers.py::test_fss_mgmt_notice_file_download_detail`) | `<tr><td>{번호}</td><td>{회사명}</td><td><a href="/fss.hpdownload?path=/dtm/opn/&file={파일명}.pdf">내용보기</a></td></tr>`. ID=`file:{파일명}`(`_post_id` 의 `file` 키). 파일명이 행마다 달라야 함 |
| `better_reply` | `BaseScraper.collect` 사용 (`src/scrapers/better_fsc.py` `BetterReplyScraper` 는 `fetch_list` 만 재정의) | 페이지 안: `src/scrapers/better_fsc.py:BetterReplyScraper.fetch_list` 의 `seen`. 고정 공지 개념 없음(JSON 목록). 페이지 사이: `collect` | 10 / 30 (`length`=30, `start`=(page-1)×30) | 없음 (목록 파싱만: `tests/test_better_fsc.py` `_list_one` 계열, 예: `::test_unverified_pastreq_type_falls_back_to_list_url`) | HTML 아님. 가짜 fetcher 의 `post(url, data=payload, referer=…)` 가 `.json()` → `{"data": [{"dataIdx": {번호}, "title": "{제목}", "pastreqType": "법령해석", "replyRegDate": "2026-12-01"}, …]}` 를 돌려주고, 페이지는 `payload["start"] // payload["length"] + 1` 로 고른다. ID=`dataIdx:{번호}`(`_record_id`) |
| `pipc_notice` | `BaseScraper.collect` 사용 (`src/scrapers/pipc.py` `PipcBoardScraper` 재정의 없음) | 페이지 안: `src/scrapers/pipc.py:PipcBoardScraper._parse_list` 의 `seen`(nttId 중복 제거, 주석에 "상단 고정(공지) 글은 여러 페이지에 반복 노출"). 페이지 사이: `collect` | 10 / 30 | `tests/test_pipc.py::test_collect_new_pinned_notice_does_not_sweep_old_posts_as_new`(12-11 사고 재현, 요청 2페이지), `tests/test_pipc.py::test_collect_paginates_and_pinned_notices_are_not_duplicated`, `tests/test_pipc.py::test_collect_stops_when_page_param_is_ignored` | `<table><tbody><tr><td class="subject"><a href="/np/cop/bbs/selectBoardArticle.do?bbsId=BS061&mCode=C010010000&nttId={번호}">{제목}</a></td></tr>…`. 경로 끝이 `selectBoardArticle.do`, `nttId` 숫자, `bbsId` 가 `list_url` 과 같아야 함(`_article_link`). ID=`nttId:{번호}`. 페이지: `pageIndex` |
| `pipc_press` | `BaseScraper.collect` 사용 | `pipc.py:PipcBoardScraper._parse_list` `seen` / `collect` | 10 / 30 | 없음 (`pipc_notice` 와 같은 클래스지만 `collect` 테스트는 `pipc_notice` 설정으로만 돈다. 목록 파싱만: `tests/test_pipc.py::test_press_list_title_nttid_url_and_date`) | `pipc_notice` 와 같되 `bbsId=BS074&mCode=C020010000`. `ul/li` 구조도 받는다(`PRESS_LIST_HTML`) |

⑤가 빈 소스: **0개** (계획 중단 기준 "3개 이상" 해당 없음). 10개 모두 기존 테스트에 쓰인 마크업에서 최소 형태를 뽑을 수 있었다. `fss_admin_guidance`·`fss_rule_amendment` 는 목록 파싱 테스트가 없어 ⑤를 `FssBoardScraper._parse_list`·`_post_id`(`_ID_KEYS = ("nttId", "seqno", "lrgSlno")`)와 상세 fixture URL(`tests/test_fss_admin_guidance.py:40`, `tests/test_fss_rule_amendment.py:31`)에서 정했다. 실제 목록 HTML 과 같은지는 확인하지 않았다(라이브 접속 없음).

## U2에 주는 메모

- 실제 파서를 거치는 고정 공지 회귀 테스트는 지금 `pipc_notice` 하나뿐이다. 나머지 9개는 공통 로직 테스트(`_PagedScraper`)로만 지켜진다. U2는 위 ⑤ 마크업으로 소스별 `collect` 를 돌리면 된다.
- 가짜 fetcher 모양:
  - HTML 게시판 8개(`fsc_*`·`fss_*`·`pipc_*`): `get(url, referer=None)` 과 `text(resp)`. 페이지 번호는 URL 쿼리(`curPage` 또는 `pageIndex`, 1페이지는 파라미터 없음 — `BaseScraper._list_page_url`)에서 읽는다. `tests/test_pipc.py` `_ListFetcher` 가 그 예다(쿼리 키만 바꾸면 된다).
  - `better_reply`: `post(url, *, data=…, referer=…)`. `tests/test_better_fsc.py` `_Fetcher` 는 페이지를 구분하지 않으므로 `start` 를 읽는 새 가짜가 필요하다.
- 빈 페이지(목록 끝)를 돌려주면 `BaseScraper.fetch_list` 가 1회 재시도하고 `debug/` 에 덤프를 쓴다(`_dump_debug`). U2의 "2페이지에서 경계" 시나리오는 빈 페이지에 닿지 않지만, 목록 끝 케이스를 넣으면 `monkeypatch.chdir(tmp_path)` 가 필요하다.
- `list_limit`(30)보다 한 페이지 행이 많으면 `fetch_list` 가 앞 30건만 쓴다. 합성 페이지는 고정 공지 포함 30행 이하로 만든다.
- 되돌림 확인용 "#62 이전 판정"은 `all(p.post_id in seen_ids for p in batch)` 이다(현재 `new_on_page`, PR #62 `src/scrapers/base.py` diff에서 확인).

## 관찰 (변경 없음)

- 고정 공지가 실제로 어느 게시판 목록에 있는지는 `pipc_notice` 만 근거가 있다(`docs/verification/2026-09-verify-runs.md` 관찰, 2026-12-11 사고). 나머지 9개 소스의 실제 목록에 고정 공지 행이 있는지는 코드·fixture로 알 수 없다 `[미확인]`(실제 목록 fixture는 계획의 다음 계획 후보).
- `better_reply` 는 오프셋 페이지네이션이라, 두 요청 사이에 새 글이 들어오면 1페이지 마지막 글이 2페이지 첫머리에 다시 나온다. 이것은 고정 공지 반복과 같은 모양이고 같은 `new_on_page` 판정으로 처리된다.
- `FssBoardScraper._post_id` 는 `nttId`·`seqno`·`lrgSlno`·`examMgmtNo`·`file` 이 모두 없으면 `url:{경로}` 로 떨어진다. 이 경우 한 페이지의 모든 행이 같은 ID가 되어 1건으로 접히고, 2페이지도 같은 ID라 `collect` 가 "진전 없음"으로 멈춘다. 마크업 개편으로 ID 키가 바뀌면 신규가 조용히 1건으로 줄 수 있다는 뜻이다. 이번 단위 범위 밖이라 기록만 한다.

## 대조 명령

```bash
grep -n "def collect" -r src                       # src/scrapers/base.py:130 하나
grep -n "scraper.collect(" src/main.py             # 280, 288
grep -n "class .*Scraper\|def _parse_list\|def fetch_list\|def _post_id\|def _record_id\|def _article_link\|def _extract_id\|PAGE_PARAM =" \
  src/scrapers/fsc.py src/scrapers/fss.py src/scrapers/better_fsc.py src/scrapers/pipc.py src/scrapers/base.py
grep -n "new_on_page" src/scrapers/base.py
grep -n "list_limit\|max_pages\|baseline_pages" config.yaml src/config.py
grep -n "def test_collect" tests/test_review_fixes.py tests/test_pipc.py tests/test_backfill_unsee.py
grep -n "screen_backlog(" src/main.py; grep -n "^def screen" src/backlog_guard.py
```
