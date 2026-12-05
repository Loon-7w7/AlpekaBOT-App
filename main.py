"""Punto de entrada de AlpekaBOT."""

import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()  # el reconocimiento de voz corre en un proceso aparte (también empaquetado)
    from alpekabot.app import run  # dentro: el proceso de Whisper reimporta main.py y no debe cargar toda la app
    raise SystemExit(run())
