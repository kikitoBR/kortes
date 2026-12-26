import type { Metadata } from "next";
import Link from "next/link";
import { FREE_CLIPS } from "@/lib/accounts";
import { flowData, PERIODS, type Period, type StageAccount, type Visitor } from "@/lib/flow";
import { eventLabel } from "@/lib/payments";
import { ago, painelDb, SetupNotice, Shell } from "../shell";
import { FlowMap, type FlowNode, type Person } from "./map";
import { AutoRefresh } from "./refresh";

export const metadata: Metadata = { title: "Ao vivo" };

const SHOWN = 40; // people listed in a node
const SECTIONS: Record<string, string> = {
  "ao-vivo": "lendo o diferencial", agendar: "vendo as lives agendadas", "como-funciona": "vendo como funciona", recursos: "vendo os recursos",
  ia: "lendo sobre a IA", bastidores: "vendo os bastidores", planos: "vendo os planos", perguntas: "lendo as perguntas", baixar: "na parte de baixar",
};
const PAGES: Record<string, string> = { "/planos": "vendo os planos", "/obrigado": "na página de obrigado", "/termos": "lendo os termos", "/privacidade": "lendo a privacidade" };
const SOURCES: Record<string, string> = {
  direto: "Direto", instagram: "Instagram", tiktok: "TikTok", youtube: "YouTube", google: "Google", facebook: "Facebook", x: "X", whatsapp: "WhatsApp",
  discord: "Discord", twitch: "Twitch", kick: "Kick", bing: "Bing", celular: "Celular → PC",
};
const PLAN: Record<string, string> = { monthly: " mensal", yearly: " anual" };
const sourceName = (name: string) => SOURCES[name] ?? name;

function visitorPerson(v: Visitor): Person {
  const steps: [Date | null, string][] = [
    [v.plans_at, "Planos"], [v.download_at, "Baixou"], [v.sent_at, "Mandou para o PC"], [v.checkout_at, `Pagamento${PLAN[v.checkout_plan] ?? ""}`], [v.purchase_at, "Comprou"],
  ];
  const done = steps.filter(([at]) => at);
  return {
    id: v.id,
    title: `Visitante ${v.id.slice(-4).toUpperCase()}`,
    detail: [v.device, v.region, v.campaign, v.visits > 1 ? `${v.visits}ª visita` : ""].filter(Boolean).join(" · "),
    when: v.online ? PAGES[v.path] ?? SECTIONS[v.section] ?? "no topo da página" : v.paying ? "no pagamento" : ago(v.last_seen_at),
    live: v.online || v.paying,
    trail: [sourceName(v.source), ...done.map(([, label]) => label)],
  };
}

const accountPerson = (a: StageAccount): Person => ({
  id: a.id, title: a.name || a.email, detail: a.name ? a.email : "", when: a.cutting ? "cortando agora" : a.seen ? ago(a.seen) : "nunca entrou", live: a.cutting, href: `/painel/clientes/${a.id}`,
});

export default async function FlowPage({ searchParams }: { searchParams: Promise<{ p?: string }> }) {
  const { p } = await searchParams;
  const period: Period = p === "7d" || p === "30d" ? p : "hoje";
  const sql = await painelDb();
  if (typeof sql === "string") return <Shell active="fluxo"><SetupNotice message={sql} /></Shell>;
  const { since, site, app, sources, visitors, stages, unpaid } = await flowData(sql, period);

  const span = period === "hoje" ? "hoje" : `em ${PERIODS[period]}`;
  const share = (n: number) => {
    if (!site.visitors) return undefined;
    const percent = (n / site.visitors) * 100;
    return `${n && percent < 1 ? "<1" : Math.round(percent)}% das visitas`;
  };
  const recent = (at: Date | null) => at !== null && at >= since;
  const people = (test: (v: Visitor) => boolean) => visitors.filter(test).slice(0, SHOWN).map(visitorPerson);
  // Each person online is in one place only.
  const onPlans = (v: Visitor) => v.online && (v.path === "/planos" || v.section === "planos");
  const onDownload = (v: Visitor) => v.online && !onPlans(v) && (v.path === "/obrigado" || v.section === "baixar");
  const plansNow = visitors.filter(onPlans).length;
  const downloadNow = visitors.filter(onDownload).length;

  const originNode = (id: string, title: string, list: Pick<(typeof sources)[number], "source" | "visitors" | "online" | "bought">[]): FlowNode => {
    const names = new Set(list.map((s) => s.source));
    const sum = (key: "visitors" | "online" | "bought") => list.reduce((total, s) => total + s[key], 0);
    const bought = sum("bought");
    return {
      id, title, icon: "link", n: sum("visitors"), now: sum("online"),
      about: `Visitas que vieram daqui ${span}${bought ? `, com ${bought} ${bought === 1 ? "compra" : "compras"}` : ""}.`,
      people: people((v) => names.has(v.source)),
    };
  };
  /** The biggest origins, one node each; the rest shares the last one. */
  const origins = (max: number): FlowNode[] => {
    if (!sources.length) return [originNode("de:nenhuma", "Sem visitas", [])];
    const own = sources.length > max ? sources.slice(0, max - 1) : sources;
    const rest = sources.slice(own.length);
    return [...own.map((s) => originNode(`de:${s.source}`, sourceName(s.source), [s])), ...(rest.length ? [originNode(`de:+${max}`, `Outras ${rest.length}`, rest)] : [])];
  };
  const [originsWide, originsTall] = [origins(5), origins(3)];

  const stage = (id: keyof typeof stages, node: Omit<FlowNode, "id" | "n" | "now" | "people">): FlowNode => ({
    id, n: stages[id].length, now: stages[id].filter((a) => a.cutting).length, people: stages[id].slice(0, SHOWN).map(accountPerson), ...node,
  });
  const nodes: FlowNode[] = [
    ...new Map([...originsWide, ...originsTall].map((node) => [node.id, node])).values(),
    { id: "site", title: "Entrou no site", icon: "pulse", n: site.visitors, now: Math.max(0, site.online - plansNow - downloadNow), sub: `visitas ${span}`, about: `Todas as visitas ${span}.`, people: people(() => true) },
    { id: "plans", title: "Viu os planos", icon: "card", n: site.plans, now: plansNow, sub: share(site.plans), about: `Chegou até os preços ${span}.`, people: people((v) => recent(v.plans_at)) },
    {
      id: "looked", title: "Só olhou", icon: "logout", tone: "off", n: site.looked, sub: share(site.looked), about: `Saiu ${span} sem ver os planos nem baixar.`,
      people: people((v) => !v.online && ![v.plans_at, v.download_at, v.sent_at, v.checkout_at, v.thanks_at, v.purchase_at].some(recent)),
    },
    { id: "download", title: "Baixou o app", icon: "pc", n: site.download, now: downloadNow, sub: share(site.download), about: `Clicou em baixar, ou mandou o link do celular para o PC, ${span}.`, people: people((v) => recent(v.download_at) || recent(v.sent_at)) },
    { id: "checkout", title: "Foi para o pagamento", icon: "receipt", n: site.checkout, now: site.paying, sub: share(site.checkout), about: `Abriu a página de pagamento da Kirvano ${span}.`, people: people((v) => recent(v.checkout_at)) },
    {
      id: "unpaid", title: "Não concluiu", icon: "alert", tone: unpaid.length ? "hot" : undefined, n: unpaid.length, sub: "em 30 dias",
      about: "Começou a pagar nos últimos 30 dias e não terminou. Uma mensagem sua pode fechar a venda.",
      people: unpaid.slice(0, SHOWN).map((u) => ({ id: u.email, title: u.name || u.email, mail: u.email, detail: [u.phone, eventLabel(u.event)].filter(Boolean).join(" · "), when: ago(u.created_at) })),
    },
    stage("first_login", { title: "Falta entrar no app", icon: "key", sub: "sem senha ainda", about: "Tem conta (quase sempre por ter comprado), mas ainda não criou a senha no app." }),
    stage("no_cut", { title: "Ainda não cortou", icon: "users", sub: "nenhum vídeo", about: "Já entrou no app e ainda não cortou nenhum vídeo ou live." }),
    stage("free", { title: "Testando grátis", icon: "scissors", sub: `até ${FREE_CLIPS} cortes`, about: `Está usando os ${FREE_CLIPS} cortes grátis.` }),
    stage("exhausted", { title: "Grátis acabou", icon: "alert", tone: stages.exhausted.length ? "hot" : undefined, sub: "ofereça o Pro", about: "Usou todos os cortes grátis: a melhor hora de oferecer o Pro." }),
    stage("pro", { title: "Pro ativo", icon: "check", tone: "good", sub: app.sales ? `+${app.sales} ${span}` : "em dia", about: `${app.sales} ${app.sales === 1 ? "venda" : "vendas"} ${span}. Aqui ficam os clientes com o Pro em dia que já cortam no app. Quem comprou e ainda não entrou ou não cortou está nas etapas de antes.` }),
    stage("expired", { title: "Pro vencido", icon: "receipt", tone: "off", sub: "deixou de pagar", about: "Já foi Pro e não renovou." }),
  ];

  return (
    <Shell active="fluxo">
      <div className="pagehead wide">
        <div>
          <h1>Ao vivo</h1>
          <p>Clique em uma etapa para ver quem está nela.</p>
        </div>
        <div className="row">
          <AutoRefresh at={new Date().toLocaleTimeString("pt-BR", { timeZone: "America/Sao_Paulo" })} />
          <nav className="filters" aria-label="Período">
            {Object.entries(PERIODS).map(([key, label]) => (
              <Link key={key} href={key === "hoje" ? "/painel/fluxo" : `/painel/fluxo?p=${key}`} aria-current={period === key ? "page" : undefined}>{label}</Link>
            ))}
          </nav>
        </div>
      </div>
      <div className="wide stack">
        <FlowMap nodes={nodes} originsWide={originsWide.map((n) => n.id)} originsTall={originsTall.map((n) => n.id)} />
        <p className="flow-legend muted small">
          <span><em>2</em> pessoas ali agora</span>
          <span>No site, o número é de quem passou {span}. No app, é onde cada cliente está.</span>
          <span>Linha tracejada: quem baixou não é ligado à conta.</span>
          <span>Link com origem: <code>kortes.com.br/?de=comentario-tiktok</code></span>
        </p>
      </div>
    </Shell>
  );
}
