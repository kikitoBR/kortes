"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { CalendarClock, Loader2, Power, Radio, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { KortesLoading } from "@/components/kortes-loader";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { desktopBridge } from "@/lib/desktop-bridge";
import { isDesktop } from "@/lib/edition";
import {
  deleteLiveSchedule,
  hoursLabel,
  isCutting,
  listLiveSchedules,
  platformName,
  scheduleLive,
  updateLiveSchedule,
  type LiveSchedule,
} from "@/lib/live-schedules";
import { timeAgo } from "@/lib/generations";
import { cn } from "@/lib/utils";

const ALL_DAY = "all";
const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

function statusLine(schedule: LiveSchedule): { text: string; tone: "live" | "muted" | "error" } {
  if (!schedule.active) return { text: "Pausado", tone: "muted" };
  if (isCutting(schedule)) return { text: "Ao vivo: cortando agora", tone: "live" };
  switch (schedule.state) {
    case "offhours":
      return { text: `Fora do horário (${hoursLabel(schedule.hours_from, schedule.hours_to)})`, tone: "muted" };
    case "cut":
      return { text: "Esta live já foi cortada. Esperando a próxima.", tone: "muted" };
    case "error":
      return { text: schedule.last_error || "Não consegui começar. Tento de novo em alguns minutos.", tone: "error" };
    default:
      return {
        text: schedule.checked_at ? `Esperando a live · conferido ${timeAgo(schedule.checked_at)}` : "Esperando a live",
        tone: "muted",
      };
  }
}

function HoursPicker({
  from,
  to,
  disabled,
  onChange,
}: {
  from: number | null;
  to: number | null;
  disabled?: boolean;
  onChange: (from: number | null, to: number | null) => void;
}) {
  const allDay = from === null || to === null || from === to;
  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <Select
        value={allDay ? ALL_DAY : "window"}
        disabled={disabled}
        onValueChange={(value) => onChange(value === ALL_DAY ? null : 18, value === ALL_DAY ? null : 2)}
      >
        <SelectTrigger className="h-8 w-[150px]"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL_DAY}>O dia todo</SelectItem>
          <SelectItem value="window">Só num horário</SelectItem>
        </SelectContent>
      </Select>
      {allDay ? null : (
        <>
          <span className="text-muted-foreground">das</span>
          <Select value={String(from)} disabled={disabled} onValueChange={(value) => onChange(Number(value), to)}>
            <SelectTrigger className="h-8 w-[76px]"><SelectValue /></SelectTrigger>
            <SelectContent>{HOURS.map((hour) => <SelectItem key={hour} value={String(hour)}>{hour}h</SelectItem>)}</SelectContent>
          </Select>
          <span className="text-muted-foreground">às</span>
          <Select value={String(to)} disabled={disabled} onValueChange={(value) => onChange(from, Number(value))}>
            <SelectTrigger className="h-8 w-[76px]"><SelectValue /></SelectTrigger>
            <SelectContent>{HOURS.map((hour) => <SelectItem key={hour} value={String(hour)}>{hour}h</SelectItem>)}</SelectContent>
          </Select>
        </>
      )}
    </div>
  );
}

function OpenWithWindows() {
  const [value, setValue] = useState<boolean | null>(null);
  const [supported, setSupported] = useState(false);

  useEffect(() => {
    const bridge = desktopBridge();
    if (!bridge?.getOpenAtLogin) return;
    void bridge.getOpenAtLogin().then((enabled) => {
      if (enabled === null) return; // not installed (development)
      setSupported(true);
      setValue(enabled);
    });
  }, []);

  if (!supported) return null;
  return (
    <div className="flex items-start justify-between gap-4 rounded-2xl border bg-background px-5 py-4">
      <div>
        <p className="flex items-center gap-2 text-sm font-semibold"><Power className="size-4" />Abrir o Kortes junto com o Windows</p>
        <p className="mt-0.5 text-xs text-muted-foreground">
          Ele abre minimizado quando você liga o computador, para não perder nenhuma live agendada.
        </p>
      </div>
      <Switch
        checked={Boolean(value)}
        onCheckedChange={async (checked) => {
          const result = await desktopBridge()?.setOpenAtLogin?.(checked);
          setValue(Boolean(result));
        }}
        aria-label="Abrir o Kortes junto com o Windows"
      />
    </div>
  );
}

export default function LivesPage() {
  const [schedules, setSchedules] = useState<LiveSchedule[] | null>(null);
  const [url, setUrl] = useState("");
  const [hours, setHours] = useState<{ from: number | null; to: number | null }>({ from: null, to: null });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setSchedules(await listLiveSchedules());
    } catch {
      setSchedules((current) => current ?? []);
    }
  }, []);

  useEffect(() => {
    if (!isDesktop) return;
    void refresh();
    const timer = window.setInterval(refresh, 20_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const replace = (updated: LiveSchedule) =>
    setSchedules((current) => (current ?? []).map((item) => (item.id === updated.id ? updated : item)));

  const add = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!url.trim() || saving) return;
    setSaving(true);
    setError(null);
    try {
      await scheduleLive({ url: url.trim(), hours_from: hours.from, hours_to: hours.to });
      setUrl("");
      await refresh();
      toast.success("Canal agendado. O Kortes confere a cada minuto se ele entrou ao vivo.");
    } catch (addError) {
      setError(addError instanceof Error ? addError.message : "Não foi possível agendar.");
    } finally {
      setSaving(false);
    }
  };

  const change = async (schedule: LiveSchedule, values: Parameters<typeof updateLiveSchedule>[1]) => {
    setBusy(schedule.id);
    try {
      replace(await updateLiveSchedule(schedule.id, values));
    } catch (changeError) {
      toast.error(changeError instanceof Error ? changeError.message : "Não foi possível salvar.");
    } finally {
      setBusy(null);
    }
  };

  const remove = async (schedule: LiveSchedule) => {
    setBusy(schedule.id);
    try {
      await deleteLiveSchedule(schedule.id);
      setSchedules((current) => (current ?? []).filter((item) => item.id !== schedule.id));
    } catch (removeError) {
      toast.error(removeError instanceof Error ? removeError.message : "Não foi possível remover.");
    } finally {
      setBusy(null);
    }
  };

  if (!isDesktop) {
    return (
      <main className="mx-auto w-full max-w-3xl px-4 py-16 text-center text-sm text-muted-foreground">
        As lives agendadas existem só no Kortes Desktop.
      </main>
    );
  }

  return (
    <main className="mx-auto w-full max-w-3xl px-4 pb-16 pt-8 sm:px-8 md:pt-10">
      <h1 className="font-display text-3xl font-bold tracking-tight">Lives agendadas</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Quando um destes canais entrar ao vivo, o Kortes começa a cortar sozinho. O computador precisa estar ligado e o
        Kortes aberto (pode ficar minimizado); enquanto ele confere os canais, o Windows não entra em suspensão sozinho.
      </p>

      <form onSubmit={add} className="mt-8 space-y-4 rounded-2xl border bg-background p-5">
        <div className="space-y-2">
          <Label htmlFor="live-url">Link do canal</Label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              id="live-url"
              value={url}
              onChange={(event) => setUrl(event.target.value)}
              placeholder="twitch.tv/canal, kick.com/canal ou youtube.com/@canal"
              disabled={saving}
            />
            <Button type="submit" disabled={saving || !url.trim()} className="shrink-0">
              {saving ? <Loader2 className="size-4 animate-spin" /> : <CalendarClock className="size-4" />}
              Agendar
            </Button>
          </div>
        </div>
        <div className="space-y-2">
          <Label>Quando conferir</Label>
          <HoursPicker from={hours.from} to={hours.to} disabled={saving} onChange={(from, to) => setHours({ from, to })} />
        </div>
        <p className="text-xs text-muted-foreground">
          Usa os seus padrões de Configurações (duração, formato, título). Para escolher legenda e formato só para um canal,
          cole o link dele na tela Criar: se ele não estiver ao vivo, aparece a opção de agendar com aquelas opções.
        </p>
        {error ? <p className="text-sm text-red-600">{error}</p> : null}
      </form>

      <div className="mt-6 space-y-3">
        {schedules === null ? (
          <KortesLoading className="py-12" />
        ) : schedules.length === 0 ? (
          <p className="rounded-2xl border border-dashed px-5 py-10 text-center text-sm text-muted-foreground">
            Nenhum canal agendado ainda.
          </p>
        ) : (
          schedules.map((schedule) => {
            const status = statusLine(schedule);
            const cutting = schedule.active && isCutting(schedule);
            return (
              <div key={schedule.id} className="rounded-2xl border bg-background px-5 py-4">
                <div className="flex items-start justify-between gap-4">
                  <div className="min-w-0">
                    <p className="flex items-center gap-2 font-medium">
                      <span className="truncate">{schedule.title || schedule.url}</span>
                      <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-[11px] font-medium text-muted-foreground">
                        {platformName(schedule.platform)}
                      </span>
                    </p>
                    <p className="truncate text-xs text-muted-foreground">{schedule.url}</p>
                    <p
                      className={cn(
                        "mt-2 flex items-center gap-1.5 text-sm",
                        status.tone === "live" && "font-medium text-red-600",
                        status.tone === "muted" && "text-muted-foreground",
                        status.tone === "error" && "text-amber-700",
                      )}
                    >
                      {cutting ? <Radio className="size-3.5 animate-pulse" /> : null}
                      {status.text}
                      {cutting && schedule.last_task_id ? (
                        <Link href={`/tasks/${schedule.last_task_id}`} className="ml-1 font-medium text-foreground underline-offset-2 hover:underline">
                          Ver cortes
                        </Link>
                      ) : null}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <Switch
                      checked={schedule.active}
                      disabled={busy === schedule.id}
                      onCheckedChange={(active) => change(schedule, { active })}
                      aria-label={schedule.active ? "Pausar" : "Ativar"}
                    />
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      disabled={busy === schedule.id}
                      onClick={() => remove(schedule)}
                      aria-label="Remover canal"
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                </div>
                <div className="mt-3 border-t pt-3">
                  <HoursPicker
                    from={schedule.hours_from}
                    to={schedule.hours_to}
                    disabled={busy === schedule.id}
                    onChange={(from, to) =>
                      change(schedule, from === null || to === null ? { all_day: true } : { hours_from: from, hours_to: to })
                    }
                  />
                </div>
              </div>
            );
          })
        )}
      </div>

      <div className="mt-6">
        <OpenWithWindows />
      </div>
    </main>
  );
}
