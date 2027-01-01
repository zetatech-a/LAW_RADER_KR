// 처리방침과 이용약관: 열리는 조건, 실제 저장소와의 일치, 국외 이전 칸.
import { beforeEach, expect, it } from "vitest";
import deployGuide from "../DEPLOY.md?raw";
import wranglerConfig from "../wrangler.jsonc?raw";
import { OTP_TTL_SEC } from "../src/auth";
import { SESSION_TTL_SEC } from "../src/http";
import { cleanup } from "../src/index";
import { STORED, TRANSFERS } from "../src/legal";
import type { Env } from "../src/env";
import { call, env, login, resetDb, sid } from "./helpers";

beforeEach(resetDb);

const OPEN: Env = { ...env, OPERATOR_NAME: "가짜 운영자", OPERATOR_CONTACT: "operator@example.com" };
const PAGES = ["/privacy", "/terms"];
const text = async (path: string, on = OPEN) => (await call("GET", path, { env: on })).text();

it("이름과 연락처가 모두 있어야 열리고 링크가 나온다", async () => {
  for (const closed of [env, { ...OPEN, OPERATOR_NAME: undefined }, { ...OPEN, OPERATOR_CONTACT: " " }]) {
    for (const path of PAGES) expect((await call("GET", path, { env: closed })).status).toBe(404);
    const index = await text("/", closed);
    expect(index).not.toContain("/privacy");
    expect(index).not.toContain("<!--");
  }
  const index = await text("/");
  for (const path of PAGES) {
    const res = await call("GET", path, { env: OPEN });
    expect(res.status).toBe(200);
    expect(res.headers.get("Content-Type")).toContain("text/html");
    expect(res.headers.get("Content-Security-Policy")).toContain("default-src 'none'");
    expect(res.headers.get("X-Frame-Options")).toBe("DENY");
    expect(index).toContain(`href="${path}"`);
    const body = await res.text();
    expect(body).toContain("가짜 운영자, operator@example.com");
    expect(body).not.toMatch(/<script|style=|\son[a-z]+=/i);
    expect((await call("POST", path, { env: OPEN, body: {} })).status).toBe(405);
  }
});

it("운영자 값은 글자로만 들어가고 공개 설정 파일에는 이름이 없다", async () => {
  const hostile = { ...OPEN, OPERATOR_NAME: `<img src=x onerror="1">`, OPERATOR_CONTACT: "$& a'b" };
  for (const path of PAGES) {
    const body = await text(path, hostile);
    expect(body).not.toContain("<img");
    expect(body).toContain("$&#38; a&#39;b");
  }
  expect(wranglerConfig).not.toMatch(/OPERATOR_(NAME|CONTACT)/);
});

it("데이터베이스의 모든 테이블이 처리방침에 있다", async () => {
  const { results } = await env.DB.prepare(
    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '_cf_%' AND name <> 'd1_migrations'",
  ).all<{ name: string }>();
  expect(STORED.map((s) => s.table).sort()).toEqual(results.map((r) => r.name).sort());
  const body = await text("/privacy");
  for (const s of STORED) for (const cell of [s.item, s.why, s.keep]) expect(body).toContain(cell);
});

it("보관 기간이 코드와 같고, 지우지 않는 테이블은 기간이 없다고 적는다", async () => {
  const keep = Object.fromEntries(STORED.map((s) => [s.table, s.keep]));
  expect(keep.otp_challenges).toContain(`${OTP_TTL_SEC / 60}분`);
  expect(keep.sessions).toContain(`${SESSION_TTL_SEC / 60}분`);
  // 정리가 실제로 지우는 테이블을 SQL 에서 읽어 글과 견준다.
  const swept: string[] = [];
  const DB = { prepare: (sql: string) => (swept.push(/DELETE FROM (\w+)/.exec(sql)![1]), { bind: () => null }), batch: async () => [] };
  await cleanup({ ...env, DB: DB as unknown as D1Database });
  for (const s of STORED) {
    expect(s.keep.includes("정리 때 지움"), s.table).toBe(swept.includes(s.table));
    if (s.personal && !swept.includes(s.table)) expect(s.keep).toContain("정해진 기간 없음");
  }
});

it("국외 이전의 모든 칸과 거부하는 방법이 있다", async () => {
  const body = await text("/privacy");
  expect(TRANSFERS.map((t) => t.who)).toEqual(["GitHub, Inc.", "Cloudflare, Inc.", "Google LLC"]);
  for (const t of TRANSFERS) for (const [key, cell] of Object.entries(t)) {
    expect(cell.trim(), `${t.who} ${key}`).not.toBe("");
    expect(body).toContain(cell);
  }
  expect(body).toContain("거부하는 방법과 효과");
});

it("이용약관이 베타·요약·자문·지연·그만 받기를 말하고 가격은 말하지 않는다", async () => {
  const body = await text("/terms");
  for (const said of ["무료로 쓰는 베타", "원문을 대신하지 않습니다", "법률 자문이나 해석을 제공하지 않습니다", "늦거나 글이 빠질 수", "모든 메일이 멈춥니다"]) {
    expect(body).toContain(said);
  }
  expect(body).not.toMatch(/요금|결제|\d+원/);
});

it("DEPLOY.md 의 지우는 명령이 그 사람의 것만 모두 지운다", async () => {
  await login("gone@example.com", ["stays@example.com"]);
  const gone = await sid("gone@example.com");
  await env.DB.batch([
    env.DB.prepare("INSERT INTO preferences VALUES (?1, 'selected', '[]', 1, 0)").bind(gone),
    env.DB.prepare("INSERT INTO otp_challenges VALUES (?1, ?2, 's', 0, 9999999999, 0)").bind(gone, "1".repeat(64)),
  ]);
  const sql = /"(DELETE FROM sessions [^"]+)"/.exec(deployGuide)![1].replaceAll("식별자", gone);
  for (const one of sql.split(";")) await env.DB.prepare(one).run();
  for (const t of ["sessions", "otp_challenges", "preferences"]) {
    expect((await env.DB.prepare(`SELECT count(*) AS n FROM ${t}`).first<{ n: number }>())!.n, t).toBe(0);
  }
  const left = await env.DB.prepare("SELECT subscriber FROM subscribers").all<{ subscriber: string }>();
  expect(left.results.map((r) => r.subscriber)).toEqual([await sid("stays@example.com")]);
});
