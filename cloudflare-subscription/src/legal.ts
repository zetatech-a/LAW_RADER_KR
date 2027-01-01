// 개인정보 처리방침(/privacy)과 이용약관(/terms).
//
// 글은 이 저장소의 코드가 실제로 하는 일만 적는다. 저장하는 테이블이 바뀌면 test/legal.test.ts 가 실패하므로 여기도 고친다.
// 운영자의 이름과 연락처는 Secret 으로만 받는다. 하나라도 없으면 두 페이지와 링크가 없다(404).

import { OTP_TTL_SEC } from "./auth";
import type { Env } from "./env";
import { SESSION_TTL_SEC } from "./http";

const BASIS_DATE = "2027-01-01"; // 글을 코드와 맞춰 본 날

export interface Operator {
  name: string;
  contact: string;
}

/** 이름과 연락처가 모두 있을 때만 값을 돌려준다. */
export function legalOperator(env: Env): Operator | null {
  const name = env.OPERATOR_NAME?.trim();
  const contact = env.OPERATOR_CONTACT?.trim();
  return name && contact ? { name, contact } : null;
}

export function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

const NO_LIMIT = "정해진 기간 없음. 지워 달라고 요청하면 지움";
const minutes = (sec: number) => `${sec / 60}분`;
const SWEEP = "기한이 지나면 하루 한 번 도는 정리 때 지움";

/** D1 의 모든 테이블. personal 이 false 인 것은 개인에 관한 값이 없다. */
export const STORED: { table: string; item: string; why: string; keep: string; personal: boolean }[] = [
  { table: "subscribers", item: "구독자 식별자(이메일 주소를 비밀 키로 바꾼 값), 구독 여부, 만든 시각과 바뀐 시각, 설정을 저장한 적이 있는지", why: "구독자인지 확인하고 설정을 찾음", keep: NO_LIMIT, personal: true },
  { table: "preferences", item: "구독자 식별자, 받을 기관, 바뀐 시각", why: "고른 기관의 메일만 보냄", keep: NO_LIMIT, personal: true },
  { table: "otp_challenges", item: "구독자 식별자, 인증번호를 바꾼 값, 틀린 횟수, 시각", why: "본인 확인", keep: `인증번호는 ${minutes(OTP_TTL_SEC)} 동안 유효. 쓰면 바로 지우고, ${SWEEP}`, personal: true },
  { table: "sessions", item: "구독자 식별자, 로그인 표시를 바꾼 값, 시각", why: "로그인 유지", keep: `로그인은 ${minutes(SESSION_TTL_SEC)} 동안 유효. 로그아웃하면 바로 지우고, ${SWEEP}`, personal: true },
  { table: "rate_limits", item: "이메일 주소와 접속 IP를 비밀 키로 바꾼 값, 요청 횟수", why: "너무 많은 요청을 막음", keep: `길게는 하루 동안 셈. ${SWEEP}`, personal: true },
  { table: "agencies", item: "기관 이름과 순서", why: "고를 수 있는 기관을 보임", keep: "개인에 관한 값이 아님", personal: false },
  { table: "service_meta", item: "데이터베이스 확인용 값", why: "데이터베이스가 바뀐 것을 알아챔", keep: "개인에 관한 값이 아님", personal: false },
];

/** D1 밖에서 다루는 것. 시험이 대조하지 못하므로 코드를 바꿀 때 사람이 함께 고친다. */
const ELSEWHERE: { where: string; item: string; why: string; keep: string }[] = [
  { where: "GitHub 비밀 설정", item: "이메일 주소", why: "메일을 받을 사람의 목록", keep: "구독을 그만두겠다고 요청해 목록에서 뺄 때까지" },
  { where: "Gmail(새 글 메일, 정리 메일)", item: "이메일 주소, 보낸 메일", why: "메일 발송", keep: "보낸 메일함에 남음. 운영자가 지울 때까지" },
  { where: "설정 페이지 → Google Apps Script → Gmail", item: "이메일 주소, 인증번호", why: "인증번호 메일 발송", keep: "설정 페이지는 이메일 주소를 저장하지 않음. 보낸 메일은 보낸 메일함에 남음" },
  { where: "Google Apps Script 속성", item: "이메일 주소를 비밀 키로 바꾼 값, 하루 발송 횟수, 요청마다의 임의 값", why: "같은 요청을 두 번 처리하지 않고 하루 발송 수를 지킴", keep: "지난 날짜의 것은 다음 인증번호 요청이 올 때 지움" },
  { where: "이용자의 브라우저", item: "로그인 쿠키 1개(설정 페이지에서만 씀)", why: "로그인 유지", keep: `${minutes(SESSION_TTL_SEC)}. 로그아웃하면 지움. 브라우저에서 쿠키를 막으면 로그인할 수 없음` },
  { where: "Cloudflare D1 시점 복원", item: "위 데이터베이스의 지난 모습", why: "잘못 지우거나 고친 것을 되돌림", keep: "지운 뒤에도 7일까지 남음. 운영자가 따로 받아 둔 백업 파일이 있으면 그 파일에도 남음" },
];

/** 국외 이전. 빈 칸이 있으면 시험이 실패한다. 확인하지 못한 것은 그렇게 적는다. */
export const TRANSFERS: Record<"who" | "contact" | "items" | "country" | "when" | "purpose" | "keep", string>[] = [
  {
    who: "GitHub, Inc.", contact: "dpo@github.com", items: "이메일 주소",
    country: "미국을 포함해 GitHub가 사업을 하는 여러 나라. 이 서비스의 값이 놓인 나라는 확인하지 못함",
    when: "구독자로 등록할 때와 메일을 보낼 때마다, 암호화된 통신으로", purpose: "받을 사람 목록 보관, 메일 발송 프로그램 실행",
    keep: "목록에서 뺄 때까지",
  },
  {
    who: "Cloudflare, Inc.", contact: "DPO@cloudflare.com", items: "이메일 주소(인증번호를 보낼 때 거쳐 가고 저장하지 않음), 접속 IP, 위 데이터베이스의 항목",
    country: "미국 회사. 데이터베이스가 놓인 나라는 확인하지 못함",
    when: "설정 페이지를 쓸 때와 메일을 보내기 전에, 암호화된 통신으로", purpose: "설정 페이지 운영, 설정 보관",
    keep: "위 표의 기간",
  },
  {
    who: "Google LLC", contact: "https://support.google.com/policies/contact/data_privacy_office", items: "이메일 주소, 인증번호, 보낸 메일",
    country: "미국 회사. 메일이 놓인 나라는 확인하지 못함",
    when: "메일과 인증번호를 보낼 때마다, 암호화된 통신으로", purpose: "메일 발송",
    keep: "운영자가 보낸 메일함에서 지울 때까지",
  },
];

const row = (...cells: string[]) => `<tr>${cells.map((c) => `<td>${escapeHtml(c)}</td>`).join("")}</tr>`;
const table = (heads: string[], rows: string[]) =>
  `<div class="scroll"><table><thead><tr>${heads.map((h) => `<th scope="col">${h}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`;

function page(title: string, body: string): string {
  return `<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>LAW RADER KR · ${title}</title>
<link rel="stylesheet" href="/app.css">
</head>
<body>
<main class="card wide">
  <p class="brand">LAW RADER KR</p>
  <h1>${title}</h1>
${body}
  <p class="legal"><a href="/">수신 기관 설정</a> <a href="/privacy">개인정보 처리방침</a> <a href="/terms">이용약관</a></p>
</main>
</body>
</html>
`;
}

export function privacyHtml(operator: Operator): string {
  const name = escapeHtml(operator.name);
  const contact = escapeHtml(operator.contact);
  return page("개인정보 처리방침", `
  <p>LAW RADER KR은 금융 규제 기관의 새 글을 메일로 보내는 무료 베타 서비스입니다. 이메일 주소를 메일 발송과 본인 확인에만 쓰고, 팔거나 광고에 쓰지 않습니다.</p>
  <h2>1. 설정 페이지의 데이터베이스에 저장하는 것</h2>
  <p>이메일 주소 원문, 인증번호, 로그인 표시는 저장하지 않습니다. 비밀 키나 한 방향 계산으로 바꾼 값만 저장합니다.</p>
  ${table(["항목", "목적", "보관 기간"], STORED.map((s) => row(s.item, s.why, s.keep)))}
  <h2>2. 그 밖에 다루는 것</h2>
  ${table(["어디", "항목", "목적", "보관 기간"], ELSEWHERE.map((e) => row(e.where, e.item, e.why, e.keep)))}
  <h2>3. 맡기는 곳과 국외 이전</h2>
  <p>아래 세 회사의 서비스로 운영하므로 개인정보가 국외로 이전됩니다. 이 밖의 곳에는 제공하지 않습니다.</p>
  ${table(["받는 자", "연락처", "항목", "나라", "시기와 방법", "목적", "보유 기간"], TRANSFERS.map((t) => row(t.who, t.contact, t.items, t.country, t.when, t.purpose, t.keep)))}
  <p><strong>거부하는 방법과 효과:</strong> 아래 연락처로 알려 주시면 구독자 목록에서 빼고 저장된 것을 지웁니다. 세 회사 없이는 메일을 보낼 수 없으므로, 거부하면 메일을 받을 수 없습니다.</p>
  <h2>4. 이용자의 권리와 지우는 방법</h2>
  <p>내 정보를 보거나, 고치거나, 지우거나, 처리를 멈추라고 요청할 수 있습니다. 아래 연락처로 구독 중인 이메일 주소에서 보내 주세요. 메일만 멈추려면 <a href="/">수신 기관 설정</a>에서 직접 할 수 있습니다. 이때 구독 정보는 남습니다.</p>
  <h2>5. 지키는 방법</h2>
  <p>통신을 암호화하고, 본인 확인 뒤에만 설정을 보이고, 비밀 값은 각 회사의 비밀 설정에만 둡니다. 받는 사람끼리는 서로의 주소가 보이지 않습니다.</p>
  <h2>6. 책임자와 연락처</h2>
  <p>${name}, ${contact}</p>
  <p class="hint">기준일 ${BASIS_DATE}. 내용이 바뀌면 이 페이지를 고칩니다.</p>`);
}

export function termsHtml(operator: Operator): string {
  return page("이용약관", `
  <h2>1. 서비스</h2>
  <p>금융 규제 기관이 공개한 새 글을 모아 메일로 보냅니다. 지금은 초대받은 사람이 무료로 쓰는 베타입니다. 내용과 방식은 바뀔 수 있습니다.</p>
  <h2>2. AI 요약</h2>
  <p>메일의 요약은 AI가 만든 것이어서 틀리거나 빠진 것이 있을 수 있습니다. 요약은 원문을 대신하지 않습니다. 중요한 판단은 원문을 보고 하세요.</p>
  <h2>3. 법률 자문이 아님</h2>
  <p>이 서비스는 법률 자문이나 해석을 제공하지 않습니다.</p>
  <h2>4. 늦거나 빠질 수 있음</h2>
  <p>기관의 사이트나 메일 서비스에 문제가 있으면 메일이 늦거나 글이 빠질 수 있습니다. 기한이 있는 일은 기관의 사이트에서 직접 확인하세요.</p>
  <h2>5. 그만 받기</h2>
  <p><a href="/">수신 기관 설정</a>에서 로그인한 뒤 「선택한 기관만 수신」을 고르고 기관을 모두 해제해 저장하면 모든 메일이 멈춥니다. 구독 정보까지 지우려면 아래 연락처로 알려 주세요.</p>
  <h2>6. 연락처</h2>
  <p>${escapeHtml(operator.name)}, ${escapeHtml(operator.contact)}</p>
  <p class="hint">기준일 ${BASIS_DATE}.</p>`);
}
