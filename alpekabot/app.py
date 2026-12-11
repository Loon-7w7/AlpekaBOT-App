"""Arranque de la aplicación: logging, Qt y el bucle asyncio integrado (qasync)."""

from __future__ import annotations

import logging
import os
import signal
import sys
from logging.handlers import RotatingFileHandler
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from .i18n import _
from . import APP_NAME, __version__
from .paths import LOG_DIR, ensure_dirs

# Lo pesado (aiohttp, twitchAPI, la ventana…) se importa en run(), con la pantalla de carga ya visible
if TYPE_CHECKING:
    from .ui.log_panel import QtLogHandler
    from .ui.main_window import MainWindow

log = logging.getLogger(__name__)

_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


def _setup_logging() -> QtLogHandler:
    from .ui.log_panel import QtLogHandler

    ensure_dirs()
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)

    file_handler = RotatingFileHandler(
        LOG_DIR / "alpekabot.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(_FORMAT))
    root.addHandler(file_handler)

    # Con pythonw no hay consola (sys.stderr es None)
    if sys.stderr is not None:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):  # consola de Windows (cp1252) -> UTF-8
                stream.reconfigure(encoding="utf-8", errors="replace")
        console = logging.StreamHandler()
        console.setLevel(logging.INFO)
        console.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(console)

    ui_handler = QtLogHandler()
    ui_handler.setLevel(logging.INFO)
    ui_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s  %(message)s", "%H:%M:%S"))
    root.addHandler(ui_handler)

    # Librerías muy habladoras: solo avisos en adelante
    for noisy in ("twitchAPI", "aiohttp", "asyncio", "qasync"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    def _excepthook(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):  # Ctrl+C: no es un error
            _request_close()
            return
        log.critical("Excepción no controlada", exc_info=(exc_type, exc, tb))

    sys.excepthook = _excepthook
    return ui_handler


_window: MainWindow | None = None
_close_requested = False


def _request_close() -> None:
    """Cierra la ventana con el cierre ordenado (desconecta plataformas, borra suscripciones...).

    Un segundo Ctrl+C fuerza la salida por si el cierre ordenado se queda colgado.
    """
    global _close_requested
    if _window is None or _close_requested:
        log.warning("Saliendo sin el cierre ordenado")
        QApplication.quit()
        return
    _close_requested = True
    log.info("Ctrl+C recibido: cerrando AlpekaBOT… (pulsa Ctrl+C otra vez para forzar)")
    QTimer.singleShot(0, _window.quit_app)


def _install_sigint_handler() -> QTimer:
    """Ctrl+C en la consola cierra la app de forma ordenada en vez de lanzar KeyboardInterrupt.

    Python solo atiende las señales cuando ejecuta código Python; el temporizador
    le da esa oportunidad aunque Qt esté esperando eventos.
    """
    signal.signal(signal.SIGINT, lambda *_args: _request_close())
    wakeup = QTimer()
    wakeup.timeout.connect(lambda: None)
    wakeup.start(250)
    return wakeup


_QT_NOISE = ("GPUInfo not initialized",)  # avisos de QtWebEngine sin GPU: no son un fallo


def _quiet_qt_noise() -> None:
    """Descarta los avisos de Qt conocidos e inofensivos; el resto sale por stderr como siempre."""
    from PySide6.QtCore import qInstallMessageHandler

    def handler(_mode, _context, message: str) -> None:
        if sys.stderr is not None and not any(noise in message for noise in _QT_NOISE):
            print(message, file=sys.stderr, flush=True)

    qInstallMessageHandler(handler)


def run() -> int:
    _quiet_qt_noise()
    # El idioma se fija ANTES de importar la interfaz: los textos fijos de cada módulo se traducen al importarlo
    from . import i18n

    i18n.set_language(i18n.saved_language())
    # El reproductor de canciones debe poder sonar sin que hagas clic en la página
    # Menos memoria de Chromium (el vídeo está oculto y solo importa el audio): sin GPU, un solo proceso de
    # render y sin funciones que no usamos. Medido: unos 100 MB menos sonando, a cambio de ~3 puntos de CPU.
    os.environ.setdefault(
        "QTWEBENGINE_CHROMIUM_FLAGS",
        "--autoplay-policy=no-user-gesture-required --disable-gpu --renderer-process-limit=1 "
        "--disable-features=Translate,BackForwardCache,MediaRouter --log-level=3",
    )
    # Ventanas de Qt siempre con RHI: sin esto, al cargar la primera canción Chromium cambia el modo de dibujo
    # y Qt recrea la ventana nativa (parpadeo y se pierde el marco propio: ya no se podía redimensionar).
    os.environ.setdefault("QT_WIDGETS_RHI", "1")
    import PySide6.QtWebEngineWidgets  # noqa: F401 (QtWebEngine exige importarse antes de crear QApplication)

    from .ui.splash import Splash
    from .ui.theme import ASSETS, apply_dark_theme

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
    apply_dark_theme(app)
    splash = Splash()
    splash.start()

    splash.step(_("Loading modules…"), 0.1)
    ui_handler = _setup_logging()
    log.info("Iniciando %s %s", APP_NAME, __version__)
    import asyncio

    import qasync

    from .bot import AlpekaBot
    from .config import AppConfig
    from .ui.main_window import MainWindow

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    splash.step(_("Getting the bot ready…"), 0.45)
    bot = AlpekaBot(AppConfig.load())
    splash.step(_("Building the screens…"), 0.55)
    window = MainWindow(bot, ui_handler, progress=splash.step)
    global _window
    _window = window
    sigint_wakeup = _install_sigint_handler()  # noqa: F841 (debe seguir vivo)
    splash.step(_("Ready"), 1.0)
    # --tray (inicio con Windows): sin ventana, solo el icono de la bandeja
    if not ("--tray" in sys.argv and bot.config.ui.close_to_tray and window._tray.isVisible()):
        window.show()
    app.processEvents()  # la ventana ya está pintada: la pantalla de carga se va sin dejar hueco
    splash.close()
    splash.deleteLater()
    QTimer.singleShot(0, window.on_startup)

    closed = asyncio.Event()
    app.aboutToQuit.connect(closed.set)
    with loop:
        loop.run_until_complete(closed.wait())
    log.info("AlpekaBOT cerrado")
    return 0
