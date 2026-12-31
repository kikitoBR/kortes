import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ClipTitleButton } from "./clip-extras";

vi.mock("sonner", () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const clip = { id: "c1", filename: "clip_1.mp4", duration: 40, clip_order: 1, hook_title: "Antigo" };

afterEach(() => vi.unstubAllGlobals());

it("sends exactly the typed title and closes", async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ clip: {} }), { status: 200 }));
  vi.stubGlobal("fetch", fetcher);
  const onChanged = vi.fn();
  render(<ClipTitleButton taskId="t1" clip={clip} onChanged={onChanged} />);
  fireEvent.click(screen.getByRole("button", { name: "Editar título" }));
  const input = screen.getByLabelText("Título do corte");
  expect(input).toHaveValue("Antigo");
  fireEvent.change(input, { target: { value: "Ele não esperava!" } });
  fireEvent.click(screen.getByRole("button", { name: "Salvar" }));
  await waitFor(() => expect(onChanged).toHaveBeenCalled());
  expect(fetcher.mock.calls[0][0]).toBe("/api/tasks/t1/clips/c1/title");
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toMatchObject({ title: "Ele não esperava!" });
  await waitFor(() => expect(screen.queryByLabelText("Título do corte")).toBeNull());
});

it("changes the look and the place, starting from the clip's own", async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ clip: {} }), { status: 200 }));
  vi.stubGlobal("fetch", fetcher);
  const styled = { ...clip, title_style: { preset: "faixa", color: "#2563EB", duration: "always" } as const };
  render(<ClipTitleButton taskId="t1" clip={styled} videoStyle={{ preset: "classico", size: "l" }} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Editar título" }));
  expect(screen.getByRole("button", { name: /Faixa escura/ })).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(screen.getByRole("button", { name: /Destaque/ }));
  fireEvent.click(screen.getByRole("button", { name: "Embaixo" }));
  fireEvent.click(screen.getByRole("button", { name: "Salvar" }));
  await waitFor(() => expect(fetcher).toHaveBeenCalled());
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({
    title: "Antigo",
    style: { preset: "destaque", position: "bottom", color: "#2563EB", size: "m", duration: "always" },
  });
});

it("starts from the video's look when the clip has none", () => {
  render(<ClipTitleButton taskId="t1" clip={clip} videoStyle={{ preset: "faixa_cor", position: "middle" }} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Editar título" }));
  expect(screen.getByRole("button", { name: /Faixa colorida/ })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: "Meio" })).toHaveAttribute("aria-pressed", "true");
});

it("keeps the typed title when the server refuses", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "Falhou aqui" }), { status: 400 })));
  render(<ClipTitleButton taskId="t1" clip={clip} onChanged={vi.fn()} />);
  fireEvent.click(screen.getByRole("button", { name: "Editar título" }));
  fireEvent.change(screen.getByLabelText("Título do corte"), { target: { value: "Novo" } });
  fireEvent.click(screen.getByRole("button", { name: "Salvar" }));
  expect(await screen.findByText(/Falhou aqui/)).toBeInTheDocument();
  expect(screen.getByLabelText("Título do corte")).toHaveValue("Novo");
});

it("is not offered on clips joined in the editor", () => {
  render(<ClipTitleButton taskId="t1" clip={{ ...clip, filename: "combined_x.mp4" }} onChanged={vi.fn()} />);
  expect(screen.queryByRole("button")).toBeNull();
});
