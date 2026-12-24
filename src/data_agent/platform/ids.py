"""Generate 64-bit, time-ordered identifiers for the ``bigint`` primary key.

A compact Snowflake-style generator: ``timestamp | worker | sequence``. The
result is a positive integer below ``2**63`` so it fits a ``BIGINT`` column.
"""

from __future__ import annotations

import threading
import time

_EPOCH_MS = 1_704_067_200_000  # 2024-01-01T00:00:00Z
_WORKER_BITS = 10
_SEQ_BITS = 12
_MAX_SEQ = (1 << _SEQ_BITS) - 1

_lock = threading.Lock()
_last_ms = 0
_seq = 0


def next_id(worker_id: int = 1) -> int:
    """Return a monotonically increasing 63-bit identifier."""
    global _last_ms, _seq
    with _lock:
        now = int(time.time() * 1000)
        if now < _last_ms:
            now = _last_ms  # guard against clock going backwards
        if now == _last_ms:
            _seq = (_seq + 1) & _MAX_SEQ
            if _seq == 0:  # sequence exhausted within this millisecond
                while now <= _last_ms:
                    now = int(time.time() * 1000)
        else:
            _seq = 0
        _last_ms = now
        return ((now - _EPOCH_MS) << (_WORKER_BITS + _SEQ_BITS)) | (
            (worker_id & ((1 << _WORKER_BITS) - 1)) << _SEQ_BITS
        ) | _seq


__all__ = ["next_id"]
