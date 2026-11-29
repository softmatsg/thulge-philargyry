# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Typed errors raised across the library.

Functions raise these rather than returning sentinels, so callers can react to a
specific failure mode instead of inspecting return values.
"""

from __future__ import annotations


class PhilargyryError(Exception):
    """Base class for every error raised by this library."""


class DustError(PhilargyryError):
    """An output value sits below the relay dust floor for its script type."""


class FeeRateError(PhilargyryError):
    """The fee rate is below the configured minimum, the transaction may never relay."""


class SizeCeilingError(PhilargyryError):
    """A transaction exceeds the relay policy size ceiling in virtual bytes."""


class NonStandardError(PhilargyryError):
    """A transaction is not standard, for example a non P2WPKH data output."""


class LockTimeRangeError(PhilargyryError):
    """A value does not fit the nLockTime packing, or unpacks to a bad magic."""


class PriceMissingError(PhilargyryError):
    """A dollar figure was requested but no Bitcoin price was supplied."""


class MainnetGateError(PhilargyryError):
    """A mainnet action was attempted without the explicit opt in and confirm."""


class CapacityError(PhilargyryError):
    """The data does not fit the chosen encoding, for example the side overflows."""
