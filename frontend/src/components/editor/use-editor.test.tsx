import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useEditor } from "./use-editor";
import { draft } from "@/lib/editor/document.test-fixture";

afterEach(() => vi.unstubAllGlobals());
it("serializes overlapping saves and drains newer changes without losing a revision", async () => {
  const storage = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  });
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  const requests: { revision: number; document: typeof draft }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init: RequestInit) => {
      if (init.method === "GET")
        return new Response(
          JSON.stringify({
            status: "ready",
            basis: "clip.mp4",
            draft: { revision: 0, document: draft },
            original: draft,
          }),
        );
      const body = JSON.parse(init.body as string);
      requests.push(body);
      if (requests.length === 1) await gate;
      return new Response(JSON.stringify({ revision: body.revision + 1 }));
    }),
  );
  const { result } = renderHook(() => useEditor("/test/editor"));
  await waitFor(() => expect(result.current.document).not.toBeNull());
  act(() => result.current.update((d) => ({ ...d, volume: 0.5 })));
  let first!: Promise<void>, second!: Promise<void>, third!: Promise<void>;
  act(() => {
    first = result.current.save();
  });
  act(() => result.current.update((d) => ({ ...d, volume: 0.25 })));
  act(() => {
    second = result.current.save();
    third = result.current.save();
  });
  await act(async () => {
    release();
    await Promise.all([first, second, third]);
  });
  expect(requests.map((r) => r.revision)).toEqual([0, 1]);
  expect(requests.map((r) => r.document.volume)).toEqual([0.5, 0.25]);
  expect(result.current.status).toBe("Todas as alterações salvas");
  expect(result.current.document?.volume).toBe(0.25);
});

it("makes room when the storage is full, keeping other clips' unsaved edits", async () => {
  const saved = JSON.stringify(draft);
  const other = (volume: number) => JSON.stringify({ saved, history: { past: [], present: { ...draft, volume }, future: [] } });
  window.localStorage.clear();
  window.localStorage.setItem("supoclip-editor:saved", other(draft.volume));
  window.localStorage.setItem("supoclip-editor:unsaved", other(0.123));
  window.localStorage.setItem("kortes:support-seen", "2026");
  const write = Storage.prototype.setItem;
  const full = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
    if (this.getItem("supoclip-editor:saved") !== null) throw new DOMException("full", "QuotaExceededError");
    write.call(this, key, value);
  });
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
    status: "ready", basis: "clip.mp4", draft: { revision: 0, document: draft }, original: draft,
  }))));
  const { result } = renderHook(() => useEditor("/test/editor"));
  await waitFor(() => expect(result.current.document).not.toBeNull());
  act(() => result.current.update((d) => ({ ...d, volume: 0.5 })));
  full.mockRestore();
  expect(result.current.storageError).toBe(false);
  expect(Object.keys(window.localStorage).sort()).toEqual([
    "kortes:support-seen", "supoclip-editor:/test/editor", "supoclip-editor:unsaved",
  ]);
});
