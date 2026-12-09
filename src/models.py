"""공통 데이터 모델."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

# 의안(계류의안) 소스의 key. 요약 경로(배치)와 메일 라벨이 이 값으로 갈리므로
# 여러 모듈이 같은 문자열을 각자 적어 두지 않도록 한 곳에 둔다(config.yaml 의 key 와 동일).
ASSEMBLY_SOURCE_KEY = "assembly_bill"

# 금감원 '세칙 제·개정 예고' 소스의 key(config.yaml 의 key 와 동일). 이 소스는 상세 페이지의
# 원문 4개 항목을 그대로 싣고 AI 요약을 쓰지 않는다 — 스크래퍼·요약·메일이 이 값으로 갈린다.
FSS_RULE_SOURCE_KEY = "fss_rule_amendment"
# 그 4개 항목의 메일 표시 제목(원문의 2·3·5·6 번호는 싣지 않는다). post.details 의 라벨이
# 곧 이 값이고, 이 순서가 메일 표시 순서다. 값(원문)은 손대지 않는다.
FSS_RULE_SECTION_TITLES = (
    "규정의 제개정 취지",
    "규정의 제개정 내용",
    "의견제출시한 (도착기준)",
    "접수부서 및 담당자 연락처",
)

# 금감원 '행정지도 예고' 소스의 key(config.yaml 의 key 와 동일). 세칙 예고와 같은 1~6번 양식의
# 상세에서 원문 4개 항목을 그대로 싣고 AI 요약을 쓰지 않는다.
FSS_ADMIN_GUIDANCE_SOURCE_KEY = "fss_admin_guidance"
# 그 4개 항목의 메일 표시 제목(원문의 2·3·5·6 번호는 싣지 않는다). 쓰임은 세칙 예고와 같다.
FSS_ADMIN_GUIDANCE_SECTION_TITLES = (
    "행정지도의 신규·변경·연장의 취지",
    "행정지도의 내용",
    "의견제출시한(도착기준)",
    "접수부서, 담당자, 전화번호, 팩스번호",
)

# 원문 항목 전용 소스 → 메일 표시 제목. 여기 있는 소스는 요약·발췌 대신 이 항목들만 싣는다.
FSS_SECTION_TITLES_BY_SOURCE = {
    FSS_RULE_SOURCE_KEY: FSS_RULE_SECTION_TITLES,
    FSS_ADMIN_GUIDANCE_SOURCE_KEY: FSS_ADMIN_GUIDANCE_SECTION_TITLES,
}


class ProposalContentStatus(str, Enum):
    """의안 '제안이유 및 주요내용'의 상태.

    **본문 없음과 수집 실패를 같은 것으로 취급하지 않는다.** 갓 접수된 의안은 원문이
    아직 공개되지 않아 본문이 비는 것이 정상이고, 그것을 장애로 세면 매 실행마다
    거짓 ERROR 가 쌓여 진짜 고장을 가린다. 반대로 셀렉터가 바뀌어 못 읽는 것을
    '아직 등록 안 됨'으로 보면 고장이 조용히 묻힌다.

    판정 규칙:
      UNKNOWN    아직 판정하지 않음(기본값). enrich 를 돌리지 않았거나 판정 전.
      AVAILABLE  제안이유 본문을 확보함(post.body 에 담김).
      PENDING    **정상 billInfo 응답인데 제안이유 섹션이 아직 없거나 비어 있음.**
                 = 아직 등록되지 않음. 응답 자체가 정상이라는 확인이 있어야만 쓴다.
      ERROR      네트워크·HTTP 오류, 마크업 변경, 정상 응답 구조 자체가 아님.

    라이브 확인(2026-08 Action #13): 제안이유가 등록되기 전에는 #prntsummary-sect 와
    pre#prntSummary 가 **아예 생성되지 않는다**. 그 응답도 HTTP 200 정상 심사정보
    HTML 이고 의안번호·제안일자·제안자는 정상적으로 들어 있다. 그래서 PENDING 은
    '정상 심사정보 뼈대가 온전한데 제안이유 섹션만 없거나 비어 있다'로 판정한다.

    반대로 섹션은 있는데 pre 만 없거나, 제안이유 표식은 있는데 예상 selector 가 없으면
    마크업이 바뀐 것이므로 ERROR 다 — 등록 대기로 넘기면 고장이 묻힌다.

    PENDING 은 '소관위 미확정', '문서 없음', '제안일이 오늘' 같은 정황으로 추정하지
    않는다 — 그런 조건은 등록 여부와 직접 관계가 없다.
    """

    UNKNOWN = "unknown"
    AVAILABLE = "available"
    PENDING = "pending"
    ERROR = "error"


@dataclass
class Attachment:
    """게시글 첨부파일."""

    filename: str
    url: str
    data: Optional[bytes] = None  # 다운로드 성공 시 채워짐

    @property
    def size(self) -> int:
        return len(self.data) if self.data else 0


@dataclass
class Post:
    """수집된 게시글 한 건."""

    source_key: str          # 소스 식별자 (config 의 key)
    source_name: str         # 사람이 읽는 소스 이름
    post_id: str             # 사이트 내 안정적인 고유 ID (신규 판별의 기준)
    title: str
    url: str                 # 상세 페이지 URL
    date: str = ""           # 게시일 문자열 (표시용)
    body: str = ""           # 상세 본문 텍스트 (enrich 단계에서 채움)
    # LLM 3줄 요약 (summarizer 단계에서 채움). 비어 있으면 메일에서 body 발췌로 대체.
    summary: list[str] = field(default_factory=list)
    attachments: list[Attachment] = field(default_factory=list)
    # 상세 페이지에서 그대로 뽑은 (라벨, 값) 항목. 원문 그대로이며 AI 생성물이 아니다.
    # 리스트 순서가 곧 메일 표시 순서. 비어 있으면(기본) 기존 summary/body 경로를 탄다.
    details: list[tuple[str, str]] = field(default_factory=list)
    # 의안 전용: '제안이유 및 주요내용'의 상태. 다른 소스에서는 UNKNOWN 으로 남는다.
    proposal_status: ProposalContentStatus = ProposalContentStatus.UNKNOWN
    # 판정 근거(로그·디버그용). 메일에는 싣지 않는다.
    proposal_note: str = ""
    # 의안 전용: 상세 수집 **시간예산 소진**으로 요청을 한 번도 보내지 못했는가.
    # proposal_status 는 기존 계약대로 ERROR 로 남고(4가지 상태는 그대로), 이 표시는
    # main 이 '다음 실행으로 이월'할지, 재조회 큐가 '시도 없음'으로 건너뛸지를 판단하는
    # 데만 쓴다. 연속실패 브레이커(전면 장애)로 막힌 경우는 False 다 — 장애는 이월하지
    # 않고 기존처럼 ERROR 로 발송한다.
    budget_skipped: bool = False

    @property
    def uid(self) -> str:
        """소스 간 충돌 없는 전역 고유 키."""
        return f"{self.source_key}:{self.post_id}"
