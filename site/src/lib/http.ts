import { after, NextResponse } from "next/server";
import { AccountError } from "./accounts";
import { LicenseError } from "./license";
import { noteProblem } from "./problems";

export function json(data: unknown, status = 200, headers: Record<string, string> = {}) {
  return NextResponse.json(data, { status, headers });
}

export function errorResponse(error: unknown) {
  if (error instanceof LicenseError) return json({ detail: error.message }, error.status);
  if (error instanceof AccountError) return json({ detail: error.message, code: error.code }, error.status);
  console.error(error);
  after(() => noteProblem("server", error instanceof Error ? error.message : String(error)));
  return json({ detail: "Erro no servidor do Kortes. Tente de novo em instantes." }, 500);
}
