import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { ClipFocus } from "@/components/app/clip-wall";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";

vi.mock("@/components/dynamic-video-player", () => ({ default: () => null }));

const clip = {
  id: "c1", filename: "clip.mp4", start_time: "00:10", end_time: "00:40", duration: 30, text: "Olá", relevance_score: 1,
  clip_order: 1, video_url: "/c1", virality_score: 0, hook_score: 0, engagement_score: 0, value_score: 0,
  shareability_score: 0, hook_type: null, hook_title: "Que susto",
};

it("changes clips with the arrows, but not from a window opened over the clip", () => {
  const onNavigate = vi.fn();
  render(
    <ClipFocus
      clip={clip} taskId="t1" index={0} total={3} busy={false} editable onNavigate={onNavigate} onClose={vi.fn()}
      onDownload={vi.fn()} hookTypeLabel={() => ""}
      actions={
        <Dialog open>
          <DialogContent aria-describedby={undefined}>
            <DialogTitle>Título do clipe 1</DialogTitle>
            <button>Embaixo</button>
          </DialogContent>
        </Dialog>
      }
    />,
  );
  fireEvent.keyDown(screen.getByText("Embaixo"), { key: "ArrowRight" });
  expect(onNavigate).not.toHaveBeenCalled();
  fireEvent.keyDown(screen.getByText("Que susto"), { key: "ArrowRight" });
  expect(onNavigate).toHaveBeenCalledWith(1);
});
