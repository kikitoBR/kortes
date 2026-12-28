import { newestInstaller } from "../release";

export const dynamic = "force-dynamic";

/** "Baixar": the newest installer at the moment of the click. The pages are kept for up to an hour, so a link
 * written in them still gave the previous version right after a release. */
export async function GET() {
  return new Response(null, {
    status: 302,
    headers: { Location: await newestInstaller(), "Cache-Control": "no-store", "X-Robots-Tag": "noindex" },
  });
}
