import { accountFromRequest } from "@/lib/accounts";
import { errorResponse, json } from "@/lib/http";
import { recordProblem } from "@/lib/problems";
import { requireUnderLimit } from "@/lib/rate-limit";

export const dynamic = "force-dynamic";

const CODES = ["unreachable", "slow", "app", "editor", "restart"];

/** The app went on by itself for a reason the site did not see (Painel → Problemas). */
export async function POST(request: Request) {
  try {
    const { sql, account } = await accountFromRequest(request);
    await requireUnderLimit(sql, `problema:${account.id}`, 60, 3600);
    const body = (await request.json().catch(() => ({}))) as { code?: unknown; detail?: unknown };
    const code = String(body.code ?? "");
    await recordProblem(sql, { code: CODES.includes(code) ? code : "app", message: String(body.detail ?? ""), accountId: account.id });
    return json({ ok: true });
  } catch (error) {
    return errorResponse(error);
  }
}
