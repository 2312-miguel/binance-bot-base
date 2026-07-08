"""Ejecutor de operaciones: abre la posicion y coloca SL + TP."""

import logging
from typing import Optional

from .exchange import Exchange
from .risk import RiskManager

log = logging.getLogger("bot.executor")


class TradeExecutor:
    def __init__(
        self,
        exchange: Exchange,
        risk_manager: RiskManager,
        margin_type: str = "ISOLATED",
        hedge_mode: bool = False,
        dry_run: bool = False,
        place_take_profit: bool = True,
    ) -> None:
        self.ex = exchange
        self.risk = risk_manager
        self.margin_type = margin_type
        self.hedge_mode = hedge_mode
        self.dry_run = dry_run
        self.place_take_profit = place_take_profit

    def open_trade(self, trade, balance: float, num_trades: int) -> dict:
        symbol = trade.symbol
        filters = self.ex.get_filters(symbol)
        price = self.ex.mark_price(symbol)

        plan = self.risk.plan(trade, price, balance, filters, num_trades)

        qty_str = self.ex.round_qty(symbol, plan.qty)
        sl_str = self.ex.round_price(symbol, plan.sl_price)
        tp_str = self.ex.round_price(symbol, plan.tp_price)
        position_side: Optional[str] = plan.side if self.hedge_mode else None

        result = {
            "symbol": symbol,
            "side": plan.side,
            "qty": qty_str,
            "price": price,
            "sl": sl_str,
            "tp": tp_str if self.place_take_profit else None,
            "leverage": plan.leverage,
            "margin": plan.margin,
            "risk_usdt": plan.risk_usdt,
        }

        if float(qty_str) <= 0:
            raise ValueError(
                f"{symbol}: cantidad calculada = 0 (revisa balance / min_notional / sl_pct)"
            )
        if plan.capped_by_margin:
            log.warning("%s: tamano limitado por el tope de margen (max_margin_fraction).", symbol)
        if plan.bumped_to_min:
            log.warning("%s: tamano subido al minimo del exchange; el riesgo real supera el objetivo.", symbol)

        tp_disp = tp_str if self.place_take_profit else "sin-TP(trailing)"

        if self.dry_run:
            log.info(
                "[DRY-RUN] %-5s %-9s qty=%s  entry~%.4f  SL=%s  TP=%s  margin=%.2f USDT",
                plan.side, symbol, qty_str, price, sl_str, tp_disp, plan.margin,
            )
            result["status"] = "DRY_RUN"
            return result

        # 1) Apalancamiento + tipo de margen
        self.ex.set_leverage(symbol, plan.leverage)
        self.ex.set_margin_type(symbol, self.margin_type)

        # 2) Entrada a mercado
        entry = self.ex.market_order(symbol, plan.entry_side, qty_str, position_side)
        result["entry_order_id"] = entry.get("orderId")

        # 3) Stop Loss (orden algo condicional que reduce la posicion).
        #    El id se lee con .get("algoId"), NO "orderId": STOP_MARKET va al
        #    endpoint de algo orders y no devuelve orderId (ver Exchange.stop_order).
        sl_order = self.ex.stop_order(symbol, plan.close_side, sl_str, qty_str, "STOP_MARKET", position_side)
        result["sl_order_id"] = sl_order.get("algoId")   # algoId (no orderId)

        # 4) Take Profit (opcional: si se desactiva, la salida es el trailing stop).
        #    Igual que el SL: TAKE_PROFIT_MARKET tambien devuelve algoId, no orderId.
        if self.place_take_profit:
            tp_order = self.ex.stop_order(symbol, plan.close_side, tp_str, qty_str, "TAKE_PROFIT_MARKET", position_side)
            result["tp_order_id"] = tp_order.get("algoId")   # algoId (no orderId)

        result["status"] = "OPEN"
        log.info(
            "[OK] %-5s %-9s qty=%s  entry~%.4f  SL=%s  TP=%s  lev=%dx",
            plan.side, symbol, qty_str, price, sl_str, tp_disp, plan.leverage,
        )
        return result
