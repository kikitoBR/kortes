import Link from "next/link";
import { Scissors } from "./brand";
import { geist, syne } from "./fonts";
import "./landing.css";

/** /termos and /privacidade: plain text pages in the landing's look. */
export function LegalPage({ title, updated, sections }: {
  title: string;
  updated: string;
  sections: { h: string; p: string[] }[];
}) {
  return (
    <main className={`lp ${syne.variable} ${geist.variable}`}>
      <div className="lp-bg" aria-hidden><i /><i /><i /></div>
      <article className="lp-section lp-legal">
        <Link href="/" className="lp-logo"><Scissors /> Kortes</Link>
        <h1 className="lp-h2">{title}</h1>
        <p className="lp-small">Atualizado em {updated}.</p>
        {sections.map((section) => (
          <section key={section.h}>
            <h2>{section.h}</h2>
            {section.p.map((text) => <p key={text}>{text}</p>)}
          </section>
        ))}
        <p className="lp-legal-links">
          <Link href="/termos">Termos de uso</Link> · <Link href="/privacidade">Privacidade</Link> · <Link href="/">Voltar ao site</Link>
        </p>
      </article>
    </main>
  );
}
