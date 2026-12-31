import { describe, expect, it } from "vitest";
import { clipFileName } from "./clip-actions";

describe("clipFileName", () => {
  it("names the file after the cut's place and title", () => {
    expect(clipFileName({ clip_order: 3, hook_title: 'Que susto: "sério"?' }, " (editado)")).toBe("03 - Que susto sério (editado).mp4");
    expect(clipFileName({ clip_order: 12, hook_title: null })).toBe("12 - Corte 12.mp4");
  });
});
