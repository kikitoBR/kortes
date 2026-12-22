"use client";

import { useState, useRef, useEffect, useCallback, useMemo } from "react";
import Link from "next/link";
import {
  AlertCircle, ArrowRight, ArrowUp, Captions, CaptionsOff, Check, ChevronDown, Clock, Crop, FileVideo,
  Loader2, Paintbrush, Paperclip, Rewind, ScanFace, Upload, Wand2, X, Youtube,
} from "lucide-react";
import { CaptionSizeControl } from "@/components/caption-size-control";
import { FONT_SEARCH_THRESHOLD, getYouTubeFrameUrls, getYouTubeThumbnailUrl, uploadVideoFile } from "@/lib/video-upload";
import { AppShell } from "@/components/app/app-shell";
import { GenerationCard } from "@/components/app/generation-card";
import { VideoDownloadStatus } from "@/components/app/video-download-status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { SubscriptionCancelBanner } from "@/components/subscription-cancel-banner";
import { UpgradeDialog, UpgradeNudge, getUpgradeState, upgradeReasonForError, type UpgradeReason } from "@/components/billing/upgrade-prompt";
import { getPublicBillingPlans } from "@/lib/billing-plans";
import { Skeleton } from "@/components/ui/skeleton";
import { KortesLoading } from "@/components/kortes-loader";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Kbd } from "@/components/ui/kbd";
import { useSession } from "@/lib/auth-client";
import { useBillingSummary } from "@/hooks/use-billing-summary";
import { formatBillingPlanName, formatMinutes, isPaidBillingPlan } from "@/lib/billing-plans";
import { track } from "@/lib/datafast";
import { formatSupportMessage, parseApiError } from "@/lib/api-error";
import { buildFontOptionsPayload, FONT_TEMPLATE_DEFAULT_VALUE } from "@/lib/font-options";
import { fetchGenerations, greeting, type GenerationSummary } from "@/lib/generations";
import { cn } from "@/lib/utils";
import { FontSelectOption, type FontOption } from "@/components/font-select-option";
import { WebcamRegionPicker, type WebcamRegion } from "@/components/webcam-region-picker";
import { isLiveLink } from "@/lib/live-links";
import { isDesktop } from "@/lib/edition";
import { FreePlanBanner, useDesktopAccount } from "@/components/desktop/desktop-account";
import { scheduleLive } from "@/lib/live-schedules";
import { DURATIONS, FRAMINGS, normalizeVideoDefaults, type ClipDuration, type OutputFormat } from "@/lib/video-defaults";

interface CaptionTemplate {
  id: string;
  name: string;
  description: string;
  animation: string;
  font_family?: string;
  font_size?: number;
  font_color?: string;
}

/** Layouts built around the streamer's webcam (it can be marked by hand). */
const WEBCAM_LAYOUTS: OutputFormat[] = ["vertical_gameplay", "vertical_gameplay_bottom", "vertical_cam_float"];

const COLOR_SWATCHES = ["#FFFFFF", "#000000", "#FFD700", "#FF6B6B", "#4ECDC4", "#45B7D1"];

function formatBytes(bytes: number) {
  if (bytes > 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  return `${Math.max(1, Math.round(bytes / 1e6))} MB`;
}

export default function HomeApp() {
  const [url, setUrl] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const { account: desktopAccount, refresh: refreshDesktopAccount } = useDesktopAccount(isDesktop);
  const [freePlanMessage, setFreePlanMessage] = useState<string | null>(null);
  // Kortes Desktop: a channel that is not live yet can be scheduled ("Lives agendadas").
  const [scheduleOffer, setScheduleOffer] = useState<{ url: string; options: Record<string, unknown> } | null>(null);
  const [scheduleStatus, setScheduleStatus] = useState<"idle" | "saving" | "saved">("idle");

  // Configurações → "Padrões para novos vídeos": the form starts from them.
  useEffect(() => {
    let cancelled = false;
    fetch("/api/preferences", { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        if (cancelled || !data) return;
        const defaults = normalizeVideoDefaults(data.videoDefaults);
        setOutputFormat(defaults.outputFormat);
        setClipDuration(defaults.clipDuration);
        setHookIntro(defaults.hookIntro);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);
  const [statusMessage, setStatusMessage] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const urlInputRef = useRef<HTMLInputElement | null>(null);
  const { data: session, isPending } = useSession();
  const sourceType: "youtube" | "upload" = file ? "upload" : "youtube";

  // Font customization states — null means "use the caption template's own value"
  const [fontFamily, setFontFamily] = useState<string | null>(null);
  const [fontSize, setFontSize] = useState<number | null>(null);
  const [fontColor, setFontColor] = useState<string | null>(null);
  const [availableFonts, setAvailableFonts] = useState<FontOption[]>([]);
  const [fontSearch, setFontSearch] = useState("");
  const [fontLoadError, setFontLoadError] = useState<string | null>(null);
  const [isUploadingFont, setIsUploadingFont] = useState(false);
  const fontUploadInputRef = useRef<HTMLInputElement | null>(null);

  const [captionTemplate, setCaptionTemplate] = useState("default");
  const [availableTemplates, setAvailableTemplates] = useState<CaptionTemplate[]>([]);
  const [outputFormat, setOutputFormat] = useState<OutputFormat>("vertical");
  const [clipDuration, setClipDuration] = useState<ClipDuration>("auto");
  const [webcamRegion, setWebcamRegion] = useState<WebcamRegion | null>(null);
  const [webcamDialogOpen, setWebcamDialogOpen] = useState(false);
  const [addSubtitles, setAddSubtitles] = useState(true);
  const [hookIntro, setHookIntro] = useState(false);
  const [cutLongPauses, setCutLongPauses] = useState(true);
  const [pauseThresholdMs, setPauseThresholdMs] = useState("700");
  const [removeFillerWords, setRemoveFillerWords] = useState(true);
  const [filteredWords, setFilteredWords] = useState("");

  const [recent, setRecent] = useState<GenerationSummary[] | null>(null);
  const [billingSummary, updateBillingSummary] = useBillingSummary(Boolean(session?.user?.id));
  const [upgradeReason, setUpgradeReason] = useState<UpgradeReason | null>(null);
  const [lastUpgradeReason, setLastUpgradeReason] = useState<UpgradeReason>({ kind: "start" });
  const openUpgrade = useCallback((reason: UpgradeReason) => {
    setLastUpgradeReason(reason);
    setUpgradeReason(reason);
  }, []);
  const youtubeThumbnailUrl = sourceType === "youtube" ? getYouTubeThumbnailUrl(url) : null;
  // Real video stills (not the custom cover) for marking the webcam.
  const youtubeFramesKey = sourceType === "youtube" ? getYouTubeFrameUrls(url).join("|") : "";
  const youtubeFrames = useMemo(() => (youtubeFramesKey ? youtubeFramesKey.split("|") : []), [youtubeFramesKey]);

  // A marked webcam belongs to one source video.
  useEffect(() => {
    setWebcamRegion(null);
  }, [youtubeFramesKey, file]);

  // Lives have no stills: the webcam is marked on a print of the stream itself.
  const liveLink = sourceType === "youtube" && isLiveLink(url);
  const [useLiveFrame, setUseLiveFrame] = useState(false);
  const snapshotMode = sourceType === "youtube" && (liveLink || useLiveFrame);
  const [liveFrame, setLiveFrame] = useState<string | null>(null);
  const [liveFrameState, setLiveFrameState] = useState<"idle" | "loading" | "error">("idle");
  const [liveFrameError, setLiveFrameError] = useState<string | null>(null);
  useEffect(() => {
    setUseLiveFrame(false);
    setLiveFrameState("idle");
    setLiveFrameError(null);
    setLiveFrame((previous) => {
      if (previous) URL.revokeObjectURL(previous);
      return null;
    });
  }, [url]);
  const takeLiveSnapshot = useCallback(async () => {
    setLiveFrameState("loading");
    setLiveFrameError(null);
    try {
      const response = await fetch(`/api/tasks/live/snapshot?url=${encodeURIComponent(url.trim())}`, { cache: "no-store" });
      if (!response.ok) {
        const info = await parseApiError(response, "Não consegui tirar o print da live agora.");
        throw new Error(info.message);
      }
      const objectUrl = URL.createObjectURL(await response.blob());
      setLiveFrame((previous) => {
        if (previous) URL.revokeObjectURL(previous);
        return objectUrl;
      });
      setLiveFrameState("idle");
    } catch (err) {
      setLiveFrameError(err instanceof Error ? err.message : "Não consegui tirar o print da live agora.");
      setLiveFrameState("error");
    }
  }, [url]);
  useEffect(() => {
    if (webcamDialogOpen && snapshotMode && !liveFrame && liveFrameState === "idle") void takeLiveSnapshot();
  }, [webcamDialogOpen, snapshotMode, liveFrame, liveFrameState, takeLiveSnapshot]);

  const refreshFonts = useCallback(async () => {
    try {
      setFontLoadError(null);
      const response = await fetch("/api/fonts", { cache: "no-store" });
      if (!response.ok) throw new Error(`Não foi possível carregar as fontes (${response.status})`);
      const data = await response.json();
      const fonts: FontOption[] = data.fonts || [];
      setAvailableFonts(fonts);

      const styleElement = document.createElement("style");
      styleElement.id = "custom-fonts";
      styleElement.innerHTML = fonts.map((font) => `
        @font-face {
          font-family: '${font.name}';
          src: url('/api/fonts/${font.name}') format('${font.format === "otf" ? "opentype" : "truetype"}');
          font-weight: normal;
          font-style: normal;
        }`).join("\n");
      document.getElementById("custom-fonts")?.remove();
      document.head.appendChild(styleElement);
    } catch (error) {
      console.error("Failed to load fonts:", error);
      setFontLoadError("Não foi possível carregar as fontes no momento.");
    }
  }, []);

  useEffect(() => { void refreshFonts(); }, [refreshFonts]);

  useEffect(() => {
    fetch("/api/caption-templates")
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => { if (data) setAvailableTemplates(data.templates || []); })
      .catch((error) => console.error("Failed to load caption templates:", error));
  }, []);

  useEffect(() => {
    if (!session?.user?.id) return;
    fetchGenerations()
      .then((tasks) => setRecent(tasks.slice(0, 8)))
      .catch((error) => { console.error("Failed to load recent generations:", error); setRecent([]); });
  }, [session?.user?.id]);

  const attachFile = (next: File | null) => {
    if (next && !next.type.startsWith("video/") && !/\.(mp4|mov|avi|mkv|webm|m4v)$/i.test(next.name)) {
      setError("Isso não parece um arquivo de vídeo. Tente MP4, MOV, MKV ou WebM.");
      return;
    }
    setError(null);
    setFile(next);
    if (!next && fileInputRef.current) fileInputRef.current.value = "";
    if (!next) requestAnimationFrame(() => urlInputRef.current?.focus());
  };

  const handleFontUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const fontFile = event.target.files?.[0];
    event.target.value = "";
    if (!fontFile) return;

    const lower = fontFile.name.toLowerCase();
    if (!lower.endsWith(".ttf") && !lower.endsWith(".otf")) {
      setError("Apenas arquivos .ttf e .otf são suportados para fontes personalizadas.");
      return;
    }

    try {
      setIsUploadingFont(true);
      setError(null);
      const formData = new FormData();
      formData.append("file", fontFile);
      const response = await fetch("/api/fonts/upload", { method: "POST", body: formData });
      if (!response.ok) {
        setError(formatSupportMessage(await parseApiError(response, "Falha ao enviar fonte")));
        return;
      }
      const data = await response.json();
      if (data?.font?.name) setFontFamily(data.font.name);
      await refreshFonts();
    } catch (uploadError) {
      console.error("Failed to upload font:", uploadError);
      setError("Falha ao enviar fonte. Tente novamente.");
    } finally {
      setIsUploadingFont(false);
    }
  };

  const filteredFonts = availableFonts.filter((font) => {
    const keyword = fontSearch.toLowerCase().trim();
    return !keyword || font.display_name.toLowerCase().includes(keyword) || font.name.toLowerCase().includes(keyword);
  });

  const canUploadCustomFonts =
    !billingSummary?.monetization_enabled ||
    (isPaidBillingPlan(billingSummary.plan) && ["active", "trialing"].includes(billingSummary.subscription_status));

  // Effective values for the live preview only — the submitted payload keeps nulls.
  const selectedTemplate = availableTemplates.find((template) => template.id === captionTemplate);
  const previewFontFamily = fontFamily ?? selectedTemplate?.font_family ?? "TikTokSans-Regular";
  const previewFontSize = fontSize ?? selectedTemplate?.font_size ?? 24;
  const previewFontColor = fontColor ?? selectedTemplate?.font_color ?? "#FFFFFF";
  const generationRequiresUpgrade = Boolean(billingSummary?.monetization_enabled && !billingSummary.can_create_task);
  const upgradeState = billingSummary?.monetization_enabled ? getUpgradeState(billingSummary) : null;
  // Users can explore every option; the plan prompt only appears when they hit Generate.
  const controlsDisabled = isLoading;
  const hasSource = sourceType === "upload" ? Boolean(file) : Boolean(url.trim());
  const cleanupCount = [cutLongPauses, removeFillerWords, filteredWords.trim().length > 0].filter(Boolean).length;
  const customized = fontFamily !== null || fontSize !== null || fontColor !== null;

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!hasSource || isLoading || !session?.user?.id) return;
    if (generationRequiresUpgrade) {
      openUpgrade({ kind: upgradeState?.isPaid ? "limit" : "start" });
      return;
    }

    setIsLoading(true);
    setError(null);
    setStatusMessage("");
    setScheduleOffer(null);
    setScheduleStatus("idle");

    const fontOptions = buildFontOptionsPayload(fontFamily, fontSize, fontColor);

    try {
      let videoUrl = url.trim();
      const normalizedPauseThreshold = Number.isFinite(Number(pauseThresholdMs))
        ? Math.max(250, Math.min(3000, Math.round(Number(pauseThresholdMs))))
        : 700;
      const normalizedFilteredWords = filteredWords.split(",").map((word) => word.trim().toLowerCase()).filter(Boolean);

      if (sourceType === "upload" && file) {
        setStatusMessage("Enviando vídeo…");
        videoUrl = await uploadVideoFile(file);
      }

      setStatusMessage(sourceType === "youtube" ? "Verificando duração do vídeo…" : "Iniciando geração…");
      const taskOptions = {
        font_options: fontOptions,
        caption_template: captionTemplate,
        processing_mode: "fast",
        output_format: outputFormat,
        add_subtitles: addSubtitles,
        cut_long_pauses: cutLongPauses,
        pause_threshold_ms: normalizedPauseThreshold,
        remove_filler_words: removeFillerWords,
        filtered_words: normalizedFilteredWords,
        clip_duration: clipDuration,
        webcam_region: WEBCAM_LAYOUTS.includes(outputFormat) ? webcamRegion : null,
        hook_intro: hookIntro,
      };
      const startResponse = await fetch("/api/tasks/create", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source: { url: videoUrl, title: sourceType === "upload" && file?.name ? file.name.slice(0, 500) : null },
          ...taskOptions,
        }),
      });

      if (!startResponse.ok) {
        const info = await parseApiError(startResponse, "Não foi possível começar agora. Tente de novo em instantes.");
        if (isDesktop && info.code === "LIVE_NOT_ON_AIR") {
          // Not live yet: offer to start cutting by itself when it goes on air.
          setScheduleOffer({ url: videoUrl, options: taskOptions });
          setIsLoading(false);
          setStatusMessage("");
          return;
        }
        if (isDesktop && startResponse.status === 402) {
          // Free plan: no free cut left, or this video was already cut.
          setFreePlanMessage(info.message || "Seus cortes grátis acabaram.");
          void refreshDesktopAccount();
          setIsLoading(false);
          setStatusMessage("");
          return;
        }
        const upgradeForError = upgradeReasonForError(info.code, info.detail, upgradeState?.nextPlan?.youtubeMaxMinutes);
        if (upgradeForError) {
          openUpgrade(upgradeForError);
          setIsLoading(false);
          setStatusMessage("");
          return;
        }
        throw new Error(formatSupportMessage(info));
      }

      const startResult = await startResponse.json();
      track("task_created", {
        source_type: sourceType,
        caption_template: captionTemplate,
        output_format: outputFormat,
        add_subtitles: addSubtitles,
        hook_intro: hookIntro,
        cut_long_pauses: cutLongPauses,
        pause_threshold_ms: normalizedPauseThreshold,
        remove_filler_words: removeFillerWords,
        filtered_words: normalizedFilteredWords,
        clip_duration: clipDuration,
        processing_mode: "fast",
      });
      window.location.href = `/tasks/${startResult.task_id}`;
    } catch (error) {
      console.error("Error processing video:", error);
      setError(error instanceof Error ? error.message : "Falha ao processar vídeo. Tente novamente.");
      setIsLoading(false);
      setStatusMessage("");
    }
  };

  if (isPending || !session?.user) {
    return (
      <KortesLoading className="min-h-screen p-4" size={72} />
    );
  }

  const limitNote = !billingSummary?.max_youtube_duration_seconds
    ? null
    : isDesktop
    ? `Vídeos do YouTube de até ${formatMinutes(Math.round(billingSummary.max_youtube_duration_seconds / 60))}.`
    : `${formatBillingPlanName(billingSummary.plan)}: vídeos do YouTube de até ${billingSummary.max_youtube_duration_seconds / 60} minutos. Verificamos a duração antes de consumir créditos.`;

  return (
    <AppShell>
      <main className="mx-auto w-full max-w-5xl px-4 pb-20 pt-10 sm:px-8 md:pt-[12vh]">
        {billingSummary?.cancel_at && billingSummary.subscription_provider === "stripe" && (
          <SubscriptionCancelBanner
            cancelAt={billingSummary.cancel_at}
            onRestarted={() => updateBillingSummary({ cancel_at: null })}
            className="mb-8"
          />
        )}

        <div className="mx-auto max-w-3xl animate-rise">
          <h1 className="text-center font-display text-3xl font-bold tracking-tight sm:text-[2.6rem] sm:leading-tight">
            {/* Kortes Desktop: the local user is "Você", so greet with the Kortes account's name (if any). */}
            {isDesktop ? `${greeting(desktopAccount?.name)}! O que vamos cortar hoje?` : greeting(session.user.name)}
          </h1>
          <p className="mt-2 text-center text-muted-foreground">
            {isDesktop
              ? "Cole o link de uma live ou de um vídeo. O Kortes entrega os cortes prontos para postar."
              : "Envie um vídeo longo. Receba clipes legendados e prontos para publicar."}
          </p>

          {upgradeState && <PlanStatusNudge state={upgradeState} onUpgrade={openUpgrade} />}

          {isDesktop ? <FreePlanBanner account={desktopAccount} message={freePlanMessage} /> : null}

          <VideoDownloadStatus />

          <form
            onSubmit={handleSubmit}
            onDragOver={(event) => { event.preventDefault(); if (!controlsDisabled) setIsDragging(true); }}
            onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node)) setIsDragging(false); }}
            onDrop={(event) => {
              event.preventDefault();
              setIsDragging(false);
              if (!controlsDisabled) attachFile(event.dataTransfer.files?.[0] ?? null);
            }}
            className={cn(
              "relative mt-8 rounded-2xl border bg-background shadow-[0_1px_2px_rgb(0_0_0/0.04),0_12px_40px_-12px_rgb(0_0_0/0.12)] transition-all focus-within:border-foreground/25 focus-within:shadow-[0_1px_2px_rgb(0_0_0/0.04),0_16px_48px_-12px_rgb(0_0_0/0.18)]",
              isDragging && "border-brand ring-4 ring-brand/15",
            )}
          >
            <input
              id="video-upload"
              type="file"
              accept="video/*"
              ref={fileInputRef}
              onChange={(event) => attachFile(event.target.files?.[0] ?? null)}
              disabled={controlsDisabled}
              className="hidden"
            />

            {isDragging && (
              <div className="pointer-events-none absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 rounded-2xl bg-background/95 text-sm font-medium">
                <Upload className="size-6 text-brand" />Solte aqui para enviar o vídeo
              </div>
            )}

            <div className="flex items-start gap-3 p-3 pb-2 sm:p-4 sm:pb-2">
              {file ? (
                <div className="flex min-w-0 flex-1 items-center gap-3 rounded-xl bg-muted/60 p-2 pr-3">
                  <span className="flex size-11 shrink-0 items-center justify-center rounded-lg bg-foreground text-background"><FileVideo className="size-5" /></span>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{file.name}</p>
                    <p className="text-xs text-muted-foreground">{formatBytes(file.size)} · pronto para envio</p>
                  </div>
                  <button type="button" onClick={() => attachFile(null)} disabled={isLoading} aria-label="Remover arquivo" className="rounded-md p-1 text-muted-foreground hover:bg-background hover:text-foreground">
                    <X className="size-4" />
                  </button>
                </div>
              ) : (
                <>
                  {youtubeThumbnailUrl ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={youtubeThumbnailUrl} alt="" className="mt-0.5 hidden h-11 w-[78px] shrink-0 rounded-lg object-cover sm:block" />
                  ) : (
                    <span className="mt-0.5 flex size-11 shrink-0 items-center justify-center rounded-xl bg-muted text-muted-foreground"><Youtube className="size-5" /></span>
                  )}
                  <div className="min-w-0 flex-1">
                    <label htmlFor="youtube-url" className="sr-only">Link do vídeo ou da live</label>
                    <input
                      id="youtube-url"
                      ref={urlInputRef}
                      type="url"
                      autoFocus
                      autoComplete="off"
                      placeholder="Cole um link do YouTube, uma live (YouTube, Twitch, Kick) ou envie um vídeo"
                      aria-describedby={limitNote ? "youtube-duration-limit" : undefined}
                      value={url}
                      onChange={(e) => setUrl(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void handleSubmit(); }}
                      disabled={controlsDisabled}
                      className="h-11 w-full bg-transparent text-base outline-none placeholder:text-muted-foreground/80 disabled:cursor-not-allowed"
                    />
                  </div>
                </>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-1.5 px-3 pb-3 sm:px-4">
              {!file && (
                <Chip onClick={() => fileInputRef.current?.click()} disabled={controlsDisabled} aria-label="Enviar um arquivo de vídeo">
                  <Paperclip className="size-3.5" /><span className="hidden sm:inline">Enviar</span>
                </Chip>
              )}

              <Popover>
                <PopoverTrigger asChild>
                  <Chip disabled={controlsDisabled || !addSubtitles} active={customized}>
                    <Paintbrush className="size-3.5" />{selectedTemplate?.name || "Padrão"}<ChevronDown className="size-3 opacity-60" />
                  </Chip>
                </PopoverTrigger>
                <PopoverContent align="start" className="w-[min(92vw,560px)] rounded-2xl p-0">
                  <div className="grid gap-0 sm:grid-cols-[minmax(0,1fr)_180px]">
                    <div className="max-h-[420px] min-w-0 space-y-4 overflow-y-auto p-4">
                      <div>
                        <p className="mb-2 text-xs font-medium uppercase tracking-wider text-muted-foreground">Estilo das legendas</p>
                        <div className="flex flex-col gap-1" role="radiogroup" aria-label="Estilo das legendas">
                          {(availableTemplates.length ? availableTemplates : [{ id: "default", name: "Padrão", description: "Legendas palavra por palavra", animation: "" } as CaptionTemplate]).map((template) => (
                            <button
                              key={template.id}
                              type="button"
                              role="radio"
                              aria-checked={captionTemplate === template.id}
                              onClick={() => setCaptionTemplate(template.id)}
                              className={cn("flex w-full min-w-0 items-center gap-3 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-accent", captionTemplate === template.id && "bg-accent")}
                            >
                              <span className="size-3 shrink-0 rounded-full border" style={{ backgroundColor: template.font_color || "#fff" }} />
                              <span className="min-w-0 flex-1">
                                <span className="block text-sm font-medium">{template.name}</span>
                                <span className="block truncate text-xs text-muted-foreground">{template.description}</span>
                              </span>
                              {captionTemplate === template.id && <Check className="size-4" />}
                            </button>
                          ))}
                        </div>
                      </div>

                      <div className="space-y-3 border-t pt-4">
                        <div className="flex items-center justify-between">
                          <p className="text-xs font-medium uppercase tracking-wider text-muted-foreground">Personalizar</p>
                          {customized && (
                            <button type="button" className="text-xs text-muted-foreground underline-offset-2 hover:underline" onClick={() => { setFontFamily(null); setFontSize(null); setFontColor(null); }}>
                              Restaurar padrão do modelo
                            </button>
                          )}
                        </div>
                        <div className="space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <label className="text-sm">Fonte</label>
                            <input ref={fontUploadInputRef} type="file" accept=".ttf,.otf" onChange={handleFontUpload} className="hidden" />
                            <Button type="button" variant="ghost" size="sm" className="h-7 text-xs" disabled={controlsDisabled || isUploadingFont} onClick={() => canUploadCustomFonts ? fontUploadInputRef.current?.click() : openUpgrade({ kind: "custom_fonts" })}>
                              <Upload className="size-3" />{isUploadingFont ? "Enviando…" : "Enviar fonte"}
                            </Button>
                          </div>
                          {!canUploadCustomFonts && (
                            <button type="button" onClick={() => openUpgrade({ kind: "custom_fonts" })} className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground">
                              Use suas próprias fontes com um plano pago
                            </button>
                          )}
                          {availableFonts.length > FONT_SEARCH_THRESHOLD && (
                            <Input value={fontSearch} onChange={(e) => setFontSearch(e.target.value)} placeholder="Buscar fontes" className="h-8" />
                          )}
                          <Select value={fontFamily ?? FONT_TEMPLATE_DEFAULT_VALUE} onValueChange={(value) => setFontFamily(value === FONT_TEMPLATE_DEFAULT_VALUE ? null : value)}>
                            <SelectTrigger className="w-full"><SelectValue placeholder="Padrão do modelo" /></SelectTrigger>
                            <SelectContent>
                              <SelectItem value={FONT_TEMPLATE_DEFAULT_VALUE}>Padrão do modelo</SelectItem>
                              {filteredFonts.map((font) => (
                                <FontSelectOption key={font.name} font={font} />
                              ))}
                              {availableFonts.length > 0 && filteredFonts.length === 0 && <SelectItem value="__no_match__" disabled>Nenhuma fonte corresponde à busca</SelectItem>}
                            </SelectContent>
                          </Select>
                          {fontLoadError && <p className="text-xs text-amber-700">{fontLoadError}</p>}
                        </div>
                        <CaptionSizeControl value={fontSize} onChange={setFontSize} disabled={controlsDisabled} />
                        <div className="space-y-2">
                          <p className="text-sm">Cor</p>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <button type="button" onClick={() => setFontColor(null)} className={cn("h-7 rounded-full border px-2.5 text-xs", fontColor === null ? "border-foreground bg-foreground text-background" : "hover:bg-accent")}>Modelo</button>
                            {COLOR_SWATCHES.map((color) => (
                              <button key={color} type="button" onClick={() => setFontColor(color)} title={color} aria-label={`Cor da legenda ${color}`}
                                className={cn("size-7 rounded-full border-2 transition-transform hover:scale-110", fontColor === color ? "border-foreground" : "border-border")}
                                style={{ backgroundColor: color }} />
                            ))}
                            <label className="relative size-7 cursor-pointer overflow-hidden rounded-full border-2 border-dashed border-border" title="Cor personalizada">
                              <input type="color" value={fontColor ?? "#FFFFFF"} onChange={(e) => setFontColor(e.target.value)} className="absolute inset-0 cursor-pointer opacity-0" aria-label="Cor personalizada da legenda" />
                              <span className="absolute inset-1 rounded-full bg-[conic-gradient(red,yellow,lime,cyan,blue,magenta,red)]" />
                            </label>
                          </div>
                        </div>
                      </div>
                    </div>

                    <div className="hidden border-l bg-muted/40 p-4 sm:block">
                      <CaptionPreview
                        thumbnail={youtubeThumbnailUrl}
                        fontFamily={previewFontFamily}
                        fontSize={previewFontSize}
                        color={previewFontColor}
                      />
                      <p className="mt-3 text-center text-[11px] text-muted-foreground">Pré-visualização</p>
                    </div>
                  </div>
                </PopoverContent>
              </Popover>

              <Popover>
                <PopoverTrigger asChild>
                  <Chip disabled={controlsDisabled}>
                    <Crop className="size-3.5" />{FRAMINGS.find((f) => f.id === outputFormat)?.label}<ChevronDown className="size-3 opacity-60" />
                  </Chip>
                </PopoverTrigger>
                <PopoverContent
                  align="start"
                  collisionPadding={12}
                  className="max-h-[var(--radix-popover-content-available-height)] w-[min(92vw,420px)] overflow-y-auto overscroll-contain rounded-2xl p-3"
                >
                  {/* With a webcam layout, where the webcam is matters most: pinned on top of the
                      list, so it stays in view however far the layouts are scrolled. */}
                  {WEBCAM_LAYOUTS.includes(outputFormat) ? (
                    <div className="sticky -top-3 z-10 -mx-3 -mt-3 mb-3 bg-popover px-3 pb-2 pt-3 shadow-[0_8px_12px_-10px_rgb(0_0_0/0.25)]">
                    <div className="flex items-center justify-between gap-3 rounded-xl border border-brand/30 bg-brand-soft/60 p-3">
                      <div className="flex min-w-0 items-center gap-2.5">
                        <ScanFace className="size-5 shrink-0 text-brand" />
                        <div className="min-w-0">
                          <p className="text-sm font-medium">Posição da webcam</p>
                          <p className="text-xs text-muted-foreground">
                            {webcamRegion ? "Marcada por você" : hasSource ? "Automática (pelo rosto). Marque se errar." : "Cole o link para marcar"}
                          </p>
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-1.5">
                        {webcamRegion ? (
                          <Button type="button" variant="ghost" size="sm" onClick={() => setWebcamRegion(null)}>
                            Automático
                          </Button>
                        ) : null}
                        <Button type="button" size="sm" disabled={!hasSource} onClick={() => setWebcamDialogOpen(true)}>
                          {webcamRegion ? "Ajustar" : "Marcar webcam"}
                        </Button>
                      </div>
                    </div>
                    </div>
                  ) : null}
                  <p className="mb-2 px-1 text-xs font-medium uppercase tracking-wider text-muted-foreground">Enquadramento</p>
                  <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Enquadramento">
                    {FRAMINGS.map((framing) => (
                      <button
                        key={framing.id}
                        type="button"
                        role="radio"
                        aria-checked={outputFormat === framing.id}
                        onClick={() => setOutputFormat(framing.id)}
                        className={cn("rounded-xl border p-3 text-left transition-colors hover:bg-accent", outputFormat === framing.id && "border-foreground ring-1 ring-foreground")}
                      >
                        <FramingGlyph kind={framing.id} />
                        <span className="mt-2 block text-sm font-medium">{framing.label}</span>
                        <span className="block text-xs text-muted-foreground">{framing.hint}</span>
                      </button>
                    ))}
                  </div>
                </PopoverContent>
              </Popover>

              {WEBCAM_LAYOUTS.includes(outputFormat) && (
                <Chip
                  active={Boolean(webcamRegion)}
                  disabled={controlsDisabled || !hasSource}
                  onClick={() => setWebcamDialogOpen(true)}
                  title={hasSource ? "Marque onde fica a webcam na live ou no vídeo" : "Cole o link primeiro"}
                >
                  <ScanFace className="size-3.5" />{webcamRegion ? "Webcam marcada" : "Marcar webcam"}
                </Chip>
              )}

              <Dialog open={webcamDialogOpen} onOpenChange={setWebcamDialogOpen}>
                <DialogContent className="max-h-[calc(100dvh-2rem)] max-w-3xl overflow-y-auto">
                  <DialogHeader>
                    <DialogTitle>Onde fica a webcam?</DialogTitle>
                    <DialogDescription>
                      A área marcada vai para a parte de cima do clipe e o jogo fica embaixo.
                    </DialogDescription>
                  </DialogHeader>
                  {snapshotMode && !liveFrame ? (
                    <div className="grid aspect-video w-full place-items-center rounded-lg bg-muted p-6 text-center text-sm text-muted-foreground">
                      {liveFrameState === "error" ? (
                        <div className="space-y-3">
                          <p>{liveFrameError}</p>
                          <Button type="button" variant="outline" size="sm" onClick={() => void takeLiveSnapshot()}>
                            Tentar de novo
                          </Button>
                        </div>
                      ) : (
                        <span className="inline-flex items-center gap-2">
                          <Loader2 className="size-4 animate-spin" />
                          Tirando um print da live agora…
                        </span>
                      )}
                    </div>
                  ) : (
                    <WebcamRegionPicker
                      frames={sourceType === "youtube" ? (snapshotMode && liveFrame ? [liveFrame] : youtubeFrames) : undefined}
                      videoFile={sourceType === "upload" ? file : null}
                      value={webcamRegion}
                      onChange={setWebcamRegion}
                    />
                  )}
                  {sourceType === "youtube" && (
                    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      {snapshotMode ? (
                        <>
                          <span>Print tirado da live agora. A webcam não aparece?</span>
                          <Button type="button" variant="outline" size="sm" disabled={liveFrameState === "loading"} onClick={() => void takeLiveSnapshot()}>
                            {liveFrameState === "loading" ? <Loader2 className="size-3.5 animate-spin" /> : null}
                            Novo print
                          </Button>
                        </>
                      ) : (
                        <Button type="button" variant="link" size="sm" className="h-auto px-0 text-xs" onClick={() => setUseLiveFrame(true)}>
                          É uma live? Usar um print da transmissão
                        </Button>
                      )}
                    </div>
                  )}
                  <DialogFooter>
                    <Button
                      type="button"
                      variant="ghost"
                      onClick={() => {
                        setWebcamRegion(null);
                        setWebcamDialogOpen(false);
                      }}
                    >
                      Usar detecção automática
                    </Button>
                    <Button type="button" onClick={() => setWebcamDialogOpen(false)}>
                      Concluir
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>

              <Popover>
                <PopoverTrigger asChild>
                  <Chip disabled={controlsDisabled} active={clipDuration !== "auto"}>
                    <Clock className="size-3.5" />
                    {DURATIONS.find((d) => d.id === clipDuration)?.label}
                    <ChevronDown className="size-3 opacity-60" />
                  </Chip>
                </PopoverTrigger>
                <PopoverContent align="start" className="w-[min(92vw,360px)] rounded-2xl p-3">
                  <p className="mb-2 px-1 text-xs font-medium uppercase tracking-wider text-muted-foreground">Duração dos cortes</p>
                  <div className="grid grid-cols-1 gap-1.5" role="radiogroup" aria-label="Duração dos cortes">
                    {DURATIONS.map((dur) => (
                      <button
                        key={dur.id}
                        type="button"
                        role="radio"
                        aria-checked={clipDuration === dur.id}
                        onClick={() => setClipDuration(dur.id)}
                        className={cn(
                          "flex items-center justify-between rounded-xl border p-2.5 text-left transition-colors hover:bg-accent",
                          clipDuration === dur.id && "border-foreground ring-1 ring-foreground bg-accent/50"
                        )}
                      >
                        <div className="min-w-0 flex-1 pr-2">
                          <div className="flex items-center gap-2">
                            <span className="text-sm font-medium">{dur.label}</span>
                            <span className="rounded-md bg-muted px-1.5 py-0.5 text-[11px] font-mono text-muted-foreground">{dur.range}</span>
                          </div>
                          <span className="block text-xs text-muted-foreground mt-0.5">{dur.hint}</span>
                        </div>
                        {clipDuration === dur.id && <Check className="size-4 shrink-0 text-foreground" />}
                      </button>
                    ))}
                  </div>
                </PopoverContent>
              </Popover>

              <Chip onClick={() => setAddSubtitles((value) => !value)} disabled={controlsDisabled} aria-pressed={addSubtitles} active={!addSubtitles}>
                {addSubtitles ? <Captions className="size-3.5" /> : <CaptionsOff className="size-3.5" />}
                {addSubtitles ? "Legendas" : "Sem legendas"}
              </Chip>

              <Chip
                onClick={() => setHookIntro((value) => !value)}
                disabled={controlsDisabled}
                aria-pressed={hookIntro}
                active={hookIntro}
                title="Abre o clipe com o trecho mais forte, polêmico ou engraçado, rebobina e então começa o corte"
              >
                <Rewind className="size-3.5" />
                Ganho inicial
              </Chip>

              <Popover>
                <PopoverTrigger asChild>
                  <Chip disabled={controlsDisabled} active={cleanupCount > 0}>
                    <Wand2 className="size-3.5" />Limpeza{cleanupCount > 0 && <span className="rounded-full bg-foreground px-1.5 text-[10px] text-background">{cleanupCount}</span>}
                    <ChevronDown className="size-3 opacity-60" />
                  </Chip>
                </PopoverTrigger>
                <PopoverContent align="start" className="w-[min(92vw,340px)] space-y-4 rounded-2xl">
                  <div>
                    <p className="text-sm font-medium">Limpeza do corte</p>
                    <p className="text-xs text-muted-foreground">Elimine silêncios e sons de preenchimento durante a renderização.</p>
                  </div>
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <label htmlFor="cut-pauses" className="text-sm font-medium">Encurtar pausas longas</label>
                      <p className="text-xs text-muted-foreground">Reduz silêncios maiores que o limite para uma respiração curta</p>
                    </div>
                    <Switch id="cut-pauses" checked={cutLongPauses} onCheckedChange={setCutLongPauses} />
                  </div>
                  <div className="flex items-center gap-2">
                    <Input type="number" min={250} max={3000} step={50} value={pauseThresholdMs} onChange={(e) => setPauseThresholdMs(e.target.value)} disabled={!cutLongPauses} aria-label="Limite de pausa (ms)" className="h-8 w-24" />
                    <span className="text-xs text-muted-foreground">milissegundos</span>
                  </div>
                  <div className="flex items-center justify-between gap-4">
                    <div>
                      <label htmlFor="filler-words" className="text-sm font-medium">Remover palavras de preenchimento</label>
                      <p className="text-xs text-muted-foreground">“ééé”, “hã”, “hum” e sons similares</p>
                    </div>
                    <Switch id="filler-words" checked={removeFillerWords} onCheckedChange={setRemoveFillerWords} />
                  </div>
                  <div className="space-y-1.5">
                    <label htmlFor="filtered-words" className="text-xs font-medium text-muted-foreground">Palavras ou termos adicionais para cortar</label>
                    <Input id="filtered-words" value={filteredWords} onChange={(e) => setFilteredWords(e.target.value)} placeholder="tipo assim, né, quer dizer" className="h-8" />
                  </div>
                </PopoverContent>
              </Popover>

              <div className="ml-auto flex items-center gap-2">
                <span className="hidden text-xs text-muted-foreground sm:inline-flex sm:items-center sm:gap-1">
                  {isLoading ? <span role="status">{statusMessage || "Processando…"}</span> : hasSource ? <><Kbd>⌘</Kbd><Kbd>↵</Kbd></> : null}
                </span>
                <Button
                  type="submit"
                  size="icon"
                  aria-label="Gerar clipes"
                  disabled={!hasSource || isLoading}
                  className="size-9 rounded-full bg-brand text-brand-foreground shadow-sm hover:bg-brand/90 disabled:bg-muted disabled:text-muted-foreground disabled:opacity-100"
                >
                  {isLoading ? <Loader2 className="size-4 animate-spin" /> : <ArrowUp className="size-4" />}
                </Button>
              </div>
            </div>
          </form>

          {isLoading && statusMessage && <p role="status" className="mt-3 text-center text-sm text-muted-foreground sm:hidden">{statusMessage}</p>}

          {scheduleOffer && (
            <div className="mt-4 rounded-xl border bg-background p-4 text-sm" role="status">
              {scheduleStatus === "saved" ? (
                <p>
                  Agendado. Quando a live começar, o Kortes corta sozinho com estas opções. Acompanhe em{" "}
                  <Link href="/lives" className="font-medium underline-offset-2 hover:underline">Lives agendadas</Link>.
                </p>
              ) : (
                <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                  <p>
                    <span className="font-medium">Esse canal não está ao vivo agora.</span>{" "}
                    <span className="text-muted-foreground">Quer que o Kortes comece a cortar sozinho quando a live começar, com estas opções?</span>
                  </p>
                  <Button
                    type="button"
                    size="sm"
                    className="shrink-0"
                    disabled={scheduleStatus === "saving"}
                    onClick={async () => {
                      setScheduleStatus("saving");
                      try {
                        await scheduleLive({ url: scheduleOffer.url, options: scheduleOffer.options });
                        setScheduleStatus("saved");
                      } catch (scheduleError) {
                        setScheduleStatus("idle");
                        setScheduleOffer(null);
                        setError(scheduleError instanceof Error ? scheduleError.message : "Não foi possível agendar.");
                      }
                    }}
                  >
                    {scheduleStatus === "saving" ? <Loader2 className="size-4 animate-spin" /> : null}
                    Agendar esta live
                  </Button>
                </div>
              )}
            </div>
          )}

          {error && (
            <Alert className="mt-4 border-red-200 bg-red-50">
              <AlertCircle className="h-4 w-4 text-red-500" />
              <AlertDescription className="text-sm text-red-700">{error}</AlertDescription>
            </Alert>
          )}

          <p id="youtube-duration-limit" className="mt-4 text-center text-xs text-muted-foreground">
            {limitNote ? `${limitNote} ` : ""}
            {isDesktop ? null : (
              <>
                Notificações por e-mail seguem suas preferências em{" "}
                <Link href="/settings" className="font-medium text-foreground underline-offset-2 hover:underline">Configurações</Link>.
              </>
            )}
          </p>
        </div>

        <section className="mt-16 md:mt-24" aria-labelledby="recent-heading">
          <div className="mb-4 flex items-end justify-between">
            <h2 id="recent-heading" className="font-display text-lg font-bold tracking-tight">Recentes</h2>
            {recent && recent.length > 0 && (
              <Link href="/list" className="group flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
                Ver biblioteca<ArrowRight className="size-3.5 transition-transform group-hover:translate-x-0.5" />
              </Link>
            )}
          </div>
          {recent === null ? (
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
              {[0, 1, 2, 3].map((key) => <Skeleton key={key} className="aspect-[3/4] rounded-xl" />)}
            </div>
          ) : recent.length === 0 ? (
            <div className="rounded-2xl border border-dashed p-10 text-center text-sm text-muted-foreground">
              Seus clipes aparecerão aqui. Cole um link acima para criar seus primeiros cortes.
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-x-4 gap-y-6 sm:grid-cols-3 lg:grid-cols-4">
              {recent.map((generation) => <GenerationCard key={generation.id} generation={generation} />)}
            </div>
          )}
        </section>
      </main>
      <UpgradeDialog
        open={upgradeReason !== null}
        onOpenChange={(open) => { if (!open) setUpgradeReason(null); }}
        reason={upgradeReason ?? lastUpgradeReason}
        billing={billingSummary}
        source="home"
      />
    </AppShell>
  );
}

function Chip({ active, className, children, ...props }: React.ComponentProps<"button"> & { active?: boolean }) {
  return (
    <button
      type="button"
      className={cn(
        "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium text-foreground/80 transition-colors hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-50 data-[state=open]:bg-accent",
        active && "border-foreground/30 bg-accent text-foreground",
        className,
      )}
      {...props}
    >
      {children}
    </button>
  );
}

function CaptionPreview({ thumbnail, fontFamily, fontSize, color }: { thumbnail: string | null; fontFamily: string; fontSize: number; color: string }) {
  return (
    <div className="relative mx-auto aspect-[9/16] w-full overflow-hidden rounded-xl bg-stone-800 shadow-inner">
      {thumbnail ? (
        <div className="absolute inset-0 scale-110 bg-cover bg-center blur-[2px]" style={{ backgroundImage: `url(${thumbnail})` }} />
      ) : (
        <div className="absolute inset-0 bg-[radial-gradient(circle_at_50%_30%,oklch(0.55_0.05_50),oklch(0.22_0.01_50))]" />
      )}
      <div className="absolute inset-x-0 top-0 h-1/3 bg-gradient-to-b from-black/40 to-transparent" />
      <p className="absolute inset-x-2 top-[10%] text-center text-[10px] font-bold leading-tight text-white drop-shadow">O gancho do seu clipe aparece aqui</p>
      <p
        className="absolute inset-x-2 top-[72%] text-center font-bold leading-snug"
        style={{
          color,
          fontFamily: `'${fontFamily}', system-ui, sans-serif`,
          fontSize: `${Math.max(Math.min(fontSize * 0.5, 18), 10)}px`,
          textShadow: "0 2px 6px rgba(0,0,0,0.8), 0 0 2px rgba(0,0,0,0.9)",
        }}
      >
        É assim que suas legendas vão ficar
      </p>
    </div>
  );
}

function FramingGlyph({ kind }: { kind: OutputFormat }) {
  return (
    <span className="flex h-12 items-center justify-center rounded-lg bg-muted" aria-hidden>
      {kind === "original" ? (
        <span className="h-6 w-10 rounded-[3px] border-2 border-foreground/70" />
      ) : kind === "vertical_gameplay" ? (
        <span className="flex h-9 w-5 flex-col gap-0.5 rounded-[3px] border-2 border-foreground/70 p-0.5"><span className="flex basis-2/5 items-center justify-center rounded-[1px] bg-foreground/30"><span className="size-1.5 rounded-full bg-brand" /></span><span className="flex-1 rounded-[1px] bg-foreground/50" /></span>
      ) : kind === "vertical_gameplay_bottom" ? (
        <span className="flex h-9 w-5 flex-col gap-0.5 rounded-[3px] border-2 border-foreground/70 p-0.5"><span className="flex-1 rounded-[1px] bg-foreground/50" /><span className="flex basis-2/5 items-center justify-center rounded-[1px] bg-foreground/30"><span className="size-1.5 rounded-full bg-brand" /></span></span>
      ) : kind === "vertical_cam_float" ? (
        <span className="relative flex h-9 w-5 rounded-[3px] border-2 border-foreground/70 bg-foreground/50 p-0.5"><span className="absolute left-0.5 top-1.5 flex h-2 w-2.5 items-center justify-center rounded-[1px] border border-background bg-foreground/30"><span className="size-1 rounded-full bg-brand" /></span></span>
      ) : kind === "vertical_blur" ? (
        <span className="flex h-9 w-5 items-center rounded-[3px] border-2 border-foreground/70 bg-foreground/15 blur-0"><span className="h-3 w-full bg-foreground/60" /></span>
      ) : kind === "vertical_split" ? (
        <span className="flex h-9 w-5 flex-col gap-0.5 rounded-[3px] border-2 border-foreground/70 p-0.5"><span className="flex-1 rounded-[1px] bg-foreground/30" /><span className="flex-1 rounded-[1px] bg-foreground/30" /></span>
      ) : (
        <span className="relative flex h-9 w-5 items-center justify-center rounded-[3px] border-2 border-foreground/70">
          <span className={cn("size-2 rounded-full bg-brand", kind === "vertical_pan" && "motion-safe:animate-[pulse_1.4s_ease-in-out_infinite]")} />
        </span>
      )}
    </span>
  );
}

function PlanStatusNudge({
  state,
  onUpgrade,
}: {
  state: NonNullable<ReturnType<typeof getUpgradeState>>;
  onUpgrade: (reason: UpgradeReason) => void;
}) {
  const { nextPlan, resetsOn } = state;
  const refreshes = resetsOn ? `Renova em ${resetsOn}.` : "Renova no próximo período de faturamento.";

  if (!state.isPaid) {
    const entry = getPublicBillingPlans()[0];
    return (
      <UpgradeNudge
        className="mt-6"
        title="Escolha um plano para começar a criar cortes"
        description={entry ? `A partir de $${entry.priceMonthly}/mês para ${entry.generationLimit} vídeos. Fique à vontade para configurar tudo antes.` : undefined}
        action="Ver planos"
        onAction={() => onUpgrade({ kind: "start" })}
      />
    );
  }

  if (state.atLimit) {
    return (
      <UpgradeNudge
        className="mt-6"
        title={`Você já cortou todos os ${state.limit} vídeos deste período`}
        description={nextPlan ? `${refreshes} Ou continue criando com o plano ${nextPlan.name}: ${nextPlan.generationLimit} por mês.` : state.managedByAppStore ? `${refreshes} Você pode alterar seu plano no app Kortes para iOS.` : refreshes}
        action={nextPlan ? `Assinar ${nextPlan.name}` : undefined}
        onAction={nextPlan ? () => onUpgrade({ kind: "limit" }) : undefined}
      />
    );
  }

  if (state.nearLimit && state.remaining !== null) {
    return (
      <UpgradeNudge
        className="mt-6"
        title={`${state.remaining} ${state.remaining === 1 ? "vídeo restante" : "vídeos restantes"} neste período`}
        description={nextPlan ? `${refreshes} Precisa de mais espaço? O plano ${nextPlan.name} oferece ${nextPlan.generationLimit} por mês.` : refreshes}
        action={nextPlan ? "Fazer upgrade" : undefined}
        onAction={nextPlan ? () => onUpgrade({ kind: "explore" }) : undefined}
      />
    );
  }

  return null;
}
