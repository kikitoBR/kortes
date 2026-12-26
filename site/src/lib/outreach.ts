// Messages the owner starts from the panel: to one customer or to a group. Each person gets
// their own conversation (support_threads), so it shows in the app's support button and they
// can answer. `batch` marks what was sent together and keeps a repeated click from sending twice.

import type postgres from "postgres";

import { accountsByStage, type StageAccount, type StageKey } from "./flow";
import { MESSAGE_MAX, subjectFrom } from "./support";

/** Who can get a message at once. People who never signed in have no app to read it in. */
export const GROUPS = {
  all: { label: "Todos que usam o app", about: "Todo mundo que já entrou na conta.", stages: ["no_cut", "free", "exhausted", "pro", "expired"] },
  no_cut: { label: "Ainda não cortou", about: "Entrou no app e não cortou nada.", stages: ["no_cut"] },
  free: { label: "Testando grátis", about: "Está usando os cortes grátis.", stages: ["free"] },
  exhausted: { label: "Grátis acabou", about: "Usou todos os cortes grátis.", stages: ["exhausted"] },
  pro: { label: "Pro ativo", about: "Paga e já corta.", stages: ["pro"] },
  expired: { label: "Pro vencido", about: "Já foi Pro e não renovou.", stages: ["expired"] },
} as const satisfies Record<string, { label: string; about: string; stages: readonly StageKey[] }>;
export type GroupKey = keyof typeof GROUPS;
export const isGroup = (value: unknown): value is GroupKey => typeof value === "string" && Object.hasOwn(GROUPS, value);

export async function groupMembers(sql: postgres.Sql): Promise<Record<GroupKey, StageAccount[]>> {
  const stages = await accountsByStage(sql);
  return Object.fromEntries(
    Object.entries(GROUPS).map(([key, group]) => [key, group.stages.flatMap((stage) => stages[stage])]),
  ) as Record<GroupKey, StageAccount[]>;
}

/** One new conversation per account, all or nothing; `gift` adds free cuts to their PC in the same step. Returns how many were sent (0 = this batch already went out). */
export async function sendMessage(sql: postgres.Sql, options: { batch: string; label: string; accounts: string[]; body: string; gift?: number }): Promise<number> {
  const body = options.body.replace(/\r\n/g, "\n").trim().slice(0, MESSAGE_MAX);
  if (!body || !options.accounts.length) return 0;
  const sent = await sql`
    WITH threads AS (
      INSERT INTO support_threads (license_hash, account_id, license_name, device, app_version, category, subject, status, batch, batch_label)
      SELECT a.license_hash, a.id, a.email, a.device, a.app_version, 'team', ${subjectFrom(body)}, 'answered', ${options.batch}, ${options.label}
      FROM accounts a WHERE a.id = ANY(${options.accounts}::uuid[]) AND a.status <> 'blocked'
      ON CONFLICT (batch, account_id) WHERE batch IS NOT NULL DO NOTHING
      RETURNING id, device),
    gifts AS (
      INSERT INTO free_devices (device, extra_clips) SELECT DISTINCT device, ${options.gift ?? 0}::int FROM threads WHERE device <> '' AND ${options.gift ?? 0}::int > 0
      ON CONFLICT (device) DO UPDATE SET extra_clips = free_devices.extra_clips + EXCLUDED.extra_clips)
    INSERT INTO support_messages (thread_id, author, body) SELECT id, 'admin', ${body} FROM threads RETURNING id`;
  return sent.length;
}

export type Sending = {
  batch: string; label: string; subject: string; sent_at: Date;
  people: { thread: string; email: string; delivered: boolean; replied: boolean }[];
};

/** What was sent from the panel, newest first, and how far each message got. */
export async function sendings(sql: postgres.Sql): Promise<Sending[]> {
  return sql<Sending[]>`
    SELECT t.batch, min(t.batch_label) AS label, min(t.subject) AS subject, min(t.created_at) AS sent_at,
      json_agg(json_build_object('thread', t.id, 'email', t.license_name, 'delivered', t.delivered_at IS NOT NULL, 'replied', r.replied)
        ORDER BY r.replied DESC, (t.delivered_at IS NOT NULL) DESC, t.license_name) AS people
    FROM support_threads t
    CROSS JOIN LATERAL (SELECT EXISTS (SELECT 1 FROM support_messages m WHERE m.thread_id = t.id AND m.author = 'customer') AS replied) r
    WHERE t.batch IS NOT NULL GROUP BY t.batch ORDER BY sent_at DESC LIMIT 100`;
}
