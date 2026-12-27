"use client";

/**
 * "Bastidores": the clip really being made, watched live.
 *
 * Everything shown comes from the render itself (backend src/show.py): the text the AI read, what the review
 * asked for, every caption word with its time, a light preview of the real cut, and the very crop ffmpeg
 * makes, which follows the face scene by scene.
 *
 *  - On top, one line says what is happening now and how far the clip is.
 *  - The stage: the text with the chosen stretch marked, then the original film with the crop lit and a beam
 *    taking it to the phone; at the end, the finished clip.
 *  - The timeline has the whole clip in view: voice, film and captions.
 *  - Below, the crew's hand-offs and the next clips.
 *
 * Steps and texts live in assembly-crew.ts, the drawing in assembly-canvas.ts.
 */

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { LucideIcon } from "lucide-react";
import { Captions, Check, ChevronDown, Clapperboard, Crop, Download, Film, Loader2, Play, ScanSearch } from "lucide-react";
import { ClipCover } from "@/components/app/clip-cover";
import { Button } from "@/components/ui/button";
import { getClipUrl } from "@/lib/clip-actions";
import { cn } from "@/lib/utils";
import {
  AGENTS,
  type AgentId,
  type ShowClip,
  type Shown,
  captionLines,
  clamp01,
  clipShare,
  clockLabel,
  crewStatus,
  durationLabel,
  headline,
  momentText,
  pace,
  queueWindow,
  stageIndex,
} from "./assembly-crew";
import {
  BRAND,
  STAGE_BLEED,
  TIMELINE_HEIGHT,
  drawStage,
  drawTimeline,
  easeOut,
  shownDuration,
  stageLayout,
  timelineGutter,
} from "./assembly-canvas";

export type { ShowClip } from "./assembly-crew";

export interface ShowQueueItem {
  n: number;
  start?: string | null;
  end?: string | null;
  title?: string | null;
  status: string;
}

export interface ShowState {
  clip: ShowClip | null;
  queue: ShowQueueItem[];
}

/** A clip of the task that is already saved. */
export interface ReadyClip {
  id: string;
  clip_order: number;
  filename: string;
  video_url: string;
}

const STORAGE_KEY = "kortes-show-open";
/** The captions fall into place in this long. */
const CAPTION_BUILD_SECONDS = 3;

const AGENT_ICONS: Record<AgentId, LucideIcon> = {
  diretor: Clapperboard,
  revisor: ScanSearch,
  legendista: Captions,
  camera: Crop,
  montador: Film,
};

const seconds = () => performance.now() / 1000;

/** The clip on screen, one step at a time (assembly-crew `pace`). */
function useShown(clip: ShowClip | null, ready: ReadyClip[]) {
  const [shown, setShown] = useState<Shown | null>(null);
  useEffect(() => {
    if (!clip) {
      setShown(null);
      return;
    }
    const step = () =>
      setShown((current) => {
        let before = current;
        if (before && before.clip.key !== clip.key && before.clip.stage !== "pronto") {
          // The next clip came in the same instant this one was saved: finish it from the task's clips.
          const saved = ready.find((item) => item.clip_order === before!.clip.index + 1);
          if (saved) before = { ...before, clip: { ...before.clip, stage: "pronto", video_url: saved.video_url, filename: saved.filename } };
        }
        return pace(before, clip, seconds());
      });
    step();
    const timer = window.setInterval(step, 150);
    return () => window.clearInterval(timer);
  }, [clip, ready]);
  return shown;
}

/** The fonts of the captions, as the render uses them. */
function useCaptionFonts(font: string | undefined) {
  useEffect(() => {
    if (typeof FontFace === "undefined") return;
    for (const name of new Set([font ?? "THEBOLDFONT", "Poppins-ExtraBold"])) {
      const family = `kortes-${name}`;
      if ([...document.fonts].some((face) => face.family.replace(/["']/g, "") === family)) continue;
      const face = new FontFace(family, `url(/api/fonts/${encodeURIComponent(name)})`);
      document.fonts.add(face);
      face.load().catch(() => document.fonts.delete(face));
    }
  }, [font]);
}

const NO_CLIPS: ReadyClip[] = [];

/** The clip being made right now, with its real content; hidden behind a toggle. */
export function AssemblyShow({ show, message, live = false, clips = NO_CLIPS, onWatch, onDownload }: {
  show: ShowState | null;
  message: string;
  live?: boolean;
  clips?: ReadyClip[];
  onWatch?: (clipId: string) => void;
  onDownload?: (clipId: string) => void;
}) {
  const [open, setOpen] = useState(true);
  const shown = useShown(show?.clip ?? null, clips);
  useCaptionFonts(shown?.clip.caption_look?.font);

  useEffect(() => {
    try {
      setOpen(localStorage.getItem(STORAGE_KEY) !== "closed");
    } catch {
      /* keep it open */
    }
  }, []);
  const toggle = () =>
    setOpen((value) => {
      try {
        localStorage.setItem(STORAGE_KEY, value ? "closed" : "open");
      } catch {
        /* ignore */
      }
      return !value;
    });

  const clip = shown?.clip ?? null;
  const now = shown ? headline(shown.clip, shown.stage) : null;
  const agent = AGENTS.find((item) => item.id === now?.agent);
  const color = agent?.color ?? (shown?.stage === "pronto" ? "#86d99a" : BRAND);
  const Icon = agent ? AGENT_ICONS[agent.id] : shown?.stage === "pronto" ? Check : Loader2;
  const text = now ? (agent ? `${agent.name}: ${now.text}` : now.text) : message || (live ? "Ouvindo a live à procura de um momento forte…" : "Lendo o vídeo…");
  const barRef = useRef<HTMLSpanElement>(null);

  return (
    <section className="overflow-hidden rounded-[20px] bg-[#110e0c] text-[#f7f1ea]" aria-label="Bastidores da montagem">
      <div className="flex items-center gap-3.5 px-3.5 pt-3.5 sm:px-5.5 sm:pt-4.5">
        <span
          className="grid size-11 shrink-0 place-items-center rounded-[13px] transition-colors duration-500"
          style={{ backgroundColor: `color-mix(in oklab, ${color} 20%, #110e0c)`, color }}
        >
          <Icon className={cn("size-5.5", !shown && "animate-spin")} aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <h2 key={text} aria-live="polite" className="animate-in fade-in slide-in-from-bottom-1 text-balance text-[17px] font-semibold leading-tight tracking-[-0.015em] duration-300 sm:text-xl">
            {text}
          </h2>
          {clip && (
            <p className="mt-0.5 text-[13px] tabular-nums text-[#aba096]">
              Corte {clip.index + 1}
              {clip.total ? ` de ${clip.total}` : ""}
              {clip.start_time ? `, de ${clip.start_time} a ${clip.end_time} ${live ? "da live" : "do vídeo original"}` : ""}
            </p>
          )}
        </div>
        <Button type="button" size="sm" variant="ghost" className="shrink-0 text-[#aba096] hover:bg-white/[0.06] hover:text-white dark:hover:bg-white/[0.06]" onClick={toggle} aria-expanded={open} aria-label={open ? "Recolher os bastidores" : "Mostrar os bastidores"}>
          <span className="hidden sm:inline">{open ? "Recolher" : "Mostrar"}</span>
          <ChevronDown className={cn("size-4 transition-transform", !open && "-rotate-90")} />
        </Button>
      </div>
      <div className="mt-3.5 h-[3px] bg-white/[0.08]">
        <span ref={barRef} className="block h-full origin-left" style={{ backgroundColor: BRAND, transform: "scaleX(0)" }} />
      </div>
      {open && (shown || (show?.queue.length ?? 0) > 0) && (
        <div className="grid gap-4.5 px-3.5 pb-4.5 pt-4 *:min-w-0 sm:px-5.5 sm:pb-5.5 sm:pt-5">
          {shown && <Bench key={shown.clip.key} shown={shown} barRef={barRef} clips={clips} onWatch={onWatch} onDownload={onDownload} />}
          <Queue queue={show?.queue ?? []} clips={clips} live={live} />
        </div>
      )}
    </section>
  );
}

/** The stage, the timeline and the crew of one clip. */
function Bench({ shown, barRef, clips, onWatch, onDownload }: {
  shown: Shown;
  barRef: React.RefObject<HTMLSpanElement | null>;
  clips: ReadyClip[];
  onWatch?: (clipId: string) => void;
  onDownload?: (clipId: string) => void;
}) {
  const { clip, stage } = shown;
  const lines = useMemo(() => captionLines(clip.words ?? [], clip.words_per_line ?? 4), [clip.words, clip.words_per_line]);
  const tokens = useMemo(() => momentText(clip, stage), [clip, stage]);
  const boxRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<HTMLCanvasElement>(null);
  const timelineRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const wordRefs = useRef<(HTMLSpanElement | null)[]>([]);
  const endRef = useRef<HTMLDivElement>(null);
  const previewRef = useRef<HTMLVideoElement>(null);
  const finalRef = useRef<HTMLVideoElement>(null);
  const percentRef = useRef<HTMLElement>(null);
  const [failedPreview, setFailedPreview] = useState<string | null>(null);
  const [width, setWidth] = useState(0);
  const [aspect, setAspect] = useState(16 / 9);
  const layout = useMemo(() => (width ? stageLayout(width, aspect) : null), [width, aspect]);

  const preview = clip.preview && clip.preview !== failedPreview ? getClipUrl(clip.preview) : null;
  const final = clip.stage === "pronto" && clip.video_url ? getClipUrl(clip.video_url, clip.filename ?? undefined) : null;
  const strip = clip.strip ? getClipUrl(clip.strip) : null;
  const stripRef = useRef<HTMLImageElement | null>(null);
  useEffect(() => {
    stripRef.current = null;
    if (!strip) return;
    const image = new Image();
    image.onload = () => {
      stripRef.current = image;
    };
    image.src = strip;
  }, [strip]);

  useEffect(() => {
    const box = boxRef.current;
    if (!box) return;
    const measure = () => setWidth(box.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, []);

  const latest = useRef({ shown, lines, tokens, layout });
  // Before the next frame is drawn, so the clock never writes an old step over the new one.
  useLayoutEffect(() => {
    latest.current = { shown, lines, tokens, layout };
  });

  // One clock for the whole bench.
  useEffect(() => {
    let frame = 0;
    let lastPlay = 0;
    let filmSince: number | null = null;
    let cropSince: number | null = null;
    let cropOf = "";
    let share = 0;
    // The captions are built from the moment their step came on screen, then read at normal speed.
    let captionsSince: number | null = null;
    const font = getComputedStyle(document.body).fontFamily;
    const draw = () => {
      frame = requestAnimationFrame(draw);
      const { shown, lines, tokens, layout } = latest.current;
      const { clip, stage, since } = shown;
      const now = seconds();
      const elapsed = now - since;
      const at = stageIndex(stage);
      const target = clip.stage === "pronto" ? 1 : (clip.render ?? 0);
      share = target < share ? target : share + (target - share) * 0.04;
      if (barRef.current) barRef.current.style.transform = `scaleX(${clipShare(stage, elapsed, share).toFixed(4)})`;
      if (percentRef.current && stage === "render" && clip.render !== undefined) percentRef.current.textContent = `${Math.round(share * 100)}% do vídeo`;

      const video = previewRef.current, final = finalRef.current;
      const playable = (v: HTMLVideoElement | null) => !!v && v.readyState >= 2 && v.videoWidth > 0;
      // Autoplay can be held back (power saving, a tab in the background): ask again now and then.
      if (now - lastPlay > 1) {
        lastPlay = now;
        for (const v of [video, final]) if (v && v.paused && v.readyState >= 2) v.play().catch(() => {});
      }
      const hasFilm = playable(video) && at >= stageIndex("enquadramento");
      if (hasFilm && filmSince === null) {
        filmSince = now;
        if (stage === "enquadramento") video!.currentTime = 0;
      } else if (!hasFilm && filmSince !== null) filmSince = null;
      const cropKey = clip.framing || clip.regions
        ? JSON.stringify([clip.framing ?? null, clip.regions ?? null])
        : at >= stageIndex("render") || clip.layout === "vertical_blur" || clip.layout === "original" ? "whole" : "";
      if (cropKey !== cropOf) {
        cropOf = cropKey;
        cropSince = null;
      }
      if (cropSince === null && cropKey && filmSince !== null && now - filmSince > 0.6) cropSince = now;

      if (captionsSince === null && at >= stageIndex("cortes")) captionsSince = now;
      const duration = shownDuration(clip, stage);
      const building = at >= stageIndex("cortes") && stage !== "pronto" && filmSince === null;
      const placed = at < stageIndex("cortes") ? 0 : building ? clamp01((now - (captionsSince ?? now)) / CAPTION_BUILD_SECONDS) : 1;
      const captionTime = !building ? null : placed < 1 ? placed * duration : duration ? (now - (captionsSince ?? now) - CAPTION_BUILD_SECONDS) % duration : 0;
      const usesFinal = stage === "pronto" && playable(final);
      const time = usesFinal ? final!.currentTime : filmSince !== null ? video!.currentTime : 0;
      const ratio = Math.min(2, window.devicePixelRatio || 1);

      const stageCtx = stageRef.current?.getContext("2d");
      if (stageCtx && layout) {
        drawStage(stageCtx, layout, {
          clip, stage, lines, elapsed, time, captionTime, share, font,
          film: filmSince === null ? null : now - filmSince,
          crop: cropSince === null ? null : now - cropSince,
          video, final,
        }, ratio);
      }
      const timelineCtx = timelineRef.current?.getContext("2d");
      if (timelineCtx && layout) {
        const playing = usesFinal || filmSince !== null;
        drawTimeline(timelineCtx, layout.width, {
          clip, stage, lines, elapsed, duration, placed, font,
          time: building ? captionTime : playing ? time : null,
          building: building && placed < 1,
          film: filmSince === null ? (stage === "pronto" ? 9 : null) : now - filmSince,
          strip: stripRef.current,
        }, ratio);
        const slider = timelineRef.current!;
        slider.setAttribute("aria-valuenow", String(Math.round(playing ? time : 0)));
        slider.setAttribute("aria-valuetext", clockLabel(playing ? time : 0));
      }

      // The text gives way to the film, and the film to the finished clip.
      if (textRef.current) textRef.current.style.opacity = filmSince === null && stage !== "pronto" ? "1" : "0";
      if (endRef.current) endRef.current.style.opacity = String(stage === "pronto" ? easeOut(elapsed / 0.6) : 0);
      const read = stage === "momento" ? easeOut((elapsed - 0.2) / 2.2) * tokens.length : tokens.length;
      const source = captionTime !== null ? sourceTime(clip, captionTime) : null;
      tokens.forEach((token, i) => {
        const el = wordRefs.current[i];
        if (!el || "gap" in token) return;
        const speaking = source !== null && source >= token.start - 0.05 && source < token.end + 0.15;
        const state = i >= read || token.mark === "fora" ? "fora" : speaking ? "voz" : token.mark;
        if (el.dataset.mark !== state) el.dataset.mark = state;
      });
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [barRef]);

  const seek = (clientX: number) => {
    const canvas = timelineRef.current;
    const video = stage === "pronto" ? (finalRef.current ?? previewRef.current) : previewRef.current;
    if (!canvas || !video?.duration || stageIndex(stage) < stageIndex("enquadramento")) return;
    const box = canvas.getBoundingClientRect(), gutter = timelineGutter(box.width);
    video.currentTime = clamp01((clientX - box.left - gutter) / (box.width - gutter)) * (video.duration - 0.1);
  };
  const nudge = (delta: number) => {
    const video = stage === "pronto" ? (finalRef.current ?? previewRef.current) : previewRef.current;
    if (video?.duration) video.currentTime = Math.min(video.duration - 0.1, Math.max(0, video.currentTime + delta));
  };

  const ratio = typeof window === "undefined" ? 1 : Math.min(2, window.devicePixelRatio || 1);
  const crew = crewStatus(clip, stage, clip.caption_look === null ? 0 : lines.length, clip.render);
  const saved = clips.find((item) => item.filename === clip.filename) ?? clips.find((item) => item.clip_order === clip.index + 1);
  const area = layout && { left: layout.source.x, top: layout.source.y, width: layout.source.w, height: layout.source.h };
  const done = stage === "pronto";
  // Drawn on the canvas. Chrome never autoplays a display:none video, so they stay laid out (1 px, transparent).
  const hidden = "pointer-events-none absolute left-0 top-0 size-px opacity-0";

  return (
    <>
      <div ref={boxRef} className="relative" style={{ height: layout?.height ?? 300 }}>
        {preview && (
          <video ref={previewRef} key={preview} src={preview} autoPlay muted loop playsInline aria-hidden tabIndex={-1} className={hidden}
            onLoadedMetadata={(event) => {
              const { videoWidth, videoHeight } = event.currentTarget;
              if (videoWidth && videoHeight) setAspect(videoWidth / videoHeight);
            }}
            onError={() => setFailedPreview(clip.preview ?? null)}
          />
        )}
        {final && <video ref={finalRef} key={final} src={final} autoPlay muted loop playsInline aria-hidden tabIndex={-1} className={hidden} />}
        {layout && (
          <canvas
            ref={stageRef}
            role="img"
            aria-label={done ? "O corte pronto" : "O vídeo original, a parte usada no corte e o corte no celular"}
            width={Math.round((layout.width + 2 * STAGE_BLEED) * ratio)}
            height={Math.round((layout.height + 2 * STAGE_BLEED) * ratio)}
            className="pointer-events-none absolute max-w-none"
            style={{ left: -STAGE_BLEED, top: -STAGE_BLEED, width: layout.width + 2 * STAGE_BLEED, height: layout.height + 2 * STAGE_BLEED }}
          />
        )}
        {area && (
          <div ref={textRef} aria-hidden={stageIndex(stage) > stageIndex("trecho")} className="absolute flex items-center overflow-hidden rounded-[14px] bg-[#1b1714] px-3.5 py-2.5 transition-opacity duration-500 sm:p-6" style={area}>
            {tokens.length ? (
              <p className="text-pretty text-[13px] leading-[1.55] text-[#7d736a] sm:text-[clamp(13.5px,1.6vw,18px)] sm:leading-[1.66]">
                <span className="hidden sm:inline">… </span>
                {tokens.map((token, i) =>
                  "gap" in token ? (
                    <span key={`gap-${i}`} className="mx-1.5 whitespace-nowrap rounded-full border border-dashed border-white/20 px-2.5 py-0.5 text-[0.78em] text-[#8a7f75]">
                      mais {durationLabel(token.gap)} de fala
                    </span>
                  ) : (
                    <span
                      key={`${token.start}-${i}`}
                      ref={(el) => {
                        wordRefs.current[i] = el;
                      }}
                      data-mark="fora"
                      className={cn(
                        "py-[0.12em] transition-colors duration-200",
                        "data-[mark=dentro]:bg-[oklch(0.72_0.19_45/0.3)] data-[mark=dentro]:text-[#f7f1ea]",
                        "data-[mark=novo]:bg-[#38bdf8]/35 data-[mark=novo]:text-[#eaf7ff]",
                        "data-[mark=voz]:bg-[oklch(0.72_0.19_45/0.3)] data-[mark=voz]:text-[#ffd84d]",
                        token.mark === "fora" && "hidden sm:inline",
                      )}
                    >
                      {token.text}{" "}
                    </span>
                  ),
                )}
                <span className="hidden sm:inline">…</span>
              </p>
            ) : (
              <p className="flex w-full items-center justify-center gap-2.5 text-sm text-[#aba096]">
                <Loader2 className="size-4 animate-spin" />Separando o momento
              </p>
            )}
          </div>
        )}
        {area && done && (
          <div ref={endRef} className="absolute flex flex-col justify-center gap-3 pr-4 opacity-0" style={area}>
            <h3 className="text-balance text-[clamp(22px,3.6vw,40px)] font-semibold leading-[1.08] tracking-[-0.03em]">Corte {clip.index + 1} pronto para postar</h3>
            <p className="text-[15px] leading-normal text-[#aba096]">
              {durationLabel(clip.duration ?? 0)}{clip.layout === "original" ? "" : " em 1080×1920"}
              {clip.title && clip.caption_look !== null ? ", com título e legenda" : clip.title ? ", com título" : clip.caption_look !== null ? ", com legenda" : ""}.
            </p>
            {saved && (onWatch || onDownload) && (
              <div className="mt-1 flex flex-wrap gap-2.5">
                {onWatch && (
                  <Button type="button" onClick={() => onWatch(saved.id)} className="bg-[oklch(0.72_0.19_45)] text-[#1d0d05] hover:bg-[oklch(0.77_0.17_48)]">
                    <Play className="size-4 fill-current" />Assistir
                  </Button>
                )}
                {onDownload && (
                  <Button type="button" onClick={() => onDownload(saved.id)} className="bg-white/[0.08] text-[#f7f1ea] hover:bg-white/[0.14]">
                    <Download className="size-4" />Baixar
                  </Button>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      <canvas
        ref={timelineRef}
        role="slider"
        tabIndex={0}
        aria-label="Linha do tempo do corte"
        aria-valuemin={0}
        aria-valuemax={Math.round(shownDuration(clip, stage))}
        aria-valuenow={0}
        width={Math.round(width * ratio)}
        height={Math.round(TIMELINE_HEIGHT * ratio)}
        className="block w-full cursor-pointer touch-pan-y rounded-lg outline-offset-4 focus-visible:outline-2 focus-visible:outline-[oklch(0.72_0.19_45)]"
        style={{ height: TIMELINE_HEIGHT }}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId);
          seek(event.clientX);
        }}
        onPointerMove={(event) => {
          if (event.currentTarget.hasPointerCapture(event.pointerId)) seek(event.clientX);
        }}
        onKeyDown={(event) => {
          const delta = { ArrowRight: 2, ArrowLeft: -2 }[event.key];
          if (!delta) return;
          event.preventDefault();
          nudge(delta);
        }}
      />

      <ol className="flex justify-between sm:grid sm:grid-cols-5" aria-label="A equipe neste corte">
        {AGENTS.map(({ id, name, color }, i) => {
          const member = crew[id];
          const Icon = member.state === "done" ? Check : AGENT_ICONS[id];
          return (
            <li key={id} className={cn("relative min-w-0 transition-colors duration-300 sm:pr-3.5", member.state === "idle" ? "text-[#8a7f75]" : "text-[#f7f1ea]")}>
              {i < AGENTS.length - 1 && (
                <span className="absolute left-[30px] right-0 top-3.5 hidden h-0.5 bg-white/10 sm:block" aria-hidden>
                  <span className="block h-full origin-left bg-[#aba096] transition-transform duration-700 ease-out" style={{ transform: `scaleX(${member.state === "done" ? 1 : 0})` }} />
                </span>
              )}
              <span
                className="relative z-10 grid size-[30px] place-items-center rounded-full transition-colors duration-300"
                style={member.state === "working" ? { backgroundColor: color, color: "#15100c" } : { backgroundColor: member.state === "done" ? "#3a332d" : "#1b1714" }}
              >
                <Icon className="size-[15px]" aria-hidden />
                {member.state === "working" && <span className="absolute -inset-1 animate-pulse rounded-full border-2 opacity-50" style={{ borderColor: color }} />}
              </span>
              <span className="sr-only sm:not-sr-only sm:mt-2 sm:block sm:text-[13.5px] sm:font-semibold">{name}</span>
              <span
                ref={id === "montador" ? (el) => { percentRef.current = el; } : undefined}
                className="sr-only sm:not-sr-only sm:mt-0.5 sm:block sm:min-h-[2.8em] sm:text-pretty sm:text-[12.5px] sm:leading-[1.4]"
                style={{ color: member.state === "working" ? color : "#aba096" }}
              >
                {member.text}
              </span>
            </li>
          );
        })}
      </ol>
    </>
  );
}

/** The moment of the source heard at a time of the clip. */
function sourceTime(clip: ShowClip, time: number): number | null {
  let cursor = 0;
  for (const [a, b] of clip.ranges ?? []) {
    if (time < cursor + b - a) return a + time - cursor;
    cursor += b - a;
  }
  return null;
}

const QUEUE_LABEL: Record<string, string> = { pronto: "Pronto", montando: "Montando agora", falhou: "Não deu certo" };

function Queue({ queue, clips, live }: { queue: ShowQueueItem[]; clips: ReadyClip[]; live: boolean }) {
  const [all, setAll] = useState(false);
  if (!queue.length) return null;
  const items = all ? queue : queueWindow(queue);
  const rest = queue.length - items.length;
  return (
    <div className="border-t border-white/10 pt-4.5">
      <ol className="grid gap-4.5 min-[420px]:grid-cols-2 lg:grid-cols-4" aria-label={live ? "Momentos da live" : "Fila de cortes"}>
        {items.map((item) => {
          const ready = item.status === "pronto" ? clips.find((clip) => clip.clip_order === item.n) : undefined;
          const current = item.status === "montando";
          return (
            <li key={item.n} className={cn("flex min-w-0 gap-3", current || ready ? "text-[#f7f1ea]" : "text-[#aba096]")}>
              <span
                className={cn("relative grid h-[78px] w-11 shrink-0 place-items-center overflow-hidden rounded-lg bg-[#1b1714] text-[17px] font-semibold tabular-nums", !current && "text-[#8a7f75]")}
                style={current ? { boxShadow: `0 0 0 2px ${BRAND}` } : undefined}
              >
                {ready ? <ClipCover src={getClipUrl(ready.video_url, ready.filename)} className="size-full" /> : item.n}
              </span>
              <span className="min-w-0">
                <span className="line-clamp-2 text-[13px] font-medium leading-snug">{item.title || `Corte ${item.n}`}</span>
                <span className="mt-1 block text-[12.5px] tabular-nums" style={current ? { color: BRAND } : { color: "#aba096" }}>
                  {QUEUE_LABEL[item.status] ?? (item.start ? `${item.start} a ${item.end}` : "Na fila")}
                </span>
              </span>
            </li>
          );
        })}
      </ol>
      {(rest > 0 || all) && queue.length > 4 && (
        <button type="button" onClick={() => setAll(!all)} className="mt-3.5 text-[13px] text-[#aba096] underline-offset-4 hover:text-white hover:underline">
          {all ? "Mostrar menos" : `Ver os ${queue.length} cortes`}
        </button>
      )}
    </div>
  );
}
