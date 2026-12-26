"""글 제목에서 업권을 읽는다(정해 둔 낱말만 본다. AI·네트워크 없음).

읽지 못하면 빈 튜플을 돌려준다. 호출하는 쪽은 그런 글을 숨기지 말고 '업권을 읽지 못한
글'로 보여 줘야 한다. 규칙은 "틀리게 붙이느니 못 읽는 쪽"이다 — '은행'이 들어가도
혈액은행이나 학점은행은 은행업이 아니고, '보험'이 들어가도 건강보험은 보험업이 아니다.
"""
from __future__ import annotations

import re

from .models import Post

# 뒤에 오는 낱말 앞에 이것이 붙으면 그 업권이 아니다.
_NOT_BANK = ("저축", "한국", "혈액", "종자", "토지", "농지", "골수", "제대혈", "정자", "난자",
             "유전자", "유래물", "자원", "조직", "학점", "식품", "시간", "데이터")
_NOT_INSURANCE = ("건강", "의료", "고용", "산재", "보상", "요양", "연금", "사회", "예금", "무역",
                  "수출", "재해", "실업", "기술")


def _unless(prefixes: tuple[str, ...]) -> str:
    return "".join(rf"(?<!{p})" for p in prefixes)


# 화면에 나오는 순서이기도 하다.
_RULES: tuple[tuple[str, str], ...] = (
    # '대부'만으로는 읽지 않는다: '대부분', 국유재산 '대부료', '대부도'가 걸린다.
    ("대부", r"대부업|대부중개|대부이용|대부계약|대부채권|대부광고|대부[·ㆍ‧]?추심|(?:불법|미등록)\s?대부(?!분)"
            r"|불법\s?사금융|채권\s?추심|불법\s?추심"),
    ("은행", _unless(_NOT_BANK) + r"은행(?!나무)"),
    ("저축은행", r"저축은행"),
    ("상호금융", r"상호금융|신협|신용협동조합|새마을금고|산림조합|농업협동조합|수산업협동조합"
                r"|(?:농협|수협)(?!은행|생명|손해|손보|경제|금융지주)"),
    # '산업재해보상보험의 보험료징수'처럼 뒤에 다시 나오는 사회보험료도 뺀다.
    ("보험", _unless(_NOT_INSURANCE) + r"보험(?!료\s?징수)|생보사|손보사"),
    ("금융투자", r"금융투자|자본시장|증권|자산운용|집합투자|펀드|공매도|투자자문|투자일임|파생상품"
                r"|신탁업|투자신탁|부동산신탁|상장법인|상장회사|상장폐지|코스닥|코스피"),
    ("여신전문", r"여신전문|여전사|여전업|여전채|신용카드|카드사|카드업|카드대금|캐피탈|할부금융|시설대여"
                r"|신기술사업금융|신기술사업투자"),
    ("온라인투자연계금융", r"온라인투자연계|온투|P2P"),
    ("전자금융", r"전자금융|전금업|전자지급|간편결제|간편송금|선불전자|선불업|선불충전|오픈뱅킹|핀테크"),
    ("가상자산", r"가상자산|가상통화|암호자산|디지털자산|스테이블\s?코인|토큰증권"),
    ("개인정보", r"개인정보|개인신용정보|가명정보|마이데이터|영상정보처리"),
)
_COMPILED = tuple((name, re.compile(pattern)) for name, pattern in _RULES)

SECTORS: tuple[str, ...] = tuple(name for name, _ in _RULES)

# 상시 붙이는 업권: 제목에 업권 낱말이 없어도 소관이 정해진 소스.
_SOURCE_SECTORS = {"pipc_notice": ("개인정보",), "pipc_press": ("개인정보",)}


def classify(title: str) -> tuple[str, ...]:
    """제목에 나온 업권을 SECTORS 순서로 돌려준다. 한 글이 여러 업권일 수 있다."""
    text = " ".join((title or "").split())
    return tuple(name for name, pattern in _COMPILED if pattern.search(text))


def sectors_of(post: Post) -> tuple[str, ...]:
    """글의 업권: 제목에서 읽은 것과 소스에 정해진 것을 합쳐 SECTORS 순서로."""
    found = {*classify(post.title), *_SOURCE_SECTORS.get(post.source_key, ())}
    return tuple(s for s in SECTORS if s in found)
