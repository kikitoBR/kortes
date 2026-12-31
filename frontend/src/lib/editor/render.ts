import {
  cameraRect,
  captionGroups,
  captionLines,
  cleanWords,
  followsCamera,
  frameRect,
  gameplayTiles,
  isGameplay,
  isSplit,
  mappedWords,
  editDuration,
  outputSize,
  splitTiles,
  type CaptionLook,
  type EditDocument,
  type EditorState,
} from "./document";
import { splitTitleLines, titleCenter, titleScale } from "@/lib/title-style";

/** What the server says about how the clip is drawn. */
export type FrameAsset = Pick<EditorState, "camera" | "captionLooks" | "fonts" | "powerWords">;
type Rect = ReturnType<typeof frameRect>;
type Ctx = CanvasRenderingContext2D;

const groupCache = new WeakMap<
  EditDocument,
  ReturnType<typeof captionGroups>
>();
const lineCache = new WeakMap<EditDocument, ReturnType<typeof captionLines>>();
// Letters a display font lacks (accents) come from this one, as in the export.
const FALLBACK_FONT = "Poppins-ExtraBold";
const loaded = new Map<string, Promise<void>>();
function loadFace(name: string) {
  if (!loaded.has(name))
    loaded.set(
      name,
      (async () => {
        const font = new FontFace(
          `Editor-${name}`,
          `url(/api/fonts/${encodeURIComponent(name)})`,
          // The weight asked for is the file's own: the browser neither thickens it nor picks another.
          { weight: "1 1000" },
        );
        await font.load();
        document.fonts.add(font);
      })().catch((error) => {
        loaded.delete(name);
        throw error;
      }),
    );
  return loaded.get(name)!;
}
export async function loadEditorFont(name: string) {
  await Promise.all([loadFace(name), loadFace(FALLBACK_FONT).catch(() => {})]);
}

/** A font at a caption size, measured the way the export measures it. */
function fontAt(asset: FrameAsset, name: string, size: number) {
  const facts = asset.fonts?.[name] ?? { scale: 1, ascent: 0.8, weight: 400, caps: false };
  const em = size * facts.scale;
  return {
    css: `${facts.weight} ${em}px "Editor-${name}", "Editor-${FALLBACK_FONT}", sans-serif`,
    /** From the middle of the line to the letters' baseline. */
    baseline: size * (facts.ascent - 0.5),
    /** The export asks for bold: a lighter font is thickened by this much. */
    thicken: facts.weight < 550 ? em / 64 : 0,
    caps: facts.caps,
  };
}
interface Span {
  text: string;
  color: string;
  /** Outline (or pill) around the letters, in canvas pixels. */
  border: number;
  borderColor: string;
  shadow: number;
}
/** One centred line of text: shadows, then outlines, then letters, like the export. */
function drawSpans(ctx: Ctx, spans: Span[], y: number, thicken: number, blur = 0) {
  const space = ctx.measureText(" ").width,
    widths = spans.map((span) => ctx.measureText(span.text).width);
  const total = widths.reduce((sum, w) => sum + w, 0) + space * (spans.length - 1);
  const spots: number[] = [];
  let x = -total / 2;
  for (const width of widths) {
    spots.push(x);
    x += width + space;
  }
  ctx.lineJoin = "round";
  const outlined = (span: Span, i: number, dx: number, color: string) => {
    ctx.strokeStyle = ctx.fillStyle = color;
    ctx.lineWidth = 2 * span.border + thicken;
    if (ctx.lineWidth) ctx.strokeText(span.text, spots[i] + dx, y + dx);
    ctx.fillText(span.text, spots[i] + dx, y + dx);
  };
  spans.forEach((span, i) => span.shadow && outlined(span, i, span.shadow, "rgba(0,0,0,0.5)"));
  if (blur) ctx.filter = `blur(${blur}px)`;
  spans.forEach((span, i) => span.border && outlined(span, i, 0, span.borderColor));
  ctx.filter = "none";
  spans.forEach((span, i) => {
    ctx.fillStyle = ctx.strokeStyle = span.color;
    if (thicken) {
      ctx.lineWidth = thicken;
      ctx.strokeText(span.text, spots[i], y);
    }
    ctx.fillText(span.text, spots[i], y);
  });
  return total;
}
function textWidth(ctx: Ctx, words: string[]) {
  return words.reduce((sum, word) => sum + ctx.measureText(word).width, 0) + ctx.measureText(" ").width * (words.length - 1);
}

/** The clip's own captions (backend captions.build_assemblyai_ass_subtitles): the word being said lights up. */
function drawClipCaptions(ctx: Ctx, doc: EditDocument, asset: FrameAsset, look: CaptionLook, out: { width: number; height: number }, time: number) {
  const style = doc.captions,
    k = ctx.canvas.width / out.width;
  const px = Math.max(12, Math.round((style.size * out.width) / 1080));
  const font = fontAt(asset, style.font, px),
    upper = look.uppercase || font.caps;
  let lines = lineCache.get(doc);
  if (!lines) {
    const maxChars = Math.max(8, Math.floor(Math.max(200, out.width - 120) / (px * (look.uppercase ? 0.7 : 0.58))));
    lines = captionLines(cleanWords(mappedWords(doc)), style.wordsPerLine, maxChars);
    lineCache.set(doc, lines);
  }
  const line = lines.find((item) => time >= item.start && time < item.end);
  if (!line) return;
  const own = style.accent.toUpperCase() !== look.highlight_color.toUpperCase(),
    strong = own ? style.accent : (look.emphasis_color ?? look.highlight_color),
    pill = own ? style.accent : (look.word_box_color ?? look.highlight_color);
  const outline = look.stroke_color && look.stroke_width ? Math.max(look.stroke_width, Math.round((px * look.stroke_width) / 26)) : 0,
    shadow = look.shadow ? Math.max(2, Math.floor(px / 20)) : 0,
    stroke = look.stroke_color ?? "#000000";
  const tall = Math.floor(px * 1.5),
    top = Math.max(40, Math.floor(out.height * 0.05)),
    bottom = out.height - Math.max(120, Math.floor(out.height * 0.1)) - tall;
  const y = Math.max(top, Math.min(Math.floor(out.height * style.y - Math.floor(tall / 2)), bottom));
  const karaoke = look.animation === "karaoke";
  let active = -1;
  if (karaoke) line.words.forEach((word, i) => { if (word.start <= time) active = i; });
  ctx.save();
  ctx.translate((out.width / 2) * k, y * k);
  ctx.scale(k, k);
  if (karaoke && look.word_pop) {
    const grow = 0.92 + 0.08 * Math.min(1, (time - line.start) / 0.14);
    ctx.scale(grow, grow);
  }
  if (look.animation === "fade") ctx.globalAlpha = Math.max(0, Math.min(1, (time - line.start) / 0.12, (line.end - time) / 0.12));
  ctx.font = font.css;
  ctx.textBaseline = "alphabetic";
  const texts = line.words.map((word) => (upper ? word.text.toUpperCase() : word.text));
  if (look.background && outline) {
    const wide = textWidth(ctx, texts);
    ctx.fillStyle = stroke;
    ctx.fillRect(-wide / 2 - outline, -px / 2 - outline, wide + 2 * outline, px + 2 * outline);
  }
  drawSpans(
    ctx,
    line.words.map((word, i) => {
      const lit = i === active,
        boxed = lit && look.word_box;
      return {
        text: texts[i],
        color: lit ? style.accent : word.highlight ? strong : style.color,
        border: boxed ? Math.max(outline + 2, Math.floor(px / 5)) : look.background ? 0 : outline,
        borderColor: boxed ? pill : stroke,
        shadow: boxed || look.background ? 0 : shadow,
      };
    }),
    font.baseline,
    font.thicken,
    look.glow ? 3.4 * k : 0,
  );
  ctx.restore();
}

/** The clip's title (backend captions.build_hook_title_ass). */
function drawTitle(ctx: Ctx, doc: EditDocument, asset: FrameAsset, look: CaptionLook | undefined, out: { width: number; height: number }, time: number) {
  const title = doc.title;
  if (!title?.enabled || !title.text.trim()) return;
  const duration = editDuration(doc);
  let start = 0.12,
    end = title.duration === "always" ? Math.max(0.62, duration - 0.05) : Math.min(4, Math.max(1.5, duration - 0.25));
  if (duration <= 1.5) [start, end] = [0, Math.max(0.5, duration)];
  if (time < start || time >= end) return;
  const boxed = title.preset === "faixa" || title.preset === "duas_cores" || title.preset === "faixa_cor",
    upper = boxed || !!look?.uppercase;
  const caps = fontAt(asset, doc.captions.font, 1).caps;
  const text = upper || caps ? title.text.toUpperCase() : title.text;
  const scale = titleScale(title),
    usable = out.width - 2 * Math.max(48, Math.floor(out.width * 0.07)),
    charWidth = upper ? 0.6 : 0.54;
  const lines = splitTitleLines(text, Math.max(10, Math.floor(usable / (out.width * 0.068 * scale * charWidth))));
  const longest = Math.max(1, ...lines.map((line) => line.length));
  const px = Math.floor(Math.max(out.width * 0.04, Math.min((usable * 0.92) / (longest * charWidth), out.width * 0.085 * scale))),
    pad = Math.max(8, Math.floor(px / 4)),
    step = boxed ? px * 1.12 + pad * 1.7 : px * 1.14,
    outline = Math.max(3, Math.round(px / (title.preset === "destaque" ? 7 : 11)));
  const layout = doc.framing.layout === "gameplay" ? (doc.framing.camPosition === "bottom" ? "vertical_gameplay_bottom" : "vertical_gameplay") : undefined;
  const block = step * lines.length,
    lowest = 0.05 * out.height + block / 2;
  const centre = Math.min(Math.max(titleCenter(title, layout) * out.height, lowest), Math.max(lowest, 0.95 * out.height - block / 2));
  const font = fontAt(asset, doc.captions.font, px),
    k = ctx.canvas.width / out.width;
  lines.forEach((line, i) => {
    const last = i === lines.length - 1,
      grow = 0.9 + 0.1 * Math.min(1, (time - start) / 0.16);
    ctx.save();
    ctx.globalAlpha = Math.max(0, Math.min(1, (time - start) / (0.16 + i * 0.08), (end - time) / 0.24));
    ctx.translate((out.width / 2) * k, Math.round(centre + step * (i - (lines.length - 1) / 2)) * k);
    ctx.scale(k * grow, k * grow);
    ctx.font = font.css;
    ctx.textBaseline = "alphabetic";
    const words = line.split(" ");
    let color = title.preset === "destaque" ? title.color : boxed ? "#FFFFFF" : (look?.font_color ?? "#FFFFFF");
    if (boxed) {
      let band = title.color;
      if (title.preset === "faixa") band = "rgba(0,0,0,0.78)";
      if (title.preset === "duas_cores" && !last) [band, color] = ["#FFFFFF", "#000000"];
      const wide = textWidth(ctx, words);
      ctx.fillStyle = band;
      ctx.fillRect(-wide / 2 - pad, -px / 2 - pad, wide + 2 * pad, px + 2 * pad);
    }
    const strong = (word: string) => {
      const token = word.toLowerCase().replace(/[^a-z0-9%]+/g, "");
      return title.preset === "classico" && !!token && (/\d/.test(token) || !!asset.powerWords?.includes(token));
    };
    drawSpans(
      ctx,
      words.map((word) => ({
        text: word,
        color: strong(word) ? title.color : color,
        border: boxed ? 0 : outline,
        borderColor: "#000000",
        shadow: boxed ? 0 : Math.max(2, Math.floor(px / 20)),
      })),
      font.baseline,
      font.thicken,
    );
    ctx.restore();
  });
}
function drawTile(ctx: Ctx, { tile, rect }: { tile: Rect; rect: Rect }, draw: (rect: Rect) => void) {
  ctx.save();
  ctx.beginPath();
  ctx.rect(tile.x, tile.y, tile.width, tile.height);
  ctx.clip();
  draw(rect);
  ctx.restore();
}
export function drawEditorFrame(
  ctx: CanvasRenderingContext2D,
  doc: EditDocument,
  asset: FrameAsset,
  sourceWidth: number,
  sourceHeight: number,
  /** `at`: second of the edited video; `source`: second of the clip's own video shown there. */
  time: { at: number; source: number },
  draw: (rect: ReturnType<typeof frameRect>) => void,
) {
  const { width, height } = ctx.canvas,
    fx = doc.effects;
  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = "black";
  ctx.fillRect(0, 0, width, height);
  ctx.save();
  ctx.filter = `brightness(${fx.brightness}%) contrast(${fx.contrast}%) saturate(${fx.saturation}%) blur(${(fx.blur * width) / 1080}px) hue-rotate(${fx.hue}deg)`;
  if (isSplit(doc.framing)) {
    const { top, bottom } = splitTiles(doc.framing, sourceWidth, sourceHeight, width, height);
    for (const part of [top, bottom]) drawTile(ctx, part, draw);
  } else if (isGameplay(doc.framing)) {
    const tiles = gameplayTiles(doc.framing, sourceWidth, sourceHeight, width, height);
    const { cam, game } = tiles;
    // Game first: a floating webcam sits on top of it.
    for (const part of [game, cam]) drawTile(ctx, part, draw);
    if (tiles.border) {
      ctx.save();
      ctx.filter = "none";
      ctx.strokeStyle = "white";
      ctx.lineWidth = tiles.border;
      const b = tiles.border / 2;
      ctx.strokeRect(cam.tile.x - b, cam.tile.y - b, cam.tile.width + 2 * b, cam.tile.height + 2 * b);
      ctx.restore();
    }
  } else if (followsCamera(doc.framing, asset.camera)) {
    draw(cameraRect(doc.framing, asset.camera, sourceWidth, sourceHeight, width, height, time.source));
  } else {
    const rect = frameRect(doc.framing, sourceWidth, sourceHeight, width, height);
    if (doc.framing.fit === "contain" && doc.framing.background === "blur") {
      // The same picture, cropped to fill and blurred, behind the whole one.
      const scale = Math.max(width / sourceWidth, height / sourceHeight);
      ctx.save();
      ctx.filter = `${ctx.filter === "none" ? "" : ctx.filter} blur(${(20 * width) / 1080}px)`.trim();
      draw({
        x: (width - sourceWidth * scale) / 2,
        y: (height - sourceHeight * scale) / 2,
        width: sourceWidth * scale,
        height: sourceHeight * scale,
      });
      ctx.restore();
    }
    draw(rect);
  }
  ctx.restore();
  const out = outputSize(doc, sourceWidth, sourceHeight),
    look = asset.captionLooks?.[doc.captions.template ?? "default"] ?? asset.captionLooks?.default;
  if (doc.captions.enabled) {
    if (doc.captions.template && look) drawClipCaptions(ctx, doc, asset, look, out, time.at);
    else drawPlainCaptions(ctx, doc, asset, time.at);
  }
  drawTitle(ctx, doc, asset, look, out, time.at);
}
/** The editor's own caption styles (backend editor_document.write_ass). */
function drawPlainCaptions(ctx: Ctx, doc: EditDocument, asset: FrameAsset, time: number) {
  const { width, height } = ctx.canvas;
  let groups = groupCache.get(doc);
  if (!groups) {
    groups = captionGroups(mappedWords(doc), doc.captions.wordsPerLine);
    groupCache.set(doc, groups);
  }
  const group = groups.find(
    (group) =>
      time >= group[0].start && time < Math.max(...group.map((w) => w.end)),
  );
  if (!group) return;
  const style = doc.captions,
    size = (style.size * width) / 1080;
  const font = fontAt(asset, style.font, size),
    show = (text: string) => (font.caps ? text.toUpperCase() : text);
  ctx.font = font.css;
  ctx.textBaseline = "alphabetic";
  // Fit each phrase in the safe width, using the same font for preview and browser export.
  const space = ctx.measureText(" ").width;
  const lines: (typeof group)[] = [];
  let line: typeof group = [],
    lineWidth = 0;
  for (const word of group) {
    const wordWidth = ctx.measureText(show(word.text)).width;
    if (line.length && lineWidth + space + wordWidth > width * 0.84) {
      lines.push(line);
      line = [];
      lineWidth = 0;
    }
    line.push(word);
    lineWidth += wordWidth + (line.length > 1 ? space : 0);
  }
  if (line.length) lines.push(line);
  lines.forEach((words, index) => {
    const total =
      words.reduce((sum, w) => sum + ctx.measureText(show(w.text)).width, 0) +
      space * (words.length - 1);
    let x = (width - total) / 2;
    const y = height * style.y + (index - (lines.length - 1) / 2) * size;
    if (style.background) {
      ctx.fillStyle = "#101010";
      ctx.fillRect(
        x - size * 0.1,
        y - size * 0.6,
        total + size * 0.2,
        size * 1.2,
      );
    }
    for (const word of words) {
      ctx.lineWidth = Math.max(1, size * 0.08);
      ctx.lineJoin = "round";
      ctx.strokeStyle = "#101010";
      if (!style.background) ctx.strokeText(show(word.text), x, y + font.baseline);
      ctx.fillStyle = word.highlight ? style.accent : style.color;
      ctx.fillText(show(word.text), x, y + font.baseline);
      x += ctx.measureText(show(word.text)).width + space;
    }
  });
}
