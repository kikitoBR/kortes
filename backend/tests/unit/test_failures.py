from src import failures


def test_memory_errors_are_said_plainly():
    error = RuntimeError("[enforce fail at alloc_cpu.cpp:116] DefaultCPUAllocator: not enough memory: you tried to allocate 1801507200 bytes.")
    assert failures.user_message(error) == failures.MEMORY_MESSAGE
    assert failures.user_message(MemoryError()) == failures.MEMORY_MESSAGE
    assert failures.user_message(Exception("Não foi possível baixar o vídeo")) == "Não foi possível baixar o vídeo"
    assert failures.user_message(ValueError()).startswith("Algo deu errado")


def test_the_report_has_the_step_and_nothing_personal(monkeypatch):
    monkeypatch.setattr(failures, "memory_gb", lambda: 8)
    error = OSError(
        r"cannot open C:\Users\Maria Silva\AppData\Local\Kortes\media\abc.m4a with kl_abcdef123456 "
        "for maria@exemplo.com at https://x.test/v?token=segredo"
    )
    report = failures.failure_report(error, "Gerando a transcrição neste PC... 2%")
    assert report.startswith("Gerando a transcrição neste PC... 2% · OSError: cannot open …/abc.m4a")
    assert report.endswith("PC com 8 GB de memória")
    for private in ("Maria", "maria@", "kl_abc", "segredo"):
        assert private not in report
    assert len(failures.failure_report(Exception("x" * 2000), "etapa")) <= failures.REPORT_MAX


def test_a_cancelled_video_is_not_a_failure():
    assert failures.failure_report(Exception("Task cancelled"), "Baixando") == "Cancelado pelo cliente"
