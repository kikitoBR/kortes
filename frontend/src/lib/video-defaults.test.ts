import { describe, expect, it } from "vitest";

import { FRAMINGS, normalizeVideoDefaults } from "./video-defaults";

describe("video formats", () => {
  it("offers one format that follows whoever is talking", () => {
    expect(FRAMINGS[0]).toEqual({ id: "vertical", label: "Auto 9:16", hint: "Acompanha quem estiver falando" });
    expect(FRAMINGS.map((framing) => framing.label)).not.toContain("Seguir orador");
  });

  it("turns a saved \"Seguir orador\" default into Auto 9:16", () => {
    expect(normalizeVideoDefaults({ outputFormat: "vertical_pan", clipCount: 10 })).toMatchObject({
      outputFormat: "vertical",
      clipCount: 10,
    });
  });
});
