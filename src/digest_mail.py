"""정리 메일의 화면(HTML)과 글자 본문. 무엇을 담을지는 src/digest.py 가 정한다.

메일 프로그램이 <style> 을 지울 수 있어 모양은 태그마다 준다. Gmail 은 102KB 를 넘는 메일의 뒤를
접으므로 태그를 짧게 쓴다. 제목·날짜·링크만 싣고 본문이나 담당자 연락처는 싣지 않는다.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from html import escape
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .backlog_guard import SOURCE_DEFAULT_MAX_AGE_DAYS, parse_post_date
from .digest_kinds import ENACTED, NOTICE, PLAN, SANCTION, SANCTION_SOURCES, kind_of
from .models import Post
from .sectors import SECTORS, sectors_of

if TYPE_CHECKING:
    from .deadlines import Deadline
    from .digest import Digest, Entry

_FONT = "-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',Roboto,Arial,sans-serif"
_WEEKDAYS = "월화수목금토일"
# 업권 칸의 줄인 이름. 개인정보는 업권이 아니라 분야라 칸에 넣지 않는다.
_SHORT = {"대부": "대부", "은행": "은행", "저축은행": "저축", "상호금융": "상호", "보험": "보험", "금융투자": "금투",
          "여신전문": "여전", "온라인투자연계금융": "온투", "전자금융": "전금", "가상자산": "가상"}
_NO_SECTOR = "업권 이름이 없는 글"
_LEGEND = ("색이 있는 칸은 제목에 그 업권의 이름이 적혀 있다는 뜻입니다. 색이 없다고 적용되지 않는다는 뜻은 아닙니다.")
_FOOTER = ("금융위원회·금융감독원·금융규제포털·개인정보보호위원회·의안정보시스템의 게시물을 모아 정리한 메일입니다. "
           "법률 자문이나 해석이 아니며, 판단하시기 전에 원문을 확인하세요.")
_MUTED = "color:#64748b;font-size:12px"


def _day(day: date | None) -> str:
    return f"{day.month}. {day.day}." if day else ""


def _long_day(day: date) -> str:
    return f"{day.year}. {day.month}. {day.day}.({_WEEKDAYS[day.weekday()]})"


def _agency(post: Post) -> str:
    return post.source_name.split("·")[0].strip() or post.source_name


def _when(post: Post) -> str:
    """목록 날짜. 게시일이 아닌 소스는 무슨 날인지 함께 적는다."""
    day = _day(parse_post_date(post.date))
    if post.source_key in SOURCE_DEFAULT_MAX_AGE_DAYS:
        return f"{'회신일' if post.source_key == 'better_reply' else '결정일'} {day}" if day else ""
    return f"{day} 제안" if day and post.source_key == "assembly_bill" else day


def _link(text: str, url: str) -> str:
    if urlsplit(url).scheme not in ("http", "https"):
        return escape(text)
    return f'<a href="{escape(url)}" style="color:#1d4ed8;text-decoration:none">{escape(text)}</a>'


# --- 담을 것을 나누기 (HTML 과 글자 본문이 같이 쓴다) --------------------------------

def changes(digest: Digest) -> list[Entry]:
    """업권 이름이 적힌 규정·방안. 여러 업권이 적힌 것부터."""
    found = [e for e in digest.entries
             if kind_of(e.posts[0]) in (NOTICE, ENACTED, PLAN) and set(e.sectors) & set(_SHORT)]
    return sorted(found, key=lambda e: -len(e.sectors))


def by_sector(entries: Iterable[Entry]) -> list[tuple[str, list[Entry]]]:
    """업권마다의 글. 한 글이 여러 업권에 나올 수 있고, 업권 이름이 없는 글은 맨 뒤에 모은다."""
    groups: dict[str, list[Entry]] = {s: [] for s in (*SECTORS, _NO_SECTOR)}
    for entry in entries:
        for name in entry.sectors or (_NO_SECTOR,):
            groups[name].append(entry)
    return [(name, found) for name, found in groups.items() if found]


def _split_sanctions(entries: list[Entry]) -> tuple[list[Entry], list[tuple[str, list[Post]]]]:
    """제재와 공시는 제목이 회사 이름뿐이라 소스마다 한 줄로 모은다."""
    rest = [e for e in entries if kind_of(e.posts[0]) != SANCTION]
    lines = [(label, [e.posts[0] for e in entries if e.posts[0].source_key == key])
             for key, label in SANCTION_SOURCES.items()]
    return rest, [(label, posts) for label, posts in lines if posts]


def _notes(digest: Digest) -> list[str]:
    notes = []
    present = {s for e in digest.entries for s in e.sectors}
    if empty := [s for s in SECTORS if s not in present]:
        notes.append(f"지난주에 이름이 적힌 글이 없는 업권: {', '.join(empty)}")
    if digest.bills_without_sector:
        notes.append(f"이 밖에 제목에 업권 이름이 없는 계류의안 {digest.bills_without_sector}건은 건수만 적습니다.")
    if digest.lost:
        notes.append(f"지난주에 알린 글 가운데 {digest.lost}건은 기관 목록에서 다시 찾지 못했습니다. 매일 메일에서 확인하세요.")
    if digest.undated:
        notes.append(f"날짜를 읽지 못해 지난주 글인지 알 수 없는 글 {digest.undated}건은 싣지 않았습니다.")
    if digest.no_ledger_before:
        notes.append(f"발송 기록이 {_long_day(digest.no_ledger_before)}에 시작되어, 그 전에 결정되고 늦게 게시된 제재·회신은 빠졌을 수 있습니다.")
    return notes


def _count(digest: Digest) -> str:
    joint = sum(len(e.posts) - 1 for e in digest.entries)
    return f"새 글 {len(digest.entries)}건" + (f" (기관이 함께 낸 {joint}건은 묶음)" if joint else "")


def _span(digest: Digest) -> str:
    return f"{_long_day(digest.week.start)}~{_long_day(digest.week.end)}"


def _deadline_note(digest: Digest) -> str:
    parts = []
    if digest.later_deadlines:
        parts.append(f"그 뒤에 마감하는 예고가 {digest.later_deadlines}건 더 있습니다.")
    if digest.unread_deadlines:
        parts.append(f"마감일을 읽지 못한 지난주 예고 {len(digest.unread_deadlines)}건은 원문에서 확인하세요.")
    return " ".join(parts)


def subject(digest: Digest) -> str:
    week = digest.week
    end = f"{week.end.day}." if week.start.month == week.end.month else _day(week.end)
    return f"지난주 정리 {_day(week.start)}~{end} | 새 글 {len(digest.entries)}건"


# --- HTML ---------------------------------------------------------------------

def _h(text: str) -> str:
    return f'<h3 style="margin:26px 0 8px;font-size:16px;color:#0f172a">{escape(text)}</h3>'


def _p(text: str) -> str:
    return f'<p style="margin:4px 0;{_MUTED}">{escape(text)}</p>'


def _strip(sectors: tuple[str, ...]) -> str:
    cells = "".join(f'<b style="background:#1e3a8a;color:#fff;padding:1px 5px">{short}</b> ' if name in sectors
                    else f"{short} " for name, short in _SHORT.items())
    return f'<div style="margin:3px 0;font-size:11px;color:#94a3b8">{cells.rstrip()}</div>'


def _sources(entry: Entry) -> str:
    """'금융위 · 금감원 · 12. 24.' 묶은 글은 기관 이름마다 그 기관의 글로 간다."""
    if len(entry.posts) == 1:
        names = [escape(entry.posts[0].source_name)]
    else:
        names = [_link(_agency(p), p.url) for p in entry.posts]
    return " · ".join([*names, *filter(None, [escape(_when(entry.posts[0]))])])


def _item(entry: Entry, *, strip: bool = False) -> str:
    return (f'<li style="margin:0 0 9px">{_link(entry.title, entry.posts[0].url)}{_strip(entry.sectors) if strip else ""}'
            f'<div style="{_MUTED}">{_sources(entry)}</div></li>')


def _sanction_item(label: str, posts: list[Post]) -> str:
    names = ", ".join(_link(p.title, p.url) + (f" ({escape(w)})" if (w := _when(p)) else "") for p in posts)
    return f'<li style="margin:0 0 9px">{label}: {names}</li>'


def _ul(items: Iterable[str]) -> str:
    return f'<ul style="margin:0;padding-left:18px">{"".join(items)}</ul>'


def _deadline_rows(found: list[Deadline]) -> str:
    rows = []
    for d in found:
        meta = " · ".join(escape(x) for x in (d.post.source_name, ", ".join(sectors_of(d.post))) if x)
        day = f"{_day(d.date)}({_WEEKDAYS[d.date.weekday()]})" if d.date else "확인 필요"
        rows.append('<tr><td style="padding:6px 10px 6px 0;vertical-align:top;white-space:nowrap;font-weight:700">'
                    f'{day}</td><td style="padding:6px 0">의견 마감 · {_link(d.post.title, d.post.url)}'
                    f'<div style="{_MUTED}">{meta}</div></td></tr>')
    return f'<table role="presentation" cellpadding="0" cellspacing="0" style="font-size:14px">{"".join(rows)}</table>'


def html(digest: Digest) -> str:
    body = []
    if digest.problems:
        body.append('<div style="margin:0 0 12px;padding:8px 12px;background:#fef2f2;border-left:4px solid #b91c1c;font-size:13px">'
                    "다 읽지 못한 목록이 있어 빠진 글이 있을 수 있습니다.<br>"
                    + "<br>".join(f"{escape(name)}: {escape(why)}" for name, why in digest.problems) + "</div>")
    body.append(_h("다가오는 날짜"))
    found = digest.deadlines + digest.unread_deadlines
    body.append(_deadline_rows(found) if found else _p("2주 안에 마감하는 예고가 없습니다."))
    if note := _deadline_note(digest):
        body.append(_p(note))
    if picked := changes(digest):
        body += [_h(f"업권 이름이 적힌 규정·방안 {len(picked)}건"), _p(_LEGEND), _ul(_item(e, strip=True) for e in picked)]
    body.append(_h("지난주 글 전체"))
    body.append(_p("한 글에 여러 업권이 적혀 있으면 업권마다 되풀이해 싣습니다."))
    for name, entries in by_sector(digest.entries):
        rest, sanctions = _split_sanctions(entries)
        body.append(f'<h4 style="margin:16px 0 6px;font-size:14px;color:#1e3a8a">{name} {len(entries)}</h4>'
                    + _ul([*(_item(e) for e in rest), *(_sanction_item(*line) for line in sanctions)]))
    body += [_p(note) for note in _notes(digest)]
    return (f'<div style="margin:0;padding:16px 8px;background:#f1f5f9;font-family:{_FONT}">'
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:760px;margin:0 auto">'
            '<tr><td style="padding:20px 22px;background:#0f172a;color:#fff"><div style="font-size:11px;color:#94a3b8">LAW RADER KR</div>'
            '<div style="margin:6px 0 0;font-size:20px;font-weight:700">지난주 정리</div>'
            f'<div style="margin:4px 0 0;font-size:13px;color:#cbd5e1">{escape(_span(digest))} · {escape(_count(digest))}</div></td></tr>'
            '<tr><td style="padding:16px 22px;background:#fff;color:#0f172a;font-size:14px;line-height:1.55">'
            f'{"".join(body)}</td></tr><tr><td style="padding:14px 22px;background:#f8fafc;{_MUTED};line-height:1.6">'
            f"{escape(_FOOTER)}</td></tr></table></div>\n")


# --- 글자 본문 ------------------------------------------------------------------

def _text_item(entry: Entry) -> list[str]:
    meta = " · ".join(x for x in ("·".join(dict.fromkeys(_agency(p) for p in entry.posts)), _when(entry.posts[0])) if x)
    return [f"- {entry.title} ({meta})", *(f"  {p.url}" for p in entry.posts)]


def text(digest: Digest) -> str:
    lines = ["지난주 정리", f"{_span(digest)} · {_count(digest)}", ""]
    if digest.problems:
        lines += ["다 읽지 못한 목록이 있어 빠진 글이 있을 수 있습니다.", *(f"- {n}: {w}" for n, w in digest.problems), ""]
    lines.append("■ 다가오는 날짜")
    for d in digest.deadlines + digest.unread_deadlines:
        lines += [f"- {_day(d.date) or '확인 필요'} 의견 마감: {d.post.title}", f"  {d.post.url}"]
    if not digest.deadlines and not digest.unread_deadlines:
        lines.append("2주 안에 마감하는 예고가 없습니다.")
    if note := _deadline_note(digest):
        lines.append(note)
    if picked := changes(digest):
        lines += ["", f"■ 업권 이름이 적힌 규정·방안 {len(picked)}건"]
        for entry in picked:
            first, *links = _text_item(entry)
            lines += [first, f"  업권: {', '.join(entry.sectors)}", *links]
    lines += ["", "■ 지난주 글 전체"]
    for name, entries in by_sector(digest.entries):
        rest, sanctions = _split_sanctions(entries)
        lines += ["", f"[{name}] {len(entries)}"]
        for entry in rest:
            lines += _text_item(entry)
        for label, posts in sanctions:
            for post in posts:
                lines += [f"- {label}: {post.title}" + (f" ({w})" if (w := _when(post)) else ""), f"  {post.url}"]
    return "\n".join([*lines, "", *_notes(digest), "", _FOOTER]) + "\n"
