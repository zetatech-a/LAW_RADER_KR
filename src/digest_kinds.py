"""정리 메일에서 글을 나누는 기준: 소스와 제목의 정해 둔 낱말을 본다(AI·네트워크 없음).

낱말이 없으면 '그 밖'이다. 틀리게 나누느니 나누지 않는 쪽을 고른다. 제목만 보므로 규정의 상태를
판단한 것이 아니다. 확정됐는지는 원문에서 확인해야 한다.
"""
from __future__ import annotations

import re

from .deadlines import NOTICE_SOURCES
from .models import ASSEMBLY_SOURCE_KEY, Post

NOTICE = "의견을 받는 규정"
ENACTED = "시행·확정"
PLAN = "방안·가이드라인"
REPLY = "회신 사례"
SANCTION = "제재·공시"
BILL = "계류의안"
OTHER = "그 밖"

SANCTION_SOURCES = {"fss_sanction": "검사결과 제재", "fss_mgmt_notice": "경영유의사항 공시"}
_BY_SOURCE = {**dict.fromkeys(NOTICE_SOURCES, NOTICE), **dict.fromkeys(SANCTION_SOURCES, SANCTION),
              "better_reply": REPLY, ASSEMBLY_SOURCE_KEY: BILL}

# '시행세칙'·'시행령'은 규정의 이름이고 '시행 예정'·'시행 방안'은 아직 시행이 아니다.
_ENACTED = re.compile(
    r"시행(?!\s*(?:세칙|령|규칙|예정|방안|계획|착오)|\S{0,2}\s*(?:대비|앞두))|본회의\s*(?:통과|의결)|국회\s*통과|국무회의|의결|개정\s*완료|제정\s*완료"
    r"|(?<!신청 )(?<!접수 )개시|출시|(?:규제|기한|특례|완화|조치).{0,12}연장")
_PLAN = re.compile(
    r"방안|대책|가이드라인|안내서|모범규준|표준내부통제기준|로드맵|업무계획|사례집|추진|개편|개선|강화|정비|완화|확대"
    r"|협의체|협의회|간담회|점검회의|태스크포스|\bTF\b")
# 규정이나 감독 방향이 아닌 글(행사, 인사, 개별 회사 처분)
_ASIDE = re.compile(r"인사|동정|채용|시상식|캠페인|행사|기념|포상|봉사|해단식|개소식?\b|과징금|과태료")


def is_aside(post: Post) -> bool:
    return bool(_ASIDE.search(" ".join(post.title.split())))


def kind_of(post: Post, confirmed: str = "") -> str:
    """``confirmed`` 는 본문의 문구로 확인된 종류(src/phrases.py). 소스로 정해진 종류보다는 뒤다."""
    if kind := _BY_SOURCE.get(post.source_key):
        return kind
    title = " ".join(post.title.split())
    if is_aside(post):
        return OTHER
    if confirmed:
        return confirmed
    if _ENACTED.search(title):
        return ENACTED
    return PLAN if _PLAN.search(title) else OTHER
