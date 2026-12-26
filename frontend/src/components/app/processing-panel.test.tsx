import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

beforeEach(() => { vi.resetModules(); vi.unstubAllEnvs(); });

async function panel(edition: string, message: string) {
  vi.stubEnv("NEXT_PUBLIC_KORTES_EDITION", edition);
  const { ProcessingPanel } = await import("./clip-wall");
  render(<ProcessingPanel status="processing" progress={31} message={message} readyCount={0} />);
}

describe("ProcessingPanel", () => {
  it("says how long is left and suggests a key when a long video is transcribed on the PC", async () => {
    await panel("desktop", "Gerando a transcrição neste PC... 12%, faltam cerca de 25 min");
    expect(screen.getByText(/faltam cerca de 25 min/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Configurações" }).getAttribute("href")).toBe("/settings");
  });

  it("says nothing extra for a short video", async () => {
    await panel("desktop", "Gerando a transcrição... 12%");
    expect(screen.queryByRole("link", { name: "Configurações" })).toBeNull();
  });
});
