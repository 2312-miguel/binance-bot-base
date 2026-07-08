"""Interfaz de estrategia — el punto donde enchufas TU logica de entrada.

El bot es AGNOSTICO a la estrategia. En cada escaneo, por cada simbolo, te
entrega las velas (klines) y tu decides si hay senal (LONG/SHORT con SL/TP) o no.
Toda la fontaneria (conexion, sizing, ordenes, gestion de stops, medicion, bucle
autonomo, Docker) ya esta hecha y es reutilizable. Tu solo escribes `evaluate`.

Para crear tu estrategia:
  1. Crea una clase que herede de `Strategy` e implementa `evaluate(...)`.
  2. Usa el toolbox de indicadores en `src/indicators.py` (ema, rsi, atr, adx...)
     o los tuyos propios; los parametros los lees de `self.cfg.params`.
  3. Devuelve una `Signal(...)` para abrir, o `None` si no hay setup.
  4. Registra tu clase en `build_strategy()` (al final de este archivo).

Ejemplo minimo (cruce de EMAs) — ver el bloque comentado al final.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class Signal:
    """Una senal de entrada. El bot la convierte en una operacion (con sizing
    por riesgo) y coloca el Stop Loss (y Take Profit si `place_take_profit`)."""

    symbol: str
    side: str            # "LONG" | "SHORT"
    sl_pct: float        # distancia del Stop Loss respecto a la entrada (0.01 = 1%)
    tp_pct: float        # distancia del Take Profit respecto a la entrada (0.02 = 2%)
    reason: str = ""     # texto libre para el log (por que se entra)


class Strategy(ABC):
    """Clase base de estrategia. Hereda e implementa `evaluate`."""

    def __init__(self, cfg) -> None:
        # cfg = StrategyConfig: interval, limit, leverage, max_positions y
        #       cfg.params (dict) con los parametros libres de tu estrategia.
        self.cfg = cfg

    @abstractmethod
    def evaluate(self, symbol: str, klines: List[list]) -> Optional[Signal]:
        """Decide la senal para un simbolo.

        `klines` son las velas crudas de Binance (lista de listas):
          [ open_time, open, high, low, close, volume, close_time, ... ]
        Devuelve una `Signal` para abrir, o `None` si no hay setup.
        """
        raise NotImplementedError


class NoopStrategy(Strategy):
    """Estrategia VACIA de ejemplo: nunca genera senal.

    Es el punto de partida del proyecto base: el bot arranca, se conecta,
    gestiona y mide, pero no abre nada hasta que escribas tu estrategia y la
    registres en `build_strategy()`.
    """

    def evaluate(self, symbol: str, klines: List[list]) -> Optional[Signal]:
        return None


def build_strategy(cfg) -> Strategy:
    """Fabrica la estrategia que usara el bot.

    >>> EDITA AQUI para enchufar la tuya <<<
    Por defecto usa NoopStrategy (no opera). Reemplazala por tu clase:

        from .mi_estrategia import MiEstrategia
        return MiEstrategia(cfg)
    """
    return NoopStrategy(cfg)


# ---------------------------------------------------------------------------
# EJEMPLO de referencia (no activo). Copialo a src/mi_estrategia.py, ajustalo
# y registralo en build_strategy(). Muestra como usar velas + indicadores:
#
#   from typing import List, Optional
#   from .strategy import Strategy, Signal
#   from . import indicators as ind
#
#   class EmaCross(Strategy):
#       def evaluate(self, symbol: str, klines: List[list]) -> Optional[Signal]:
#           closes = [float(c[4]) for c in klines[:-1]]   # descarta vela en curso
#           if len(closes) < 60:
#               return None
#           fast = ind.ema(closes, self.cfg.params.get("ema_fast", 20))
#           slow = ind.ema(closes, self.cfg.params.get("ema_slow", 50))
#           if fast is None or slow is None:
#               return None
#           if fast > slow:
#               return Signal(symbol, "LONG", sl_pct=0.01, tp_pct=0.02, reason="EMA fast>slow")
#           if fast < slow:
#               return Signal(symbol, "SHORT", sl_pct=0.01, tp_pct=0.02, reason="EMA fast<slow")
#           return None
# ---------------------------------------------------------------------------
