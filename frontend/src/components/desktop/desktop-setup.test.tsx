import { render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { DesktopSetup } from "./desktop-setup";

const setup = {
  account: { signed_in: true, email: "cliente@example.com", plan: "free", clips_left: 15 },
  license: { configured: true },
  assemblyai: { configured: false },
  transcription: "whisper",
  whisper_fallback: true,
  included_transcription: true,
  local_transcription: false,
  ready: true,
};

function show(state: Partial<typeof setup>) {
  const onReadyChange = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ ...setup, ...state }))));
  render(<DesktopSetup onReadyChange={onReadyChange} />);
  return onReadyChange;
}

afterEach(() => vi.unstubAllGlobals());

test("the customer's own key is recommended with its steps, and never required", async () => {
  const onReadyChange = show({});
  expect(await screen.findByPlaceholderText(/Chave da AssemblyAI/)).toBeTruthy();
  expect(screen.getByRole("link", { name: /Abrir API Keys/ })).toBeTruthy();
  expect(screen.getByText("Sem chave? Pode usar assim mesmo.")).toBeTruthy();
  expect(onReadyChange).toHaveBeenLastCalledWith(true);
});

test("a connected key says the video goes on when its credits end", async () => {
  show({ assemblyai: { configured: true } });
  expect(await screen.findByText(/continua com a transcrição do Kortes/)).toBeTruthy();
});
