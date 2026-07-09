"""Shared pooled requests.Session for all pipeline sources.

One process-wide session means TCP/TLS connections are reused across the
thousands of calls a batch run makes, instead of a fresh handshake per call.
requests.Session is thread-safe for plain requests, so the parallel batch
loop can share it.
"""

from __future__ import annotations

import threading

import requests

_LOCK = threading.Lock()
_SESSION: requests.Session | None = None

_USER_AGENT = "DMRetriever-spatiotemporal/0.2 (+https://github.com/safeguardianai/dmretriever)"


def shared_session() -> requests.Session:
    global _SESSION
    with _LOCK:
        if _SESSION is None:
            s = requests.Session()
            s.headers.update({"User-Agent": _USER_AGENT})
            try:
                from requests.adapters import HTTPAdapter

                adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32)
                s.mount("https://", adapter)
                s.mount("http://", adapter)
            except Exception:  # pragma: no cover - defensive
                pass
            _SESSION = s
    return _SESSION
