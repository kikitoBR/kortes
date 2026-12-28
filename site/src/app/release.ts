// The newest Kortes installer. Installers live in the public kikitoBR/kortes-releases
// (the code repo is private). The version and size written under the button are
// refreshed hourly; the button itself goes to /baixar, which looks at the moment of
// the click. If GitHub does not answer, it opens the releases page instead.

const REPO = "kikitoBR/kortes-releases";
const RELEASES = `https://github.com/${REPO}/releases/latest`;

export type Release = { version: string | null; sizeMb: number | null };

export async function latestRelease(): Promise<Release> {
  try {
    const response = await fetch(`https://api.github.com/repos/${REPO}/releases/latest`, {
      headers: { Accept: "application/vnd.github+json" },
      next: { revalidate: 3600 },
    });
    if (!response.ok) throw new Error(String(response.status));
    const data = (await response.json()) as {
      tag_name?: string;
      assets?: { name: string; size: number }[];
    };
    const exe = data.assets?.find((asset) => /^KortesSetup-.*\.exe$/.test(asset.name));
    if (!exe) throw new Error("no installer");
    return {
      version: data.tag_name?.replace(/^v/, "") ?? null,
      sizeMb: Math.round(exe.size / 1024 / 1024),
    };
  } catch {
    return { version: null, sizeMb: null };
  }
}

/** Where to download the newest installer from, read now from the file the app itself updates by
 * (it has no request limit, unlike GitHub's API). */
export async function newestInstaller(): Promise<string> {
  try {
    const response = await fetch(`${RELEASES}/download/latest.yml`, { cache: "no-store", signal: AbortSignal.timeout(5000) });
    const text = response.ok ? await response.text() : "";
    const version = /^version: (\d+\.\d+\.\d+)\s*$/m.exec(text)?.[1];
    const file = /^path: (KortesSetup-[\d.]+\.exe)\s*$/m.exec(text)?.[1];
    if (version && file) return `https://github.com/${REPO}/releases/download/v${version}/${file}`;
  } catch {
    // GitHub did not answer
  }
  return RELEASES;
}
