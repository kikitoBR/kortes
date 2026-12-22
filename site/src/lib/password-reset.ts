import type postgres from "postgres";
import { accountByEmail, newToken } from "./accounts";
import { sendPasswordReset } from "./mail";
import { underLimit } from "./rate-limit";

/** E-mails a reset link. Silent when there is no such account or too many were asked for. */
export async function requestPasswordReset(sql: postgres.Sql, email: string, ip: string) {
  if (!(await underLimit(sql, `forgot:${ip}`, 10, 3600)) || !(await underLimit(sql, `forgot:${email}`, 3, 3600))) return;
  const account = await accountByEmail(sql, email);
  if (!account) return;
  const reset = newToken("kr_");
  await sql`INSERT INTO password_resets (token_hash, account_id, expires_at) VALUES (${reset.hash}, ${account.id}, now() + interval '1 hour')`;
  await sendPasswordReset(email, reset.token);
}
