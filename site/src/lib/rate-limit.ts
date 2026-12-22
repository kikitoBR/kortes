// Attempts per key in a time window, counted in Postgres (serverless instances share
// nothing else). Used on sign-in, sign-up, password e-mails and the panel's login.

import type postgres from "postgres";
import { AccountError } from "./accounts";

/** The caller's address (Vercel overwrites x-forwarded-for, so it cannot be forged there). */
export function clientIp(headers: Headers): string {
  return (headers.get("x-forwarded-for") || headers.get("x-real-ip") || "local").split(",")[0].trim().slice(0, 64);
}

/** Counts this attempt; false when the key went over `max` in the window. */
export async function underLimit(sql: postgres.Sql, key: string, max: number, windowSeconds: number): Promise<boolean> {
  const [row] = await sql<{ hits: number }[]>`
    INSERT INTO rate_limits (key, hits, resets_at) VALUES (${key.slice(0, 300)}, 1, now() + ${windowSeconds} * interval '1 second')
    ON CONFLICT (key) DO UPDATE SET
      hits = CASE WHEN rate_limits.resets_at <= now() THEN 1 ELSE rate_limits.hits + 1 END,
      resets_at = CASE WHEN rate_limits.resets_at <= now() THEN EXCLUDED.resets_at ELSE rate_limits.resets_at END
    RETURNING hits`;
  if (Math.random() < 0.02) await sql`DELETE FROM rate_limits WHERE resets_at < now() - interval '1 day'`;
  return row.hits <= max;
}

/** Same, as the error the app shows. */
export async function requireUnderLimit(sql: postgres.Sql, key: string, max: number, windowSeconds: number) {
  if (await underLimit(sql, key, max, windowSeconds)) return;
  throw new AccountError("Muitas tentativas seguidas. Espere alguns minutos e tente de novo.", 429, "too_many_attempts");
}
