import Link from "next/link";
import { revalidatePath } from "next/cache";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { isValidSession, SESSION_COOKIE } from "@/lib/auth";
import { db } from "@/lib/db";
import { meaningOf, problemGroups } from "@/lib/problems";
import { isProvider, PROVIDER_LABELS } from "@/lib/speech";
import { ago, painelDb, SetupNotice, Shell } from "../shell";
import { SubmitButton } from "../submit-button";

export const metadata = { title: "Problemas" };
export const dynamic = "force-dynamic";

async function markSeen() {
  "use server";
  const store = await cookies();
  if (!(await isValidSession(store.get(SESSION_COOKIE)?.value))) redirect("/painel/entrar");
  const sql = await db();
  await sql`INSERT INTO problems_seen (id, seen_at) VALUES (1, now()) ON CONFLICT (id) DO UPDATE SET seen_at = now()`;
  revalidatePath("/painel/problemas");
}

const PERIODS = [1, 7, 30];

export default async function ProblemsPage({ searchParams }: { searchParams: Promise<{ dias?: string }> }) {
  const asked = Number((await searchParams).dias);
  const days = PERIODS.includes(asked) ? asked : 7;
  const sql = await painelDb();
  if (typeof sql === "string") return <Shell active="problemas"><SetupNotice message={sql} /></Shell>;
  const groups = await problemGroups(sql, days);

  return (
    <Shell active="problemas">
      <div className="pagehead">
        <div>
          <h1>Problemas</h1>
          <p>O que deu errado nas APIs, no site e nos vídeos dos clientes, com a causa e o que fazer.</p>
        </div>
      </div>
      <div className="row spread" style={{ marginBottom: 16 }}>
        <nav className="filters" aria-label="Período">
          {PERIODS.map((d) => <Link key={d} href={`/painel/problemas?dias=${d}`} aria-current={d === days ? "page" : undefined}>{d === 1 ? "24 horas" : `${d} dias`}</Link>)}
        </nav>
        {groups.some((g) => g.fresh) ? <form action={markSeen}><SubmitButton className="ghost">Marcar como vistos</SubmitButton></form> : null}
      </div>
      {groups.length ? (
        <div className="grid2">
          {groups.map((group) => {
            const meaning = meaningOf(group.code);
            const provider = isProvider(group.provider) ? PROVIDER_LABELS[group.provider] : "";
            const where = [provider, group.key_label, group.key_email].filter(Boolean).join(" · ");
            return (
              <section key={[group.code, group.provider, group.key_label, group.key_email].join("|")} className="card stack problem">
                <div className="row spread">
                  <strong>{meaning.title}</strong>
                  <span className={`badge ${meaning.tone}`}>{group.times === 1 ? "1 vez" : `${group.times} vezes`}</span>
                </div>
                <p className="muted small">{where ? <>{where}<br /></> : null}{group.fresh ? "Novo · " : ""}última vez {ago(group.last_at)}</p>
                <p className="small">{meaning.effect}</p>
                <p className="small"><strong>O que fazer:</strong> {meaning.action}</p>
                {group.customers.length ? (
                  <p className="small">
                    <strong>{group.customers.length === 1 ? "Cliente: " : `${group.customers.length} clientes: `}</strong>
                    {group.customers.slice(0, 5).map((c, i) => <span key={c.id}>{i ? ", " : ""}<Link href={`/painel/clientes/${c.id}`}>{c.email}</Link></span>)}
                    {group.customers.length > 5 ? " e outros" : ""}
                  </p>
                ) : null}
                {group.messages?.length ? (
                  <details className="edit">
                    <summary>Detalhe</summary>
                    {group.messages.map((message) => <p key={message} className="small problem-detail">{message}</p>)}
                  </details>
                ) : null}
              </section>
            );
          })}
        </div>
      ) : (
        <p className="alert ok">{days === 1 ? "Nenhum problema nas últimas 24 horas." : `Nenhum problema nos últimos ${days} dias.`}</p>
      )}
    </Shell>
  );
}
