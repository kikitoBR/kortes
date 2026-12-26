import type { Metadata } from "next";
import Link from "next/link";
import { AuthFrame } from "./auth-frame";

export const metadata: Metadata = { title: "Página não encontrada", robots: { index: false } };

export default function NotFound() {
  return (
    <AuthFrame icon="search" title="Página não encontrada" subtitle="O endereço mudou ou foi digitado errado.">
      <Link href="/" className="button">Ir para o início</Link>
      <Link href="/planos" className="button ghost">Ver os planos</Link>
    </AuthFrame>
  );
}
