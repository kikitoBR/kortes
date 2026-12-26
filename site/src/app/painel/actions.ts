"use server";

import { cookies, headers } from "next/headers";
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { createSessionValue, isValidSession, passwordMatches, returnPath, SESSION_COOKIE, SESSION_DAYS } from "@/lib/auth";
import { db } from "@/lib/db";
import { GROUPS, groupMembers, isGroup, sendMessage } from "@/lib/outreach";
import { clientIp, underLimit } from "@/lib/rate-limit";
import { isValidHref, MESSAGE_MAX } from "@/lib/support";

async function requireAdmin() {
  const store = await cookies();
  if (!(await isValidSession(store.get(SESSION_COOKIE)?.value))) redirect("/painel/entrar");
}

const text = (form: FormData, name: string) => String(form.get(name) ?? "").trim();
const isId = (id: string) => /^[0-9a-f-]{36}$/i.test(id);

export async function login(form: FormData) {
  // A database that is down must not lock the owner out of the page that says so.
  const back = returnPath(form.get("volta"));
  const fail = (code: string) => redirect(`/painel/entrar?erro=${code}${back === "/painel" ? "" : `&volta=${encodeURIComponent(back)}`}`);
  const ip = clientIp(await headers());
  const allowed = await db().then((sql) => underLimit(sql, `painel:${ip}`, 10, 900)).catch(() => true);
  if (!allowed) fail("muitas");
  if (!(await passwordMatches(text(form, "password")))) {
    await new Promise((resolve) => setTimeout(resolve, 800));
    fail("1");
  }
  const store = await cookies();
  store.set(SESSION_COOKIE, await createSessionValue(), {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    // Lax, not strict: a link from Discord or an e-mail must arrive signed in. Actions check the origin.
    sameSite: "lax",
    path: "/painel",
    maxAge: SESSION_DAYS * 24 * 3600,
  });
  redirect(back);
}

export async function logout() {
  const store = await cookies();
  store.delete({ name: SESSION_COOKIE, path: "/painel" });
  redirect("/painel/entrar");
}

export async function reply(form: FormData) {
  await requireAdmin();
  const id = text(form, "thread");
  const body = text(form, "message").replace(/\r\n/g, "\n");
  const close = form.get("close") === "1";
  if (!isId(id) || (!body && !close)) return; // only spaces: nothing to send
  const sql = await db();
  if (body) {
    await sql`INSERT INTO support_messages (thread_id, author, body) VALUES (${id}, 'admin', ${body.slice(0, MESSAGE_MAX)})`;
  }
  await sql`
    UPDATE support_threads SET status = ${close ? "closed" : "answered"}, updated_at = now()
    WHERE id = ${id}`;
  revalidatePath(`/painel/mensagens/${id}`);
  revalidatePath("/painel");
}

export async function setThreadStatus(form: FormData) {
  await requireAdmin();
  const id = text(form, "thread");
  const status = text(form, "status");
  if (!isId(id) || !["open", "answered", "closed"].includes(status)) return;
  const sql = await db();
  await sql`UPDATE support_threads SET status = ${status} WHERE id = ${id}`;
  revalidatePath(`/painel/mensagens/${id}`);
  revalidatePath("/painel");
}

export async function deleteThread(form: FormData) {
  await requireAdmin();
  const id = text(form, "thread");
  if (!isId(id)) return;
  const sql = await db();
  await sql`DELETE FROM support_threads WHERE id = ${id}`;
  revalidatePath("/painel");
  redirect("/painel");
}

/** A new conversation with one customer (Painel → Clientes → a conta). */
export async function sendToCustomer(form: FormData) {
  await requireAdmin();
  const id = text(form, "account");
  const batch = text(form, "batch");
  const body = text(form, "message");
  const gift = Math.trunc(Math.max(0, Math.min(20, Number(text(form, "gift")) || 0)));
  if (!isId(id) || !isId(batch) || !body) return;
  const sql = await db();
  const sent = await sendMessage(sql, { batch, label: "", accounts: [id], body, gift });
  revalidatePath("/painel");
  revalidatePath(`/painel/clientes/${id}`);
  redirect(`/painel/clientes/${id}?aviso=${encodeURIComponent(sent ? `Mensagem enviada${gift ? ` com ${gift} cortes grátis` : ""}. Ela aparece no botão de suporte do app.` : "Essa mensagem já tinha sido enviada.")}`);
}

/** The same message to a group, one conversation per person (Painel → Mensagens → Nova mensagem). */
export async function sendToGroup(form: FormData) {
  await requireAdmin();
  const group = text(form, "group");
  const batch = text(form, "batch");
  const body = text(form, "message");
  if (!isGroup(group) || !isId(batch) || !body) return;
  const sql = await db();
  const accounts = (await groupMembers(sql))[group].map((a) => a.id);
  const sent = await sendMessage(sql, { batch, label: GROUPS[group].label, accounts, body });
  revalidatePath("/painel");
  redirect(`/painel?status=sent&enviadas=${sent}`);
}

/** Takes a sending back from the app of everyone who has not answered it. */
export async function deleteSending(form: FormData) {
  await requireAdmin();
  const batch = text(form, "batch");
  if (!isId(batch)) return;
  const sql = await db();
  await sql`
    DELETE FROM support_threads t WHERE t.batch = ${batch}
      AND NOT EXISTS (SELECT 1 FROM support_messages m WHERE m.thread_id = t.id AND m.author = 'customer')`;
  revalidatePath("/painel");
}

function announcementFrom(form: FormData) {
  const title = text(form, "title").slice(0, 120);
  const description = text(form, "description").slice(0, 2000);
  const action = text(form, "action").slice(0, 80);
  const href = text(form, "href").slice(0, 500);
  const published = form.get("published") === "on";
  const when = text(form, "published_at");
  const publishedAt = when ? new Date(`${when}:00-03:00`) : new Date();
  if (!title || !description) return { error: "Preencha título e texto." } as const;
  if (!isValidHref(href)) return { error: "O link precisa começar com https:// ou ser uma página do app, como /settings." } as const;
  if (href && !action) return { error: "Escreva o texto do botão do link." } as const;
  if (Number.isNaN(publishedAt.getTime())) return { error: "Data de publicação inválida." } as const;
  return { data: { title, description, action, href, published, publishedAt } } as const;
}

export async function saveAnnouncement(form: FormData) {
  await requireAdmin();
  const id = text(form, "id");
  const parsed = announcementFrom(form);
  if ("error" in parsed) redirect(`/painel/avisos?erro=${encodeURIComponent(parsed.error ?? "")}`);
  const a = parsed.data!;
  const sql = await db();
  if (id && isId(id)) {
    await sql`
      UPDATE announcements SET title = ${a.title}, description = ${a.description}, action = ${a.action},
        href = ${a.href}, is_published = ${a.published}, published_at = ${a.publishedAt}, updated_at = now()
      WHERE id = ${id}`;
  } else {
    await sql`
      INSERT INTO announcements (title, description, action, href, is_published, published_at)
      VALUES (${a.title}, ${a.description}, ${a.action}, ${a.href}, ${a.published}, ${a.publishedAt})`;
  }
  revalidatePath("/painel/avisos");
  redirect("/painel/avisos?ok=1");
}

export async function deleteAnnouncement(form: FormData) {
  await requireAdmin();
  const id = text(form, "id");
  if (!isId(id)) return;
  const sql = await db();
  await sql`DELETE FROM announcements WHERE id = ${id}`;
  revalidatePath("/painel/avisos");
  redirect("/painel/avisos?ok=apagado");
}
