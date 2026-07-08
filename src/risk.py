"""Gestion de riesgo: tamano de posicion y niveles de SL / TP.

Regla base (del TODO): nunca arriesgar mas de un % del capital por operacion.
El tamano se calcula para que, si salta el Stop Loss, la perdida sea igual al
riesgo objetivo.
"""

import logging
from dataclasses import dataclass

log = logging.getLogger("bot.risk")


@dataclass
class TradePlan:
    symbol: str
    side: str                # LONG | SHORT
    entry_side: str          # BUY | SELL   (para abrir)
    close_side: str          # SELL | BUY   (para SL/TP)
    qty: float
    price: float             # mark price usado como referencia de entrada
    sl_price: float
    tp_price: float
    notional: float
    margin: float
    risk_usdt: float
    leverage: int
    capped_by_margin: bool = False
    bumped_to_min: bool = False


class RiskManager:
    def __init__(self, risk_per_trade: float = 0.01, max_margin_fraction: float = 0.6,
                 max_positions: int = 5) -> None:
        self.risk_per_trade = risk_per_trade
        self.max_margin_fraction = max_margin_fraction
        self.max_positions = max_positions

    def plan(self, trade, price: float, balance: float, filters: dict, num_trades: int) -> TradePlan:
        # 1) Riesgo objetivo en USDT
        risk_usdt = trade.risk_usdt if trade.risk_usdt else balance * self.risk_per_trade

        # 2) Tamano por riesgo: qty = riesgo / (precio * sl_pct)
        sl_distance = price * trade.sl_pct
        qty = risk_usdt / sl_distance if sl_distance > 0 else 0.0
        notional = qty * price

        # 3) Tope por margen: se reparte entre los SLOTS fijos (max_positions), no
        #    entre el lote actual. Asi una sola senal no acapara todo el margen
        #    (antes /num_trades dejaba que 1 posicion usara el 60% del balance).
        margin_cap = (balance * self.max_margin_fraction) / max(1, self.max_positions)
        max_notional = margin_cap * trade.leverage
        capped = False
        if max_notional > 0 and notional > max_notional:
            qty = max_notional / price
            notional = qty * price
            capped = True

        # 4) Respetar minimos del exchange
        bumped = False
        min_qty = filters.get("min_qty", 0.0)
        min_notional = filters.get("min_notional", 0.0)
        if min_qty and qty < min_qty:
            qty = min_qty
            notional = qty * price
            bumped = True
        if min_notional and notional < min_notional:
            qty = min_notional / price
            notional = qty * price
            bumped = True

        # 5) Precios de SL / TP y lados de cierre
        if trade.side == "LONG":
            sl_price = price * (1 - trade.sl_pct)
            tp_price = price * (1 + trade.tp_pct)
            entry_side, close_side = "BUY", "SELL"
        else:  # SHORT
            sl_price = price * (1 + trade.sl_pct)
            tp_price = price * (1 - trade.tp_pct)
            entry_side, close_side = "SELL", "BUY"

        return TradePlan(
            symbol=trade.symbol,
            side=trade.side,
            entry_side=entry_side,
            close_side=close_side,
            qty=qty,
            price=price,
            sl_price=sl_price,
            tp_price=tp_price,
            notional=notional,
            margin=notional / trade.leverage if trade.leverage else notional,
            risk_usdt=risk_usdt,
            leverage=trade.leverage,
            capped_by_margin=capped,
            bumped_to_min=bumped,
        )
