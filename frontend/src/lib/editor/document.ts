import type { TitleStyle } from "@/lib/title-style";

export interface Segment {
  id: string;
  start: number;
  end: number;
}
export interface CaptionWord {
  id: string;
  start: number;
  end: number;
  text: string;
  highlight: boolean;
}
export interface CaptionStyle {
  enabled: boolean;
  font: string;
  size: number;
  color: string;
  accent: string;
  y: number;
  background: boolean;
  wordsPerLine: number;
  /** The clip's own caption look (backend caption_templates); null or missing = the editor's plain styles. */
  template?: string | null;
}
/** The on-screen title, in the same styles as the clip's. */
export type EditorTitle = TitleStyle & { enabled: boolean; text: string };
/** How a caption template is drawn (backend caption_templates). */
export interface CaptionLook {
  name: string;
  highlight_color: string;
  emphasis_color: string | null;
  stroke_color: string | null;
  stroke_width: number;
  background: boolean;
  word_box: boolean;
  word_box_color: string | null;
  uppercase: boolean;
  shadow: boolean;
  glow: boolean;
  animation: "none" | "karaoke" | "pop" | "fade" | "bounce";
  word_pop: boolean;
  font_color: string;
}
/** How the export draws a font (backend font_registry.font_metrics). */
export interface FontFacts {
  scale: number;
  ascent: number;
  weight: number;
  caps: boolean;
}
/** The clip's camera path: [start, end, centre at start, centre at end], centres as a share of the width. */
export interface Camera {
  pieces: [number, number, number, number][];
  /** Slow zoom-in of a still camera over `duration` seconds. */
  push: number;
  duration: number;
}
/** Where the streamer's webcam sits, as 0-1 fractions of the source frame. */
export interface WebcamBox {
  x: number;
  y: number;
  w: number;
  h: number;
}
export interface SplitBoxes {
  top: WebcamBox;
  bottom: WebcamBox;
}
export interface Framing {
  aspect: "vertical" | "square" | "original";
  fit: "contain" | "cover";
  /** zoom/x/y place the picture; in the gameplay layout they place the game cut. */
  zoom: number;
  x: number;
  y: number;
  /**
   * "gameplay": webcam and game stacked (camPosition says which is on top);
   * "float": the game fills the screen and the webcam floats top-left;
   * "split": two people stacked, each cut from their own box.
   */
  layout?: "single" | "gameplay" | "float" | "split";
  webcam?: WebcamBox | null;
  split?: SplitBoxes | null;
  /** The picture follows whoever is talking (the clip's camera path); `x` counts only with this off. */
  follow?: boolean;
  camPosition?: "top" | "bottom";
  /** A picture fitted whole ("contain") sits on black or on a blurred fill. */
  background?: "black" | "blur";
}
/** Webcam box and game cut that match the generated clip's layout. */
export type GameplayFraming = Pick<Framing, "zoom" | "x" | "y" | "camPosition"> & {
  layout: "gameplay" | "float";
  webcam: WebcamBox;
};
export interface Effects {
  brightness: number;
  contrast: number;
  saturation: number;
  blur: number;
  hue: number;
}
export interface EditDocument {
  version: 1;
  segments: Segment[];
  words: CaptionWord[];
  captions: CaptionStyle;
  title?: EditorTitle;
  framing: Framing;
  effects: Effects;
  volume: number;
  muted: boolean;
}
export interface ExportJob {
  id: string;
  status: "queued" | "rendering" | "completed" | "failed" | "cancelled";
  progress: number;
  error?: string;
  /** Kortes Desktop: the file's name in the cuts' folder. */
  saved?: string;
}
export interface EditorState {
  status: "unprepared" | "preparing" | "ready" | "failed";
  basis: string;
  error?: string;
  duration: number;
  width: number;
  height: number;
  fps: number;
  hasAudio: boolean;
  waveform: number[];
  /** Gameplay framing found when the clip was prepared (gameplay tasks only). */
  gameplay?: GameplayFraming | null;
  /** The clip's own camera path and split screen, when it has them. */
  camera?: Camera | null;
  split?: SplitBoxes | null;
  captionLooks?: Record<string, CaptionLook>;
  fonts?: Record<string, FontFacts>;
  /** Words the "Contorno" title draws in its colour. */
  powerWords?: string[];
  draft: { revision: number; document: EditDocument };
  original: EditDocument;
  jobs: ExportJob[];
}
export const DEFAULT_EFFECTS: Effects = {
  brightness: 100,
  contrast: 100,
  saturation: 100,
  blur: 0,
  hue: 0,
};
export const clamp = (value: number, min: number, max: number) =>
  Math.min(max, Math.max(min, value));
export const editDuration = (doc: EditDocument) =>
  doc.segments.reduce((total, s) => total + s.end - s.start, 0);
export const timecode = (time: number) =>
  `${Math.floor(Math.max(0, time) / 60)}:${(Math.max(0, time) % 60).toFixed(2).padStart(5, "0")}`;
export const uid = () => crypto.randomUUID();
export const isGameplay = (
  frame: Framing,
): frame is Framing & { webcam: WebcamBox } =>
  (frame.layout === "gameplay" || frame.layout === "float") && !!frame.webcam;
/** Floating webcam, as fractions of a 1080x1920 output (same as the clip render). */
export const FLOAT_CAM = { x: 40 / 1080, y: 300 / 1920, w: 480 / 1080, border: 6 / 1080 };
/** Share of the frame height taken by the webcam tile (768 of 1920). */
export const GAMEPLAY_CAM_SHARE = 768 / 1920;
type Rect = { x: number; y: number; width: number; height: number };
type Cut = { x: number; y: number; w: number; h: number };
/** Source rect for the webcam tile: the box cover-fitted to the tile aspect around its centre. */
export function webcamCut(box: WebcamBox, sw: number, sh: number, aspect: number): Cut {
  const bw = box.w * sw,
    bh = box.h * sh;
  const [w, h] = bw / bh > aspect ? [bh * aspect, bh] : [bw, bw / aspect];
  const cx = (box.x + box.w / 2) * sw,
    cy = (box.y + box.h / 2) * sh;
  return {
    x: clamp(cx - w / 2, 0, sw - w),
    y: clamp(cy - h / 2, 0, sh - h),
    w,
    h,
  };
}
/** Source rect for the game tile: a full-height cut, narrowed by zoom and slid by x/y. */
export function gameCut(frame: Framing, sw: number, sh: number, aspect: number): Cut {
  let h = sh / frame.zoom,
    w = h * aspect;
  if (w > sw) [w, h] = [sw, sw / aspect];
  return { x: (sw - w) * frame.x, y: (sh - h) * frame.y, w, h };
}
/**
 * Gameplay tiles for an output of width x height. `tile` is where the cut shows;
 * `rect` is where the whole source frame is drawn (clipped to the tile) so that
 * the cut fills it, which keeps one draw call shape for preview and export.
 */
export function gameplayTiles(
  frame: Framing & { webcam: WebcamBox },
  sw: number,
  sh: number,
  width: number,
  height: number,
) {
  const place = (tile: Rect, cut: Cut) => placeCut(tile, cut, sw, sh);
  if (frame.layout === "float") {
    const camWidth = Math.max(2, Math.round((width * FLOAT_CAM.w) / 2) * 2),
      camHeight = Math.max(2, Math.round((camWidth * 768) / 1080 / 2) * 2);
    return {
      cam: place(
        { x: Math.round(width * FLOAT_CAM.x), y: Math.round(height * FLOAT_CAM.y), width: camWidth, height: camHeight },
        webcamCut(frame.webcam, sw, sh, camWidth / camHeight),
      ),
      game: place({ x: 0, y: 0, width, height }, gameCut(frame, sw, sh, width / height)),
      border: Math.max(2, Math.round(width * FLOAT_CAM.border)),
    };
  }
  const camHeight = Math.round((height * GAMEPLAY_CAM_SHARE) / 2) * 2,
    camOnTop = frame.camPosition !== "bottom";
  return {
    cam: place(
      { x: 0, y: camOnTop ? 0 : height - camHeight, width, height: camHeight },
      webcamCut(frame.webcam, sw, sh, width / camHeight),
    ),
    game: place(
      { x: 0, y: camOnTop ? camHeight : 0, width, height: height - camHeight },
      gameCut(frame, sw, sh, width / (height - camHeight)),
    ),
    border: 0,
  };
}
/** Where the whole source frame is drawn so that `cut` fills `tile`. */
function placeCut(tile: Rect, cut: Cut, sw: number, sh: number) {
  const scale = tile.width / cut.w;
  return {
    tile,
    rect: { x: tile.x - cut.x * scale, y: tile.y - cut.y * scale, width: sw * scale, height: sh * scale },
  };
}
export const isSplit = (frame: Framing): frame is Framing & { split: SplitBoxes } =>
  frame.layout === "split" && !!frame.split;
/** The two people of a split screen, `zoom` closing in on each (backend split_geometry). */
export function splitTiles(frame: Framing & { split: SplitBoxes }, sw: number, sh: number, width: number, height: number) {
  const half = Math.floor(height / 4) * 2;
  const tile = (box: WebcamBox, y: number, tall: number) =>
    placeCut(
      { x: 0, y, width, height: tall },
      webcamCut(resizeWebcam(box, box.w / frame.zoom), sw, sh, width / tall),
      sw,
      sh,
    );
  return { top: tile(frame.split.top, 0, half), bottom: tile(frame.split.bottom, half, height - half) };
}
export const followsCamera = (frame: Framing, camera?: Camera | null): camera is Camera =>
  !!frame.follow && (frame.layout ?? "single") === "single" && frame.fit === "cover" && !!camera?.pieces.length;
/** Where the camera points at one second of the source (share of the width). */
export function cameraCentre(camera: Camera, time: number) {
  const [start, end, from, to] = camera.pieces.find((piece) => time < piece[1]) ?? camera.pieces[camera.pieces.length - 1];
  return from + (to - from) * clamp((time - start) / Math.max(1e-6, end - start), 0, 1);
}
/** The clip's camera path at a source second, zoomed by the user (backend camera_filter). */
export function cameraRect(frame: Framing, camera: Camera, sw: number, sh: number, width: number, height: number, time: number): Rect {
  const scale = Math.max(width / sw, height / sh) * frame.zoom,
    w = Math.min(sw, width / scale),
    h = Math.min(sh, height / scale);
  const x = clamp(cameraCentre(camera, time) * sw - w / 2, 0, sw - w),
    y = (sh - h) * frame.y;
  const push = 1 + camera.push * (camera.duration > 0 ? clamp(time / camera.duration, 0, 1) : 0);
  return {
    x: -x * scale * push + (width - width * push) / 2,
    y: -y * scale * push + (height - height * push) * 0.35,
    width: sw * scale * push,
    height: sh * scale * push,
  };
}
/** `x` that keeps the picture where the camera is now, for when the person takes over. */
export function heldX(frame: Framing, camera: Camera, sw: number, sh: number, width: number, height: number, time: number) {
  const shown = Math.min(sw, width / (Math.max(width / sw, height / sh) * frame.zoom));
  if (sw - shown < 1) return 0.5;
  return clamp((cameraCentre(camera, time) * sw - shown / 2) / (sw - shown), 0, 1);
}
/** Scale the webcam box around its centre, keeping it inside the frame. */
export function resizeWebcam(box: WebcamBox, w: number): WebcamBox {
  const width = clamp(w, 0.04, 1),
    height = clamp((box.h * width) / box.w, 0.02, 1);
  return {
    x: clamp(box.x + box.w / 2 - width / 2, 0, 1 - width),
    y: clamp(box.y + box.h / 2 - height / 2, 0, 1 - height),
    w: width,
    h: height,
  };
}
export function outputSize(doc: EditDocument, width: number, height: number) {
  if (doc.framing.aspect === "vertical" || isGameplay(doc.framing) || isSplit(doc.framing))
    return { width: 1080, height: 1920 };
  if (doc.framing.aspect === "square") return { width: 1080, height: 1080 };
  const scale = Math.min(1, 1920 / Math.max(width, height));
  return {
    width: Math.max(2, Math.floor((width * scale) / 2) * 2),
    height: Math.max(2, Math.floor((height * scale) / 2) * 2),
  };
}
export function frameRect(
  frame: Framing,
  sw: number,
  sh: number,
  width: number,
  height: number,
) {
  const scale =
    (frame.fit === "cover" ? Math.max : Math.min)(width / sw, height / sh) *
    frame.zoom;
  const w = Math.round((sw * scale) / 2) * 2,
    h = Math.round((sh * scale) / 2) * 2;
  return {
    x: (width - w) * frame.x,
    y: (height - h) * frame.y,
    width: w,
    height: h,
  };
}
export function mappedWords(doc: EditDocument): CaptionWord[] {
  const result: CaptionWord[] = [];
  let cursor = 0;
  const orderedWords = [...doc.words].sort((a, b) => a.start - b.start);
  for (const segment of doc.segments) {
    for (const word of orderedWords) {
      const start = Math.max(segment.start, word.start),
        end = Math.min(segment.end, word.end);
      if (end > start && word.text.trim())
        result.push({
          ...word,
          start: cursor + start - segment.start,
          end: cursor + end - segment.start,
        });
    }
    cursor += segment.end - segment.start;
  }
  return result;
}
export function captionGroups(words: CaptionWord[], count: number) {
  const groups: CaptionWord[][] = [];
  let group: CaptionWord[] = [];
  for (const word of words) {
    if (
      group.length &&
      (group.length >= count || word.start - group[group.length - 1].end > 0.6)
    ) {
      groups.push(group);
      group = [];
    }
    group.push(word);
  }
  if (group.length) groups.push(group);
  return groups;
}
/** Words with sane timings (backend captions.clean_caption_words). */
export function cleanWords(words: CaptionWord[]): CaptionWord[] {
  const usable = words
    .map((word) => ({ ...word, text: word.text.trim() }))
    .filter((word) => word.text)
    .sort((a, b) => a.start - b.start);
  usable.forEach((word, i) => {
    if (i) word.start = Math.max(word.start, usable[i - 1].start + 0.01);
    word.end = Math.max(word.end, word.start + 0.05);
    if (i + 1 < usable.length) word.end = Math.min(word.end, Math.max(usable[i + 1].start, word.start + 0.05));
  });
  return usable;
}
/** Caption lines of the clip's own look (backend captions.caption_chunks), with when each one leaves. */
export function captionLines(words: CaptionWord[], maxWords: number, maxChars: number) {
  const lines: { words: CaptionWord[]; start: number; end: number }[] = [];
  let line: CaptionWord[] = [],
    length = 0;
  const close = () => {
    if (line.length) lines.push({ words: line, start: line[0].start, end: line[line.length - 1].end });
    line = [];
    length = 0;
  };
  for (const word of words) {
    const last = line[line.length - 1];
    if (
      last &&
      (line.length >= maxWords || length + 1 + word.text.length > maxChars || word.start - last.end > 0.6 || /[.!?…]$/.test(last.text))
    )
      close();
    length += word.text.length + (line.length ? 1 : 0);
    line.push(word);
  }
  close();
  // A line stays a moment after its last word, but never over the next one.
  lines.forEach((item, i) => {
    const held = item.end + 0.3;
    item.end = Math.max(item.end, i + 1 < lines.length ? Math.min(held, lines[i + 1].start) : held);
  });
  return lines;
}
export function outputTime(
  doc: EditDocument,
  segmentIndex: number,
  sourceTime: number,
) {
  return (
    doc.segments
      .slice(0, segmentIndex)
      .reduce((sum, s) => sum + s.end - s.start, 0) +
    sourceTime -
    doc.segments[segmentIndex].start
  );
}
export function splitSegment(
  doc: EditDocument,
  index: number,
  at: number,
): EditDocument {
  const segment = doc.segments[index];
  if (!segment || at - segment.start < 0.04 || segment.end - at < 0.04)
    return doc;
  const segments = [...doc.segments];
  segments.splice(
    index,
    1,
    { ...segment, end: at },
    { id: uid(), start: at, end: segment.end },
  );
  return { ...doc, segments };
}
/** Correcting a phrase retains existing time anchors; inserted words share only the replaced span. */
export function replaceWords(
  words: CaptionWord[],
  text: string,
  duration: number,
): CaptionWord[] {
  const tokens = text.trim().split(/\s+/).filter(Boolean);
  // LCS anchors preserve unchanged words, including those after an insertion/deletion.
  const rows = words.length + 1,
    cols = tokens.length + 1;
  if (rows * cols > 1_000_000)
    throw new Error("Edite esta transcrição longa uma palavra por vez.");
  const table = Array.from({ length: rows }, () => new Uint16Array(cols));
  for (let i = words.length - 1; i >= 0; i--)
    for (let j = tokens.length - 1; j >= 0; j--)
      table[i][j] =
        words[i].text === tokens[j]
          ? table[i + 1][j + 1] + 1
          : Math.max(table[i + 1][j], table[i][j + 1]);
  const anchors: [number, number][] = [[-1, -1]];
  let i = 0,
    j = 0;
  while (i < words.length && j < tokens.length) {
    if (words[i].text === tokens[j]) {
      anchors.push([i++, j++]);
    } else if (table[i + 1][j] >= table[i][j + 1]) i++;
    else j++;
  }
  anchors.push([words.length, tokens.length]);
  const result: CaptionWord[] = [];
  for (let k = 1; k < anchors.length; k++) {
    const [prevI, prevJ] = anchors[k - 1],
      [nextI, nextJ] = anchors[k];
    const count = nextJ - prevJ - 1;
    const start =
      nextI > prevI + 1 ? words[prevI + 1].start : (words[prevI]?.end ?? 0);
    const end =
      nextI > prevI + 1
        ? words[nextI - 1].end
        : (words[nextI]?.start ?? duration);
    for (let n = 0; n < count; n++) {
      const from = start + (Math.max(0.01, end - start) * n) / count;
      result.push({
        id: uid(),
        text: tokens[prevJ + n + 1].slice(0, 120),
        start: clamp(from, 0, duration - 0.01),
        end: clamp(
          start + (Math.max(0.01, end - start) * (n + 1)) / count,
          from + 0.001,
          duration,
        ),
        highlight: false,
      });
    }
    if (nextI < words.length) result.push({ ...words[nextI] });
  }
  return result;
}
