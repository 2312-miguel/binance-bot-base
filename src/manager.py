"""Position Manager: vigila las posiciones abiertas y mueve los stops.

En cada pasada, por cada posicion:
  - Break-even: cuando el precio avanza `breakeven_trigger_r` veces el riesgo
    inicial R, mueve el Stop Loss al precio de entrada (+ un pequeno colchon).
  - Trailing stop: mantiene el SL a `trail_r * R` por detras del precio, y solo
    lo aprieta (nunca lo afloja).
  - Cierre por tiempo: si la posicion lleva mas de `max_minutes` abierta, la
    cierra a mercado (0 = desactivado).

`compute_new_sl` es una funcion pura (sin efectos) para poder testearla sola.
"""

import logging
import time
from typing import Callable, Optional

from .exchange import Exchange
from .state import StateStore

log = logging.getLogger("bot.manager")


def min_green_pct(cfg) -> float:
    """% sobre la entrada que garantiza cerrar EN VERDE tras comisiones.

    round-trip taker = 2 * fee_rate (se paga al abrir y al cerrar) + un margen
    de beneficio real (min_net_profit_pct). Es el 'minimo verde'.
    """
    fee = getattr(cfg, "fee_rate", 0.0005)
    profit = getattr(cfg, "min_net_profit_pct", 0.0002)
    return 2 * fee + profit


# Alias retro-compatible (antes se llamaba asi).
fee_floor_pct = min_green_pct


def compute_new_sl(side: str, entry: float, initial_sl: float, current_sl: float, price: float, cfg) -> Optional[float]:
    """Devuelve el nuevo Stop Loss si conviene moverlo, o None si no cambia.

    Solo devuelve un SL que MEJORE (aprieta) respecto al actual y que sea valido
    (por debajo del precio en LONG, por encima en SHORT).

    Estrategia de salida (mantiene trail_r=0.3 pero sin churn):
      1) El stop se queda en el SL INICIAL hasta que el precio permita asegurar
         el 'minimo verde' (entrada + comisiones + margen). Asi la posicion tiene
         aire y el ruido cercano a la entrada NO la stopea (evita el churn).
      2) Al avanzar breakeven_trigger_r * R, el stop salta al minimo verde: pase
         lo que pase, si cierra a partir de ahi, cierra EN VERDE tras fees.
      3) Desde el minimo verde hacia arriba, trailing a trail_r * R (0.3R).
    El stop nunca queda en la "zona muerta" (entrada, minimo verde), donde un
    cierre daria verde bruto pero rojo neto.
    """
    r = abs(entry - initial_sl)
    if r <= 0:
        return None

    floor = min_green_pct(cfg)

    if side == "LONG":
        min_green = entry * (1 + floor)   # minimo para cerrar en verde tras fees
        candidates = [current_sl]
        # (3) Trailing 0.3R: SOLO cuenta cuando ya esta en el minimo verde o por
        #     encima; nunca aprieta el stop por debajo del verde (eso daba churn).
        if cfg.enable_trailing:
            trail = price - cfg.trail_r * r
            if trail >= min_green:
                candidates.append(trail)
        # (2) Bloqueo del minimo verde al avanzar breakeven_trigger_r * R.
        if cfg.enable_breakeven and (price - entry) >= cfg.breakeven_trigger_r * r and min_green < price:
            candidates.append(min_green)
        candidate = max(candidates)
        if candidate > current_sl and candidate < price:
            return candidate
        return None

    # SHORT (espejo): el minimo verde queda por DEBAJO de la entrada
    min_green = entry * (1 - floor)
    candidates = [current_sl]
    if cfg.enable_trailing:
        trail = price + cfg.trail_r * r
        if trail <= min_green:
            candidates.append(trail)
    if cfg.enable_breakeven and (entry - price) >= cfg.breakeven_trigger_r * r and min_green > price:
        candidates.append(min_green)
    candidate = min(candidates)
    if candidate < current_sl and candidate > price:
        return candidate
    return None


class PositionManager:
    def __init__(
        self,
        exchange: Exchange,
        state: StateStore,
        cfg,
        hedge_mode: bool = False,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        self.ex = exchange
        self.state = state
        self.cfg = cfg
        self.hedge_mode = hedge_mode
        self._now = now_fn

    def manage_once(self) -> int:
        positions = self.ex.open_positions()
        active = set()
        for p in positions:
            amt = float(p["positionAmt"])
            if amt == 0:
                continue
            symbol = p["symbol"]
            active.add(symbol)
            try:
                self._manage_symbol(symbol, p, amt)
            except Exception as e:  # noqa: BLE001
                log.error("[ERROR] gestion %s -> %s", symbol, e)

        # Limpiar el estado de posiciones ya cerradas; de paso cancelamos
        # cualquier orden huerfana (p.ej. el SL que queda tras saltar el TP).
        for sym in self.state.symbols():
            if sym not in active:
                self.ex.cancel_all_orders(sym)
                self.state.remove(sym)
        return len(active)

    def _manage_symbol(self, symbol: str, p: dict, amt: float) -> None:
        side = "LONG" if amt > 0 else "SHORT"
        position_side = p.get("positionSide") if self.hedge_mode else None

        rec = self.state.get(symbol)
        if rec is None:
            # Posicion sin estado (p.ej. abierta fuera del bot). Las ordenes
            # closePosition no aparecen en openOrders, asi que no podemos conocer
            # el SL/R de forma fiable: la dejamos como esta.
            log.info("  %-9s sin estado guardado; no se gestiona", symbol)
            return

        price = self.ex.mark_price(symbol)
        entry = float(rec["entry"])
        initial_sl = float(rec["initial_sl"])
        current_sl = float(rec.get("current_sl", initial_sl))
        close_side = "SELL" if side == "LONG" else "BUY"

        # Cierre por tiempo
        if self.cfg.max_minutes > 0 and (self._now() - rec["opened_at"]) >= self.cfg.max_minutes * 60:
            self.ex.cancel_all_orders(symbol)
            self.ex.market_close(symbol, close_side, self.ex.round_qty(symbol, abs(amt)), position_side)
            self.state.remove(symbol)
            log.info("  %-9s cerrada por tiempo (>= %d min)", symbol, self.cfg.max_minutes)
            return

        new_sl = compute_new_sl(side, entry, initial_sl, current_sl, price, self.cfg)
        if new_sl is None:
            log.info("  %-9s %-5s price=%.4f SL=%.4f (sin cambios)", symbol, side, price, current_sl)
            return

        new_sl_str = self.ex.round_price(symbol, new_sl)
        if float(new_sl_str) == current_sl:
            return

        # Reemplazar el SL (esto ES el trailing): cancelar el viejo y poner el nuevo.
        # El id guardado es un algoId, NO un orderId: STOP_MARKET es una algo order
        # (no sale en openOrders y se cancela con futures_cancel_order(algoId=...)).
        # Si aqui el algoId fuera None, el SL viejo quedaria huerfano al mover el
        # stop -> por eso executor.py lo guarda con .get("algoId"). Ver stop_order().
        old_id = rec.get("sl_order_id")
        if old_id is not None:
            self.ex.cancel_algo_order(symbol, old_id)
        qty_str = self.ex.round_qty(symbol, float(rec["qty"]))
        new_order = self.ex.stop_order(symbol, close_side, new_sl_str, qty_str, "STOP_MARKET", position_side)

        rec["sl_order_id"] = new_order.get("algoId")
        rec["current_sl"] = float(new_sl_str)
        self.state.upsert(rec)
        log.info("  %-9s %-5s SL %.4f -> %s  (price=%.4f)", symbol, side, current_sl, new_sl_str, price)
