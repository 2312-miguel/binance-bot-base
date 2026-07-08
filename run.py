"""Punto de entrada del bot base.

Uso:
    python run.py --scan        # muestra la senal de cada simbolo (no opera)
    python run.py --auto        # AUTONOMO: en bucle escanea+abre y gestiona stops
    python run.py --monitor     # solo gestiona los stops de las posiciones abiertas
    python run.py --status      # balance y posiciones abiertas
    python run.py --report      # metricas de rendimiento (realized PnL)
    python run.py --reset       # cierra todo y marca el 'minuto cero' de medicion
    python run.py --close-all   # cierra todas las posiciones y ordenes
    python run.py               # una pasada: escanea y abre las senales nuevas
    python run.py --dry-run     # simula (no envia ordenes)
    python run.py --config otro.yaml

La ESTRATEGIA se enchufa en src/strategy.py (build_strategy). Por defecto usa
NoopStrategy y no abre nada: el bot arranca, gestiona y mide, pero no opera.
"""

import argparse

from src.bot import Bot
from src.logger import setup_logging


def main() -> None:
    parser = argparse.ArgumentParser(description="Bot base de futuros Binance (estrategia enchufable).")
    parser.add_argument("--config", default="config.yaml", help="Ruta al archivo de configuracion")
    parser.add_argument("--dry-run", action="store_true", help="Simula sin enviar ordenes reales")
    parser.add_argument("--scan", action="store_true", help="Solo muestra la senal de cada simbolo (no opera)")
    parser.add_argument("--monitor", action="store_true", help="Bucle que vigila posiciones y mueve los stops")
    parser.add_argument("--auto", action="store_true", help="AUTONOMO: en bucle escanea+abre y gestiona")
    parser.add_argument("--status", action="store_true", help="Muestra balance y posiciones abiertas")
    parser.add_argument("--report", action="store_true", help="Metricas de rendimiento (win rate, PnL, profit factor)")
    parser.add_argument("--since", type=int, default=None, help="Para --report: trades desde este timestamp (ms)")
    parser.add_argument("--reset", action="store_true", help="Cierra todo y marca el 'minuto cero' de medicion")
    parser.add_argument("--close-all", action="store_true", help="Cierra todas las posiciones y cancela ordenes")
    args = parser.parse_args()

    setup_logging()
    bot = Bot(args.config, dry_run_override=True if args.dry_run else None)

    if args.scan:
        bot.scan()
    elif args.auto:
        bot.auto()
    elif args.monitor:
        bot.monitor()
    elif args.report:
        bot.report(since_ms=args.since)
    elif args.reset:
        bot.reset()
    elif args.status:
        bot.status()
    elif args.close_all:
        bot.close_all()
    else:
        bot.run()


if __name__ == "__main__":
    main()
