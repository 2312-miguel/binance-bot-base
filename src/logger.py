"""Configuracion de logging (consola + archivo bot.log)."""

import logging
import sys


def setup_logging(level: int = logging.INFO) -> None:
    # En Windows la consola puede usar cp1252 y romperse con caracteres
    # especiales; forzamos UTF-8 cuando es posible.
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

    fmt = "%(asctime)s | %(levelname)-7s | %(name)-13s | %(message)s"
    datefmt = "%H:%M:%S"
    formatter = logging.Formatter(fmt, datefmt)

    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    file_handler = logging.FileHandler("bot.log", encoding="utf-8")
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    # Silenciar el ruido de las librerias HTTP.
    logging.getLogger("urllib3").setLevel(logging.WARNING)
