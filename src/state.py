"""Almacen de estado en disco (JSON) para las posiciones gestionadas.

Guarda, por simbolo, la entrada y el Stop Loss inicial (para calcular R = riesgo
inicial) y el momento de apertura. Sobrevive entre ejecuciones del contenedor si
se monta la carpeta como volumen. Escrituras protegidas con lock (las aperturas
son concurrentes).
"""

import json
import os
import threading
from typing import Dict, List, Optional


class StateStore:
    def __init__(self, path: str = "state/positions.json") -> None:
        self.path = path
        self._lock = threading.Lock()
        self._data: Dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self._data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            self._data = {}

    def _flush(self) -> None:
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, indent=2)
        os.replace(tmp, self.path)

    def upsert(self, record: dict) -> None:
        with self._lock:
            self._data[record["symbol"]] = record
            self._flush()

    def get(self, symbol: str) -> Optional[dict]:
        rec = self._data.get(symbol)
        return dict(rec) if rec is not None else None  # copia: evita aliasing

    def remove(self, symbol: str) -> None:
        with self._lock:
            if symbol in self._data:
                del self._data[symbol]
                self._flush()

    def symbols(self) -> List[str]:
        return list(self._data.keys())
