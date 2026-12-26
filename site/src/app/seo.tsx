import type { Metadata } from "next";

export const SITE_URL = "https://kortes.com.br";
export const SOCIAL = {
  instagram: "https://www.instagram.com/kortes.com.br/",
  tiktok: "https://www.tiktok.com/@kortes.com.br",
};

/** A public page's title, description, canonical address and share card (the picture is app/opengraph-image.jpg). */
export function pageMeta({ title, description, path, shareTitle }: {
  title: string;
  description: string;
  path: string;
  shareTitle?: string;
}): Metadata {
  const share = shareTitle ?? title;
  // Setting openGraph here would drop the folder's picture on every page but the home.
  const images = [{ url: "/opengraph-image.jpg", width: 1600, height: 840, alt: "Kortes: corte a live enquanto ela acontece. Twitch, Kick e YouTube, IA inclusa." }];
  return {
    title: { absolute: title },
    description,
    alternates: { canonical: path },
    openGraph: { type: "website", url: path, siteName: "Kortes", locale: "pt_BR", title: share, description, images },
    twitter: { card: "summary_large_image", title: share, description, images },
  };
}

const offer = (name: string, price: string, extra: object = {}) => ({
  "@type": "Offer", name, price, priceCurrency: "BRL", availability: "https://schema.org/InStock", url: `${SITE_URL}/planos`, ...extra,
});
const monthly = (price: string, unit: "MON" | "ANN") => ({
  priceSpecification: { "@type": "UnitPriceSpecification", price, priceCurrency: "BRL", billingDuration: 1, unitCode: unit },
});

/** Who makes Kortes and the site itself. */
export const ORGANIZATION = {
  "@type": "Organization",
  "@id": `${SITE_URL}/#empresa`,
  name: "Kortes",
  url: SITE_URL,
  logo: `${SITE_URL}/icon-512.png`,
  sameAs: Object.values(SOCIAL),
};
export const WEBSITE = {
  "@type": "WebSite",
  "@id": `${SITE_URL}/#site`,
  name: "Kortes",
  url: SITE_URL,
  inLanguage: "pt-BR",
  publisher: { "@id": ORGANIZATION["@id"] },
};
/** The app and its prices. They must match the plans in pricing.tsx. */
export const softwareApp = (description: string, version?: string | null) => ({
  "@type": "SoftwareApplication",
  "@id": `${SITE_URL}/#app`,
  name: "Kortes",
  operatingSystem: "Windows 10, Windows 11",
  applicationCategory: "MultimediaApplication",
  description,
  url: SITE_URL,
  image: `${SITE_URL}/icon-512.png`,
  inLanguage: "pt-BR",
  publisher: { "@id": ORGANIZATION["@id"] },
  ...(version ? { softwareVersion: version } : {}),
  offers: [
    offer("Grátis", "0"),
    offer("Pro mensal", "49.90", monthly("49.90", "MON")),
    offer("Pro anual", "397.00", monthly("397.00", "ANN")),
  ],
});

/** What Google reads about the page (schema.org). */
export function JsonLd({ graph }: { graph: object[] }) {
  const text = JSON.stringify({ "@context": "https://schema.org", "@graph": graph }).replace(/</g, "\\u003c");
  return <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: text }} />;
}
