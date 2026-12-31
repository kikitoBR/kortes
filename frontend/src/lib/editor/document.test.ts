import { describe, expect, it } from "vitest";
import {
  cameraRect,
  captionGroups,
  captionLines,
  editDuration,
  followsCamera,
  frameRect,
  heldX,
  mappedWords,
  outputSize,
  replaceWords,
  splitSegment,
  splitTiles,
  type Camera,
} from "./document";
import { draft } from "./document.test-fixture";

describe("non-destructive edits", () => {
  it("splits without changing duration or original state", () => {
    const next = splitSegment(draft, 0, 1.1);
    expect(next.segments).toHaveLength(2);
    expect(editDuration(next)).toBeCloseTo(3);
    expect(draft.segments).toHaveLength(1);
    expect(splitSegment(draft, 0, 0.01)).toBe(draft);
  });
  it("maps captions through reordered and duplicated cuts", () => {
    const doc = {
      ...draft,
      segments: [
        { id: "a", start: 1, end: 2 },
        { id: "b", start: 0, end: 1 },
      ],
    };
    const words = mappedWords(doc);
    expect(words.map((w) => [w.text, w.start, w.end])).toEqual([
      ["world", 0, 0.5],
      ["Hello", 1, 1.5],
    ]);
    expect(words[0].highlight).toBe(true);
    expect(captionGroups(words, 1)).toHaveLength(2);
  });
  it("retains downstream word timings after a phrase correction", () => {
    const next = replaceWords(draft.words, "Hello beautiful world today", 3);
    expect(next.find((w) => w.text === "world")).toEqual(draft.words[1]);
    expect(next.find((w) => w.text === "today")).toEqual(draft.words[2]);
    expect(next.every((w) => w.end > w.start && w.end <= 3)).toBe(true);
    expect(replaceWords(draft.words, "Hello earth today", 3)[1]).toMatchObject({
      text: "earth",
      start: 1,
      end: 1.5,
    });
  });
  it("positions crop anchors and preserves original dimensions", () => {
    expect(
      frameRect({ ...draft.framing, x: 0 }, 1920, 1080, 1080, 1920).x,
    ).toBeCloseTo(0);
    const right = frameRect({ ...draft.framing, x: 1 }, 1920, 1080, 1080, 1920);
    expect(right.x + right.width).toBe(1080);
    expect(
      outputSize(
        { ...draft, framing: { ...draft.framing, aspect: "original" } },
        1280,
        720,
      ),
    ).toEqual({ width: 1280, height: 720 });
  });
});

describe("the ready clip's look", () => {
  const camera: Camera = { pieces: [[0, 1, 0.2, 0.2], [1, 3, 0.8, 0.8]], push: 0, duration: 3 };
  const framing = { ...draft.framing, aspect: "vertical" as const, follow: true };
  /** The share of the source in the middle of the phone. */
  const centre = (rect: { x: number; width: number }) => (540 - rect.x) / rect.width;

  it("follows the speaker, closer when zoomed, and stops when the person takes over", () => {
    expect(followsCamera(framing, camera)).toBe(true);
    expect(followsCamera({ ...framing, follow: false }, camera)).toBe(false);
    expect(followsCamera(framing, null)).toBe(false);
    for (const zoom of [1, 2]) {
      const at = (time: number) => cameraRect({ ...framing, zoom }, camera, 1920, 1080, 1080, 1920, time);
      expect(centre(at(0.5))).toBeCloseTo(0.2);
      expect(centre(at(2))).toBeCloseTo(0.8);
      expect(centre(at(9))).toBeCloseTo(0.8);
      const held = { ...framing, zoom, follow: false, x: heldX({ ...framing, zoom }, camera, 1920, 1080, 1080, 1920, 2) };
      expect(centre(frameRect(held, 1920, 1080, 1080, 1920))).toBeCloseTo(0.8);
    }
  });
  it("stacks the two people of a split screen", () => {
    const split = { top: { x: 0, y: 0, w: 0.4, h: 1 }, bottom: { x: 0.6, y: 0, w: 0.4, h: 1 } };
    const tiles = splitTiles({ ...framing, layout: "split", split }, 1920, 1080, 1080, 1920);
    expect([tiles.top.tile.y, tiles.bottom.tile.y, tiles.bottom.tile.height]).toEqual([0, 960, 960]);
    expect(centre(tiles.top.rect)).toBeCloseTo(0.2);
    expect(centre(tiles.bottom.rect)).toBeCloseTo(0.8);
  });
  it("breaks caption lines at pauses, sentence ends and the width", () => {
    const words = [["Olha", 0, 0.3], ["só.", 0.3, 0.6], ["Vai", 0.7, 1], ["cair", 1, 1.3], ["agora", 2.5, 3]].map(
      ([text, start, end], i) => ({ id: `${i}`, text: text as string, start: start as number, end: end as number, highlight: false }),
    );
    const lines = captionLines(words, 4, 20);
    expect(lines.map((line) => line.words.map((word) => word.text).join(" "))).toEqual(["Olha só.", "Vai cair", "agora"]);
    expect(lines.map((line) => line.end)).toEqual([0.7, 1.6, 3.3]);
    expect(captionLines(words.slice(2, 4), 4, 5)).toHaveLength(2);
  });
});
