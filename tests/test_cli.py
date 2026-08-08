"""A CLI de ponta a ponta, contra o GitHub falso.

Este é o teste que mais se parece com o uso real: dois computadores, os mesmos
comandos que uma pessoa digitaria, e a verificação de que o mundo atravessa
inteiro. É também a prova de que a raiz de composição (``App``) liga as peças
certas — os testes de serviço montavam a pilha à mão.
"""

from __future__ import annotations

from datetime import UTC
from pathlib import Path

import pytest

from pzshare import app as app_module
from pzshare import cli
from pzshare.adapters.fingerprint import iter_files
from pzshare.adapters.gh_client import GitHubClient

from .conftest import build_save
from .fake_github import FakeGitHub

WORLD = "servertest"


class TokenStoreFalso:
    def __init__(self, token: str | None) -> None:
        self._token = token

    def get_token(self):
        return self._token

    def set_token(self, token):
        self._token = token

    def clear_token(self):
        self._token = None


@pytest.fixture()
def hub(monkeypatch) -> FakeGitHub:
    """Redireciona todo cliente HTTP do app para o GitHub falso."""
    fake = FakeGitHub()
    original = GitHubClient.__init__

    def com_transporte_falso(self, token, *, client=None):
        original(self, token, client=client or fake.client())

    monkeypatch.setattr(GitHubClient, "__init__", com_transporte_falso)
    return fake


def rodar(argv: list[str], zomboid: Path, hub: FakeGitHub, token: str, monkeypatch) -> int:
    """Executa a CLI como se tivesse sido digitada, na pasta Zomboid indicada."""
    hub.logins_by_token[token] = token.removeprefix("token-")

    real_init = app_module.App.__init__

    def com_token(self, **kwargs):
        kwargs.setdefault("token_store", TokenStoreFalso(token))
        kwargs.setdefault("registry", app_module.WorldRegistry(zomboid.parent / "worlds.json"))
        real_init(self, **kwargs)

    monkeypatch.setattr(app_module.App, "__init__", com_token)
    return cli.main(["--zomboid-dir", str(zomboid), *argv])


def tree(root: Path) -> dict[str, int]:
    return {str(p.relative_to(root)): st.st_size for p, st in iter_files(root)}


@pytest.fixture()
def pcs(tmp_path: Path):
    joao = tmp_path / "pc-joao" / "Zomboid"
    build_save(joao)
    amigo = tmp_path / "pc-amigo" / "Zomboid"
    amigo.mkdir(parents=True)
    return joao, amigo


def test_publicar_no_pc_do_joao_e_baixar_no_do_amigo(pcs, hub, monkeypatch, capsys):
    joao, amigo = pcs

    assert rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch) == 0
    saida = capsys.readouterr().out
    assert "publicado na versão 1" in saida

    repo = "joao/world-share-servertest"
    assert (repo, "manifest.json") in hub.files
    assert (repo, "world-v1") in [(r, t) for (r, t) in hub.releases]

    # o amigo vincula pelo link e baixa
    link = f"https://github.com/{repo}"
    assert rodar(["add", link], amigo, hub, "token-amigo", monkeypatch) == 0
    assert "vinculado" in capsys.readouterr().out

    assert rodar(["pull", WORLD], amigo, hub, "token-amigo", monkeypatch) == 0
    assert "versão 1" in capsys.readouterr().out

    assert tree(amigo / "Saves" / "Multiplayer" / WORLD) == tree(
        joao / "Saves" / "Multiplayer" / WORLD
    )
    assert (amigo / "Server" / f"{WORLD}.ini").is_file()
    assert (amigo / "db" / f"{WORLD}.db").is_file()


def test_status_relata_a_situacao_em_portugues(pcs, hub, monkeypatch, capsys):
    joao, _ = pcs
    rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch)
    capsys.readouterr()

    assert rodar(["status", WORLD], joao, hub, "token-joao", monkeypatch) == 0
    saida = capsys.readouterr().out
    assert "em dia" in saida
    assert "joao/world-share-servertest" in saida
    assert "versão 1 por joao" in saida


def test_list_mostra_o_mundo_local(pcs, hub, monkeypatch, capsys):
    joao, _ = pcs
    assert rodar(["list"], joao, hub, "token-joao", monkeypatch) == 0
    saida = capsys.readouterr().out
    assert WORLD in saida
    assert "local" in saida


def test_log_lista_as_sessoes(pcs, hub, monkeypatch, capsys):
    joao, _ = pcs
    rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch)
    capsys.readouterr()

    assert rodar(["log", WORLD], joao, hub, "token-joao", monkeypatch) == 0
    saida = capsys.readouterr().out
    assert "host" in saida
    assert "joao" in saida


def test_push_sem_nada_novo_avisa_e_nao_sobe(pcs, hub, monkeypatch, capsys):
    joao, _ = pcs
    rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch)
    capsys.readouterr()

    assert rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch) == 1
    assert "Nada a enviar" in capsys.readouterr().err
    assert len([t for (_, t) in hub.releases]) == 1


def test_pull_com_conflito_para_e_explica_as_opcoes(pcs, hub, monkeypatch, capsys):
    """Nunca sobrescrever sem o usuário escolher — nem pela linha de comando."""
    joao, amigo = pcs
    rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch)
    rodar(
        ["add", "https://github.com/joao/world-share-servertest"],
        amigo,
        hub,
        "token-amigo",
        monkeypatch,
    )
    rodar(["pull", WORLD], amigo, hub, "token-amigo", monkeypatch)

    # o amigo publica a v2 e o João joga offline por cima da v1
    (amigo / "Saves" / "Multiplayer" / WORLD / "region_0" / "amigo.bin").write_bytes(b"a" * 500)
    rodar(["push", WORLD], amigo, hub, "token-amigo", monkeypatch)
    (joao / "Saves" / "Multiplayer" / WORLD / "region_0" / "joao.bin").write_bytes(b"j" * 500)
    capsys.readouterr()

    assert rodar(["pull", WORLD], joao, hub, "token-joao", monkeypatch) == 2
    erro = capsys.readouterr().err
    assert "Conflito" in erro
    assert "--rescue" in erro and "--discard" in erro

    # e o save do João continua intacto
    assert (joao / "Saves" / "Multiplayer" / WORLD / "region_0" / "joao.bin").exists()


def test_rescue_guarda_o_save_e_baixa(pcs, hub, monkeypatch, capsys):
    joao, amigo = pcs
    rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch)
    rodar(
        ["add", "https://github.com/joao/world-share-servertest"],
        amigo,
        hub,
        "token-amigo",
        monkeypatch,
    )
    rodar(["pull", WORLD], amigo, hub, "token-amigo", monkeypatch)
    (amigo / "Saves" / "Multiplayer" / WORLD / "region_0" / "amigo.bin").write_bytes(b"a" * 500)
    rodar(["push", WORLD], amigo, hub, "token-amigo", monkeypatch)
    (joao / "Saves" / "Multiplayer" / WORLD / "region_0" / "joao.bin").write_bytes(b"j" * 500)
    capsys.readouterr()

    assert rodar(["pull", WORLD, "--rescue"], joao, hub, "token-joao", monkeypatch) == 0

    resgates = [t for (_, t) in hub.releases if t.startswith("orphan-")]
    assert resgates == ["orphan-v1-joao"]
    save = joao / "Saves" / "Multiplayer" / WORLD / "region_0"
    assert (save / "amigo.bin").exists() and not (save / "joao.bin").exists()


def test_unlock_recusa_lock_recente_sem_force(pcs, hub, monkeypatch, capsys):
    joao, _ = pcs
    rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch)

    from datetime import datetime

    from pzshare.domain.models import Lock

    repo = "joao/world-share-servertest"
    agora = Lock("outro", datetime.now(UTC), 1, "0.1.0")
    import json

    hub.put_file(repo, "lock.json", json.dumps(agora.to_json()).encode())
    capsys.readouterr()

    assert rodar(["unlock", WORLD], joao, hub, "token-joao", monkeypatch) == 1
    assert "pode estar jogando" in capsys.readouterr().err

    assert rodar(["unlock", WORLD, "--force"], joao, hub, "token-joao", monkeypatch) == 0
    assert json.loads(hub.files[(repo, "lock.json")])["holder"] is None


def test_link_invalido_devolve_erro_legivel(pcs, hub, monkeypatch, capsys):
    _, amigo = pcs
    assert rodar(["add", "isso nao e um link"], amigo, hub, "token-amigo", monkeypatch) == 1
    assert "github.com" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# Comandos de suporte
# --------------------------------------------------------------------------- #


def test_config_mostra_os_caminhos_e_a_origem_de_cada_um(pcs, hub, monkeypatch, capsys):
    """O comando que substitui "me manda um print" quando algo falha longe."""
    joao, _ = pcs
    assert rodar(["config"], joao, hub, "token-joao", monkeypatch) == 0

    saida = capsys.readouterr().out
    rotulos = ("Pasta Zomboid", "Pasta do Project Zomboid", "Pasta da Steam", "Pasta de trabalho")
    for rotulo in rotulos:
        assert rotulo in saida
    assert "argumento da linha de comando" in saida  # o --zomboid-dir do teste
    assert "detectado automaticamente" in saida
    assert "Mundos encontrados: 1" in saida


def test_config_sobrevive_ao_console_do_windows(pcs, hub, monkeypatch, capsys):
    """A saída tem que caber em cp1252, a tabela do console do Windows.

    Este teste existe por um defeito real: `cmd_config` imprimia `└─`, que não
    existe em cp1252, e o `.exe` morria de ``UnicodeEncodeError`` — num build
    windowed, pendurado num diálogo modal que ninguém podia fechar. Um runner de
    CI ficou 41 minutos travado nisso antes de alguém perceber.

    Rodando no Linux nada disso aparece, porque aqui a saída é UTF-8. Por isso a
    checagem é explícita: é o único jeito de o defeito falhar barato, aqui, em
    vez de caro, num runner Windows.
    """
    joao, _ = pcs
    assert rodar(["config"], joao, hub, "token-joao", monkeypatch) == 0

    capturado = capsys.readouterr()
    for fluxo, texto in (("stdout", capturado.out), ("stderr", capturado.err)):
        try:
            texto.encode("cp1252")
        except UnicodeEncodeError as erro:
            culpado = texto[erro.start : erro.end]
            raise AssertionError(
                f"{fluxo} tem caractere fora do cp1252: {culpado!r} "
                f"(U+{ord(culpado[0]):04X}) — o console do Windows não imprime isso."
            ) from erro


def test_config_denuncia_variavel_de_ambiente_mandando_mais(pcs, hub, monkeypatch, capsys):
    joao, _ = pcs
    monkeypatch.setenv("PZSHARE_GAME_DIR", "/opt/zomboid")

    rodar(["config"], joao, hub, "token-joao", monkeypatch)
    saida = capsys.readouterr().out

    assert "/opt/zomboid" in saida
    assert "variável de ambiente" in saida


def test_unlink_limpa_registro_e_estado(pcs, hub, monkeypatch, capsys):
    joao, _ = pcs
    rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch)
    estado = joao / "Saves" / "Multiplayer" / WORLD / ".pzshare" / "state.json"
    assert estado.is_file()
    capsys.readouterr()

    assert rodar(["unlink", WORLD], joao, hub, "token-joao", monkeypatch) == 0
    saida = capsys.readouterr().out

    assert "desvinculado" in saida
    assert "Nada foi apagado" in saida
    assert not estado.exists()
    assert (joao / "Saves" / "Multiplayer" / WORLD / "players.db").is_file()
    assert ("joao/world-share-servertest", "manifest.json") in hub.files


def test_apos_desvincular_o_status_vira_conflito_em_vez_de_sobrescrever(
    pcs, hub, monkeypatch, capsys
):
    """O caminho seguro: o app pergunta em vez de chutar qual lado é o novo."""
    joao, _ = pcs
    rodar(["push", WORLD], joao, hub, "token-joao", monkeypatch)
    rodar(["unlink", WORLD], joao, hub, "token-joao", monkeypatch)
    link = "https://github.com/joao/world-share-servertest"
    rodar(["add", link], joao, hub, "token-joao", monkeypatch)
    capsys.readouterr()

    rodar(["status", WORLD], joao, hub, "token-joao", monkeypatch)
    assert "CONFLITO" in capsys.readouterr().out
