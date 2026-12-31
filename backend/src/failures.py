"""What went wrong with a video, said twice: plainly to the person using the app, and
in detail to the Kortes panel (Painel → Clientes), without anything that is theirs."""

from __future__ import annotations

import os
import re
import sys

_MEMORY = re.compile(
    r"not enough memory|DefaultCPUAllocator|unable to allocate|can't allocate|cannot allocate|"
    r"out of memory|paging file|arquivo de paginação|WinError 1455",
    re.IGNORECASE,
)
MEMORY_MESSAGE = (
    "Faltou memória no computador para este vídeo. Feche outros programas e clique em Retomar."
)
REPORT_MAX = 400


def is_memory_error(error: BaseException) -> bool:
    return isinstance(error, MemoryError) or bool(_MEMORY.search(str(error)))


def user_message(error: BaseException) -> str:
    """The line the app shows for a video that failed."""
    if is_memory_error(error):
        return MEMORY_MESSAGE
    return str(error).strip() or "Algo deu errado com este vídeo. Clique em Retomar para tentar de novo."


def scrub(text: str) -> str:
    """Without keys, links' parameters and the person's folders."""
    text = re.sub(r"\b(?:kl|ks|sk|pk)[_-][A-Za-z0-9_-]{6,}", "[chave]", text)
    text = re.sub(r"(?i)\bbearer\s+\S+", "[chave]", text)
    text = re.sub(r"\b[0-9a-fA-F]{32,}\b", "[chave]", text)
    text = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[e-mail]", text)
    text = re.sub(r"(https?://[^\s?#'\"]+)[?#][^\s'\"]*", r"\1", text)
    # Any folder path keeps only the file's name: C:\Users\Name\... has their name.
    text = re.sub(r"\b[A-Za-z]:[\\/]+(?:[^\\/:*?'\"<>|\n]+[\\/]+)+", "…/", text)
    text = re.sub(r"/(?:home|Users)/[^'\"\n]*/", "…/", text)
    return " ".join(text.split())


def memory_gb() -> int:
    """The computer's memory, in GB (0 when unknown)."""
    try:
        if sys.platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (name, ctypes.c_ulonglong)
                    for name in ("total", "free", "page_total", "page_free", "virtual_total", "virtual_free", "extended")
                ]

            status = Status()
            status.length = ctypes.sizeof(status)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return 0
            return round(status.total / 2**30)
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30)
    except Exception:
        return 0


def failure_report(error: BaseException, stage: str = "") -> str:
    """One line for the panel: the step, the error, and the PC's memory."""
    if str(error) == "Task cancelled":
        return "Cancelado pelo cliente"
    message = scrub(str(error))
    name = type(error).__name__
    detail = message if name == "Exception" and message else f"{name}: {message}" if message else name
    memory = memory_gb()
    tail = f" · PC com {memory} GB de memória" if memory else ""
    head = f"{scrub(stage).rstrip('. ')} · " if stage else ""
    room = REPORT_MAX - len(tail) - len(head)
    if len(detail) > room:  # a tool's log says what went wrong at its end
        detail = f"{detail[:90]} … {detail[-(room - 93):]}"
    return head + detail + tail
