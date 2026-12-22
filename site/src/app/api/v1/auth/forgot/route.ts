import { normalizeEmail, validEmail } from "@/lib/accounts";
import { db } from "@/lib/db";
import { errorResponse, json } from "@/lib/http";
import { requestPasswordReset } from "@/lib/password-reset";
import { clientIp } from "@/lib/rate-limit";

export const dynamic = "force-dynamic";

/** Email a password reset link (always answers the same, so it never reveals who has an account). */
export async function POST(request: Request) {
  try {
    const body = (await request.json().catch(() => ({}))) as { email?: unknown };
    const email = normalizeEmail(body.email);
    if (validEmail(email)) await requestPasswordReset(await db(), email, clientIp(request.headers));
    return json({ ok: true, detail: "Se existir uma conta com este e-mail, enviamos um link para criar uma nova senha." });
  } catch (error) {
    return errorResponse(error);
  }
}
