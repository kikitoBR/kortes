import type { MetadataRoute } from "next";

export default function sitemap(): MetadataRoute.Sitemap {
  return [
    { url: "https://kortes.com.br/", changeFrequency: "weekly", priority: 1 },
    { url: "https://kortes.com.br/planos", changeFrequency: "monthly", priority: 0.7 },
    { url: "https://kortes.com.br/termos", changeFrequency: "yearly", priority: 0.2 },
    { url: "https://kortes.com.br/privacidade", changeFrequency: "yearly", priority: 0.2 },
  ];
}
