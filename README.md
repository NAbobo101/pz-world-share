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

Git LFS não serve: o plano grátis dá 1 GB, e o mundo já estoura isso na primeira
ou segunda sessão.

## Instalar

Peça o `PZWorldShare.exe` ao João e dê dois cliques. Não precisa de Git, nem de
Python, nem de conta em lugar nenhum além do GitHub.

Este repositório é privado, então o arquivo é distribuído a mão. Para conferir
que o que você recebeu é o que o GitHub construiu, compare o hash com o que
está nas notas da release:

```powershell
Get-FileHash PZWorldShare.exe -Algorithm SHA256
```

Se o Windows barrar na primeira execução (*"O Windows protegeu o seu PC"*):
**Mais informações** → **Executar assim mesmo**. Executável sem assinatura
digital é sempre barrado: assinar exigiria certificado pago.

Para rodar a partir do código:

```bash
pip install -e ".[gui,dev]"
pzshare            # abre a janela
pzshare --help     # ou use pela linha de comando
```

## Usando

1. **Entre no GitHub.** Clique em *Criar token no GitHub* — a página abre com a
   permissão certa já marcada; gere, copie e cole. (Quando este build tiver um
   OAuth App configurado, vira só um código de oito caracteres; veja
   [Para publicar um build](#para-publicar-um-build).)
2. **Escolha um mundo.** Os mundos deste computador aparecem sozinhos. Para
   entrar num mundo de outra pessoa, use *Adicionar por link do GitHub* e cole o
   endereço do repositório dela.
3. **Aperte Hospedar sessão.** O app sincroniza, confere os mods, trava o mundo
   em seu nome, abre o jogo — e quando você fechar, publica o backup e libera
   para o próximo.

Se o app não achar seus mundos ou o jogo (porque o Zomboid está num disco
secundário, por exemplo), abra **Configurações** e aponte a pasta. Cada linha
valida na hora (quantos mundos achou, se o executável está lá, quantos mods
você assinou) e o rodapé diz de onde veio cada valor.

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
pzshare config               # onde o app está procurando as coisas, e por quê
pzshare unlink servertest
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
pytest                    # 168 testes, sem tocar em rede
pytest tests/test_cli.py  # dois computadores simulados, fluxo completo
```

Os testes rodam contra um GitHub falso (`tests/fake_github.py`) que implementa o
`sha` como compare-and-swap — sem isso não daria para testar o lock, que é a
peça de que tudo depende.

### Para publicar um build

Enquanto não houver um OAuth App configurado, o login acontece por token
pessoal — clicável, mas com três passos a mais. Para ativar o código de oito
caracteres, registre o App **uma vez**:

1. github.com → foto do perfil → **Settings** → **Developer settings** →
   **OAuth Apps** → **New OAuth App**
2. *Application name*: `PZ World Share` · *Homepage URL* e *Authorization
   callback URL*: a URL deste repositório (o callback é obrigatório no
   formulário, mas o Device Flow nunca o usa)
3. Marque **Enable Device Flow**, logo abaixo do callback
4. **Register application** e copie o **Client ID**

O client secret não é necessário: o Device Flow foi desenhado para clientes que
não têm onde guardar um segredo — que é o caso de um `.exe` na máquina do
usuário. Pelo mesmo motivo, o `client_id` não é um vazamento.

Com o App registrado, crie a variável **`PZSHARE_CLIENT_ID`** em *Settings →
Secrets and variables → Actions → **Variables*** (Variables, não Secrets). O
próximo build a carimba dentro do executável — sem commit nenhum. Confirme com
`PZWorldShare.exe config`, que diz qual forma de login o build tem.

Pela linha de comando dá na mesma:

```bash
gh variable set PZSHARE_CLIENT_ID --body "<client_id>" -R NAbobo101/pz-world-share
gh variable list -R NAbobo101/pz-world-share   # confere
```

Tem que ser **Variable**, não Secret: um Secret sai mascarado como `***` quando
o workflow o escreve dentro do `_build.py`, e o build sairia sem Device Flow do
mesmo jeito — só que em silêncio.

### O token do `gh` precisa do escopo `workflow`

O GitHub recusa qualquer push que toque `.github/workflows/` se o token não
tiver o escopo `workflow` — mesmo com `repo` completo. O erro é claro
(`refusing to allow an OAuth App to create or update workflow`), mas só aparece
na hora do push, com o commit já pronto.

```bash
gh auth refresh -h github.com -s workflow
gh auth status                  # 'workflow' tem que aparecer na lista de escopos
```

Isto é **interativo e não roda de dentro do Claude Code**: o `gh` imprime um
código de 8 caracteres e espera um Enter para abrir o navegador. Rode num
terminal de verdade. Como o servidor é headless, o navegador não abre — abra
`https://github.com/login/device` em qualquer máquina e digite o código; ao
autorizar, o `gh` no servidor termina sozinho.

### Primeira publicação — o que ainda falta

Checklist da v0.1.0, em ordem. Pode apagar esta seção quando a release existir.

- [ ] `gh auth refresh -h github.com -s workflow` (seção acima) — **bloqueia
      todo o resto**; sem isso o commit do workflow não sobe
- [ ] Registrar o OAuth App e criar a variável `PZSHARE_CLIENT_ID` (seção
      *Para publicar um build*). Fazer **antes** da tag: assim a primeira
      release já sai com o login de oito caracteres, sem precisar de uma v0.1.1
      só para recarimbar o `.exe`
- [ ] `git push origin main` — publica o workflow no branch default, que é o
      pré-requisito para o botão *Run workflow* aparecer no Actions
- [ ] Build de teste sem gastar tag: `gh workflow run "Publicar release"` e
      `gh run watch`. É o único jeito de ver o runner **Windows**: o binário
      que se constrói aqui no Linux não prova nada sobre o `.exe`. No log do
      passo *Conferir que o .exe abre*, o `config` tem que dizer que o login é
      por código de oito caracteres
- [ ] `git tag v0.1.0 && git push origin --tags`
- [ ] Baixar o `.exe` num Windows, conferir o hash com `Get-FileHash` e abrir

Custo: o repositório é privado, então os minutos são cobrados, e o Windows
conta 2x: cerca de 9 min por execução completa, dos 2.000 por mês da conta
grátis.

### Publicar uma release

```bash
# 1. suba a versão nos dois lugares
#    src/pzshare/__init__.py  e  pyproject.toml
# 2. crie a tag — é ela que dispara o build
git tag v0.1.1 && git push --tags
```

O workflow roda testes e lint no Linux e, só se passarem, constrói o `.exe` num
runner Windows e publica a release com o SHA256 nas notas. **Commits e pushes
não consomem minutos da cota** — só a tag consome, uns 9 min por release.

Para testar o build sem gastar uma tag, use *Actions → Publicar release → Run
workflow*: ele constrói e anexa o `.exe` como artefato, sem criar release.

O build precisa rodar no Windows porque o PyInstaller não faz compilação
cruzada. Localmente, `pyinstaller pzshare.spec` gera um binário da plataforma em
que você está — útil para conferir o spec, inútil para distribuir.



### TODO

buscar uma forma de comprimir os arquivos de forma mais rápida.

