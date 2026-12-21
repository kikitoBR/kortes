import { beforeEach, describe, expect, it } from "vitest";

import { hoursLabel, newlyStartedLives, type LiveSchedule } from "@/lib/live-schedules";

const NOW = Date.parse("2026-12-20T21:00:00Z");

function schedule(extra: Partial<LiveSchedule>): LiveSchedule {
  return {
    id: "s1", url: "https://www.twitch.tv/canal", title: "canal", platform: "twitch", active: true,
    hours_from: null, hours_to: null, state: "live", last_error: null, last_task_id: "t1",
    task_status: "processing", last_started_at: "2026-12-20T20:58:00Z", checked_at: null, options: {},
    ...extra,
  };
}

describe("live schedules", () => {
  beforeEach(() => window.localStorage.clear());

  it("announces a live that just started, once", () => {
    expect(newlyStartedLives([schedule({})], NOW).map((item) => item.id)).toEqual(["s1"]);
    expect(newlyStartedLives([schedule({})], NOW)).toEqual([]);
  });

  it("does not announce old or finished lives", () => {
    expect(newlyStartedLives([schedule({ last_started_at: "2026-12-20T19:00:00Z" })], NOW)).toEqual([]);
    expect(newlyStartedLives([schedule({ task_status: "completed" })], NOW)).toEqual([]);
  });

  it("labels the watch hours", () => {
    expect(hoursLabel(null, null)).toBe("o dia todo");
    expect(hoursLabel(18, 2)).toBe("das 18h às 2h");
  });
});
