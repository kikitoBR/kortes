import type { Metadata } from "next";

import { Backstage } from "./backstage";
import { DownloadButton } from "./download-button";
import { geist, syne } from "./fonts";
import { HeroCut } from "./hero-cut";
import { Pricing } from "./pricing";
import { latestRelease } from "./release";
import "./landing.css";
import { Scissors } from "./brand";


const TITLE = "Kortes · Corte a live enquanto ela acontece";
const DESCRIPTION =
  "Cole o link da live da Twitch, Kick ou YouTube, ou agende o canal: a IA do Kortes começa a cortar sozinha quando a live abre e entrega o corte vertical com legenda e título em minutos. IA inclusa, sem créditos.";

// The share image comes from opengraph-image.jpg / twitter-image.jpg next to this file.
export const metadata: Metadata = {
  metadataBase: new URL("https://kortes.com.br"),
  title: TITLE,
  description: DESCRIPTION,
  openGraph: { type: "website", url: "/", siteName: "Kortes", locale: "pt_BR", title: TITLE, description: DESCRIPTION },
  twitter: { card: "summary_large_image", title: TITLE, description: DESCRIPTION },
};


// Small line icons (24px, stroke = currentColor).
const ICONS: Record<string, React.ReactNode> = {
  link: <path d="M10 13a5 5 0 0 0 7.1 0l3-3a5 5 0 0 0-7.1-7.1l-1.2 1.2M14 11a5 5 0 0 0-7.1 0l-3 3a5 5 0 0 0 7.1 7.1l1.2-1.2" />,
  wave: <path d="M3 12h2m3-5v10m4-14v18m4-12v6m4-3h1" />,
  check: <path d="M20 6 9 17l-5-5" />,
  frame: <><rect x="7" y="2" width="10" height="20" rx="2.5" /><path d="M7 9h10" /></>,
  text: <path d="M4 7V5h16v2M9 19h6M12 5v14" />,
  spark: <path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z" />,
  live: <><circle cx="12" cy="12" r="2.5" /><path d="M7.8 7.8a6 6 0 0 0 0 8.4m8.4 0a6 6 0 0 0 0-8.4M4.9 4.9a10 10 0 0 0 0 14.2m14.2 0a10 10 0 0 0 0-14.2" /></>,
  clock: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
  folder: <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />,
  image: <><rect x="3" y="3" width="18" height="18" rx="2.5" /><circle cx="9" cy="9" r="2" /><path d="M21 15l-5-5L5 21" /></>,
  pc: <><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" /></>,
};
function Icon({ name }: { name: keyof typeof ICONS }) {
  return (
    <span className="lp-icon" aria-hidden>
      <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">{ICONS[name]}</svg>
    </span>
  );
}

const STEPS = [
  { n: "01", icon: "link", t: "Cole o link", d: "A live da Twitch, da Kick ou do YouTube, ou um vídeo de até 10 horas." },
  { n: "02", icon: "wave", t: "A IA assiste com você", d: "Grava, transcreve e mede os picos de voz enquanto a live está no ar." },
  { n: "03", icon: "check", t: "O corte chega pronto", d: "Vertical, com legenda, título e webcam enquadrada. É só postar." },
] as const;

const FAQ = [
  { q: "Como funciona o plano grátis?", a: "Você cria a conta no próprio Kortes e ganha 15 cortes, até 5 por vídeo ou live, de qualquer duração, com a marca d'água do Kortes. No vídeo vêm os 5 melhores momentos; se ele render menos, o que sobrar fica para o próximo. Para cortar sem limite, assine o Pro." },
  { q: "Comprei. Como entro no Kortes?", a: "Abra o Kortes e entre com o mesmo e-mail da compra. No primeiro acesso você cria a sua senha." },
  { q: "Posso usar em mais de um computador?", a: "Cada conta funciona em um computador. Se trocar de PC, fale com o suporte pelo botão de mensagens do app." },
  { q: "Preciso pagar uma assinatura de IA à parte?", a: "Não. A IA que escolhe e revisa os cortes já vem incluída no Kortes, no plano grátis e no Pro: sem créditos e sem cobrança extra." },
  { q: "Dá para deixar uma live agendada?", a: "Sim. Em Lives agendadas você cola o link do canal (Twitch, Kick ou YouTube) e, se quiser, escolhe um horário. O Kortes confere a cada minuto e, quando o canal entra ao vivo, começa a cortar sozinho e te avisa. O computador precisa estar ligado e o Kortes aberto, pode ser minimizado. Ele também pode abrir junto com o Windows." },
  { q: "Os cortes longos monetizam no YouTube?", a: "Você escolhe a duração: curto, médio, longo ou automático. No longo, nenhum corte fica abaixo de 60 segundos, o mínimo que o YouTube monetiza." },
  { q: "Em quais plataformas funciona?", a: "Lives da Twitch, da Kick e do YouTube enquanto estão no ar, e vídeos do YouTube ou arquivos seus de até 10 horas." },
  { q: "Roda em qual sistema?", a: "Windows 10 e 11 (64 bits). O Kortes é um programa: os vídeos são processados no seu computador." },
  { q: "E a transcrição das legendas?", a: "Usa a sua chave da AssemblyAI, se você tiver uma, ou o Whisper direto no seu PC, sem custo." },
  { q: "Como recebo as novidades?", a: "O Kortes se atualiza sozinho. Os avisos da equipe aparecem em Novidades, dentro do app." },
  { q: "E se eu precisar de ajuda?", a: "O botão de mensagens dentro do Kortes fala direto com a equipe. A resposta chega ali mesmo." },
];

export default async function Home() {
  const release = await latestRelease();
  const meta = ["Windows 10 e 11 · 64 bits", release.version && `versão ${release.version}`, release.sizeMb && `${release.sizeMb} MB`]
    .filter(Boolean)
    .join(" · ");
  // What Google reads: the app and the FAQ.
  const jsonLd = [
    {
      "@context": "https://schema.org",
      "@type": "SoftwareApplication",
      name: "Kortes",
      operatingSystem: "Windows 10, Windows 11",
      applicationCategory: "MultimediaApplication",
      description: DESCRIPTION,
      url: "https://kortes.com.br",
      ...(release.version ? { softwareVersion: release.version } : {}),
    },
    {
      "@context": "https://schema.org",
      "@type": "FAQPage",
      mainEntity: FAQ.map((f) => ({ "@type": "Question", name: f.q, acceptedAnswer: { "@type": "Answer", text: f.a } })),
    },
  ];
  return (
    <main id="conteudo" className={`lp ${syne.variable} ${geist.variable}`}>
      <a className="lp-skip" href="#ao-vivo">Pular para o conteúdo</a>
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }} />
      <div className="lp-bg" aria-hidden>
        <i /><i /><i />
      </div>

      <header className="lp-nav">
        <a href="#" className="lp-logo"><Scissors /> Kortes</a>
        <nav>
          <a href="#ao-vivo">Ao vivo</a>
          <a href="#agendar">Agendar</a>
          <a href="#recursos">Recursos</a>
          <a href="#planos">Planos</a>
          <a href="#perguntas">Perguntas</a>
        </nav>
        <a className="lp-btn lp-btn-sm" href="#baixar">Baixar</a>
      </header>

      <HeroCut />

      <section id="ao-vivo" className="lp-section">
        <p className="lp-eyebrow">O diferencial</p>
        <h2 className="lp-h2">Enquanto os outros esperam a live acabar, <span>você já postou.</span></h2>
        <div className="lp-race lp-glass">
          <div className="lp-race-row">
            <b>Kortes</b>
            <div className="lp-race-bar"><i className="lp-race-k" /></div>
            <span className="lp-race-v">≈ 3 min</span>
          </div>
          <div className="lp-race-row is-muted">
            <b>Do jeito antigo</b>
            <div className="lp-race-bar"><i className="lp-race-o" /></div>
            <span className="lp-race-v">fim da live + download + edição</span>
          </div>
          <p className="lp-small">O Kortes corta durante a live: cada momento forte vira corte poucos minutos depois de acontecer. Quem espera a live terminar posta quando o assunto já esfriou.</p>
        </div>
      </section>

      <section id="agendar" className="lp-section">
        <p className="lp-eyebrow">Lives agendadas</p>
        <h2 className="lp-h2">Agende o canal. <span>O Kortes começa sozinho.</span></h2>
        <p className="lp-lead">Cole o link do canal do streamer e deixe o Kortes de olho. Quando a live abrir, ele começa a cortar na hora e te avisa, mesmo que você não esteja na frente do PC.</p>
        <div className="lp-sched lp-glass" aria-hidden>
          <div className="lp-sched-row is-live">
            <div><b>canaldogame</b><span className="lp-sched-tag">Twitch</span><p>das 18h às 2h</p></div>
            <span className="lp-sched-state"><span className="lp-live-dot" /> Ao vivo: cortando agora</span>
          </div>
          <div className="lp-sched-row">
            <div><b>@seucanal</b><span className="lp-sched-tag">YouTube</span><p>o dia todo</p></div>
            <span className="lp-sched-state">Esperando a live · conferido agora</span>
          </div>
          <div className="lp-sched-row">
            <div><b>streamer</b><span className="lp-sched-tag">Kick</span><p>das 20h às 23h</p></div>
            <span className="lp-sched-state">Fora do horário</span>
          </div>
        </div>
        <ul className="lp-pills">
          <li className="lp-glass">⏱ Confere a cada minuto</li>
          <li className="lp-glass">🔔 Aviso no Windows</li>
          <li className="lp-glass">⏻ Abre junto com o Windows</li>
        </ul>
      </section>

      <section id="como-funciona" className="lp-section">
        <p className="lp-eyebrow">Como funciona</p>
        <h2 className="lp-h2">Três passos. <span>Um deles é seu.</span></h2>
        <ol className="lp-steps">
          {STEPS.map((s) => (
            <li key={s.n} className="lp-glass lp-reveal">
              <div className="lp-step-top"><span className="lp-step-n">{s.n}</span><Icon name={s.icon} /></div>
              <h3>{s.t}</h3>
              <p>{s.d}</p>
            </li>
          ))}
        </ol>
      </section>

      <section id="recursos" className="lp-section">
        <p className="lp-eyebrow">Recursos</p>
        <h2 className="lp-h2">Tudo que um editor faria. <span>Sem esperar.</span></h2>
        <div className="lp-bento">
          <article className="lp-glass lp-tile lp-tile-wide lp-reveal">
            <Icon name="frame" /><h3>Enquadramento automático</h3>
            <p>Acha a webcam do streamer e monta o 9:16: rosto em cima e jogo embaixo, jogo em cima, ou a câmera flutuando sobre o jogo. Sem webcam, centraliza no rosto.</p>
            <div className="lp-frame-demo" aria-hidden>
              <div className="lp-fd-src"><i className="lp-fd-cam" /><i className="lp-fd-game" /></div>
              <span className="lp-fd-arrow">→</span>
              <div className="lp-fd-phone"><i /><i /></div>
            </div>
          </article>
          <article className="lp-glass lp-tile lp-reveal">
            <Icon name="text" /><h3>Legenda palavra a palavra</h3>
            <p className="lp-caption-demo"><span>O QUE É</span> <b>ISSO?</b></p>
          </article>
          <article className="lp-glass lp-tile lp-reveal">
            <Icon name="spark" /><h3>Título que prende</h3>
            <p>A IA escreve o gancho do topo nos primeiros segundos de cada corte.</p>
          </article>
          <article className="lp-glass lp-tile lp-reveal">
            <Icon name="spark" /><h3>Ajustar escrevendo</h3>
            <p className="lp-type-demo">começa 3 s antes</p>
            <p>A IA refaz o corte do jeito que você pediu.</p>
          </article>
          <article className="lp-glass lp-tile lp-reveal">
            <Icon name="live" /><h3>Twitch, Kick e YouTube</h3>
            <p>Lives no ar e vídeos de até 10 horas.</p>
          </article>
          <article className="lp-glass lp-tile lp-reveal">
            <Icon name="check" /><h3>Revisado antes de sair</h3>
            <p>A IA revisa cada corte: troca gancho fraco, volta quando falta contexto e não deixa o final cortado.</p>
          </article>
          <article className="lp-glass lp-tile lp-reveal">
            <Icon name="clock" /><h3>Duração que monetiza</h3>
            <p>Curto, médio ou longo. No longo, nenhum corte fica abaixo de 60 s.</p>
          </article>
          <article className="lp-glass lp-tile lp-reveal">
            <Icon name="image" /><h3>Capa e texto do post</h3>
            <p>Capa pronta e legenda para TikTok, Instagram e YouTube.</p>
          </article>
          <article className="lp-glass lp-tile lp-reveal">
            <Icon name="folder" /><h3>Direto na sua pasta</h3>
            <p>Roda no seu Windows, guarda cada corte numa pasta e avisa quando fica pronto.</p>
          </article>
        </div>
      </section>

      <section id="ia" className="lp-section lp-ai">
        <p className="lp-eyebrow">IA inclusa</p>
        <h2 className="lp-h2">Sem outra assinatura de IA. <span>Ela já vem no Kortes.</span></h2>
        <ul className="lp-pills">
          <li className="lp-glass">✓ Sem créditos</li>
          <li className="lp-glass">✓ Sem cobrança extra</li>
          <li className="lp-glass">∞ Uso ilimitado</li>
        </ul>
      </section>

      <section id="bastidores" className="lp-section">
        <p className="lp-eyebrow">Bastidores</p>
        <h2 className="lp-h2">Veja o agente <span>montando o corte.</span></h2>
        <p className="lp-lead">A Câmera enquadra, o Diretor escolhe o trecho, o Montador escreve o título a Legendista sincroniza cada palavra e o Revisor confere tudo antes de liberar. Enquanto isso, a live segue.</p>
        <Backstage />
      </section>

      <section id="planos" className="lp-section">
        <p className="lp-eyebrow">Planos</p>
        <h2 className="lp-h2">Comece grátis. <span>Corte sem limite no Pro.</span></h2>
        <Pricing />
      </section>

      <section id="perguntas" className="lp-section">
        <p className="lp-eyebrow">Perguntas</p>
        <h2 className="lp-h2">Antes de baixar</h2>
        <div className="lp-faq">
          {FAQ.map((f) => (
            <details key={f.q} className="lp-glass">
              <summary>{f.q}</summary>
              <p>{f.a}</p>
            </details>
          ))}
        </div>
      </section>

      <section id="baixar" className="lp-section lp-final">
        <Scissors size={72} className="lp-final-mark" />
        <h2 className="lp-h2">Corte a live <span>enquanto ela acontece.</span></h2>
        <DownloadButton href={release.url} meta={meta} />
      </section>

      <footer className="lp-footer">
        <div>
          <a href="#" className="lp-logo lp-logo-sm"><Scissors size={22} /> Kortes</a>
          <p>Cortes virais da sua live, enquanto ela acontece.</p>
        </div>
        <nav aria-label="Rodapé">
          <a href="#ao-vivo">Ao vivo</a>
          <a href="#agendar">Agendar</a>
          <a href="#como-funciona">Como funciona</a>
          <a href="#recursos">Recursos</a>
          <a href="#planos">Planos</a>
          <a href="#perguntas">Perguntas</a>
          <a href="#baixar">Baixar</a>
          <a href="/termos">Termos</a>
          <a href="/privacidade">Privacidade</a>
        </nav>
        <p className="lp-footer-copy">© {new Date().getFullYear()} Kortes · Feito no Brasil</p>
      </footer>
    </main>
  );
}
