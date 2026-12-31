"""Shared sync and async gateway timeout policy."""
import httpx

from ._requests import UNSET, _finite_number


def gateway_timeout(timeout: float, startup_timeout: float, *, owned: bool) -> httpx.Timeout:
    values = (startup_timeout,) if timeout is UNSET else (timeout, startup_timeout)
    if not all(_finite_number(value) and value > 0 for value in values):
        raise ValueError("timeout and startup_timeout must be finite positive seconds.")
    if timeout is not UNSET:
        return httpx.Timeout(timeout)
    # A local gateway can download models before sending the first response byte.
    return httpx.Timeout(600, read=3600 if owned else 600)
