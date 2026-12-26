import type { Metadata, Viewport } from "next";
import "./globals.css";
import { geist, syne } from "./fonts";
import { SITE_URL } from "./seo";
import { SiteTracking } from "./tracking";

// Icons (favicon.ico, icon.png, apple-icon.png) and the share picture come from the files in this folder.
export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: { default: "Kortes", template: "%s · Kortes" },
  description: "Cortes de lives e vídeos com IA, feitos no seu computador.",
  applicationName: "Kortes",
  formatDetection: { telephone: false, email: false, address: false },
  robots: { index: true, follow: true, googleBot: { index: true, follow: true, "max-image-preview": "large", "max-snippet": -1, "max-video-preview": -1 } },
  // The code Google Search Console gives ("Tag HTML"), if the domain is verified that way.
  ...(process.env.GOOGLE_SITE_VERIFICATION ? { verification: { google: process.env.GOOGLE_SITE_VERIFICATION } } : {}),
};

export const viewport: Viewport = { themeColor: "#fbf8f4" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="pt-BR" className={`${syne.variable} ${geist.variable}`}>
      <body>
        {children}
        <SiteTracking metaPixel={process.env.META_PIXEL_ID?.trim()} tiktokPixel={process.env.TIKTOK_PIXEL_ID?.trim()} />
      </body>
    </html>
  );
}
