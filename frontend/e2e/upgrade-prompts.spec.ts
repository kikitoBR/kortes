import { expect, test, type Page } from "@playwright/test";

const summary = {
  monetization_enabled: true,
  plan: "pro",
  subscription_status: "active",
  subscription_provider: "stripe",
  usage_count: 12,
  usage_limit: 50,
  remaining: 38,
  can_create_task: true,
  upgrade_required: false,
  reason: null,
  period_end: "2026-11-01T00:00:00Z",
  max_youtube_duration_seconds: 5400,
};
const free = { ...summary, plan: "free", subscription_status: "inactive", subscription_provider: null, usage_count: 0, usage_limit: 0, remaining: 0, can_create_task: false, upgrade_required: true, reason: "Choose a paid plan to process videos." };
const proAtLimit = { ...summary, usage_count: 50, remaining: 0, can_create_task: false, upgrade_required: true, reason: "Plan usage limit reached" };

async function mockApp(page: Page, billing: object) {
  await page.route("**/api/auth/get-session**", (route) => route.fulfill({ json: { session: { id: "session", userId: "user", expiresAt: "2099-01-01T00:00:00Z" }, user: { id: "user", name: "Alex", email: "alex@example.com", emailVerified: true } } }));
  await page.route("**/api/tasks/billing-summary", (route) => route.fulfill({ json: billing }));
  await page.route("**/api/fonts", (route) => route.fulfill({ json: { fonts: [] } }));
  await page.route("**/api/caption-templates", (route) => route.fulfill({ json: { templates: [{ id: "default", name: "Default", description: "Word captions" }] } }));
  await page.route("**/api/preferences", (route) => route.fulfill({ json: { fontFamily: "TikTokSans-Regular", fontSize: 24, fontColor: "#FFFFFF", notifyOnCompletion: true } }));
  await page.route(/\/api\/tasks\/?(\?.*)?$/, (route) => route.fulfill({ json: { tasks: [] } }));
}

test("free users explore first and see plans when they generate", async ({ page }) => {
  await mockApp(page, free);
  await page.goto("/");
  // The authenticated home page is lazy-loaded and compiled on its first visit.
  await expect(
    page.getByRole("main").getByText("Escolha um plano para começar a criar cortes", { exact: true }),
  ).toBeVisible({ timeout: 15_000 });
  await page.screenshot({ path: "test-results/upgrade-home-free.png" });

  await page.getByRole("textbox").first().fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  await page.getByRole("button", { name: "Gerar clipes" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Transforme vídeos longos em clipes prontos para postar")).toBeVisible();
  await expect(dialog.getByRole("radio")).toHaveCount(2);
  await page.waitForTimeout(2200);
  await page.screenshot({ path: "test-results/upgrade-dialog-free.png" });

  await dialog.getByRole("button", { name: "Talvez mais tarde" }).click();
  await expect(dialog).toHaveCount(0);
});

test("Pro users at their limit are offered Scale, not told to pay", async ({ page }) => {
  await mockApp(page, proAtLimit);
  await page.goto("/");
  await expect(page.getByText("Você já cortou todos os 50 vídeos deste período")).toBeVisible();
  await expect(page.getByText(/Escolha um plano/)).toHaveCount(0);
  await page.getByRole("button", { name: "Assinar Scale" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Plano atual")).toBeVisible();
  await expect(dialog.getByRole("button", { name: /Continuar com Scale/ })).toBeVisible();
  await page.waitForTimeout(2200);
  await page.screenshot({ path: "test-results/upgrade-dialog-limit.png" });
});

test("a too-long video opens the Scale prompt instead of a dead-end error", async ({ page }) => {
  await mockApp(page, summary);
  await page.route("**/api/tasks/create", (route) => route.fulfill({
    status: 422,
    json: { detail: { code: "VIDEO_TOO_LONG", message: "This video is 120.0 minutes long.", duration_seconds: 7200, max_duration_seconds: 5400 } },
  }));
  await page.goto("/");
  await page.getByRole("textbox").first().fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  await page.getByRole("button", { name: "Gerar clipes" }).click();
  await expect(page.getByRole("dialog").getByText("Scale suporta este vídeo de 2 h")).toBeVisible();
  await page.waitForTimeout(2200);
  await page.screenshot({ path: "test-results/upgrade-dialog-too-long.png" });
});

test("settings shows Pro users the step up to Scale", async ({ page }) => {
  await mockApp(page, { ...summary, usage_count: 46, remaining: 4 });
  await page.goto("/settings#plan");
  await expect(page.getByText("Obtenha 6× mais vídeos com o plano Scale")).toBeVisible();
  await expect(page.getByRole("button", { name: "Salvar preferências" })).toHaveCount(0);
  await page.locator("#plan").screenshot({ path: "test-results/upgrade-settings-pro.png" });

  await page.getByRole("switch").first().click();
  await expect(page.getByText("Alterações não salvas")).toBeVisible();
  await expect(page.getByRole("button", { name: "Salvar preferências" })).toBeVisible();
});

test("resuming past the limit opens the upgrade dialog", async ({ page }) => {
  await mockApp(page, proAtLimit);
  const task = { id: "one", user_id: "user", source_title: "A conversation worth sharing", source_type: "youtube", status: "cancelled", clips_count: 0, created_at: "2026-09-16T10:00:00Z", updated_at: "2026-09-16T10:00:00Z" };
  await page.route("**/api/tasks/one", (route) => route.fulfill({ json: task }));
  await page.route("**/api/tasks/one/clips", (route) => route.fulfill({ json: { clips: [] } }));
  await page.route("**/api/tasks/one/resume", (route) => route.fulfill({
    status: 402,
    json: { detail: { code: "SUBSCRIPTION_REQUIRED", message: "Plan usage limit reached", billing: proAtLimit } },
  }));
  await page.goto("/tasks/one");
  await page.getByRole("button", { name: "Retomar" }).click();
  await expect(page.getByRole("dialog").getByText("Você usou todos os 50 vídeos no plano Pro")).toBeVisible();
});

test("locked custom fonts open a font-specific prompt", async ({ page }) => {
  await mockApp(page, free);
  await page.goto("/");
  await page.getByRole("button", { name: "Default" }).click();
  await page.getByRole("button", { name: /Use suas próprias fontes/ }).click();
  await expect(page.getByRole("dialog").getByText("Legendas com a fonte da sua marca")).toBeVisible();
  await page.waitForTimeout(2200);
  await page.screenshot({ path: "test-results/upgrade-dialog-fonts.png" });
});

test("sign-up shows the long-video-to-clips animation", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.route("**/api/auth/get-session**", (route) => route.fulfill({ json: null }));
  await page.goto("/sign-up");
  await expect(page.getByText("episodio-podcast-42.mp4", { exact: false })).toBeAttached();
  await page.waitForTimeout(6500);
  await page.screenshot({ path: "test-results/auth-sign-up.png" });
});
