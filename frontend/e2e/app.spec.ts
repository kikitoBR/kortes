import fs from "fs";
import path from "path";

import { expect, test } from "@playwright/test";

const seed = JSON.parse(
  fs.readFileSync(path.join(process.cwd(), "e2e", ".seed.json"), "utf8"),
);

async function signIn(page: import("@playwright/test").Page, email: string, password: string) {
  await page.goto("/sign-in");
  await page.getByPlaceholder("E-mail").fill(email);
  await page.getByPlaceholder("Senha").fill(password);
  await page.getByRole("button", { name: "Entrar", exact: true }).click();
  await page.waitForURL("**/");
}

test("regular user can browse seeded tasks and save preferences", async ({ page }) => {
  // This flow compiles several routes (list, task, settings, admin) on its first
  // visit to the dev server; together they can take over a minute in CI.
  test.setTimeout(120_000);
  await signIn(page, seed.regular.email, seed.regular.password);

  await page.goto("/list");
  // The list loads through an API route that also compiles on its first request.
  await expect(page.getByText(seed.completedSourceTitle)).toBeVisible({ timeout: 15_000 });

  await page.goto(`/tasks/${seed.completedTaskId}`);
  await page.getByRole("button", { name: "Pré-visualizar Clipe 1", exact: true }).click();
  const preview = page.getByRole("dialog");
  await expect(preview.getByText("This is a seeded clip", { exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(preview).not.toBeVisible();

  await page.goto("/settings");
  await page.getByRole("switch", { name: /e-mails de conclusão/i }).click();
  await page.getByRole("button", { name: /salvar preferências/i }).click();
  // The save round-trips through a freshly compiled API route in CI.
  await expect(page.getByText(/preferências salvas/i)).toBeVisible({ timeout: 15_000 });

  await page.goto("/admin");
  await expect(page.getByText(/não possui privilégios de administrador/i)).toBeVisible();
});

test("admin user can access the admin dashboard", async ({ page }) => {
  await signIn(page, seed.admin.email, seed.admin.password);

  await page.goto("/admin");
  await expect(page.getByRole("heading", { name: "Painel Administrativo", exact: true })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: /tarefas em processamento/i }),
  ).toBeVisible();
});

test("social publishing explains missing configuration without breaking task pages", async ({ page }) => {
  test.setTimeout(60_000);
  await signIn(page, seed.regular.email, seed.regular.password);

  // With no provider configured, clips offer no Publish action at all.
  await page.goto(`/tasks/${seed.completedTaskId}`);
  await page.getByRole("button", { name: "Pré-visualizar Clipe 1", exact: true }).click();
  const preview = page.getByRole("dialog");
  await expect(preview.getByText("This is a seeded clip", { exact: true })).toBeVisible();
  await expect(preview.getByRole("button", { name: "Publicar", exact: true })).toHaveCount(0);
  await page.keyboard.press("Escape");

  await page.goto("/settings/social");
  await expect(page.getByRole("heading", { name: "Contas sociais", exact: true })).toBeVisible();
  await expect(page.getByText("Não configurado neste servidor.", { exact: true })).toHaveCount(3);
  await expect(page.getByText("Nenhuma conta conectada ainda.", { exact: true })).toBeVisible();
  await expect(page.getByText("Falha ao carregar contas sociais")).toHaveCount(0);
  await page.screenshot({ path: "test-results/social-accounts-unconfigured.png", fullPage: true });
});
