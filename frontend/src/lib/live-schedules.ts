// Kortes Desktop "Lives agendadas": channels whose next live is cut by itself
// (backend /desktop/lives; the worker checks every saved channel each minute).

import { parseApiError } from "@/lib/api-error";

export type LiveScheduleState = "waiting" | "live" | "cut" | "offhours" | "error";

export interface LiveSchedule {
  id: string;
  url: string;
  title: string;
  platform: "youtube" | "twitch" | "kick" | null;
  active: boolean;
  hours_from: number | null;
  hours_to: number | null;
  state: LiveScheduleState;
  last_error: string | null;
  last_task_id: string | null;
  task_status: string | null;
  last_started_at: string | null;
  checked_at: string | null;
  options: { clip_duration?: string | null; output_format?: string | null; clip_count?: number | null };
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/desktop/lives${path}`, {
    cache: "no-store",
    ...init,
    headers: init?.body ? { "Content-Type": "application/json" } : undefined,
  });
  if (!response.ok) {
    const info = await parseApiError(response, "Não foi possível salvar. Tente de novo.");
    throw new Error(info.message);
  }
  return (await response.json()) as T;
}

export async function listLiveSchedules(): Promise<LiveSchedule[]> {
  return (await call<{ schedules: LiveSchedule[] }>("")).schedules;
}

export function scheduleLive(input: {
  url: string;
  title?: string;
  options?: Record<string, unknown>;
  hours_from?: number | null;
  hours_to?: number | null;
}): Promise<LiveSchedule> {
  return call<LiveSchedule>("", { method: "POST", body: JSON.stringify(input) });
}

export function updateLiveSchedule(
  id: string,
  values: { active?: boolean; hours_from?: number | null; hours_to?: number | null; all_day?: boolean },
): Promise<LiveSchedule> {
  return call<LiveSchedule>(`/${id}`, { method: "PATCH", body: JSON.stringify(values) });
}

export function deleteLiveSchedule(id: string): Promise<{ ok: boolean }> {
  return call<{ ok: boolean }>(`/${id}`, { method: "DELETE" });
}

/** True while the schedule's live task is being cut. */
export function isCutting(schedule: LiveSchedule): boolean {
  return Boolean(schedule.last_task_id) && ["queued", "processing"].includes(schedule.task_status ?? "");
}

export function platformName(platform: LiveSchedule["platform"]): string {
  return platform === "youtube" ? "YouTube" : platform === "twitch" ? "Twitch" : platform === "kick" ? "Kick" : "Live";
}

export function hoursLabel(from: number | null, to: number | null): string {
  if (from === null || to === null || from === to) return "o dia todo";
  return `das ${from}h às ${to}h`;
}

const NOTIFIED_KEY = "kortes.live-schedules.notified";

function readNotified(): string[] {
  try {
    const value = JSON.parse(window.localStorage.getItem(NOTIFIED_KEY) || "[]");
    return Array.isArray(value) ? value.filter((item) => typeof item === "string") : [];
  } catch {
    return [];
  }
}

function saveNotified(ids: string[]) {
  try {
    window.localStorage.setItem(NOTIFIED_KEY, JSON.stringify(ids.slice(-50)));
  } catch {
    // Private storage off: the notice may show again next time; harmless.
  }
}

/** Lives that started in the last few minutes and were not announced yet (marks them announced). */
export function newlyStartedLives(schedules: LiveSchedule[], now = Date.now()): LiveSchedule[] {
  const notified = readNotified();
  const fresh = schedules.filter((schedule) => {
    if (!schedule.last_task_id || !isCutting(schedule) || notified.includes(schedule.last_task_id)) return false;
    const started = schedule.last_started_at ? Date.parse(schedule.last_started_at) : NaN;
    return Number.isFinite(started) && now - started < 15 * 60 * 1000;
  });
  if (fresh.length) saveNotified([...notified, ...fresh.map((schedule) => schedule.last_task_id as string)]);
  return fresh;
}
