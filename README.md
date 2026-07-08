# Binance Futures Bot — Proyecto BASE

Base **reutilizable** para bots de futuros en Binance (USDT-M, testnet o real).
Toda la fontanería está hecha y probada; tú solo escribes la **estrategia**.

Este proyecto **no incluye ninguna estrategia** a propósito: arranca con
`NoopStrategy` (no opera). Se conecta, gestiona posiciones y mide rendimiento,
pero no abre nada hasta que enchufas tu lógica en `src/strategy.py`.

---

## Qué trae hecho (la fontanería reutilizable)

| Módulo | Qué hace |
|--------|----------|
| `src/exchange.py` | Conexión a Binance Futures: órdenes MARKET/STOP, klines, balance, redondeos, órdenes algo (STOP_MARKET). |
| `src/risk.py` | Sizing por riesgo: `qty = riesgo / (precio·sl_pct)`, con tope de margen repartido por slots (evita concentración). |
| `src/executor.py` | Abre la posición y coloca SL (+ TP opcional). |
| `src/manager.py` | Motor de salida: break-even, trailing y **"mínimo verde"** (nunca cierra donde el verde bruto es rojo neto por comisiones). |
| `src/state.py` | Persistencia del estado de posiciones (JSON atómico). |
| `src/indicators.py` | Toolbox de indicadores en Python puro: `ema`, `rsi`, `atr`, `adx`, `sma`. |
| `src/config.py` | Carga `.env` + `config.yaml` (infra + `strategy.params` libres). |
| `src/bot.py` | Orquestador: escaneo, apertura concurrente, bucle autónomo, medición. |
| `src/strategy.py` | **Interfaz de estrategia** — el único sitio que tocas. |

Extras: sizing consciente de riesgo, medición limpia con línea base, modo
autónomo (`--auto`), Docker listo para desplegar.

---

## Arranque rápido

```bash
# 1) Claves de TESTNET (https://testnet.binancefuture.com)
cp .env.example .env      # y rellena BINANCE_API_KEY / BINANCE_API_SECRET

# 2) Dependencias
pip install -r requirements.txt

# 3) Probar (no opera hasta que escribas una estrategia)
python run.py --scan      # muestra la señal de cada símbolo (todas "-")
python run.py --status    # balance y posiciones
```

---

## Cómo escribir tu estrategia

Toda la decisión de **entrada** vive en un único método. El bot te pasa las
velas de cada símbolo y tú devuelves una `Signal` (o `None`).

1. Crea `src/mi_estrategia.py`:

```python
from typing import List, Optional
from .strategy import Strategy, Signal
from . import indicators as ind

class EmaCross(Strategy):
    def evaluate(self, symbol: str, klines: List[list]) -> Optional[Signal]:
        closes = [float(c[4]) for c in klines[:-1]]      # descarta la vela en curso
        if len(closes) < 60:
            return None
        fast = ind.ema(closes, self.cfg.params.get("ema_fast", 20))
        slow = ind.ema(closes, self.cfg.params.get("ema_slow", 50))
        if fast is None or slow is None:
            return None
        if fast > slow:
            return Signal(symbol, "LONG",  sl_pct=0.01, tp_pct=0.02, reason="EMA fast>slow")
        if fast < slow:
            return Signal(symbol, "SHORT", sl_pct=0.01, tp_pct=0.02, reason="EMA fast<slow")
        return None
```

2. Regístrala en `src/strategy.py` → `build_strategy()`:

```python
def build_strategy(cfg) -> Strategy:
    from .mi_estrategia import EmaCross
    return EmaCross(cfg)
```

3. Tus parámetros van en `config.yaml` bajo `strategy:` (cualquier clave que no
   sea `interval/limit/leverage/max_positions` llega a `self.cfg.params`):

```yaml
strategy:
  interval: "15m"
  leverage: 5
  max_positions: 5
  ema_fast: 20        # -> self.cfg.params["ema_fast"]
  ema_slow: 50
```

Eso es todo. El sizing, las órdenes, los stops, el trailing y la medición ya
funcionan solos.

### El contrato `Signal`
```python
Signal(symbol, side, sl_pct, tp_pct, reason="")
#   side   : "LONG" | "SHORT"
#   sl_pct : distancia del stop  (0.01 = 1%)
#   tp_pct : distancia del TP    (0.02 = 2%; solo se coloca si place_take_profit=true)
```

---

## Comandos

```bash
python run.py --scan        # muestra la señal de cada símbolo (no opera)
python run.py --auto        # AUTÓNOMO: bucle escanea+abre y gestiona stops
python run.py --monitor     # solo gestiona los stops de lo ya abierto
python run.py --status      # balance y posiciones abiertas
python run.py --report      # win rate, PnL, profit factor, comisiones
python run.py --reset       # cierra todo y marca el "minuto cero" de medición
python run.py --close-all   # cierra todas las posiciones y órdenes
python run.py --dry-run     # simula sin enviar órdenes
```

Medición limpia: `--reset` marca la línea base; `--report` mide solo desde ahí.

---

## Docker

```bash
docker compose run --rm bot --scan          # probar
docker compose run --rm bot --dry-run       # simular apertura

# Modo autónomo como contenedor con nombre (sobrevive entre sesiones):
docker run -d --name binance-bot-base --env-file .env \
  -v "$PWD/config.yaml:/app/config.yaml:ro" -v "$PWD/state:/app/state" \
  binance-bot-base --auto
```

---

## Estructura

```
binance-bot-base/
├── run.py                # CLI
├── config.yaml           # configuración (infra + strategy.params)
├── .env.example          # plantilla de claves (copiar a .env)
├── Dockerfile / docker-compose.yml
├── requirements.txt
└── src/
    ├── strategy.py       # << TU estrategia va aquí (interfaz + build_strategy)
    ├── bot.py            # orquestador (no tocar)
    ├── exchange.py       # conexión y órdenes
    ├── risk.py           # sizing por riesgo
    ├── executor.py       # apertura + SL/TP
    ├── manager.py        # trailing / break-even / mínimo verde
    ├── indicators.py     # ema, rsi, atr, adx, sma
    ├── state.py          # persistencia
    └── config.py         # carga de configuración
```

---

## Notas

- **Testnet primero.** `testnet: true` en `config.yaml`. Para real, pon `false`
  y usa claves reales (con cabeza).
- **El config es neutro.** No trae parámetros de estrategia (ni indicadores, ni
  timeframe "bueno", ni exit tuneado): los valores son arranques genéricos para
  que tu estrategia no herede ningún rumbo. Decide tú cada cosa.
- **El motor de salida viene APAGADO.** Por defecto cada operación lleva solo su
  Stop Loss inicial. Activa `enable_trailing` / `enable_breakeven` en `manager:`
  si quieres trailing/break-even, o usa `place_take_profit`, o gestiona las
  salidas en tu propia estrategia.
- **Sin estrategia = no opera.** Es el estado limpio de partida, por diseño.
