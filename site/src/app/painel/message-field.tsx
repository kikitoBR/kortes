"use client";

import { useState } from "react";
import type { Template } from "@/lib/templates";

/** The message box with ready-made texts above it. Picking one fills the box; the owner can edit it. */
export function MessageField({ label, templates, rows, max }: { label: string; templates: Template[]; rows: number; max: number }) {
  const [body, setBody] = useState("");
  const [picked, setPicked] = useState<Template | null>(null);
  const pick = (template: Template) => {
    const edited = body.trim() && body !== picked?.body;
    if (edited && !window.confirm("Trocar o que você escreveu por esta mensagem pronta?")) return;
    setPicked(template);
    setBody(template.body);
  };
  return (
    <>
      {templates.length ? (
        <fieldset className="picks">
          <legend>Mensagens prontas</legend>
          {templates.map((t) => (
            <button key={t.key} type="button" className="pick" aria-pressed={picked?.key === t.key} onClick={() => pick(t)}>
              <span><strong>{t.label}</strong><small>{t.about}</small></span>
            </button>
          ))}
        </fieldset>
      ) : null}
      <label>
        {label}
        <textarea name="message" rows={body ? Math.max(rows, 10) : rows} maxLength={max} required value={body} onChange={(e) => setBody(e.target.value)} placeholder="A primeira linha vira o título da conversa no app." />
      </label>
      {picked?.gift ? (
        <label className="check" key={picked.key}>
          <input type="checkbox" name="gift" value={picked.gift} defaultChecked />
          Dar {picked.gift} cortes grátis a este PC junto com a mensagem
        </label>
      ) : null}
    </>
  );
}
