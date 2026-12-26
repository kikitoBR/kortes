import type { Metadata } from "next";
import { AuthField, AuthFrame } from "../../auth-frame";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { isValidSession, returnPath, SESSION_COOKIE } from "@/lib/auth";
import { login } from "../actions";

export const metadata: Metadata = { title: "Entrar", robots: { index: false, follow: false } };

export default async function Entrar({ searchParams }: { searchParams: Promise<{ erro?: string; volta?: string }> }) {
  const { erro, volta } = await searchParams;
  if (await isValidSession((await cookies()).get(SESSION_COOKIE)?.value)) redirect(returnPath(volta));
  const configured = Boolean(process.env.ADMIN_PASSWORD);
  return (
    <AuthFrame icon="lock" title="Painel do Kortes" subtitle="Clientes, pagamentos, mensagens e avisos.">
      <form action={login}>
        <input type="hidden" name="volta" value={returnPath(volta)} />
        {!configured ? <p className="alert error">Defina ADMIN_PASSWORD nas variáveis do projeto na Vercel.</p> : null}
        <AuthField icon="lock" label="Senha" type="password" name="password" autoComplete="current-password" required autoFocus />
        {erro ? <p className="alert error">{erro === "muitas" ? "Muitas tentativas. Espere 15 minutos e tente de novo." : "Senha incorreta."}</p> : null}
        <button type="submit" disabled={!configured}>Entrar</button>
      </form>
    </AuthFrame>
  );
}
