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
from .digest_kinds import ENACTED, NOTICE, PLAN, SANCTION, SANCTION_SOURCES
from .models import Post
from .notifier import _AI_NOTICE as AI_NOTICE
from .notifier import _PREFERENCES_LABEL as PREFERENCES_LABEL
from .sectors import SECTORS, sectors_of

if TYPE_CHECKING:
    from .digest import Digest, Entry, Month

_FONT = "-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',Roboto,Arial,sans-serif"
_WEEKDAYS = "월화수목금토일"
# 업권 칸의 줄인 이름. 개인정보는 업권이 아니라 분야라 칸에 넣지 않는다.
_SHORT = {"대부": "대부", "은행": "은행", "저축은행": "저축", "상호금융": "상호", "보험": "보험", "금융투자": "금투",
          "여신전문": "여전", "온라인투자연계금융": "온투", "전자금융": "전금", "가상자산": "가상"}
_NO_SECTOR = "업권 이름이 없는 글"
_LEGEND = ("색이 있는 칸은 제목이나 본문의 대상 문구에 그 업권의 이름이 적혀 있다는 뜻입니다. 색이 없다고 적용되지 않는다는 뜻은 아닙니다.")
_FOOTER = ("금융위원회·금융감독원·금융규제포털·개인정보보호위원회·의안정보시스템의 게시물을 모아 정리한 메일입니다. "
           "법률 자문이나 해석이 아니며, 판단하시기 전에 원문을 확인하세요.")
_FOR_EVERYONE = ("모든 기관의 글을 담습니다. 기관 고르기는 매일 보내는 새 글 메일에만 적용되고, "
                 "모든 알림을 일시중지하면 이 메일도 함께 멈춥니다. 일시중지하려면 수신 기관 설정 화면에서 "
                 "'선택한 기관만 수신'을 고르고 기관을 모두 해제한 뒤 저장하세요.")
_MUTED = "color:#64748b;font-size:12px"
_CELL = "padding:5px 0;vertical-align:top;border-bottom:1px solid #e2e8f0"
_NOTHING_AHEAD = "가까운 때에 마감하는 예고가 없습니다."
_REPLY_NOTE = "해당 사안을 전제로 한 회신이며 법적 구속력이 없습니다."
_MONTH_NOTE = "소스와 제목의 낱말로 나눈 것이라 빠지거나 잘못 나뉜 글이 있을 수 있습니다. 나누지 못한 글은 건수에만 들어 있습니다."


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
    """규정·방안 가운데 업권의 이름이나 대상을 적은 문구가 있는 것. 여러 업권이 적힌 것부터."""
    found = [e for e in digest.entries
             if e.kind in (NOTICE, ENACTED, PLAN) and (set(e.sectors) & set(_SHORT) or e.phrases.target)]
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
    rest = [e for e in entries if e.kind != SANCTION]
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
    if digest.month and digest.month.lost:
        notes.append(f"지난달에 알린 글 가운데 {digest.month.lost}건도 기관 목록에서 다시 찾지 못했습니다.")
    if digest.no_ledger_before:
        notes.append(f"발송 기록이 {_long_day(digest.no_ledger_before)}에 시작되어, 그 전에 결정되고 늦게 게시된 제재·회신은 빠졌을 수 있습니다.")
    return notes


def _count(digest: Digest) -> str:
    joint = sum(len(e.posts) - 1 for e in digest.entries)
    return f"새 글 {len(digest.entries)}건" + (f" (기관이 함께 낸 {joint}건은 묶음)" if joint else "")


def _span(digest: Digest) -> str:
    return f"{_long_day(digest.week.start)}~{_long_day(digest.week.end)}"


def _week_line(digest: Digest) -> str:
    return f"{_span(digest)} · {_count(digest)}"


def _footer(digest: Digest) -> str:
    return " ".join([_FOOTER, *([AI_NOTICE] if _has_gist(digest) else []), _FOR_EVERYONE])


def _settings_link(digest: Digest) -> str:
    return (f' <a href="{escape(digest.settings_url)}" style="color:#64748b">{PREFERENCES_LABEL}</a>'
            if digest.settings_url.startswith("https://") else "")


def _deadline_note(digest: Digest) -> str:
    parts = []
    if digest.later_deadlines:
        parts.append(f"그 뒤에 마감하는 예고가 {digest.later_deadlines}건 더 있습니다.")
    if digest.unread_deadlines:
        parts.append(f"마감일을 읽지 못한 지난주 예고 {len(digest.unread_deadlines)}건은 원문에서 확인하세요.")
    return " ".join(parts)


def _month_name(month: Month) -> str:
    return f"{month.period.start.month}월"


def _title(digest: Digest) -> str:
    return f"{_month_name(digest.month)} 정리와 지난주 정리" if digest.month else "지난주 정리"


def _month_span(month: Month) -> str:
    return f"{_month_name(month)} {month.period.start.day}일~{month.period.end.day}일 · 글 {sum(n for _, n in month.counts)}건"


def _month_sectors(month: Month) -> list[tuple[str, list[Entry]]]:
    return by_sector(e for entries in month.groups.values() for e in entries)


def _entry_deadline(entry: Entry) -> str:
    days = sorted({d.date for d in entry.deadlines if d.date})
    if len(days) > 1:
        return f"의견 마감 {_day(days[0])}~{_day(days[-1])}"
    return f"의견 마감 {_day(days[0])}" if days else ""


def subject(digest: Digest) -> str:
    if month := digest.month:
        return (f"{_month_name(month)} 정리 | 시행·확정 {len(month.groups[ENACTED])}건, "
                f"의견 받는 규정 {len(month.groups[NOTICE])}건 (지난주 정리 포함)")
    week = digest.week
    end = f"{week.end.day}." if week.start.month == week.end.month else _day(week.end)
    return f"지난주 정리 {_day(week.start)}~{end} | 새 글 {len(digest.entries)}건"


# --- HTML ---------------------------------------------------------------------

def _h(text: str) -> str:
    return f'<h3 style="margin:26px 0 8px;font-size:16px;color:#0f172a">{escape(text)}</h3>'


def _p(text: str) -> str:
    return f'<p style="margin:4px 0;{_MUTED}">{escape(text)}</p>'


def _strip(sectors: tuple[str, ...]) -> str:
    if not set(sectors) & set(_SHORT):
        return ""
    cells = "".join(f'<b style="background:#1e3a8a;color:#fff;padding:1px 5px">{short}</b> ' if name in sectors
                    else f"{short} " for name, short in _SHORT.items())
    return f'<div style="margin:3px 0;font-size:11px;color:#94a3b8">{cells.rstrip()}</div>'


def _sources(entry: Entry) -> str:
    """'금융위 · 금감원 · 12. 24.' 묶은 글은 기관 이름마다 그 기관의 글로 간다."""
    if len({p.source_key for p in entry.posts}) == 1:
        names = [escape(entry.posts[0].source_name)]
    else:
        names = [_link(_agency(p), p.url) for p in entry.posts]
    return " · ".join([*names, *(escape(x) for x in (_when(entry.posts[0]), _entry_deadline(entry)) if x)])


def _same_content(entry: Entry) -> tuple[Post, ...]:
    """내용이 같은 다른 예고. 두 기관이 함께 낸 글은 기관 이름에 링크가 있으므로 여기 넣지 않는다."""
    return tuple(p for p in entry.posts[1:] if p.source_key == entry.posts[0].source_key)


def _said(entry: Entry) -> list[tuple[str, str]]:
    """본문에서 확인한 문구와 AI 요약. (이름, 글) 순서대로."""
    said = entry.phrases
    quotes = [(name, f"“{words}”") for name, words in (("원문 표기", said.target), ("시점", said.when)) if words]
    return quotes + ([("AI 요약", said.gist)] if said.gist else [])


def _said_html(entry: Entry) -> str:
    return "".join(f'<div style="font-size:13px"><span style="color:#64748b">{name}</span> {escape(words)}</div>'
                   for name, words in _said(entry))


def _has_gist(digest: Digest) -> bool:
    """AI 문장이 실제로 실리는지. 업권별 글 전체에는 싣지 않는다."""
    shown = [*changes(digest), *(e for es in (digest.month.groups.values() if digest.month else ()) for e in es)]
    return any(e.phrases.gist for e in shown)


def _item(entry: Entry, *, strip: bool = False) -> str:
    return (f'<li style="margin:0 0 9px">{_link(entry.title, entry.posts[0].url)}{_strip(entry.sectors) if strip else ""}'
                        + (_said_html(entry) if strip else "")
            + (f'<div style="{_MUTED}">같은 내용: {", ".join(_link(p.title, p.url) for p in same)}</div>'
               if (same := _same_content(entry)) else "")
            + f'<div style="{_MUTED}">{_sources(entry)}</div></li>')


def _sanction_item(label: str, posts: list[Post]) -> str:
    names = ", ".join(_link(p.title, p.url) + (f" ({escape(w)})" if (w := _when(p)) else "") for p in posts)
    return f'<li style="margin:0 0 9px">{label}: {names}</li>'


def _ul(items: Iterable[str]) -> str:
    return f'<ul style="margin:0;padding-left:18px">{"".join(items)}</ul>'


def _ahead(digest: Digest) -> list[tuple[date | None, str, Post, str]]:
    """다가오는 날짜: (날, 무슨 날, 글, 덧붙일 말). 가까운 순서이고 날짜를 못 읽은 예고는 맨 뒤다."""
    rows: list[tuple[date | None, str, Post, str]] = [
        *((d.date, "의견 마감", d.post, ", ".join(sectors_of(d.post))) for d in digest.deadlines),
        *((day, "시행·시작", e.posts[0], f"“{e.phrases.when}”") for day, e in digest.starts)]
    rows.sort(key=lambda r: r[0] or date.max)
    return rows + [(None, "의견 마감", d.post, ", ".join(sectors_of(d.post))) for d in digest.unread_deadlines]


def _date_rows(digest: Digest) -> str:
    rows = []
    for on, what, post, more in _ahead(digest):
        meta = " · ".join(escape(x) for x in (post.source_name, more) if x)
        day = f"{_day(on)}({_WEEKDAYS[on.weekday()]})" if on else "확인 필요"
        rows.append('<tr><td style="padding:6px 10px 6px 0;vertical-align:top;white-space:nowrap;font-weight:700">'
                    f'{day}</td><td style="padding:6px 0">{what} · {_link(post.title, post.url)}'
                    f'<div style="{_MUTED}">{meta}</div></td></tr>')
    if not rows:
        return ""
    return f'<table role="presentation" cellpadding="0" cellspacing="0" style="font-size:14px">{"".join(rows)}</table>'


def _month_html(month: Month) -> list[str]:
    body = [f'<h2 style="margin:28px 0 0;padding-top:14px;border-top:2px solid #0f172a;font-size:18px">{_month_name(month)} 정리</h2>',
            _p(_month_span(month)), _p(_LEGEND)]
    for kind, entries in month.groups.items():
        body.append(_h(f"{kind} {len(entries)}건"))
        body.append(_ul(_item(e, strip=True) for e in entries) if entries else _p("제목으로 가려낸 글이 없습니다."))
    if month.replies:
        body += [_h(f"회신 사례 {len(month.replies)}건"), _p(_REPLY_NOTE),
                 _ul(f'<li style="margin:0 0 6px">{_link(p.title, p.url)} <span style="{_MUTED}">{escape(_when(p))}</span></li>'
                     for p in month.replies)]
    rows = "".join(f'<tr><th style="{_CELL};text-align:left;white-space:nowrap;padding-right:12px">{name}</th><td style="{_CELL}">'
                   + "<br>".join(escape(e.title) for e in entries) + "</td></tr>" for name, entries in _month_sectors(month))
    if rows:
        body += [_h("업권별로 다시 보기"), f'<table role="presentation" cellpadding="0" cellspacing="0" style="font-size:13px">{rows}</table>']
    return [*body, _h(f"{_month_name(month)}에 올라온 글"),
            _p(", ".join(f"{name} {n}건" for name, n in month.counts)), _p(_MONTH_NOTE)]


def html(digest: Digest) -> str:
    body = []
    if digest.problems:
        body.append('<div style="margin:0 0 12px;padding:8px 12px;background:#fef2f2;border-left:4px solid #b91c1c;font-size:13px">'
                    "다 읽지 못한 목록이 있어 빠진 글이 있을 수 있습니다.<br>"
                    + "<br>".join(f"{escape(name)}: {escape(why)}" for name, why in digest.problems) + "</div>")
    body.append(_h("다가오는 날짜"))
    body.append(_date_rows(digest) or _p(_NOTHING_AHEAD))
    if note := _deadline_note(digest):
        body.append(_p(note))
    if digest.month:
        body += _month_html(digest.month)
        body += ['<h2 style="margin:28px 0 0;padding-top:14px;border-top:2px solid #0f172a;font-size:18px">지난주 정리</h2>', _p(_week_line(digest))]
    if picked := changes(digest):
        body += [_h(f"규정·방안 {len(picked)}건"), _p(_LEGEND), _ul(_item(e, strip=True) for e in picked)]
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
            '<div style="margin:6px 0 0;font-size:20px;font-weight:700">'
            f'{escape(_title(digest))}</div>'
            f'<div style="margin:4px 0 0;font-size:13px;color:#cbd5e1">{escape(_month_span(digest.month) if digest.month else _week_line(digest))}</div></td></tr>'
            '<tr><td style="padding:16px 22px;background:#fff;color:#0f172a;font-size:14px;line-height:1.55">'
            f'{"".join(body)}</td></tr><tr><td style="padding:14px 22px;background:#f8fafc;{_MUTED};line-height:1.6">'
            f"{escape(_footer(digest))}{_settings_link(digest)}</td></tr></table></div>\n")


# --- 글자 본문 ------------------------------------------------------------------

def _text_item(entry: Entry) -> list[str]:
    meta = " · ".join(x for x in ("·".join(dict.fromkeys(_agency(p) for p in entry.posts)), _when(entry.posts[0])) if x)
    same = _same_content(entry)
    links = [line for p in entry.posts for line in ([f"  같은 내용: {p.title}"] if p in same else []) + [f"  {p.url}"]]
    return [f"- {entry.title} ({meta})", *links]


def _month_text(month: Month) -> list[str]:
    lines = ["", f"◆ {_month_name(month)} 정리", _month_span(month)]
    for kind, entries in month.groups.items():
        lines += ["", f"■ {kind} {len(entries)}건"]
        for entry in entries:
            first, *links = _text_item(entry)
            lines += [first, *([f"  업권: {', '.join(entry.sectors)}"] if entry.sectors else []),
                      *(f"  {n}: {w}" for n, w in _said(entry)),
                      *([f"  {when}"] if (when := _entry_deadline(entry)) else []), *links]
    if month.replies:
        lines += ["", f"■ 회신 사례 {len(month.replies)}건", _REPLY_NOTE]
        for post in month.replies:
            lines += [f"- {post.title} ({_when(post)})", f"  {post.url}"]
    if again := _month_sectors(month):
        lines += ["", "■ 업권별로 다시 보기", *(f"[{name}] " + " / ".join(e.title for e in entries) for name, entries in again)]
    return [*lines, "", f"■ {_month_name(month)}에 올라온 글", ", ".join(f"{name} {n}건" for name, n in month.counts), _MONTH_NOTE]


def text(digest: Digest) -> str:
    lines = [_title(digest), _month_span(digest.month) if digest.month else _week_line(digest), ""]
    if digest.problems:
        lines += ["다 읽지 못한 목록이 있어 빠진 글이 있을 수 있습니다.", *(f"- {n}: {w}" for n, w in digest.problems), ""]
    lines.append("■ 다가오는 날짜")
    ahead = _ahead(digest)
    for on, what, post, _ in ahead:
        lines += [f"- {_day(on) or '확인 필요'} {what}: {post.title}", f"  {post.url}"]
    if not ahead:
        lines.append(_NOTHING_AHEAD)
    if note := _deadline_note(digest):
        lines.append(note)
    if digest.month:
        lines += [*_month_text(digest.month), "", "◆ 지난주 정리", _week_line(digest)]
    if picked := changes(digest):
        lines += ["", f"■ 규정·방안 {len(picked)}건"]
        for entry in picked:
            first, *links = _text_item(entry)
            lines += [first, f"  업권: {', '.join(entry.sectors)}", *(f"  {n}: {w}" for n, w in _said(entry)), *links]
    lines += ["", "■ 지난주 글 전체"]
    for name, entries in by_sector(digest.entries):
        rest, sanctions = _split_sanctions(entries)
        lines += ["", f"[{name}] {len(entries)}"]
        for entry in rest:
            lines += _text_item(entry)
        for label, posts in sanctions:
            for post in posts:
                lines += [f"- {label}: {post.title}" + (f" ({w})" if (w := _when(post)) else ""), f"  {post.url}"]
    link = [f"{PREFERENCES_LABEL}: {digest.settings_url}"] if digest.settings_url.startswith("https://") else []
    return "\n".join([*lines, "", *_notes(digest), "", _footer(digest), *link]) + "\n"
