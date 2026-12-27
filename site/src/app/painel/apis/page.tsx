import Link from "next/link";
import { PRICE_PER_HOUR, PROVIDER_LABELS, speechKeys, speechSettings, type KeyUsage, type SpeechKey } from "@/lib/speech";
import { ConfirmButton } from "../confirm-button";
import { ago, painelDb, SetupNotice, Shell } from "../shell";
import { SubmitButton } from "../submit-button";
import { createKey, deleteKey, retryKey, saveKey, saveSettings, toggleKey } from "./actions";

export const metadata = { title: "APIs" };
export const dynamic = "force-dynamic";

type Key = SpeechKey & KeyUsage;

/** "45 min", "3 h", "2 h 10 min", "238 h". */
function time(seconds: number) {
  const minutes = Math.round(Math.max(0, seconds) / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return hours >= 10 || minutes % 60 === 0 ? `${hours} h` : `${hours} h ${minutes % 60} min`;
}
const usd = (value: number) => `US$ ${value.toLocaleString("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const spent = (key: Key) => (key.credit_seconds / 3600) * PRICE_PER_HOUR[key.provider];
const waiting = (key: Key) => Boolean(key.retry_at && new Date(key.retry_at).getTime() > Date.now());

function state(key: Key): { label: string; tone: string } {
  if (!key.active) return { label: "Pausada", tone: "draft" };
  if (key.status === "invalid") return { label: "Chave recusada", tone: "danger" };
  if (key.status === "no_credit") return { label: "Sem crédito", tone: "danger" };
  const full = (key.hour_limit && key.hour_seconds >= key.hour_limit) || (key.day_limit && key.day_seconds >= key.day_limit) || (key.request_limit && key.day_requests >= key.request_limit);
  if (full || (key.status === "limit" && waiting(key))) return { label: "No limite", tone: "warn" };
  if (key.status === "error" && waiting(key)) return { label: "Com falha", tone: "warn" };
  return { label: "Funcionando", tone: "ok" };
}

/** Seconds of audio this key still takes today; null when it has no known end. */
function left(key: Key): number | null {
  const { tone } = state(key);
  if (tone === "danger" || tone === "draft") return 0;
  if (key.provider === "groq") return key.day_limit ? Math.max(0, key.day_limit - key.day_seconds) : null;
  return key.credit_usd ? Math.max(0, ((key.credit_usd - spent(key)) / PRICE_PER_HOUR.assemblyai) * 3600) : null;
}

function Meter({ label, used, limit, value }: { label: string; used: number; limit: number; value: string }) {
  const share = limit > 0 ? Math.min(1, used / limit) : 1;
  return (
    <div className="api-meter">
      <div className="row spread small"><span className="muted">{label}</span><strong>{value}</strong></div>
      <div className="api-meter-track" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share * 100)}>
        <span className={share >= 0.95 ? "danger" : share >= 0.75 ? "warn" : ""} style={{ width: `${share * 100}%` }} />
      </div>
    </div>
  );
}

function KeyCard({ item }: { item: Key }) {
  const { label, tone } = state(item);
  const groq = item.provider === "groq";
  return (
    <section className="card stack api-key">
      <div className="row spread">
        <div>
          <strong>{item.label}</strong>
          <div className="api-email">{item.email || "Sem e-mail anotado"}</div>
          <div className="muted small">{PROVIDER_LABELS[item.provider]} · chave final {item.hint}</div>
        </div>
        <span className={`badge ${tone}`}>{label}</span>
      </div>
      {groq ? (
        <>
          {item.hour_limit ? <Meter label="Última hora" used={item.hour_seconds} limit={item.hour_limit} value={`faltam ${time(item.hour_limit - item.hour_seconds)} de ${time(item.hour_limit)}`} /> : null}
          {item.day_limit ? <Meter label="Últimas 24 h" used={item.day_seconds} limit={item.day_limit} value={`faltam ${time(item.day_limit - item.day_seconds)} de ${time(item.day_limit)}`} /> : null}
          {item.request_limit ? <Meter label="Pedidos em 24 h" used={item.day_requests} limit={item.request_limit} value={`faltam ${Math.max(0, item.request_limit - item.day_requests)} de ${item.request_limit}`} /> : null}
        </>
      ) : item.status === "no_credit" ? (
        <p className="alert error small" style={{ margin: 0 }}>O saldo desta conta acabou. Ponha crédito nela e marque isso em Editar para voltar a usar.</p>
      ) : item.credit_usd ? (
        <Meter label="Crédito (estimativa)" used={spent(item)} limit={item.credit_usd}
          value={`faltam ${usd(Math.max(0, item.credit_usd - spent(item)))} de ${usd(item.credit_usd)}, ~${time(left(item) ?? 0)}`} />
      ) : (
        <p className="muted small" style={{ margin: 0 }}>Gasto até aqui: {usd(spent(item))}. Informe o crédito em Editar para ver quanto falta.</p>
      )}
      {item.detail && tone !== "ok" && item.status !== "no_credit" ? <p className={`alert ${tone === "danger" ? "error" : ""} small`} style={{ margin: 0 }}>{item.detail}</p> : null}
      <p className="muted small" style={{ margin: 0 }}>
        {item.last_used_at ? `Usada ${ago(item.last_used_at)} · ${time(item.day_seconds)} nas últimas 24 h` : "Ainda não foi usada"}
      </p>
      <div className="row">
        <form action={toggleKey}>
          <input type="hidden" name="id" value={item.id} />
          <button type="submit" className="ghost">{item.active ? "Pausar" : "Ativar"}</button>
        </form>
        <form action={retryKey}>
          <input type="hidden" name="id" value={item.id} />
          <SubmitButton className="ghost">Testar</SubmitButton>
        </form>
        <form action={deleteKey}>
          <input type="hidden" name="id" value={item.id} />
          <ConfirmButton className="danger" message={`Apagar "${item.label}" do painel? Para usar de novo, será preciso colar a chave outra vez.`}>Apagar</ConfirmButton>
        </form>
      </div>
      <details className="edit">
        <summary>Editar</summary>
        <form action={saveKey} className="stack" style={{ marginTop: 12 }}>
          <input type="hidden" name="id" value={item.id} />
          <label>Nome<input type="text" name="label" maxLength={60} defaultValue={item.label} /></label>
          <label>E-mail da conta<input type="email" name="email" maxLength={200} defaultValue={item.email} /></label>
          {groq ? (
            <div className="row" style={{ alignItems: "end" }}>
              <label style={{ flex: "1 1 110px" }}>Min por hora<input type="text" inputMode="decimal" name="hour" defaultValue={item.hour_limit ? item.hour_limit / 60 : ""} /></label>
              <label style={{ flex: "1 1 110px" }}>Min por dia<input type="text" inputMode="decimal" name="day" defaultValue={item.day_limit ? item.day_limit / 60 : ""} /></label>
              <label style={{ flex: "1 1 110px" }}>Pedidos por dia<input type="text" inputMode="numeric" name="requests" defaultValue={item.request_limit ?? ""} /></label>
            </div>
          ) : (
            <>
              <div className="row" style={{ alignItems: "end" }}>
                <label style={{ flex: "1 1 130px" }}>Crédito da conta (US$)<input type="text" inputMode="decimal" name="credit" defaultValue={item.credit_usd ?? ""} /></label>
                <label style={{ flex: "1 1 130px" }}>Áudios ao mesmo tempo<input type="text" inputMode="numeric" name="parallel" defaultValue={item.parallel_limit ?? ""} /></label>
              </div>
              <p className="muted small" style={{ margin: 0 }}>Conta grátis: 5 ao mesmo tempo. Conta com cartão: 200.</p>
              <label className="check"><input type="checkbox" name="recharge" />Acabei de pôr esse crédito: contar do zero</label>
            </>
          )}
          <SubmitButton>Salvar</SubmitButton>
        </form>
      </details>
    </section>
  );
}

export default async function ApisPage({ searchParams }: { searchParams: Promise<{ aviso?: string; erro?: string }> }) {
  const { aviso, erro } = await searchParams;
  const sql = await painelDb();
  if (typeof sql === "string") return <Shell active="apis"><SetupNotice message={sql} /></Shell>;
  const [keys, settings, [totals], customers] = await Promise.all([
    speechKeys(sql),
    speechSettings(sql),
    sql<{ day: number; month: number; month_usd: number; failed: number }[]>`
      SELECT COALESCE(sum(seconds) FILTER (WHERE created_at > now() - interval '1 day' AND status <> 'error'), 0)::float8 AS day,
        COALESCE(sum(seconds) FILTER (WHERE status <> 'error'), 0)::float8 AS month,
        COALESCE(sum(seconds / 3600 * CASE provider WHEN 'groq' THEN ${PRICE_PER_HOUR.groq}::float8 ELSE ${PRICE_PER_HOUR.assemblyai}::float8 END) FILTER (WHERE status <> 'error'), 0)::float8 AS month_usd,
        count(*) FILTER (WHERE status = 'error' AND created_at > now() - interval '1 day')::int AS failed
      FROM speech_jobs WHERE created_at > now() - interval '30 days'`,
    sql<{ id: string; email: string; seconds: number }[]>`
      SELECT a.id, a.email, sum(j.seconds)::float8 AS seconds FROM speech_jobs j JOIN accounts a ON a.id = j.account_id
      WHERE j.created_at > now() - interval '1 day' AND j.status <> 'error' GROUP BY a.id, a.email ORDER BY 3 DESC LIMIT 5`,
  ]);
  const remaining = keys.map(left);
  const open = remaining.some((value) => value === null);
  const total = remaining.reduce<number>((sum, value) => sum + (value ?? 0), 0);
  const order = settings.first === "assemblyai" ? ["AssemblyAI", "Groq"] : ["Groq", "AssemblyAI"];

  return (
    <Shell active="apis">
      <div className="pagehead">
        <div>
          <h1>APIs de transcrição</h1>
          <p>Suas contas da AssemblyAI e da Groq. O app dos clientes transcreve por elas, sem ninguém precisar conectar nada.</p>
        </div>
      </div>
      {erro && <p className="alert error">{erro}</p>}
      {aviso && <p className="alert ok">{aviso}</p>}
      <div className="stats api-stats">
        <div className="stat accent"><b>{!keys.length ? "0 min" : open ? "Livre" : time(total)}</b><span>ainda dá para transcrever</span></div>
        <div className="stat"><b>{time(totals.day)}</b><span>nas últimas 24 h</span></div>
        <div className="stat"><b>{time(totals.month)}</b><span>em 30 dias</span></div>
        <div className="stat"><b>{usd(totals.month_usd)}</b><span>custo estimado em 30 dias</span></div>
        <div className="stat"><b>{totals.failed}</b><span><Link href="/painel/problemas?dias=1">{totals.failed === 1 ? "falha" : "falhas"} em 24 h</Link></span></div>
      </div>

      <ol className="api-order" aria-label="Ordem de uso">
        {[...order, "PC do cliente"].map((name, i) => <li key={name}><b>{i + 1}</b>{name}</li>)}
      </ol>
      {!settings.enabled ? <p className="alert error">A transcrição pelas APIs está desligada: tudo é feito no PC do cliente.</p> : null}

      {keys.length ? (
        <div className="grid2">{keys.map((item) => <KeyCard key={item.id} item={item} />)}</div>
      ) : (
        <p className="notice">Nenhuma API conectada ainda. Enquanto isso, os vídeos são transcritos no PC de cada cliente, como hoje.</p>
      )}

      <div className="grid2" style={{ marginTop: 16 }}>
        <section className="card stack">
          <h2>Conectar uma API</h2>
          <form action={createKey} className="stack" autoComplete="off">
            <fieldset className="picks">
              <legend>Serviço</legend>
              <label className="pick"><input type="radio" name="provider" value="assemblyai" defaultChecked /><span><strong>AssemblyAI</strong><small>US$ 0,23 por hora</small></span></label>
              <label className="pick"><input type="radio" name="provider" value="groq" /><span><strong>Groq</strong><small>US$ 0,04 por hora</small></span></label>
            </fieldset>
            <label>Chave<input type="password" name="key" required autoComplete="off" spellCheck={false} placeholder="Cole a chave aqui" /></label>
            <label>E-mail em que essa conta foi criada<input type="email" name="email" maxLength={200} required placeholder="conta@exemplo.com" /></label>
            <div className="row" style={{ alignItems: "end" }}>
              <label style={{ flex: "2 1 160px" }}>Nome (só para você)<input type="text" name="label" maxLength={60} placeholder="Conta 1" /></label>
              <label style={{ flex: "1 1 130px" }}>Crédito US$ (AssemblyAI)<input type="text" inputMode="decimal" name="credit" placeholder="50" /></label>
            </div>
            <SubmitButton>Conferir e conectar</SubmitButton>
            <p className="muted small" style={{ margin: 0 }}>
              A chave é guardada criptografada e não volta a aparecer. O limite da Groq vale para a organização: duas chaves da mesma organização dividem o mesmo limite.
            </p>
          </form>
        </section>
        <div className="stack" style={{ alignContent: "start" }}>
          <section className="card stack">
            <h2>Regras</h2>
            <form action={saveSettings} className="stack">
              <label>
                Usar primeiro
                <select name="first" defaultValue={settings.first}>
                  <option value="assemblyai">AssemblyAI (melhor)</option>
                  <option value="groq">Groq (mais barata)</option>
                </select>
              </label>
              <div className="row" style={{ alignItems: "end" }}>
                <label style={{ flex: "1 1 130px" }}>Horas por dia, Grátis<input type="text" inputMode="decimal" name="free" defaultValue={settings.free_hours} /></label>
                <label style={{ flex: "1 1 130px" }}>Horas por dia, Pro<input type="text" inputMode="decimal" name="pro" defaultValue={settings.pro_hours} /></label>
              </div>
              <label className="check"><input type="checkbox" name="enabled" defaultChecked={settings.enabled} />Transcrever pelas APIs</label>
              <label className="check"><input type="checkbox" name="speakers" defaultChecked={settings.speakers} />Separar quem fala (AssemblyAI)</label>
              <p className="muted small" style={{ margin: 0 }}>Ajuda a câmera a trocar de pessoa em podcasts. Custa US$ 0,02 a mais por hora e segue um termo da AssemblyAI sobre dados biométricos.</p>
              <SubmitButton>Salvar regras</SubmitButton>
              <p className="muted small" style={{ margin: 0 }}>Quem passa do limite do dia não fica parado: o vídeo continua no PC da pessoa.</p>
            </form>
          </section>
          {customers.length ? (
            <section className="card stack">
              <h2>Quem mais usou em 24 h</h2>
              {customers.map((c) => <div key={c.id} className="row spread small"><Link href={`/painel/clientes/${c.id}`}>{c.email}</Link><strong>{time(c.seconds)}</strong></div>)}
            </section>
          ) : null}
        </div>
      </div>
    </Shell>
  );
}
