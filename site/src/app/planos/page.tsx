import type { Metadata } from "next";
import { geist, syne } from "../fonts";
import { Scissors } from "../brand";
import { Pricing } from "../pricing";
import { JsonLd, ORGANIZATION, pageMeta, SITE_URL, softwareApp } from "../seo";
import "../landing.css";

const DESCRIPTION = "Kortes Pro por R$ 49,90 por mês ou R$ 397 por ano: cortes ilimitados de lives e vídeos, sem marca d'água, com a IA inclusa. Comece grátis com 15 cortes.";

export const metadata: Metadata = pageMeta({ title: "Planos e preços do Kortes: cortes ilimitados com IA", description: DESCRIPTION, path: "/planos" });

export default function PlansPage() {
  return (
    <main className={`lp ${syne.variable} ${geist.variable}`}>
      <JsonLd
        graph={[
          ORGANIZATION,
          softwareApp(DESCRIPTION),
          { "@type": "BreadcrumbList", itemListElement: [
            { "@type": "ListItem", position: 1, name: "Kortes", item: SITE_URL },
            { "@type": "ListItem", position: 2, name: "Planos", item: `${SITE_URL}/planos` },
          ] },
        ]}
      />
      <div className="lp-bg" aria-hidden><i /><i /><i /></div>
      <section className="lp-section" style={{ paddingTop: 72, paddingBottom: 96 }}>
        <a href="/" className="lp-logo" style={{ marginBottom: 40, display: "inline-flex" }}><Scissors /> Kortes</a>
        <p className="lp-eyebrow">Planos</p>
        <h1 className="lp-h2">Corte sem limite. <span>Escolha o seu plano.</span></h1>
        <p className="lp-lead">Use o mesmo e-mail da compra para entrar no Kortes: no primeiro login você cria a sua senha.</p>
        <Pricing downloadHref="/#baixar" />
      </section>
    </main>
  );
}
