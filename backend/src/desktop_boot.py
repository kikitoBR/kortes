"""Starts the desktop app's API and tells the opening screen how far it is.

Almost all of the wait is Python reading a few thousand modules from the disk (6 s, or 16 s and more right after
an install, while the antivirus looks at each one), so their number is the progress: ``kortes-boot 1240`` lines on the
output, read by ``desktop/src/services.js``. Run: ``python -m src.desktop_boot --port 8000``.
"""

import argparse
import sys
import threading
import time

EVERY_SECONDS = 0.2


def report() -> None:
    """Until ``src.main`` has its app, which is when every module is in."""
    last = 0
    while getattr(sys.modules.get("src.main"), "app", None) is None:
        count = len(sys.modules)
        if count != last:
            print(f"kortes-boot {count}", flush=True)
            last = count
        time.sleep(EVERY_SECONDS)
    print(f"kortes-boot {len(sys.modules)} ready", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    port = parser.parse_args().port
    threading.Thread(target=report, daemon=True).start()

    import uvicorn

    uvicorn.run("src.main:app", host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
