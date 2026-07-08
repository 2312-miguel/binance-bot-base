"""Orquestador del bot: escanea senales (via tu estrategia), abre operaciones,
gestiona los stops y mide el rendimiento. Agnostico a la estrategia.
"""

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Optional, Tuple

from .config import TradeConfig, load_settings
from .exchange import Exchange
from .executor import TradeExecutor
from .manager import PositionManager
from .risk import RiskManager
from .state import StateStore
from .strategy import Signal, build_strategy

log = logging.getLogger("bot")


class Bot:
    def __init__(self, config_path: str = "config.yaml", dry_run_override: Optional[bool] = None) -> None:
        self.settings = load_settings(config_path)
        if dry_run_override is not None:
            self.settings.dry_run = dry_run_override

        self.exchange = Exchange(
            self.settings.api_key, self.settings.api_secret, self.settings.testnet
        )
        self.risk = RiskManager(
            self.settings.risk_per_trade,
            self.settings.max_margin_fraction,
            self.settings.strategy.max_positions,
        )
        self.executor = TradeExecutor(
            self.exchange,
            self.risk,
            margin_type=self.settings.margin_type,
            hedge_mode=self.settings.hedge_mode,
            dry_run=self.settings.dry_run,
            place_take_profit=self.settings.place_take_profit,
        )
        self.strategy = build_strategy(self.settings.strategy)
        self.state = StateStore(self.settings.state_file)
        self.pos_manager = PositionManager(
            self.exchange, self.state, self.settings.manager, hedge_mode=self.settings.hedge_mode
        )

    # ------------------------------------------------------------------ #
    def _header(self) -> None:
        env = "TESTNET (demo)" if self.settings.testnet else "PRODUCCION (DINERO REAL)"
        log.info("=" * 62)
        log.info("Binance Futures Bot (base)  |  entorno: %s  |  estrategia: %s",
                 env, type(self.strategy).__name__)
        log.info("=" * 62)

    def run(self) -> List[dict]:
        """Una pasada: escanea senales y abre las nuevas."""
        self._header()
        self.exchange.ping()
        if not self.settings.dry_run:
            try:
                self.exchange.set_position_mode(self.settings.hedge_mode)
            except Exception as e:  # noqa: BLE001
                log.warning("No se pudo fijar el modo de posicion: %s", e)

        balance = self.exchange.available_balance("USDT")
        log.info("Balance disponible: %.2f USDT", balance)
        if balance <= 0 and not self.settings.dry_run:
            log.error("Balance 0. Recarga fondos demo en la web de testnet o revisa las API keys.")
            return []

        trades = self._signals_to_trades()
        if not trades:
            log.info("Ningun simbolo genera senal ahora mismo. No se abre nada.")
            return []
        if self.settings.dry_run:
            log.info(">> MODO DRY-RUN: no se enviaran ordenes reales.")
        results = self._open_concurrently(trades, balance)
        self._print_summary(results)
        return results

    # ------------------------------------------------------------------ #
    #  Evaluacion de la estrategia
    # ------------------------------------------------------------------ #
    def _evaluate_all(self) -> List[Tuple[str, Optional[Signal]]]:
        symbols = self.settings.symbols
        out: List[Tuple[str, Optional[Signal]]] = []
        with ThreadPoolExecutor(max_workers=min(8, max(1, len(symbols)))) as pool:
            futures = {pool.submit(self._safe_evaluate, s): s for s in symbols}
            for fut in as_completed(futures):
                out.append(fut.result())
        out.sort(key=lambda pair: pair[0])
        return out

    def _safe_evaluate(self, symbol: str) -> Tuple[str, Optional[Signal]]:
        try:
            s = self.settings.strategy
            klines = self.exchange.klines(symbol, s.interval, s.limit)
            return symbol, self.strategy.evaluate(symbol, klines)
        except Exception as e:  # noqa: BLE001
            log.error("[ERROR] evaluar %s -> %s", symbol, e)
            return symbol, None

    def _signals_to_trades(self) -> List[TradeConfig]:
        open_symbols = {p["symbol"] for p in self.exchange.open_positions()}
        trades: List[TradeConfig] = []
        for symbol, signal in self._evaluate_all():
            if signal is None:
                log.info("  %-9s -> sin senal", symbol)
                continue
            if symbol in open_symbols:
                log.info("  %-9s SENAL %s pero ya hay posicion abierta -> no se duplica",
                         symbol, signal.side)
                continue
            log.info("  %-9s -> SENAL %s (%s)", symbol, signal.side, signal.reason)
            trades.append(TradeConfig(
                symbol=signal.symbol,
                side=signal.side,
                leverage=self.settings.strategy.leverage,
                sl_pct=signal.sl_pct,
                tp_pct=signal.tp_pct,
            ))
        return trades

    def scan(self) -> None:
        """Solo lectura: muestra la senal (o no) de cada simbolo."""
        self._header()
        results = self._evaluate_all()
        log.info("%-9s %-6s %s", "SIMBOLO", "SENAL", "DETALLE")
        log.info("-" * 62)
        for symbol, signal in results:
            if signal:
                log.info("%-9s %-6s %s", symbol, signal.side, signal.reason)
            else:
                log.info("%-9s %-6s", symbol, "-")
        n = sum(1 for _, sig in results if sig is not None)
        log.info("-" * 62)
        log.info("Senales activas: %d / %d simbolos", n, len(results))

    def _open_concurrently(self, trades: List[TradeConfig], balance: float) -> List[dict]:
        n = len(trades)
        results: List[dict] = []
        with ThreadPoolExecutor(max_workers=min(8, max(1, n))) as pool:
            futures = {pool.submit(self._safe_open, t, balance, n): t for t in trades}
            for fut in as_completed(futures):
                results.append(fut.result())
        return results

    def _safe_open(self, trade, balance: float, n: int) -> dict:
        try:
            result = self.executor.open_trade(trade, balance, n)
            if result.get("status") == "OPEN":
                # Guardamos entrada, SL inicial y el id del SL para que el
                # Position Manager pueda calcular R y mover el stop (trailing).
                self.state.upsert({
                    "symbol": result["symbol"],
                    "side": result["side"],
                    "entry": float(result["price"]),
                    "initial_sl": float(result["sl"]),
                    "current_sl": float(result["sl"]),
                    "tp": float(result["tp"]) if result.get("tp") is not None else None,
                    "qty": float(result["qty"]),
                    "opened_at": time.time(),
                    "sl_order_id": result.get("sl_order_id"),
                })
            return result
        except Exception as e:  # noqa: BLE001
            log.error("[ERROR] %s %s -> %s", trade.side, trade.symbol, e)
            return {"symbol": trade.symbol, "side": trade.side, "status": "ERROR", "error": str(e)}

    # ------------------------------------------------------------------ #
    def status(self) -> None:
        balance = self.exchange.available_balance("USDT")
        log.info("Balance disponible: %.2f USDT", balance)
        positions = self.exchange.open_positions()
        if not positions:
            log.info("Sin posiciones abiertas.")
            return
        log.info("Posiciones abiertas:")
        for p in positions:
            log.info(
                "  %-9s amt=%s  entry=%s  mark=%s  uPnL=%s USDT  lev=%sx",
                p.get("symbol", "?"), p.get("positionAmt", "?"), p.get("entryPrice", "?"),
                p.get("markPrice", "?"), p.get("unRealizedProfit", "?"), p.get("leverage", "?"),
            )

    def close_all(self) -> None:
        positions = self.exchange.open_positions()
        if not positions:
            log.info("No hay posiciones abiertas que cerrar.")
            return
        for p in positions:
            symbol = p["symbol"]
            amt = float(p["positionAmt"])
            side = "SELL" if amt > 0 else "BUY"
            position_side = p.get("positionSide") if self.settings.hedge_mode else None
            qty = self.exchange.round_qty(symbol, abs(amt))
            self.exchange.cancel_all_orders(symbol)
            self.exchange.market_close(symbol, side, qty, position_side)
            self.state.remove(symbol)
            log.info("[CERRADA] %-9s qty=%s", symbol, qty)
        log.info("Todas las posiciones han sido cerradas.")

    # ------------------------------------------------------------------ #
    #  Linea base para medir "en limpio" desde un momento dado
    # ------------------------------------------------------------------ #
    def _write_baseline(self, ms: int) -> None:
        directory = os.path.dirname(self.settings.baseline_file)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self.settings.baseline_file, "w", encoding="utf-8") as f:
            f.write(str(ms))

    def get_baseline(self):
        try:
            with open(self.settings.baseline_file, "r", encoding="utf-8") as f:
                return int(f.read().strip())
        except (FileNotFoundError, ValueError):
            return None

    def reset(self) -> None:
        """Cierra todo, limpia el estado y marca el 'minuto cero' de medicion."""
        log.info("RESET: cerrando posiciones y estableciendo linea base de medicion...")
        self.close_all()
        ms = int(time.time() * 1000)
        self._write_baseline(ms)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ms / 1000))
        log.info("Linea base establecida: %s  (a partir de aqui se mide en limpio)", stamp)

    def report(self, since_ms=None) -> None:
        """Metricas de las operaciones cerradas (realized PnL de Binance)."""
        since = since_ms if since_ms is not None else self.get_baseline()
        log.info("=" * 62)
        log.info("PERFORMANCE  -  operaciones cerradas (realized PnL de Binance)")
        if since is not None:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(since / 1000))
            log.info("Ventana: desde %s (linea base)", stamp)
        log.info("=" * 62)
        records = self.exchange.income_history(limit=1000)
        if since is not None:
            records = [r for r in records if float(r.get("time", 0)) >= since]
        realized = [r for r in records if r.get("incomeType") == "REALIZED_PNL"]
        commission = sum(float(r["income"]) for r in records if r.get("incomeType") == "COMMISSION")
        funding = sum(float(r["income"]) for r in records if r.get("incomeType") == "FUNDING_FEE")

        if not realized:
            log.info("Aun no hay operaciones cerradas en el historial.")
        else:
            pnls = [float(r["income"]) for r in realized]
            wins = [p for p in pnls if p > 0]
            losses = [p for p in pnls if p < 0]
            n = len(pnls)
            gross = sum(pnls)
            avg_win = sum(wins) / len(wins) if wins else 0.0
            avg_loss = sum(losses) / len(losses) if losses else 0.0
            pf = (sum(wins) / abs(sum(losses))) if losses else float("inf")
            log.info("Operaciones cerradas : %d   (ganadoras %d / perdedoras %d)", n, len(wins), len(losses))
            log.info("Win rate             : %.1f%%", len(wins) / n * 100)
            log.info("PnL bruto            : %+.2f USDT", gross)
            log.info("Ganancia media       : %+.2f   |   Perdida media: %+.2f", avg_win, avg_loss)
            log.info("Profit factor        : %s", f"{pf:.2f}" if pf != float("inf") else "inf (sin perdidas)")
            log.info("Expectativa / trade  : %+.2f USDT", gross / n)
            log.info("Comisiones           : %+.2f   |   Funding: %+.2f", commission, funding)
            log.info("PnL NETO (con fees)  : %+.2f USDT", gross + commission + funding)

            by: dict = {}
            for r in realized:
                by.setdefault(r["symbol"], []).append(float(r["income"]))
            log.info("-" * 62)
            log.info("Por simbolo:")
            for sym, ps in sorted(by.items(), key=lambda kv: sum(kv[1]), reverse=True):
                w = sum(1 for p in ps if p > 0)
                log.info("  %-9s trades=%-3d  win=%3.0f%%  PnL=%+.2f USDT", sym, len(ps), w / len(ps) * 100, sum(ps))

        open_pos = self.exchange.open_positions()
        if open_pos:
            u = sum(float(p["unRealizedProfit"]) for p in open_pos)
            log.info("-" * 62)
            log.info("Posiciones abiertas  : %d   |   PnL no realizado: %+.2f USDT", len(open_pos), u)
        log.info("=" * 62)

    def _scan_and_open(self) -> None:
        """Escanea senales y abre las nuevas, respetando el tope de posiciones."""
        balance = self.exchange.available_balance("USDT")
        open_count = len(self.exchange.open_positions())
        slots = self.settings.strategy.max_positions - open_count
        if slots <= 0:
            log.info("Escaneo: tope de posiciones alcanzado (%d/%d), no se abre mas.",
                     open_count, self.settings.strategy.max_positions)
            return
        trades = self._signals_to_trades()
        if not trades:
            log.info("Escaneo: sin senales nuevas.")
            return
        if len(trades) > slots:
            log.info("Escaneo: %d senales pero %d hueco(s) libre(s); abro las primeras.", len(trades), slots)
            trades = trades[:slots]
        log.info("Escaneo: abriendo %d -> %s", len(trades), ", ".join(f"{t.side} {t.symbol}" for t in trades))
        results = self._open_concurrently(trades, balance)
        self._print_summary(results)

    def auto(self) -> None:
        """Modo autonomo: en bucle escanea+abre senales nuevas y gestiona las abiertas."""
        self._header()
        self.exchange.ping()
        if not self.settings.dry_run:
            try:
                self.exchange.set_position_mode(self.settings.hedge_mode)
            except Exception as e:  # noqa: BLE001
                log.warning("No se pudo fijar el modo de posicion: %s", e)

        poll = self.settings.manager.poll_seconds
        scan = self.settings.scan_seconds
        log.info("AUTO activo | escaneo cada %ds | gestion cada %ds | tope %d posiciones",
                 scan, poll, self.settings.strategy.max_positions)
        log.info("Pulsa Ctrl-C para detener.")

        last_scan = 0.0
        try:
            while True:
                if time.time() - last_scan >= scan:
                    try:
                        self._scan_and_open()
                    except Exception as e:  # noqa: BLE001
                        log.error("Error en escaneo/apertura: %s", e)
                    last_scan = time.time()
                try:
                    self.pos_manager.manage_once()
                except Exception as e:  # noqa: BLE001
                    log.error("Error en gestion: %s", e)
                time.sleep(poll)
        except KeyboardInterrupt:
            log.info("AUTO detenido.")

    def monitor(self) -> None:
        """Bucle del Position Manager: vigila posiciones y mueve los stops."""
        self._header()
        self.exchange.ping()
        cfg = self.settings.manager
        log.info(
            "Position Manager activo | poll=%ds | breakeven=%s | trailing=%s | max_min=%d",
            cfg.poll_seconds, cfg.enable_breakeven, cfg.enable_trailing, cfg.max_minutes,
        )
        log.info("Pulsa Ctrl-C para detener.")
        try:
            while True:
                n = self.pos_manager.manage_once()
                if n == 0:
                    log.info("Sin posiciones abiertas. Esperando...")
                time.sleep(cfg.poll_seconds)
        except KeyboardInterrupt:
            log.info("Position Manager detenido.")

    # ------------------------------------------------------------------ #
    def _print_summary(self, results: List[dict]) -> None:
        log.info("-" * 62)
        log.info("RESUMEN")
        for r in results:
            status = r.get("status")
            if status in ("OPEN", "DRY_RUN"):
                log.info(
                    "  [%-7s] %-5s %-9s qty=%s  SL=%s  TP=%s  margin=%.2f USDT",
                    status, r.get("side"), r.get("symbol"), r.get("qty"),
                    r.get("sl"), r.get("tp") or "sin-TP", r.get("margin", 0.0),
                )
            else:
                log.info("  [%-7s] %-5s %-9s -> %s", status, r.get("side"), r.get("symbol"), r.get("error"))
        ok = sum(1 for r in results if r.get("status") in ("OPEN", "DRY_RUN"))
        log.info("Completadas: %d / %d", ok, len(results))
        log.info("-" * 62)
