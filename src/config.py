"""Carga y validacion de la configuracion (.env + config.yaml).

Este config es de INFRAESTRUCTURA. Los parametros propios de tu estrategia van
en la seccion `strategy.params` del yaml y los lees desde `strategy.params`.
"""

import os
from dataclasses import dataclass, field
from typing import List, Optional

import yaml
from dotenv import load_dotenv


@dataclass
class TradeConfig:
    """Una operacion a abrir (la produce la estrategia via Signal)."""

    symbol: str
    side: str                       # "LONG" | "SHORT"
    leverage: int = 5
    sl_pct: float = 0.01            # 1%
    tp_pct: float = 0.02            # 2%
    risk_usdt: Optional[float] = None

    def __post_init__(self) -> None:
        self.symbol = str(self.symbol).upper().strip()
        self.side = str(self.side).upper().strip()
        if self.side not in ("LONG", "SHORT"):
            raise ValueError(f"{self.symbol}: side invalido '{self.side}' (usa LONG o SHORT)")
        if int(self.leverage) < 1:
            raise ValueError(f"{self.symbol}: leverage invalido ({self.leverage})")
        if not 0 < float(self.sl_pct) < 1:
            raise ValueError(f"{self.symbol}: sl_pct debe estar entre 0 y 1 ({self.sl_pct})")
        if not 0 < float(self.tp_pct) < 1:
            raise ValueError(f"{self.symbol}: tp_pct debe estar entre 0 y 1 ({self.tp_pct})")
        self.leverage = int(self.leverage)
        self.sl_pct = float(self.sl_pct)
        self.tp_pct = float(self.tp_pct)
        if self.risk_usdt is not None:
            self.risk_usdt = float(self.risk_usdt)


@dataclass
class StrategyConfig:
    """Parametros que el FRAMEWORK necesita para invocar tu estrategia.

    - interval / limit : temporalidad y nº de velas que se descargan por simbolo.
    - leverage         : apalancamiento con el que se abren las senales.
    - max_positions    : tope de posiciones simultaneas (modo auto).
    - params           : dict LIBRE con los parametros de TU estrategia
                         (cualquier clave extra bajo `strategy:` en el yaml).
    """

    interval: str = "15m"
    limit: int = 300
    leverage: int = 5
    max_positions: int = 5
    params: dict = field(default_factory=dict)


@dataclass
class ManagerConfig:
    """Motor de salida generico (comando --monitor / bucle --auto).

    Gestiona los stops de las posiciones abiertas: break-even, trailing y el
    'minimo verde' (no cerrar en la zona donde el verde bruto es rojo neto por
    comisiones). Desactivable con enable_breakeven / enable_trailing = false.
    """

    poll_seconds: int = 15
    enable_breakeven: bool = False         # DESACTIVADO por defecto (base neutro)
    enable_trailing: bool = False          # DESACTIVADO por defecto (base neutro)
    max_minutes: int = 0                   # 0 = sin cierre por tiempo
    # Parametros del trailing/break-even (solo se usan si los activas arriba):
    breakeven_trigger_r: float = 1.0       # bloquear el 'minimo verde' tras avanzar X R
    breakeven_buffer_pct: float = 0.0005   # (obsoleto) colchon fijo; se usa el suelo de fees
    trail_r: float = 1.0                   # distancia del trailing en multiplos de R
    fee_rate: float = 0.0005               # comision taker por lado; ida+vuelta = 2x
    min_net_profit_pct: float = 0.0002     # margen extra sobre las fees para el suelo del stop


@dataclass
class Settings:
    """Configuracion global del bot."""

    api_key: str
    api_secret: str
    testnet: bool = True
    dry_run: bool = False
    risk_per_trade: float = 0.005
    max_margin_fraction: float = 0.5
    margin_type: str = "ISOLATED"
    hedge_mode: bool = False
    place_take_profit: bool = False             # False = salir solo por trailing/minimo verde
    symbols: List[str] = field(default_factory=list)
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    manager: ManagerConfig = field(default_factory=ManagerConfig)
    state_file: str = "state/positions.json"
    baseline_file: str = "state/baseline.txt"
    scan_seconds: int = 300


def load_settings(config_path: str = "config.yaml") -> Settings:
    load_dotenv()

    api_key = os.getenv("BINANCE_API_KEY", "").strip()
    api_secret = os.getenv("BINANCE_API_SECRET", "").strip()
    if not api_key or not api_secret:
        raise RuntimeError(
            "Faltan las claves de API. Copia .env.example a .env y rellena "
            "BINANCE_API_KEY y BINANCE_API_SECRET (claves de TESTNET)."
        )

    if not os.path.exists(config_path):
        raise FileNotFoundError(f"No se encontro el archivo de configuracion: {config_path}")

    with open(config_path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    symbols = [str(x).upper().strip() for x in (raw.get("symbols") or [])]
    if not symbols:
        raise ValueError("No hay 'symbols' que analizar en config.yaml")

    # Seccion strategy: separa lo que usa el framework de los params libres.
    strategy_raw = dict(raw.get("strategy") or {})
    framework_keys = {"interval", "limit", "leverage", "max_positions"}
    strategy = StrategyConfig(
        interval=str(strategy_raw.get("interval", "15m")),
        limit=int(strategy_raw.get("limit", 300)),
        leverage=int(strategy_raw.get("leverage", 5)),
        max_positions=int(strategy_raw.get("max_positions", 5)),
        params={k: v for k, v in strategy_raw.items() if k not in framework_keys},
    )

    manager = ManagerConfig(**(raw.get("manager") or {}))

    margin_type = str(raw.get("margin_type", "ISOLATED")).upper().strip()
    if margin_type not in ("ISOLATED", "CROSSED"):
        raise ValueError(f"margin_type invalido: {margin_type} (usa ISOLATED o CROSSED)")

    return Settings(
        api_key=api_key,
        api_secret=api_secret,
        testnet=bool(raw.get("testnet", True)),
        dry_run=bool(raw.get("dry_run", False)),
        risk_per_trade=float(raw.get("risk_per_trade", 0.005)),
        max_margin_fraction=float(raw.get("max_margin_fraction", 0.5)),
        margin_type=margin_type,
        hedge_mode=bool(raw.get("hedge_mode", False)),
        place_take_profit=bool(raw.get("place_take_profit", False)),
        symbols=symbols,
        strategy=strategy,
        manager=manager,
        state_file=str(raw.get("state_file", "state/positions.json")),
        baseline_file=str(raw.get("baseline_file", "state/baseline.txt")),
        scan_seconds=int(raw.get("scan_seconds", 300)),
    )
