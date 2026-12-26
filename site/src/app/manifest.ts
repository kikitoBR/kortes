import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "Kortes",
    short_name: "Kortes",
    description: "Cortes de lives e vídeos com IA, enquanto a live acontece.",
    lang: "pt-BR",
    start_url: "/",
    display: "browser",
    background_color: "#fbf8f4",
    theme_color: "#fbf8f4",
    icons: [
      { src: "/icon-192.png", sizes: "192x192", type: "image/png" },
      { src: "/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
  };
}
