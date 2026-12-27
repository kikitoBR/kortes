// Transcription for the app through the owner's own accounts: the audio comes here in short parts and goes
// to AssemblyAI or Groq with a key kept in the database (Painel → APIs). The keys never reach a customer's
// PC. With no key able to take a part, the app transcribes it on the customer's computer.

import { createCipheriv, createDecipheriv, createHash, randomBytes } from "node:crypto";
import type postgres from "postgres";

import { AccountError, isPro, sha256, type Account } from "./accounts";
import { alertOwner } from "./notify";
import { recordProblem } from "./problems";

export const PROVIDERS = ["assemblyai", "groq"] as const;
export type Provider = (typeof PROVIDERS)[number];
export const PROVIDER_LABELS: Record<Provider, string> = { assemblyai: "AssemblyAI", groq: "Groq" };
export const isProvider = (value: unknown): value is Provider => PROVIDERS.includes(value as Provider);

/** US$ per hour of audio, AssemblyAI with speakers told apart (assemblyai.com/pricing and console.groq.com/docs/speech-to-text, Dec 2026). */
export const PRICE_PER_HOUR: Record<Provider, number> = { assemblyai: 0.23, groq: 0.04 };
/** Groq's base limits in its docs; its answers correct them (learnLimits) and the panel can change them. */
export const GROQ_LIMITS = { hour: 1800, day: 7200, requests: 100 };
/** Parts AssemblyAI works on at once for a free account; past it they wait in line (docs: rate limits). */
export const ASSEMBLYAI_PARALLEL = 5;
const GROQ_MODEL = "whisper-large-v3-turbo";
// The older model behind it covers the languages the new one does not.
const ASSEMBLYAI_MODELS = ["assemblyai-stt-3-7", "universal-2"];
const GROQ_URL = () => process.env.GROQ_BASE_URL || "https://api.groq.com/openai/v1";
const ASSEMBLYAI_URL = () => process.env.ASSEMBLYAI_BASE_URL || "https://api.assemblyai.com/v2";

/** Vercel refuses bodies over 4.5 MB; a part of the app is under 2 MB. */
export const MAX_AUDIO_BYTES = 4_400_000;
export const MAX_PART_SECONDS = 900;
/** Groq charges at least this much per request; everything is counted the same way. */
const MIN_SECONDS = 10;
/** All the tries of one request must end before the function's 60 s do. */
const TOTAL_MS = 52_000;

export type KeyStatus = "ok" | "limit" | "no_credit" | "invalid" | "error";
export type SpeechKey = {
  id: string;
  provider: Provider;
  label: string;
  /** The e-mail the account was opened with, so the owner knows where to sign in. */
  email: string;
  secret: string;
  hint: string;
  active: boolean;
  status: KeyStatus;
  detail: string;
  retry_at: Date | null;
  hour_limit: number | null;
  day_limit: number | null;
  request_limit: number | null;
  parallel_limit: number | null;
  credit_usd: number | null;
  credit_from: Date;
  last_used_at: Date | null;
  created_at: Date;
};
export type KeyUsage = { hour_seconds: number; day_seconds: number; day_requests: number; credit_seconds: number; working: number };
export type SpeechSettings = { enabled: boolean; first: Provider; free_hours: number; pro_hours: number; speakers: boolean };

export type Word = { word: string; start: number; end: number; probability: number; speaker?: string | null };
export type Segment = { start: number; end: number; text: string; no_speech_prob: number; avg_logprob: number; words: Word[] };
export type SpeechResult = { status: "done"; segments: Segment[]; language: string | null } | { status: "working"; id: string };

// ---------------------------------------------------------------- the keys at rest
function cipherKey(): Buffer {
  const secret = process.env.SPEECH_KEYS_SECRET || process.env.LICENSE_ADMIN_TOKEN || process.env.ADMIN_PASSWORD || "";
  if (!secret) throw new AccountError("Defina SPEECH_KEYS_SECRET na Vercel para guardar chaves.", 500, "no_secret");
  return createHash("sha256").update(`kortes-apis:${secret}`).digest();
}

export function sealKey(value: string): string {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", cipherKey(), iv);
  const data = Buffer.concat([cipher.update(value, "utf8"), cipher.final()]);
  return [iv, cipher.getAuthTag(), data].map((part) => part.toString("base64url")).join(".");
}

export function openKey(sealed: string): string | null {
  try {
    const [iv, tag, data] = sealed.split(".").map((part) => Buffer.from(part, "base64url"));
    const decipher = createDecipheriv("aes-256-gcm", cipherKey(), iv);
    decipher.setAuthTag(tag);
    return Buffer.concat([decipher.update(data), decipher.final()]).toString("utf8");
  } catch {
    return null; // the secret changed: the key has to be pasted again
  }
}

// ---------------------------------------------------------------- what the panel and the choice read
export async function speechSettings(sql: postgres.Sql): Promise<SpeechSettings> {
  const [row] = await sql<SpeechSettings[]>`
    SELECT enabled, first, free_hours::float8 AS free_hours, pro_hours::float8 AS pro_hours, speakers FROM speech_settings WHERE id = 1`;
  return row ?? { enabled: true, first: "assemblyai", free_hours: 3, pro_hours: 12, speakers: true };
}

export async function speechKeys(sql: postgres.Sql): Promise<(SpeechKey & KeyUsage)[]> {
  return sql<(SpeechKey & KeyUsage)[]>`
    SELECT k.*, k.credit_usd::float8 AS credit_usd, u.* FROM speech_keys k CROSS JOIN LATERAL (
      SELECT
        COALESCE(sum(j.seconds) FILTER (WHERE j.created_at > now() - interval '1 hour'), 0)::float8 AS hour_seconds,
        COALESCE(sum(j.seconds) FILTER (WHERE j.created_at > now() - interval '1 day'), 0)::float8 AS day_seconds,
        count(*) FILTER (WHERE j.created_at > now() - interval '1 day')::int AS day_requests,
        COALESCE(sum(j.seconds) FILTER (WHERE j.created_at >= k.credit_from), 0)::float8 AS credit_seconds,
        count(*) FILTER (WHERE j.status = 'working' AND j.created_at > now() - interval '10 minutes')::int AS working
      FROM speech_jobs j WHERE j.key_id = k.id AND j.status <> 'error'
    ) u
    ORDER BY k.provider, k.created_at`;
}

/** Whether this key can take `seconds` more right now. A credit that only looks spent is still tried. */
export function canTake(key: SpeechKey & KeyUsage, seconds: number, now = Date.now()): boolean {
  if (!key.active || key.status === "invalid" || key.status === "no_credit") return false;
  if (key.retry_at && new Date(key.retry_at).getTime() > now) return false;
  if (key.hour_limit && key.hour_seconds + seconds > key.hour_limit) return false;
  if (key.day_limit && key.day_seconds + seconds > key.day_limit) return false;
  if (key.request_limit && key.day_requests + 1 > key.request_limit) return false;
  if (key.parallel_limit && key.working + 1 > key.parallel_limit) return false;
  return true;
}

/**
 * The keys to try, in order: the preferred provider first. AssemblyAI accounts are used up one at a time
 * (oldest first, moving on while one is as busy as its account allows); Groq's take turns, because their limits come back every hour and day.
 */
export function inOrder<K extends SpeechKey & KeyUsage>(keys: K[], first: Provider, seconds: number, skip: Provider[] = []): K[] {
  const usable = keys.filter((key) => !skip.includes(key.provider) && canTake(key, seconds));
  const rank = (key: K) => (key.provider === first ? 0 : 1);
  return usable.sort((a, b) =>
    rank(a) - rank(b) ||
    (a.provider === "groq" ? a.hour_seconds - b.hour_seconds : 0) ||
    new Date(a.created_at).getTime() - new Date(b.created_at).getTime());
}

// ---------------------------------------------------------------- a customer's share
/** Seconds this customer may still send today (per account and per PC, so a second account gets nothing new). */
export async function secondsLeft(sql: postgres.Sql, account: Account, device: string, settings: SpeechSettings): Promise<number> {
  const hours = isPro(account) ? settings.pro_hours : settings.free_hours;
  const [{ used }] = await sql<{ used: number }[]>`
    SELECT COALESCE(sum(seconds), 0)::float8 AS used FROM speech_jobs
    WHERE created_at > now() - interval '1 day' AND status <> 'error'
      AND (account_id = ${account.id} OR (device = ${device} AND device <> ''))`;
  return hours * 3600 - used;
}

export async function isAvailable(sql: postgres.Sql, account: Account, device: string): Promise<boolean> {
  const settings = await speechSettings(sql);
  if (!settings.enabled) return false;
  if (!inOrder(await speechKeys(sql), settings.first, MIN_SECONDS).length) return false;
  return (await secondsLeft(sql, account, device, settings)) >= MIN_SECONDS;
}

// ---------------------------------------------------------------- transcribing
/** What a provider answered when it did not transcribe: the key's fault (status) or this audio's (null). */
class ProviderError extends Error {
  constructor(message: string, public status: KeyStatus | null, public retrySeconds = 0, public limits: Partial<typeof GROQ_LIMITS> = {}) {
    super(message);
  }
}

const NO_CREDIT = /balance|insufficient|top.?up|out of credit|credits? (?:exhausted|used)|add funds|billing|payment/i;

/** "2m59.56s", "7.66s", "1h2m" or a plain number, in seconds. */
export function retryAfter(value: string | null): number {
  if (!value) return 0;
  if (/^[\d.]+$/.test(value)) return Number(value);
  const units: Record<string, number> = { h: 3600, m: 60, s: 1, ms: 0.001 };
  return [...value.matchAll(/([\d.]+)(ms|h|m|s)/g)].reduce((total, [, n, unit]) => total + Number(n) * units[unit], 0);
}

/** Groq says its real limit when one is reached ("... audio per hour (ASPH): Limit 7200, Used 7182"). */
export function limitsFrom(message: string): Partial<typeof GROQ_LIMITS> {
  const audio = /audio per (hour|day)[^:]*:\s*Limit (\d+)/i.exec(message);
  if (audio) return { [audio[1].toLowerCase()]: Number(audio[2]) };
  const requests = /requests per day[^:]*:\s*Limit (\d+)/i.exec(message);
  return requests ? { requests: Number(requests[1]) } : {};
}

async function refused(response: Response): Promise<ProviderError> {
  const raw = (await response.text().catch(() => "")).slice(0, 2000);
  let message = raw;
  try {
    const body = JSON.parse(raw) as { error?: { message?: string } | string };
    message = typeof body.error === "string" ? body.error : body.error?.message || raw;
  } catch { /* plain text */ }
  // Never keep the organization's id or a piece of the key.
  message = message.replace(/\b(org|gsk|project)_\w+/g, "…").slice(0, 300) || `HTTP ${response.status}`;
  if (response.status === 402 || (response.status < 500 && response.status !== 429 && NO_CREDIT.test(message))) return new ProviderError(message, "no_credit");
  if (response.status === 401) return new ProviderError(message, "invalid");
  if (response.status === 403) return new ProviderError(message, "error", 300); // AssemblyAI: too many requests in 5 min
  if (response.status === 429) {
    const wait = retryAfter(response.headers.get("retry-after")) || retryAfter(/try again in ([\dhms.]+)/i.exec(message)?.[1] ?? null);
    return new ProviderError(message, "limit", Math.min(86_400, Math.max(5, wait || 60)), limitsFrom(message));
  }
  if (response.status >= 500) return new ProviderError(message, "error", 60);
  return new ProviderError(message, null);
}

async function call(url: string, init: RequestInit, timeoutMs: number): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(url, { ...init, cache: "no-store", signal: AbortSignal.timeout(Math.max(1000, timeoutMs)) });
  } catch (error) {
    throw new ProviderError(error instanceof Error && error.name === "TimeoutError" ? "Não respondeu a tempo." : "Sem resposta.", "error", 60);
  }
  if (!response.ok) throw await refused(response);
  return response;
}

const plain = (value: string) => value.toLowerCase().normalize("NFD").replace(/[^\p{L}\p{N}]/gu, "");
const num = (value: unknown, fallback = 0) => (Number.isFinite(Number(value)) ? Number(value) : fallback);

/** Words with no lines of their own: a line ends with the sentence, at a pause or when it gets long. */
export function linesFrom(words: Word[]): Segment[] {
  const lines: Word[][] = [];
  let line: Word[] = [];
  words.forEach((word, i) => {
    line.push(word);
    const next = words[i + 1];
    if (!next || /[.!?…]["”')]?$/.test(word.word) || next.start - word.end > 0.8 || next.speaker !== word.speaker || line.length >= 30) {
      lines.push(line);
      line = [];
    }
  });
  return lines.map((w) => ({ start: w[0].start, end: w[w.length - 1].end, text: w.map((x) => x.word).join(" "), no_speech_prob: 0, avg_logprob: 0, words: w }));
}

type GroqBody = {
  language?: string;
  duration?: number;
  words?: { word?: string; start?: number; end?: number }[];
  segments?: { start?: number; end?: number; text?: string; no_speech_prob?: number; avg_logprob?: number }[];
};

/** Groq's timed words come without punctuation: it is taken from the lines' text, word by word. */
export function groqSegments(body: GroqBody): Segment[] {
  const words: Word[] = (body.words ?? [])
    .map((w) => ({ word: String(w.word ?? "").trim(), start: num(w.start), end: Math.max(num(w.start), num(w.end)), probability: 1 }))
    .filter((w) => w.word);
  const segments = (body.segments ?? []).map((s) => ({
    start: num(s.start), end: num(s.end), text: String(s.text ?? "").trim(),
    no_speech_prob: num(s.no_speech_prob), avg_logprob: num(s.avg_logprob), words: [] as Word[],
  }));
  if (!words.length) return [];
  if (!segments.length) return linesFrom(words);
  const tokens = segments.flatMap((segment, index) => segment.text.split(/\s+/).filter((t) => plain(t)).map((text) => ({ text, index })));
  let at = 0;
  let index = 0;
  for (const word of words) {
    const near = tokens.slice(at, at + 6).findIndex((token) => plain(token.text) === plain(word.word));
    if (near >= 0) {
      word.word = tokens[at + near].text;
      index = tokens[at + near].index;
      at += near + 1;
    } else {
      // A word the lines write another way: keep it, and its line comes from the clock.
      while (index < segments.length - 1 && word.start >= segments[index].end) index += 1;
    }
    segments[index].words.push(word);
  }
  return segments.filter((segment) => segment.words.length);
}

type Audio = { bytes: ArrayBuffer; type: string; language: string; speakers: boolean };
type Attempt = { segments: Segment[]; language: string | null; seconds: number; requests?: number } | { remoteId: string };

async function withGroq(key: string, audio: Audio, timeoutMs: number): Promise<Attempt> {
  const form = new FormData();
  form.set("file", new Blob([audio.bytes], { type: audio.type }), "audio.mp3");
  form.set("model", GROQ_MODEL);
  form.set("response_format", "verbose_json");
  form.append("timestamp_granularities[]", "word");
  form.append("timestamp_granularities[]", "segment");
  form.set("temperature", "0");
  if (audio.language) form.set("language", audio.language);
  if (audio.language === "pt") form.set("prompt", "Transcrição em português do Brasil, com pontuação: vírgulas, pontos e interrogações.");
  const response = await call(`${GROQ_URL()}/audio/transcriptions`, { method: "POST", headers: { Authorization: `Bearer ${key}` }, body: form }, timeoutMs);
  const body = (await response.json()) as GroqBody;
  const requests = Number(response.headers.get("x-ratelimit-limit-requests")) || undefined;
  return { segments: groqSegments(body), language: audio.language || body.language || null, seconds: num(body.duration), requests };
}

async function withAssemblyAi(key: string, audio: Audio, timeoutMs: number): Promise<Attempt> {
  const until = Date.now() + timeoutMs;
  const uploaded = await call(`${ASSEMBLYAI_URL()}/upload`, {
    method: "POST", headers: { authorization: key, "content-type": "application/octet-stream" }, body: audio.bytes,
  }, timeoutMs);
  const { upload_url } = (await uploaded.json()) as { upload_url: string };
  const response = await call(`${ASSEMBLYAI_URL()}/transcript`, {
    method: "POST",
    headers: { authorization: key, "content-type": "application/json" },
    body: JSON.stringify({
      audio_url: upload_url,
      speech_models: ASSEMBLYAI_MODELS,
      ...(audio.language ? { language_code: audio.language } : { language_detection: true }),
      punctuate: true,
      format_text: true,
      disfluencies: false,
      speaker_labels: audio.speakers,
    }),
  }, until - Date.now());
  return { remoteId: ((await response.json()) as { id: string }).id };
}

/** Marks what happened to the key, and tells the owner when it needs them. */
async function markKey(sql: postgres.Sql, key: SpeechKey, error: ProviderError) {
  if (!error.status) return;
  const { hour, day, requests } = error.limits;
  const [before] = await sql<{ status: KeyStatus }[]>`SELECT status FROM speech_keys WHERE id = ${key.id}`;
  await sql`
    UPDATE speech_keys SET status = ${error.status}, detail = ${error.message},
      retry_at = ${error.retrySeconds ? new Date(Date.now() + error.retrySeconds * 1000) : null},
      hour_limit = COALESCE(${hour ?? null}, hour_limit), day_limit = COALESCE(${day ?? null}, day_limit),
      request_limit = COALESCE(${requests ?? null}, request_limit)
    WHERE id = ${key.id}`;
  if ((error.status === "no_credit" || error.status === "invalid") && before?.status !== error.status) {
    await alertOwner(`API ${PROVIDER_LABELS[key.provider]} "${key.label}"${key.email ? ` (${key.email})` : ""} ${error.status === "no_credit" ? "ficou sem crédito" : "teve a chave recusada"}. Veja em Painel → APIs.`);
  }
}

async function markWorking(sql: postgres.Sql, key: SpeechKey, requests?: number) {
  await sql`
    UPDATE speech_keys SET status = 'ok', detail = '', retry_at = NULL, last_used_at = now(),
      request_limit = CASE WHEN request_limit IS NULL THEN NULL ELSE COALESCE(${requests ?? null}, request_limit) END
    WHERE id = ${key.id}`;
}

/** One part of a customer's audio, through the first key that takes it. */
export async function transcribePart(
  sql: postgres.Sql, account: Account, device: string, audio: Audio, seconds: number, skip: Provider[],
): Promise<SpeechResult> {
  const until = Date.now() + TOTAL_MS;
  const none = new AccountError("Nenhuma API de transcrição disponível agora.", 503, "no_capacity");
  const settings = await speechSettings(sql);
  if (!settings.enabled) throw none; // the owner's choice, not a problem
  audio = { ...audio, speakers: audio.speakers && settings.speakers };
  const cost = Math.max(MIN_SECONDS, seconds);
  if ((await secondsLeft(sql, account, device, settings)) < cost) {
    await recordProblem(sql, { code: "daily_limit", accountId: account.id });
    throw new AccountError("O limite de transcrição de hoje acabou.", 429, "daily_limit");
  }
  const refusedBy = new Set<Provider>(); // this audio, not the key: the provider's other keys would say the same
  for (const key of inOrder(await speechKeys(sql), settings.first, cost, skip)) {
    if (refusedBy.has(key.provider)) continue;
    if (until - Date.now() < 8000) break;
    const secret = openKey(key.secret);
    if (!secret) {
      await markKey(sql, key, new ProviderError("Não deu para ler esta chave guardada. Apague e cole de novo.", "invalid"));
      continue;
    }
    // Counted before the call, so parts sent together see each other.
    const [job] = await sql<{ id: string }[]>`
      INSERT INTO speech_jobs (key_id, provider, account_id, device, seconds)
      VALUES (${key.id}, ${key.provider}, ${account.id}, ${device}, ${cost}) RETURNING id`;
    try {
      const result = await (key.provider === "groq" ? withGroq : withAssemblyAi)(secret, audio, until - Date.now());
      if ("remoteId" in result) {
        await sql`UPDATE speech_jobs SET remote_id = ${result.remoteId} WHERE id = ${job.id}`;
        await markWorking(sql, key);
        return { status: "working", id: job.id };
      }
      await sql`UPDATE speech_jobs SET status = 'done', finished_at = now(), seconds = ${Math.max(MIN_SECONDS, result.seconds || cost)} WHERE id = ${job.id}`;
      await markWorking(sql, key, result.requests);
      return { status: "done", segments: result.segments, language: result.language };
    } catch (error) {
      const problem = error instanceof ProviderError ? error : new ProviderError("Resposta inesperada.", "error", 60);
      console.error(`[kortes] ${key.provider} (${key.id}): ${problem.message}`);
      await sql`UPDATE speech_jobs SET status = 'error', finished_at = now(), error = ${problem.message} WHERE id = ${job.id}`;
      await markKey(sql, key, problem);
      await recordProblem(sql, { code: problem.status ?? "audio", message: problem.message, provider: key.provider, keyId: key.id, accountId: account.id });
      if (!problem.status) refusedBy.add(key.provider);
    }
  }
  // Nothing connected yet is how the panel starts, not a problem.
  const [{ n }] = await sql<{ n: number }[]>`SELECT count(*)::int AS n FROM speech_keys WHERE active`;
  if (n) await recordProblem(sql, { code: "no_capacity", accountId: account.id });
  throw none;
}

/** AssemblyAI works on its own time: the app asks until it is ready. */
export async function readPart(sql: postgres.Sql, account: Account, jobId: string): Promise<SpeechResult> {
  const [job] = await sql<{ id: string; remote_id: string; key_id: string | null; status: string }[]>`
    SELECT id, remote_id, key_id, status FROM speech_jobs WHERE id = ${jobId} AND account_id = ${account.id}`;
  const [key] = job?.key_id ? await sql<SpeechKey[]>`SELECT * FROM speech_keys WHERE id = ${job.key_id}` : [];
  const secret = key && openKey(key.secret);
  if (!job?.remote_id || !secret || job.status === "error") throw new AccountError("Transcrição não encontrada.", 404, "not_found");
  let body: { status?: string; error?: string; language_code?: string; audio_duration?: number; words?: { text?: string; start?: number; end?: number; confidence?: number; speaker?: string | null }[] };
  try {
    const response = await call(`${ASSEMBLYAI_URL()}/transcript/${encodeURIComponent(job.remote_id)}`, { headers: { authorization: secret } }, 20_000);
    body = await response.json();
  } catch (error) {
    // A hiccup while asking is not a failed transcription: the app asks again.
    await recordProblem(sql, { code: "error", message: `Ao pedir o resultado: ${error instanceof Error ? error.message : error}`, provider: "assemblyai", keyId: job.key_id, accountId: account.id });
    return { status: "working", id: job.id };
  }
  if (body.status === "error") {
    await sql`UPDATE speech_jobs SET status = 'error', finished_at = now(), error = ${String(body.error ?? "").slice(0, 300)} WHERE id = ${job.id}`;
    await recordProblem(sql, { code: "failed", message: String(body.error ?? ""), provider: "assemblyai", keyId: job.key_id, accountId: account.id });
    throw new AccountError("A transcrição falhou.", 502, "failed");
  }
  if (body.status !== "completed") return { status: "working", id: job.id };
  await sql`
    UPDATE speech_jobs SET status = 'done', finished_at = COALESCE(finished_at, now()), seconds = GREATEST(${MIN_SECONDS}, COALESCE(${body.audio_duration ?? null}::float8, seconds))
    WHERE id = ${job.id}`;
  const words = (body.words ?? [])
    .map((w) => ({ word: String(w.text ?? "").trim(), start: num(w.start) / 1000, end: num(w.end) / 1000, probability: num(w.confidence, 1), speaker: w.speaker ?? null }))
    .filter((w) => w.word);
  return { status: "done", segments: linesFrom(words), language: body.language_code ?? null };
}

/** The app has the text: AssemblyAI (which keeps it for 30 days) can forget it. */
export async function forgetPart(sql: postgres.Sql, account: Account, jobId: string) {
  const [job] = await sql<{ remote_id: string; secret: string | null }[]>`
    SELECT j.remote_id, k.secret FROM speech_jobs j LEFT JOIN speech_keys k ON k.id = j.key_id
    WHERE j.id = ${jobId} AND j.account_id = ${account.id} AND j.status = 'done'`;
  const secret = job?.secret && openKey(job.secret);
  if (!job?.remote_id || !secret) return;
  await call(`${ASSEMBLYAI_URL()}/transcript/${encodeURIComponent(job.remote_id)}`, { method: "DELETE", headers: { authorization: secret } }, 20_000).catch(() => {});
  await sql`UPDATE speech_jobs SET remote_id = '' WHERE id = ${jobId}`;
}

// ---------------------------------------------------------------- the panel
/** Asks the provider about a key without transcribing anything. */
export async function checkKey(provider: Provider, key: string): Promise<{ status: KeyStatus; detail: string }> {
  try {
    if (provider === "groq") await call(`${GROQ_URL()}/models`, { headers: { Authorization: `Bearer ${key}` } }, 15_000);
    else await call(`${ASSEMBLYAI_URL()}/transcript?limit=1`, { headers: { authorization: key } }, 15_000);
    return { status: "ok", detail: "" };
  } catch (error) {
    const problem = error as ProviderError;
    return { status: problem.status ?? "error", detail: problem.message };
  }
}

export async function addKey(sql: postgres.Sql, provider: Provider, label: string, email: string, key: string, creditUsd: number | null) {
  const limits = provider === "groq" ? GROQ_LIMITS : { hour: null, day: null, requests: null };
  const [row] = await sql`
    INSERT INTO speech_keys (provider, label, email, secret, fingerprint, hint, hour_limit, day_limit, request_limit, parallel_limit, credit_usd)
    VALUES (${provider}, ${label}, ${email}, ${sealKey(key)}, ${sha256(`${provider}:${key}`)}, ${key.slice(-4)},
      ${limits.hour}, ${limits.day}, ${limits.requests}, ${provider === "assemblyai" ? ASSEMBLYAI_PARALLEL : null}, ${creditUsd})
    ON CONFLICT (fingerprint) DO NOTHING RETURNING id`;
  return Boolean(row);
}
