import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { server } from "@/test/setup";

import { DesktopSupport } from "./desktop-support";

const thread = {
  id: "t1", category: "team", subject: "Oi, Eva!", status: "answered",
  createdAt: "2026-12-26T19:00:00.000Z", updatedAt: "2026-12-26T19:00:00.000Z",
  messages: [{ id: "m1", author: "admin", body: "Oi, Eva!\n\nO que achou dos cortes?", createdAt: "2026-12-26T19:00:00.000Z" }],
};

beforeEach(() => window.localStorage.clear());

it("shows a card for a new message, which opens the conversation and then stays away", async () => {
  server.use(http.get("/api/desktop/support", () => HttpResponse.json({ threads: [thread] })));
  const first = render(<DesktopSupport />);
  await userEvent.click(await screen.findByRole("button", { name: "Ler e responder" }));
  expect(await screen.findByPlaceholderText("Responder")).toBeTruthy();
  await waitFor(() => expect(window.localStorage.getItem("kortes:support-seen")).toBe(thread.createdAt));
  first.unmount();

  render(<DesktopSupport />);
  await screen.findByRole("button", { name: "Suporte e feedback" });
  expect(screen.queryByText("Mensagem da equipe Kortes")).toBeNull();
});

it("keeps the mark on the button after the card is closed, until a newer message", async () => {
  let threads = [thread];
  server.use(http.get("/api/desktop/support", () => HttpResponse.json({ threads })));
  render(<DesktopSupport />);
  await userEvent.click(await screen.findByRole("button", { name: "Fechar aviso" }));
  expect(screen.queryByText("Mensagem da equipe Kortes")).toBeNull();
  expect(screen.getByRole("button", { name: "Suporte (mensagem nova)" })).toBeTruthy();

  threads = [{ ...thread, messages: [...thread.messages, { ...thread.messages[0], id: "m2", body: "Conseguiu ver?", createdAt: "2026-12-26T20:00:00.000Z" }] }];
  window.dispatchEvent(new Event("focus"));
  expect(await screen.findByText("Conseguiu ver?")).toBeTruthy();
});

it("never shows a message the customer already answered, even without the saved mark", async () => {
  const answered = { ...thread, status: "open", messages: [...thread.messages, { id: "m2", author: "customer", body: "Gostei!", createdAt: "2026-12-26T19:30:00.000Z" }] };
  let asked = 0;
  server.use(http.get("/api/desktop/support", () => { asked += 1; return HttpResponse.json({ threads: [answered] }); }));
  render(<DesktopSupport />);
  await waitFor(() => expect(asked).toBe(1));
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(screen.queryByText("Mensagem da equipe Kortes")).toBeNull();
  expect(screen.getByRole("button", { name: "Suporte e feedback" })).toBeTruthy();
});
