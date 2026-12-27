import { describe, expect, it } from "vitest";
import { coverCut, layoutPieces, shownDuration, stageLayout } from "./assembly-canvas";
import type { ShowClip } from "./assembly-crew";

const base: ShowClip = { key: "c", index: 0, total: 1, stage: "render", start_time: "00:10", end_time: "00:40", layout: "vertical" };
const wide = 16 / 9;

describe("stageLayout", () => {
  it.each([320, 480, 700, 1100])("keeps film and phone inside the page at %i px", (width) => {
    for (const aspect of [wide, 9 / 16, 1]) {
      const { source, phone, height } = stageLayout(width, aspect);
      for (const box of [source, phone]) {
        expect(box.x).toBeGreaterThanOrEqual(-0.01);
        expect(box.x + box.w).toBeLessThanOrEqual(width + 0.01);
        expect(box.y + box.h).toBeLessThanOrEqual(height + 0.01);
      }
      expect(source.w / source.h).toBeCloseTo(aspect);
    }
  });
});

describe("layoutPieces", () => {
  const cam = { x: 0, y: 0.6, w: 0.3, h: 0.4 }, game = { x: 0.2, y: 0, w: 0.6, h: 1 };
  it("waits until the crop is known, then shows the very crop of the render", () => {
    expect(layoutPieces({ ...base, stage: "enquadramento" }, wide, 0, "enquadramento")).toBeNull();
    const framing = { w: 0.316, h: 1, y: 0, pieces: [[0, 9, 0.4, 0.4]] as [number, number, number, number][] };
    expect(layoutPieces({ ...base, framing }, wide, 3, "render")![0].cut).toEqual({ x: 0.4, y: 0, w: 0.316, h: 1 });
  });
  it("falls back to the middle when the render does not say", () => {
    const [piece] = layoutPieces({ ...base, framing: null }, wide, 0, "render")!;
    expect(layoutPieces(base, wide, 0, "render")).toEqual([piece]);
    expect(piece.cut.x + piece.cut.w / 2).toBeCloseTo(0.5);
  });
  it("puts the webcam where the layout does", () => {
    const top = layoutPieces({ ...base, layout: "vertical_gameplay", regions: { cam, game } }, wide, 0, "render")!;
    const bottom = layoutPieces({ ...base, layout: "vertical_gameplay_bottom", regions: { cam, game } }, wide, 0, "render")!;
    expect(top[0].tile.y).toBe(0);
    expect(bottom[0].tile.y).toBeCloseTo(0.6);
    expect(layoutPieces({ ...base, layout: "vertical_cam_float", regions: { cam, game } }, wide, 0, "render")![1].border).toBe(true);
  });
});

describe("coverCut", () => {
  it("never leaves the frame", () => {
    const cut = coverCut({ x: 0.9, y: 0.8, w: 0.1, h: 0.2 }, wide, 9 / 16);
    expect(cut.x + cut.w).toBeLessThanOrEqual(1.0001);
    expect((cut.w * wide) / cut.h).toBeCloseTo(9 / 16);
  });
});

it("uses the pick's length until the real cuts arrive", () => {
  expect(shownDuration({ ...base, duration: 34 }, "momento")).toBe(30);
  expect(shownDuration({ ...base, duration: 34, ranges: [[10, 44]] }, "cortes")).toBe(34);
});
