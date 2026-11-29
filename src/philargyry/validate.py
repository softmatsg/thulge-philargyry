# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Local standardness and range checks before broadcast. Pure given a BuiltTx.

The validator runs after the transaction is built and before it is signed. It
confirms that every output sits at or above the dust floor, that the virtual
size respects the relay policy ceiling while reporting the consensus ceiling,
that the data outputs are P2WPKH only, and that the packed nLockTime round trips
to the expected magic, codec, and side inside the valid past timestamp window. A
transfer additionally confirms that the recreated value vector matches the
source exactly and in order, and that the change never lands on the canvas
address. The validator returns a report and can raise the matching typed error.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import DUST_P2WPKH_SATS, Config
from .encode import value_bounds
from .errors import (
    DustError,
    FeeRateError,
    LockTimeRangeError,
    NonStandardError,
    PhilargyryError,
    SizeCeilingError,
)
from .estimate import CONSENSUS_VSIZE_CEILING, RELAY_VSIZE_CEILING, tx_vsize
from .locktime import unpack_locktime
from .tx import BuiltTx

# The valid past timestamp window. A locktime above 500000000 is read as a Unix
# timestamp rather than a block height, so the transaction is final immediately.
_TIMESTAMP_FLOOR = 500_000_000
_UINT32_MAX = 0xFFFFFFFF


@dataclass(frozen=True)
class ValidationReport:
    """The full local check picture for a built transaction.

    Satoshi fields are integers, sizes are in virtual bytes.
    """

    kind: str
    output_count: int
    vsize: int
    relay_ceiling: int
    consensus_ceiling: int
    locked_sats: int
    fee_sats: int
    min_output_value: int
    magic: int
    codec_id: int
    side: int
    fee_rate: float  # paid, fee over the modelled virtual size, sat/vB
    min_fee_rate: float

    dust_ok: bool
    fee_rate_ok: bool
    size_ok: bool
    p2wpkh_only_ok: bool
    locktime_ok: bool
    change_not_canvas_ok: bool
    range_ok: bool
    values_match_ok: bool | None  # None when not a transfer

    @property
    def ok(self) -> bool:
        """True when every applicable check passes."""
        checks = [
            self.dust_ok,
            self.fee_rate_ok,
            self.size_ok,
            self.p2wpkh_only_ok,
            self.locktime_ok,
            self.change_not_canvas_ok,
            self.range_ok,
        ]
        if self.values_match_ok is not None:
            checks.append(self.values_match_ok)
        return all(checks)

    def report(self) -> str:
        """Return a short human readable report for the operator."""
        lines = [
            f"kind {self.kind}, outputs {self.output_count}, vsize {self.vsize} vB",
            f"locked {self.locked_sats} sat, fee {self.fee_sats} sat, "
            f"min output {self.min_output_value} sat",
            f"nLockTime magic 0x{self.magic:02X}, codec {self.codec_id}, side {self.side}",
            f"fee rate {self.fee_rate:.2f} sat/vB, minimum {self.min_fee_rate:g} sat/vB",
            f"dust_ok {self.dust_ok}, fee_rate_ok {self.fee_rate_ok}, size_ok {self.size_ok}, "
            f"p2wpkh_only_ok {self.p2wpkh_only_ok}, locktime_ok {self.locktime_ok}, "
            f"change_not_canvas_ok {self.change_not_canvas_ok}, range_ok {self.range_ok}",
        ]
        if self.values_match_ok is not None:
            lines.append(f"values_match_ok {self.values_match_ok}")
        lines.append(
            f"relay ceiling {self.relay_ceiling} vB, consensus ceiling {self.consensus_ceiling} vB"
        )
        return "\n".join(lines)

    def raise_for_status(self) -> None:
        """Raise the typed error for the first failing check, loudly.

        Raises:
            DustError, FeeRateError, SizeCeilingError, NonStandardError,
            LockTimeRangeError, or PhilargyryError depending on which check failed.
        """
        if not self.dust_ok:
            raise DustError(
                f"An output value {self.min_output_value} sat is below the "
                f"{DUST_P2WPKH_SATS} sat dust floor."
            )
        if not self.fee_rate_ok:
            raise FeeRateError(
                f"The fee rate {self.fee_rate:.2f} sat/vB is below the minimum of "
                f"{self.min_fee_rate:g} sat/vB. Many nodes would not relay it."
            )
        if not self.size_ok:
            raise SizeCeilingError(
                f"Virtual size {self.vsize} vB exceeds the relay policy ceiling of "
                f"{self.relay_ceiling} vB. The open network will not carry this "
                f"transaction. Shard it across several transactions, or seek direct "
                f"miner inclusion up to the consensus ceiling of "
                f"{self.consensus_ceiling} vB."
            )
        if not self.p2wpkh_only_ok:
            raise NonStandardError("Not every output is a standard P2WPKH output.")
        if not self.locktime_ok:
            raise LockTimeRangeError(
                "The nLockTime does not round trip to the expected magic, codec, "
                "and side inside the valid past timestamp window."
            )
        if not self.change_not_canvas_ok:
            raise PhilargyryError("The change output lands on the canvas address.")
        if not self.range_ok:
            raise NonStandardError(
                "A data output value is outside the valid data range for the offset and chunk size."
            )
        if self.values_match_ok is False:
            raise PhilargyryError(
                "The recreated value vector does not match the source exactly and in order."
            )


def check_fee_rate(fee_rate: float, cfg: Config) -> None:
    """Refuse a fee rate below the configured minimum, before anything is built.

    Raises:
        FeeRateError: when ``fee_rate`` is below ``cfg.min_fee_rate``.
    """
    if not fee_rate >= cfg.min_fee_rate:  # also refuses NaN
        raise FeeRateError(
            f"The fee rate {fee_rate:g} sat/vB is below the minimum of "
            f"{cfg.min_fee_rate:g} sat/vB. Many nodes would not relay it."
        )


def _is_p2wpkh(output: object) -> bool:
    """True when a bitcoinlib output is a native segwit P2WPKH output."""
    return getattr(output, "script_type", None) == "p2wpkh"


def validate(built: BuiltTx, *, cfg: Config) -> ValidationReport:
    """Validate a built transaction locally and return a report.

    Args:
        built: The unsigned transaction and its metadata.
        cfg: The configuration, supplying the expected magic.

    Returns:
        A ValidationReport. Call ``raise_for_status`` to fail loudly, or read the
        boolean fields to see the full picture.
    """
    outputs = list(built.tx.outputs)
    inputs = list(built.tx.inputs)
    output_values = [int(o.value) for o in outputs]
    min_output_value = min(output_values) if output_values else 0

    vsize = tx_vsize(len(inputs), len(outputs))
    magic, codec_id, side = unpack_locktime(built.locktime)

    dust_ok = min_output_value >= DUST_P2WPKH_SATS
    fee_rate = built.fee_sats / vsize if vsize else 0.0
    fee_rate_ok = fee_rate >= cfg.min_fee_rate
    size_ok = vsize <= RELAY_VSIZE_CEILING
    p2wpkh_only_ok = all(_is_p2wpkh(o) for o in outputs)

    if built.kind == "sweep":
        # A sweep carries no metadata, locktime zero is final and standard.
        locktime_ok = built.locktime == 0
    else:
        expected_side = side if built.side is None else built.side
        locktime_ok = (
            magic == cfg.magic
            and codec_id == built.codec.value
            and side == expected_side
            and _TIMESTAMP_FLOOR < built.locktime <= _UINT32_MAX
        )

    change_not_canvas_ok = True
    range_ok = True
    if built.kind in ("mint", "transfer"):
        canvas_outputs = [o for o in outputs if o.address == built.canvas_address]
        # Data outputs legitimately pay the canvas. Change must not, so the count
        # of canvas outputs must equal the number of data values, no more.
        change_not_canvas_ok = built.change_address != built.canvas_address and len(
            canvas_outputs
        ) == len(built.values)
        # Every data output value must be a possible data value.
        low, high = value_bounds(cfg.offset, cfg.chunk_size)
        range_ok = all(low <= int(o.value) <= high for o in canvas_outputs)

    values_match_ok: bool | None = None
    if built.kind == "transfer":
        values_match_ok = built.source_values == built.values

    return ValidationReport(
        kind=built.kind,
        output_count=len(outputs),
        vsize=vsize,
        relay_ceiling=RELAY_VSIZE_CEILING,
        consensus_ceiling=CONSENSUS_VSIZE_CEILING,
        locked_sats=built.locked_sats,
        fee_sats=built.fee_sats,
        min_output_value=min_output_value,
        magic=magic,
        codec_id=codec_id,
        side=side,
        fee_rate=fee_rate,
        min_fee_rate=cfg.min_fee_rate,
        dust_ok=dust_ok,
        fee_rate_ok=fee_rate_ok,
        size_ok=size_ok,
        p2wpkh_only_ok=p2wpkh_only_ok,
        locktime_ok=locktime_ok,
        change_not_canvas_ok=change_not_canvas_ok,
        range_ok=range_ok,
        values_match_ok=values_match_ok,
    )
