import { AccountError, accountFromRequest } from "@/lib/accounts";
import { errorResponse, json } from "@/lib/http";
import { requireUnderLimit } from "@/lib/rate-limit";
import { isAvailable, isProvider, MAX_AUDIO_BYTES, MAX_PART_SECONDS, transcribePart } from "@/lib/speech";

export const dynamic = "force-dynamic";
export const maxDuration = 60;

/** Whether this customer's audio can be transcribed here right now (else the app does it on the PC). */
export async function GET(request: Request) {
  try {
    const { sql, account, device } = await accountFromRequest(request);
    return json({ available: await isAvailable(sql, account, device) });
  } catch (error) {
    return errorResponse(error);
  }
}

/**
 * One part of the audio (the body; ?seconds=, ?language=, ?speakers=1, ?skip=provider): answers with its lines,
 * or with an id to ask for (GET /transcribe/{id}).
 */
export async function POST(request: Request) {
  try {
    const { sql, account, device } = await accountFromRequest(request);
    await requireUnderLimit(sql, `transcrever:${account.id}`, 1500, 3600);
    if (Number(request.headers.get("content-length")) > MAX_AUDIO_BYTES) throw new AccountError("Áudio grande demais.", 413, "too_large");
    const query = new URL(request.url).searchParams;
    const seconds = Number(query.get("seconds"));
    const language = (query.get("language") || "").toLowerCase();
    const bytes = await request.arrayBuffer();
    if (!(seconds > 0) || seconds > MAX_PART_SECONDS || !bytes.byteLength || (language && !/^[a-z]{2,3}$/.test(language))) {
      throw new AccountError("Áudio inválido.", 400, "bad_audio");
    }
    if (bytes.byteLength > MAX_AUDIO_BYTES) throw new AccountError("Áudio grande demais.", 413, "too_large");
    const skip = (query.get("skip") || "").split(",").filter(isProvider);
    return json(await transcribePart(sql, account, device, { bytes, type: "audio/mpeg", language, speakers: query.get("speakers") === "1" }, seconds, skip));
  } catch (error) {
    return errorResponse(error);
  }
}
