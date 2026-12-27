// Emails from the site (password resets, welcome after a purchase). Two ways, whichever is configured:
// - SMTP, e.g. the domain's Hostinger mailbox: SMTP_HOST (smtp.hostinger.com),
//   SMTP_PORT (465), SMTP_USER (the full address) and SMTP_PASS (its password);
// - Resend: RESEND_API_KEY, with MAIL_FROM on a domain verified there.
// Without either, the link goes to the server log and the panel can make one by hand.

import nodemailer from "nodemailer";
import { noteProblem } from "./problems";

const SITE = (process.env.SITE_URL || "https://kortes.com.br").replace(/\/$/, "");

export function resetUrl(token: string) {
  return `${SITE}/redefinir-senha?token=${encodeURIComponent(token)}`;
}

type Mail = { to: string; subject: string; html: string; text: string };

function sender() {
  return process.env.MAIL_FROM || (process.env.SMTP_USER ? `Kortes <${process.env.SMTP_USER}>` : "Kortes <nao-responda@kortes.com.br>");
}

async function sendSmtp(mail: Mail) {
  const port = Number(process.env.SMTP_PORT || 465);
  const transport = nodemailer.createTransport({
    host: process.env.SMTP_HOST,
    port,
    secure: port === 465,
    auth: { user: process.env.SMTP_USER, pass: process.env.SMTP_PASS },
    connectionTimeout: 15_000,
  });
  await transport.sendMail({ from: sender(), ...mail });
}

async function sendResend(mail: Mail) {
  const response = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: { Authorization: `Bearer ${process.env.RESEND_API_KEY}`, "Content-Type": "application/json" },
    body: JSON.stringify({ from: sender(), to: [mail.to], subject: mail.subject, html: mail.html, text: mail.text }),
  });
  if (!response.ok) throw new Error(`Resend ${response.status}: ${await response.text().catch(() => "")}`);
}

/** Whether the site can send email at all (the panel says so). */
export const mailConfigured = () => Boolean(process.env.SMTP_HOST || process.env.RESEND_API_KEY);

export async function sendPasswordReset(email: string, token: string) {
  const link = resetUrl(token);
  if (!mailConfigured()) {
    console.warn(`[kortes] e-mail não configurado (SMTP_HOST ou RESEND_API_KEY): link de redefinição para ${email}: ${link}`);
    await noteProblem("mail", `O envio de e-mails do site não está configurado. ${email} pediu uma nova senha.`);
    return;
  }
  const mail: Mail = {
    to: email,
    subject: "Kortes: criar uma nova senha",
    text: `Crie uma nova senha para o Kortes (vale por 1 hora): ${link}`,
    html: `
    <div style="font-family:system-ui,sans-serif;max-width:480px;margin:auto;color:#0c0a09">
      <h1 style="font-size:22px">Criar uma nova senha</h1>
      <p>Recebemos um pedido para trocar a senha da sua conta do Kortes.</p>
      <p><a href="${link}" style="display:inline-block;padding:12px 20px;border-radius:12px;background:#eb5116;color:#fff;font-weight:700;text-decoration:none">Criar nova senha</a></p>
      <p style="color:#78716c;font-size:14px">O link vale por 1 hora. Se não foi você, ignore este e-mail.</p>
    </div>`,
  };
  await deliver(mail, "redefinição");
}

/** Never throws: a mail that fails is logged, the request goes on. */
async function deliver(mail: Mail, what: string) {
  try {
    await (process.env.SMTP_HOST ? sendSmtp(mail) : sendResend(mail));
  } catch (error) {
    console.error(`[kortes] e-mail de ${what} falhou`, error instanceof Error ? error.message : error);
    await noteProblem("mail", `E-mail de ${what} para ${mail.to}: ${error instanceof Error ? error.message : error}`);
  }
}

/** After a purchase: where to download and how to sign in. */
export async function sendWelcome(email: string, { firstAccess }: { firstAccess: boolean }) {
  if (!mailConfigured()) return;
  const steps = [
    `Baixe e instale o Kortes no seu computador (Windows 10 ou 11): ${SITE}/obrigado`,
    `Abra o Kortes e entre com este e-mail: ${email}`,
    firstAccess ? "No primeiro acesso, crie a sua senha." : "Use a senha que você já tem.",
  ];
  const item = (text: string) =>
    `<li style="margin:8px 0">${text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")}</li>`;
  await deliver({
    to: email,
    subject: "Seu Kortes Pro está liberado",
    text: `Pagamento confirmado: seu Kortes Pro está liberado.\n\n${steps.map((s, i) => `${i + 1}. ${s}`).join("\n")}\n\nPrecisa de ajuda? Use o botão de mensagens dentro do Kortes.`,
    html: `
    <div style="font-family:system-ui,sans-serif;max-width:480px;margin:auto;color:#0c0a09">
      <h1 style="font-size:22px">Seu Kortes Pro está liberado</h1>
      <p>Pagamento confirmado. Para começar:</p>
      <ol style="padding-left:20px">${steps.map(item).join("")}</ol>
      <p><a href="${SITE}/obrigado" style="display:inline-block;padding:12px 20px;border-radius:12px;background:#eb5116;color:#fff;font-weight:700;text-decoration:none">Baixar o Kortes</a></p>
      <p style="color:#78716c;font-size:14px">Precisa de ajuda? Use o botão de mensagens dentro do Kortes.</p>
    </div>`,
  }, "boas-vindas");
}
