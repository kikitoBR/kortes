import Link from "next/link";
import { db, describeDbError } from "@/lib/db";
import { newProblems } from "@/lib/problems";
import { logout } from "./actions";
import { Icon, Scissors } from "../brand";
import { OwnerBrowser } from "../tracking";

const NAV = [
  { key: "fluxo", href: "/painel/fluxo", label: "Ao vivo", icon: "pulse" },
  { key: "mensagens", href: "/painel", label: "Mensagens", icon: "inbox" },
  { key: "clientes", href: "/painel/clientes", label: "Clientes", icon: "users" },
  { key: "pagamentos", href: "/painel/pagamentos", label: "Pagamentos", icon: "card" },
  { key: "apis", href: "/painel/apis", label: "APIs", icon: "plug" },
  { key: "problemas", href: "/painel/problemas", label: "Problemas", icon: "alert" },
  { key: "avisos", href: "/painel/avisos", label: "Avisos", icon: "megaphone" },
] as const;

/** Messages waiting for an answer, for the menu's counter (0 when the database is not there). */
async function openThreads(): Promise<number> {
  try {
    const sql = await db();
    const [row] = await sql<{ n: number }[]>`SELECT count(*)::int AS n FROM support_threads WHERE status = 'open'`;
    return row?.n ?? 0;
  } catch {
    return 0;
  }
}

/** APIs of transcription that stopped for good (no credit, key refused). */
async function stoppedApis(): Promise<number> {
  try {
    const sql = await db();
    const [row] = await sql<{ n: number }[]>`SELECT count(*)::int AS n FROM speech_keys WHERE active AND status IN ('no_credit', 'invalid')`;
    return row?.n ?? 0;
  } catch {
    return 0;
  }
}

export async function Shell({ active, children }: { active: (typeof NAV)[number]["key"]; children: React.ReactNode }) {
  const [open, stopped, problems] = await Promise.all([
    openThreads(), stoppedApis(), db().then(newProblems).catch(() => 0),
  ]);
  return (
    <div className="pnl">
      <OwnerBrowser />
      <aside className="pnl-side">
        <Link href="/painel" className="pnl-brand">
          <Scissors size={28} />
          <span>Kortes<small>Painel</small></span>
        </Link>
        <nav className="pnl-nav" aria-label="Painel">
          {NAV.map((item) => (
            <Link key={item.key} href={item.href} aria-current={active === item.key ? "page" : undefined}>
              <Icon name={item.icon} />
              <span className="label">{item.label}</span>
              {item.key === "mensagens" && open ? <span className="count">{open}</span> : null}
              {item.key === "apis" && stopped ? <span className="count">{stopped}</span> : null}
              {item.key === "problemas" && problems ? <span className="count">{problems}</span> : null}
            </Link>
          ))}
        </nav>
        <form action={logout}>
          <button type="submit"><Icon name="logout" /><span>Sair</span></button>
        </form>
      </aside>
      <main className="pnl-main">{children}</main>
    </div>
  );
}

export function formatDate(value: Date | string) {
  const date = new Date(value);
  const year = (d: Date) => d.toLocaleDateString("pt-BR", { timeZone: "America/Sao_Paulo", year: "numeric" });
  return date.toLocaleString("pt-BR", {
    timeZone: "America/Sao_Paulo",
    ...(year(date) === year(new Date()) ? {} : { year: "numeric" as const }),
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** The date in Brasília as YYYY-MM-DD, for <input type="date">. */
export function dateValue(value: Date | string | null) {
  return value ? new Date(value).toLocaleDateString("en-CA", { timeZone: "America/Sao_Paulo" }) : "";
}

/** "agora", "há 3 min", "há 2 h", "há 5 dias", then the date. */
export function ago(value: Date | string) {
  const minutes = Math.floor((Date.now() - new Date(value).getTime()) / 60_000);
  if (minutes < 1) return "agora";
  if (minutes < 60) return `há ${minutes} min`;
  if (minutes < 24 * 60) return `há ${Math.floor(minutes / 60)} h`;
  const days = Math.floor(minutes / 1440);
  if (days < 30) return `há ${days} ${days === 1 ? "dia" : "dias"}`;
  return new Date(value).toLocaleDateString("pt-BR", { timeZone: "America/Sao_Paulo" });
}

/** The database, or a message saying why it is not usable (shown instead of a blank error page). */
export async function painelDb() {
  try {
    return await db();
  } catch (error) {
    console.error("painel: database unavailable", error);
    return describeDbError(error);
  }
}

export function SetupNotice({ message }: { message: string }) {
  return (
    <div className="card stack">
      <h1 style={{ fontSize: 22 }}>O painel ainda não consegue usar o banco</h1>
      <p className="alert error">{message}</p>
      <p className="muted small">
        Na Vercel: Storage → conecte um banco Neon ao projeto (isso cria DATABASE_URL), depois Deployments → Redeploy.
      </p>
    </div>
  );
}
