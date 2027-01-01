"""신규 게시글을 요약한 다이제스트 이메일 발송 (SMTP)."""
from __future__ import annotations

import html
import logging
import os
import smtplib
import ssl
import traceback
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr

from . import lawlinks
from .config import EmailConfig
from .models import (
    ASSEMBLY_SOURCE_KEY,
    FSS_SECTION_TITLES_BY_SOURCE,
    Post,
    ProposalContentStatus,
)
from .reply_excerpt import build_reply_excerpt_rows
from .sectors import sectors_of
from .snippet import (
    SNIPPET_LIMIT,
    BodyKind,
    build_assembly_fallback_lines,
    build_fallback_snippet,
    build_full_excerpt_lines,
    build_rule_excerpt_rows,
    classify_body,
    clean_body_text,
    has_oversized_token,
    normalize_lines,
    truncate_snippet,
)

log = logging.getLogger(__name__)

_SECTOR_LABEL = "업권(제목 기준)"
_LAW_LABEL = "제목·본문에 나온 법령"


def _esc(s: str) -> str:
    return html.escape(s or "")


# 기관별 강조색(제목 왼쪽 바·배지). 소스명에 포함된 키워드로 판정한다.
_ACCENTS: tuple[tuple[str, str], ...] = (
    ("금융위", "#1d4ed8"),   # 파랑
    ("금감원", "#0f766e"),   # 청록
    ("금융규제", "#7c3aed"),  # 보라
    ("의안", "#b45309"),     # 앰버
)
_DEFAULT_ACCENT = "#334155"

_FONT = (
    "-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo','Malgun Gothic',"
    "'Noto Sans KR',Roboto,'Helvetica Neue',Arial,sans-serif"
)


def _accent(source_name: str) -> str:
    for key, color in _ACCENTS:
        if key in source_name:
            return color
    return _DEFAULT_ACCENT


# HTML·텍스트 두 파트가 같은 문구를 쓰도록 한 곳에 둔다. text/plain 만 보는
# 수신자에게도 동일한 유의사항이 전달되어야 한다.
_AI_NOTICE = (
    "AI 요약은 생성형 AI가 원문을 정리한 것이라 부정확하거나 누락이 있을 수 있습니다. "
    "판단 전 반드시 원문을 확인하세요."
)


# 의안은 본문 전체가 아니라 '제안이유 및 주요내용'만 수집·요약한다. 무엇을 요약한
# 것인지가 메일에서 드러나야 원문 확인이 쉬우므로 라벨에 출처를 함께 적는다.
_ASSEMBLY_SUMMARY_PREFIX = "제안이유 및 주요내용 · "
_ASSEMBLY_BODY_LABEL = "제안이유 및 주요내용 발췌"
_BODY_LABEL = "원문 발췌"
# 원문 일부 문장만 고른 발췌(의안 발췌·일반 장문 선별)에만 붙인다. 짧은 본문 전문,
# 포털 회답 구조, 안전 발췌에는 붙이지 않는다.
_SELECTION_NOTICE = "원문 문장을 자동으로 선별했습니다."

# 등록 대기(PENDING): 원문이 아직 공개되지 않은 상태. 수집 실패와 다르므로 문구도
# 다르다 — 수신자가 '시스템 고장'이 아니라 '아직 안 올라옴'임을 알 수 있어야 한다.
_PENDING_LABEL = "제안이유 및 주요내용 · 등록 대기"
_PENDING_TEXT = "의안정보시스템에 제안이유 및 주요내용이 아직 공개되지 않았습니다."


# 상세 업데이트(복구) 알림 문구. 최초 알림 때 제안이유가 없던(PENDING) 또는 수집이
# 실패한(ERROR) 의안의 원문을 나중에 확보했을 때 쓴다. **'신규 게시물'과 반드시 구분
# 되어야 한다** — 같은 의안을 두 번 신규로 알리는 것처럼 보이면 수신자가 중복 발송으로
# 오해하고, 실제로는 이미 알린 의안의 후속 정보이기 때문이다.
_UPDATE_HEADING = "의안 상세 업데이트"
_UPDATE_NOTICE = (
    "기존에 등록 대기 또는 상세 수집 실패였던 의안의 "
    "제안이유 및 주요내용이 확인되었습니다."
)


# 구독 기능이 켜졌을 때 푸터에 싣는 설정 링크 문구(HTML·텍스트 공용).
_PREFERENCES_LABEL = "수신 기관 설정"
_PREFERENCES_TEXT = "받을 기관을 선택하거나 변경할 수 있습니다."

# 웹 본문이 첨부 참조 안내 한 문장뿐인 일반 게시물. 그 안내문을 원문 발췌처럼 다시
# 싣지 않고 짧은 안내로 바꾼다. 첨부 목록이 비어 있으면 없는 첨부파일을 확인하라고
# 하지 않도록 중립 문구를 쓴다(수집 쪽 이상일 수 있어 main 이 따로 경고를 남긴다).
_ATTACHMENT_ONLY_LABEL = "본문 안내"
_ATTACHMENT_ONLY_TEXT = "웹 본문에 상세 내용이 없어 첨부파일을 확인해 주세요."
_ATTACHMENT_ONLY_NO_FILES_TEXT = "웹 본문에는 첨부자료 참조 안내만 있습니다."


def _log_excerpt_failure(p: Post, stage: str, exc: BaseException) -> None:
    """발췌 실패를 본문 없이 기록한다(게시물 식별자·예외 종류·발생 위치만)."""
    frames = traceback.extract_tb(exc.__traceback__)
    where = f"{os.path.basename(frames[-1].filename)}:{frames[-1].lineno}" if frames else "?"
    log.warning(
        "원문 발췌 %s 실패 — 안전 발췌로 대체: post=%s error=%s at %s",
        stage, p.uid, type(exc).__name__, where,
    )


def _general_body_kind(p: Post) -> BodyKind:
    """본문 성격 판정. 판정이 실패하면 내용 있는 본문으로 보고 안전 발췌에 맡긴다."""
    try:
        return classify_body(p.body, p.title)
    except Exception as exc:  # noqa: BLE001 — 한 글의 판정 오류가 메일 전체를 막지 않게 한다
        _log_excerpt_failure(p, "본문 판정", exc)
        return BodyKind.CONTENT


def _is_attachment_reference_only(p: Post) -> bool:
    """일반 게시물 본문이 첨부 참조 안내뿐인가(의안은 판정하지 않는다)."""
    return (
        p.source_key != ASSEMBLY_SOURCE_KEY
        and _general_body_kind(p) is BodyKind.ATTACHMENT_REFERENCE_ONLY
    )


def _attachment_only_text(p: Post) -> str:
    return _ATTACHMENT_ONLY_TEXT if p.attachments else _ATTACHMENT_ONLY_NO_FILES_TEXT


def _is_pending(p: Post) -> bool:
    return (
        p.source_key == ASSEMBLY_SOURCE_KEY
        and p.proposal_status is ProposalContentStatus.PENDING
    )


def _summary_label(p: Post) -> str:
    """요약 블록 제목. 실제 줄 수를 그대로 표기한다(config 의 lines 를 바꿔도 맞음)."""
    label = f"AI {len(p.summary)}줄 요약"
    if p.source_key == ASSEMBLY_SOURCE_KEY:
        return _ASSEMBLY_SUMMARY_PREFIX + label
    return label


@dataclass(frozen=True)
class _GeneralExcerpt:
    """일반 게시물 발췌. selected는 장문에서 일부 문장만 자동 선별했다는 뜻이다."""

    lines: list[str] = field(default_factory=list)
    selected: bool = False


def _body_label(p: Post, excerpt: _GeneralExcerpt | None = None) -> str:
    """AI 요약이 없을 때 쓰는 발췌 블록 제목. 실제로 선별했을 때만 문장 수를 적는다."""
    if p.source_key == ASSEMBLY_SOURCE_KEY:
        return _ASSEMBLY_BODY_LABEL
    excerpt = _general_excerpt(p) if excerpt is None else excerpt
    if excerpt.selected and excerpt.lines:
        return f"{_BODY_LABEL} · {len(excerpt.lines)}문장 선별"
    return _BODY_LABEL


def _general_excerpt(p: Post) -> _GeneralExcerpt:
    """일반 게시물의 원문 발췌. 어떤 실패도 밖으로 내지 않는다(다이제스트 발송 보호).

    포털 회답 구조 → 짧은 본문 전문(정제 후 600자 이하) → 장문 문장 선별 → 안전 발췌
    순서다. 선별한 문장에는 추정 역할 라벨을 붙이지 않고 원문 순서로 싣는다. 선별
    정규식의 비용 상한을 넘는 입력은 처음부터 안전 발췌로 우회한다.
    """
    if _general_body_kind(p) is not BodyKind.CONTENT:
        return _GeneralExcerpt()
    try:
        if not has_oversized_token(normalize_lines(p.body)):
            # key는 사용자 설정값이다. scraper가 보장하는 질의요지→회답(→이유) 구조로 판별한다.
            rows = build_reply_excerpt_rows(p.body, require_complete=True)
            if rows:
                return _GeneralExcerpt([f"{role}: {sentence}" for role, sentence in rows])
            full = build_full_excerpt_lines(p.body, p.title)
            if full:
                return _GeneralExcerpt(full)
            if full is None:
                rows = build_rule_excerpt_rows(p.body, p.title, document_order=True)
                if rows:
                    return _GeneralExcerpt([sentence for _, sentence in rows], selected=True)
    except Exception as exc:  # noqa: BLE001 — 한 글의 발췌 오류가 메일 전체를 막지 않게 한다
        _log_excerpt_failure(p, "선별", exc)
    # 분류/점수 필터가 유효 본문을 모두 거절해도 정보 자체를 지우지 않는다.
    return _GeneralExcerpt(_safe_excerpt_lines(p))


def _safe_excerpt_lines(p: Post) -> list[str]:
    """기존 220자 안전 발췌. 그마저 실패하면 원문 앞부분의 공백만 정리해 자른다."""
    try:
        fallback = build_fallback_snippet(clean_body_text(p.body, p.title))
    except Exception as exc:  # noqa: BLE001
        _log_excerpt_failure(p, "안전 발췌", exc)
        # 정규식·HTML 처리 없이 입력 길이부터 제한한다. 원문 글자는 바꾸지 않는다.
        fallback = truncate_snippet(str(p.body or "")[: SNIPPET_LIMIT * 8])
    return [fallback] if fallback else []


def _has_summary(*groups: "dict[str, list[Post]] | None") -> bool:
    """AI 요약이 하나라도 실렸는지(하단 유의사항 노출 여부).

    신규와 상세 업데이트를 **함께** 본다 — 업데이트만 있는 메일에도 AI 요약이 실리므로
    유의사항이 빠지면 안 된다.
    """
    return any(
        p.summary
        for group in groups
        if group
        for posts in group.values()
        for p in posts
    )


# 구조화 항목 블록의 제목. AI 요약이 아니라 원문 그대로의 항목임을 나타낸다.
_DETAILS_LABEL = "주요 정보"


def _assembly_excerpt(p: Post) -> list[str]:
    """의안 카드의 원문 발췌 줄들(HTML·텍스트 파트가 함께 쓴다).

    AI 요약이 실패한 날에도 '무엇을 바꾸는 법안인가'가 메일에서 보여야 한다. 220자
    한 줄로는 앞부분의 현행 제도 설명만 실리므로 의안만 여러 구간을 뽑는다.
    발췌 규칙이 아무것도 못 고르면 기존 220자 발췌로 되돌아간다.
    """
    lines = build_assembly_fallback_lines(p.body)
    if lines:
        return lines
    fallback = build_fallback_snippet(p.body, p.title)
    return [fallback] if fallback else []


def _details_block(p: Post) -> str:
    """상세 페이지에서 그대로 가져온 (라벨, 값) 표.

    AI 생성물이 아니므로 요약 라벨·유의사항을 붙이지 않는다. 항목 순서는 post.details
    순서를 그대로 따른다.
    """
    rows = "".join(
        "<tr class='lr-detail'>"
        "<td valign='top' style='padding:2px 14px 2px 0;font-size:12px;line-height:1.6;"
        f"color:#64748b;white-space:nowrap'>{_esc(label)}</td>"
        "<td style='padding:2px 0;font-size:13px;line-height:1.6;color:#0f172a'>"
        f"{_esc(value)}</td>"
        "</tr>"
        for label, value in p.details
    )
    return (
        "<div style='margin:10px 0 0;padding:10px 12px;background:#f8fafc;"
        "border:1px solid #e2e8f0;border-radius:6px'>"
        "<table role='presentation' cellpadding='0' cellspacing='0' "
        f"style='border-collapse:collapse'>{rows}</table>"
        "</div>"
    )


# 금감원 세칙 제·개정 예고·행정지도 예고 — 상세의 원문 4개 항목(AI 요약 아님). 제목은
# 표시용으로 고정하고(원문 번호 2·3·5·6 은 싣지 않는다) 값은 원문 그대로 줄 단위로 싣는다.
# 두 소스가 같은 블록·같은 스타일을 쓰고, 제목만 FSS_SECTION_TITLES_BY_SOURCE 로 갈린다.
_RULE_FAILED_TEXT = "상세 내용 추출 실패 — 원문 페이지에서 확인해 주세요."
_RULE_MISSING_TEXT = "원문에서 이 항목을 추출하지 못했습니다 — 원문 페이지에서 확인해 주세요."
# 다른 블록과 같은 연한 배경·테두리·모서리. 긴 연락처·이메일도 카드 밖으로 넘치지 않게
# 줄바꿈을 허용하되, 한글은 어절 단위로 끊는다.
_RULE_BOX = (
    "padding:10px 12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:6px;"
    "font-size:13px;line-height:1.6;word-break:keep-all;overflow-wrap:break-word;"
    "word-wrap:break-word"
)


def _rule_sections(p: Post) -> list[tuple[str, str | None]] | None:
    """원문 항목 전용 소스의 (표시 제목, 원문 — 없으면 None) 4개. 하나도 없으면 None(전체 실패)."""
    found = {label: value for label, value in p.details if value}
    if not found:
        return None
    return [(title, found.get(title)) for title in FSS_SECTION_TITLES_BY_SOURCE[p.source_key]]


def _rule_block(p: Post, accent: str) -> str:
    """기관색 • 제목 + 연한 박스 원문. 누락 항목은 그 자리에 누락 안내를 싣는다."""
    sections = _rule_sections(p)
    if sections is None:
        return (
            f"<div class='lr-rule-failed' style='margin:10px 0 0;{_RULE_BOX};color:#475569'>"
            f"{_esc(_RULE_FAILED_TEXT)}</div>"
        )
    parts = []
    for n, (title, value) in enumerate(sections):
        parts.append(
            f"<div class='lr-rule-title' style='margin:{10 if n == 0 else 16}px 0 6px;"
            f"font-size:13px;font-weight:700;line-height:1.5;color:{accent}'>"
            "<span style='padding-right:6px'>•</span>"
            f"{_esc(title)}</div>"
        )
        if value is None:
            parts.append(
                f"<div class='lr-rule-missing' style='{_RULE_BOX};color:#64748b'>"
                f"{_esc(_RULE_MISSING_TEXT)}</div>"
            )
        else:
            text = "<br>".join(_esc(line) for line in value.split("\n"))
            parts.append(
                f"<div class='lr-rule-body' style='{_RULE_BOX};color:#334155'>{text}</div>"
            )
    return "".join(parts)


def _rule_text_lines(p: Post) -> list[str]:
    """text/plain 파트의 같은 내용. 색 대신 • 와 들여쓰기로 제목과 본문을 가른다."""
    sections = _rule_sections(p)
    if sections is None:
        return [f"    {_RULE_FAILED_TEXT}"]
    lines = []
    for title, value in sections:
        lines.append(f"    • {title}")
        if value is None:
            lines.append(f"      {_RULE_MISSING_TEXT}")
        else:
            lines.extend(f"      {line}" if line else "" for line in value.split("\n"))
    return lines


def _summary_block(p: Post, accent: str) -> str:
    """본문 영역. 구조화 항목 → LLM 요약 → 원문 발췌 순으로 보여준다.

    구조화 항목(details)은 상세 페이지의 라벨-값을 그대로 옮긴 것이라 요약보다 정확하고
    AI 유의사항 대상도 아니므로 가장 먼저 쓴다.
    요약은 LLM 장애·한도 초과로 비어 있을 수 있으므로 원문 발췌 폴백을 남겨 둔다.
    폴백은 제목 중복과 반복 안내문을 걷어낸 뒤 발췌한다(src/snippet.py).
    세칙 제·개정 예고·행정지도 예고는 원문 4개 항목 전용 블록만 쓴다(요약·발췌로 대체하지
    않는다).
    """
    if p.source_key in FSS_SECTION_TITLES_BY_SOURCE:
        return _rule_block(p, accent)
    if p.details:
        return _details_block(p)

    if p.summary:
        items = "".join(
            f"<tr>"
            f"<td valign='top' style='padding:2px 6px 0 0;font-size:13px;"
            f"line-height:1.6;color:{accent}'>&bull;</td>"
            f"<td style='font-size:13px;line-height:1.6;color:#334155'>{_esc(line)}</td>"
            f"</tr>"
            for line in p.summary
        )
        return (
            "<div style='margin:10px 0 0;padding:10px 12px;background:#f8fafc;"
            "border:1px solid #e2e8f0;border-radius:6px'>"
            f"<div style='margin:0 0 6px;font-size:10px;letter-spacing:.8px;"
            f"font-weight:700;color:{accent}'>{_esc(_summary_label(p))}</div>"
            "<table role='presentation' cellpadding='0' cellspacing='0' "
            f"style='border-collapse:collapse'>{items}</table>"
            "</div>"
        )

    if p.body:
        # 의안은 발췌의 출처(제안이유 및 주요내용)를 밝히고, 220자 한 줄 대신 원문에서
        # 고른 여러 구간을 싣는다. 일반 글은 역할별 핵심 원문을 선별한다.
        if p.source_key == ASSEMBLY_SOURCE_KEY:
            lines = _assembly_excerpt(p)
            return _excerpt_block(_body_label(p), lines, accent)
        # 본문이 첨부 참조 안내뿐이면 그 문장을 발췌로 싣지 않고 짧은 안내로 바꾼다.
        # 첨부 칩은 _card 가 기존대로 이어서 붙인다.
        if _is_attachment_reference_only(p):
            return (
                "<div style='margin:10px 0 0;padding:10px 12px;background:#f8fafc;"
                "border:1px solid #e2e8f0;border-radius:6px'>"
                f"<div style='margin:0 0 6px;font-size:10px;letter-spacing:.8px;"
                f"font-weight:700;color:{accent}'>{_esc(_ATTACHMENT_ONLY_LABEL)}</div>"
                "<div style='font-size:13px;line-height:1.6;color:#475569'>"
                f"{_esc(_attachment_only_text(p))}</div></div>"
            )
        excerpt = _general_excerpt(p)
        if not excerpt.lines:
            return ""
        return _excerpt_block(
            _body_label(p, excerpt), excerpt.lines, accent, notice=excerpt.selected)

    # 원문이 아직 공개되지 않은 의안. 빈 카드로 두면 수집이 깨진 것처럼 보인다.
    if _is_pending(p):
        return (
            "<div style='margin:10px 0 0;padding:10px 12px;background:#f8fafc;"
            "border:1px solid #e2e8f0;border-radius:6px'>"
            f"<div style='margin:0 0 6px;font-size:10px;letter-spacing:.8px;"
            f"font-weight:700;color:{accent}'>{_esc(_PENDING_LABEL)}</div>"
            "<div style='font-size:13px;line-height:1.6;color:#475569'>"
            f"{_esc(_PENDING_TEXT)}</div></div>"
        )
    return ""


def _excerpt_block(label: str, lines: list[str], accent: str, *, notice: bool = True) -> str:
    """AI 카드와 같은 여백/불릿/기관색. 일부 문장만 고른 발췌에만 자동 선별을 알린다."""
    if not lines:
        return ""
    items = "".join(
        "<tr><td valign='top' style='padding:2px 8px 2px 0;"
        f"font-size:13px;line-height:1.6;color:{accent}'>•</td>"
        "<td style='padding:2px 0;font-size:13px;line-height:1.6;color:#334155'>"
        f"{_esc(line)}</td></tr>" for line in lines
    )
    return (
        "<div style='margin:10px 0 0;padding:10px 12px;background:#f8fafc;"
        "border:1px solid #e2e8f0;border-radius:6px'>"
        f"<div style='margin:0 0 6px;font-size:10px;letter-spacing:.8px;"
        f"font-weight:700;color:{accent}'>{_esc(label)}</div>"
        f"<table role='presentation' cellpadding='0' cellspacing='0' "
        f"style='border-collapse:collapse'>{items}</table>"
        + ("<div style='margin-top:6px;font-size:11px;color:#64748b'>"
           f"{_SELECTION_NOTICE}</div>" if notice else "")
        + "</div>"
    )


def _sector_label(p: Post) -> str:
    """'업권(제목 기준): 대부, 은행'. 읽지 못했거나 실패하면 빈 문자열이다.

    표시일 뿐이다. 글을 거르거나 순서를 바꾸지 않으며, 어떤 예외도 메일 발송을 막지 않는다.
    """
    try:
        found = sectors_of(p)
        return f"{_SECTOR_LABEL}: {', '.join(found)}" if found else ""
    except Exception as e:  # noqa: BLE001 — 표시 하나 때문에 메일이 멈추면 안 된다
        log.warning("[%s] 업권 표시 실패(%s)", p.source_key, type(e).__name__)
        return ""


def _law_links(p: Post) -> list[lawlinks.LawLink]:
    """글에 나온 법령의 주소. 실패하면 빈 목록이다(어떤 예외도 메일 발송을 막지 않는다)."""
    try:
        return lawlinks.of(p)
    except Exception as e:  # noqa: BLE001 — 링크 하나 때문에 메일이 멈추면 안 된다
        log.warning("[%s] 법령 링크 실패(%s)", p.source_key, type(e).__name__)
        return []


def _card(p: Post, accent: str) -> str:
    """게시글 1건 카드."""
    rows = [
        # 제목
        f"<a href='{_esc(p.url)}' style='display:block;font-size:15px;font-weight:600;"
        f"line-height:1.45;color:#0f172a;text-decoration:none'>{_esc(p.title)}</a>"
    ]

    if p.date:
        rows.append(
            f"<div style='margin:6px 0 0;font-size:12px;color:#94a3b8'>"
            f"{_esc(p.date)}</div>"
        )

    sector = _sector_label(p)
    if sector:
        rows.append(
            f"<div style='margin:4px 0 0;font-size:12px;color:#475569'>{_esc(sector)}</div>"
        )

    laws = _law_links(p)
    if laws:
        items = ", ".join(
            f"<a href='{_esc(link.url)}' style='color:#475569'>{_esc(link.label)}</a>" for link in laws
        )
        rows.append(
            f"<div style='margin:4px 0 0;font-size:12px;color:#475569'>{_LAW_LABEL}: {items}</div>"
        )

    block = _summary_block(p, accent)
    if block:
        rows.append(block)

    if p.attachments:
        chips = []
        for a in p.attachments:
            note = "" if a.data else " · 링크"
            chips.append(
                f"<a href='{_esc(a.url)}' style='display:inline-block;margin:4px 6px 0 0;"
                f"padding:4px 10px;background:#f1f5f9;border:1px solid #e2e8f0;"
                f"border-radius:999px;font-size:12px;color:#334155;text-decoration:none'>"
                f"📎 {_esc(a.filename)}{note}</a>"
            )
        rows.append("<div style='margin:8px 0 0'>" + "".join(chips) + "</div>")

    rows.append(
        f"<div style='margin:10px 0 0'>"
        f"<a href='{_esc(p.url)}' style='font-size:12px;font-weight:600;color:{accent};"
        f"text-decoration:none'>원문 보기 &rsaquo;</a></div>"
    )

    return (
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        "style='border-collapse:separate;margin:0 0 10px'><tr>"
        f"<td style='padding:14px 16px;background:#ffffff;border:1px solid #e2e8f0;"
        f"border-left:3px solid {accent};border-radius:8px'>"
        + "".join(rows)
        + "</td></tr></table>"
    )


def _agency(source_name: str) -> str:
    """소스명('금감원 · 검사결과 제재')에서 기관명만 뽑는다."""
    return source_name.split("·")[0].strip() or source_name


def _source_sections(posts_by_source: dict[str, list[Post]]) -> list[str]:
    """소스별 헤더 + 카드 묶음. 신규와 상세 업데이트가 같은 렌더링을 공유한다."""
    parts: list[str] = []
    for source_name, posts in posts_by_source.items():
        if not posts:
            continue
        accent = _accent(source_name)
        # ── 기관 헤더
        parts.append(
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            "style='border-collapse:collapse;margin:10px 0 8px'><tr>"
            f"<td style='font-size:13px;font-weight:700;color:{accent}'>"
            f"{_esc(source_name)}</td>"
            f"<td align='right' style='font-size:11px;font-weight:600;color:{accent}'>"
            f"{len(posts)}건</td></tr>"
            f"<tr><td colspan='2' style='padding-top:6px;border-bottom:1px solid #e2e8f0'>"
            "</td></tr></table>"
        )
        for p in posts:
            parts.append(_card(p, accent))
    return parts


def _header_lines(total: int, updates: int, src_count: int) -> tuple[str, str]:
    """메일 상단의 (제목, 부제). 신규가 하나도 없으면 '신규'라고 쓰지 않는다.

    상세 업데이트는 이미 알린 의안의 후속 정보이므로, 그것만 있는 메일을 '신규 게시물'
    이라고 표시하면 거짓말이 된다.
    """
    # 업데이트가 없으면 신규가 0건이어도 기존 문구를 그대로 쓴다(빈 묶음으로 부르는
    # 기존 호출자의 출력이 달라지지 않도록).
    if updates <= 0:
        return (
            f"신규 게시물 {total}건",
            f"{src_count}개 기관에서 새로 등록되었습니다",
        )
    if total > 0:
        return (
            f"신규 게시물 {total}건 · {_UPDATE_HEADING} {updates}건",
            f"{src_count}개 기관에서 새로 등록되었습니다",
        )
    return f"{_UPDATE_HEADING} {updates}건", _UPDATE_NOTICE


def _has_assembly(posts_by_source: dict[str, list[Post]]) -> bool:
    return any(
        p.source_key == ASSEMBLY_SOURCE_KEY
        for posts in posts_by_source.values()
        for p in posts
    )


def _carry_notice_for(posts_by_source: dict[str, list[Post]], notice: str) -> str:
    """의안 이월 안내는 **의안이 실린 메일에만** 싣는다(의안을 고르지 않은 구독자 제외)."""
    return notice if notice and _has_assembly(posts_by_source) else ""


def build_html(
    posts_by_source: dict[str, list[Post]],
    detail_updates_by_source: dict[str, list[Post]] | None = None,
    *,
    preferences_url: str = "",
    carry_over_notice: str = "",
) -> str:
    """다이제스트 HTML.

    detail_updates_by_source 는 **이미 알린** 의안의 제안이유를 나중에 확보해 보내는
    '상세 업데이트' 묶음이다. 생략하면(기본) 기존과 완전히 같은 출력이 나온다.
    preferences_url 이 있으면 푸터에 '수신 기관 설정' 링크를 싣는다(없으면 출력 불변).
    """
    updates = detail_updates_by_source or {}
    total = sum(len(v) for v in posts_by_source.values())
    updates_total = sum(len(v) for v in updates.values())
    # 게시판 수가 아니라 '기관' 수를 센다(같은 기관의 게시판 여러 개 = 1개 기관).
    agencies = {_agency(name) for name, posts in posts_by_source.items() if posts}
    src_count = len(agencies)
    head_title, head_sub = _header_lines(total, updates_total, src_count)

    parts = [
        f"<div style=\"margin:0;padding:20px 16px;background:#f1f5f9;font-family:{_FONT}\">",
        "<table role='presentation' width='100%' cellpadding='0' "
        "cellspacing='0' style='max-width:900px;border-collapse:collapse'>",
        # ── 헤더
        "<tr><td style='padding:22px 24px;background:#0f172a;border-radius:10px 10px 0 0'>"
        "<div style='font-size:11px;letter-spacing:1.6px;color:#94a3b8;"
        "font-weight:600'>LAW RADER KR</div>"
        "<div style='margin:6px 0 0;font-size:20px;font-weight:700;color:#ffffff'>"
        f"{_esc(head_title)}</div>"
        "<div style='margin:4px 0 0;font-size:13px;color:#cbd5e1'>"
        f"{_esc(head_sub)}</div>"
        "</td></tr>",
        "<tr><td style='padding:18px 16px 6px;background:#f8fafc'>",
    ]

    notice = _carry_notice_for(posts_by_source, carry_over_notice)
    if notice:
        # ── 의안 이월 안내. 이번 메일이 하루치 전부가 아니라는 사실을 먼저 알린다.
        parts.append(
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            "style='border-collapse:collapse;margin:0 0 12px'><tr>"
            "<td style='padding:10px 12px;background:#eff6ff;border:1px solid #bfdbfe;"
            "border-radius:6px;font-size:12px;line-height:1.6;color:#1e3a8a'>"
            f"{_esc(notice)}</td></tr></table>"
        )

    parts.extend(_source_sections(posts_by_source))

    if updates_total > 0:
        # ── 상세 업데이트 섹션. 신규 섹션과 시각적으로 분리하고, 무엇인지 한 줄로
        #    설명한다(신규 발송이 아니라는 것이 카드만 봐서는 드러나지 않는다).
        parts.append(
            "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
            "style='border-collapse:collapse;margin:18px 0 8px'><tr>"
            "<td style='padding:10px 12px;background:#fffbeb;border:1px solid #fde68a;"
            "border-radius:6px'>"
            "<div style='font-size:13px;font-weight:700;color:#b45309'>"
            f"{_esc(_UPDATE_HEADING)} {updates_total}건</div>"
            "<div style='margin:4px 0 0;font-size:12px;line-height:1.6;color:#92400e'>"
            f"{_esc(_UPDATE_NOTICE)}</div>"
            "</td></tr></table>"
        )
        parts.extend(_source_sections(updates))

    parts.append("</td></tr>")
    # ── 푸터. AI 요약이 실린 메일에만 요약 관련 유의사항을 덧붙인다.
    ai_note = f"{_esc(_AI_NOTICE)}<br>" if _has_summary(posts_by_source, updates) else ""
    prefs_note = (
        f"<a href='{_esc(preferences_url)}' style='color:#64748b;text-decoration:underline'>"
        f"{_esc(_PREFERENCES_LABEL)}</a> — {_esc(_PREFERENCES_TEXT)}<br>"
        if preferences_url
        else ""
    )
    parts.append(
        "<tr><td style='padding:16px 24px 22px;background:#f8fafc;"
        "border-radius:0 0 10px 10px;border-top:1px solid #e2e8f0'>"
        "<div style='font-size:11px;line-height:1.7;color:#94a3b8'>"
        "이 메일은 금융위원회·금융감독원·금융규제포털·의안정보시스템의 신규 게시물을 "
        f"자동 수집해 발송합니다.<br>{ai_note}"
        "첨부파일은 원문 그대로이며, 용량이 큰 파일은 링크로만 "
        f"제공됩니다.<br>{prefs_note}RADER stands for Regulatory Alert Detection & Email Reporter"
        "</div></td></tr>"
    )
    parts.append("</table></div>")
    return "".join(parts)


def _text_sections(posts_by_source: dict[str, list[Post]]) -> list[str]:
    """소스별 text/plain 블록. 신규와 상세 업데이트가 같은 렌더링을 공유한다."""
    lines: list[str] = []
    for source_name, posts in posts_by_source.items():
        if not posts:
            continue
        lines.append(f"\n[{source_name}] ({len(posts)}건)")
        for p in posts:
            lines.append(f"  - {p.title}  {p.date}".rstrip())
            sector = _sector_label(p)
            if sector:
                lines.append(f"    {sector}")
            if p.source_key in FSS_SECTION_TITLES_BY_SOURCE:
                lines.extend(_rule_text_lines(p))
            elif p.details:
                # 원문 그대로의 항목 — AI 요약과 구분되도록 다른 표제를 쓴다.
                lines.append(f"    [{_DETAILS_LABEL}]")
                for label, value in p.details:
                    lines.append(f"      {label}: {value}")
            elif p.summary:
                # text/plain 파트만 보는 수신자도 이 문장이 AI 생성물임을 알 수 있어야
                # 한다(원문 발췌와 혼동 금지). 하단 유의사항도 함께 붙는다.
                lines.append(f"    [{_summary_label(p)}]")
                for s in p.summary:
                    lines.append(f"      · {s}")
            elif p.body and _is_attachment_reference_only(p):
                lines.append(f"    [{_ATTACHMENT_ONLY_LABEL}]")
                lines.append(f"      {_attachment_only_text(p)}")
            elif p.body:
                if p.source_key == ASSEMBLY_SOURCE_KEY:
                    excerpt_rows = _assembly_excerpt(p)
                    body_label = _body_label(p)
                    prefix = "      "
                    notice = True
                else:
                    excerpt = _general_excerpt(p)
                    excerpt_rows = excerpt.lines
                    body_label = _body_label(p, excerpt)
                    prefix = "      · "
                    notice = excerpt.selected
                if excerpt_rows:
                    lines.append(f"    [{body_label}]")
                    lines.extend(f"{prefix}{line}" for line in excerpt_rows)
                    if notice:
                        lines.append(f"      {_SELECTION_NOTICE}")
            elif _is_pending(p):
                lines.append(f"    [{_PENDING_LABEL}]")
                lines.append(f"      {_PENDING_TEXT}")
            laws = _law_links(p)
            if laws:
                lines.append(f"    {_LAW_LABEL}:")
                lines.extend(f"      {link.label} ({link.url})" for link in laws)
            lines.append(f"    {p.url}")
            for a in p.attachments:
                lines.append(f"      첨부: {a.filename} ({a.url})")
    return lines


def build_text(
    posts_by_source: dict[str, list[Post]],
    detail_updates_by_source: dict[str, list[Post]] | None = None,
    *,
    preferences_url: str = "",
    carry_over_notice: str = "",
) -> str:
    """다이제스트 text/plain 파트. HTML 파트와 같은 의미를 전달해야 한다."""
    updates = detail_updates_by_source or {}
    lines = []
    total = sum(len(v) for v in posts_by_source.values())
    updates_total = sum(len(v) for v in updates.values())

    if updates_total <= 0:
        # 기존 호출(신규만)의 출력은 한 글자도 달라지지 않는다.
        lines.append(f"신규 게시물 {total}건\n")
    elif total > 0:
        lines.append(f"신규 게시물 {total}건")
        lines.append(f"{_UPDATE_HEADING} {updates_total}건\n")
    else:
        # 업데이트만 있는 메일을 '신규 게시물 0건'으로 시작하지 않는다.
        lines.append(f"{_UPDATE_HEADING} {updates_total}건")
        lines.append(f"{_UPDATE_NOTICE}\n")

    notice = _carry_notice_for(posts_by_source, carry_over_notice)
    if notice:
        lines.append(f"※ {notice}")

    lines.extend(_text_sections(posts_by_source))

    if updates_total > 0 and total > 0:
        lines.append(f"\n=== {_UPDATE_HEADING} ({updates_total}건) ===")
        lines.append(_UPDATE_NOTICE)
    lines.extend(_text_sections(updates))

    if _has_summary(posts_by_source, updates):
        lines.append(f"\n※ {_AI_NOTICE}")
    if preferences_url:
        lines.append(f"\n{_PREFERENCES_LABEL}: {preferences_url}")
    return "\n".join(lines)


def missing_email_settings(cfg: EmailConfig) -> list[str]:
    """발송에 반드시 필요한데 비어 있는 설정 이름들. 비었으면 발송 가능."""
    missing = []
    if not cfg.smtp_user:
        missing.append("SMTP_USER")
    if not cfg.smtp_password:
        missing.append("SMTP_PASSWORD")
    if not cfg.recipients:
        missing.append("MAIL_TO(또는 config.yaml 의 email.recipients)")
    return missing


def _smtp_tls_context() -> ssl.SSLContext:
    """STARTTLS 에 넘길, 서버 인증서와 호스트명을 검증하는 TLS 컨텍스트.

    smtplib.SMTP.starttls() 에 context 를 주지 않으면 CPython 은
    ssl._create_stdlib_context() 를 쓰는데, 이 컨텍스트는 verify_mode=CERT_NONE,
    check_hostname=False 다. 암호화는 되지만 상대가 진짜 SMTP 서버인지 확인하지
    않으므로, 경로 중간의 공격자가 서버를 사칭해 앱 비밀번호(SMTP_PASSWORD)와
    메일 본문을 가로챌 수 있다. 그래서 시스템 신뢰 저장소로 검증하는 기본
    컨텍스트를 명시적으로 넘긴다. 로그인·발송 두 경로가 이 함수 하나를 공유한다.
    """
    return ssl.create_default_context()


def verify_smtp_login(cfg: EmailConfig) -> None:
    """실제 발송 전에 SMTP 연결·인증만 확인한다(실패 시 예외).

    설정값이 '채워져 있는지'만 보는 missing_email_settings 로는 앱 비밀번호 폐기,
    호스트 도달 불가, 포트/TLS 오설정을 잡을 수 없다. 그대로 두면 요약을 다 돌린
    뒤 발송에서 실패하고, 실패는 신규를 seen 으로 확정하지 않으므로 매 실행이 같은
    글을 다시 요약해 무료 할당량을 계속 태운다. 그래서 요약 전에 한 번 로그인해 본다.

    연결을 열어둔 채 요약(최대 budget_sec)을 돌리면 서버가 유휴 연결을 끊을 수
    있으므로, 확인 후 바로 닫고 발송 때 새로 연결한다(핸드셰이크 1회 추가는 무시할
    수준이고, 유휴 끊김으로 발송이 실패하는 것보다 안전하다).
    """
    with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=30) as server:
        server.starttls(context=_smtp_tls_context())
        server.login(cfg.smtp_user, cfg.smtp_password)


def build_subject(
    cfg: EmailConfig,
    posts_by_source: dict[str, list[Post]],
    detail_updates_by_source: dict[str, list[Post]] | None = None,
) -> str:
    """메일 제목. 신규만 있을 때는 기존 형식을 그대로 유지한다.

    상세 업데이트가 섞이면 제목만 보고도 두 종류가 들어 있음을 알 수 있어야 하고,
    업데이트만 있을 때는 '신규'라는 단어가 나오면 안 된다.
    """
    updates = detail_updates_by_source or {}
    total = sum(len(v) for v in posts_by_source.values())
    updates_total = sum(len(v) for v in updates.values())

    if total == 0:
        return f"{cfg.subject_prefix} {_UPDATE_HEADING} {updates_total}건"

    # 제목: 가장 많은 소스명 + 총 건수
    top_source = max(posts_by_source.items(), key=lambda kv: len(kv[1]))[0]
    others = sum(1 for v in posts_by_source.values() if v) - 1
    subject = f"{cfg.subject_prefix} 신규 {total}건 · {top_source}"
    if others > 0:
        subject += f" 외 {others}개 소스"
    if updates_total > 0:
        subject = (
            f"{cfg.subject_prefix} 신규 {total}건 · "
            f"{_UPDATE_HEADING} {updates_total}건"
        )
    return subject


def send_digest(
    cfg: EmailConfig,
    posts_by_source: dict[str, list[Post]],
    detail_updates_by_source: dict[str, list[Post]] | None = None,
) -> None:
    """한 실행의 결과를 다이제스트 **한 통**으로 보낸다.

    detail_updates_by_source 는 이미 알린 의안의 제안이유를 나중에 확보한 '상세
    업데이트'다. 신규와 함께 있으면 한 메일 안에 두 섹션으로 싣는다 — 실행당 메일
    한 통이라는 기존 원칙을 지키기 위해서다.
    """
    updates = detail_updates_by_source or {}
    total = sum(len(v) for v in posts_by_source.values())
    updates_total = sum(len(v) for v in updates.values())
    if total == 0 and updates_total == 0:
        log.info("신규 없음 — 메일 발송 생략")
        return

    missing = missing_email_settings(cfg)
    if missing:
        raise RuntimeError(
            f"SMTP 설정이 비어 있습니다: {', '.join(missing)}. "
            "환경변수/Secrets 와 config.yaml 을 확인하세요."
        )

    subject = build_subject(cfg, posts_by_source, updates)

    msg = EmailMessage()
    msg["Subject"] = subject
    # 발신자: 목록에는 표시이름(from_name)만, 클릭 시 "LAW RADER <발신주소>" 로 노출
    msg["From"] = formataddr((cfg.from_name, cfg.mail_from))
    # 수신자 숨김: To 헤더에는 발신주소만 표시하고, 실제 수신자는 봉투(envelope)로만
    # 전달한다. 이렇게 하면 여러 명에게 보내도 서로의 주소가 보이지 않는다(BCC 효과).
    msg["To"] = formataddr((cfg.from_name, cfg.mail_from))
    # 구독 기능이 꺼져 있으면 빈 문자열이라 기존과 같은 본문이 나온다.
    prefs_url = getattr(cfg, "preferences_url", "")
    # 의안 이월 안내(실행 중에 main 이 채움). 비어 있으면 기존 출력과 같다.
    carry_notice = getattr(cfg, "carry_over_notice", "")
    msg.set_content(
        build_text(
            posts_by_source,
            updates,
            preferences_url=prefs_url,
            carry_over_notice=carry_notice,
        )
    )
    msg.add_alternative(
        build_html(
            posts_by_source,
            updates,
            preferences_url=prefs_url,
            carry_over_notice=carry_notice,
        ),
        subtype="html",
    )

    # 첨부 (용량 상한 내에서만)
    budget = cfg.max_attach_bytes
    for group in (posts_by_source, updates):
        for posts in group.values():
            for p in posts:
                for a in p.attachments:
                    if a.data and len(a.data) <= budget:
                        maintype, _, subtype = _guess_mime(a.filename)
                        msg.add_attachment(
                            a.data,
                            maintype=maintype,
                            subtype=subtype,
                            filename=a.filename,
                        )
                        budget -= len(a.data)

    deliver(cfg, msg)

    log.info(
        "메일 발송 완료 → 수신자 %d명 (신규 %d건 / %s %d건)",
        len(cfg.recipients),
        total,
        _UPDATE_HEADING,
        updates_total,
    )


class DeliveryError(RuntimeError):
    """발송 실패. nobody 는 **아무도 받지 않은 것이 확실한지**다.

    서버가 메일을 받아들이기 전에 거절한 경우만 True 다. 일부만 거부됐거나 보내는 도중에
    끊겨 알 수 없으면 False 다 — 다시 보내면 이미 받은 사람이 두 번 받을 수 있다.
    """

    def __init__(self, message: str, *, nobody: bool):
        super().__init__(message)
        self.nobody = nobody


def deliver(cfg: EmailConfig, msg: EmailMessage) -> None:
    """만든 메일을 cfg.recipients 에게 봉투(BCC)로 한 번 보낸다. 실패하면 DeliveryError."""
    sending = False
    try:
        with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=60) as server:
            server.starttls(context=_smtp_tls_context())
            server.login(cfg.smtp_user, cfg.smtp_password)
            sending = True
            # 실제 수신자는 to_addrs(봉투)로만 전달 → To 헤더에 노출되지 않아 서로 안 보임.
            # send_message 는 '일부' 수신자만 거부되면 예외 대신 거부목록 dict 를 반환한다
            # (전원 거부 시에는 SMTPRecipientsRefused 예외). 반환값을 무시하면 거부된
            # 수신자가 알림을 못 받는데도 state 가 저장돼 재시도되지 않으므로 예외로 승격한다.
            refused = server.send_message(msg, to_addrs=cfg.recipients)
    except smtplib.SMTPException as e:
        # smtplib 예외 문자열에는 수신·발신 주소가 들어간다(SMTPRecipientsRefused 는 거부
        # 주소 dict 자체). 저장소가 공개라 Actions 로그도 공개되므로 종류·응답 코드만 남기고
        # 원래 예외는 체인에서 끊는다.
        nobody = not sending or isinstance(
            e, (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError)
        )
        raise DeliveryError(f"SMTP 발송 실패: {_smtp_error_summary(e)}", nobody=nobody) from None

    if refused:
        # 일부 거부 → 실패로 취급해 state 저장을 막고 다음 실행에 재시도한다.
        # (성공한 수신자에게는 재발송되어 중복될 수 있으나, 알림 누락보다 낫다)
        # 거부된 주소는 싣지 않는다 — 인원과 응답 코드만.
        raise DeliveryError(
            f"일부 수신자에게 발송 실패(재시도 대상): {len(refused)}명, "
            f"응답 코드 {_refused_codes(refused)}",
            nobody=False,
        )


def _refused_codes(refused: dict) -> str:
    """거부 dict({주소: (코드, 메시지)})에서 응답 코드만 뽑는다(주소·메시지는 버림)."""
    codes = sorted(
        {str(v[0]) for v in refused.values() if isinstance(v, tuple) and v}
    )
    return ",".join(codes) or "알 수 없음"


def _smtp_error_summary(e: "smtplib.SMTPException") -> str:
    """SMTP 예외를 주소 없이 요약한다: 예외 종류 + 응답 코드(있으면) + 거부 인원."""
    parts = [type(e).__name__]
    if isinstance(e, smtplib.SMTPRecipientsRefused):
        parts.append(f"{len(e.recipients)}명 거부, 응답 코드 {_refused_codes(e.recipients)}")
    elif isinstance(e, smtplib.SMTPResponseException):
        parts.append(f"응답 코드 {e.smtp_code}")
    return " ".join(parts)


def _guess_mime(filename: str) -> tuple[str, str, str]:
    import mimetypes

    mtype, _ = mimetypes.guess_type(filename)
    if not mtype:
        return "application", "/", "octet-stream"
    maintype, subtype = mtype.split("/", 1)
    return maintype, "/", subtype
