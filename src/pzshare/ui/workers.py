"""Trabalho pesado fora da thread da interface.

Não é firula: empacotar um save de 19 GB e subi-lo leva dezenas de minutos. Feito
na thread da UI, o Windows marcaria a janela como "não está respondendo" e o
usuário mataria o app no meio de um upload — deixando o mundo travado em nome
dele e o backup pela metade.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

from ..domain.errors import PzShareError


class Job(QObject):
    """Executa uma função numa thread e reporta progresso, resultado e erro."""

    progressed = Signal(str, float)
    finished_ok = Signal(object)
    failed = Signal(str, object)

    def __init__(self, work: Callable[..., Any]) -> None:
        super().__init__()
        self._work = work
        self._cancelled = False

    def cancel(self) -> None:
        """Pede o cancelamento. O trabalho decide quando é seguro parar."""
        self._cancelled = True

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def report(self, label: str, fraction: float) -> None:
        self.progressed.emit(label, fraction)

    def run(self) -> None:
        try:
            result = self._work(progress=self.report)
        except PzShareError as erro:
            # Erro previsto: a mensagem já está escrita para o usuário.
            self.failed.emit(str(erro), erro)
        except Exception as erro:
            self.failed.emit(f"Erro inesperado: {erro}", erro)
        else:
            self.finished_ok.emit(result)


class JobRunner(QObject):
    """Segura a thread e o job vivos enquanto rodam.

    Sem guardar as duas referências, o coletor de lixo do Python recolhe a
    ``QThread`` no meio do caminho e o app fecha sozinho — um clássico de
    PySide que só aparece sob carga.
    """

    def __init__(self) -> None:
        super().__init__()
        self._thread: QThread | None = None
        self._job: Job | None = None

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    def start(
        self,
        work: Callable[..., Any],
        *,
        on_progress: Callable[[str, float], None] | None = None,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[str, Exception], None] | None = None,
    ) -> Job:
        if self.busy:
            raise RuntimeError("Já há uma operação em andamento.")

        thread = QThread()
        job = Job(work)
        job.moveToThread(thread)

        thread.started.connect(job.run)
        if on_progress:
            job.progressed.connect(on_progress)
        if on_done:
            job.finished_ok.connect(on_done)
        if on_error:
            job.failed.connect(on_error)

        job.finished_ok.connect(thread.quit)
        job.failed.connect(thread.quit)
        thread.finished.connect(self._clear)

        self._thread = thread
        self._job = job
        thread.start()
        return job

    def cancel(self) -> None:
        if self._job is not None:
            self._job.cancel()

    def _clear(self) -> None:
        if self._thread is not None:
            self._thread.deleteLater()
        self._thread = None
        self._job = None
