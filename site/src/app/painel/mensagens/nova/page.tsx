import { randomUUID } from "node:crypto";
import Link from "next/link";
import { GROUPS, groupMembers, isGroup, type GroupKey } from "@/lib/outreach";
import { MESSAGE_MAX } from "@/lib/support";
import { templatesFor } from "@/lib/templates";
import { Icon } from "../../../brand";
import { painelDb, SetupNotice, Shell } from "../../shell";
import { GroupMessage } from "./form";

export const metadata = { title: "Nova mensagem" };
export const dynamic = "force-dynamic";

export default async function NovaMensagem({ searchParams }: { searchParams: Promise<{ grupo?: string }> }) {
  const { grupo } = await searchParams;
  const sql = await painelDb();
  if (typeof sql === "string") return <Shell active="mensagens"><SetupNotice message={sql} /></Shell>;
  const members = await groupMembers(sql);
  const groups = (Object.keys(GROUPS) as GroupKey[]).map((key) => ({ key, label: GROUPS[key].label, about: GROUPS[key].about, n: members[key].length, templates: templatesFor(GROUPS[key].stages) }));
  return (
    <Shell active="mensagens">
      <Link href="/painel" className="back"><Icon name="arrowLeft" size={15} /> Mensagens</Link>
      <div className="pagehead">
        <div>
          <h1>Nova mensagem</h1>
          <p>Cada pessoa recebe na própria conversa, no botão de suporte do app, e pode responder só para você.</p>
        </div>
      </div>
      <div className="stack">
        <GroupMessage groups={groups} initial={isGroup(grupo) && members[grupo].length ? grupo : ""} batch={randomUUID()} max={MESSAGE_MAX} />
        <p className="muted small">
          Para falar com uma pessoa só, abra a conta dela em <Link href="/painel/clientes">Clientes</Link>. Para uma novidade do app, use <Link href="/painel/avisos">Avisos</Link>.
        </p>
      </div>
    </Shell>
  );
}
