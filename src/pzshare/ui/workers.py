"""Trabalho pesado fora da thread da interface.

Não é firula: empacotar um save de 19 GB e subi-lo leva dezenas de minutos. Feito
na thread da UI, o Windows marcaria a janela como "não está respondendo" e o
usuário mataria o app no meio de um upload — deixando o mundo travado em nome
dele e o backup pela metade.

A volta é tão delicada quanto a ida: o resultado precisa chegar à janela **na
thread da interface**. Ver o comentário longo em ``JobRunner`` — é onde este
arquivo já derrubou o app no Windows.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal, Slot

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

    @Slot()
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
    """Segura a thread e o job vivos, e devolve o resultado na thread da UI.

    Duas coisas, e a segunda custou um crash.

    **Manter as referências.** Sem guardar ``QThread`` e ``Job``, o coletor de
    lixo do Python recolhe a thread no meio do caminho e o app fecha sozinho —
    um clássico de PySide que só aparece sob carga.

    **Entregar o resultado na thread certa.** Os sinais do ``Job`` são emitidos
    na thread de trabalho e não podem ser ligados direto às lambdas do chamador.
    Uma lambda não é método de um ``QObject``, então o PySide não tem receptor de
    quem herdar afinidade de thread: a ``Qt::AutoConnection`` não vira fila e o
    callback executa **na thread que emitiu**. Como os callbacks da janela mexem
    em widget (``show_status``, ``statusBar().showMessage``, ``QMessageBox``),
    isso é desenhar fora da thread da interface — no Windows, acesso inválido
    dentro do ``Qt6Gui.dll`` e o processo morre sem deixar traceback, porque o
    build ``--windowed`` não tem para onde escrever.

    Passar ``Qt.QueuedConnection`` explicitamente **não** resolve: sem receptor
    ``QObject``, o despacho continua na thread de origem. O que resolve é o que
    está abaixo — os sinais chegam a slots deste ``JobRunner``, que a
    ``MainWindow`` cria e que portanto mora na thread da interface. Aí a
    ``AutoConnection`` vira fila de verdade, e só então as lambdas do chamador
    são chamadas, já na thread certa.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: QThread | None = None
        self._job: Job | None = None
        self._on_progress: Callable[[str, float], None] | None = None
        self._on_done: Callable[[Any], None] | None = None
        self._on_error: Callable[[str, Exception], None] | None = None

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

        self._on_progress = on_progress
        self._on_done = on_done
        self._on_error = on_error

        thread = QThread()
        job = Job(work)
        job.moveToThread(thread)

        thread.started.connect(job.run)

        # Os três destinos são métodos de `self`, nunca as lambdas do chamador:
        # é isso, e só isso, que garante a troca de thread.
        job.progressed.connect(self._relay_progress)
        job.finished_ok.connect(self._relay_done)
        job.failed.connect(self._relay_error)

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

    # -- ponte: thread de trabalho -> thread da interface ------------------- #

    @Slot(str, float)
    def _relay_progress(self, label: str, fraction: float) -> None:
        if self._on_progress is not None:
            self._on_progress(label, fraction)

    @Slot(object)
    def _relay_done(self, result: Any) -> None:
        if self._on_done is not None:
            self._on_done(result)

    @Slot(str, object)
    def _relay_error(self, message: str, error: Exception) -> None:
        if self._on_error is not None:
            self._on_error(message, error)

    # -- limpeza ------------------------------------------------------------ #

    def _clear(self) -> None:
        """Solta thread e job depois que a thread realmente parou.

        O ``wait()`` não é enfeite: sem ele, largar a referência do ``Job``
        destrói, a partir da thread principal, um ``QObject`` cuja afinidade é
        uma thread que ainda pode estar desmontando o próprio laço de eventos.
        """
        thread, job = self._thread, self._job
        self._thread = None
        self._job = None
        self._on_progress = None
        self._on_done = None
        self._on_error = None

        if thread is not None:
            thread.wait()
            thread.deleteLater()
        if job is not None:
            job.deleteLater()
