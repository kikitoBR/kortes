import { describe, expect, it } from "vitest";
import {
  DWELL,
  type ShowClip,
  type ShowWord,
  type Shown,
  captionLines,
  clipShare,
  crewStatus,
  cropAt,
  durationLabel,
  headline,
  labelSeconds,
  momentText,
  pace,
  pieceNames,
  queueWindow,
  sceneCount,
} from "./assembly-crew";

const say = (from: number, to: number): ShowWord[] =>
  Array.from({ length: to - from }, (_, i) => ({ text: `p${from + i}`, start: from + i, end: from + i + 0.8 }));

const base: ShowClip = {
  key: "c001",
  index: 0,
  total: 4,
  stage: "momento",
  start_time: "00:50",
  end_time: "02:03",
  title: "Um título",
  layout: "vertical",
};

describe("labels", () => {
  it("reads the times the render sends", () => {
    expect(labelSeconds("00:50")).toBe(50);
    expect(labelSeconds("1:02:03")).toBe(3723);
    expect(labelSeconds("agora")).toBeNull();
    expect(labelSeconds(null)).toBeNull();
  });
  it("writes lengths the way people say them", () => {
    expect([durationLabel(47.4), durationLabel(60), durationLabel(76)]).toEqual(["47 s", "1 min", "1 min 16 s"]);
  });
});

describe("pace", () => {
  const run = (shown: Shown | null, clip: ShowClip, from: number, until: number) => {
    const stages: string[] = [];
    let state = shown;
    for (let now = from; now < until; now += 0.15) {
      state = pace(state, clip, now);
      const label = `${state.clip.key}:${state.stage}`;
      if (stages[stages.length - 1] !== label) stages.push(label);
    }
    return { state: state!, stages };
  };

  it("starts where the render already is when the page opens", () => {
    expect(pace(null, { ...base, stage: "render" }, 10).stage).toBe("render");
  });

  it("walks through the steps that came at the same instant, without jumping", () => {
    const start = pace(null, { ...base, review: { score: 8, changes: [] } }, 0);
    const { stages } = run(start, { ...base, stage: "render", review: { score: 8, changes: [] } }, 0, 20);
    expect(stages).toEqual(["momento", "revisao", "cortes", "trecho", "enquadramento", "render"].map((s) => `c001:${s}`));
  });

  it("skips the review when there was none", () => {
    const { stages } = run(pace(null, base, 0), { ...base, stage: "cortes" }, 0, 8);
    expect(stages).toEqual(["c001:momento", "c001:cortes"]);
  });

  it("gives the verdict its own time on screen", () => {
    const waiting = pace(null, { ...base, stage: "revisao" }, 0);
    const verdict = pace(waiting, { ...base, stage: "revisao", review: { score: 9, changes: [] } }, 12);
    expect(verdict.since).toBe(12);
    expect(pace(verdict, { ...verdict.clip, stage: "cortes" }, 12 + DWELL.revisao / 2).stage).toBe("revisao");
  });

  it("shows the finished clip before the next one takes over", () => {
    const next = { ...base, key: "c002", index: 1 };
    const done = pace(null, { ...base, stage: "pronto" }, 0);
    const { stages } = run(done, next, 0, 8);
    expect(stages).toEqual(["c001:pronto", "c002:momento"]);
    expect(pace(done, next, DWELL.pronto - 0.1).clip.key).toBe("c001");
  });

  it("does not hold the page for a clip that failed", () => {
    const failed = pace(null, { ...base, stage: "render" }, 0);
    expect(pace(failed, { ...base, key: "c002" }, 0.2).clip.key).toBe("c002");
  });
});

describe("headline and crew", () => {
  const cut: ShowClip = {
    ...base,
    review: { score: 8, changes: ["final ajustado"] },
    ranges: [[70, 73], [50, 90], [92, 127]],
    teaser: 1,
    words: say(0, 78),
    framing: { w: 0.32, h: 1, y: 0, pieces: [[0, 5, 0.1, 0.1], [5, 9, 0.5, 0.52], [9, 20, 0.53, 0.53]] },
  };

  it("says one thing at a time", () => {
    expect(headline(cut, "momento")).toEqual({ agent: "diretor", text: "escolhendo onde o corte começa e termina" });
    expect(headline(cut, "revisao").text).toBe("nota 8, final ajustado");
    expect(headline({ ...cut, review: null }, "revisao").text).toContain("conferindo");
    expect(headline({ ...cut, words: [] }, "cortes").text).toContain("sem fala");
    expect(headline(cut, "pronto")).toEqual({ agent: null, text: "Corte 1 pronto" });
  });

  it("keeps each result on the crew's line", () => {
    const crew = crewStatus(cut, "render", 20, 0.42);
    expect(crew.diretor).toEqual({ state: "done", text: "1 min 15 s do original, com gancho na frente" });
    expect(crew.revisor.text).toBe("Nota 8/10, 1 ajuste");
    expect(crew.legendista.text).toBe("20 linhas, 78 palavras");
    expect(crew.camera.text).toBe("2 cenas enquadradas");
    expect(crew.montador).toEqual({ state: "working", text: "42% do vídeo" });
    expect(crewStatus(cut, "momento", 0).montador.state).toBe("idle");
    expect(crewStatus(cut, "render", 20).montador.text).toBe("Gerando o vídeo");
  });

  it("names what the layout takes from the film", () => {
    const box = { x: 0, y: 0, w: 0.5, h: 0.5 };
    expect(pieceNames({ ...base, layout: "vertical_gameplay", regions: { cam: box, game: box } })).toEqual(["Webcam", "Jogo"]);
    expect(pieceNames({ ...base, framing: { split: [box, box] } })).toEqual(["Pessoa 1", "Pessoa 2"]);
    expect(pieceNames({ ...base, layout: "vertical_blur" })).toEqual(["Quadro inteiro"]);
  });

  it("only moves forward through the steps, the render by its real share", () => {
    expect(clipShare("revisao", 600)).toBeLessThan(clipShare("cortes", 0) + 1e-9);
    expect(clipShare("enquadramento", 600)).toBeLessThan(clipShare("render", 0, 0) + 1e-9);
    expect(clipShare("render", 0, 0.5)).toBeCloseTo(0.7);
    expect(clipShare("pronto", 0)).toBe(1);
  });
});

describe("the crop", () => {
  const framing = { w: 0.3, h: 1, y: 0, pieces: [[0, 4, 0.1, 0.3], [4, 8, 0.6, 0.6]] as [number, number, number, number][] };
  it("follows the face and jumps on the scene cut", () => {
    expect(cropAt(framing, 2)).toBeCloseTo(0.2);
    expect(cropAt(framing, 4)).toBeCloseTo(0.6);
    expect(cropAt(framing, 99)).toBeCloseTo(0.6);
    expect(cropAt({ ...framing, pieces: [] }, 1)).toBe(0);
    expect(sceneCount(framing)).toBe(2);
  });
});

describe("momentText", () => {
  const around = [...say(30, 64), ...say(110, 145)];
  const marks = (clip: ShowClip, stage: Parameters<typeof momentText>[1]) => momentText(clip, stage).map((t) => ("gap" in t ? "gap" : t.mark));

  it("shows how the moment opens and ends, with the hole between them", () => {
    const tokens = momentText({ ...base, around }, "momento");
    expect(tokens.filter((t) => "gap" in t)).toHaveLength(1);
    expect(marks({ ...base, around }, "momento")).not.toContain("novo");
    expect(tokens[14]).toMatchObject({ text: "p50", mark: "dentro" });
  });

  it("marks what the review added, on both ends", () => {
    const clip = { ...base, around, review: { score: 8, changes: ["x"], start_time: "00:45", end_time: "02:10" } };
    expect(marks(clip, "momento")).not.toContain("novo");
    const added = momentText(clip, "revisao").flatMap((t) => ("gap" in t || t.mark !== "novo" ? [] : [t.text]));
    expect(added[0]).toBe("p45");
    expect(added[added.length - 1]).toBe("p129");
  });

  it("writes a short moment in full and copes with no text at all", () => {
    const short = { ...base, start_time: "00:50", end_time: "01:10", around: say(30, 90) };
    expect(marks(short, "momento")).not.toContain("gap");
    expect(momentText(base, "momento")).toEqual([]);
  });
});

describe("captionLines", () => {
  const words = ["bem", "tá", "agora", "a", "gente", "vem", "aqui"].map((text, i) => ({ text, start: i, end: i + 0.6 }));
  it("cuts every N words, like the render's caption chunks", () => {
    const lines = captionLines(words, 4);
    expect(lines.map((l) => l.words.map((w) => w.text).join(" "))).toEqual(["bem tá agora a", "gente vem aqui"]);
    expect(lines[1]).toMatchObject({ start: 4, end: 6.6 });
  });
  it("never makes empty or zero-size lines", () => {
    expect(captionLines([], 4)).toEqual([]);
    expect(captionLines(words, 0)).toHaveLength(words.length);
  });
});

describe("queueWindow", () => {
  const queue = (at: number, n = 10) => Array.from({ length: n }, (_, i) => ({ n: i + 1, status: i < at ? "pronto" : i === at ? "montando" : "na fila" }));
  it("follows the clip being made", () => {
    expect(queueWindow(queue(0)).map((q) => q.n)).toEqual([1, 2, 3, 4]);
    expect(queueWindow(queue(5)).map((q) => q.n)).toEqual([5, 6, 7, 8]);
    expect(queueWindow(queue(9)).map((q) => q.n)).toEqual([7, 8, 9, 10]);
    expect(queueWindow(queue(1, 3))).toHaveLength(3);
  });
});
