# PyInstaller: gera um PZWorldShare.exe único.
#
#     pip install pyinstaller PySide6
#     pyinstaller pzshare.spec
#
# `--onefile` importa aqui: os amigos vão receber um arquivo e dar dois cliques.
# Um instalador seria mais uma coisa para dar errado antes de alguém conseguir
# jogar.

block_cipher = None

a = Analysis(
    ["src/pzshare/__main__.py"],
    pathex=["src"],
    binaries=[],
    datas=[],
    hiddenimports=[
        # keyring resolve o backend em tempo de execução, então o PyInstaller
        # não o enxerga sozinho e o app sairia sem onde guardar o token.
        "keyring.backends.Windows",
        "keyring.backends.SecretService",
        "keyring.backends.macOS",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        # Metade do PySide6 é coisa que este app não usa; sem podar, o .exe
        # passa de 200 MB à toa.
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.Qt3DCore",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtMultimedia",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "tkinter",
        "pytest",
    ],
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    name="PZWorldShare",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # sem janela preta atrás; a CLI continua funcionando por argumentos
    disable_windowed_traceback=False,
    icon=None,
)
