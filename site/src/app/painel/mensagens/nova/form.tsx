"use client";

import { useState } from "react";
import { sendToGroup } from "../../actions";
import { SubmitButton } from "../../submit-button";

type Group = { key: string; label: string; about: string; n: number };

export function GroupMessage({ groups, initial, batch, max }: { groups: Group[]; initial: string; batch: string; max: number }) {
  const [group, setGroup] = useState(initial);
  const chosen = groups.find((g) => g.key === group);
  const people = chosen ? `${chosen.n} ${chosen.n === 1 ? "cliente" : "clientes"}` : "";
  return (
    <form
      action={sendToGroup}
      className="card stack"
      onSubmit={(event) => {
        if (!window.confirm(`Enviar esta mensagem para ${people} (${chosen?.label})?`)) event.preventDefault();
      }}
    >
      <input type="hidden" name="batch" value={batch} />
      <fieldset className="picks">
        <legend>Para quem</legend>
        {groups.map((g) => (
          <label key={g.key} className="pick">
            <input type="radio" name="group" value={g.key} checked={group === g.key} disabled={!g.n} onChange={() => setGroup(g.key)} />
            <span><strong>{g.label}</strong><small>{g.about}</small></span>
            <b>{g.n}</b>
          </label>
        ))}
      </fieldset>
      <label>
        Mensagem
        <textarea name="message" rows={6} maxLength={max} required placeholder="A primeira linha vira o título da conversa no app." />
      </label>
      <SubmitButton disabled={!chosen?.n} style={{ justifySelf: "start" }}>{chosen ? `Enviar para ${people}` : "Escolha um grupo"}</SubmitButton>
    </form>
  );
}
