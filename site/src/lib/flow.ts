// The site's visitors, step by step (Painel → Ao vivo). One row per browser, under a random id it
// made up: no name, e-mail or IP. The steps are the last time each one happened.

import { createHash } from "node:crypto";
import type postgres from "postgres";
import { FREE_CLIPS, heldClips, isPro, type Plan } from "./accounts";
import { UNPAID_EVENTS } from "./payments";
import { underLimit } from "./rate-limit";

const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const EVENTS = ["view", "beat", "leave", "plans", "download", "send", "checkout"] as const;
const PATHS = ["/", "/planos", "/obrigado", "/termos", "/privacidade"];
const KEEP_DAYS = 180;
const BOT = /bot|crawl|spider|slurp|preview|headless|lighthouse|facebookexternalhit|monitor|curl|python|axios|node-fetch/i;

const clean = (value: unknown, max: number) =>
  (typeof value === "string" ? value : "").toLowerCase().replace(/[^\p{L}\p{N}._ -]/gu, "").trim().slice(0, max);

/** One signal from a visitor's page. Anything malformed is ignored in silence. */
export async function recordPulse(getSql: () => Promise<postgres.Sql>, input: unknown, headers: Headers, ip: string) {
  const data = (input && typeof input === "object" ? input : {}) as Record<string, unknown>;
  const id = String(data.id ?? "");
  const event = EVENTS.find((name) => name === data.event);
  const path = PATHS.find((name) => name === data.path);
  if (!ID.test(id) || !event || !path || BOT.test(headers.get("user-agent") || "bot")) return;
  const section = clean(data.section, 30);
  const sql = await getSql();

  if (event === "view") {
    // New rows are the only thing a stranger could pile up; the address is kept hashed, only to count.
    const who = createHash("sha256").update(`kortes-visita:${ip}`).digest("hex").slice(0, 24);
    if (!(await underLimit(sql, `visita:${who}`, 300, 3600))) return;
    const source = clean(data.source, 60) || "direto";
    const country = clean(headers.get("x-vercel-ip-country"), 2).toUpperCase();
    const state = clean(headers.get("x-vercel-ip-country-region"), 3).toUpperCase();
    const region = country === "BR" ? state : country;
    const thanks = path === "/obrigado";
    await sql`
      INSERT INTO visitors (id, source, campaign, device, region, landing, path, thanks_at)
      VALUES (${id}, ${source}, ${clean(data.campaign, 80)}, ${data.device === "celular" ? "celular" : "computador"}, ${region}, ${path}, ${path},
        CASE WHEN ${thanks}::boolean THEN now() END)
      ON CONFLICT (id) DO UPDATE SET
        visits = visitors.visits + CASE WHEN visitors.last_seen_at < now() - interval '30 minutes' THEN 1 ELSE 0 END,
        -- the last place that brought the person counts; coming back by typing the address does not erase it
        source = CASE WHEN EXCLUDED.source = 'direto' THEN visitors.source ELSE EXCLUDED.source END,
        campaign = CASE WHEN EXCLUDED.source = 'direto' THEN visitors.campaign ELSE EXCLUDED.campaign END,
        region = COALESCE(NULLIF(EXCLUDED.region, ''), visitors.region),
        path = EXCLUDED.path, section = '', last_seen_at = now(), left_at = NULL,
        thanks_at = COALESCE(EXCLUDED.thanks_at, visitors.thanks_at)`;
    if (Math.random() < 0.01) await sql`DELETE FROM visitors WHERE last_seen_at < now() - ${KEEP_DAYS} * interval '1 day'`;
    return;
  }
  const plan = data.plan === "monthly" || data.plan === "yearly" ? data.plan : "";
  await sql`
    UPDATE visitors SET last_seen_at = now(), path = ${path}, section = COALESCE(NULLIF(${section}, ''), section),
      left_at = CASE WHEN ${event === "leave"}::boolean THEN now() END,
      plans_at = CASE WHEN ${event === "plans"}::boolean THEN now() ELSE plans_at END,
      download_at = CASE WHEN ${event === "download"}::boolean THEN now() ELSE download_at END,
      sent_at = CASE WHEN ${event === "send"}::boolean THEN now() ELSE sent_at END,
      checkout_at = CASE WHEN ${event === "checkout"}::boolean THEN now() ELSE checkout_at END,
      checkout_plan = COALESCE(NULLIF(${plan}, ''), checkout_plan)
    WHERE id = ${id}`;
}

/** Ties a paid sale to the visit it came from, when Kirvano sends back the id our checkout link carried. */
export async function linkPurchase(sql: postgres.Sql, payload: string, accountId: string) {
  const id = payload.match(/k_([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/)?.[1];
  if (id) await sql`UPDATE visitors SET purchase_at = now(), account_id = ${accountId} WHERE id = ${id}`;
}

// ---------------------------------------------------------------- the panel
export const PERIODS = { hoje: "Hoje", "7d": "7 dias", "30d": "30 dias" } as const;
export type Period = keyof typeof PERIODS;

export type Visitor = {
  id: string; source: string; campaign: string; device: string; region: string; path: string; section: string; visits: number;
  first_seen_at: Date; last_seen_at: Date; plans_at: Date | null; download_at: Date | null; sent_at: Date | null;
  checkout_at: Date | null; checkout_plan: string; thanks_at: Date | null; purchase_at: Date | null; online: boolean; paying: boolean;
};
export type StageAccount = { id: string; email: string; name: string; seen: Date | null; cutting: boolean };
export type StageKey = "first_login" | "no_cut" | "free" | "exhausted" | "pro" | "expired";

/** Every account that is not blocked, by where it is on the way to Pro. */
export async function accountsByStage(sql: postgres.Sql) {
  const accounts = await sql<{ id: string; email: string; name: string; plan: Plan; plan_until: Date | null; has_password: boolean; seen: Date | null; jobs: boolean; cutting: boolean; used: number; held: number; extra: number }[]>`
    SELECT a.id, a.email, a.name, a.plan, a.plan_until, (a.password_hash IS NOT NULL) AS has_password,
      COALESCE(a.last_seen_at, a.last_login_at, a.created_at) AS seen,
      EXISTS (SELECT 1 FROM cut_jobs j WHERE j.account_id = a.id) OR EXISTS (SELECT 1 FROM free_clips c WHERE c.account_id = a.id) AS jobs,
      EXISTS (SELECT 1 FROM cut_jobs j WHERE j.account_id = a.id AND j.clips IS NULL AND j.created_at > now() - interval '12 hours') AS cutting,
      COALESCE((SELECT sum(c.clips) FROM free_clips c WHERE c.device = a.device AND a.device <> ''), 0)::int AS used,
      ${heldClips(sql, sql`a.device`)} AS held,
      COALESCE((SELECT d.extra_clips FROM free_devices d WHERE d.device = a.device), 0)::int AS extra
    FROM accounts a WHERE a.status <> 'blocked' ORDER BY cutting DESC, seen DESC NULLS LAST`;
  const stages: Record<StageKey, StageAccount[]> = { first_login: [], no_cut: [], free: [], exhausted: [], pro: [], expired: [] };
  for (const a of accounts) {
    const pro = isPro(a);
    const key: StageKey = pro
      ? a.has_password ? (a.jobs ? "pro" : "no_cut") : "first_login"
      : a.plan !== "free" ? "expired"
      : !a.has_password ? "first_login"
      : a.used - a.held >= FREE_CLIPS + a.extra ? "exhausted"
      : a.jobs ? "free" : "no_cut";
    stages[key].push({ id: a.id, email: a.email, name: a.name, seen: a.seen, cutting: a.cutting });
  }
  return stages;
}

/** Everything the page shows, for a period that ends now. */
export async function flowData(sql: postgres.Sql, period: Period) {
  const [{ since }] = await sql<{ since: Date }[]>`
    SELECT CASE WHEN ${period} = 'hoje'
      THEN date_trunc('day', now() AT TIME ZONE 'America/Sao_Paulo') AT TIME ZONE 'America/Sao_Paulo'
      ELSE now() - ${period === "30d" ? 30 : 7} * interval '1 day' END AS since`;
  const online = sql`(left_at IS NULL AND last_seen_at > now() - interval '60 seconds')`;
  const paying = sql`(COALESCE(checkout_at > now() - interval '20 minutes', false) AND NOT ${online}
    AND COALESCE(GREATEST(thanks_at, purchase_at), '-infinity') < checkout_at)`;

  const [[site], [app], sources, visitors, stages, unpaid] = await Promise.all([
    sql<{ visitors: number; plans: number; download: number; checkout: number; looked: number; online: number; paying: number }[]>`
      SELECT count(*)::int AS visitors,
        count(*) FILTER (WHERE plans_at >= ${since})::int AS plans,
        count(*) FILTER (WHERE download_at >= ${since} OR sent_at >= ${since})::int AS download,
        count(*) FILTER (WHERE checkout_at >= ${since})::int AS checkout,
        count(*) FILTER (WHERE NOT ${online} AND COALESCE(GREATEST(plans_at, download_at, sent_at, checkout_at, thanks_at, purchase_at), '-infinity') < ${since})::int AS looked,
        count(*) FILTER (WHERE ${online})::int AS online,
        count(*) FILTER (WHERE ${paying})::int AS paying
      FROM visitors WHERE last_seen_at >= ${since}`,
    sql<{ sales: number; cutting: number }[]>`
      SELECT
        (SELECT count(DISTINCT email) FROM payment_events WHERE applied AND event = 'SALE_APPROVED' AND created_at >= ${since})::int AS sales,
        (SELECT count(DISTINCT account_id) FROM cut_jobs WHERE clips IS NULL AND created_at > now() - interval '12 hours')::int AS cutting`,
    sql<{ source: string; visitors: number; online: number; bought: number }[]>`
      SELECT source, count(*)::int AS visitors, count(*) FILTER (WHERE ${online})::int AS online,
        count(*) FILTER (WHERE purchase_at >= ${since})::int AS bought
      FROM visitors WHERE last_seen_at >= ${since} GROUP BY source ORDER BY visitors DESC, source`,
    sql<Visitor[]>`
      SELECT *, ${online} AS online, ${paying} AS paying FROM visitors WHERE last_seen_at >= ${since}
      ORDER BY ${online} DESC, last_seen_at DESC LIMIT 500`,
    accountsByStage(sql),
    // Checkouts that stopped half-way, whose buyer has not paid since.
    sql<{ email: string; event: string; name: string | null; phone: string | null; created_at: Date }[]>`
      SELECT * FROM (
        SELECT DISTINCT ON (p.email) p.email, p.event, p.payload #>> '{customer,name}' AS name,
          p.payload #>> '{customer,phone_number}' AS phone, p.created_at
        FROM payment_events p
        WHERE p.event = ANY(${UNPAID_EVENTS}) AND p.email <> '' AND p.result NOT LIKE '%token%' AND p.created_at > now() - interval '30 days'
          AND NOT EXISTS (SELECT 1 FROM payment_events ok WHERE ok.email = p.email AND ok.applied
            AND ok.event IN ('SALE_APPROVED', 'SUBSCRIPTION_RENEWED') AND ok.created_at > p.created_at)
        ORDER BY p.email, p.created_at DESC) stopped
      ORDER BY created_at DESC LIMIT 200`,
  ]);

  return { since, site, app, sources, visitors, stages, unpaid };
}
