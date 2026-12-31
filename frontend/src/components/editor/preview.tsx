"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  Pause,
  Play,
  SkipBack,
  SkipForward,
  Repeat,
  Scan,
  VolumeX,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Toggle } from "@/components/ui/toggle";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  cameraRect,
  clamp,
  editDuration,
  followsCamera,
  frameRect,
  gameplayTiles,
  heldX,
  isGameplay,
  isSplit,
  outputSize,
  outputTime,
  splitTiles,
  timecode,
  type EditDocument,
  type EditorState,
  type SplitBoxes,
  type WebcamBox,
} from "@/lib/editor/document";
import { drawEditorFrame, loadEditorFont } from "@/lib/editor/render";
import type { InspectorTab } from "./inspector";
import { Panel, ToolButton } from "./studio-ui";

interface Props {
  doc: EditDocument;
  asset: EditorState;
  endpoint: string;
  segmentIndex: number;
  select: (index: number) => void;
  time: number;
  onTime: (time: number) => void;
  seekRequest: { time: number; nonce: number };
  tab: InspectorTab;
  update: (change: (doc: EditDocument) => EditDocument, group?: string) => void;
  videoRef: React.RefObject<HTMLVideoElement | null>;
}
export function Preview({
  doc,
  asset,
  endpoint,
  segmentIndex,
  select,
  time,
  onTime,
  seekRequest,
  tab,
  update,
  videoRef,
}: Props) {
  const stageRef = useRef<HTMLDivElement>(null);
  const [previewWidth, setPreviewWidth] = useState(270);
  const canvasRef = useRef<HTMLCanvasElement>(null),
    audioRef = useRef<{ context: AudioContext; gain: GainNode } | null>(null);
  const [playing, setPlaying] = useState(false),
    [loop, setLoop] = useState(true),
    [guides, setGuides] = useState(false),
    [rate, setRate] = useState(1),
    [mediaError, setMediaError] = useState(false),
    [fontError, setFontError] = useState(false);
  const drag = useRef<{
    x: number;
    y: number;
    startX: number;
    startY: number;
    captionY: number;
    /** Layouts with two pictures: which one the drag started on. */
    zone: "frame" | "webcam" | "game" | "top" | "bottom";
    /** Following the camera: the picture is only held in place once dragged sideways. */
    following: boolean;
    webcam: WebcamBox | null;
    split: SplitBoxes | null;
  } | null>(null);
  const size = outputSize(doc, asset.width, asset.height);
  const gameplay = isGameplay(doc.framing),
    split = isSplit(doc.framing),
    following = followsCamera(doc.framing, asset.camera);
  // Where the webcam and the game show, in output pixels (for the labels).
  const labelTiles = isGameplay(doc.framing)
    ? (({ cam, game }) => [["Webcam", cam.tile], ["Jogo", game.tile]] as const)(
        gameplayTiles(doc.framing, asset.width, asset.height, size.width, size.height),
      )
    : isSplit(doc.framing)
      ? (({ top, bottom }) => [["Em cima", top.tile], ["Embaixo", bottom.tile]] as const)(
          splitTiles(doc.framing, asset.width, asset.height, size.width, size.height),
        )
      : null;
  const inWebcamTile = (px: number, py: number, w: number, h: number) => {
    if (!isGameplay(doc.framing)) return false;
    const { tile } = gameplayTiles(doc.framing, asset.width, asset.height, w, h).cam;
    return px >= tile.x && px <= tile.x + tile.width && py >= tile.y && py <= tile.y + tile.height;
  };
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const observer = new ResizeObserver(([entry]) =>
      setPreviewWidth(
        Math.min(
          entry.contentRect.width,
          (entry.contentRect.height * size.width) / size.height,
        ),
      ),
    );
    observer.observe(stage);
    return () => observer.disconnect();
  }, [size.width, size.height]);
  const play = useCallback(async () => {
    const video = videoRef.current;
    if (!video) return;
    if (!video.paused) {
      video.pause();
      return;
    }
    if (!audioRef.current && asset.hasAudio) {
      const context = new AudioContext();
      const gain = context.createGain();
      context.createMediaElementSource(video).connect(gain);
      gain.connect(context.destination);
      audioRef.current = { context, gain };
    }
    if (audioRef.current) {
      audioRef.current.gain.gain.value = doc.muted ? 0 : doc.volume;
      await audioRef.current.context.resume();
    }
    const s = doc.segments[segmentIndex];
    if (video.currentTime < s.start || video.currentTime >= s.end - 0.01)
      video.currentTime = s.start;
    await video.play().catch(() => setMediaError(true));
  }, [asset.hasAudio, doc, segmentIndex, videoRef]);
  useEffect(() => {
    void loadEditorFont(doc.captions.font)
      .then(() => setFontError(false))
      .catch(() => setFontError(true));
  }, [doc.captions.font]);
  useEffect(() => {
    const video = videoRef.current;
    if (video) {
      video.muted = doc.muted;
      video.playbackRate = rate;
    }
    if (audioRef.current)
      audioRef.current.gain.gain.value = doc.muted ? 0 : doc.volume;
  }, [doc.volume, doc.muted, rate, videoRef]);
  useEffect(() => {
    const video = videoRef.current;
    if (video) {
      video.currentTime = seekRequest.time;
      onTime(seekRequest.time);
    }
  }, [seekRequest, videoRef, onTime]);
  useEffect(
    () => () => {
      void audioRef.current?.context.close();
    },
    [],
  );
  useEffect(() => {
    let frame: number;
    const draw = () => {
      const canvas = canvasRef.current,
        video = videoRef.current;
      if (canvas && video && video.readyState >= 2) {
        const segment = doc.segments[segmentIndex] ?? doc.segments[0];
        if (!video.paused && video.currentTime >= segment.end - 0.012) {
          const next = segmentIndex + 1;
          if (next < doc.segments.length) {
            video.currentTime = doc.segments[next].start;
            select(next);
          } else if (loop) {
            video.currentTime = doc.segments[0].start;
            select(0);
          } else {
            video.pause();
            video.currentTime = segment.end;
          }
        }
        const context = canvas.getContext("2d");
        if (context)
          drawEditorFrame(
            context,
            doc,
            asset,
            video.videoWidth || asset.width,
            video.videoHeight || asset.height,
            {
              at: outputTime(
                doc,
                Math.min(segmentIndex, doc.segments.length - 1),
                video.currentTime,
              ),
              source: video.currentTime,
            },
            (rect) =>
              context.drawImage(video, rect.x, rect.y, rect.width, rect.height),
          );
      }
      frame = requestAnimationFrame(draw);
    };
    frame = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(frame);
  }, [asset, doc, loop, segmentIndex, select, videoRef]);
  const step = (direction: number) => {
    const video = videoRef.current;
    if (!video) return;
    video.pause();
    video.currentTime = clamp(
      video.currentTime + direction / asset.fps,
      0,
      asset.duration,
    );
    onTime(video.currentTime);
  };
  const hint = fontError
    ? "A fonte das legendas não pôde ser carregada. Verifique sua conexão antes de exportar."
    : tab === "framing"
      ? gameplay
        ? "Arraste a webcam ou o jogo para reenquadrar cada um"
        : split
          ? "Arraste cada pessoa para reenquadrar"
          : following
            ? "Seguindo quem fala · arraste para os lados para fixar a câmera"
        : "Arraste o vídeo para reenquadrar · legendas permanecem no lugar"
      : tab === "captions"
        ? "Arraste verticalmente para posicionar as legendas"
        : null;
  return (
    <Panel aria-label="Pré-visualização do vídeo">
      <div className="flex items-center justify-between gap-3 border-b px-4 py-2">
        <div className="flex items-center gap-2 text-sm font-semibold">
          Pré-visualização
          <span className="text-xs font-normal text-muted-foreground tabular-nums">
            {size.width} × {size.height} · {Math.round(asset.fps)} fps
          </span>
        </div>
        <Tooltip>
          <TooltipTrigger asChild>
            <Toggle
              size="sm"
              pressed={guides}
              onPressedChange={setGuides}
              aria-label="Área segura"
            >
              <Scan />
              <span className="hidden sm:inline">Área segura</span>
            </Toggle>
          </TooltipTrigger>
          <TooltipContent>Mostrar onde a interface das redes sociais cobre o vídeo</TooltipContent>
        </Tooltip>
      </div>
      <div
        ref={stageRef}
        className="relative flex h-[clamp(340px,calc(100dvh-640px),520px)] items-center justify-center bg-stone-950 bg-[radial-gradient(ellipse_at_50%_40%,var(--color-stone-800),transparent_70%)] px-6 py-5 max-md:h-[415px] max-md:px-4"
      >
        <div
          className="relative max-h-full max-w-full overflow-hidden rounded-md bg-black shadow-2xl ring-1 ring-white/10"
          style={{
            aspectRatio: `${size.width}/${size.height}`,
            width: `${previewWidth}px`,
          }}
        >
          <video
            ref={videoRef}
            crossOrigin="anonymous"
            src={`${endpoint}/media/clean.mp4`}
            preload="auto"
            playsInline
            className="hidden"
            onLoadedMetadata={() => {
              if (videoRef.current)
                videoRef.current.currentTime = seekRequest.nonce
                  ? seekRequest.time
                  : doc.segments[0].start;
            }}
            onTimeUpdate={(e) => onTime(e.currentTarget.currentTime)}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onEnded={() => {
              if (loop && videoRef.current) {
                select(0);
                videoRef.current.currentTime = doc.segments[0].start;
                void videoRef.current.play();
              } else setPlaying(false);
            }}
            onError={() => setMediaError(true)}
          />
          <canvas
            ref={canvasRef}
            width={Math.round((size.width / size.height) * 640)}
            height={640}
            aria-label="Pré-visualização do vídeo editado"
            className={`block h-full w-full touch-none ${tab === "framing" || tab === "captions" ? "cursor-move" : "cursor-default"}`}
            onPointerDown={(e) => {
              if (tab !== "framing" && tab !== "captions") return;
              const box = e.currentTarget.getBoundingClientRect();
              drag.current = {
                x: e.clientX,
                y: e.clientY,
                startX: followsCamera(doc.framing, asset.camera)
                  ? heldX(doc.framing, asset.camera, asset.width, asset.height, box.width, box.height, videoRef.current?.currentTime ?? 0)
                  : doc.framing.x,
                startY: doc.framing.y,
                captionY: doc.captions.y,
                following,
                zone: split ? (e.clientY - box.top < box.height / 2 ? "top" : "bottom") : !gameplay ? "frame" : inWebcamTile(e.clientX - box.left, e.clientY - box.top, box.width, box.height) ? "webcam" : "game",
                webcam: doc.framing.webcam ?? null,
                split: doc.framing.split ?? null,
              };
              e.currentTarget.setPointerCapture(e.pointerId);
            }}
            onPointerMove={(e) => {
              if (!drag.current) return;
              const box = e.currentTarget.getBoundingClientRect(),
                deltaX = e.clientX - drag.current.x,
                deltaY = e.clientY - drag.current.y;
              const start = drag.current;
              if (tab === "framing" && isSplit(doc.framing) && start.split && (start.zone === "top" || start.zone === "bottom")) {
                const side = start.zone,
                  { rect } = splitTiles(doc.framing, asset.width, asset.height, box.width, box.height)[side],
                  from = start.split[side];
                const moved = {
                  ...start.split,
                  ...doc.framing.split,
                  [side]: {
                    ...from,
                    x: clamp(from.x - deltaX / rect.width, 0, 1 - from.w),
                    y: clamp(from.y - deltaY / rect.height, 0, 1 - from.h),
                  },
                };
                update((d) => ({ ...d, framing: { ...d.framing, split: moved } }), `drag-${side}`);
                return;
              }
              if (tab === "framing" && start.zone !== "frame" && isGameplay(doc.framing)) {
                const tiles = gameplayTiles(
                  doc.framing,
                  asset.width,
                  asset.height,
                  box.width,
                  box.height,
                );
                if (start.zone === "webcam" && start.webcam) {
                  // Content follows the pointer, so the box moves the other way.
                  const { rect } = tiles.cam,
                    webcam = {
                      ...start.webcam,
                      x: clamp(
                        start.webcam.x - deltaX / rect.width,
                        0,
                        1 - start.webcam.w,
                      ),
                      y: clamp(
                        start.webcam.y - deltaY / rect.height,
                        0,
                        1 - start.webcam.h,
                      ),
                    };
                  update(
                    (d) => ({ ...d, framing: { ...d.framing, webcam } }),
                    "drag-webcam",
                  );
                } else if (start.zone === "game") {
                  const { tile, rect } = tiles.game,
                    x = clamp(
                      start.startX +
                        (Math.abs(tile.width - rect.width) > 1
                          ? deltaX / (tile.width - rect.width)
                          : 0),
                      0,
                      1,
                    ),
                    y = clamp(
                      start.startY +
                        (Math.abs(tile.height - rect.height) > 1
                          ? deltaY / (tile.height - rect.height)
                          : 0),
                      0,
                      1,
                    );
                  update(
                    (d) => ({ ...d, framing: { ...d.framing, x, y } }),
                    "drag-frame",
                  );
                }
                return;
              }
              if (tab === "captions") {
                const y = clamp(
                  drag.current.captionY + deltaY / box.height,
                  0.1,
                  0.9,
                );
                update(
                  (d) => ({ ...d, captions: { ...d.captions, y } }),
                  "drag-caption",
                );
              } else {
                const rect = following
                  ? cameraRect(doc.framing, asset.camera!, asset.width, asset.height, box.width, box.height, 0)
                  : frameRect(
                      doc.framing,
                      asset.width,
                      asset.height,
                      box.width,
                      box.height,
                    );
                if (start.following && Math.abs(deltaX) > 4 && rect.width - box.width > 1) start.following = false;
                const x = clamp(
                    drag.current.startX +
                      (Math.abs(box.width - rect.width) > 1
                        ? deltaX / (box.width - rect.width)
                        : 0),
                    0,
                    1,
                  ),
                  y = clamp(
                    drag.current.startY +
                      (Math.abs(box.height - rect.height) > 1
                        ? deltaY / (box.height - rect.height)
                        : 0),
                    0,
                    1,
                  );
                update(
                  (d) => ({
                    ...d,
                    framing: start.following ? { ...d.framing, y } : { ...d.framing, x, y, follow: false },
                  }),
                  "drag-frame",
                );
              }
            }}
            onPointerUp={() => {
              drag.current = null;
            }}
            onPointerCancel={() => {
              drag.current = null;
            }}
          />
          {tab === "framing" && labelTiles && (
            <div aria-hidden className="pointer-events-none absolute inset-0">
              {labelTiles.map(([name, tile]) => (
                <div
                  key={name}
                  className="absolute border border-dashed border-white/70"
                  style={{
                    left: `${(tile.x / size.width) * 100}%`,
                    top: `${(tile.y / size.height) * 100}%`,
                    width: `${(tile.width / size.width) * 100}%`,
                    height: `${(tile.height / size.height) * 100}%`,
                  }}
                >
                  <span className="absolute left-1.5 top-1.5 rounded bg-black/60 px-1.5 py-0.5 text-[10px] font-medium text-white">
                    {name}
                  </span>
                </div>
              ))}
            </div>
          )}
          {guides && (
            <div className="pointer-events-none absolute inset-x-[8%] top-[10%] bottom-[20%] rounded-lg border border-dashed border-white/60">
              <span className="absolute -top-5 text-[10px] text-white/70">
                Mantenha o conteúdo importante aqui
              </span>
            </div>
          )}
          {mediaError && (
            <div className="absolute inset-0 flex flex-col justify-center gap-3 bg-stone-950/90 p-5 text-center text-sm text-white">
              <p>Não foi possível carregar a pré-visualização.</p>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setMediaError(false);
                  videoRef.current?.load();
                }}
              >
                Tentar novamente
              </Button>
            </div>
          )}
        </div>
        {hint && (
          <p
            className={`absolute inset-x-0 bottom-1.5 px-4 text-center text-[11px] ${fontError ? "text-amber-300" : "text-stone-400"}`}
          >
            {hint}
          </p>
        )}
      </div>
      <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2 border-t px-3 py-2.5 sm:px-4">
        <div className="flex items-center gap-1">
          <Tooltip>
            <TooltipTrigger asChild>
              <Toggle
                size="sm"
                aria-label="Repetir edição selecionada"
                pressed={loop}
                onPressedChange={setLoop}
              >
                <Repeat />
              </Toggle>
            </TooltipTrigger>
            <TooltipContent>Repetir reprodução</TooltipContent>
          </Tooltip>
          <Select
            value={String(rate)}
            onValueChange={(value) => setRate(Number(value))}
          >
            <SelectTrigger
              size="sm"
              aria-label="Velocidade de reprodução"
              className="h-8 w-[4.5rem] border-transparent shadow-none hover:bg-accent tabular-nums"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {[0.5, 0.75, 1, 1.25, 1.5, 2].map((n) => (
                <SelectItem key={n} value={String(n)}>
                  {n}×
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="flex items-center gap-1">
          <ToolButton
            label="Quadro anterior"
            shortcut="←"
            onClick={() => step(-1)}
          >
            <SkipBack />
          </ToolButton>
          <Button
            size="icon-lg"
            className="rounded-full"
            aria-label={playing ? "Pausar" : "Reproduzir"}
            onClick={() => void play()}
          >
            {playing ? (
              <Pause className="fill-current" />
            ) : (
              <Play className="ml-0.5 fill-current" />
            )}
          </Button>
          <ToolButton label="Próximo quadro" shortcut="→" onClick={() => step(1)}>
            <SkipForward />
          </ToolButton>
        </div>
        <div className="flex items-center justify-end gap-2 text-xs tabular-nums">
          {doc.muted && (
            <VolumeX
              aria-label="Silenciado"
              className="size-3.5 text-muted-foreground"
            />
          )}
          <span className="whitespace-nowrap font-medium">
            {timecode(
              clamp(
                outputTime(
                  doc,
                  Math.min(segmentIndex, doc.segments.length - 1),
                  time,
                ),
                0,
                editDuration(doc),
              ),
            )}
            <span className="font-normal text-muted-foreground max-sm:hidden">
              {" "}
              / {timecode(editDuration(doc))}
            </span>
          </span>
        </div>
      </div>
    </Panel>
  );
}
