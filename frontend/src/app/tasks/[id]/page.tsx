"use client";

import { CaptionSizeControl } from "@/components/caption-size-control";

import { useState, useEffect, useCallback } from "react";
import { toast } from "sonner";
import { useTaskProgress } from "@/hooks/use-task-progress";
import { StatusBadge, ACTIVE_TASK_STATUSES, isTaskSettled } from "@/components/app/status-badge";
import { clipFileName, getClipUrl, requestAction, downloadBlob, EXPORT_PRESETS } from "@/lib/clip-actions";
import { trackClipExport } from "@/lib/clip-export-tracking";
import { useParams, useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { PageLoading, PageError } from "@/components/app/page-state";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
  SheetFooter,
} from "@/components/ui/sheet";
import { useSession } from "@/lib/auth-client";
import { ApiRequestError, formatSupportMessage, parseApiError } from "@/lib/api-error";
import { useBillingSummary } from "@/hooks/use-billing-summary";
import { UpgradeDialog, upgradeReasonForError, type UpgradeReason } from "@/components/billing/upgrade-prompt";
import { buildFontOptionsPayload, FONT_TEMPLATE_DEFAULT_VALUE } from "@/lib/font-options";
import {
  AlertCircle,
  ArrowLeft,
  Check,
  Clapperboard,
  Clock,
  Edit2,
  Link2Off,
  Loader2,
  PauseCircle,
  RotateCcw,
  Settings2,
  Share2,
  Trash2,
  Upload,
  X,
  Youtube,
} from "lucide-react";
import { KortesLoading } from "@/components/kortes-loader";
import { Tooltip, TooltipTrigger, TooltipContent } from "@/components/ui/tooltip";
import Link from "next/link";
import { ClipTile, ClipFocus, ProcessingPanel, EmptyState } from "@/components/app/clip-wall";
import { LiveWatch } from "@/components/app/live-watch";
import { AssemblyShow, type ShowState } from "@/components/app/assembly-show";
import type { LiveEmbed } from "@/lib/live-links";
import { timeAgo } from "@/lib/generations";
import { cn } from "@/lib/utils";
import { FontSelectOption, type FontOption } from "@/components/font-select-option";
import { ClipPostList, ClipPublishButton, useSocialPostToasts } from "@/components/clip-publisher";
import type { TitleStyle } from "@/lib/title-style";
import { ClipAdjustButton, ClipCoverButton, ClipPostTextsButton, ClipTitleButton } from "@/components/clip-extras";
import {
  ACTIVE_POST_STATUSES,
  type SocialConnection,
  type SocialPost,
  type SocialProviderStatus,
} from "@/lib/social";
import { isDesktop } from "@/lib/edition";

interface Clip {
  id: string;
  filename: string;
  file_path: string;
  start_time: string;
  end_time: string;
  duration: number;
  text: string;
  relevance_score: number;
  reasoning: string;
  clip_order: number;
  created_at: string;
  video_url: string;
  // Virality scores
  virality_score: number;
  hook_score: number;
  engagement_score: number;
  value_score: number;
  shareability_score: number;
  hook_type: string | null;
  hook_title: string | null;
  title_shown?: boolean | null;
  title_style?: Partial<TitleStyle> | null;
}

interface TaskDetails {
  id: string;
  user_id: string;
  source_id: string;
  source_title: string;
  source_type: string;
  source_url?: string | null;
  live_embed?: LiveEmbed | null;
  live_stopping?: boolean;
  /** Kortes Desktop: cut on the free plan, and the account is paid now. */
  watermark_removable?: boolean;
  output_format?: string;
  title_style?: Partial<TitleStyle> | null;
  status: string;
  progress?: number;
  progress_message?: string;
  clips_count: number;
  created_at: string;
  updated_at: string;
  font_family?: string | null;
  font_size?: number | null;
  font_color?: string | null;
  caption_template?: string;
  cut_long_pauses?: boolean;
  pause_threshold_ms?: number;
  remove_filler_words?: boolean;
  filtered_words?: string[];
  share_enabled?: boolean;
}

export default function TaskPage() {
  const params = useParams();
  const router = useRouter();
  const { data: session } = useSession();
  const [task, setTask] = useState<TaskDetails | null>(null);
  const [clips, setClips] = useState<Clip[]>([]);
  const [show, setShow] = useState<ShowState | null>(null);
  const [stopLiveOpen, setStopLiveOpen] = useState(false);
  const queuedLiveClips = (show?.queue ?? []).filter((item) => item.status === "na fila").length;
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [progress, setProgress] = useState(0);
  const [progressMessage, setProgressMessage] = useState("");
  const [isEditing, setIsEditing] = useState(false);
  const [editedTitle, setEditedTitle] = useState("");
  const [showDeleteDialog, setShowDeleteDialog] = useState(false);
  const [deletingClipId, setDeletingClipId] = useState<string | null>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [exportPreset, setExportPreset] = useState("original");
  const [shareState, setShareState] = useState<"idle" | "copying" | "copied">("idle");
  const [isRevokingShare, setIsRevokingShare] = useState(false);
  const [socialConnections, setSocialConnections] = useState<SocialConnection[]>([]);
  const [socialProviders, setSocialProviders] = useState<SocialProviderStatus[]>([]);
  const [socialPosts, setSocialPosts] = useState<SocialPost[]>([]);

  // null means "use the caption template's own value" — mirrors the create form's contract.
  const [projectFontFamily, setProjectFontFamily] = useState<string | null>(null);
  const [projectFontSize, setProjectFontSize] = useState<number | null>(null);
  const [projectFontColor, setProjectFontColor] = useState<string | null>(null);
  const [projectCaptionTemplate, setProjectCaptionTemplate] = useState("default");
  const [projectCutLongPauses, setProjectCutLongPauses] = useState(false);
  const [projectPauseThresholdMs, setProjectPauseThresholdMs] = useState("700");
  const [projectRemoveFillerWords, setProjectRemoveFillerWords] = useState(false);
  const [projectFilteredWords, setProjectFilteredWords] = useState("");
  const [isApplyingSettings, setIsApplyingSettings] = useState(false);
  const [settingsSheetOpen, setSettingsSheetOpen] = useState(false);
  const [availableFonts, setAvailableFonts] = useState<FontOption[]>([]);
  const [deletingFontName, setDeletingFontName] = useState<string | null>(null);
  const [availableTemplates, setAvailableTemplates] = useState<
    Array<{ id: string; name: string; description: string; animation: string }>
  >([]);
  const [fontToDelete, setFontToDelete] = useState<FontOption | null>(null);
  const [pendingAction, setPendingAction] = useState<string | null>(null);
  const [billingSummary] = useBillingSummary(Boolean(session?.user?.id));
  const [upgradeReason, setUpgradeReason] = useState<UpgradeReason | null>(null);
  const [sortBy, setSortBy] = useState<"score" | "timeline">("score");
  const [focusIndex, setFocusIndex] = useState<number | null>(null);

  const taskApiUrl = "/api/tasks";

  const loadSocialPosts = useCallback(async () => {
    if (!params.id || isDesktop) return;
    try {
      const response = await fetch(`/api/social/posts?task_id=${params.id}`, { cache: "no-store" });
      if (!response.ok) return;
      const data = (await response.json()) as { posts?: SocialPost[] };
      setSocialPosts(data.posts ?? []);
    } catch {
      // Publishing is optional; never block the task page on it.
    }
  }, [params.id]);

  const loadSocialContext = useCallback(async () => {
    if (isDesktop) return; // Kortes Desktop has no social publishing
    try {
      const [connectionsResponse, providersResponse] = await Promise.all([
        fetch("/api/social/connections", { cache: "no-store" }),
        fetch("/api/social/providers", { cache: "no-store" }),
      ]);
      if (connectionsResponse.ok) {
        const data = (await connectionsResponse.json()) as { connections?: SocialConnection[] };
        setSocialConnections(data.connections ?? []);
      }
      if (providersResponse.ok) {
        const data = (await providersResponse.json()) as { providers?: SocialProviderStatus[] };
        setSocialProviders(data.providers ?? []);
      }
    } catch {
      // Publishing is optional; never block the task page on it.
    }
    await loadSocialPosts();
  }, [loadSocialPosts]);

  // Load publishing context once the task is done, then poll while a post is in flight.
  useEffect(() => {
    if (!session?.user?.id || !isTaskSettled(task?.status)) return;
    void loadSocialContext();
  }, [session?.user?.id, task?.status, loadSocialContext]);

  // Poll quickly while an upload is in flight so its progress and outcome show
  // up promptly, and slowly while something is scheduled.
  useSocialPostToasts(socialPosts);
  useEffect(() => {
    const inFlight = socialPosts.some((post) => ACTIVE_POST_STATUSES.includes(post.status));
    const scheduled = socialPosts.some((post) => post.status === "scheduled");
    if (!inFlight && !scheduled) return;
    const interval = window.setInterval(() => {
      void loadSocialPosts();
    }, inFlight ? 4000 : 30000);
    return () => window.clearInterval(interval);
  }, [socialPosts, loadSocialPosts]);

  const buildSupportError = useCallback(async (response: Response, fallbackMessage: string) => {
    const parsed = await parseApiError(response, fallbackMessage);
    return formatSupportMessage(parsed);
  }, []);

  const fetchTaskStatus = useCallback(
    async (retryCount = 0, maxRetries = 5, background = false) => {
      if (!params.id) return false;

      try {
        const taskResponse = await fetch(`${taskApiUrl}/${params.id}`, {
          cache: "no-store",
        });

        // Handle 404 with retry logic (task might not be persisted yet)
        if (taskResponse.status === 404 && retryCount < maxRetries) {
          console.log(
            `Task not found yet, retrying in ${(retryCount + 1) * 500}ms... (${retryCount + 1}/${maxRetries})`,
          );
          await new Promise((resolve) => setTimeout(resolve, (retryCount + 1) * 500));
          return fetchTaskStatus(retryCount + 1, maxRetries, background);
        }

        if (!taskResponse.ok) {
          throw new Error(await buildSupportError(taskResponse, `Falha ao buscar tarefa: ${taskResponse.status}`));
        }

        const taskData = await taskResponse.json();
        setProgress(taskData.progress ?? 0);
        setProgressMessage(taskData.progress_message ?? "");
        setError(null);
        if (!background) {
          setProjectFontFamily(taskData.font_family ?? null);
          setProjectFontSize(typeof taskData.font_size === "number" ? taskData.font_size : null);
          setProjectFontColor(taskData.font_color ?? null);
          setProjectCaptionTemplate(taskData.caption_template || "default");
          setProjectCutLongPauses(Boolean(taskData.cut_long_pauses));
          setProjectPauseThresholdMs(String(taskData.pause_threshold_ms || 700));
          setProjectRemoveFillerWords(Boolean(taskData.remove_filler_words));
          setProjectFilteredWords((taskData.filtered_words || []).join(", "));
        }

        // Fetch clips if task is completed or processing (incremental clips)
        if (taskData.status !== "queued") {
          const clipsResponse = await fetch(`${taskApiUrl}/${params.id}/clips`, {
            cache: "no-store",
          });

          if (!clipsResponse.ok) {
            throw new Error(await buildSupportError(clipsResponse, `Falha ao buscar clipes: ${clipsResponse.status}`));
          }

          const clipsData = await clipsResponse.json();
          const nextClips = clipsData.clips || [];
          setClips((prev) => {
            if (isTaskSettled(taskData.status)) {
              return nextClips;
            }

            const merged = new Map<string, Clip>();
            for (const clip of prev) {
              merged.set(clip.id, clip);
            }
            for (const clip of nextClips) {
              merged.set(clip.id, clip);
            }
            return Array.from(merged.values()).sort(
              (a, b) => (a.clip_order ?? 0) - (b.clip_order ?? 0),
            );
          });
        }

        setTask(taskData);
        return true;
      } catch (err) {
        console.error("Error fetching task data:", err);
        if (!background) setError(err instanceof Error ? err.message : "Falha ao carregar tarefa");
        return false;
      }
    },
    [buildSupportError, params.id, taskApiUrl],
  );

  // Initial fetch - runs immediately, doesn't wait for session
  useEffect(() => {
    if (!params.id) return;

    const fetchTaskData = async () => {
      try {
        setIsLoading(true);
        await fetchTaskStatus();
      } finally {
        setIsLoading(false);
      }
    };

    fetchTaskData();
  }, [params.id, fetchTaskStatus]);

  useEffect(() => {
    const loadFonts = async () => {
      try {
        const response = await fetch("/api/fonts", { cache: "no-store" });
        if (!response.ok) {
          return;
        }
        const data = await response.json();
        setAvailableFonts(data.fonts || []);
      } catch (loadError) {
        console.error("Failed to load fonts:", loadError);
      }
    };

    void loadFonts();

    const loadTemplates = async () => {
      try {
        const response = await fetch("/api/caption-templates");
        if (response.ok) {
          const data = await response.json();
          setAvailableTemplates(data.templates || []);
        }
      } catch (error) {
        console.error("Failed to load caption templates:", error);
      }
    };
    void loadTemplates();
  }, []);

  const { reconnecting } = useTaskProgress<Clip>({
    taskId: String(params.id || ""),
    active: ACTIVE_TASK_STATUSES.includes(task?.status || ""),
    refresh: () => fetchTaskStatus(0, 0, true),
    onProgress: (data) => {
      if (typeof data.progress === "number") setProgress(data.progress);
      if (typeof data.message === "string") setProgressMessage(data.message);
    },
    onClip: (clip) => {
      setClips((current) =>
        [...current.filter((item) => item.id !== clip.id), clip].sort((a, b) => a.clip_order - b.clip_order));
    },
    onShow: (state) => setShow(state as unknown as ShowState),
  });

  // A page opened mid-render still sees the clip being made and the queue.
  const taskStatus = task?.status;
  useEffect(() => {
    if (taskStatus !== "processing" || !params.id) return;
    let cancelled = false;
    void fetch(`${taskApiUrl}/${params.id}/show`, { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : null))
      .then((state) => {
        if (!cancelled && state) setShow(state as ShowState);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [taskStatus, params.id, taskApiUrl]);

  const stopLive = async (discardQueue: boolean) => {
    if (!task) return;
    setStopLiveOpen(false);
    await runAction("stop-live", async () => {
      await requestAction(`${taskApiUrl}/${task.id}/live/stop`, "POST", { discard_queue: discardQueue });
      await fetchTaskStatus(0, 0, true);
      toast.success(discardQueue ? "Gravação parada. A fila foi descartada." : "Gravação parada. Terminando os cortes da fila.");
    });
  };

  const runAction = async (name: string, action: () => Promise<void>) => {
    if (pendingAction) return;
    setPendingAction(name);
    try { await action(); }
    catch (err) { toast.error(err instanceof Error ? err.message : "Não foi possível concluir a ação. Tente novamente."); }
    finally { setPendingAction(null); }
  };

  const formatDuration = (seconds: number) => {
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs.toString().padStart(2, "0")}`;
  };

  const getHookTypeLabel = (hookType: string | null) => {
    const labels: Record<string, string> = {
      question: "Pergunta",
      statement: "Afirmação forte",
      statistic: "Dado/Estatística",
      story: "História/Narrativa",
      contrast: "Contraste",
      none: "Sem gancho",
    };
    return labels[hookType || "none"] || hookType || "Nenhum";
  };

  const handleEditTitle = async () => {
    if (!editedTitle.trim() || !session?.user?.id || !params.id) return;

    try {
      const response = await fetch(`${taskApiUrl}/${params.id}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ title: editedTitle }),
      });

      if (response.ok) {
        setTask(task ? { ...task, source_title: editedTitle } : null);
        setIsEditing(false);
      } else {
        toast.error(await buildSupportError(response, "Falha ao atualizar título"));
      }
    } catch (err) {
      console.error("Error updating title:", err);
      toast.error(err instanceof Error ? err.message : "Falha ao atualizar título");
    }
  };

  const handleDeleteTask = async () => {
    if (!session?.user?.id || !params.id) return;

    setIsDeleting(true);
    try {
      const response = await fetch(`${taskApiUrl}/${params.id}`, {
        method: "DELETE",
      });

      if (response.ok) {
        router.push("/list");
      } else {
        toast.error(await buildSupportError(response, "Falha ao excluir tarefa"));
      }
    } catch (err) {
      console.error("Error deleting task:", err);
      toast.error(err instanceof Error ? err.message : "Falha ao excluir tarefa");
    } finally {
      setIsDeleting(false);
      setShowDeleteDialog(false);
    }
  };

  const handleDeleteClip = async (clipId: string) => {
    if (!session?.user?.id || !params.id) return;

    try {
      const response = await fetch(`${taskApiUrl}/${params.id}/clips/${clipId}`, {
        method: "DELETE",
      });

      if (response.ok) {
        setClips(clips.filter((clip) => clip.id !== clipId));
        setDeletingClipId(null);
      } else {
        toast.error(await buildSupportError(response, "Falha ao excluir clipe"));
      }
    } catch (err) {
      console.error("Error deleting clip:", err);
      toast.error(err instanceof Error ? err.message : "Falha ao excluir clipe");
    }
  };

  const handleApplyProjectSettings = async () => {
    if (!session?.user?.id || !params.id) return;
    const fontOptions = buildFontOptionsPayload(projectFontFamily, projectFontSize, projectFontColor);
    const parsedPauseThreshold = Number(projectPauseThresholdMs || "700");
    const safePauseThreshold = Number.isFinite(parsedPauseThreshold)
      ? Math.max(250, Math.min(3000, Math.round(parsedPauseThreshold)))
      : 700;
    const normalizedFilteredWords = projectFilteredWords
      .split(",")
      .map((word) => word.trim().toLowerCase())
      .filter(Boolean);

    setIsApplyingSettings(true);
    try {
      const response = await fetch(`${taskApiUrl}/${params.id}/settings`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          ...fontOptions,
          caption_template: projectCaptionTemplate,
          cut_long_pauses: projectCutLongPauses,
          pause_threshold_ms: safePauseThreshold,
          remove_filler_words: projectRemoveFillerWords,
          filtered_words: normalizedFilteredWords,
          apply_to_existing: true,
        }),
      });
      if (!response.ok) {
        toast.error(await buildSupportError(response, "Falha ao aplicar configurações"));
        return;
      }
      const result = await response.json().catch(() => null);
      await fetchTaskStatus();
      setSettingsSheetOpen(false);
      // The clips are remade one by one in the background; the page shows the progress.
      toast.success(result?.regenerating ? "Refazendo os clipes. O andamento aparece aqui." : "Configurações salvas");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Falha ao aplicar configurações");
    } finally {
      setIsApplyingSettings(false);
    }
  };

  const handleDeleteFont = async (font: FontOption) => {
    if (font.scope !== "user" || deletingFontName) return;

    setDeletingFontName(font.name);
    try {
      const response = await fetch(`/api/fonts/${encodeURIComponent(font.name)}`, {
        method: "DELETE",
      });
      if (!response.ok) {
        throw new Error(await buildSupportError(response, "Falha ao excluir fonte"));
      }

      const remainingFonts = availableFonts.filter((item) => item.name !== font.name);
      setAvailableFonts(remainingFonts);
      if (projectFontFamily === font.name) {
        setProjectFontFamily(null);
      }
    } catch (deleteError) {
      toast.error(deleteError instanceof Error ? deleteError.message : "Falha ao excluir fonte");
    } finally {
      setDeletingFontName(null);
    }
  };

  const handleExportClip = async (clip: Clip) => {
    if (!session?.user?.id || !task?.id) return;

    const response = await fetch(`${taskApiUrl}/${task.id}/clips/${clip.id}/export?preset=${exportPreset}`, {
      cache: "no-store",
    });

    if (!response.ok) {
      toast.error(await buildSupportError(response, "Falha ao exportar clipe"));
      return;
    }

    const blob = await response.blob();
    downloadBlob(blob, clipFileName(clip, ` (${exportPreset})`));
    void trackClipExport({ userId: session.user.id, surface: "task", format: exportPreset });
  };

  const handleDownloadClip = (clip: Clip) => {
    if (exportPreset === "original") {
      const link = document.createElement("a");
      const url = getClipUrl(clip.video_url, clip.filename);
      link.href = `${url}${url.includes("?") ? "&" : "?"}download=true`;
      link.download = clipFileName(clip);
      document.body.appendChild(link);
      link.click();
      link.remove();
      if (session?.user?.id) void trackClipExport({ userId: session.user.id, surface: "task", format: "original" });
      return;
    }
    void runAction(clip.id, () => handleExportClip(clip));
  };

  const handleCopyShareLink = async () => {
    if (!task?.id || shareState === "copying") return;

    setShareState("copying");
    try {
      const response = await fetch(`${taskApiUrl}/${task.id}/share`, {
        method: "POST",
      });
      if (!response.ok) {
        throw new Error(await buildSupportError(response, "Falha ao criar link de compartilhamento"));
      }

      const data = (await response.json()) as { share_path: string };
      const shareUrl = new URL(data.share_path, window.location.origin).toString();
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(shareUrl);
      } else {
        const input = document.createElement("input");
        input.value = shareUrl;
        input.style.position = "fixed";
        input.style.opacity = "0";
        document.body.appendChild(input);
        input.select();
        document.execCommand("copy");
        input.remove();
      }
      setTask((currentTask) =>
        currentTask ? { ...currentTask, share_enabled: true } : currentTask,
      );
      setShareState("copied");
      window.setTimeout(() => setShareState("idle"), 2500);
    } catch (shareError) {
      setShareState("idle");
      toast.error(shareError instanceof Error ? shareError.message : "Falha ao criar link de compartilhamento");
    }
  };

  const handleRevokeShareLink = async () => {
    if (!task?.id || isRevokingShare) return;

    setIsRevokingShare(true);
    try {
      const response = await fetch(`${taskApiUrl}/${task.id}/share`, {
        method: "DELETE",
      });
      if (!response.ok) {
        throw new Error(await buildSupportError(response, "Falha ao desativar link de compartilhamento"));
      }
      setTask((currentTask) =>
        currentTask ? { ...currentTask, share_enabled: false } : currentTask,
      );
    } catch (revokeError) {
      toast.error(revokeError instanceof Error ? revokeError.message : "Falha ao desativar link de compartilhamento");
    } finally {
      setIsRevokingShare(false);
    }
  };

  if (isLoading) return <PageLoading />;
  if (error) return <PageError message={error} retry={() => void fetchTaskStatus()} />;

  const readOnly = Boolean(session?.user?.id && task?.user_id && session.user.id !== task.user_id);
  const isActive = task?.status === "processing" || task?.status === "queued";
  const sortedClips = sortBy === "score"
    ? [...clips].sort((a, b) => (b.virality_score ?? 0) - (a.virality_score ?? 0) || a.clip_order - b.clip_order)
    : clips;
  const focusedClip = focusIndex !== null ? sortedClips[focusIndex] : null;
  const bestScore = clips.reduce((best, clip) => Math.max(best, clip.virality_score || 0), 0);
  const totalSeconds = clips.reduce((sum, clip) => sum + (clip.duration || 0), 0);

  const renderTile = (clip: Clip, index: number) => (
    <ClipTile
      key={clip.id}
      clip={clip}
      taskId={task?.id ?? String(params.id)}
      busy={pendingAction === clip.id}
      best={bestScore > 0 && clip.virality_score === bestScore}
      onOpen={() => setFocusIndex(index)}
      onDownload={() => handleDownloadClip(clip)}
      onDelete={readOnly ? undefined : () => setDeletingClipId(clip.id)}
      editable={isTaskSettled(task?.status) && !readOnly}
    />
  );

  return (
    <main className="mx-auto w-full max-w-7xl px-4 py-6 sm:px-8 md:py-8">
      <Link href="/list" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-3.5" />Biblioteca
      </Link>

      {task && (
        <header className="mt-3 flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="min-w-0 flex-1">
            {isEditing ? (
              <form className="flex items-center gap-2" onSubmit={(e) => { e.preventDefault(); void handleEditTitle(); }}>
                <Input
                  value={editedTitle}
                  onChange={(e) => setEditedTitle(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Escape") { setIsEditing(false); setEditedTitle(task.source_title); } }}
                  className="h-auto py-1 font-display text-2xl font-bold md:text-3xl"
                  aria-label="Título da geração"
                  autoFocus
                />
                <Button type="submit" aria-label="Salvar título" size="icon" disabled={!editedTitle.trim()}><Check className="size-4" /></Button>
                <Button type="button" size="icon" variant="ghost" aria-label="Cancelar edição do título" onClick={() => { setIsEditing(false); setEditedTitle(task.source_title); }}><X className="size-4" /></Button>
              </form>
            ) : (
              <div className="group flex items-start gap-2">
                <h1 className={cn("min-w-0 break-words font-display text-2xl font-bold tracking-tight md:text-3xl", isActive && "shimmer")}>{task.source_title}</h1>
                {!readOnly && (
                  <Button size="icon-sm" variant="ghost" aria-label="Editar título" className="mt-0.5 shrink-0 text-muted-foreground opacity-100 md:opacity-0 md:group-hover:opacity-100 md:focus-visible:opacity-100"
                    onClick={() => { setIsEditing(true); setEditedTitle(task.source_title); }}>
                    <Edit2 className="size-4" />
                  </Button>
                )}
              </div>
            )}
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2 text-sm text-muted-foreground">
              <StatusBadge status={task.status} />
              <span className="flex items-center gap-1.5 capitalize">{task.source_type === "upload" || task.source_type === "video_url" ? <Upload className="size-3.5" /> : <Youtube className="size-3.5" />}{task.source_type === "youtube" ? "YouTube" : task.source_type === "live" ? "Live" : "Envio direto"}</span>
              <Tooltip>
                <TooltipTrigger asChild>
                  <span className="flex cursor-default items-center gap-1.5"><Clock className="size-3.5" />{timeAgo(task.created_at)}</span>
                </TooltipTrigger>
                <TooltipContent>
                  {new Date(task.created_at).toLocaleString("pt-BR", { year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" })}
                </TooltipContent>
              </Tooltip>
              {clips.length > 0 && <span className="tabular-nums">{clips.length} {clips.length === 1 ? "clipe" : "clipes"} · total de {formatDuration(totalSeconds)}</span>}
              {readOnly && <span>Modo somente leitura de uma geração de outra conta.</span>}
            </div>
          </div>

          {!readOnly && (
          <div className="flex flex-wrap items-center gap-2">
            {isActive && task.source_type === "live" && (
              <Button size="sm" variant="outline" disabled={pendingAction !== null || task.live_stopping}
                onClick={() => setStopLiveOpen(true)}>
                {task.live_stopping ? <><Loader2 className="size-4 animate-spin" /> Parando…</> : "Parar a live"}
              </Button>
            )}
            {isActive && task.source_type !== "live" && (
              <Button size="sm" variant="outline" disabled={pendingAction !== null}
                onClick={() => void runAction("cancel", async () => {
                  await requestAction(`${taskApiUrl}/${task.id}/cancel`, "POST");
                  await fetchTaskStatus();
                  toast.success("Geração cancelada");
                })}>
                Cancelar
              </Button>
            )}
            {(task.status === "cancelled" || task.status === "error") && (
              <Button size="sm" disabled={pendingAction !== null}
                onClick={() => void runAction("resume", async () => {
                  try {
                    await requestAction(`${taskApiUrl}/${task.id}/resume`, "POST");
                  } catch (err) {
                    const reason = err instanceof ApiRequestError ? upgradeReasonForError(err.code, err.detail, undefined) : null;
                    if (!reason) throw err;
                    setUpgradeReason(reason);
                    return;
                  }
                  await fetchTaskStatus();
                  toast.success("Geração retomada");
                })}>
                <RotateCcw className="size-4" />Retomar
              </Button>
            )}
            {isTaskSettled(task.status) && clips.length > 0 && (
              <>
                <Button size="sm" variant="outline" onClick={() => setSettingsSheetOpen(true)}>
                  <Settings2 className="size-4" /><span className="hidden sm:inline">Restilizar</span>
                </Button>
                {isDesktop || task.status !== "completed" ? null : (
                  <div className="inline-flex items-center rounded-md border shadow-xs">
                    <Button size="sm" variant="ghost" className="rounded-r-none" onClick={handleCopyShareLink} disabled={shareState === "copying"} aria-live="polite">
                      {shareState === "copied" ? <Check className="size-4" /> : <Share2 className="size-4" />}
                      <span className="max-sm:sr-only">{shareState === "copying" ? "Criando link…" : shareState === "copied" ? "Link copiado" : "Copiar link de compartilhamento"}</span>
                    </Button>
                    {task.share_enabled && (
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <Button size="icon-sm" variant="ghost" className="rounded-l-none border-l" onClick={handleRevokeShareLink} disabled={isRevokingShare} aria-label={isRevokingShare ? "Desativando…" : "Desativar link de compartilhamento"}>
                            <Link2Off className="size-4" />
                          </Button>
                        </TooltipTrigger>
                        <TooltipContent>Desativar link de compartilhamento</TooltipContent>
                      </Tooltip>
                    )}
                  </div>
                )}
                <Button size="sm" asChild>
                  <Link href={`/tasks/${task.id}/edit`}><Clapperboard className="size-4" />Abrir editor</Link>
                </Button>
              </>
            )}
            <Tooltip>
              <TooltipTrigger asChild>
                <Button size="icon-sm" variant="ghost" aria-label="Excluir geração" className="text-muted-foreground hover:bg-red-50 hover:text-red-600" onClick={() => setShowDeleteDialog(true)}>
                  <Trash2 className="size-4" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>Excluir geração</TooltipContent>
            </Tooltip>
          </div>
          )}
        </header>
      )}

      <div className="mt-8">
        {reconnecting && <p role="status" className="mb-4 text-sm text-muted-foreground">Reconectando às atualizações em tempo real. {readOnly ? "Esta geração ainda está em processamento." : "Seu vídeo ainda está em processamento."}</p>}

        {isActive && task ? (
          <div className="space-y-8">
            {task.source_type === "live" && task.live_embed && !task.live_stopping && <LiveWatch embed={task.live_embed} />}
            {task.status === "processing" && (
              <AssemblyShow
                show={show}
                message={progressMessage}
                live={task.source_type === "live"}
                clips={clips}
                onWatch={(clipId) => setFocusIndex(sortedClips.findIndex((clip) => clip.id === clipId))}
                onDownload={(clipId) => {
                  const ready = clips.find((clip) => clip.id === clipId);
                  if (ready) handleDownloadClip(ready);
                }}
              />
            )}
            <ProcessingPanel status={task.status} progress={progress} message={progressMessage} readyCount={clips.length} live={task.source_type === "live"} stopping={task.live_stopping} />
            {clips.length > 0 && (
              <div className="grid grid-cols-2 gap-x-4 gap-y-6 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
                {sortedClips.map(renderTile)}
              </div>
            )}
          </div>
        ) : !task ? (
          <KortesLoading className="min-h-[50vh]" size={72} />
        ) : task.status === "cancelled" && clips.length === 0 ? (
          <EmptyState icon={<PauseCircle className="size-7" />} title="Geração cancelada" body="Retome esta geração quando estiver pronto para continuar." />
        ) : task.status === "error" && clips.length === 0 ? (
          <EmptyState tone="error" icon={<AlertCircle className="size-7" />} title="Falha no processamento" body="Ocorreu um erro ao processar o seu vídeo. Clique em Retomar para tentar novamente de onde parou ou tente outro vídeo.">
            <Button asChild variant="outline"><Link href="/"><ArrowLeft className="size-4" />Voltar ao início</Link></Button>
          </EmptyState>
        ) : clips.length === 0 ? (
          <EmptyState icon={<AlertCircle className="size-7" />} title="Nenhum clipe gerado" body="A geração foi concluída, mas nenhum clipe foi identificado. O vídeo pode não ter momentos adequados para corte vertical.">
            <Button asChild><Link href="/"><ArrowLeft className="size-4" />Tentar outro vídeo</Link></Button>
          </EmptyState>
        ) : (
          <>
            {task.status !== "completed" ? (
              <div className="mb-5 rounded-2xl border bg-muted/40 px-5 py-4" role="status">
                <p className="text-sm font-semibold">
                  {task.status === "cancelled" ? "Geração cancelada. Estes cortes já estavam prontos." : "A geração parou antes do fim. Estes cortes já estavam prontos."}
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {task.status === "error" && progressMessage ? `${progressMessage} ` : ""}
                  {readOnly ? "" : "Você pode editar e baixar normalmente. “Retomar” faz os que faltam e mantém as suas edições."}
                </p>
              </div>
            ) : null}
            {task.watermark_removable && !readOnly ? (
              <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-brand/30 bg-brand-soft/60 px-5 py-4">
                <div>
                  <p className="text-sm font-semibold">Estes cortes ainda têm a marca d&apos;água</p>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    Eles foram feitos no plano grátis. Agora que você é Pro, o Kortes pode refazer todos sem a marca.
                  </p>
                </div>
                <Button size="sm" disabled={isApplyingSettings} onClick={() => void handleApplyProjectSettings()}>
                  {isApplyingSettings ? <Loader2 className="size-4 animate-spin" /> : null}
                  Refazer sem a marca
                </Button>
              </div>
            ) : null}
            <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
              <div className="inline-flex rounded-lg border bg-background p-0.5" role="tablist" aria-label="Ordenar clipes">
                {([["score", "Melhores primeiro"], ["timeline", "Linha do tempo"]] as const).map(([value, label]) => (
                  <button key={value} type="button" role="tab" aria-selected={sortBy === value} onClick={() => setSortBy(value)}
                    className={cn("h-7 rounded-md px-3 text-xs font-medium transition-colors", sortBy === value ? "bg-foreground text-background" : "text-muted-foreground hover:text-foreground")}>
                    {label}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <span className="hidden sm:inline">Baixar como</span>
                <Select value={exportPreset} onValueChange={setExportPreset}>
                  <SelectTrigger size="sm" aria-label="Formato de download" className="h-8 min-w-[112px] bg-background"><SelectValue /></SelectTrigger>
                  <SelectContent align="end">
                    <SelectItem value="original">Original</SelectItem>
                    {EXPORT_PRESETS.map((preset) => <SelectItem key={preset.id} value={preset.id}>{preset.label}</SelectItem>)}
                  </SelectContent>
                </Select>
              </div>
            </div>
            <div className="grid grid-cols-2 gap-x-4 gap-y-7 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
              {sortedClips.map(renderTile)}
            </div>
          </>
        )}
      </div>

      <ClipFocus
        clip={focusedClip}
        taskId={task?.id ?? String(params.id)}
        index={focusIndex ?? 0}
        total={sortedClips.length}
        busy={focusedClip ? pendingAction === focusedClip.id : false}
        editable={isTaskSettled(task?.status) && !readOnly}
        onNavigate={(delta) => setFocusIndex((i) => (i === null ? i : (i + delta + sortedClips.length) % sortedClips.length))}
        onClose={() => setFocusIndex(null)}
        onDownload={() => focusedClip && handleDownloadClip(focusedClip)}
        onDelete={readOnly ? undefined : () => { if (focusedClip) { setDeletingClipId(focusedClip.id); setFocusIndex(null); } }}
        hookTypeLabel={getHookTypeLabel}
        actions={focusedClip && task && isTaskSettled(task.status) ? (
          <>
            {!readOnly && (
              <ClipTitleButton
                key={`title-${focusedClip.id}`}
                taskId={task.id}
                clip={focusedClip}
                videoStyle={task.title_style}
                outputFormat={task.output_format}
                onChanged={() => fetchTaskStatus(0, 0, true)}
              />
            )}
            <ClipCoverButton taskId={task.id} clip={focusedClip} />
            {!readOnly && (
              <ClipAdjustButton
                taskId={task.id}
                clip={focusedClip}
                onAdjusted={() => fetchTaskStatus(0, 0, true)}
              />
            )}
            {!readOnly && <ClipPostTextsButton taskId={task.id} clip={focusedClip} />}
            <ClipPublishButton
              taskId={task.id}
              clip={focusedClip}
              connections={socialConnections}
              providers={socialProviders}
              onChanged={loadSocialPosts}
            />
          </>
        ) : null}
      >
        {focusedClip && (
          <ClipPostList
            posts={socialPosts.filter((post) => post.clip_id === focusedClip.id)}
            onChanged={loadSocialPosts}
          />
        )}
      </ClipFocus>

      <Sheet open={settingsSheetOpen} onOpenChange={setSettingsSheetOpen}>
        <SheetContent side="right" className="overflow-y-auto sm:max-w-md">
          <SheetHeader>
            <SheetTitle className="flex items-center gap-2"><Settings2 className="size-4" />Configurações da geração</SheetTitle>
            <SheetDescription>Configure fonte, legendas e limpeza para os clipes desta geração.</SheetDescription>
          </SheetHeader>
            <div className="space-y-5 px-4">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-gray-500">Fonte</label>
                <Select
                  value={projectFontFamily ?? FONT_TEMPLATE_DEFAULT_VALUE}
                  onValueChange={(value) =>
                    setProjectFontFamily(value === FONT_TEMPLATE_DEFAULT_VALUE ? null : value)
                  }
                >
                  <SelectTrigger>
                    <SelectValue placeholder="Padrão do modelo" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={FONT_TEMPLATE_DEFAULT_VALUE}>Padrão do modelo</SelectItem>
                    {availableFonts.map((font) => (
                      <FontSelectOption
                        key={font.name}
                        font={font}
                        isDeleting={deletingFontName === font.name}
                        onDelete={setFontToDelete}
                      />
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <CaptionSizeControl value={projectFontSize} onChange={setProjectFontSize} disabled={isApplyingSettings} />

              <div className="space-y-1.5">
                <div className="flex items-center justify-between">
                  <label className="text-xs font-medium text-gray-500">Cor</label>
                  <label className="flex items-center gap-1.5 text-xs text-gray-500 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={projectFontColor === null}
                      onChange={(e) => setProjectFontColor(e.target.checked ? null : "#FFFFFF")}
                      className="rounded"
                    />
                    Padrão do modelo
                  </label>
                </div>
                <div className="flex items-center gap-2">
                  <input
                    type="color"
                    value={projectFontColor ?? "#FFFFFF"}
                    onChange={(e) => setProjectFontColor(e.target.value)}
                    disabled={projectFontColor === null}
                    className="h-9 w-9 rounded border border-gray-300 cursor-pointer disabled:cursor-not-allowed"
                  />
                  <Input
                    value={projectFontColor ?? ""}
                    onChange={(e) => setProjectFontColor(e.target.value)}
                    disabled={projectFontColor === null}
                    placeholder="Padrão do modelo"
                  />
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-gray-500">Modelo de legenda</label>
                <Select value={projectCaptionTemplate} onValueChange={setProjectCaptionTemplate}>
                  <SelectTrigger>
                    <SelectValue>
                      {availableTemplates.find((t) => t.id === projectCaptionTemplate)?.name || "Selecione o estilo"}
                    </SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    {availableTemplates.map((template) => (
                      <SelectItem key={template.id} value={template.id}>
                        <div>
                          <div className="font-medium">{template.name}</div>
                          <div className="text-xs text-gray-500">{template.description}</div>
                        </div>
                      </SelectItem>
                    ))}
                    {availableTemplates.length === 0 && <SelectItem value="default">Padrão</SelectItem>}
                  </SelectContent>
                </Select>
              </div>

              <div className="rounded-lg border bg-gray-50 p-3 space-y-3">
                <div>
                  <div className="text-sm font-medium text-gray-900">Limpeza do corte</div>
                  <div className="text-xs text-gray-500">Aplica cortes de silêncio e palavras de preenchimento ao regenerar os clipes.</div>
                </div>

                <label className="flex items-center gap-2 text-sm text-gray-700">
                  <input
                    type="checkbox"
                    checked={projectCutLongPauses}
                    onChange={(e) => setProjectCutLongPauses(e.target.checked)}
                    className="rounded"
                  />
                  Encurtar pausas longas
                </label>

                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-gray-500">Limite de pausa (ms)</label>
                  <Input
                    type="number"
                    min={250}
                    max={3000}
                    step={50}
                    value={projectPauseThresholdMs}
                    onChange={(e) => setProjectPauseThresholdMs(e.target.value)}
                    disabled={!projectCutLongPauses}
                  />
                </div>

                <label className="flex items-center gap-2 text-sm text-gray-700">
                  <input
                    type="checkbox"
                    checked={projectRemoveFillerWords}
                    onChange={(e) => setProjectRemoveFillerWords(e.target.checked)}
                    className="rounded"
                  />
                  Remover palavras de preenchimento
                </label>

                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-gray-500">Palavras ou termos adicionais para cortar</label>
                  <Input
                    value={projectFilteredWords}
                    onChange={(e) => setProjectFilteredWords(e.target.value)}
                    placeholder="tipo assim, né, quer dizer"
                  />
                </div>
              </div>
            </div>

            <SheetFooter>
              <Button
                className="w-full"
                onClick={handleApplyProjectSettings}
                disabled={isApplyingSettings}
              >
                {isApplyingSettings ? "Aplicando..." : "Aplicar a todos os clipes"}
              </Button>
            </SheetFooter>
        </SheetContent>
      </Sheet>
      <AlertDialog open={fontToDelete !== null} onOpenChange={(open) => { if (!open) setFontToDelete(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader><AlertDialogTitle>Excluir fonte?</AlertDialogTitle>
            <AlertDialogDescription>Deseja excluir a fonte {fontToDelete?.display_name}? Esta ação não pode ser desfeita.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter><AlertDialogCancel>Manter fonte</AlertDialogCancel>
            <AlertDialogAction onClick={() => { if (fontToDelete) void handleDeleteFont(fontToDelete); setFontToDelete(null); }}>Excluir fonte</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog open={stopLiveOpen} onOpenChange={setStopLiveOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Parar a live?</AlertDialogTitle>
            <AlertDialogDescription>
              A gravação para agora e nenhum momento novo é procurado. Os cortes prontos ficam.
              {queuedLiveClips > 0
                ? ` Ainda há ${queuedLiveClips} ${queuedLiveClips === 1 ? "corte" : "cortes"} na fila.`
                : " O corte que estiver em montagem termina antes."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          {/* Stacked options: three side-by-side buttons do not fit the dialog. */}
          <AlertDialogFooter className="flex-col gap-2 sm:flex-col sm:justify-start sm:space-x-0">
            <AlertDialogAction
              className="h-auto w-full flex-col items-start gap-0.5 whitespace-normal py-2.5 text-left"
              onClick={() => void stopLive(false)}
            >
              <span>{queuedLiveClips > 0 ? "Parar e terminar a fila" : "Parar a live"}</span>
              <span className="text-xs font-normal opacity-75">
                {queuedLiveClips > 0
                  ? `${queuedLiveClips === 1 ? "O corte da fila fica pronto" : `Os ${queuedLiveClips} cortes da fila ficam prontos`} antes de encerrar.`
                  : "Encerra assim que o corte em montagem terminar."}
              </span>
            </AlertDialogAction>
            {queuedLiveClips > 0 && (
              <AlertDialogAction
                className="h-auto w-full flex-col items-start gap-0.5 whitespace-normal border bg-transparent py-2.5 text-left text-foreground hover:bg-accent"
                onClick={() => void stopLive(true)}
              >
                <span>Parar e descartar a fila</span>
                <span className="text-xs font-normal text-muted-foreground">Só o corte em montagem termina; a fila é descartada.</span>
              </AlertDialogAction>
            )}
            <AlertDialogCancel className="mt-0 w-full">Continuar gravando</AlertDialogCancel>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Delete generation confirmation */}
      <AlertDialog open={showDeleteDialog} onOpenChange={setShowDeleteDialog}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Excluir geração</AlertDialogTitle>
            <AlertDialogDescription>
              Tem certeza de que deseja excluir esta geração? Isso excluirá permanentemente todos os clipes e não pode ser desfeito.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isDeleting}>Cancelar</AlertDialogCancel>
            <AlertDialogAction onClick={handleDeleteTask} disabled={isDeleting} className="bg-red-600 hover:bg-red-700">
              {isDeleting ? "Excluindo..." : "Excluir"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Delete Clip Confirmation Dialog */}
      <AlertDialog open={!!deletingClipId} onOpenChange={(open) => !open && setDeletingClipId(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Excluir clipe</AlertDialogTitle>
            <AlertDialogDescription>
              Tem certeza de que deseja excluir este clipe? Esta ação não pode ser desfeita.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancelar</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => deletingClipId && handleDeleteClip(deletingClipId)}
              className="bg-red-600 hover:bg-red-700"
            >
              Excluir
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <UpgradeDialog
        open={upgradeReason !== null}
        onOpenChange={(open) => { if (!open) setUpgradeReason(null); }}
        reason={upgradeReason ?? { kind: "limit" }}
        billing={billingSummary}
        source="task_resume"
      />
    </main>
  );
}
