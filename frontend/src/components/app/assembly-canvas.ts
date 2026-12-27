/**
 * Drawing of the assembly show: the stage (the original film, the crop taken from it and the phone it goes
 * to) and the timeline with the whole clip in view. Colours are the show's own: it is always dark.
 */

import { normalizeTitleStyle, splitTitleLines, titleCenter, titleScale } from "@/lib/title-style";
import {
  type Box,
  type CaptionLine,
  type ShowClip,
  type ShowStage,
  clamp01,
  clockLabel,
  cropAt,
  momentBounds,
  sceneCount,
  stageIndex,
} from "./assembly-crew";

export const BRAND = "oklch(0.72 0.19 45)";
const DESK = "17,14,12";
const PART = "#1f1a17";
const CAM_COLOR = "#34d399";
const TEASER_COLOR = "#f472b6";
const REVIEW_COLOR = "#38bdf8";
const CAM_SHARE = 768 / 1920;
const WEBCAM_LAYOUTS = new Set(["vertical_gameplay", "vertical_gameplay_bottom", "vertical_cam_float"]);
export const TITLE_SECONDS = 4;

const clamp = (x: number, a: number, b: number) => Math.min(b, Math.max(a, x));
export const easeInOut = (x: number) => (x <= 0 ? 0 : x >= 1 ? 1 : x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
export const easeOut = (x: number) => 1 - Math.pow(1 - clamp01(x), 3);

// ---------- geometry

export interface StageLayout {
  width: number;
  height: number;
  wide: boolean;
  source: Box;
  phone: Box;
}

/** Room around the drawing for the glow of the finished phone. */
export const STAGE_BLEED = 22;
export const TIMELINE_HEIGHT = 142;

export function stageLayout(width: number, aspect = 16 / 9): StageLayout {
  if (width >= 640) {
    const ph = clamp(width * 0.42, 300, 410);
    const pw = (ph * 9) / 16;
    const room = width - pw - width * 0.06;
    // A tall source (or a very wide one) sits inside the same room.
    const sh = Math.min(room / aspect, ph);
    const sw = sh * aspect;
    return {
      width, height: ph, wide: true,
      source: { x: (room - sw) / 2, y: (ph - sh) / 2, w: sw, h: sh },
      phone: { x: width - pw, y: 0, w: pw, h: ph },
    };
  }
  const sh = Math.min(width / aspect, width * 0.75);
  const sw = sh * aspect;
  const pw = Math.min(width * 0.6, 250);
  const ph = (pw * 16) / 9;
  return {
    width, height: sh + 34 + ph, wide: false,
    source: { x: (width - sw) / 2, y: 0, w: sw, h: sh },
    phone: { x: (width - pw) / 2, y: sh + 34, w: pw, h: ph },
  };
}

/** Part of the frame (fractions) cover-fitted to an aspect, around its centre, in fractions. */
export function coverCut(box: Box, sourceAspect: number, aspect: number): Box {
  // In units of the frame's height.
  const bw = box.w * sourceAspect, bh = box.h;
  const [w, h] = bw / bh > aspect ? [bh * aspect, bh] : [bw, bw / aspect];
  const cx = (box.x + box.w / 2) * sourceAspect, cy = box.y + box.h / 2;
  return {
    x: clamp(cx - w / 2, 0, Math.max(0, sourceAspect - w)) / sourceAspect,
    y: clamp(cy - h / 2, 0, Math.max(0, 1 - h)),
    w: w / sourceAspect,
    h,
  };
}

type Piece = { cut: Box; tile: Box; color: string; border?: boolean };

/**
 * What goes from the film to the phone at a moment of the clip (fractions of each): exactly what the render
 * uses. Null while it is still being found.
 */
export function layoutPieces(clip: ShowClip, sourceAspect: number, time: number, stage: ShowStage): Piece[] | null {
  const layout = clip.layout || "vertical";
  const full: Box = { x: 0, y: 0, w: 1, h: 1 };
  const screen = 9 / 16;
  const { framing, regions } = clip;
  if (framing && "split" in framing) {
    const [a, b] = framing.split;
    return [
      { cut: a, tile: { x: 0, y: 0, w: 1, h: 0.5 }, color: CAM_COLOR },
      { cut: b, tile: { x: 0, y: 0.5, w: 1, h: 0.5 }, color: BRAND },
    ];
  }
  if (framing) return [{ cut: { x: cropAt(framing, time), y: framing.y, w: framing.w, h: framing.h }, tile: full, color: BRAND }];
  if (WEBCAM_LAYOUTS.has(layout) && regions?.cam && regions.game) {
    if (layout === "vertical_cam_float") {
      const tile = { x: 40 / 1080, y: 300 / 1920, w: 480 / 1080, h: (480 * 768) / 1080 / 1920 };
      return [
        { cut: coverCut(regions.game, sourceAspect, screen), tile: full, color: BRAND },
        { cut: coverCut(regions.cam, sourceAspect, 1080 / 768), tile, color: CAM_COLOR, border: true },
      ];
    }
    const camTop = layout === "vertical_gameplay";
    return [
      { cut: coverCut(regions.cam, sourceAspect, 1080 / 768), tile: { x: 0, y: camTop ? 0 : 1 - CAM_SHARE, w: 1, h: CAM_SHARE }, color: CAM_COLOR },
      { cut: coverCut(regions.game, sourceAspect, 1080 / 1152), tile: { x: 0, y: camTop ? CAM_SHARE : 0, w: 1, h: 1 - CAM_SHARE }, color: BRAND },
    ];
  }
  if (layout === "vertical_blur" || layout === "original") {
    const h = Math.min(1, screen / sourceAspect), w = Math.min(1, sourceAspect / screen);
    return [{ cut: full, tile: { x: (1 - w) / 2, y: (1 - h) / 2, w, h }, color: BRAND }];
  }
  // The render started and did not say its crop: the middle is the best guess.
  return stageIndex(stage) >= stageIndex("render")
    ? [{ cut: coverCut(full, sourceAspect, screen), tile: full, color: BRAND }]
    : null;
}

const place = (box: Box, inside: Box): Box => ({
  x: inside.x + box.x * inside.w, y: inside.y + box.y * inside.h, w: box.w * inside.w, h: box.h * inside.h,
});
const mix = (a: Box, b: Box, k: number): Box => ({
  x: a.x + (b.x - a.x) * k, y: a.y + (b.y - a.y) * k, w: a.w + (b.w - a.w) * k, h: a.h + (b.h - a.h) * k,
});
const rounded = (ctx: CanvasRenderingContext2D, b: Box, r: number) => {
  ctx.beginPath();
  ctx.roundRect(b.x, b.y, Math.max(0, b.w), Math.max(0, b.h), Math.max(0, Math.min(r, b.w / 2, b.h / 2)));
};

// ---------- what is written on the phone

const fontStack = (clip: ShowClip) => `"kortes-${clip.caption_look?.font ?? "THEBOLDFONT"}", "kortes-Poppins-ExtraBold", system-ui, sans-serif`;

export function activeLine(lines: CaptionLine[], time: number) {
  return lines.findIndex((line, i) => time >= line.start && time < Math.min(line.end + 0.3, lines[i + 1]?.start ?? Infinity));
}

function drawCaption(ctx: CanvasRenderingContext2D, screen: Box, clip: ShowClip, lines: CaptionLine[], time: number) {
  const line = lines[activeLine(lines, time)];
  const look = clip.caption_look;
  if (!line || look === null) return;
  ctx.save();
  const px = screen.w * (look?.size ?? 0.057);
  ctx.font = `800 ${px}px ${fontStack(clip)}`;
  ctx.textBaseline = "middle";
  ctx.lineJoin = "round";
  const texts = line.words.map((w) => (look?.upper ?? true ? w.text.toUpperCase() : w.text));
  const space = ctx.measureText(" ").width * 1.2;
  const total = texts.reduce((sum, text) => sum + ctx.measureText(text).width, 0) + space * (texts.length - 1);
  const k = Math.min(1, (screen.w * 0.88) / total);
  let x = screen.x + (screen.w - total * k) / 2;
  const y = screen.y + screen.h * ((look?.y ?? 0.8) - 0.025);
  texts.forEach((text, i) => {
    const word = line.words[i], next = line.words[i + 1];
    ctx.save();
    ctx.translate(x, y);
    ctx.scale(k, k);
    ctx.lineWidth = px * 0.2;
    ctx.strokeStyle = "#000";
    ctx.strokeText(text, 0, 0);
    ctx.fillStyle = time >= word.start && time < (next ? next.start : word.end + 0.3) ? (look?.highlight ?? "#FFE000") : (look?.color ?? "#fff");
    ctx.fillText(text, 0, 0);
    ctx.restore();
    x += (ctx.measureText(text).width + space) * k;
  });
  ctx.restore();
}

/** The title in the user's style (captions.build_hook_title_ass), its lines opening one after the other. */
function drawTitle(ctx: CanvasRenderingContext2D, screen: Box, clip: ShowClip, k: number) {
  if (!clip.title || k <= 0) return;
  const style = normalizeTitleStyle(clip.title_style);
  const boxed = style.preset !== "classico" && style.preset !== "destaque";
  const text = boxed ? clip.title.toUpperCase() : clip.title;
  const charW = boxed ? 0.6 : 0.54;
  const scale = titleScale(style), W = screen.w, H = screen.h;
  const usable = W * 0.86;
  const lines = splitTitleLines(text, Math.max(10, Math.floor(usable / (W * 0.068 * scale * charW))));
  const longest = Math.max(1, ...lines.map((l) => l.length));
  const px = Math.max(W * 0.04, Math.min((usable * 0.92) / (longest * charW), W * 0.085 * scale));
  const pad = px / 4;
  const step = boxed ? px * 1.12 + pad * 1.7 : px * 1.14;
  const block = step * lines.length;
  const centre = clamp(titleCenter(style, clip.layout ?? undefined) * H, 0.05 * H + block / 2, Math.max(0.05 * H + block / 2, 0.95 * H - block / 2));
  ctx.save();
  ctx.font = `800 ${px}px ${fontStack(clip)}`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.lineJoin = "round";
  lines.forEach((line, i) => {
    const open = easeOut((k - (i / lines.length) * 0.6) / 0.4);
    if (open <= 0) return;
    const w = ctx.measureText(line).width + pad * 2;
    const box = { x: screen.x + (W - w) / 2, y: screen.y + centre - block / 2 + i * step, w, h: step };
    const last = i === lines.length - 1;
    ctx.save();
    ctx.beginPath();
    ctx.rect(box.x, box.y, box.w * open, box.h);
    ctx.clip();
    let color = "#fff";
    if (boxed) {
      ctx.fillStyle = style.preset === "faixa" ? "rgba(0,0,0,0.78)" : style.preset === "faixa_cor" || last ? style.color : "#fff";
      if (style.preset === "duas_cores" && !last) color = "#000";
      ctx.fillRect(box.x, box.y, box.w, box.h);
    } else {
      if (style.preset === "destaque") color = style.color;
      ctx.lineWidth = px / (style.preset === "destaque" ? 3.5 : 5);
      ctx.strokeStyle = "#000";
      ctx.strokeText(line, screen.x + W / 2, box.y + step * 0.53);
    }
    ctx.fillStyle = color;
    ctx.fillText(line, screen.x + W / 2, box.y + step * 0.53);
    ctx.restore();
  });
  ctx.restore();
}

// ---------- the stage

export interface StageScene {
  clip: ShowClip;
  stage: ShowStage;
  lines: CaptionLine[];
  /** Seconds since the step on screen started. */
  elapsed: number;
  /** Seconds since the film came on screen (null: not yet) and since its crop is known. */
  film: number | null;
  crop: number | null;
  /** Where on the clip the picture is. */
  time: number;
  /** Where the caption build is (seconds of the clip) while there is no picture. */
  captionTime: number | null;
  share: number;
  video: HTMLVideoElement | null;
  final: HTMLVideoElement | null;
  /** The page's own font, for the show's labels. */
  font: string;
}

export function drawStage(ctx: CanvasRenderingContext2D, layout: StageLayout, s: StageScene, ratio: number) {
  const { source: S, phone: P } = layout;
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, layout.width + 2 * STAGE_BLEED, layout.height + 2 * STAGE_BLEED);
  ctx.translate(STAGE_BLEED, STAGE_BLEED);
  const done = s.stage === "pronto";
  const leaving = done ? 1 - easeOut(s.elapsed / 0.6) : 1;
  const video = s.film !== null ? s.video : null;
  const aspect = video?.videoWidth ? video.videoWidth / video.videoHeight : 16 / 9;
  const pieces = video ? layoutPieces(s.clip, aspect, s.time, s.stage) : null;
  const t = pieces && s.crop !== null ? s.crop : 0;
  const cut = pieces ? easeInOut(t / 0.8) : 0, beam = pieces ? easeInOut((t - 0.7) / 0.6) : 0, landed = pieces ? easeOut((t - 1.1) / 0.5) : 0;
  const cuts = pieces?.map((piece) => mix(S, place(piece.cut, S), cut)) ?? [];

  if (video && leaving > 0) {
    ctx.save();
    ctx.globalAlpha = easeOut((s.film ?? 0) / 0.7) * leaving;
    rounded(ctx, S, 14);
    ctx.clip();
    ctx.drawImage(video, S.x, S.y, S.w, S.h);
    if (cut > 0) {
      // What stays out goes dark.
      ctx.fillStyle = `rgba(${DESK},${0.72 * cut})`;
      ctx.beginPath();
      ctx.rect(S.x, S.y, S.w, S.h);
      for (const box of mergeRects(cuts)) ctx.rect(box.x, box.y, box.w, box.h);
      ctx.fill("evenodd");
    } else if (!pieces) {
      // Looking for the frame: a light goes over the film.
      const x = S.x + S.w * (((s.film ?? 0) / 2.4) % 1.3) - S.w * 0.15;
      const light = ctx.createLinearGradient(x - S.w * 0.12, 0, x + S.w * 0.12, 0);
      light.addColorStop(0, "rgba(52,211,153,0)");
      light.addColorStop(0.5, "rgba(52,211,153,0.28)");
      light.addColorStop(1, "rgba(52,211,153,0)");
      ctx.fillStyle = light;
      ctx.fillRect(S.x, S.y, S.w, S.h);
    }
    ctx.restore();
    ctx.save();
    ctx.globalAlpha = leaving;
    pieces?.forEach((piece, i) => {
      const from = cuts[i], to = place(piece.tile, P);
      if (beam > 0) drawBeam(ctx, layout.wide, from, to, beam, piece.color);
      ctx.strokeStyle = piece.color;
      ctx.lineWidth = 2.5;
      rounded(ctx, { x: from.x + 1.2, y: from.y + 1.2, w: from.w - 2.4, h: from.h - 2.4 }, cut < 1 ? 14 : 7);
      ctx.stroke();
    });
    ctx.restore();
  }

  // The phone.
  ctx.save();
  if (done) {
    ctx.shadowColor = "rgba(255,120,50,0.55)";
    ctx.shadowBlur = 26 * ratio * easeOut(s.elapsed / 0.8);
  }
  ctx.fillStyle = "#2b2520";
  rounded(ctx, P, 26);
  ctx.fill();
  ctx.restore();
  const T = { x: P.x + 6, y: P.y + 6, w: P.w - 12, h: P.h - 12 };
  ctx.save();
  rounded(ctx, T, 20);
  ctx.clip();
  ctx.fillStyle = "#0a0807";
  ctx.fillRect(T.x, T.y, T.w, T.h);
  if (done && s.final && s.final.readyState >= 2 && s.final.videoWidth) {
    drawContained(ctx, s.final, T);
  } else {
    if (video && pieces && landed > 0) {
      ctx.globalAlpha = landed;
      if (s.clip.layout === "vertical_blur" && !s.clip.framing) {
        ctx.save();
        ctx.filter = `blur(${8 * ratio}px) brightness(0.85)`;
        const fill = coverCut({ x: 0, y: 0, w: 1, h: 1 }, aspect, 9 / 16);
        ctx.drawImage(video, fill.x * video.videoWidth, fill.y * video.videoHeight, fill.w * video.videoWidth, fill.h * video.videoHeight, T.x - 8, T.y - 8, T.w + 16, T.h + 16);
        ctx.restore();
      }
      for (const piece of pieces) {
        const { cut: c } = piece, tile = place(piece.tile, T);
        ctx.drawImage(video, c.x * video.videoWidth, c.y * video.videoHeight, c.w * video.videoWidth, c.h * video.videoHeight, tile.x, tile.y, tile.w, tile.h);
        if (piece.border) {
          ctx.strokeStyle = "#fff";
          ctx.lineWidth = Math.max(1.5, (T.w * 6) / 1080);
          ctx.strokeRect(tile.x, tile.y, tile.w, tile.h);
        }
      }
      ctx.globalAlpha = 1;
    }
    const at = stageIndex(s.stage);
    const always = normalizeTitleStyle(s.clip.title_style).duration === "always";
    if (at < stageIndex("cortes")) {
      ctx.fillStyle = "#8a7f75";
      ctx.font = `500 14px ${s.font}`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ["O corte vai", "aparecer aqui"].forEach((text, i) => ctx.fillText(text, T.x + T.w / 2, T.y + T.h / 2 - 10 + i * 20));
    } else if (s.captionTime !== null) {
      drawTitle(ctx, T, s.clip, at > stageIndex("cortes") ? 1 : s.elapsed / 1.2);
    } else if (always || s.time < TITLE_SECONDS || t < 3) {
      drawTitle(ctx, T, s.clip, 1);
    }
    if (s.captionTime !== null) drawCaption(ctx, T, s.clip, s.lines, s.captionTime);
    else if (landed > 0.5 || video) drawCaption(ctx, T, s.clip, s.lines, s.time);
  }
  ctx.restore();

  if (done || s.stage === "render") {
    // The phone's edge fills up as the video is made.
    const share = done ? 1 : s.share;
    const edge = { x: P.x + 2, y: P.y + 2, w: P.w - 4, h: P.h - 4 };
    const length = 2 * (edge.w + edge.h) - 8 * 24 + 2 * Math.PI * 24;
    ctx.save();
    ctx.strokeStyle = BRAND;
    ctx.lineWidth = 4;
    if (share < 1) ctx.setLineDash([length * share, length]);
    rounded(ctx, edge, 24);
    if (share > 0) ctx.stroke();
    ctx.restore();
  }
}

/** Boxes that overlap would cancel each other in an even-odd fill: keep the one that holds the other. */
function mergeRects(boxes: Box[]): Box[] {
  const overlap = (a: Box, b: Box) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
  if (boxes.length < 2 || !overlap(boxes[0], boxes[1])) return boxes;
  const [a, b] = boxes;
  const x = Math.min(a.x, b.x), y = Math.min(a.y, b.y);
  return [{ x, y, w: Math.max(a.x + a.w, b.x + b.w) - x, h: Math.max(a.y + a.h, b.y + b.h) - y }];
}

function drawBeam(ctx: CanvasRenderingContext2D, wide: boolean, from: Box, to: Box, k: number, color: string) {
  const mid = (a: number, b: number) => a + (b - a) * k;
  ctx.save();
  let light: CanvasGradient;
  ctx.beginPath();
  if (wide) {
    const a = from.x + from.w, inset = Math.min(22, to.h * 0.1);
    if (to.x <= a) return ctx.restore();
    light = ctx.createLinearGradient(a, 0, to.x, 0);
    ctx.moveTo(a, from.y + 3);
    ctx.lineTo(mid(a, to.x), mid(from.y + 3, to.y + inset));
    ctx.lineTo(mid(a, to.x), mid(from.y + from.h - 3, to.y + to.h - inset));
    ctx.lineTo(a, from.y + from.h - 3);
  } else {
    const a = from.y + from.h, inset = Math.min(20, to.w * 0.1);
    if (to.y <= a) return ctx.restore();
    light = ctx.createLinearGradient(0, a, 0, to.y);
    ctx.moveTo(from.x + 3, a);
    ctx.lineTo(mid(from.x + 3, to.x + inset), mid(a, to.y));
    ctx.lineTo(mid(from.x + from.w - 3, to.x + to.w - inset), mid(a, to.y));
    ctx.lineTo(from.x + from.w - 3, a);
  }
  light.addColorStop(0, color);
  light.addColorStop(1, `color-mix(in oklab, ${color} 30%, transparent)`);
  ctx.globalAlpha *= 0.32;
  ctx.fillStyle = light;
  ctx.fill();
  ctx.restore();
}

function drawContained(ctx: CanvasRenderingContext2D, video: HTMLVideoElement, box: Box) {
  const k = Math.min(box.w / video.videoWidth, box.h / video.videoHeight);
  const w = video.videoWidth * k, h = video.videoHeight * k;
  ctx.drawImage(video, box.x + (box.w - w) / 2, box.y + (box.h - h) / 2, w, h);
}

// ---------- the timeline

export interface TimelineScene {
  clip: ShowClip;
  stage: ShowStage;
  lines: CaptionLine[];
  elapsed: number;
  duration: number;
  /** Where the playhead is, and whether it is the captions' build that moves it. */
  time: number | null;
  building: boolean;
  /** How much of the captions is in place (0-1). */
  placed: number;
  film: number | null;
  strip: HTMLImageElement | null;
  font: string;
}

export const timelineGutter = (width: number) => (width < 520 ? 0 : 62);

/** The clip's length at this step: the pick's own until the real cuts arrive. */
export function shownDuration(clip: ShowClip, stage: ShowStage) {
  if (stageIndex(stage) >= stageIndex("cortes") && clip.duration) return clip.duration;
  const { bounds } = momentBounds(clip, stage);
  return Math.max(0, bounds[1] - bounds[0]);
}

export function drawTimeline(ctx: CanvasRenderingContext2D, width: number, s: TimelineScene, ratio: number) {
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, TIMELINE_HEIGHT);
  const { clip, stage, duration } = s;
  if (duration <= 0) return;
  const gutter = timelineGutter(width), room = width - gutter;
  const x = (seconds: number) => gutter + (seconds / duration) * room;
  const at = stageIndex(stage);
  const heard = at > 0 ? duration : duration * easeOut((s.elapsed - 0.2) / 2.2);
  const voice = { y: 26, h: 34 }, film = { y: 68, h: 42 }, text = { y: 117, h: 20 };

  ctx.textBaseline = "middle";
  ctx.fillStyle = "#8a7f75";
  if (gutter) {
    ctx.font = `500 12.5px ${s.font}`;
    ctx.fillText("Voz", 0, voice.y + voice.h / 2);
    ctx.fillText("Vídeo", 0, film.y + film.h / 2);
    ctx.fillText("Legenda", 0, text.y + text.h / 2);
  }
  ctx.font = `500 11.5px ${s.font}`;
  const every = [1, 2, 5, 10, 15, 20, 30, 60].find((n) => (n / duration) * room >= 58) ?? 60;
  for (let second = 0; x(second) <= width - 16; second += every) {
    const label = clockLabel(second);
    ctx.fillText(label, second ? x(second) - ctx.measureText(label).width / 2 : gutter, 8);
  }

  // The voice. What the Revisor added is blue while it is the Revisor's turn.
  const { picked, bounds } = momentBounds(clip, stage);
  const levels = clip.voice ?? [];
  const bars = Math.floor(room / 5);
  for (let i = 0; i < bars; i++) {
    const second = (i / bars) * duration;
    if (second > heard) break;
    const index = Math.min(Math.floor(second), levels.length - 1);
    const level = levels.length ? levels[index] + ((levels[index + 1] ?? levels[index]) - levels[index]) * (second % 1) : 0.5;
    const noise = Math.abs((Math.sin((i + 1) * 12.9898) * 43758.5453) % 1);
    const h = Math.max(3, voice.h * clamp(level, 0.1, 1) * (0.62 + 0.38 * noise));
    const source = bounds[0] + second;
    const added = stage === "revisao" && !!clip.review && (source < picked[0] - 0.5 || source > picked[1] + 0.5);
    ctx.fillStyle = added ? REVIEW_COLOR : !s.building && s.time !== null && second <= s.time ? BRAND : "#6b6058";
    rounded(ctx, { x: gutter + i * 5, y: voice.y + (voice.h - h) / 2, w: 3, h }, 1.5);
    ctx.fill();
  }

  // The film: one block per piece of the source, then per scene of the crop.
  const joins = new Set<number>([0]);
  let cursor = 0;
  const teaserEnd = (clip.ranges ?? []).slice(0, clip.teaser ?? 0).reduce((sum, [a, b]) => sum + b - a, 0);
  if (at >= stageIndex("cortes")) for (const [a, b] of clip.ranges ?? []) joins.add((cursor += b - a));
  if (s.film !== null && clip.framing && "pieces" in clip.framing && sceneCount(clip.framing) > 1) {
    clip.framing.pieces.forEach(([start, , from], i, all) => {
      if (i && Math.abs(from - all[i - 1][3]) > 0.02) joins.add(start);
    });
  }
  const starts = [...joins].filter((second) => second < duration - 0.05).sort((a, b) => a - b);
  const shown = s.film === null ? 0 : easeOut(s.film / 1.4);
  starts.forEach((start, i) => {
    const box = { x: x(start), y: film.y, w: x(Math.min(starts[i + 1] ?? duration, heard)) - x(start) - 1.5, h: film.h };
    if (box.w <= 0) return;
    ctx.save();
    rounded(ctx, box, 4);
    ctx.clip();
    ctx.fillStyle = PART;
    ctx.fillRect(box.x, box.y, box.w, box.h);
    const strip = s.strip, frames = clip.strip_frames ?? 0;
    if (strip && frames > 0 && start <= duration * shown) {
      const fw = strip.naturalWidth / frames, w = (film.h * fw) / strip.naturalHeight;
      for (let left = box.x; left < box.x + box.w; left += w) {
        const frame = clamp(Math.floor((((left - gutter) / room) * duration + 0.4) / duration * frames), 0, frames - 1);
        ctx.drawImage(strip, frame * fw, 0, fw, strip.naturalHeight, left, box.y, w, film.h);
      }
      const from = Math.max(box.x, x(s.time ?? 0));
      ctx.fillStyle = `rgba(${DESK},0.45)`;
      if (from < box.x + box.w) ctx.fillRect(from, box.y, box.x + box.w - from, box.h);
    }
    ctx.restore();
  });
  ctx.font = `600 11px ${s.font}`;
  const tag = (label: string, left: number, y: number, w: number, color: string, ink: string) => {
    ctx.fillStyle = color;
    rounded(ctx, { x: left, y, w: Math.max(w, ctx.measureText(label).width + 12), h: 16 }, 4);
    ctx.fill();
    ctx.fillStyle = ink;
    ctx.fillText(label, left + 6, y + 8.5);
  };
  if (at >= stageIndex("cortes")) {
    const style = normalizeTitleStyle(clip.title_style);
    if (clip.title) tag("Título", x(0), film.y, style.duration === "always" ? room : x(Math.min(TITLE_SECONDS, duration)) - x(0), style.color, "#fff");
    if (teaserEnd > 0) tag("Gancho", x(0), film.y + film.h - 16, x(teaserEnd) - x(0) - 1.5, TEASER_COLOR, "#2a0d1b");
  }

  // The captions.
  if (clip.caption_look !== null) {
    s.lines.forEach((line, i) => {
      const k = s.placed * s.lines.length - i;
      if (k <= 0) return;
      const left = x(line.start);
      const next = s.lines[i + 1]?.start ?? Infinity;
      const w = Math.max(3, x(Math.min(next, line.end + 0.3, duration)) - left - 2);
      const speaking = !s.building && s.time !== null && s.time >= line.start && s.time < next;
      ctx.globalAlpha = clamp01(k);
      ctx.fillStyle = speaking ? (clip.caption_look?.highlight ?? "#ffd21f") : s.building && k < 1.6 ? "#f472b6" : !s.building && line.start < (s.time ?? 0) ? "#8d7c58" : "#4a4139";
      rounded(ctx, { x: left, y: text.y - (1 - clamp01(k)) * 7, w, h: text.h }, 4);
      ctx.fill();
      ctx.globalAlpha = 1;
    });
  }

  if (s.time !== null) {
    const left = x(clamp(s.time, 0, duration));
    ctx.fillStyle = s.building ? "#f472b6" : "#fff";
    ctx.fillRect(left - 1, 18, 2, TIMELINE_HEIGHT - 24);
    const label = clockLabel(s.time);
    ctx.font = `600 11.5px ${s.font}`;
    const w = ctx.measureText(label).width + 14;
    const box = { x: clamp(left - w / 2, gutter, width - w), y: 0, w, h: 18 };
    rounded(ctx, box, 9);
    ctx.fill();
    ctx.fillStyle = "#15100c";
    ctx.fillText(label, box.x + 7, 9.5);
  }
}
