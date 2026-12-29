"""글 제목과 본문 앞부분에 나온 금융 법령을 국가법령정보센터 주소로 바꾼다.

주소만 만든다. 발송 중에 law.go.kr 을 부르지 않는다. 없는 이름도 HTTP 200 안내 화면을
주므로, 페이지 제목이 그 이름과 같은 것을 확인한 이름만 아래 목록에 둔다. 목록에 없는
이름은 링크하지 않는다. 해석이나 관련성 판단이 아니라 글에 적힌 이름을 찾는 것뿐이다.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import quote

from .models import Post

MAX_PER_POST = 3
BODY_CHARS = 2000      # 본문(또는 원문 항목)에서 이름을 찾는 앞부분 길이
_BASE = "https://www.law.go.kr"

# 확인: 2026-12-29, 주소마다 페이지 제목이 이 이름과 같음. 이름을 더할 때도 같은 확인을 한다.
_ACTS: tuple[str, ...] = (
    "은행법",
    "한국은행법",
    "한국산업은행법",
    "보험업법",
    "자본시장과 금융투자업에 관한 법률",
    "여신전문금융업법",
    "전자금융거래법",
    "금융소비자 보호에 관한 법률",
    "새마을금고법",
    "주식회사 등의 외부감사에 관한 법률",
    "금융실명거래 및 비밀보장에 관한 법률",
)
_RULES: tuple[str, ...] = (
    "은행업감독규정",
    "보험업감독규정",
    "은행업감독업무시행세칙",
    "금융투자업규정시행세칙",
    "상호저축은행업감독업무시행세칙",
)
# 줄여 쓴 이름 -> 정식 이름. 정식 이름의 주소로 연다.
_SHORT: dict[str, str] = {
    "자본시장법": "자본시장과 금융투자업에 관한 법률",
    "금융소비자보호법": "금융소비자 보호에 관한 법률",
    "외부감사법": "주식회사 등의 외부감사에 관한 법률",
    "금융실명법": "금융실명거래 및 비밀보장에 관한 법률",
}


@dataclass(frozen=True)
class LawLink:
    name: str              # 정식 이름
    article: str           # '제34조의2'. 글에 조문이 없으면 빈 문자열
    url: str

    @property
    def label(self) -> str:
        return f"{self.name} {self.article}".strip()


_KIND = {**{n: "법령" for n in _ACTS}, **{n: "행정규칙" for n in _RULES}}


def _key(name: str) -> str:
    """띄어쓰기와 가운뎃점 모양이 달라도 같은 이름으로 본다."""
    return re.sub(r"[·ㆍ‧･・]", "·", re.sub(r"\s+", "", name))


_BY_KEY = {_key(n): n for n in _KIND} | {_key(s): full for s, full in _SHORT.items() if full in _KIND}


def _pattern(name: str) -> str:
    return r"\s*".join("[·ㆍ‧･・]" if c == "·" else re.escape(c) for c in _key(name))


# 앞에 한글이 붙으면 다른 이름의 일부다('저축은행법' 안의 '은행법'). 뒤에는 조사나 '제N조'만
# 붙을 수 있다('은행법인', '은행법안'은 은행법이 아니다). 하위 규정이면 그 이름으로만 찾는다.
_NAMES = "|".join(_pattern(n) for n in sorted(_BY_KEY, key=len, reverse=True))
_FIND = re.compile(
    rf"(?<![가-힣])(?P<name>{_NAMES})"
    r"(?P<sub>\s*(?:시행령|시행규칙|시행세칙))?"
    r"(?=[^가-힣]|$|제\s*\d|상(?![가-힣])|(?:은|는|이|을|를|의|에|에서|과|와|및|등|으로|로|도|만)(?![가-힣]))"
    r"(?P<article>\s*[」』》>\"'’”)]?\s*제\s*\d+\s*조(?:\s*의\s*\d+)?)?"
)


def _merge(links: Iterable[LawLink]) -> list[LawLink]:
    """나온 순서대로 법령마다 하나. 조문은 처음 적힌 것을 쓴다."""
    found: dict[str, LawLink] = {}
    for link in links:
        known = found.get(link.name)
        if known is None or (link.article and not known.article):
            found[link.name] = link
    return list(found.values())


def find(text: str) -> list[LawLink]:
    """글에 나온 순서대로, 같은 법령은 한 번만."""
    links = []
    for m in _FIND.finditer(text or ""):
        name = _BY_KEY[_key(m["name"])]
        if m["sub"]:
            name = _BY_KEY.get(_key(name + m["sub"]), "")
            if not name:       # 확인하지 않은 하위 규정을 법률로 열지 않는다
                continue
        article = re.sub(r"[^제조의\d]", "", m["article"] or "")
        links.append(LawLink(name, article, f"{_BASE}/{quote(_KIND[name])}/{quote(name)}"))
    return _merge(links)


def in_title(post: Post) -> list[LawLink]:
    return find(post.title)


def of(post: Post) -> list[LawLink]:
    """카드에 보일 링크: 제목에 나온 것부터, 많아도 MAX_PER_POST 개."""
    body = post.body or "\n".join(value for _, value in post.details)
    return _merge([*find(post.title), *find(body[:BODY_CHARS])])[:MAX_PER_POST]
