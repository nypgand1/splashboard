# -*- coding: utf-8 -*-
"""Unified wall-clock helpers safe across Firecracker VM suspend/resume.

Firecracker ``auto_stop_machines = "suspend"`` freezes ``time.monotonic()``
across hours of idle sleep. All external TTLs, bearer token expirations,
rate-limit windows, and watch expirations use ``wall_now()`` and
``elapsed_since()`` so elapsed wall time advances accurately after resume
while clamping small backward NTP adjustments to ``0.0``.
"""
import time


def wall_now():
    """Current wall-clock Unix epoch seconds."""
    return time.time()


def elapsed_since(ts, now=None):
    """Non-negative wall-clock seconds elapsed since ``ts``."""
    moment = wall_now() if now is None else now
    return max(0.0, float(moment) - float(ts))
