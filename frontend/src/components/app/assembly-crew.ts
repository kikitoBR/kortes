/**
 * The crew of the assembly show ("Bastidores"): who works on each step, what is being said about it, and
 * how the steps are paced on the page. Pure functions; assembly-show.tsx draws from them.
 *
 * The real data arrives in steps (backend src/show.py), some of them within the same instant. `pace` walks
 * through them one at a time, each long enough to be seen, and lets a finished clip be admired for a moment
 * before the next one takes the screen.
 */

export type AgentId = "diretor" | "revisor" | "legendista" | "camera" | "montador";

export const AGENTS: { id: AgentId; name: string; color: string }[] = [
  { id: "diretor", name: "Diretor", color: "#fbbf24" },
  { id: "revisor", name: "Revisor", color: "#38bdf8" },
  { id: "legendista", name: "Legendista", color: "#f472b6" },
  { id: "camera", name: "Câmera", color: "#34d399" },
  { id: "montador", name: "Montador", color: "#fb923c" },
];

export type Box = { x: number; y: number; w: number; h: number };

export interface ShowWord {
  text: string;
  start: number;
  end: number;
}

/** The crop the render makes, in fractions of the frame: x goes from x0 to x1 inside each piece. */
export interface CropFraming {
  w: number;
  h: number;
  y: number;
  pieces: [start: number, end: number, x0: number, x1: number][];
}
export type Framing = CropFraming | { split: Box[] };

// The review reads the moment before it is cut and rendered.
export const STAGES = ["momento", "revisao", "cortes", "trecho", "enquadramento", "render", "pronto"] as const;
export type ShowStage = (typeof STAGES)[number];
export const stageIndex = (stage: ShowStage) => STAGES.indexOf(stage);

export interface ShowReview {
  score: number;
  changes: string[];
  notes?: string;
  start_time?: string | null;
  end_time?: string | null;
}

export interface ShowClip {
  key: string;
  index: number;
  total: number;
  stage: ShowStage;
  start_time?: string | null;
  end_time?: string | null;
  title?: string | null;
  layout?: string | null;
  /** What is said around the start and the end of the moment, on the source's clock. */
  around?: ShowWord[];
  /** How loud each second is (0-1): of the moment, then of the finished cuts. */
  voice?: number[];
  ranges?: [number, number][];
  teaser?: number;
  duration?: number;
  words?: ShowWord[];
  words_per_line?: number;
  caption_look?: { font: string; size: number; color: string; highlight: string; upper: boolean; y: number } | null;
  title_style?: unknown;
  preview?: string;
  preview_size?: [number | null, number | null];
  strip?: string;
  strip_frames?: number;
  regions?: { cam?: Box; game?: Box } | null;
  framing?: Framing | null;
  /** Share of the final video already made (0-1). */
  render?: number;
  review?: ShowReview | null;
  video_url?: string | null;
  filename?: string | null;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
export const clamp01 = (x: number) => Math.min(1, Math.max(0, x));

export const clockLabel = (seconds: number) => {
  const s = Math.max(0, Math.floor(seconds + 0.001));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

export const durationLabel = (seconds: number) => {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  return s % 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${Math.floor(s / 60)} min`;
};

/** Seconds of an "MM:SS" or "H:MM:SS" label. */
export function labelSeconds(label?: string | null): number | null {
  if (!label || !/^\d+(:\d{1,2}){1,2}(\.\d+)?$/.test(label.trim())) return null;
  return label.trim().split(":").reduce((total, part) => total * 60 + Number(part), 0);
}

// ---------- pacing

/** The shortest time each step stays on screen, in seconds. */
export const DWELL: Record<ShowStage, number> = {
  momento: 2.6,
  revisao: 2.4,
  cortes: 3.4,
  trecho: 0.4,
  enquadramento: 1.2,
  render: 0,
  pronto: 4.5,
};

export interface Shown {
  clip: ShowClip;
  /** The step on screen: the clip's own, or an earlier one still being shown. */
  stage: ShowStage;
  /** When this step came on screen (seconds). */
  since: number;
}

/** What the page shows now, given what it showed and the latest state of the render. */
export function pace(shown: Shown | null, incoming: ShowClip, now: number): Shown {
  if (!shown) return { clip: incoming, stage: incoming.stage, since: now };
  const elapsed = now - shown.since;
  if (shown.clip.key !== incoming.key) {
    // Let the finished clip be seen before the next one starts. One that never finished just leaves.
    if (shown.clip.stage === "pronto") {
      if (shown.stage !== "pronto") return { ...shown, stage: "pronto", since: now };
      if (elapsed < DWELL.pronto) return shown;
    }
    return { clip: incoming, stage: incoming.stage === "pronto" ? "pronto" : "momento", since: now };
  }
  const at = stageIndex(shown.stage);
  const target = stageIndex(incoming.stage);
  if (target < at) return { clip: incoming, stage: incoming.stage, since: now };
  // The verdict has just arrived: count its time on screen from here.
  if (shown.stage === "revisao" && incoming.review && !shown.clip.review) return { clip: incoming, stage: "revisao", since: now };
  if (target === at || elapsed < DWELL[shown.stage]) return incoming === shown.clip ? shown : { ...shown, clip: incoming };
  let next = at + 1;
  if (STAGES[next] === "revisao" && target > next && !incoming.review) next++;
  return { clip: incoming, stage: STAGES[next], since: now };
}

// ---------- what each one is doing

export type CrewState = "idle" | "working" | "done";
export interface CrewMember {
  state: CrewState;
  text: string;
}

/** Names of what the layout takes from the source. */
export function pieceNames(clip: ShowClip): string[] {
  if (clip.framing && "split" in clip.framing) return clip.framing.split.map((_, i) => `Pessoa ${i + 1}`);
  if (clip.regions?.cam && clip.regions.game) return ["Webcam", "Jogo"];
  if (clip.layout === "original" || clip.layout === "vertical_blur") return ["Quadro inteiro"];
  return ["Corte 9:16"];
}

const kept = (clip: ShowClip) => (clip.ranges ?? []).slice(clip.teaser ?? 0).reduce((sum, [a, b]) => sum + b - a, 0);

/** Scenes the crop jumps between, counting the first. */
export function sceneCount(framing: CropFraming) {
  return framing.pieces.filter(([, , x], i) => i === 0 || Math.abs(x - framing.pieces[i - 1][3]) > 0.02).length;
}

function framedText(clip: ShowClip): string {
  const names = pieceNames(clip);
  if (names.length > 1) return `${names.join(" e ")} no lugar`;
  if (names[0] === "Quadro inteiro") return "Quadro inteiro";
  const scenes = clip.framing && "pieces" in clip.framing ? sceneCount(clip.framing) : 0;
  return scenes > 1 ? `${scenes} cenas enquadradas` : "Enquadrado no rosto";
}

/** What every agent did or is doing at this step. `share` is the part of the video already made (0-1). */
export function crewStatus(clip: ShowClip, stage: ShowStage, lines: number, share?: number): Record<AgentId, CrewMember> {
  const now = stageIndex(stage);
  const at = (s: ShowStage) => stageIndex(s);
  const step = (from: ShowStage, to: ShowStage, working: string, done: () => string): CrewMember =>
    now < at(from) ? { state: "idle", text: "" } : now <= at(to) ? { state: "working", text: working } : { state: "done", text: done() };
  const review = clip.review;
  const teaser = clip.teaser ? ", com gancho na frente" : "";
  return {
    diretor: step("momento", "momento", "Lendo a fala", () => {
      const seconds = kept(clip) || (labelSeconds(clip.end_time) ?? 0) - (labelSeconds(clip.start_time) ?? 0);
      return seconds > 0 ? `${durationLabel(seconds)} do original${teaser}` : "Momento escolhido";
    }),
    revisor: step("revisao", "revisao", review ? "Dando a nota" : "Lendo antes e depois", () =>
      review ? `Nota ${review.score}/10${review.changes.length ? `, ${plural(review.changes.length, "ajuste", "ajustes")}` : ", aprovado"}` : "Sem revisão",
    ),
    legendista: step("cortes", "trecho", "Colocando as linhas", () =>
      lines ? `${plural(lines, "linha", "linhas")}, ${plural(clip.words?.length ?? 0, "palavra", "palavras")}` : "Sem fala neste corte",
    ),
    camera: step("enquadramento", "enquadramento", "Procurando o melhor quadro", () => framedText(clip)),
    montador: step("render", "render", share === undefined ? "Gerando o vídeo" : `${Math.round(clamp01(share) * 100)}% do vídeo`, () => "Vídeo pronto"),
  };
}

/** The one line that says what is happening now. */
export function headline(clip: ShowClip, stage: ShowStage): { agent: AgentId | null; text: string } {
  const names = pieceNames(clip);
  switch (stage) {
    case "momento":
      return { agent: "diretor", text: "escolhendo onde o corte começa e termina" };
    case "revisao": {
      if (!clip.review) return { agent: "revisor", text: "conferindo se a ideia ficou inteira" };
      const { score, changes } = clip.review;
      return { agent: "revisor", text: changes.length ? `nota ${score}, ${changes[0]}` : `nota ${score}, aprovado sem ajustes` };
    }
    case "cortes":
      return clip.words?.length || !clip.ranges
        ? { agent: "legendista", text: "encaixando cada palavra na voz" }
        : { agent: "legendista", text: "sem fala neste corte, seguindo em frente" };
    case "trecho":
      return { agent: "legendista", text: "legenda no lugar, buscando a imagem do original" };
    case "enquadramento":
      return { agent: "camera", text: names.length > 1 ? `recortando ${names.join(" e ").toLowerCase()}` : "procurando o melhor quadro em cada cena" };
    case "render":
      return { agent: "montador", text: "gerando o vídeo final" };
    default:
      return { agent: null, text: `Corte ${clip.index + 1} pronto` };
  }
}

/** Share of the whole clip done, for the bar on top: the render is the longest part. */
export function clipShare(stage: ShowStage, elapsed: number, render = 0): number {
  const start = { momento: 0, revisao: 0.08, cortes: 0.18, trecho: 0.28, enquadramento: 0.34, render: 0.42, pronto: 1 }[stage];
  const size = { momento: 0.08, revisao: 0.1, cortes: 0.1, trecho: 0.06, enquadramento: 0.08, render: 0.56, pronto: 0 }[stage];
  // Steps of unknown length slow down as they go, and never reach the next one before it starts.
  return start + size * (stage === "render" ? clamp01(render) : 1 - Math.exp(-Math.max(0, elapsed) / 4));
}

// ---------- the crop and the text

/** Left edge of the crop (fraction of the width) at a time of the clip. */
export function cropAt(framing: CropFraming, time: number): number {
  const { pieces } = framing;
  const piece = pieces.find(([a, b]) => time >= a && time < b) ?? pieces[time < (pieces[0]?.[0] ?? 0) ? 0 : pieces.length - 1];
  if (!piece) return 0;
  const [a, b, x0, x1] = piece;
  return x0 + (x1 - x0) * clamp01((time - a) / Math.max(0.001, b - a));
}

export type TextMark = "fora" | "dentro" | "novo";
export type TextToken = { text: string; mark: TextMark; start: number; end: number } | { gap: number };

/** The bounds the clip has at this step: the Diretor's, the Revisor's, then the real cuts. */
export function momentBounds(clip: ShowClip, stage: ShowStage) {
  const picked: [number, number] = [labelSeconds(clip.start_time) ?? 0, labelSeconds(clip.end_time) ?? 0];
  let bounds = picked;
  if (stageIndex(stage) >= stageIndex("revisao") && clip.review) {
    bounds = [labelSeconds(clip.review.start_time) ?? picked[0], labelSeconds(clip.review.end_time) ?? picked[1]];
  }
  const body = (clip.ranges ?? []).slice(clip.teaser ?? 0);
  if (stageIndex(stage) >= stageIndex("cortes") && body.length) {
    bounds = [Math.min(...body.map(([a]) => a)), Math.max(...body.map(([, b]) => b))];
  }
  return { picked, bounds };
}

const BEFORE_WORDS = 14, HEAD_WORDS = 26, TAIL_WORDS = 22, AFTER_WORDS = 11;

/** The page of text the crew reads: a little before the clip, how it opens, how it ends, a little after. */
export function momentText(clip: ShowClip, stage: ShowStage): TextToken[] {
  const words = clip.around ?? [];
  if (!words.length) return [];
  const { picked, bounds } = momentBounds(clip, stage);
  const middle = (word: ShowWord) => (word.start + word.end) / 2;
  const before = words.filter((w) => middle(w) < bounds[0]).slice(-BEFORE_WORDS);
  const inside = words.filter((w) => middle(w) >= bounds[0] && middle(w) <= bounds[1]);
  const after = words.filter((w) => middle(w) > bounds[1]).slice(0, AFTER_WORDS);
  const mark = (w: ShowWord): TextToken => ({
    text: w.text,
    start: w.start,
    end: w.end,
    // Words within a second of the pick are its own: its labels are whole seconds.
    mark: middle(w) < picked[0] - 1 || middle(w) > picked[1] + 1 ? "novo" : "dentro",
  });
  const out = (w: ShowWord): TextToken => ({ text: w.text, start: w.start, end: w.end, mark: "fora" });
  if (inside.length <= HEAD_WORDS + TAIL_WORDS && !hasHole(inside)) return [...before.map(out), ...inside.map(mark), ...after.map(out)];
  const half = (bounds[0] + bounds[1]) / 2;
  const head = inside.filter((w) => middle(w) < half).slice(0, HEAD_WORDS);
  const tail = inside.filter((w) => middle(w) >= half).slice(-TAIL_WORDS);
  const gap = (tail[0]?.start ?? bounds[1]) - (head[head.length - 1]?.end ?? bounds[0]);
  return [...before.map(out), ...head.map(mark), { gap: Math.max(1, gap) }, ...tail.map(mark), ...after.map(out)];
}

/** The page only gets the words near both ends of a long moment. */
const hasHole = (words: ShowWord[]) => words.some((w, i) => i > 0 && w.start - words[i - 1].end > 8);

export type CaptionLine = { start: number; end: number; words: ShowWord[] };

/** Caption lines as the render cuts them: every N words (the template's max_words_per_line). */
export function captionLines(words: ShowWord[], perLine = 4): CaptionLine[] {
  const size = Math.max(1, Math.round(perLine));
  const lines: CaptionLine[] = [];
  for (let i = 0; i < words.length; i += size) {
    const chunk = words.slice(i, i + size);
    lines.push({ start: chunk[0].start, end: chunk[chunk.length - 1].end, words: chunk });
  }
  return lines;
}

/** The queue as the page shows it: the clip being made, the one before and the next ones. */
export function queueWindow<T extends { status: string }>(queue: T[], size = 4): T[] {
  if (queue.length <= size) return queue;
  const current = queue.findIndex((item) => item.status === "montando");
  const waiting = queue.findIndex((item) => item.status === "na fila");
  const at = current >= 0 ? current : waiting >= 0 ? waiting : queue.length;
  const start = Math.min(Math.max(0, at - 1), queue.length - size);
  return queue.slice(start, start + size);
}
