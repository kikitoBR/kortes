import { createHash } from "node:crypto";
import postgres from "postgres";

// One client per server instance. Neon/Vercel Postgres and a local Postgres both work.
const globalForDb = globalThis as unknown as { kortesSql?: postgres.Sql; kortesSchema?: Promise<void> };

/** A setup problem the panel shows as is (no secrets in the message). */
export class SetupProblem extends Error {}

/** DATABASE_URL, or what the Vercel/Neon integration created (maybe with a custom prefix). */
export function databaseUrl(): string | undefined {
  const env = process.env;
  const direct = env.DATABASE_URL || env.POSTGRES_URL;
  if (direct) return direct;
  const key = Object.keys(env).find(
    (name) => /_URL$/.test(name) && !/UNPOOLED|NON_POOLING/.test(name) && /^postgres(ql)?:\/\//.test(env[name] || ""),
  );
  return key ? env[key] : undefined;
}

/** What went wrong with the database, in words that are safe to show. */
export function describeDbError(error: unknown): string {
  if (error instanceof SetupProblem) return error.message;
  const e = error as { code?: string; message?: string };
  const code = e?.code ? ` (${e.code})` : "";
  if (e?.code === "28P01") return "O banco recusou o usuário/senha do DATABASE_URL.";
  if (e?.code === "ENOTFOUND" || e?.code === "ECONNREFUSED" || e?.code === "ETIMEDOUT") return `Não deu para conectar ao banco${code}. Confira o DATABASE_URL.`;
  return `Erro no banco${code}: ${String(e?.message || error).replace(/postgres(ql)?:\/\/\S+/g, "[url]").slice(0, 300)}`;
}

function client(): postgres.Sql {
  if (!globalForDb.kortesSql) {
    const url = databaseUrl();
    if (!url) throw new SetupProblem("Nenhum banco configurado: conecte um Postgres (Neon) ao projeto na Vercel, em Storage, ou defina DATABASE_URL.");
    const local = /@(localhost|127\.0\.0\.1)[:/]/.test(url);
    globalForDb.kortesSql = postgres(url, {
      max: 3,
      idle_timeout: 20,
      ssl: local ? false : "require",
      // Pooled (PgBouncer) connections do not keep prepared statements.
      prepare: false,
    });
  }
  return globalForDb.kortesSql;
}

const SCHEMA = `
CREATE TABLE IF NOT EXISTS support_threads (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  license_hash text NOT NULL,
  license_name text NOT NULL DEFAULT '',
  device text NOT NULL DEFAULT '',
  app_version text NOT NULL DEFAULT '',
  category text NOT NULL,
  subject text NOT NULL,
  contact text NOT NULL DEFAULT '',
  status text NOT NULL DEFAULT 'open',
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS support_threads_license ON support_threads (license_hash, updated_at DESC);
CREATE INDEX IF NOT EXISTS support_threads_status ON support_threads (status, updated_at DESC);
CREATE TABLE IF NOT EXISTS support_messages (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  thread_id uuid NOT NULL REFERENCES support_threads(id) ON DELETE CASCADE,
  author text NOT NULL,
  body text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS support_messages_thread ON support_messages (thread_id, created_at);
CREATE TABLE IF NOT EXISTS announcements (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  title text NOT NULL,
  description text NOT NULL,
  action text NOT NULL DEFAULT '',
  href text NOT NULL DEFAULT '',
  is_published boolean NOT NULL DEFAULT false,
  published_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
-- Accounts (Kortes Desktop sign-in). One computer per account; the free cuts are
-- counted per computer, so a second free account on the same PC gets nothing new.
CREATE TABLE IF NOT EXISTS accounts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL UNIQUE,
  password_hash text,
  name text NOT NULL DEFAULT '',
  plan text NOT NULL DEFAULT 'free',
  plan_until timestamptz,
  status text NOT NULL DEFAULT 'active',
  device text NOT NULL DEFAULT '',
  device_bound_at timestamptz,
  license_id text NOT NULL DEFAULT '',
  license_hash text NOT NULL DEFAULT '',
  source text NOT NULL DEFAULT 'app',
  notes text NOT NULL DEFAULT '',
  last_login_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS account_sessions (
  token_hash text PRIMARY KEY,
  account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  device text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS account_sessions_account ON account_sessions (account_id);
CREATE TABLE IF NOT EXISTS free_devices (
  device text PRIMARY KEY,
  extra_clips integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS free_clips (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  device text NOT NULL,
  account_id uuid REFERENCES accounts(id) ON DELETE SET NULL,
  source_key text NOT NULL,
  clips integer NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (device, source_key)
);
ALTER TABLE free_clips ADD COLUMN IF NOT EXISTS clips integer NOT NULL DEFAULT 1;
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS license_hash text NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS password_resets (
  token_hash text PRIMARY KEY,
  account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
  expires_at timestamptz NOT NULL,
  used_at timestamptz
);
CREATE TABLE IF NOT EXISTS payment_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  provider text NOT NULL,
  event text NOT NULL DEFAULT '',
  email text NOT NULL DEFAULT '',
  result text NOT NULL DEFAULT '',
  payload jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE payment_events ADD COLUMN IF NOT EXISTS dedupe_key text NOT NULL DEFAULT '';
ALTER TABLE payment_events ADD COLUMN IF NOT EXISTS applied boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS payment_events_dedupe ON payment_events (dedupe_key) WHERE applied;
-- Every video or live an account cuts (any plan) and how many cuts it made
-- (clips NULL while it runs). Painel → Clientes.
CREATE TABLE IF NOT EXISTS cut_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  account_id uuid REFERENCES accounts(id) ON DELETE CASCADE,
  device text NOT NULL DEFAULT '',
  source_key text NOT NULL DEFAULT '',
  kind text NOT NULL DEFAULT 'video',
  title text NOT NULL DEFAULT '',
  free boolean NOT NULL DEFAULT false,
  clips integer,
  app_version text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS cut_jobs_account ON cut_jobs (account_id, created_at DESC);
-- Why it gave no cut (or stopped half-way), told by the app from 1.0.19 on.
ALTER TABLE cut_jobs ADD COLUMN IF NOT EXISTS error text NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS app_version text NOT NULL DEFAULT '';
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS last_seen_at timestamptz;
-- What the license server was last told (NULL = never confirmed): when it differs from
-- the account's plan, the next call from the app tells it again (keepLicenseInStep).
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS license_pro boolean;
-- Conversations belong to the account: its license key changes on every sign-in.
ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS account_id uuid REFERENCES accounts(id) ON DELETE SET NULL;
UPDATE support_threads t SET account_id = a.id FROM accounts a
  WHERE t.account_id IS NULL AND (t.license_hash = a.license_hash OR lower(t.license_name) = a.email);
CREATE INDEX IF NOT EXISTS support_threads_account ON support_threads (account_id, updated_at DESC);
-- Conversations started from the panel (lib/outreach.ts): what was sent together, and when the app got it.
ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS batch uuid;
ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS batch_label text NOT NULL DEFAULT '';
ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS delivered_at timestamptz;
CREATE UNIQUE INDEX IF NOT EXISTS support_threads_batch ON support_threads (batch, account_id) WHERE batch IS NOT NULL;
-- Visitors of the site, one row per browser under a random id (lib/flow.ts, Painel → Ao vivo).
CREATE TABLE IF NOT EXISTS visitors (
  id uuid PRIMARY KEY,
  source text NOT NULL DEFAULT 'direto',
  campaign text NOT NULL DEFAULT '',
  device text NOT NULL DEFAULT '',
  region text NOT NULL DEFAULT '',
  landing text NOT NULL DEFAULT '/',
  path text NOT NULL DEFAULT '/',
  section text NOT NULL DEFAULT '',
  visits integer NOT NULL DEFAULT 1,
  first_seen_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  left_at timestamptz,
  plans_at timestamptz,
  download_at timestamptz,
  sent_at timestamptz,
  checkout_at timestamptz,
  checkout_plan text NOT NULL DEFAULT '',
  thanks_at timestamptz,
  purchase_at timestamptz,
  account_id uuid REFERENCES accounts(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS visitors_seen ON visitors (last_seen_at DESC);
CREATE INDEX IF NOT EXISTS payment_events_email ON payment_events (email, created_at DESC);
-- The owner's AssemblyAI and Groq keys (encrypted, lib/speech.ts) and each part of audio sent through them. Painel → APIs.
CREATE TABLE IF NOT EXISTS speech_keys (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  provider text NOT NULL,
  label text NOT NULL DEFAULT '',
  email text NOT NULL DEFAULT '',
  secret text NOT NULL,
  fingerprint text NOT NULL UNIQUE,
  hint text NOT NULL DEFAULT '',
  active boolean NOT NULL DEFAULT true,
  status text NOT NULL DEFAULT 'ok',
  detail text NOT NULL DEFAULT '',
  retry_at timestamptz,
  hour_limit integer,
  day_limit integer,
  request_limit integer,
  parallel_limit integer,
  credit_usd numeric,
  credit_from timestamptz NOT NULL DEFAULT now(),
  last_used_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS speech_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  key_id uuid REFERENCES speech_keys(id) ON DELETE SET NULL,
  provider text NOT NULL,
  account_id uuid REFERENCES accounts(id) ON DELETE SET NULL,
  device text NOT NULL DEFAULT '',
  seconds double precision NOT NULL DEFAULT 0,
  status text NOT NULL DEFAULT 'working',
  remote_id text NOT NULL DEFAULT '',
  error text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS speech_jobs_key ON speech_jobs (key_id, created_at DESC);
CREATE INDEX IF NOT EXISTS speech_jobs_time ON speech_jobs (created_at DESC);
CREATE TABLE IF NOT EXISTS speech_settings (
  id integer PRIMARY KEY CHECK (id = 1),
  enabled boolean NOT NULL DEFAULT true,
  first text NOT NULL DEFAULT 'assemblyai',
  free_hours numeric NOT NULL DEFAULT 3,
  pro_hours numeric NOT NULL DEFAULT 12,
  speakers boolean NOT NULL DEFAULT true
);
-- What went wrong (lib/problems.ts, Painel → Problemas); failed videos come from cut_jobs.
CREATE TABLE IF NOT EXISTS problems (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  code text NOT NULL,
  message text NOT NULL DEFAULT '',
  provider text NOT NULL DEFAULT '',
  key_id uuid REFERENCES speech_keys(id) ON DELETE SET NULL,
  account_id uuid REFERENCES accounts(id) ON DELETE SET NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS problems_time ON problems (created_at DESC);
CREATE TABLE IF NOT EXISTS problems_seen (id integer PRIMARY KEY CHECK (id = 1), seen_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS rate_limits (
  key text PRIMARY KEY,
  hits integer NOT NULL DEFAULT 0,
  resets_at timestamptz NOT NULL
);
`;

/**
 * Creates what is missing, once per version of SCHEMA: later cold starts only check that it
 * was done, instead of locking every table again. The lock keeps two instances from doing it at once.
 */
async function ensureSchema(sql: postgres.Sql) {
  const version = createHash("sha256").update(SCHEMA).digest("hex");
  const [found] = await sql<{ name: string | null }[]>`SELECT to_regclass('site_schema')::text AS name`;
  if (found.name) {
    const [done] = await sql`SELECT 1 FROM site_schema WHERE version = ${version}`;
    if (done) return;
  }
  // One simple query is one transaction: all of it, or nothing.
  await sql.unsafe(`SELECT pg_advisory_xact_lock(731042501);
${SCHEMA}
CREATE TABLE IF NOT EXISTS site_schema (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now());
INSERT INTO site_schema (version) VALUES ('${version}') ON CONFLICT DO NOTHING;`);
}

/** The database, with its tables created on first use (no migration step to run). */
export async function db(): Promise<postgres.Sql> {
  const sql = client();
  globalForDb.kortesSchema ??= ensureSchema(sql).catch((error) => {
    globalForDb.kortesSchema = undefined;
    throw error;
  });
  await globalForDb.kortesSchema;
  return sql;
}
