import { ApiRequestError, parseApiError } from "@/lib/api-error";

export const EXPORT_PRESETS = [
  { id: "tiktok", label: "TikTok", width: 1080, height: 1920, bitrate: 10_000_000 },
  { id: "reels", label: "Reels", width: 1080, height: 1920, bitrate: 12_000_000 },
  { id: "shorts", label: "Shorts", width: 1080, height: 1920, bitrate: 10_000_000 },
] as const;

export function getClipUrl(videoUrl: string, version?: string) {
  const url = videoUrl.startsWith("/api/") ? videoUrl : `/api${videoUrl}`;
  return version ? `${url}${url.includes("?") ? "&" : "?"}v=${encodeURIComponent(version)}` : url;
}

export async function requestAction(url: string, method: string, body?: unknown) {
  const response = await fetch(url, {
    method,
    ...(body === undefined ? {} : {
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  });
  if (!response.ok) {
    throw new ApiRequestError(await parseApiError(response, "Não foi possível salvar as alterações. Tente novamente."));
  }
  return response;
}

/** The downloaded file's name: the cut's place and title, as in the cuts' folder. */
export function clipFileName(clip: { clip_order: number; hook_title?: string | null }, suffix = "") {
  const title = (clip.hook_title ?? "").replace(/[<>:"/\\|?*\u0000-\u001f]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 70).replace(/[. ]+$/, "");
  return `${String(clip.clip_order).padStart(2, "0")} - ${title || `Corte ${clip.clip_order}`}${suffix}.mp4`;
}

export function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  // Give the browser time to begin the download before releasing the URL.
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}
