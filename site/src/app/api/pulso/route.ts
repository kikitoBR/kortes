import { db } from "@/lib/db";
import { recordPulse } from "@/lib/flow";
import { noteProblem } from "@/lib/problems";
import { clientIp } from "@/lib/rate-limit";

export const dynamic = "force-dynamic";

/** A step of a visitor on the site (app/tracking.tsx). Always 204: the page never waits for or shows it. */
export async function POST(request: Request) {
  const done = new Response(null, { status: 204 });
  const from = request.headers.get("sec-fetch-site");
  if (from && from !== "same-origin") return done;
  try {
    const raw = await request.text();
    if (raw.length > 1000) return done;
    await recordPulse(db, JSON.parse(raw), request.headers, clientIp(request.headers));
  } catch (error) {
    if (!(error instanceof SyntaxError)) {
      console.error("pulso", error instanceof Error ? error.message : error);
      await noteProblem("server", `Medição de visitas: ${error instanceof Error ? error.message : error}`);
    }
  }
  return done;
}
