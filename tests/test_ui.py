"""Teste de fumaça da janela, rodando sem tela (``offscreen``).

Não testa aparência — testa que as três telas montam, que a lista carrega e que
os botões refletem o estado do mundo. É o suficiente para pegar o erro que mais
dói numa UI Qt: quebrar na hora de abrir, na máquina do usuário.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from pzshare.adapters.registry import WorldRegistry, parse_repo
from pzshare.app import App
from pzshare.domain.errors import PzShareError
from pzshare.domain.sync_decision import SyncAction, SyncPlan
from pzshare.ui.main_window import MainWindow

from .conftest import build_save


class TokenStoreFalso:
    def __init__(self, token: str | None = "token") -> None:
        self._token = token

    def get_token(self):
        return self._token

    def set_token(self, token):
        self._token = token

    def clear_token(self):
        self._token = None


@pytest.fixture(scope="session")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def janela(qt_app, tmp_path: Path):
    zomboid = tmp_path / "Zomboid"
    build_save(zomboid)
    app = App(
        zomboid_dir=zomboid,
        registry=WorldRegistry(tmp_path / "worlds.json"),
        token_store=TokenStoreFalso(),
    )
    window = MainWindow(app)
    # A janela agenda `_ensure_signed_in` com `singleShot(0)`. Como nenhum teste
    # de tela gira o laço de eventos, esse disparo fica pendurado e sobra para o
    # primeiro teste que girar — e se o token já tiver sido limpo por outro
    # teste no meio do caminho, o que aparece é um diálogo modal que trava a
    # suíte inteira. Drenar aqui, com a sessão ainda válida, mata o problema na
    # origem em vez de cada teste ter que se defender dele.
    qt_app.processEvents()
    yield window
    window.close()


def test_a_janela_abre_e_lista_o_mundo_local(janela):
    pagina = janela.list_page
    assert len(pagina.cards) == 1
    assert pagina.cards[0].entry.name == "servertest"

    nome, onde, repo = pagina.row_texts(0)
    assert nome == "servertest"
    assert onde == "Neste computador"
    assert "não vinculado" in repo


def test_lista_vazia_explica_o_que_fazer(qt_app, tmp_path: Path):
    app = App(
        zomboid_dir=tmp_path / "vazio",
        registry=WorldRegistry(tmp_path / "worlds.json"),
        token_store=TokenStoreFalso(),
    )
    window = MainWindow(app)
    assert window.list_page.cards == []
    # `isHidden` e não `isVisible`, pelo mesmo motivo do banner lá embaixo: a
    # janela do teste nunca é exibida.
    assert not window.list_page.empty_state.isHidden()
    assert "botão Host" in window.list_page.hint.text()
    window.close()


def test_abrir_e_fechar_a_janela_varias_vezes_nao_derruba_o_processo(qt_app, tmp_path: Path):
    """Regressão de um crash real, e daqueles que não deixam rastro.

    Cada página guarda ``self.window``, e a janela guarda cada página: um ciclo
    que só o coletor desfaz. Enquanto a pilha de telas era o widget central
    direto, tudo bem. Ao pôr um widget embrulhando a pilha (para encaixar um
    cabeçalho), o PySide6 passou a liberar esse ciclo duas vezes — violação de
    acesso dentro do ``gc``, sem traceback de Python que sirva para alguma coisa.

    O cabeçalho foi para uma ``QToolBar``, que é a área que o ``QMainWindow`` já
    tem para isso, e a pilha voltou a ser o widget central. Este teste é o que
    percebe se alguém reintroduzir a camada do meio.
    """
    import gc

    zomboid = tmp_path / "Zomboid"
    build_save(zomboid)

    for volta in range(3):
        window = MainWindow(
            App(
                zomboid_dir=zomboid,
                registry=WorldRegistry(tmp_path / f"worlds-{volta}.json"),
                token_store=TokenStoreFalso(),
            )
        )
        qt_app.processEvents()
        window.close()
        del window
        gc.collect()


def test_clicar_no_cartao_abre_o_mundo(janela):
    """O cartão inteiro é o alvo. A tabela exigia selecionar a linha e depois
    achar o botão Abrir — dois passos para a única coisa que se faz ali."""
    abertos = []
    janela.open_world = abertos.append
    janela.list_page.refresh()
    janela.list_page.cards[0].activated.emit(janela.list_page.cards[0].entry)

    assert [e.name for e in abertos] == ["servertest"]


def test_o_detalhe_mostra_o_selo_e_habilita_o_botao_certo(janela):
    from pzshare.services.sync_service import WorldStatus

    status = WorldStatus(
        name="servertest",
        repo="joao/world-share-servertest",
        plan=SyncPlan(SyncAction.PULL, "Outra pessoa hospedou.", 1, 2),
        manifest=None,
        lock=None,
        local=janela.app.folder.find_world("servertest"),
    )
    janela.detail_page.show_status(status, [])

    assert "Desatualizado" in janela.detail_page.badge.text()
    assert janela.detail_page.sync_button.text() == "Baixar a versão do grupo"
    assert janela.detail_page.sync_button.isEnabled()


def test_mundo_em_dia_desabilita_o_sincronizar(janela):
    from pzshare.services.sync_service import WorldStatus

    status = WorldStatus(
        name="servertest",
        repo="joao/world-share-servertest",
        plan=SyncPlan(SyncAction.IN_SYNC, "Tudo em dia na versão 3.", 3, 3),
        manifest=None,
        lock=None,
        local=janela.app.folder.find_world("servertest"),
    )
    janela.detail_page.show_status(status, [])

    assert not janela.detail_page.sync_button.isEnabled()
    assert janela.detail_page.host_button.isEnabled()


def test_o_historico_de_sessoes_vira_tabela(janela):
    from pzshare.services.sync_service import WorldStatus

    status = WorldStatus(
        name="servertest",
        repo="joao/world-share-servertest",
        plan=SyncPlan(SyncAction.IN_SYNC, "Tudo em dia.", 2, 2),
        manifest=None,
        lock=None,
        local=None,
    )
    sessoes = [
        {
            "world_version": 2,
            "host": "amigo",
            "started_at": "2026-08-07T20:12:00Z",
            "duration_s": 7200,
            "save_bytes": 812_345_678,
        }
    ]
    janela.detail_page.show_status(status, sessoes)

    assert janela.detail_page.sessions.rowCount() == 1
    assert janela.detail_page.sessions.item(0, 1).text() == "amigo"
    assert janela.detail_page.sessions.item(0, 3).text() == "2h00"
    assert "MB" in janela.detail_page.sessions.item(0, 4).text()


def test_a_tela_de_sessao_mostra_progresso(janela):
    pagina = janela.session_page
    pagina.begin("servertest")
    assert not pagina.back_button.isEnabled()

    pagina.report("Empacotando o mundo…", 0.5)
    assert pagina.bar.value() == 50

    pagina.report("Medindo…", -1.0)
    assert pagina.bar.maximum() == 0  # barra indeterminada

    pagina.end()
    assert pagina.back_button.isEnabled()


# --------------------------------------------------------------------------- #
# Registro e links
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "link",
    [
        "https://github.com/joao/world-share-servertest",
        "https://github.com/joao/world-share-servertest/",
        "https://github.com/joao/world-share-servertest.git",
        "git@github.com:joao/world-share-servertest.git",
        "joao/world-share-servertest",
    ],
)
def test_qualquer_jeito_de_colar_o_link_funciona(link):
    """As pessoas colam o endereço da barra do navegador, não o `owner/nome`."""
    assert parse_repo(link) == "joao/world-share-servertest"


def test_link_sem_sentido_da_mensagem_util():
    with pytest.raises(PzShareError, match=r"github\.com"):
        parse_repo("meu mundo do zomboid")


def test_o_registro_sobrevive_ao_fechar_o_app(tmp_path: Path):
    caminho = tmp_path / "worlds.json"
    WorldRegistry(caminho).link("servertest", "joao/world-share-servertest")

    de_novo = WorldRegistry(caminho)
    assert de_novo.repo_for("servertest") == "joao/world-share-servertest"
    assert [k.world_name for k in de_novo.all()] == ["servertest"]


def test_registro_corrompido_nao_derruba_o_app(tmp_path: Path):
    caminho = tmp_path / "worlds.json"
    caminho.write_text("{ isto nao e json")
    assert WorldRegistry(caminho).all() == []


# --------------------------------------------------------------------------- #
# Login: as duas vias, as duas clicáveis
# --------------------------------------------------------------------------- #


def test_o_botao_de_criar_token_leva_a_pagina_com_a_permissao_marcada():
    """Sem o `scopes=repo` na URL, o usuário teria que achar a caixinha certa
    numa lista de trinta — que é onde a via do token deixava de ser clicável."""
    from pzshare.adapters.gh_auth import NEW_TOKEN_URL

    assert NEW_TOKEN_URL.startswith("https://github.com/settings/tokens/new")
    assert "scopes=repo" in NEW_TOKEN_URL


def test_sem_oauth_app_a_via_do_codigo_some_em_vez_de_dar_erro(janela):
    """Mostrar um erro sobre configuração que o usuário não fez não ajuda ninguém."""
    from pzshare.ui.dialogs import SignInDialog

    dialogo = SignInDialog(janela.app, janela)
    assert not dialogo.device_flow_available
    dialogo.start()

    assert dialogo._device_box.isHidden()
    assert dialogo.create_token_button.isEnabled()
    assert "token pessoal" in dialogo._separator.text()


def test_token_vazio_avisa_em_vez_de_nao_fazer_nada(janela):
    from pzshare.ui.dialogs import SignInDialog

    dialogo = SignInDialog(janela.app, janela)
    dialogo._use_token()
    assert "Cole o token" in dialogo._error.text()


# --------------------------------------------------------------------------- #
# Menu e configurações
# --------------------------------------------------------------------------- #


def test_o_menu_tem_conta_ferramentas_e_ajuda(janela):
    from PySide6.QtWidgets import QMenu

    titulos = [m.title() for m in janela.menuBar().findChildren(QMenu)]
    assert any("Conta" in t for t in titulos)
    assert any("Ferramentas" in t for t in titulos)
    assert any("juda" in t for t in titulos)


def test_o_menu_da_conta_reflete_a_sessao(janela):
    janela._refresh_account_menu("joao")
    assert "joao" in janela.account_action.text()
    assert not janela.sign_in_action.isEnabled()
    assert janela.sign_out_action.isEnabled()

    janela.app.token_store.clear_token()
    janela._refresh_account_menu()
    assert "Não conectado" in janela.account_action.text()
    assert janela.sign_in_action.isEnabled()
    assert not janela.sign_out_action.isEnabled()


def test_configuracoes_tem_botao_visivel_na_tela_de_mundos(janela):
    """Ninguém procura menu quando o jogo não é detectado."""
    assert janela.list_page.settings_button.isEnabled()
    assert "Configura" in janela.list_page.settings_button.text()


def test_a_tela_de_configuracoes_valida_a_pasta_apontada(janela, tmp_path: Path):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    dialogo.rows["zomboid_dir"].set_value(janela.app.folder.base)
    assert "servertest" in dialogo.rows["zomboid_dir"].badge.text()

    dialogo.rows["zomboid_dir"].set_value(tmp_path / "pasta-qualquer")
    assert "não parece uma pasta Zomboid" in dialogo.rows["zomboid_dir"].badge.text()


def test_a_tela_de_configuracoes_denuncia_o_jogo_ausente(janela):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    assert "não encontrado" in dialogo.rows["game_dir"].badge.text()


def test_a_tela_mostra_de_onde_vem_cada_valor(janela):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    texto = dialogo.origins.text()
    assert "Pasta Zomboid" in texto
    assert "detectado automaticamente" in texto


def test_a_tela_avisa_quando_uma_variavel_de_ambiente_manda_mais(janela, monkeypatch):
    """Salvar e não ver efeito é enlouquecedor; o aviso encerra o mistério."""
    from pzshare.ui.settings_dialog import SettingsDialog

    monkeypatch.setenv("PZSHARE_GAME_DIR", "/opt/pz")
    dialogo = SettingsDialog(janela.app, janela)
    assert "variável de ambiente" in dialogo.origins.text()
    assert "vence até ser removida" in dialogo.origins.text()


def test_o_que_a_tela_coleta_vira_configuracao(janela, tmp_path: Path):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    dialogo.rows["work_dir"].set_value(tmp_path / "disco-grande")
    coletado = dialogo.collect()

    assert coletado.work_dir == tmp_path / "disco-grande"
    assert coletado.game_dir is None  # campo vazio = detectar


def test_detectar_limpa_a_escolha(janela, tmp_path: Path):
    from pzshare.ui.settings_dialog import SettingsDialog

    dialogo = SettingsDialog(janela.app, janela)
    dialogo.rows["game_dir"].set_value(tmp_path / "algum-lugar")
    dialogo.rows["game_dir"].detect_button.click()

    assert dialogo.collect().game_dir is None


# --------------------------------------------------------------------------- #
# Sessão interrompida e desvincular
# --------------------------------------------------------------------------- #


def _status(acao, lock=None, lock_sha=None):
    from pzshare.services.sync_service import WorldStatus

    return WorldStatus(
        name="servertest",
        repo="joao/world-share-servertest",
        plan=SyncPlan(acao, "…", 1, 1),
        manifest=None,
        lock=lock,
        local=None,
        lock_sha=lock_sha,
    )


def test_o_banner_de_sessao_pendente_aparece_com_progresso_nao_publicado(janela):
    from datetime import UTC, datetime

    from pzshare.domain.models import Lock
    from pzshare.services.session_service import InterruptedSession

    lock = Lock("joao", datetime.now(UTC), 3, "0.1.0")
    interrompida = InterruptedSession(lock=lock, lock_sha="abc", local_is_dirty=True)

    janela.detail_page.show_status(_status(SyncAction.PUSH), [], interrompida)

    # `isHidden` e não `isVisible`: a janela do teste nunca é exibida, e
    # `isVisible` seria falso mesmo para um banner corretamente ligado — o que
    # faria os testes negativos passarem à toa.
    assert not janela.detail_page.resume_box.isHidden()
    assert "pendente" in janela.detail_page.resume_label.text()
    assert "ninguém do grupo consegue hospedar" in janela.detail_page.resume_label.text()


def test_sem_progresso_pendente_o_banner_nao_aparece(janela):
    from datetime import UTC, datetime

    from pzshare.domain.models import Lock
    from pzshare.services.session_service import InterruptedSession

    lock = Lock("joao", datetime.now(UTC), 3, "0.1.0")
    limpa = InterruptedSession(lock=lock, lock_sha="abc", local_is_dirty=False)

    janela.detail_page.show_status(_status(SyncAction.IN_SYNC), [], limpa)
    assert janela.detail_page.resume_box.isHidden()


def test_sem_sessao_interrompida_o_banner_fica_escondido(janela):
    janela.detail_page.show_status(_status(SyncAction.IN_SYNC), [], None)
    assert janela.detail_page.resume_box.isHidden()


def test_o_botao_de_desvincular_existe_na_tela_de_detalhe(janela):
    assert "Desvincular" in janela.detail_page.unlink_button.text()


def test_o_banner_de_lock_aparece_quando_outra_pessoa_hospeda(janela):
    from datetime import UTC, datetime

    from pzshare.domain.models import Lock

    lock = Lock("amigo", datetime(2026, 8, 12, 14, 5, tzinfo=UTC), 3, "0.1.0")
    janela.detail_page.show_status(_status(SyncAction.PULL, lock=lock), [])

    assert not janela.detail_page.lock_banner.isHidden()
    assert "amigo" in janela.detail_page.lock_banner.label.text()

    janela.detail_page.show_status(_status(SyncAction.IN_SYNC), [])
    assert janela.detail_page.lock_banner.isHidden()


# --------------------------------------------------------------------------- #
# Qual botão é o principal
# --------------------------------------------------------------------------- #
#
# Antes os dois tinham o mesmo peso, em todo estado. Quem abria a tela via duas
# opções igualmente convidativas e nenhuma pista de qual era a da vez — e clicar
# em Hospedar com o mundo desatualizado é justamente o caminho para o conflito
# que o app existe para evitar.


def test_com_o_mundo_em_dia_hospedar_e_o_botao_principal(janela):
    janela.detail_page.show_status(_status(SyncAction.IN_SYNC), [])
    assert janela.detail_page.host_button.property("variant") == "primary"
    assert janela.detail_page.sync_button.property("variant") == "secondary"


@pytest.mark.parametrize(
    "acao", [SyncAction.PULL, SyncAction.PUSH, SyncAction.INIT, SyncAction.CONFLICT]
)
def test_fora_disso_sincronizar_e_o_botao_principal(janela, acao):
    janela.detail_page.show_status(_status(acao), [])
    assert janela.detail_page.sync_button.property("variant") == "primary"
    assert janela.detail_page.host_button.property("variant") == "secondary"


def test_a_ordem_dos_botoes_nao_muda_com_o_estado(janela):
    """Só o peso muda. Trocar os botões de lugar entre dois refreshes moveria o
    alvo de baixo do cursor de quem já estava indo clicar."""
    layout = janela.detail_page.sync_button.parentWidget().layout()

    def posicoes():
        janela.detail_page.show_status(_status(SyncAction.IN_SYNC), [])
        antes = layout.indexOf(janela.detail_page.sync_button)
        janela.detail_page.show_status(_status(SyncAction.PULL), [])
        return antes, layout.indexOf(janela.detail_page.sync_button)

    antes, depois = posicoes()
    assert antes == depois


# --------------------------------------------------------------------------- #
# O que começa fechado
# --------------------------------------------------------------------------- #


def test_os_mods_comecam_recolhidos(janela):
    """A lista ocupava noventa pixels o tempo todo — inclusive para dizer
    "(nenhum)". Fechada, ela some do caminho e a contagem já responde."""
    secao = janela.detail_page.mods_section
    assert not secao.is_expanded()
    assert secao.content.isHidden()

    janela.detail_page.show_status(_status(SyncAction.IN_SYNC), [])
    assert "(0)" in secao.count.text()


def test_o_log_da_sessao_comeca_atras_de_detalhes(janela):
    assert not janela.session_page.details.is_expanded()


def test_uma_sessao_que_falha_abre_o_log_sozinha(janela, monkeypatch):
    """É a hora em que o log deixa de ser ruído e vira a única coisa que importa.

    O ``QMessageBox`` precisa ser silenciado: ``_session_failed`` abre um diálogo
    modal, e modal sem ninguém para fechar trava a suíte inteira.
    """
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: None))

    janela.session_page.begin("servertest")
    janela._session_failed("o GitHub recusou o envio", PzShareError("recusou"))

    assert janela.session_page.details.is_expanded()
    assert "recusou" in janela.session_page.log.toPlainText()


def test_terminada_a_sessao_o_aviso_de_nao_fechar_some(janela):
    pagina = janela.session_page
    pagina.begin("servertest")
    assert not pagina.aviso.isHidden()
    pagina.end()
    assert pagina.aviso.isHidden()
    assert pagina.back_button.property("variant") == "primary"


# --------------------------------------------------------------------------- #
# JobRunner: em que thread o resultado chega
# --------------------------------------------------------------------------- #
#
# Este bloco existe por causa de um crash real no Windows. Os callbacks eram
# ligados direto aos sinais do `Job`; como são lambdas, e lambda não é método de
# `QObject`, o PySide não tinha receptor de quem herdar afinidade de thread — a
# `AutoConnection` não virava fila e o `on_done` rodava na thread de trabalho.
# Ele mexe em widget, então o Qt6Gui morria com acesso inválido e o app fechava
# sem deixar rastro.
#
# Os testes de tela acima não pegavam isso porque chamam `show_status`
# diretamente. O que importa aqui não é o resultado — é a thread em que ele
# chega.


def _roda_o_runner(work, **callbacks):
    """Roda um job até o fim, girando o laço de eventos da thread principal.

    Girar o laço é o ponto: é ele que entrega as conexões em fila. Um teste que
    só desse ``thread.wait()`` passaria mesmo com o bug, porque aí o resultado
    chega pela via direta — na thread errada, que é justamente o que se quer
    flagrar.
    """
    from PySide6.QtCore import QCoreApplication, QDeadlineTimer, QEventLoop

    from pzshare.ui.workers import JobRunner

    acabou: list[bool] = []
    embrulhados = {}
    for nome, callback in callbacks.items():
        def embrulha(*args, _cb=callback, _final=nome in ("on_done", "on_error")):
            _cb(*args)
            if _final:
                acabou.append(True)

        embrulhados[nome] = embrulha

    runner = JobRunner()
    runner.start(work, **embrulhados)

    prazo = QDeadlineTimer(10_000)
    while not acabou and not prazo.hasExpired():
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)

    # Esperar `busy` cair não basta, e a diferença é uma corrida de verdade:
    # `busy` vira falso assim que o resultado é entregue, mas quem encerra a
    # thread é o `_settle`, que só roda depois, no `finished`. Entre um e outro o
    # runner ainda segura uma `QThread` viva — e como os testes abaixo descartam
    # o que este helper devolve, o coletor destrói essa QThread com a thread
    # ainda rodando. Aí o Qt aborta o processo inteiro com
    # "QThread: Destroyed while thread is still running", derrubando a suíte num
    # teste que não tem nada a ver com o problema.
    while (
        runner.busy or runner._thread is not None
    ) and not prazo.hasExpired():
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)

    assert acabou, "o job não terminou em 10 s"
    assert runner._thread is None, "a thread do job não foi encerrada em 10 s"
    return runner


def test_o_resultado_chega_na_thread_da_interface(qt_app):
    """O `on_done` **tem** que rodar na thread da UI: ele mexe em widget."""
    import threading

    principal = threading.current_thread().name
    anotado = {}

    def trabalho(progress):
        anotado["trabalho"] = threading.current_thread().name
        progress("a meio caminho", 0.5)
        return "resultado"

    _roda_o_runner(
        trabalho,
        on_progress=lambda *_: anotado.setdefault(
            "on_progress", threading.current_thread().name
        ),
        on_done=lambda res: anotado.update(
            on_done=threading.current_thread().name, resultado=res
        ),
    )

    assert anotado["resultado"] == "resultado"
    # O trabalho pesado sai da thread da interface...
    assert anotado["trabalho"] != principal
    # ...e tudo que volta para a janela entra nela de novo.
    assert anotado["on_progress"] == principal
    assert anotado["on_done"] == principal


def test_o_erro_tambem_chega_na_thread_da_interface(qt_app):
    """Mesmo motivo: o `on_error` abre `QMessageBox`."""
    import threading

    principal = threading.current_thread().name
    anotado = {}

    def trabalho(progress):
        raise PzShareError("mundo ocupado")

    _roda_o_runner(
        trabalho,
        on_error=lambda msg, err: anotado.update(
            thread=threading.current_thread().name, msg=msg, tipo=type(err)
        ),
    )

    assert anotado["thread"] == principal
    assert anotado["msg"] == "mundo ocupado"
    assert anotado["tipo"] is PzShareError


def test_o_runner_libera_a_vez_para_o_proximo_job(qt_app):
    """Depois de terminar, `busy` volta a ser falso e outro job entra."""
    runner = _roda_o_runner(lambda progress: 1, on_done=lambda res: None)
    assert not runner.busy


def test_o_callback_pode_encadear_a_etapa_seguinte(qt_app):
    """É assim que o botão Hospedar funciona: confere os mods, depois abre o jogo.

    A checagem prévia vai para um job (ela fala com o GitHub e travaria a
    janela); os diálogos e a sessão vêm no `on_done`. Se o runner ainda se
    achar ocupado nessa hora, a segunda etapa é recusada e o fluxo para com
    "já há uma operação em andamento" — sem hospedar nada.

    O erro estava em medir ocupação pela thread: quando o `on_done` roda, a
    thread ainda está viva, porque o `quit()` está na fila atrás dele.
    """
    from PySide6.QtCore import QCoreApplication, QDeadlineTimer, QEventLoop

    from pzshare.ui.workers import JobRunner

    runner = JobRunner()
    etapas: list[str] = []
    recusou: list[str] = []

    def segunda_etapa(_):
        etapas.append("fase 2")

    def primeira_pronta(_):
        etapas.append("fase 1")
        assert not runner.busy, "o runner ainda se achava ocupado no on_done"
        try:
            runner.start(lambda progress: "abriu o jogo", on_done=segunda_etapa)
        except RuntimeError as erro:
            recusou.append(str(erro))

    runner.start(lambda progress: "mods conferidos", on_done=primeira_pronta)

    prazo = QDeadlineTimer(10_000)
    while len(etapas) < 2 and not prazo.hasExpired():
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)

    assert not recusou, recusou
    assert etapas == ["fase 1", "fase 2"]
