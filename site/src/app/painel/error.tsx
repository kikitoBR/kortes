"use client";

import Link from "next/link";

/** Something in the panel failed (the database, usually): say so in Portuguese and offer a way back. */
export default function PainelError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <main className="pnl-main">
      <div className="card stack">
        <h1 style={{ fontSize: 22 }}>Algo deu errado nesta página</h1>
        <p className="muted">O que você enviou pode não ter sido salvo. Tente de novo; se continuar, veja os logs da Vercel{error.digest ? ` (código ${error.digest})` : ""}.</p>
        <div className="row">
          <button type="button" onClick={reset}>Tentar de novo</button>
          <Link href="/painel" className="button ghost">Voltar ao painel</Link>
        </div>
      </div>
    </main>
  );
}
