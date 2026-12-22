"use client";

import { useEffect, useRef } from "react";

/**
 * Hero: a live (16:9) is cut by the Kortes scissors as you scroll. The game
 * strip and the webcam come off as torn paper and land in a phone, already in
 * the vertical layout, with captions: the whole product in one gesture.
 *
 * Everything is drawn on one canvas from one <video>, so the pieces stay in
 * sync. The scissors open the first cut by themselves; from there the scroll
 * drives it, and the other clips of the live fan out behind the first. Until the video can play, its poster stands in for it. With
 * reduced motion nothing moves by itself, and ?still shows the finished clip.
 */

// The live, 1600x900. Crops are the ones Kortes' webcam detector found on it.
const SRC = { w: 1600, h: 900 };
const CAM = { x: 42, y: 13, w: 343, h: 243 };
const GAME = { x: 378, y: 0, w: 843, h: 900 };
// The finished clip keeps "talking": one word at a time, line after line.
const CAPTIONS = [["OLHA", "ISSO", "AQUI!"], ["ELE", "TÁ", "MIRANDO"], ["AGORA", "VAI!"]];
const WORD_MS = 380;
const HOLD_MS = 700;
const TITLE = ["A MISSÃO MAIS TENSA", "DO GTA 6"];
// The other clips of the same live, fanned out behind the first. /hero/cuts.mp4
// holds the four side by side (360x640 each), so one decoder plays them all.
type Side = { cell: number; at: number; depth: number; title: string[]; band: string; ink: string; titleY: number; caption: string; captionY: number };
const CELL = { w: 360, h: 640 };
const SIDES: Side[] = [
  { cell: 1, at: -1, depth: 1, title: ["ELE NÃO", "ESPERAVA"], band: "#ffd400", ink: "#0c0a09", titleY: 0.09, caption: "OLHA ALI!", captionY: 0.5 },
  { cell: 3, at: 1, depth: 1, title: ["CERCADO", "SEM SAÍDA"], band: "", ink: "#fff", titleY: 0.09, caption: "E AGORA?", captionY: 0.68 },
  { cell: 0, at: -0.54, depth: 0.55, title: ["O PLANO", "DEU ERRADO"], band: "#eb5116", ink: "#fff", titleY: 0.08, caption: "CORRE!", captionY: 0.74 },
  { cell: 2, at: 0.54, depth: 0.55, title: ["A REAÇÃO", "DELE"], band: "#ffffff", ink: "#0c0a09", titleY: 0.44, caption: "SÉRIO?", captionY: 0.76 },
];
// How far the first cut goes on its own when the page opens.
const AUTO_CUT = 0.42;
const STEPS = ["Acha o momento", "Enquadra o jogo", "Recorta a webcam"];

/** The caption line at `ms` since the clip was finished, and its newest word's age. */
function captionAt(ms: number) {
  const total = CAPTIONS.reduce((sum, line) => sum + line.length * WORD_MS + HOLD_MS, 0);
  let t = ms % total;
  for (const line of CAPTIONS) {
    const length = line.length * WORD_MS + HOLD_MS;
    if (t < length) {
      const n = Math.min(line.length, Math.floor(t / WORD_MS) + 1);
      return { words: line.slice(0, n), age: t - (n - 1) * WORD_MS };
    }
    t -= length;
  }
  return { words: CAPTIONS[0], age: HOLD_MS };
}

type Rect = { x: number; y: number; w: number; h: number };
const clamp = (v: number, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const prog = (p: number, a: number, b: number) => clamp((p - a) / (b - a));
const easeOut = (x: number) => 1 - Math.pow(1 - x, 3);
const easeInOut = (x: number) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2);
const easeBack = (x: number) => 1 + 2.4 * Math.pow(x - 1, 3) + 1.4 * Math.pow(x - 1, 2);
const lerp = (a: number, b: number, p: number) => a + (b - a) * p;

// A torn edge: the same jagged line for both sides of a cut, so they fit.
function tear(seed: number, length: number, step = 14, amp = 5) {
  const pts: number[] = [];
  let s = seed;
  for (let d = 0; d <= length; d += step) {
    s = (s * 9301 + 49297) % 233280;
    pts.push(((s / 233280) * 2 - 1) * amp);
  }
  return pts;
}
const LEFT = tear(11, SRC.h);
const RIGHT = tear(29, SRC.h);
const CAM_TOP = tear(41, CAM.w);
const CAM_SIDE = tear(53, CAM.h);

/** Path of a piece, in source pixels. Torn sides follow the cut lines. */
function strip(ctx: CanvasRenderingContext2D) {
  ctx.beginPath();
  LEFT.forEach((o, i) => {
    const y = Math.min(SRC.h, i * 14);
    if (i === 0) ctx.moveTo(GAME.x + o, y);
    else ctx.lineTo(GAME.x + o, y);
  });
  for (let i = RIGHT.length - 1; i >= 0; i--) ctx.lineTo(GAME.x + GAME.w + RIGHT[i], Math.min(SRC.h, i * 14));
  ctx.closePath();
}
function cam(ctx: CanvasRenderingContext2D) {
  ctx.beginPath();
  ctx.moveTo(CAM.x, CAM.y);
  CAM_TOP.forEach((o, i) => ctx.lineTo(CAM.x + Math.min(CAM.w, i * 14), CAM.y + o));
  CAM_SIDE.forEach((o, i) => ctx.lineTo(CAM.x + CAM.w + o, CAM.y + Math.min(CAM.h, i * 14)));
  for (let i = CAM_TOP.length - 1; i >= 0; i--) ctx.lineTo(CAM.x + Math.min(CAM.w, i * 14), CAM.y + CAM.h - CAM_TOP[i]);
  for (let i = CAM_SIDE.length - 1; i >= 0; i--) ctx.lineTo(CAM.x - CAM_SIDE[i], CAM.y + Math.min(CAM.h, i * 14));
  ctx.closePath();
}
/** The hole the webcam leaves. It stops short of the cut line, so it stays inside the left piece. */
function camHole(ctx: CanvasRenderingContext2D) {
  const right = GAME.x - 14;
  ctx.moveTo(CAM.x, CAM.y);
  CAM_TOP.forEach((o, i) => ctx.lineTo(Math.min(right, CAM.x + i * 14), CAM.y + o));
  for (let i = CAM_TOP.length - 1; i >= 0; i--) ctx.lineTo(Math.min(right, CAM.x + i * 14), CAM.y + CAM.h - CAM_TOP[i]);
  ctx.closePath();
}
function leftRest(ctx: CanvasRenderingContext2D) {
  ctx.beginPath();
  ctx.moveTo(0, 0);
  LEFT.forEach((o, i) => ctx.lineTo(GAME.x + o, Math.min(SRC.h, i * 14)));
  ctx.lineTo(0, SRC.h);
  ctx.closePath();
}
function rightRest(ctx: CanvasRenderingContext2D) {
  ctx.beginPath();
  ctx.moveTo(SRC.w, 0);
  RIGHT.forEach((o, i) => ctx.lineTo(GAME.x + GAME.w + o, Math.min(SRC.h, i * 14)));
  ctx.lineTo(SRC.w, SRC.h);
  ctx.closePath();
}

/** The Kortes scissors, blades opened by `open` (0-1), pointing right. */
function scissors(ctx: CanvasRenderingContext2D, x: number, y: number, size: number, angle: number, open: number) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  const k = size / 200;
  ctx.scale(k, k);
  ctx.translate(-150, -86);
  ctx.lineWidth = 16.6;
  ctx.lineCap = "round";
  ctx.shadowColor = "rgba(0,0,0,.35)";
  ctx.shadowBlur = 18;
  ctx.shadowOffsetY = 8;
  const pivot = (deg: number, color: string, draw: () => void) => {
    ctx.save();
    ctx.translate(103.5, 86.1);
    ctx.rotate((deg * Math.PI) / 180);
    ctx.translate(-103.5, -86.1);
    ctx.strokeStyle = color;
    draw();
    ctx.restore();
  };
  pivot(-14 * open, "#d6d3d1", () => {
    ctx.beginPath();
    ctx.arc(44.3, 61.1, 25, 0, Math.PI * 2);
    ctx.moveTo(44.3, 86.1);
    ctx.lineTo(103.5, 86.1);
    ctx.moveTo(150, 86.1);
    ctx.lineTo(180.7, 86.1);
    ctx.stroke();
  });
  pivot(14 * open, "#eb5116", () => {
    ctx.beginPath();
    ctx.arc(77.7, 147.3, 25, 0, Math.PI * 2);
    ctx.moveTo(60.02, 129.62);
    ctx.lineTo(156.34, 33.3);
    ctx.stroke();
  });
  ctx.restore();
}

function roundRect(ctx: CanvasRenderingContext2D, r: Rect, rad: number) {
  ctx.beginPath();
  if (ctx.roundRect) {
    ctx.roundRect(r.x, r.y, r.w, r.h, rad);
    return;
  }
  // older Safari
  const k = Math.min(rad, r.w / 2, r.h / 2);
  ctx.moveTo(r.x + k, r.y);
  ctx.arcTo(r.x + r.w, r.y, r.x + r.w, r.y + r.h, k);
  ctx.arcTo(r.x + r.w, r.y + r.h, r.x, r.y + r.h, k);
  ctx.arcTo(r.x, r.y + r.h, r.x, r.y, k);
  ctx.arcTo(r.x, r.y, r.x + r.w, r.y, k);
  ctx.closePath();
}

export function HeroCut() {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const intro = useRef<HTMLDivElement>(null);
  const outro = useRef<HTMLDivElement>(null);
  const steps = useRef<HTMLDivElement>(null);
  const cuts = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    const el = wrap.current!;
    const cv = canvas.current!;
    const vid = video.current!;
    const ctx = cv.getContext("2d")!;
    // The cut follows the scroll, so it runs for everyone; ?still shows the
    // finished clip only.
    const still = new URLSearchParams(location.search).has("still");
    const touch = window.matchMedia("(max-width: 820px)").matches;
    // Without motion the hero is one screen: the headline beside the finished clip.
    el.dataset.still = still ? "1" : "";
    // Canvas text needs the real family name next/font generated.
    const fam = getComputedStyle(el).fontFamily || "system-ui, sans-serif";
    const calm = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const poster = new Image();
    poster.src = "/hero/live-poster.jpg";
    const born = performance.now();
    // The fan's clips load once the person starts scrolling.
    const cutsVid = cuts.current!;
    const cutsPoster = new Image();
    let cutsAsked = false;
    // The fan leans a little towards the mouse.
    const aim = { x: 0, y: 0 };
    const lean = { x: 0, y: 0 };
    const onPointer = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      aim.x = (e.clientX / window.innerWidth) * 2 - 1;
      aim.y = (e.clientY / window.innerHeight) * 2 - 1;
    };
    if (!calm) window.addEventListener("pointermove", onPointer, { passive: true });
    // Phone body with its soft shadow, painted once per size (blur is slow).
    let body: HTMLCanvasElement | null = null;
    const phoneBody = (w: number, h: number) => {
      const m = 60;
      if (body && body.width === Math.round((w + m * 2) * 2)) return { body, m };
      body = document.createElement("canvas");
      body.width = Math.round((w + m * 2) * 2);
      body.height = Math.round((h + m * 2) * 2);
      const b = body.getContext("2d")!;
      b.scale(2, 2);
      b.shadowColor = "rgba(60,20,5,.4)";
      b.shadowBlur = 70;
      b.shadowOffsetY = 40;
      roundRect(b, { x: m, y: m, w, h }, w * 0.13);
      b.fillStyle = "#0f0f10";
      b.fill();
      return { body, m };
    };
    let doneAt = 0;
    let raf = 0;
    let W = 0;
    let H = 0;
    // The drawn progress chases the scroll position: a mouse wheel moves in
    // big steps, and this turns each step into a glide instead of a jump.
    let shown = -1;
    let last = performance.now();

    const resize = () => {
      // Big desktop canvases are the expensive part: 1.5x is sharp enough.
      const dpr = Math.min(touch ? 2 : 1.5, window.devicePixelRatio || 1);
      const w = cv.clientWidth;
      const h = cv.clientHeight;
      // Phones resize while the address bar hides; ignore small height jumps.
      if (w === W && Math.abs(h - H) < 90 && W) return;
      W = w;
      H = h;
      cv.width = Math.round(W * dpr);
      cv.height = Math.round(H * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    window.addEventListener("resize", resize);
    // A lighter copy of the live for phones.
    vid.src = touch ? "/hero/live-540.mp4" : "/hero/live.mp4";
    vid.play().catch(() => {});

    // Draw only while the hero is on screen (battery and smooth scrolling below).
    let onScreen = true;
    const io = new IntersectionObserver(([entry]) => {
      onScreen = entry.isIntersecting;
      if (onScreen) {
        vid.play().catch(() => {});
        cancelAnimationFrame(raf);
        raf = requestAnimationFrame(draw);
      } else {
        vid.pause();
        cutsVid.pause();
      }
    });
    io.observe(el);

    const draw = () => {
      if (!onScreen) return;
      raf = requestAnimationFrame(draw);
      const box = el.getBoundingClientRect();
      const scrollable = box.height - window.innerHeight;
      const target = still ? 1 : clamp(-box.top / Math.max(1, scrollable));
      const now = performance.now();
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      shown = shown < 0 ? target : shown + (target - shown) * (1 - Math.exp(-dt * (touch ? 5 : 7)));
      if (Math.abs(target - shown) < 0.0004) shown = target;
      // The first cut takes most of the scroll, the fan opens in the rest.
      const p = clamp(shown * 1.2);
      const fan = still ? 0 : prog(shown, 0.73, 0.92);
      if (!cutsAsked && shown > 0.04) {
        cutsAsked = true;
        cutsPoster.src = "/hero/cuts.jpg";
        cutsVid.src = "/hero/cuts.mp4";
      }
      if (cutsAsked && fan > 0 === cutsVid.paused) {
        if (fan > 0) cutsVid.play().catch(() => {});
        else cutsVid.pause();
      }
      const follow = 1 - Math.exp(-dt * 5);
      lean.x += (aim.x - lean.x) * follow;
      lean.y += (aim.y - lean.y) * follow;
      const mobile = W <= 820;

      // phases
      const auto = calm ? 1 : easeInOut(prog(now - born, 700, 2600));
      const cutL = lerp(AUTO_CUT * auto, 1, easeInOut(prog(p, 0.05, 0.2)));
      const cutR = easeInOut(prog(p, 0.2, 0.34));
      const cutC = easeInOut(prog(p, 0.34, 0.46));
      const fall = prog(p, 0.46, 0.72);
      const fly = easeInOut(prog(p, 0.48, 0.7));
      const phoneIn = easeOut(prog(p, 0.54, 0.7));
      const done = prog(p, 0.7, 0.86);

      // Where the live sits, and where the phone ends up. It opens beside the
      // text (under it on phones), then grows to the middle as the text leaves.
      const introEl = intro.current;
      const rise = easeInOut(prog(p, 0.02, 0.13));
      let open: Rect;
      if (mobile) {
        const top = introEl && !still ? introEl.offsetTop + introEl.offsetHeight + 28 : H * 0.36;
        const w = Math.max(240, Math.min(W * 0.94, (H - top - 24) * (16 / 9)));
        open = { x: (W - w) / 2, y: top, w, h: (w * 9) / 16 };
      } else {
        const left = introEl ? introEl.offsetLeft + introEl.offsetWidth + 40 : W * 0.48;
        const w = Math.min(W - left - 28, (H - 170) * (16 / 9));
        open = { x: left, y: (H - (w * 9) / 16) / 2 + 30, w, h: (w * 9) / 16 };
      }
      // On a phone the live grows past the screen, and the view follows the scissors.
      const fw1 = mobile ? Math.max(W * 1.04, Math.min(W * 1.65, H * 0.46 * (16 / 9))) : Math.min(W * 0.84, (H - 140) * (16 / 9));
      const fh1 = (fw1 * 9) / 16;
      let x1 = (W - fw1) / 2;
      if (mobile) {
        const focus = lerp(lerp(500, 1100, easeInOut(prog(p, 0.17, 0.24))), 200, easeInOut(prog(p, 0.31, 0.37)));
        x1 = clamp(W / 2 - (focus / SRC.w) * fw1, W - fw1, 0);
      }
      const y1 = mobile ? Math.max(90, (H - fh1) / 2 - 20) : (H - fh1) / 2 + 30;
      const frame: Rect = { x: lerp(open.x, x1, rise), y: lerp(open.y, y1, rise), w: lerp(open.w, fw1, rise), h: lerp(open.h, fh1, rise) };
      const s = frame.w / SRC.w;
      // on phones the first clip steps back a little to leave room for the others
      const ph = mobile ? H * lerp(0.6, 0.52, easeInOut(fan)) : Math.min(H * 0.8, W * 0.46);
      const pw = (ph * 9) / 16;
      const phone: Rect = { x: (mobile ? W / 2 : W * 0.68) - pw / 2 + lean.x * 6 * fan, y: mobile ? H * 0.42 - ph / 2 : (H - ph) / 2 + 30 + lean.y * 4 * fan, w: pw, h: ph };
      const pad = pw * 0.035;
      const screen: Rect = { x: phone.x + pad, y: phone.y + pad, w: pw - pad * 2, h: ph - pad * 2 };
      const camSlot: Rect = { x: screen.x, y: screen.y, w: screen.w, h: (screen.w * 768) / 1080 };
      const gameSlot: Rect = { x: screen.x, y: camSlot.y + camSlot.h, w: screen.w, h: screen.h - camSlot.h };
      const screenRadius = pw * 0.1;

      ctx.clearRect(0, 0, W, H);
      // The poster until the video has a frame (slow connection, autoplay refused).
      const image = vid.readyState >= 2 ? vid : poster.complete && poster.naturalWidth ? poster : null;

      const toScreen = (r: Rect): Rect => ({ x: frame.x + r.x * s, y: frame.y + r.y * s, w: r.w * s, h: r.h * s });
      const piece = (path: (c: CanvasRenderingContext2D) => void, from: Rect, to: Rect, t: number, rot: number, alpha = 1, shadow = 0) => {
        if (alpha <= 0) return;
        const a = toScreen(from);
        // Land a little larger than the slot, so the torn edges end under the
        // phone's bezel and the two pieces overlap at their seam.
        const bleed = 8;
        const dest = { x: to.x - bleed, y: to.y - bleed, w: to.w + bleed * 2, h: to.h + bleed * 2 };
        const r = { x: lerp(a.x, dest.x, t), y: lerp(a.y, dest.y, t), w: lerp(a.w, dest.w, t), h: lerp(a.h, dest.h, t) };
        const kx = r.w / from.w;
        const ky = r.h / from.h;
        ctx.save();
        // As it lands, the piece is trimmed by the phone's rounded screen.
        const dock = prog(t, 0.78, 1);
        if (dock > 0) {
          const g = (1 - dock) * 80;
          roundRect(ctx, { x: screen.x - g, y: screen.y - g, w: screen.w + g * 2, h: screen.h + g * 2 }, screenRadius + g);
          ctx.clip();
        }
        ctx.globalAlpha = alpha;
        ctx.translate(r.x + r.w / 2, r.y + r.h / 2);
        ctx.rotate(rot);
        ctx.translate(-r.w / 2, -r.h / 2);
        ctx.scale(kx, ky);
        ctx.translate(-from.x, -from.y);
        if (shadow) {
          ctx.save();
          ctx.shadowColor = "rgba(60,20,5,.35)";
          ctx.shadowBlur = (mobile ? 18 : 26) * shadow;
          ctx.shadowOffsetY = 18 * shadow;
          path(ctx);
          ctx.fillStyle = "#000";
          ctx.fill();
          ctx.restore();
        }
        path(ctx);
        ctx.clip();
        if (image) ctx.drawImage(image, 0, 0, SRC.w, SRC.h);
        ctx.restore();
      };

      // the other clips open like a hand of cards behind the first one
      if (fan > 0) {
        const { body: shell, m } = phoneBody(pw, ph);
        const cutsImage = cutsVid.readyState >= 2 ? cutsVid : cutsPoster.complete && cutsPoster.naturalWidth ? cutsPoster : null;
        const cellScale = cutsImage === cutsPoster ? cutsPoster.naturalWidth / (CELL.w * 4) : 1;
        // room to each side: up to the text on a computer, past the edges on a phone
        const reach = mobile ? pw * 0.92 : Math.min(pw * 1.42, W * 0.3 - pw * 0.36);
        SIDES.forEach((side, i) => {
          const open = prog(fan, (1 - side.depth) * 0.35, 0.65 + (1 - side.depth) * 0.35);
          if (open <= 0) return;
          const k = calm ? easeOut(open) : easeBack(open);
          const size = lerp(0.8, 1 - 0.24 * side.depth, k);
          const float = calm ? 0 : Math.sin(now / 1500 + i * 1.7) * 5 * open;
          ctx.save();
          ctx.globalAlpha = clamp(open * 3);
          ctx.translate(
            phone.x + pw / 2 + side.at * reach * k + lean.x * 26 * side.depth * open,
            phone.y + ph / 2 + ph * 0.05 * side.depth * k + float + lean.y * 14 * side.depth * open,
          );
          // turned away from the viewer: narrower, its far edge climbing
          ctx.rotate(side.at * 0.13 * k);
          ctx.transform(1 - 0.12 * side.depth * k, side.at * -0.05 * k, 0, 1, 0, 0);
          ctx.scale(size, size);
          ctx.translate(-pw / 2, -ph / 2);
          ctx.drawImage(shell, -m, -m, pw + m * 2, ph + m * 2);
          const sw = pw - pad * 2;
          const sh = ph - pad * 2;
          ctx.save();
          roundRect(ctx, { x: pad, y: pad, w: sw, h: sh }, screenRadius);
          ctx.clip();
          ctx.fillStyle = "#17120f";
          ctx.fillRect(pad, pad, sw, sh);
          if (cutsImage) ctx.drawImage(cutsImage, side.cell * CELL.w * cellScale, 0, CELL.w * cellScale, CELL.h * cellScale, pad, pad, sw, sh);
          // texts hug the outer edge, the part the first clip does not cover
          const outer = side.at < 0;
          ctx.textAlign = outer ? "left" : "right";
          ctx.textBaseline = "middle";
          ctx.lineJoin = "round";
          const edge = outer ? pad + sw * 0.07 : pad + sw * 0.93;
          const tf = sw * (side.band ? 0.068 : 0.09);
          ctx.font = `900 ${tf}px ${fam}`;
          side.title.forEach((line, n) => {
            const y = pad + sh * side.titleY + n * tf * (side.band ? 1.7 : 1.12);
            if (side.band) {
              const bw = ctx.measureText(line).width + tf * 1.2;
              roundRect(ctx, { x: outer ? edge - tf * 0.6 : edge + tf * 0.6 - bw, y: y - tf * 0.9, w: bw, h: tf * 1.8 }, tf * 0.4);
              ctx.fillStyle = side.band;
              ctx.fill();
            } else {
              ctx.lineWidth = tf * 0.2;
              ctx.strokeStyle = "#000";
              ctx.strokeText(line, edge, y);
            }
            ctx.fillStyle = side.ink;
            ctx.fillText(line, edge, y);
          });
          const cf = sw * 0.085;
          ctx.font = `900 ${cf}px ${fam}`;
          ctx.lineWidth = cf * 0.22;
          ctx.strokeStyle = "#000";
          ctx.strokeText(side.caption, edge, pad + sh * side.captionY);
          ctx.fillStyle = "#fff";
          ctx.fillText(side.caption, edge, pad + sh * side.captionY);
          // the clips behind sit in the shade of the first
          ctx.fillStyle = `rgba(12,10,9,${0.1 + 0.14 * side.depth})`;
          ctx.fillRect(pad, pad, sw, sh);
          ctx.restore();
          ctx.restore();
        });
      }

      // phone body behind the pieces
      if (phoneIn > 0) {
        ctx.save();
        ctx.globalAlpha = phoneIn;
        ctx.shadowColor = "rgba(60,20,5,.45)";
        ctx.shadowBlur = 80;
        ctx.shadowOffsetY = 40;
        roundRect(ctx, phone, pw * 0.13);
        ctx.fillStyle = "#0f0f10";
        ctx.fill();
        ctx.restore();
        ctx.save();
        ctx.globalAlpha = phoneIn;
        roundRect(ctx, screen, screenRadius);
        ctx.fillStyle = "#000";
        ctx.fill();
        ctx.restore();
      }

      // remnants fall away once the cuts are done
      const fallL = { x: -fall * W * 0.12, y: fall * fall * H * 0.9 };
      const fallAlpha = 1 - clamp((fall - 0.4) / 0.6);
      if (fallAlpha > 0) {
        for (const [path, dx, dy, rot] of [
          [leftRest, fallL.x - 4 * prog(cutL, 0.9, 1), fallL.y, -0.5 * fall],
          [rightRest, -fallL.x + 4 * prog(cutR, 0.9, 1), fallL.y * 1.1, 0.45 * fall],
        ] as const) {
          ctx.save();
          ctx.globalAlpha = fallAlpha;
          ctx.translate(frame.x + frame.w / 2 + dx, frame.y + frame.h / 2 + dy);
          ctx.rotate(rot);
          ctx.translate(-frame.w / 2, -frame.h / 2);
          ctx.scale(s, s);
          // the webcam leaves a hole in the left piece once it is cut out
          const outline = () => {
            path(ctx);
            if (path === leftRest && cutC > 0.98) camHole(ctx);
          };
          ctx.save();
          ctx.shadowColor = "rgba(60,20,5,.25)";
          ctx.shadowBlur = mobile ? 12 : 20;
          ctx.shadowOffsetY = mobile ? 6 : 14;
          outline();
          ctx.fillStyle = "#000";
          ctx.fill("evenodd");
          ctx.restore();
          outline();
          ctx.clip("evenodd");
          if (image) ctx.drawImage(image, 0, 0, SRC.w, SRC.h);
          ctx.restore();
        }
      }

      // the game strip and the webcam travel into the phone
      const lift = Math.sin(Math.PI * fly) * 0.06;
      piece(strip, GAME, gameSlot, fly, lerp(0, -0.05, Math.sin(Math.PI * fly)), 1, 0.4 + lift * 6);
      if (cutC > 0) piece(cam, CAM, camSlot, fly, lerp(0, 0.08, Math.sin(Math.PI * fly)), 1, 0.6);

      // live chrome on the frame before the cut
      const liveA = 1 - clamp(fall * 3);
      if (liveA > 0) {
        ctx.save();
        ctx.globalAlpha = liveA;
        const k = mobile ? 0.8 : 1;
        ctx.translate(Math.min(frame.x + frame.w, W) - 14 - 128 * k, frame.y + 14);
        ctx.scale(k, k);
        roundRect(ctx, { x: 0, y: 0, w: 128, h: 38 }, 10);
        ctx.fillStyle = "#e5172f";
        ctx.fill();
        ctx.fillStyle = "#fff";
        if (calm || Date.now() % 1000 < 600) {
          ctx.beginPath();
          ctx.arc(21, 19, 5, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.font = `800 17px ${fam}`;
        ctx.textBaseline = "middle";
        ctx.fillText("AO VIVO", 34, 20);
        ctx.restore();
      }

      // cut lines: dashed guide ahead of the scissors, a light seam behind
      const seam = (x: number, from: number, to: number, a: number) => {
        ctx.save();
        ctx.strokeStyle = `rgba(255,255,255,${0.9 * a})`;
        ctx.setLineDash([10, 9]);
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.moveTo(x, from);
        ctx.lineTo(x, to);
        ctx.stroke();
        ctx.restore();
      };
      // the torn opening the scissors leave behind
      const torn = (points: number[], x: number, from: number, to: number) => {
        ctx.save();
        ctx.beginPath();
        points.forEach((o, i) => {
          const y = Math.min(SRC.h, i * 14);
          if (y >= from * SRC.h && y <= to * SRC.h) ctx.lineTo(frame.x + (x + o) * s, frame.y + y * s);
        });
        ctx.strokeStyle = "#fff3ea";
        ctx.lineWidth = mobile ? 3.5 : 5;
        ctx.lineJoin = "round";
        ctx.stroke();
        ctx.restore();
      };
      if (fall <= 0) {
        if (cutL > 0) torn(LEFT, GAME.x, 0, cutL);
        if (cutR > 0) torn(RIGHT, GAME.x + GAME.w, 1 - cutR, 1);
      }
      const guideA = 1 - clamp(fall * 4);
      if (guideA > 0) {
        const lx = frame.x + GAME.x * s;
        const rx = frame.x + (GAME.x + GAME.w) * s;
        seam(lx, frame.y + frame.h * cutL, frame.y + frame.h, guideA);
        seam(rx, frame.y, frame.y + frame.h * (1 - cutR), guideA);
      }

      // the scissors themselves
      const size = mobile ? 70 : 110;
      const snipping = auto < 1 && p < 0.05 ? (now - born) / 90 : p * 160 + 0.6;
      const blades = Math.abs(Math.sin(snipping));
      let sc: { x: number; y: number; a: number } | null = null;
      if (p < 0.2) sc = { x: frame.x + GAME.x * s, y: frame.y + frame.h * cutL, a: Math.PI / 2 };
      else if (p < 0.34) sc = { x: frame.x + (GAME.x + GAME.w) * s, y: frame.y + frame.h * (1 - cutR), a: -Math.PI / 2 };
      else if (p < 0.49) {
        // around the webcam: top edge, then down its right side
        const c = cutC;
        const r = toScreen(CAM);
        sc = c < 0.5
          ? { x: lerp(r.x, r.x + r.w, c * 2), y: r.y + r.h, a: 0 }
          : { x: r.x + r.w, y: lerp(r.y + r.h, r.y, (c - 0.5) * 2), a: -Math.PI / 2 };
      }
      if (sc) {
        const fadeIn = prog(now - born, 150, 500) * (1 - prog(p, 0.46, 0.49));
        ctx.save();
        ctx.globalAlpha = fadeIn;
        scissors(ctx, sc.x, sc.y, size, sc.a, blades);
        ctx.restore();
      }

      // captions and title on the finished clip
      if (done <= 0) doneAt = 0;
      else {
        doneAt ||= now;
        const fs = screen.w * 0.085;
        ctx.save();
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.lineJoin = "round";
        const { words, age } = captionAt(now - doneAt);
        ctx.font = `900 ${fs}px ${fam}`;
        const text = words.join(" ");
        const cx = screen.x + screen.w / 2;
        const cy = gameSlot.y + gameSlot.h * 0.55;
        const pop = calm ? 1 : lerp(0.88, 1, easeBack(clamp(age / 160)));
        ctx.translate(cx, cy);
        ctx.scale(pop, pop);
        ctx.lineWidth = fs * 0.22;
        ctx.strokeStyle = "#000";
        ctx.strokeText(text, 0, 0);
        const before = words.slice(0, -1).join(" ");
        const last = words[words.length - 1];
        const full = ctx.measureText(text).width;
        const bw = before ? ctx.measureText(before + " ").width : 0;
        ctx.textAlign = "left";
        ctx.fillStyle = "#fff";
        if (before) ctx.fillText(before + " ", -full / 2, 0);
        ctx.fillStyle = "#ffd400";
        ctx.fillText(last, -full / 2 + bw, 0);
        ctx.restore();

        const tc = Math.round(clamp(done * 2) * TITLE.join(" ").length);
        ctx.save();
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        const tfs = screen.w * 0.068;
        ctx.font = `900 ${tfs}px ${fam}`;
        ctx.lineWidth = tfs * 0.2;
        ctx.strokeStyle = "#000";
        ctx.lineJoin = "round";
        let left = tc;
        TITLE.forEach((line, i) => {
          const part = line.slice(0, Math.max(0, left));
          left -= line.length + 1;
          const y = screen.y + screen.h * 0.06 + i * tfs * 1.1;
          ctx.strokeText(part, screen.x + screen.w / 2, y);
          ctx.fillStyle = "#fff";
          ctx.fillText(part, screen.x + screen.w / 2, y);
        });
        ctx.restore();
      }

      // DOM text in and out
      if (intro.current && !still) {
        const o = 1 - prog(p, 0.02, 0.09);
        intro.current.style.opacity = String(o);
        intro.current.style.transform = `translateY(${-p * 120}px)`;
        intro.current.style.visibility = o <= 0 ? "hidden" : "visible";
      }
      if (outro.current && !still) {
        const o = easeOut(prog(p, 0.66, 0.8));
        outro.current.style.visibility = o <= 0 ? "hidden" : "visible";
        outro.current.style.opacity = String(o);
        outro.current.style.transform = `translateY(${(1 - o) * 40}px)`;
      }
      // phones: what is happening, in a few words under the live
      if (steps.current && mobile && !still) {
        const step = p < 0.07 ? -1 : p < 0.2 ? 0 : p < 0.34 ? 1 : p < 0.47 ? 2 : -1;
        steps.current.style.top = `${Math.round(y1 + fh1 + 30)}px`;
        if (steps.current.dataset.step !== String(step)) {
          steps.current.dataset.step = String(step);
          Array.from(steps.current.children).forEach((c, i) => c.classList.toggle("is-on", i === step));
        }
      }
    };
    raf = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(raf);
      io.disconnect();
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onPointer);
    };
  }, []);

  return (
    <section ref={wrap} className="lp-hero" aria-label="Kortes corta a live enquanto ela acontece">
      <div className="lp-hero-sticky">
        <canvas ref={canvas} className="lp-hero-canvas" aria-hidden />
        {/* Kept rendered (not display:none): iOS only decodes frames of a video in the layout. */}
        <video ref={video} className="lp-hero-src" poster="/hero/live-poster.jpg" muted loop playsInline autoPlay preload="auto" aria-hidden />
        <video ref={cuts} className="lp-hero-src" muted loop playsInline preload="auto" aria-hidden />
        <div ref={intro} className="lp-hero-intro">
          <p className="lp-eyebrow"><span className="lp-live-dot" /> Twitch, Kick e YouTube</p>
          <h1 className="lp-h1">Corte a live <span>enquanto ela acontece.</span></h1>
          <p className="lp-lead">Cole o link da live. A IA do Kortes acha os momentos virais e entrega o corte vertical pronto, com legenda e título, em minutos.</p>
          <div className="lp-cta-row">
            <a className="lp-btn" href="#baixar">Baixar para Windows</a>
            <a className="lp-btn lp-btn-ghost" href="#como-funciona">Ver como funciona</a>
          </div>
          <p className="lp-trust">IA inclusa · sem créditos · Windows 10 e 11</p>
          <p className="lp-scroll-hint">role para cortar ✂</p>
        </div>
        <div ref={steps} className="lp-hero-steps" aria-hidden>
          {STEPS.map((text) => <span key={text}>{text}</span>)}
        </div>
        <div ref={outro} className="lp-hero-outro">
          <p className="lp-eyebrow">3 minutos depois do momento</p>
          <h2 className="lp-h2">Uma live vira vários cortes. <span>Sozinha.</span></h2>
          <ul className="lp-checks">
            <li>Webcam e jogo enquadrados automaticamente</li>
            <li>Legenda palavra a palavra</li>
            <li>Título que prende nos primeiros segundos</li>
          </ul>
          <a className="lp-btn" href="#baixar">Baixar para Windows</a>
        </div>
      </div>
    </section>
  );
}
