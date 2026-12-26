"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

const EVERY_MS = 10_000;

/** Reloads the page's numbers every 10 s while the tab is in view (a hidden tab costs nothing). */
export function AutoRefresh({ at }: { at: string }) {
  const router = useRouter();
  useEffect(() => {
    const tick = () => { if (document.visibilityState === "visible") router.refresh(); };
    const timer = setInterval(tick, EVERY_MS);
    document.addEventListener("visibilitychange", tick);
    return () => { clearInterval(timer); document.removeEventListener("visibilitychange", tick); };
  }, [router]);
  return <span className="live-tag"><i aria-hidden /> Atualiza sozinho · {at}</span>;
}
