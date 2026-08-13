# PyInstaller: gera um PZWorldShare.exe único.
#
#     pip install pyinstaller PySide6
#     pyinstaller pzshare.spec
#
# `--onefile` (um EXE recebendo binaries e datas direto, sem COLLECT) importa
# aqui: os amigos vão receber um arquivo e dar dois cliques. Um instalador seria
# mais uma coisa para dar errado antes de alguém conseguir jogar.
#
# Escrito para PyInstaller >= 6. A v6 removeu `block_cipher`, `cipher=` e
# `a.zipped_data`; um spec com eles quebra logo na primeira linha.

import os

# O CI grava este arquivo antes de chamar o PyInstaller. No Linux ele não
# existe — e `version=` só significa alguma coisa no Windows de qualquer forma.
VERSION_RESOURCE = "version_info.txt" if os.path.exists("version_info.txt") else None

a = Analysis(
    # `launcher.py`, não `src/pzshare/__main__.py`: o PyInstaller roda o script
    # de entrada como módulo de topo, e apontar direto para dentro do pacote
    # quebra todos os imports relativos. Veja o comentário em `launcher.py`.
    ["launcher.py"],
    pathex=["src"],
    binaries=[],
    datas=[],
    hiddenimports=[
        # O keyring resolve o backend em tempo de execução, então o PyInstaller
        # não o enxerga sozinho e o app sairia sem onde guardar o token.
        "keyring.backends.Windows",
        "keyring.backends.SecretService",
        "keyring.backends.macOS",
        "keyring.backends.fail",
        # Os ícones são SVG escrito dentro do `ui/icons.py`, e rasterizar SVG
        # precisa do Qt6Svg.dll mais o plugin `imageformats/qsvg`. O import é
        # estático lá, mas declarar aqui protege contra alguém torná-lo preguiçoso
        # depois — e a falha só apareceria no .exe, sem ícone nenhum.
        "PySide6.QtSvg",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Metade do PySide6 é coisa que este app não usa; sem podar, o .exe
        # passa de 200 MB à toa.
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtQuick3D",
        "PySide6.Qt3DCore",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtMultimedia",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtOpenGL",
        "PySide6.QtSql",
        "PySide6.QtTest",
        "tkinter",
        "pytest",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="PZWorldShare",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX fica DESLIGADO de propósito. Ele é o maior amplificador de falso
    # positivo de antivírus em executável PyInstaller, e como este binário vai
    # ser passado a mão pelo Discord, um alerta de vírus mata a adoção antes de
    # alguém abrir o app uma vez.
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    # Sem janela preta atrás da interface. A CLI continua funcionando por
    # argumentos: `__main__.py` se anexa ao console do Windows quando recebe
    # algum — veja o comentário lá.
    console=False,
    # LIGADO de propósito (isto é, o diálogo fica DESLIGADO). Num build windowed
    # o bootloader captura o traceback do processo filho e o mostra numa caixa
    # modal — que numa máquina sem ninguém olhando (um runner de CI, um script)
    # não fecha nunca: o processo pai fica pendurado até alguém matá-lo. Um
    # crash tem que virar código de saída diferente de zero, não uma espera
    # infinita. O preço é perder o traceback em janela; ele continua indo para o
    # console anexado, que é onde serve para alguma coisa.
    disable_windowed_traceback=True,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # Um binário identificado é menos suspeito para o SmartScreen que um
    # anônimo. Não substitui assinatura de código, mas é o que dá para fazer
    # sem certificado pago.
    version=VERSION_RESOURCE,
    icon=None,
)
