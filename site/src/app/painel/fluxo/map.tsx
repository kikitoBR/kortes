"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Icon, type IconName } from "../../brand";

export type Person = { id: string; title: string; detail: string; when: string; live?: boolean; href?: string; mail?: string; trail?: string[] };
export type FlowNode = {
  id: string; title: string; icon: IconName; n: number; now?: number; sub?: string; about: string;
  tone?: "hot" | "good" | "off"; people: Person[];
};
type Edge = { from: string; to: string; dashed?: boolean; elbow?: boolean };
type Box = { x: number; y: number; w: number; h: number }; // x and w in % of the map, y and h in px
type Layout = { boxes: Record<string, Box>; edges: Edge[]; height: number; across: boolean };

const EDGES: Edge[] = [
  { from: "site", to: "plans" }, { from: "site", to: "looked" }, { from: "site", to: "download" },
  { from: "plans", to: "checkout" }, { from: "checkout", to: "unpaid" }, { from: "checkout", to: "pro", elbow: true },
  // Not the same person followed: the download does not tell the app who the visitor was.
  { from: "download", to: "first_login", dashed: true },
  { from: "first_login", to: "no_cut" }, { from: "no_cut", to: "free" }, { from: "free", to: "exhausted" },
  { from: "exhausted", to: "pro" }, { from: "pro", to: "expired" },
];
const H = 108;
const SMALL = 62;
/** Steps whose "now" means someone just walked in. In the app it means cutting, which moves no one along a line. */
const WALKED = ["plans", "download", "checkout"];

/** Wide screens: left to right, in 7 columns. */
function wide(origins: string[]): Layout {
  const col = 100 / 7;
  const box = (c: number, y: number, h = H): Box => ({ x: c * col + col * 0.11, y: y - h / 2, w: col * 0.78, h });
  const boxes: Layout["boxes"] = {
    site: box(1, 280), plans: box(2, 150), looked: box(2, 280), download: box(2, 410), checkout: box(3, 150), unpaid: box(4, 58),
    first_login: box(3, 410), no_cut: box(4, 410), free: box(5, 410), exhausted: box(6, 410), pro: box(6, 235), expired: box(6, 58),
  };
  origins.forEach((id, i) => { boxes[id] = box(0, 280 + (i - (origins.length - 1) / 2) * (SMALL + 10), SMALL); });
  return { boxes, height: 472, across: true, edges: [...origins.map((id) => ({ from: id, to: "site" })), ...EDGES] };
}

/** Phones and narrow windows: a tree from top to bottom, in 3 columns. */
function tall(origins: string[]): Layout {
  const box = (c: number, row: number): Box => ({ x: c * 34.5, y: SMALL + 46 + row * 152, w: 31, h: H });
  const boxes: Layout["boxes"] = {
    site: box(1, 0), plans: box(0, 1), looked: box(1, 1), download: box(2, 1), checkout: box(0, 2), first_login: box(2, 2),
    unpaid: box(0, 3), no_cut: box(2, 3), free: box(2, 4), exhausted: box(2, 5), pro: box(1, 5), expired: box(0, 5),
  };
  origins.forEach((id, i) => { boxes[id] = { x: 34.5 * (1 + i - (origins.length - 1) / 2), y: 0, w: 31, h: SMALL }; });
  return { boxes, height: SMALL + 46 + 5 * 152 + H, across: false, edges: [...origins.map((id) => ({ from: id, to: "site" })), ...EDGES] };
}

/** The line between two nodes, and where (and which way) it arrives. */
function route(a: Box, b: Box, across: boolean, elbow?: boolean) {
  const mid = (box: Box) => ({ x: box.x + box.w / 2, y: box.y + box.h / 2 });
  const [p, q] = [mid(a), mid(b)];
  if (elbow && !across) {
    const x1 = a.x + a.w;
    return { d: `M${x1} ${p.y} C${q.x} ${p.y} ${q.x} ${p.y} ${q.x} ${p.y + 90} L${q.x} ${b.y}`, x: q.x, y: b.y, turn: 90 };
  }
  const sideways = across ? Math.abs(p.x - q.x) > 1 : Math.abs(p.y - q.y) < 1;
  if (sideways) {
    const right = q.x > p.x;
    const [x1, x2] = right ? [a.x + a.w, b.x] : [a.x, b.x + b.w];
    const half = (x1 + x2) / 2;
    return { d: `M${x1} ${p.y} C${half} ${p.y} ${half} ${q.y} ${x2} ${q.y}`, x: x2, y: q.y, turn: right ? 0 : 180 };
  }
  const down = q.y > p.y;
  const [y1, y2] = down ? [a.y + a.h, b.y] : [a.y, b.y + b.h];
  const half = (y1 + y2) / 2;
  return { d: `M${p.x} ${y1} C${p.x} ${half} ${q.x} ${half} ${q.x} ${y2}`, x: q.x, y: y2, turn: down ? 90 : -90 };
}

function Canvas({ layout, nodes, open, onOpen }: { layout: Layout; nodes: Map<string, FlowNode>; open: string | null; onOpen: (id: string) => void }) {
  const lines = layout.edges.map((edge) => {
    const [from, to] = [nodes.get(edge.from)!, nodes.get(edge.to)!];
    const origin = edge.from.startsWith("de:");
    return {
      ...route(layout.boxes[edge.from], layout.boxes[edge.to], layout.across, edge.elbow),
      key: `${edge.from}>${edge.to}`,
      state: [edge.dashed ? "dashed" : "", (origin ? from.now : WALKED.includes(edge.to) && to.now) ? "live" : from.n && to.n ? "used" : ""].join(" "),
    };
  });
  return (
    <div className={`flow-map ${layout.across ? "is-wide" : "is-tall"}`} style={{ height: layout.height }}>
      <svg viewBox={`0 0 100 ${layout.height}`} preserveAspectRatio="none" aria-hidden>
        {lines.map((line) => (
          <g key={line.key} className={line.state}>
            <path d={line.d} vectorEffect="non-scaling-stroke" />
            <path d={line.d} vectorEffect="non-scaling-stroke" className="flow-run" />
          </g>
        ))}
      </svg>
      {lines.map((line) => <i key={line.key} className={`flow-tip ${line.state}`} style={{ left: `${line.x}%`, top: line.y, rotate: `${line.turn}deg` }} aria-hidden />)}
      {Object.entries(layout.boxes).map(([id, box]) => {
        const node = nodes.get(id)!;
        const small = box.h === SMALL;
        return (
          <button
            key={id} type="button" title={small ? node.title : undefined} onClick={() => onOpen(id)} aria-expanded={open === id}
            className={`flow-node ${small ? "small" : ""} ${node.tone ?? ""} ${node.n ? "" : "empty"} ${node.now ? "now" : ""}`}
            style={{ left: `${box.x}%`, top: box.y, width: `${box.w}%`, height: box.h }}
          >
            <span className="flow-title">{small ? null : <Icon name={node.icon} size={14} />}<span>{node.title}</span></span>
            <span className="flow-count">
              <b key={node.n}>{node.n}</b>
              {node.now ? <em aria-label={`${node.now} agora`}>{node.now}</em> : null}
            </span>
            {node.sub && !small ? <small>{node.sub}</small> : null}
          </button>
        );
      })}
    </div>
  );
}

/** The path as connected nodes; a click on one opens the people in it. */
export function FlowMap({ nodes, originsWide, originsTall }: { nodes: FlowNode[]; originsWide: string[]; originsTall: string[] }) {
  const [open, setOpen] = useState<string | null>(null);
  const close = useRef<HTMLButtonElement>(null);
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const node = open ? byId.get(open) : undefined;

  useEffect(() => {
    if (!open) return;
    const back = document.activeElement as HTMLElement | null;
    close.current?.focus();
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(null); };
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); back?.focus?.(); };
  }, [open]);

  return (
    <div className="flow">
      <Canvas layout={wide(originsWide)} nodes={byId} open={open} onOpen={setOpen} />
      <Canvas layout={tall(originsTall)} nodes={byId} open={open} onOpen={setOpen} />
      {node ? (
        <>
          <div className="flow-shade" onClick={() => setOpen(null)} />
          <aside className="flow-drawer" role="dialog" aria-label={node.title}>
            <header>
              <div>
                <h2><Icon name={node.icon} size={18} /> {node.title}</h2>
                <p className="muted small">{node.about}</p>
              </div>
              <button ref={close} type="button" className="ghost" onClick={() => setOpen(null)} aria-label="Fechar"><Icon name="plus" size={18} /></button>
            </header>
            {node.people.length ? (
              <ul>
                {node.people.map((person) => (
                  <li key={person.id}>
                    <div className="flow-person">
                      <b>{person.href ? <Link href={person.href}>{person.title}</Link> : person.title}</b>
                      <span className={person.live ? "is-live" : "muted"}>{person.when}</span>
                    </div>
                    {person.detail || person.mail ? (
                      <p className="muted small">{person.mail ? <a href={`mailto:${person.mail}`}>{person.mail}</a> : null}{person.mail && person.detail ? " · " : ""}{person.detail}</p>
                    ) : null}
                    {person.trail ? <ol className="flow-trail">{person.trail.map((step, i) => <li key={i}>{step}</li>)}</ol> : null}
                  </li>
                ))}
                {node.n > node.people.length ? <li className="muted small">e mais {node.n - node.people.length}</li> : null}
              </ul>
            ) : <p className="muted small">Ninguém nesta etapa.</p>}
          </aside>
        </>
      ) : null}
    </div>
  );
}
