"use server";

import { cookies } from "next/headers";
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { validEmail } from "@/lib/accounts";
import { isValidSession, SESSION_COOKIE } from "@/lib/auth";
import { db } from "@/lib/db";
import { addKey, checkKey, isProvider, openKey, PROVIDER_LABELS, type SpeechKey } from "@/lib/speech";

async function requireAdmin() {
  const store = await cookies();
  if (!(await isValidSession(store.get(SESSION_COOKIE)?.value))) redirect("/painel/entrar");
}

const text = (form: FormData, name: string) => String(form.get(name) ?? "").trim();
const isId = (id: string) => /^[0-9a-f-]{36}$/i.test(id);
/** A number typed with comma or dot, inside its range; null when empty or not a number. */
const amount = (form: FormData, name: string, max: number) => {
  const raw = text(form, name).replace(",", ".");
  const value = Number(raw);
  return raw && Number.isFinite(value) ? Math.min(max, Math.max(0, value)) : null;
};
const done = (kind: "aviso" | "erro", message: string): never => {
  revalidatePath("/painel/apis");
  redirect(`/painel/apis?${kind}=${encodeURIComponent(message)}`);
};

export async function createKey(form: FormData) {
  await requireAdmin();
  const provider = text(form, "provider");
  const key = text(form, "key").replace(/\s+/g, "");
  if (!isProvider(provider)) return;
  if (!/^[\x21-\x7e]{16,300}$/.test(key)) done("erro", "Essa chave parece incompleta. Copie de novo.");
  if ((provider === "groq") !== key.startsWith("gsk_")) {
    done("erro", provider === "groq" ? "A chave da Groq começa com gsk_." : "Essa chave é da Groq. Escolha Groq e cole de novo.");
  }
  const email = text(form, "email").toLowerCase().slice(0, 200);
  if (!validEmail(email)) done("erro", "Escreva o e-mail da conta dessa API.");
  const { status, detail } = await checkKey(provider, key);
  if (status === "invalid") done("erro", `A ${PROVIDER_LABELS[provider]} não aceitou essa chave.`);
  if (status !== "ok") done("erro", `A ${PROVIDER_LABELS[provider]} respondeu: ${detail}`);
  const sql = await db();
  const [{ n }] = await sql<{ n: number }[]>`SELECT count(*)::int AS n FROM speech_keys WHERE provider = ${provider}`;
  const label = text(form, "label").slice(0, 60) || `Conta ${n + 1}`;
  const credit = provider === "assemblyai" ? amount(form, "credit", 100_000) : null;
  const added = await addKey(sql, provider, label, email, key, credit);
  done(added ? "aviso" : "erro", added ? `${PROVIDER_LABELS[provider]} "${label}" conectada.` : "Essa chave já está na lista.");
}

/** The name and the limits of one key; "recharge" starts its credit count again. */
export async function saveKey(form: FormData) {
  await requireAdmin();
  const id = text(form, "id");
  if (!isId(id)) return;
  const sql = await db();
  const [key] = await sql<SpeechKey[]>`SELECT * FROM speech_keys WHERE id = ${id}`;
  if (!key) return;
  const label = text(form, "label").slice(0, 60) || key.label;
  const email = text(form, "email").toLowerCase().slice(0, 200);
  await sql`UPDATE speech_keys SET email = ${email} WHERE id = ${id}`;
  if (key.provider === "groq") {
    const minutes = (name: string) => { const value = amount(form, name, 1_000_000); return value ? Math.round(value * 60) : null; };
    const requests = amount(form, "requests", 10_000_000);
    await sql`
      UPDATE speech_keys SET label = ${label}, hour_limit = ${minutes("hour")}, day_limit = ${minutes("day")},
        request_limit = ${requests ? Math.round(requests) : null} WHERE id = ${id}`;
  } else {
    const credit = amount(form, "credit", 100_000);
    const parallel = amount(form, "parallel", 1000);
    await sql`UPDATE speech_keys SET label = ${label}, credit_usd = ${credit}, parallel_limit = ${parallel ? Math.max(1, Math.round(parallel)) : null} WHERE id = ${id}`;
    if (form.get("recharge") === "on") {
      await sql`UPDATE speech_keys SET credit_from = now(), status = 'ok', detail = '', retry_at = NULL WHERE id = ${id}`;
    }
  }
  done("aviso", `"${label}" salva.`);
}

export async function toggleKey(form: FormData) {
  await requireAdmin();
  const id = text(form, "id");
  if (!isId(id)) return;
  const sql = await db();
  await sql`UPDATE speech_keys SET active = NOT active WHERE id = ${id}`;
  revalidatePath("/painel/apis");
}

/** Asks the provider again: a key marked as refused or without credit goes back to work. */
export async function retryKey(form: FormData) {
  await requireAdmin();
  const id = text(form, "id");
  if (!isId(id)) return;
  const sql = await db();
  const [key] = await sql<SpeechKey[]>`SELECT * FROM speech_keys WHERE id = ${id}`;
  if (!key) return;
  const secret = openKey(key.secret);
  if (!secret) done("erro", `Não deu para ler a chave "${key.label}". Apague e cole de novo.`);
  const { status, detail } = await checkKey(key.provider, secret!);
  await sql`UPDATE speech_keys SET status = ${status}, detail = ${detail}, retry_at = NULL WHERE id = ${id}`;
  done(status === "ok" ? "aviso" : "erro", status === "ok" ? `"${key.label}" respondeu e voltou para a fila.` : `"${key.label}": ${detail}`);
}

export async function deleteKey(form: FormData) {
  await requireAdmin();
  const id = text(form, "id");
  if (!isId(id)) return;
  const sql = await db();
  await sql`DELETE FROM speech_keys WHERE id = ${id}`;
  done("aviso", "API apagada do painel.");
}

export async function saveSettings(form: FormData) {
  await requireAdmin();
  const first = text(form, "first");
  if (!isProvider(first)) return;
  const enabled = form.get("enabled") === "on";
  const free = amount(form, "free", 24) ?? 3;
  const pro = amount(form, "pro", 240) ?? 12;
  const sql = await db();
  await sql`
    INSERT INTO speech_settings (id, enabled, first, free_hours, pro_hours, speakers) VALUES (1, ${enabled}, ${first}, ${free}, ${pro}, ${form.get("speakers") === "on"})
    ON CONFLICT (id) DO UPDATE SET enabled = EXCLUDED.enabled, first = EXCLUDED.first,
      free_hours = EXCLUDED.free_hours, pro_hours = EXCLUDED.pro_hours, speakers = EXCLUDED.speakers`;
  done("aviso", "Regras salvas.");
}
