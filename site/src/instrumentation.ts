// Errors nobody caught, in any page, action or route: written down for Painel → Problemas.

export async function onRequestError(error: unknown, request: { path: string; method: string }) {
  // The import must stay inside this `if`: the build for the middleware (edge) then leaves the database out.
  if (process.env.NEXT_RUNTIME === "nodejs") {
    const { noteProblem } = await import("./lib/problems");
    await noteProblem("server", `${request.method} ${request.path.split("?")[0]}: ${error instanceof Error ? error.message : String(error)}`);
  }
}
