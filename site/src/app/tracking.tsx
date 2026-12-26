"use client";

// Everything that measures the public site:
//   1. our own steps (Painel → Ao vivo): POST /api/pulso, a random id kept in this browser, no personal data;
//   2. Vercel Web Analytics and Speed Insights (no cookies);
//   3. the ad pixels (Meta, TikTok): only when their id is configured and the visitor accepted.
// Never on /painel nor on the password pages (their address carries a secret), and never in the
// browser of whoever uses the panel (OWNER_KEY).

import { Analytics } from "@vercel/analytics/next";
import { SpeedInsights } from "@vercel/speed-insights/next";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

const VISITOR_KEY = "kortes_visita";
const OWNER_KEY = "kortes_dono";
const CONSENT_KEY = "kortes_anuncios";
const PUBLIC_PATHS = ["/", "/planos", "/obrigado", "/termos", "/privacidade"];
/** The pixels stay on the sales pages: /obrigado may carry the buyer's data in its address. */
const PIXEL_PATHS = ["/", "/planos"];
const BEAT_MS = 20_000;
const IDLE_MS = 5 * 60_000;

function read(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}
function write(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* private window: this visit only */ }
}

let memoryId = "";
function visitorId(): string {
  const saved = read(VISITOR_KEY) || memoryId;
  if (/^[0-9a-f-]{36}$/.test(saved)) return saved;
  if (!crypto.randomUUID) return "";
  memoryId = crypto.randomUUID();
  write(VISITOR_KEY, memoryId);
  return memoryId;
}

/** Where the visit came from: ?de=, utm_source, an ad's click id, or the page that linked here. */
function origin() {
  const q = new URLSearchParams(location.search);
  const named = q.get("de") || q.get("utm_source") || q.get("ref");
  const campaign = q.get("utm_campaign") || q.get("utm_content") || "";
  if (named) return { source: named, campaign };
  if (q.has("ttclid")) return { source: "tiktok", campaign: campaign || "anúncio" };
  if (q.has("gclid")) return { source: "google", campaign: campaign || "anúncio" };
  let host = "";
  try { host = document.referrer ? new URL(document.referrer).hostname : ""; } catch { /* not an address */ }
  if (host === location.hostname) host = "";
  const known: [RegExp, string][] = [
    [/instagram\./, "instagram"], [/tiktok\./, "tiktok"], [/(youtube\.|youtu\.be)/, "youtube"], [/(facebook\.|fb\.)/, "facebook"],
    [/google\./, "google"], [/bing\./, "bing"], [/duckduckgo\./, "duckduckgo"], [/(^t\.co$|twitter\.|(^|\.)x\.com$)/, "x"],
    [/(whatsapp\.|wa\.me)/, "whatsapp"], [/discord/, "discord"], [/twitch\./, "twitch"], [/(^|\.)kick\.com/, "kick"], [/kirvano\./, ""],
  ];
  for (const [pattern, name] of known) if (pattern.test(host)) return { source: name, campaign };
  if (host) return { source: host.replace(/^www\./, ""), campaign };
  // The apps' own browsers often send no referrer.
  const ua = navigator.userAgent;
  if (/Instagram/.test(ua)) return { source: "instagram", campaign };
  if (/(musical_ly|BytedanceWebview|TikTok)/i.test(ua)) return { source: "tiktok", campaign };
  if (/(FBAN|FBAV)/.test(ua)) return { source: "facebook", campaign };
  return { source: "", campaign };
}

function send(event: string, extra: Record<string, string> = {}) {
  const id = visitorId();
  if (!id) return;
  const body = JSON.stringify({ id, event, path: location.pathname, ...extra });
  // sendBeacon survives the page being closed or left for the checkout.
  if (!navigator.sendBeacon?.("/api/pulso", body)) {
    fetch("/api/pulso", { method: "POST", body, keepalive: true }).catch(() => {});
  }
}

/** Our own steps, for Painel → Ao vivo. */
function useSteps(path: string, pixel: (event: PixelEvent) => void) {
  useEffect(() => {
    if (!PUBLIC_PATHS.includes(path) || read(OWNER_KEY) || navigator.webdriver) return;
    const { source, campaign } = origin();
    let section = "";
    let active = Date.now();
    let plansTimer = 0;
    let sectionTimer = 0;
    send("view", { source, campaign, device: matchMedia("(max-width: 820px), (pointer: coarse) and (max-width: 1024px)").matches ? "celular" : "computador" });

    // The checkout gets the visit's id and origin: Kirvano's own reports show them, and if its
    // webhook sends them back the purchase is tied to this visit.
    for (const link of document.querySelectorAll<HTMLAnchorElement>('a[data-ev="checkout"]')) {
      try {
        const url = new URL(link.href);
        url.searchParams.set("src", `k_${visitorId()}`);
        url.searchParams.set("utm_source", source || "site");
        if (campaign) url.searchParams.set("utm_campaign", campaign);
        link.href = url.toString();
      } catch { /* not an address */ }
    }

    const plans = document.querySelector(".lp-plans");
    const seen = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.target === plans) {
          clearTimeout(plansTimer);
          if (entry.isIntersecting) plansTimer = window.setTimeout(() => { send("plans"); pixel("plans"); seen.unobserve(plans!); }, 1000);
        }
      }
    }, { threshold: 0.25 });
    if (plans) seen.observe(plans);

    // The section crossing the middle of the screen, told once the person settles on it.
    const where = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting || entry.target.id === section) continue;
        section = entry.target.id;
        clearTimeout(sectionTimer);
        sectionTimer = window.setTimeout(() => send("beat", { section }), 1500);
      }
    }, { rootMargin: "-50% 0px -50% 0px" });
    document.querySelectorAll("main section[id]").forEach((el) => where.observe(el));

    const onClick = (event: MouseEvent) => {
      const target = (event.target as Element | null)?.closest?.<HTMLElement>("[data-ev]");
      const name = target?.dataset.ev;
      if (!name) return;
      send(name, { section, plan: target.dataset.plan ?? "" });
      if (name === "download" || name === "checkout") pixel(name);
    };
    const onActive = () => { active = Date.now(); };
    const onVisible = () => {
      onActive();
      send(document.visibilityState === "hidden" ? "leave" : "beat", { section });
    };
    const beat = window.setInterval(() => {
      if (document.visibilityState === "visible" && Date.now() - active < IDLE_MS) send("beat", { section });
    }, BEAT_MS);
    document.addEventListener("click", onClick, true);
    document.addEventListener("auxclick", onClick, true);
    document.addEventListener("visibilitychange", onVisible);
    addEventListener("scroll", onActive, { passive: true });
    addEventListener("pointermove", onActive, { passive: true });
    return () => {
      clearInterval(beat);
      clearTimeout(plansTimer);
      clearTimeout(sectionTimer);
      seen.disconnect();
      where.disconnect();
      document.removeEventListener("click", onClick, true);
      document.removeEventListener("auxclick", onClick, true);
      document.removeEventListener("visibilitychange", onVisible);
      removeEventListener("scroll", onActive);
      removeEventListener("pointermove", onActive);
    };
  }, [path, pixel]);
}

// ---------------------------------------------------------------- ad pixels
// PageView, "saw the plans", "clicked download". Starting the checkout and the purchase are told by
// Kirvano's own pixel integration (Integrações → Pixels), so nothing is counted twice.
type PixelEvent = "view" | "plans" | "download" | "checkout";
type Queue = ((...args: unknown[]) => void) & { [key: string]: unknown };
type PixelWindow = Window & { fbq?: Queue; _fbq?: Queue; ttq?: unknown[] & Record<string, (...args: unknown[]) => void>; TiktokAnalyticsObject?: string };

function script(src: string) {
  const tag = document.createElement("script");
  tag.async = true;
  tag.src = src;
  document.head.appendChild(tag);
}

function loadMeta(id: string) {
  const w = window as PixelWindow;
  if (w.fbq) return;
  const fbq: Queue = Object.assign((...args: unknown[]) => {
    if (fbq.callMethod) (fbq.callMethod as (...a: unknown[]) => void).apply(fbq, args);
    else (fbq.queue as unknown[]).push(args);
  }, { queue: [] as unknown[], loaded: true, version: "2.0" }) as unknown as Queue;
  fbq.push = fbq;
  w.fbq = w._fbq = fbq;
  script("https://connect.facebook.net/en_US/fbevents.js");
  fbq("set", "autoConfig", false, id); // only what we send: no automatic reading of buttons and forms
  fbq("init", id);
}

function loadTikTok(id: string) {
  const w = window as PixelWindow;
  if (w.ttq) return;
  w.TiktokAnalyticsObject = "ttq";
  const ttq = [] as unknown as NonNullable<PixelWindow["ttq"]> & Record<string, unknown>;
  for (const name of ["page", "track", "identify", "instances", "debug", "on", "off", "once", "ready", "alias", "group", "enableCookie", "disableCookie"]) {
    (ttq as Record<string, unknown>)[name] = (...args: unknown[]) => { ttq.push([name, ...args]); };
  }
  const base = "https://analytics.tiktok.com/i18n/pixel/events.js";
  Object.assign(ttq, { _i: { [id]: Object.assign([], { _u: base }) }, _t: { [id]: Date.now() }, _o: { [id]: {} } });
  w.ttq = ttq as PixelWindow["ttq"];
  script(`${base}?sdkid=${encodeURIComponent(id)}&lib=ttq`);
}

function firePixels(event: PixelEvent) {
  const w = window as PixelWindow;
  if (event === "view") { w.fbq?.("track", "PageView"); w.ttq?.page(); }
  if (event === "plans") { w.fbq?.("track", "ViewContent", { content_name: "Planos" }); w.ttq?.track("ViewContent", { content_name: "Planos", content_id: "planos", content_type: "product" }); }
  if (event === "download") { w.fbq?.("track", "Lead", { content_name: "Baixar" }); w.ttq?.track("Download", { content_name: "Baixar", content_id: "kortes", content_type: "product" }); }
}

// ---------------------------------------------------------------- Vercel
/** Drops the panel, the password pages and the owner's visits; keeps only the origin of the address's query. */
function vercelFilter<T extends { url: string }>(event: T): T | null {
  const url = new URL(event.url, location.origin);
  if (!PUBLIC_PATHS.includes(url.pathname) || read(OWNER_KEY)) return null;
  const kept = new URLSearchParams();
  for (const [key, value] of url.searchParams) if (/^(de|ref|utm_\w+)$/.test(key)) kept.set(key, value);
  url.search = kept.toString();
  url.hash = "";
  return { ...event, url: url.toString() };
}

export function SiteTracking({ metaPixel, tiktokPixel }: { metaPixel?: string; tiktokPixel?: string }) {
  const path = usePathname();
  const hasPixels = Boolean(metaPixel || tiktokPixel) && PIXEL_PATHS.includes(path);
  const [ask, setAsk] = useState(false);

  useSteps(path, firePixels);

  const start = () => {
    if (metaPixel) loadMeta(metaPixel);
    if (tiktokPixel) loadTikTok(tiktokPixel);
    firePixels("view");
  };
  useEffect(() => {
    setAsk(false);
    if (!hasPixels || read(OWNER_KEY)) return;
    // The browser already said no (Global Privacy Control): do not even ask.
    if ((navigator as Navigator & { globalPrivacyControl?: boolean }).globalPrivacyControl) return;
    const answer = read(CONSENT_KEY);
    if (answer === "sim") start();
    else if (!answer) setAsk(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, hasPixels]);

  const answer = (yes: boolean) => {
    write(CONSENT_KEY, yes ? "sim" : "nao");
    setAsk(false);
    if (yes) start();
  };

  if (!PUBLIC_PATHS.includes(path)) return null;
  return (
    <>
      <Analytics beforeSend={vercelFilter} />
      <SpeedInsights beforeSend={vercelFilter} />
      {ask ? (
        <div className="consent" role="region" aria-label="Cookies de anúncios">
          <p>Podemos usar cookies {metaPixel && tiktokPixel ? "da Meta e do TikTok" : metaPixel ? "da Meta" : "do TikTok"} para saber quais anúncios trazem gente? O site funciona igual sem eles. <a href="/privacidade">Privacidade</a></p>
          <div>
            <button type="button" className="ghost" onClick={() => answer(false)}>Recusar</button>
            <button type="button" onClick={() => answer(true)}>Aceitar</button>
          </div>
        </div>
      ) : null}
    </>
  );
}

/** Rendered by the panel: this browser is the owner's, so its visits to the site are not counted. */
export function OwnerBrowser() {
  useEffect(() => { write(OWNER_KEY, "1"); }, []);
  return null;
}
