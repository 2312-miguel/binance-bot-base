"""Envoltorio del cliente de Binance Futures (USDT-M), con soporte Testnet.

Encapsula todas las llamadas a la API para que el resto del bot no dependa
directamente de python-binance. Aqui vive tambien el redondeo a los filtros
del exchange (tickSize / stepSize / minNotional).
"""

import logging
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from typing import Dict, List, Optional

from binance.client import Client
from binance.exceptions import BinanceAPIException

log = logging.getLogger("bot.exchange")


class Exchange:
    def __init__(self, api_key: str, api_secret: str, testnet: bool = True) -> None:
        self.testnet = testnet
        self.client = Client(api_key, api_secret, testnet=testnet)
        self._filters_cache: Dict[str, dict] = {}

    # ------------------------------------------------------------------ #
    #  Informacion / cuenta
    # ------------------------------------------------------------------ #
    def ping(self) -> None:
        self.client.futures_ping()

    def available_balance(self, asset: str = "USDT") -> float:
        for b in self.client.futures_account_balance():
            if b["asset"] == asset:
                return float(b["availableBalance"])
        return 0.0

    def mark_price(self, symbol: str) -> float:
        data = self.client.futures_mark_price(symbol=symbol)
        return float(data["markPrice"])

    def klines(self, symbol: str, interval: str, limit: int = 300) -> list:
        """Velas OHLCV: cada fila es [openTime, open, high, low, close, volume, ...]."""
        return self.client.futures_klines(symbol=symbol, interval=interval, limit=limit)

    def open_positions(self) -> List[dict]:
        positions = self.client.futures_position_information()
        return [p for p in positions if float(p["positionAmt"]) != 0]

    def income_history(self, income_type: Optional[str] = None, limit: int = 1000) -> list:
        """Historial de ingresos (REALIZED_PNL, COMMISSION, FUNDING_FEE...)."""
        params = {"limit": limit}
        if income_type:
            params["incomeType"] = income_type
        return self.client.futures_income_history(**params)

    # ------------------------------------------------------------------ #
    #  Filtros del simbolo (precision de precio y cantidad)
    # ------------------------------------------------------------------ #
    def get_filters(self, symbol: str) -> dict:
        if not self._filters_cache:
            self._load_all_filters()
        if symbol not in self._filters_cache:
            raise ValueError(f"Simbolo no encontrado en Binance Futures: {symbol}")
        return self._filters_cache[symbol]

    def _load_all_filters(self) -> None:
        info = self.client.futures_exchange_info()
        for s in info["symbols"]:
            f = {flt["filterType"]: flt for flt in s["filters"]}
            price_filter = f.get("PRICE_FILTER", {})
            lot = f.get("LOT_SIZE", {})
            market_lot = f.get("MARKET_LOT_SIZE", lot)
            notional = f.get("MIN_NOTIONAL", {})
            self._filters_cache[s["symbol"]] = {
                "tick_size": price_filter.get("tickSize", "0.01"),
                "step_size": market_lot.get("stepSize", lot.get("stepSize", "0.001")),
                "min_qty": float(market_lot.get("minQty", lot.get("minQty", 0)) or 0),
                "min_notional": float(notional.get("notional", 0) or 0),
            }

    # ------------------------------------------------------------------ #
    #  Redondeo a los pasos del exchange
    # ------------------------------------------------------------------ #
    @staticmethod
    def _decimals(step: str) -> int:
        d = Decimal(str(step)).normalize()
        exp = d.as_tuple().exponent
        return max(0, -int(exp))

    def round_qty(self, symbol: str, qty: float) -> str:
        step = Decimal(str(self.get_filters(symbol)["step_size"]))
        value = (Decimal(str(qty)) / step).to_integral_value(rounding=ROUND_DOWN) * step
        return f"{value:.{self._decimals(step)}f}"

    def round_price(self, symbol: str, price: float) -> str:
        tick = Decimal(str(self.get_filters(symbol)["tick_size"]))
        value = (Decimal(str(price)) / tick).to_integral_value(rounding=ROUND_HALF_UP) * tick
        return f"{value:.{self._decimals(tick)}f}"

    # ------------------------------------------------------------------ #
    #  Configuracion de la cuenta
    # ------------------------------------------------------------------ #
    def set_leverage(self, symbol: str, leverage: int) -> None:
        self.client.futures_change_leverage(symbol=symbol, leverage=int(leverage))

    def set_margin_type(self, symbol: str, margin_type: str) -> None:
        try:
            self.client.futures_change_margin_type(symbol=symbol, marginType=margin_type)
        except BinanceAPIException as e:
            # -4046: "No need to change margin type." (ya estaba configurado)
            if e.code == -4046:
                return
            raise

    def set_position_mode(self, hedge: bool) -> None:
        try:
            self.client.futures_change_position_mode(
                dualSidePosition="true" if hedge else "false"
            )
        except BinanceAPIException as e:
            # -4059: "No need to change position side."
            if e.code == -4059:
                return
            raise

    # ------------------------------------------------------------------ #
    #  Ordenes
    # ------------------------------------------------------------------ #
    def market_order(
        self, symbol: str, side: str, quantity: str, position_side: Optional[str] = None
    ) -> dict:
        params = dict(symbol=symbol, side=side, type="MARKET", quantity=quantity)
        if position_side:
            params["positionSide"] = position_side
        return self.client.futures_create_order(**params)

    def stop_order(
        self,
        symbol: str,
        side: str,
        stop_price: str,
        quantity: str,
        order_type: str,               # "STOP_MARKET" | "TAKE_PROFIT_MARKET"
        position_side: Optional[str] = None,
    ) -> dict:
        """Orden condicional (SL o TP) que reduce la posicion al tocar el precio.

        LECCION APRENDIDA — verificado empiricamente contra el testnet real:
        STOP_MARKET y TAKE_PROFIT_MARKET son ordenes CONDICIONALES, y python-binance
        (>= 1.0.37, cambio del 2025-12-09) las enruta al endpoint de "algo orders".
        Por eso la respuesta de futures_create_order para estos tipos NO trae orderId:
            - devuelve  algoId          (orderId viene None)
            - estado en algoStatus      (no 'status')
            - precio en triggerPrice    (no 'stopPrice')
            - NO aparecen en futures_get_open_orders (openOrders "normales" = 0)
        Consecuencia para el resto del codigo (por eso se hace asi, no es un error):
            - guardar el id:  resp.get("algoId")                   -> executor.py
            - cancelar uno:   futures_cancel_order(algoId=...)      -> cancel_algo_order()
            - cancelar todos: futures_cancel_all_algo_open_orders   -> cancel_all_orders()
            - consultar:      futures_get_order(algoId=...)         -> algo_order_status()
        Usamos reduceOnly + quantity (NO closePosition) para poder cancelar y
        reemplazar el SL por su algoId: eso es justo lo que necesita el trailing
        (mover el stop = cancelar el viejo + poner uno nuevo). Dispara con mark price.
        """
        params = dict(
            symbol=symbol,
            side=side,
            type=order_type,
            stopPrice=stop_price,
            quantity=quantity,
            workingType="MARK_PRICE",
        )
        if position_side:
            params["positionSide"] = position_side   # hedge mode: sin reduceOnly
        else:
            params["reduceOnly"] = "true"
        return self.client.futures_create_order(**params)

    def market_close(
        self, symbol: str, side: str, quantity: str, position_side: Optional[str] = None
    ) -> dict:
        params = dict(symbol=symbol, side=side, type="MARKET", quantity=quantity)
        if position_side:
            params["positionSide"] = position_side  # en hedge no se envia reduceOnly
        else:
            params["reduceOnly"] = "true"
        return self.client.futures_create_order(**params)

    def cancel_all_orders(self, symbol: str) -> None:
        # Cancela ordenes normales Y algo (los SL/TP condicionales van al
        # endpoint de algo orders desde 2025-12-09).
        for fn in (self.client.futures_cancel_all_open_orders,
                   self.client.futures_cancel_all_algo_open_orders):
            try:
                fn(symbol=symbol)
            except BinanceAPIException as e:
                log.debug("cancel_all %s: %s", symbol, e)

    def cancel_algo_order(self, symbol: str, algo_id) -> None:
        try:
            self.client.futures_cancel_order(symbol=symbol, algoId=algo_id)
        except BinanceAPIException as e:
            log.debug("cancel_algo_order %s %s: %s", symbol, algo_id, e)

    def algo_order_status(self, symbol: str, algo_id) -> Optional[dict]:
        try:
            return self.client.futures_get_order(symbol=symbol, algoId=algo_id)
        except BinanceAPIException as e:
            log.debug("algo_order_status %s %s: %s", symbol, algo_id, e)
            return None
