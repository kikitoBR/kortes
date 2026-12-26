"use client";

import { useFormStatus } from "react-dom";

/** A submit button that waits for the action, so a second click does nothing. */
export function SubmitButton({ children, disabled, ...props }: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  const { pending } = useFormStatus();
  return <button type="submit" {...props} disabled={disabled || pending}>{pending ? "Enviando…" : children}</button>;
}
