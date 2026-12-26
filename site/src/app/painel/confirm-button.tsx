"use client";

/** A submit button that asks first, for what cannot be undone or takes a customer's access away. */
export function ConfirmButton({ message, ...props }: { message: string } & React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return <button type="submit" {...props} onClick={(event) => { if (!window.confirm(message)) event.preventDefault(); }} />;
}
