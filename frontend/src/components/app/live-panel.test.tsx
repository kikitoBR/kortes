import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { ProcessingPanel } from "./clip-wall";

it("shows a chat explosion on its own line, out of the live's headline", () => {
  render(
    <ProcessingPanel live status="processing" progress={50} readyCount={1}
      message="Ao vivo · gravando há 42 min · 1 corte · 🔥 chat explodiu aos 42:10 (muita risada), analisando" />,
  );
  expect(screen.getByText("Ao vivo · gravando há 42 min · 1 corte")).toBeTruthy();
  expect(screen.getByText("🔥 Chat explodiu aos 42:10 (muita risada), analisando")).toBeTruthy();
});
