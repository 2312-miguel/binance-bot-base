"""Indicadores tecnicos en Python puro (sin dependencias externas).

Todas las funciones trabajan sobre listas de floats. Se usa el suavizado de
Wilder para RSI, ATR y ADX (el mismo que usan la mayoria de plataformas).
"""

from typing import List, Optional, Tuple


def sma(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def ema_series(values: List[float], period: int) -> List[Optional[float]]:
    """EMA alineada a la entrada (los primeros period-1 valores son None)."""
    if len(values) < period:
        return [None] * len(values)
    k = 2.0 / (period + 1)
    seed = sum(values[:period]) / period
    out: List[Optional[float]] = [None] * (period - 1) + [seed]
    ema = seed
    for v in values[period:]:
        ema = v * k + ema * (1 - k)
        out.append(ema)
    return out


def ema(values: List[float], period: int) -> Optional[float]:
    series = ema_series(values, period)
    return series[-1] if series and series[-1] is not None else None


def rsi(closes: List[float], period: int = 14) -> Optional[float]:
    if len(closes) < period + 1:
        return None
    gains: List[float] = []
    losses: List[float] = []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def _true_ranges(highs: List[float], lows: List[float], closes: List[float]) -> List[float]:
    trs: List[float] = []
    for i in range(1, len(closes)):
        hl = highs[i] - lows[i]
        hc = abs(highs[i] - closes[i - 1])
        lc = abs(lows[i] - closes[i - 1])
        trs.append(max(hl, hc, lc))
    return trs


def atr(highs: List[float], lows: List[float], closes: List[float], period: int = 14) -> Optional[float]:
    trs = _true_ranges(highs, lows, closes)
    if len(trs) < period:
        return None
    a = sum(trs[:period]) / period
    for i in range(period, len(trs)):
        a = (a * (period - 1) + trs[i]) / period
    return a


def _wilder_smooth(values: List[float], period: int) -> List[float]:
    """Suavizado de Wilder: primer valor = suma de los primeros `period`."""
    if len(values) < period:
        return []
    smoothed: List[float] = []
    s = sum(values[:period])
    smoothed.append(s)
    for i in range(period, len(values)):
        s = s - s / period + values[i]
        smoothed.append(s)
    return smoothed


def adx(
    highs: List[float], lows: List[float], closes: List[float], period: int = 14
) -> Optional[Tuple[float, float, float]]:
    """Devuelve (ADX, +DI, -DI) o None si no hay suficientes datos."""
    n = len(closes)
    if n < 2 * period + 1:
        return None

    plus_dm: List[float] = []
    minus_dm: List[float] = []
    trs: List[float] = []
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm.append(up if (up > down and up > 0) else 0.0)
        minus_dm.append(down if (down > up and down > 0) else 0.0)
        hl = highs[i] - lows[i]
        hc = abs(highs[i] - closes[i - 1])
        lc = abs(lows[i] - closes[i - 1])
        trs.append(max(hl, hc, lc))

    tr_s = _wilder_smooth(trs, period)
    pdm_s = _wilder_smooth(plus_dm, period)
    mdm_s = _wilder_smooth(minus_dm, period)

    plus_di: List[float] = []
    minus_di: List[float] = []
    dx: List[float] = []
    for i in range(len(tr_s)):
        tr = tr_s[i] if tr_s[i] != 0 else 1e-12
        pdi = 100.0 * pdm_s[i] / tr
        mdi = 100.0 * mdm_s[i] / tr
        plus_di.append(pdi)
        minus_di.append(mdi)
        denom = (pdi + mdi) if (pdi + mdi) != 0 else 1e-12
        dx.append(100.0 * abs(pdi - mdi) / denom)

    if len(dx) < period:
        return None
    adx_val = sum(dx[:period]) / period
    for i in range(period, len(dx)):
        adx_val = (adx_val * (period - 1) + dx[i]) / period

    return adx_val, plus_di[-1], minus_di[-1]
