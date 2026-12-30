"""글 제목과 본문에서 업권을 읽는다(정해 둔 낱말만 본다. AI·네트워크 없음).

읽지 못하면 빈 튜플을 돌려준다. 호출하는 쪽은 그런 글을 숨기지 말고 '업권을 읽지 못한
글'로 보여 줘야 한다. 규칙은 "틀리게 붙이느니 못 읽는 쪽"이다 — '은행'이 들어가도
혈액은행이나 학점은행은 은행업이 아니고, '보험'이 들어가도 건강보험은 보험업이 아니다.

본문에서 읽은 업권(``read``)은 "본문에 적힌 이름"일 뿐이다. 그 업권에 적용된다는 뜻이 아니므로
이름이 든 문구를 함께 돌려준다. 법령·부서·협회 이름과 참석자·담당자·첨부 자리는 보지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .models import ASSEMBLY_SOURCE_KEY, Post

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


# --- 본문 -------------------------------------------------------------------

TITLE, SOURCE, BODY = "title", "source", "body"
QUOTE_CHARS = 40
_BODY_CHARS = 6000      # 뒤쪽은 붙임·통계표·용어 설명이 많다
HEAD_CHARS = 400        # 이 안에 한 번 나오면 글의 대상으로 본다
MIN_TIMES = 3           # 그 뒤에서는 이만큼 되풀이되어야 한다

# 여기부터 글 끝까지는 담당자·첨부다.
_TAIL = re.compile(r"첨부\s?파일\s?(?:\(\s?\d|목록)|담당\s?부서|담당자\s?(?:[:：()>☎]|연락)|<\s?책임자|\(책임자\)|문의처|자료\s?문의")
# 참석자·장소 줄. 줄바꿈이 낱말 중간에도 있어, 다음 항목 기호까지(없으면 정해 둔 길이만큼) 뺀다.
_ATTENDEES = re.compile(r"\(?\s?(?:일시\s?[/·,]\s?장소|참석자|참석\s?기관|참석\s?대상|유관\s?기관|관련\s?기관|장소)\s?[):：]"
                        r"[^▪□■◦○ㅇ※◈▶【]{0,400}")
_NAMES = "|".join((
    # 법령과 규정의 이름. 낫표 안은 통째로 뺀다.
    r"[「｢『][^」｣』]{1,60}[」｣』]",
    r"(?:자본시장|은행|보험업|보험사기방지\s?특별|상호저축은행|저축은행|여신전문금융업|여전|대부업(?:\s?등)?|전자금융거래|전금|개인정보\s?보호"
    r"|신용정보|신용협동조합|신협|새마을금고|가상자산\s?(?:이용자\s?)?보호|디지털자산\s?기본|증권거래)법(?!인)(?:\s?시행[령규]칙?)?",
    r"[가-힣]{1,10}(?:감독\s?규정|업\s?규정|감독업무\s?시행세칙)",
    # 직함과 부서. '은행과 보험사'의 '과'는 부서가 아니다.
    r"[가-힣]{0,8}(?:은행|보험|자본시장|금융투자|증권|자산운용|가상자산|디지털자산|전자금융|여신전문|상호금융|저축은행|대부업|공매도|개인정보)"
    r"[가-힣]{0,6}(?:국장|과장|팀장|실장|부원장보?|본부장|조사관|감독국|검사\s?\d?국|조사\s?\d?국|정책국|정책과|감독과|총괄과|특별조사단|조사단|수사단)",
    r"(?:은행|보험|자산운용|가상자산|공정시장|전자금융)과(?=\s?(?:장|담당|[(),☎0]))",
    # 기관·협회·건물. 감독 대상인 신협·금고 등의 중앙회는 남긴다.
    r"[가-힣]{0,12}(?:협회|연구원|연합회|거래소|예탁결제원|선물위원회|선물위|증권금융|개발원|은행회관|투자자보호재단)(?!원사)",
    r"저축은행\s?중앙회|세계은행|국제결제은행|개발은행|중앙은행",
    # 업권이 아니라 상품·정책의 이름
    r"(?:국민참여형?|국민성장|국민참여\s?성장|모태|정책|혁신|성장사다리|기술금융)\s?펀드|(?:유가|지분|채무|신종|유동화)\s?증권",
))
_NOT_A_SECTOR = re.compile(_NAMES)
_BREAK = re.compile(r"[□■▪◦○※◈▶【】]|(?<=[다요음함임됨])\s?\.\s|\s[-ㅇ]\s")


@dataclass(frozen=True)
class Reading:
    """읽은 업권 하나. ``quote``·``at``·``times`` 는 본문에서 읽었을 때만 있다."""

    sector: str
    basis: str              # TITLE · SOURCE · BODY
    quote: str = ""         # 이름이 든 문구. 본문의 글자 그대로(공백만 한 칸으로)
    at: int = -1            # 본문의 몇 번째 글자인지
    times: int = 0


def _hide(text: str) -> str:
    """업권의 근거가 아닌 자리를 같은 길이의 빈칸으로 바꾼다(자리 번호가 원문과 같게)."""
    if tail := _TAIL.search(text):
        text = text[:tail.start()] + " " * (len(text) - tail.start())
    for pattern in (_ATTENDEES, _NOT_A_SECTOR):
        text = pattern.sub(lambda m: " " * len(m.group()), text)
    return text


def _quote(text: str, start: int, end: int) -> str:
    """``text[start:end]`` 를 담은 QUOTE_CHARS 이하의 문구. 문장과 항목을 넘지 않고 낱말 사이에서 자른다."""
    left = max([m.end() for m in _BREAK.finditer(text, max(0, start - 80), start)], default=max(0, start - 80))
    after = _BREAK.search(text, end)
    right = after.start() if after else len(text)
    if text[left:left + 1] and left and not text[left - 1].isspace() and not _BREAK.match(text, left - 1):
        left = min(start, text.find(" ", left, start) + 1 or start)
    while end - left > QUOTE_CHARS - 12 and (space := text.find(" ", left, start)) >= 0:
        left = space + 1
    if end - left > QUOTE_CHARS:
        left = start
    if right - left > QUOTE_CHARS:
        cut = text.rfind(" ", end, left + QUOTE_CHARS + 1)
        right = cut if cut >= 0 else max(end, left + QUOTE_CHARS)
    return text[left:right].strip()


def read_body(body: str) -> tuple[Reading, ...]:
    """본문에 적힌 업권과 그 문구. 앞부분에 나오거나 되풀이되는 이름만 읽는다."""
    text = " ".join((body or "")[:_BODY_CHARS * 2].split())[:_BODY_CHARS]
    shown = _hide(text)
    found = []
    for name, pattern in _COMPILED:
        spots = [m.span() for m in pattern.finditer(shown)]
        if spots and (spots[0][0] < HEAD_CHARS or len(spots) >= MIN_TIMES):
            found.append(Reading(name, BODY, _quote(text, *spots[0]), spots[0][0], len(spots)))
    return tuple(found)


def read(post: Post) -> tuple[Reading, ...]:
    """글의 업권과 근거를 SECTORS 순서로. 제목·소스에서 읽은 업권은 그쪽 근거를 쓴다.

    본문이 없으면 ``sectors_of`` 와 같다. 의안은 대부분 금융과 상관없는 법률이라 본문을 보지 않는다.
    """
    titled = classify(post.title)
    found = {name: Reading(name, TITLE) for name in titled}
    for name in sectors_of(post):
        found.setdefault(name, Reading(name, SOURCE))
    if post.source_key != ASSEMBLY_SOURCE_KEY:
        for reading in read_body(post.body):
            found.setdefault(reading.sector, reading)
    return tuple(found[s] for s in SECTORS if s in found)
