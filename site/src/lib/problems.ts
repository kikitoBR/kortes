// Everything that went wrong, for Painel → Problemas: the APIs of transcription, the site itself, what the app
// could not do through them, and the videos that failed (cut_jobs.error). One card per cause, never a log.

import type postgres from "postgres";
import { db } from "./db";

export type ProblemInput = { code: string; message?: string; provider?: string; keyId?: string | null; accountId?: string | null };

/** Never throws: writing a problem down must not make another one. */
export async function recordProblem(sql: postgres.Sql, problem: ProblemInput) {
  try {
    const { code, message = "", provider = "", keyId = null, accountId = null } = problem;
    const text = message.replace(/\b(gsk|ks|kl|org)_[\w-]+/g, "…").slice(0, 500);
    // A long video asks many times: the same trouble of the same customer counts once every 10 min.
    await sql`
      INSERT INTO problems (code, message, provider, key_id, account_id)
      SELECT ${code}, ${text}, ${provider}, ${keyId}::uuid, ${accountId}::uuid
      WHERE NOT EXISTS (SELECT 1 FROM problems WHERE code = ${code} AND provider = ${provider}
        AND key_id IS NOT DISTINCT FROM ${keyId}::uuid AND account_id IS NOT DISTINCT FROM ${accountId}::uuid
        AND message = ${text} AND created_at > now() - interval '10 minutes')`;
    if (Math.random() < 0.02) await sql`DELETE FROM problems WHERE created_at < now() - interval '30 days'`;
  } catch (error) {
    console.error("[kortes] problema não registrado", error instanceof Error ? error.message : error);
  }
}

/** The same, for places without a connection at hand. */
export async function noteProblem(code: string, message: string, accountId: string | null = null) {
  try {
    await recordProblem(await db(), { code, message, accountId });
  } catch (error) {
    console.error("[kortes] problema não registrado", error instanceof Error ? error.message : error);
  }
}

type Meaning = { title: string; effect: string; action: string; tone: "danger" | "warn" | "" };

/** What each cause means, what the customer noticed and what the owner can do. "" = expected, just good to know. */
const MEANINGS: Record<string, Meaning> = {
  no_credit: { title: "Conta sem crédito", effect: "O Kortes passou para a próxima API.", action: "Ponha crédito na conta e marque isso em APIs → Editar.", tone: "danger" },
  invalid: { title: "Chave recusada", effect: "O Kortes passou para a próxima API.", action: "Confira se a chave foi apagada ou trocada. Se foi, apague do painel e conecte a nova.", tone: "danger" },
  error: { title: "API fora do ar ou com falha", effect: "O Kortes passou para a próxima API.", action: "Costuma voltar sozinha. Se continuar, use Testar em APIs.", tone: "warn" },
  audio: { title: "API não aceitou o áudio", effect: "O Kortes tentou o outro serviço.", action: "Se repetir com vários clientes, veja o detalhe: pode ser algo a corrigir no Kortes.", tone: "warn" },
  failed: { title: "Transcrição falhou no meio", effect: "O Kortes tentou o outro serviço.", action: "Se repetir com vários clientes, veja o detalhe.", tone: "warn" },
  limit: { title: "Limite da conta atingido", effect: "O Kortes passou para a próxima API.", action: "Normal, volta sozinha. Se acontecer todo dia, conecte outra conta ou aumente o limite.", tone: "" },
  no_capacity: { title: "Nenhuma API disponível", effect: "O vídeo foi transcrito no PC do cliente, mais devagar.", action: "Conecte mais uma conta ou ponha crédito.", tone: "danger" },
  daily_limit: { title: "Cliente passou do limite do dia", effect: "O resto foi transcrito no PC do cliente.", action: "Se for um cliente Pro de verdade, aumente as horas em APIs → Regras.", tone: "" },
  unreachable: { title: "O app não conseguiu falar com o site", effect: "O vídeo foi transcrito no PC do cliente.", action: "Se for um cliente só, deve ser a internet dele. Se forem vários, o site pode ter caído.", tone: "warn" },
  slow: { title: "Transcrição demorou demais", effect: "Essa parte foi feita no PC do cliente.", action: "A API estava lenta ou com fila. Conectar outra conta ajuda.", tone: "warn" },
  app: { title: "Erro no app ao transcrever", effect: "Essa parte foi feita no PC do cliente.", action: "Veja o detalhe.", tone: "warn" },
  editor: { title: "Editor falhou no PC do cliente", effect: "O corte não abriu, não exportou ou não juntou no editor. A edição do cliente continua salva.", action: "Veja o detalhe. Se repetir com vários clientes, precisa de correção no Kortes.", tone: "danger" },
  restart: { title: "Uma parte do app parou e religou sozinha", effect: "O Kortes continuou o que estava fazendo.", action: "Veja o detalhe. Se repetir com o mesmo cliente, pode ser falta de memória ou antivírus.", tone: "warn" },
  server: { title: "Erro no site", effect: "Um pedido do app ou uma página do site falhou.", action: "Veja o detalhe. Se continuar, precisa de correção.", tone: "danger" },
  mail: { title: "E-mail não enviado", effect: "O cliente não recebeu o e-mail.", action: "Confira o envio de e-mails do site e fale com o cliente, se precisar.", tone: "danger" },
  payment: { title: "Pagamento não liberou o plano", effect: "A Kirvano avisou, mas o site não conseguiu aplicar.", action: "Veja em Pagamentos e, se for uma compra de verdade, libere o plano em Clientes.", tone: "danger" },
  license: { title: "Servidor de licenças não respondeu", effect: "O plano mudou no site, mas ainda não na licença do cliente.", action: "O site tenta de novo quando o cliente abre o app. Se continuar, confira o servidor de licenças.", tone: "warn" },
  video: { title: "Vídeo ou live falhou", effect: "O cliente ficou sem os cortes, ou só com parte deles.", action: "Veja o motivo no detalhe e, se precisar, fale com o cliente.", tone: "danger" },
};
export const meaningOf = (code: string): Meaning => MEANINGS[code] ?? MEANINGS.server;
/** Causes that solve themselves: listed, but not counted in the menu. */
const EXPECTED = Object.keys(MEANINGS).filter((code) => !MEANINGS[code].tone);

export type ProblemGroup = {
  code: string;
  provider: string;
  key_label: string | null;
  key_email: string | null;
  times: number;
  last_at: Date;
  fresh: boolean;
  messages: string[];
  customers: { id: string; email: string }[];
};

/** The causes of the last `days` days, the most recent first. */
export async function problemGroups(sql: postgres.Sql, days: number): Promise<ProblemGroup[]> {
  return sql<ProblemGroup[]>`
    WITH rows AS (
      SELECT code, message, provider, key_id, account_id, created_at FROM problems WHERE created_at > now() - ${days} * interval '1 day'
      UNION ALL
      SELECT 'video', CASE WHEN title <> '' THEN title || ': ' ELSE '' END || error, '', NULL, account_id, COALESCE(finished_at, created_at)
      FROM cut_jobs WHERE error <> '' AND COALESCE(finished_at, created_at) > now() - ${days} * interval '1 day'
    )
    SELECT r.code, r.provider, k.label AS key_label, k.email AS key_email, count(*)::int AS times, max(r.created_at) AS last_at,
      max(r.created_at) > COALESCE((SELECT seen_at FROM problems_seen WHERE id = 1), '-infinity') AS fresh,
      (array_agg(DISTINCT r.message) FILTER (WHERE r.message <> ''))[1:6] AS messages,
      COALESCE(jsonb_agg(DISTINCT jsonb_build_object('id', a.id, 'email', a.email)) FILTER (WHERE a.id IS NOT NULL), '[]'::jsonb) AS customers
    FROM rows r LEFT JOIN speech_keys k ON k.id = r.key_id LEFT JOIN accounts a ON a.id = r.account_id
    GROUP BY r.code, r.provider, k.id, k.label, k.email ORDER BY last_at DESC`;
}

/** How many causes are new since the owner last looked (the menu's counter). */
export async function newProblems(sql: postgres.Sql): Promise<number> {
  const [row] = await sql<{ n: number }[]>`
    WITH seen AS (SELECT GREATEST(COALESCE((SELECT seen_at FROM problems_seen WHERE id = 1), '-infinity'), now() - interval '7 days') AS at)
    SELECT ((SELECT count(DISTINCT (code, provider, key_id)) FROM problems, seen WHERE created_at > seen.at AND code <> ALL(${EXPECTED}))
      + (SELECT count(*) FROM (SELECT 1 FROM cut_jobs, seen WHERE error <> '' AND COALESCE(finished_at, created_at) > seen.at LIMIT 1) v))::int AS n`;
  return row?.n ?? 0;
}
