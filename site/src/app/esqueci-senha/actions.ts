"use server";

import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { normalizeEmail, validEmail } from "@/lib/accounts";
import { db } from "@/lib/db";
import { requestPasswordReset } from "@/lib/password-reset";
import { clientIp } from "@/lib/rate-limit";

export async function requestReset(form: FormData) {
  const email = normalizeEmail(form.get("email"));
  if (validEmail(email)) await requestPasswordReset(await db(), email, clientIp(await headers()));
  redirect("/esqueci-senha?enviado=1");
}
