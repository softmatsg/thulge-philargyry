# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Plain data carried across the IO boundary."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Utxo:
    """One spendable output. Value is in satoshis.

    Attributes:
        txid: The transaction id that created the output.
        vout: The output index within that transaction.
        value: The output value in satoshis.
        address: The address the output pays to, used to find the signing key.
    """

    txid: str
    vout: int
    value: int
    address: str
