"use client";

import { useEffect } from "react";
import { toast } from "sonner";

import { notifyScheduledLive } from "@/lib/desktop-notify";
import { listLiveSchedules, newlyStartedLives } from "@/lib/live-schedules";

const POLL_MS = 60_000;

/** Kortes Desktop: tells the user when a scheduled channel went live and its cutting started. */
export function LiveScheduleWatcher() {
  useEffect(() => {
    let stopped = false;
    const check = async () => {
      try {
        const schedules = await listLiveSchedules();
        if (stopped) return;
        for (const schedule of newlyStartedLives(schedules)) {
          const href = `/tasks/${schedule.last_task_id}`;
          toast.success(`${schedule.title || "Um canal agendado"} entrou ao vivo: o Kortes começou a cortar.`, {
            action: { label: "Ver", onClick: () => { window.location.href = href; } },
            duration: 15_000,
          });
          if (!document.hasFocus()) void notifyScheduledLive(schedule.title, href);
        }
      } catch {
        // The backend is starting or busy: try again on the next round.
      }
    };
    void check();
    const timer = window.setInterval(check, POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, []);
  return null;
}
