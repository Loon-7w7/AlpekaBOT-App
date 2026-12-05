# Empaquetado con PyInstaller (carpeta, sin consola). Se ejecuta desde scripts/release.py.
from PyInstaller.utils.hooks import collect_all

# faster-whisper (voz del asistente) lleva datos (VAD) y librerías nativas (ctranslate2, onnxruntime)
_extra = [collect_all(name) for name in ("faster_whisper", "ctranslate2", "onnxruntime", "av")]
a = Analysis(
    ["main.py"],
    datas=[("alpekabot/assets", "alpekabot/assets"), ("alpekabot/locales", "alpekabot/locales")]
    + [d for e in _extra for d in e[0]],
    # keyring elige su backend en tiempo de ejecución: PyInstaller no lo detecta solo
    binaries=[b for e in _extra for b in e[1]],
    hiddenimports=["keyring.backends.Windows"] + [h for e in _extra for h in e[2]],
    excludes=["pytest", "tests"],
)
# Las herramientas de desarrollo de WebEngine solo sirven para depurar páginas (83 MB)
a.datas = [d for d in a.datas if "qtwebengine_devtools_resources" not in d[0]]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="AlpekaBOT", console=False, upx=False,
          icon="alpekabot/assets/app.ico")
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="AlpekaBOT")
