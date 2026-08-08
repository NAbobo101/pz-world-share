# PZ World Share

Revezamento de host para mundos multiplayer de **Project Zomboid**. O mundo mora
num repositório do GitHub que funciona ao mesmo tempo como backup e como log:
quem for jogar baixa a versão mais recente, hospeda, e ao fechar o jogo o app
publica o mundo de volta e registra a sessão.

O problema que ele resolve: um mundo hospedado pelo botão *Host* só existe no
disco de quem hospeda. Se essa pessoa não puder jogar, o grupo para. E copiar
pastas na mão quase sempre termina com duas pessoas jogando versões diferentes e
o progresso de alguém desaparecendo.

## Como funciona

| | |
|---|---|
| **O mundo** (500 MB – 19 GB, 130 mil arquivos) | Vai comprimido em `.tar.zst` como **asset de Release**, fatiado em volumes de 1900 MiB porque o GitHub para em 2 GiB por arquivo. |
| **O log** | Fica no Git: `manifest.json`, `lock.json`, `sessions/*.json` e os arquivos de config. O repositório inteiro cabe em algumas dezenas de KB. |
| **O revezamento** | Um `lock.json` escrito por *compare-and-swap*. Duas pessoas apertando "Hospedar" no mesmo minuto leem o mesmo `sha`; a primeira a escrever ganha e a segunda leva 409 do GitHub. Sem servidor no meio. |
| **O fim da sessão** | O app lança o `ProjectZomboid64.exe` como processo filho e espera ele sair. É aí que o backup dispara. |

Git LFS não serve: o plano grátis dá 1 GB, que um mundo estoura na primeira ou
segunda sessão.

## Instalar

Baixe o `PZWorldShare.exe` da última release e dê dois cliques. Não precisa de
Git, nem de Python, nem de conta em lugar nenhum além do GitHub.

Para rodar a partir do código:

```bash
pip install -e ".[gui,dev]"
pzshare            # abre a janela
pzshare --help     # ou use pela linha de comando
```

## Usando

1. **Entre no GitHub.** O app mostra um código de oito caracteres; você cola em
   github.com/login/device e pronto.
2. **Escolha um mundo.** Os mundos deste computador aparecem sozinhos. Para
   entrar num mundo de outra pessoa, use *Adicionar por link do GitHub* e cole o
   endereço do repositório dela.
3. **Aperte Hospedar sessão.** O app sincroniza, confere os mods, trava o mundo
   em seu nome, abre o jogo — e quando você fechar, publica o backup e libera
   para o próximo.

Pela linha de comando o fluxo é o mesmo:

```bash
pzshare login
pzshare list
pzshare status servertest
pzshare push servertest      # publica pela primeira vez (cria o repositório)
pzshare add https://github.com/fulano/world-share-servertest
pzshare pull servertest
pzshare host servertest      # sincroniza, abre o jogo, publica ao fechar
pzshare log servertest
```

## O que o app se recusa a fazer

Três decisões que ele nunca toma sozinho, porque errar significa apagar horas de
jogo de alguém:

- **Sobrescrever um save divergente.** Se as duas pontas avançaram, o resultado é
  `CONFLITO` e você escolhe: guardar o seu numa release paralela antes de baixar,
  ou descartá-lo. Nada é apagado antes de a versão nova estar baixada, conferida
  por sha256 e extraída.
- **Hospedar sem os mods.** Abrir o mundo sem os mesmos itens da Workshop apaga
  construções, veículos e itens dos jogadores. O app bloqueia e mostra os links.
- **Tomar o mundo de quem está jogando.** O lock só pode ser forçado depois de 12
  horas parado, e com confirmação explícita.

## Coisas que valem saber

- **O nome do mundo é intocável.** O `players.db` amarra os personagens ao nome do
  servidor; renomear a pasta separa cada jogador do seu personagem. O app nunca
  renomeia nada.
- **O `db/<nome>.db` vai junto.** Os guias de migração para servidor dedicado
  mandam deixá-lo de fora, mas ali a autenticação é outra. Entre dois hosts pelo
  próprio jogo, é esse arquivo que preserva os logins do grupo.
- **O convite do Steam muda a cada host.** Quem hospedar precisa mandar um convite
  novo — isso é do jogo, não do app.
- **Mods não vão no pacote.** São conteúdo da Workshop; o que viaja é a lista de
  IDs, e o app confere se você as tem antes de deixar hospedar.

## Desenvolvimento

```
src/pzshare/
├─ domain/      regras puras, zero I/O — é aqui que mora a decisão de sync
├─ ports.py     as fronteiras, como Protocols
├─ adapters/    disco, GitHub, Steam, compressão
├─ services/    orquestração de sync e de sessão
├─ ui/          PySide6 (casca fina)
├─ app.py       raiz de composição: o único lugar que escolhe implementações
└─ cli.py
```

```bash
pytest                    # 109 testes, sem tocar em rede
pytest tests/test_cli.py  # dois computadores simulados, fluxo completo
```

Os testes rodam contra um GitHub falso (`tests/fake_github.py`) que implementa o
`sha` como compare-and-swap — sem isso não daria para testar o lock, que é a
peça de que tudo depende.

### Para publicar um build

O Device Flow precisa de um OAuth App registrado uma vez em *Settings →
Developer settings → OAuth Apps*, com *Device Flow* habilitado. O `client_id`
vai em `adapters/gh_auth.py` (ele não é segredo — o Device Flow foi desenhado
para clientes que não conseguem guardar um). Enquanto ele estiver vazio, o app
cai no campo de Personal Access Token.

```bash
pyinstaller pzshare.spec
```
