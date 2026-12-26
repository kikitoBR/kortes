import Link from "next/link";
import { sendings } from "@/lib/outreach";
import { categoryLabel, STATUS_LABELS } from "@/lib/support";
import { Icon } from "../brand";
import { deleteSending } from "./actions";
import { ConfirmButton } from "./confirm-button";
import { formatDate, painelDb, SetupNotice, Shell } from "./shell";

const FILTERS = [
  { key: "open", label: "Aguardando você" },
  { key: "answered", label: "Respondidas" },
  { key: "closed", label: "Encerradas" },
  { key: "sent", label: "Enviadas" },
  { key: "all", label: "Todas" },
] as const;

export default async function Mensagens({ searchParams }: { searchParams: Promise<{ status?: string; enviadas?: string }> }) {
  const { status: requested, enviadas } = await searchParams;
  const status = FILTERS.some((f) => f.key === requested) ? requested! : "open";
  const sql = await painelDb();
  if (typeof sql === "string") return <Shell active="mensagens"><SetupNotice message={sql} /></Shell>;
  const sent = status === "sent" ? await sendings(sql) : [];
  // A message sent from the panel joins these lists once the customer answers it; until then it is in "Enviadas".
  const threads = status === "sent" ? [] : await sql`
    SELECT t.id, t.license_name, t.category, t.subject, t.status, t.updated_at,
      (SELECT count(*)::int FROM support_messages m WHERE m.thread_id = t.id) AS messages
    FROM support_threads t
    WHERE (${status === "all"} OR t.status = ${status})
      AND (t.batch IS NULL OR EXISTS (SELECT 1 FROM support_messages m WHERE m.thread_id = t.id AND m.author = 'customer'))
    ORDER BY t.updated_at DESC LIMIT 200`;
  const [counts] = await sql`SELECT count(*) FILTER (WHERE status = 'open')::int AS open FROM support_threads`;

  return (
    <Shell active="mensagens">
      <div className="pagehead">
        <div>
          <h1>Mensagens</h1>
          <p>Suporte e feedback do app, e as mensagens que você manda. {counts.open ? `${counts.open} aguardando resposta.` : "Nada pendente."}</p>
        </div>
        <Link href="/painel/mensagens/nova" className="button"><Icon name="plus" size={16} /> Nova mensagem</Link>
      </div>
      <div className="toolbar">
        <nav className="filters" aria-label="Filtrar">
          {FILTERS.map((f) => (
            <Link key={f.key} href={f.key === "open" ? "/painel" : `/painel?status=${f.key}`} aria-current={status === f.key ? "page" : undefined}>
              {f.label}
            </Link>
          ))}
        </nav>
      </div>
      {status === "sent" && enviadas !== undefined ? (
        <p className="alert ok" style={{ marginBottom: 14 }}>
          {Number(enviadas) > 0 ? `Mensagem enviada para ${Number(enviadas)} ${Number(enviadas) === 1 ? "cliente" : "clientes"}.` : "Nada novo foi enviado: essa mensagem já tinha saído ou o grupo ficou vazio."}
        </p>
      ) : null}
      {status === "sent" && sent.length ? (
        <ul className="list">
          {sent.map((s) => {
            const delivered = s.people.filter((p) => p.delivered || p.replied).length;
            const replied = s.people.filter((p) => p.replied).length;
            return (
              <li key={s.batch} className="card stack sending">
                <div className="row spread">
                  <strong style={{ minWidth: 0, overflowWrap: "anywhere" }}>{s.subject}</strong>
                  <span className="muted small">{formatDate(s.sent_at)}</span>
                </div>
                <div className="row small muted">
                  <span>{s.label ? `${s.label} · ${s.people.length} ${s.people.length === 1 ? "cliente" : "clientes"}` : s.people[0].email}</span><span>·</span>
                  <span>{s.people.length === 1 ? (delivered ? "chegou no app" : "ainda não chegou no app") : delivered ? `chegou no app de ${delivered}` : "ainda não chegou no app"}</span><span>·</span>
                  <span>{s.people.length === 1 ? (replied ? "respondeu" : "sem resposta") : `${replied} ${replied === 1 ? "resposta" : "respostas"}`}</span>
                </div>
                <details>
                  <summary className="small muted">Ver quem recebeu</summary>
                  <ul className="history">
                    {s.people.map((p) => (
                      <li key={p.thread}>
                        <Link href={`/painel/mensagens/${p.thread}`} style={{ minWidth: 0, overflowWrap: "anywhere" }}>{p.email}</Link>
                        <span className="muted" style={{ whiteSpace: "nowrap" }}>{p.replied ? "Respondeu" : p.delivered ? "Chegou no app" : "Ainda não chegou"}</span>
                      </li>
                    ))}
                  </ul>
                  {replied < s.people.length ? (
                    <form action={deleteSending} style={{ marginTop: 10 }}>
                      <input type="hidden" name="batch" value={s.batch} />
                      <ConfirmButton className="danger" message="Apagar esta mensagem do app de quem ainda não respondeu? Não dá para desfazer.">Apagar envio</ConfirmButton>
                    </form>
                  ) : null}
                </details>
              </li>
            );
          })}
        </ul>
      ) : threads.length === 0 ? (
        <div className="card muted" style={{ textAlign: "center", padding: 40 }}>Nenhuma mensagem aqui.</div>
      ) : (
        <ul className="list">
          {threads.map((t) => (
            <li key={t.id as string}>
              <Link className="item" href={`/painel/mensagens/${t.id}`}>
                <div className="row spread">
                  <strong style={{ minWidth: 0, overflowWrap: "anywhere" }}>{t.subject as string}</strong>
                  <span className={`badge ${t.status}`}>{STATUS_LABELS[t.status as string] ?? (t.status as string)}</span>
                </div>
                <div className="row small muted">
                  <span>{(t.license_name as string) || "Licença sem nome"}</span>
                  <span>·</span>
                  <span>{categoryLabel(t.category as string)}</span>
                  <span>·</span>
                  <span>{t.messages as number} mensage{(t.messages as number) === 1 ? "m" : "ns"}</span>
                  <span>·</span>
                  <span>{formatDate(t.updated_at as Date)}</span>
                </div>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Shell>
  );
}
