import { AccountError, accountFromRequest } from "@/lib/accounts";
import { errorResponse, json } from "@/lib/http";
import { forgetPart, readPart } from "@/lib/speech";

export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** A part still being transcribed: its lines once they are ready. */
export async function GET(request: Request, { params }: { params: Promise<{ id: string }> }) {
  try {
    const { sql, account } = await accountFromRequest(request);
    const { id } = await params;
    if (!/^[0-9a-f-]{36}$/i.test(id)) throw new AccountError("Transcrição não encontrada.", 404, "not_found");
    return json(await readPart(sql, account, id));
  } catch (error) {
    return errorResponse(error);
  }
}

/** The app saved this part: its text is deleted at the provider. */
export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }) {
  try {
    const { sql, account } = await accountFromRequest(request);
    const { id } = await params;
    if (/^[0-9a-f-]{36}$/i.test(id)) await forgetPart(sql, account, id);
    return json({ ok: true });
  } catch (error) {
    return errorResponse(error);
  }
}
