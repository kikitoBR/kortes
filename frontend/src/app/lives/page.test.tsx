import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import type { LiveSchedule } from "@/lib/live-schedules";
import { server } from "@/test/setup";

vi.mock("@/lib/edition", () => ({ isDesktop: true }));

import LivesPage from "./page";

const gaules: LiveSchedule = {
  id: "s1", url: "https://www.twitch.tv/gaules", title: "gaules", platform: "twitch", active: true,
  hours_from: 18, hours_to: 2, state: "live", last_error: null, last_task_id: "t1",
  task_status: "processing", last_started_at: new Date().toISOString(), checked_at: new Date().toISOString(), options: {},
};
const flow: LiveSchedule = {
  ...gaules, id: "s2", url: "https://www.youtube.com/@flowpodcast/live", title: "@flowpodcast", platform: "youtube",
  hours_from: null, hours_to: null, state: "error", last_error: "Seus cortes grátis acabaram.", last_task_id: null, task_status: null,
};

it("lists the channels with what each is doing and schedules a new one", async () => {
  const posted: unknown[] = [];
  let schedules = [gaules, flow];
  server.use(
    http.get("/api/desktop/lives", () => HttpResponse.json({ schedules })),
    http.post("/api/desktop/lives", async ({ request }) => {
      const body = await request.json();
      posted.push(body);
      schedules = [...schedules, { ...flow, id: "s3", title: "xqc", url: "https://kick.com/xqc", state: "waiting", last_error: null, platform: "kick" }];
      return HttpResponse.json(schedules[2]);
    }),
  );
  render(<LivesPage />);

  expect(await screen.findByText("Ao vivo: cortando agora")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Ver cortes" }).getAttribute("href")).toBe("/tasks/t1");
  expect(screen.getByText("Seus cortes grátis acabaram.")).toBeTruthy();

  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Link do canal"), "https://kick.com/xqc");
  await user.click(screen.getByRole("button", { name: /Agendar/ }));
  await waitFor(() => expect(posted).toEqual([{ url: "https://kick.com/xqc", hours_from: null, hours_to: null }]));
  expect(await screen.findByText("xqc")).toBeTruthy();
}, 20_000);
