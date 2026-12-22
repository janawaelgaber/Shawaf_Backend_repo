"""Process-wide cache of loaded models.

Loading the detector, the attribute model and the ReID network (with its CUDA graphs) takes
seconds per video. Adapters are created per run, so each would load its model again. They fetch
models through ``cached`` instead: a long-running process (``shawaf-detect run-batch`` or a
backend worker) loads each model once, a single run behaves exactly as before.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Hashable
from typing import Any

_models: dict[Hashable, Any] = {}
_lock = threading.Lock()


def cached(key: Hashable, load: Callable[[], Any]) -> Any:
    with _lock:
        if key not in _models:
            _models[key] = load()
        return _models[key]


def clear() -> None:
    with _lock:
        _models.clear()
