import sys
from types import SimpleNamespace

from src import desktop_boot


def test_the_opening_screen_hears_the_count_grow_and_then_that_it_is_ready(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "src.main", SimpleNamespace())  # being imported: no app yet
    waits = []

    def sleep(_seconds):
        waits.append(1)
        monkeypatch.setitem(sys.modules, f"kortes_fake_{len(waits)}", SimpleNamespace())
        if len(waits) == 3:
            monkeypatch.setitem(sys.modules, "src.main", SimpleNamespace(app=object()))

    monkeypatch.setattr(desktop_boot.time, "sleep", sleep)
    desktop_boot.report()

    lines = capsys.readouterr().out.splitlines()
    counts = [int(line.split()[1]) for line in lines]
    assert counts == sorted(counts) and len(lines) == 4
    assert lines[-1].endswith(" ready")
