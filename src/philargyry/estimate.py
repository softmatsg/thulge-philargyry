# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Cost and capacity estimation. Pure given a price, no network or disk.

The estimator exists because the central risk of this project is locking far
more money than expected. It computes the locked capital exactly from the real
bytes rather than from an average, reports the mint and transfer fees, and
classifies transfer feasibility against the relay policy ceiling and the
consensus ceiling so a buyer learns whether a piece can move on the open network
before any money is committed.

All satoshi figures are integers. All virtual sizes are in virtual bytes. Dollar
figures use the configured price in dollars per whole bitcoin and are None when
no price is available.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from .config import Codec, Config
from .encode import blob_to_values
from .errors import PriceMissingError
from .image import PILImage, compress, ingest, to_bilevel_square

# Virtual size model in virtual bytes.
BASE_VSIZE = 10.5  # version, marker and flag, counts, nLockTime overhead
P2WPKH_INPUT_VSIZE = 68.0
P2WPKH_OUTPUT_VSIZE = 31.0

# Ceilings in virtual bytes. The relay ceiling is a per node policy, the
# consensus ceiling is the block rule.
RELAY_VSIZE_CEILING = 100_000
CONSENSUS_VSIZE_CEILING = 1_000_000

SATS_PER_BTC = 100_000_000

# Transfer feasibility classes.
FEASIBLE_OPEN = "open relay"
FEASIBLE_MINER = "miner only"
FEASIBLE_NEVER = "not as a single transaction"


def tx_vsize(n_inputs: int, n_outputs: int) -> int:
    """Virtual size of a P2WPKH only transaction in virtual bytes."""
    total = BASE_VSIZE + n_inputs * P2WPKH_INPUT_VSIZE + n_outputs * P2WPKH_OUTPUT_VSIZE
    return math.ceil(total)


def mint_vsize(output_count: int, *, funding_inputs: int = 1) -> int:
    """Virtual size of a mint transaction in virtual bytes.

    A mint spends a small number of funding inputs and creates one data output
    per chunk plus one change output.
    """
    total = (
        BASE_VSIZE + funding_inputs * P2WPKH_INPUT_VSIZE + (output_count + 1) * P2WPKH_OUTPUT_VSIZE
    )
    return math.ceil(total)


def transfer_vsize(output_count: int) -> int:
    """Virtual size of a transfer transaction in virtual bytes.

    A transfer spends every data output plus one funding input, and recreates
    every data output plus one change output, so it is heavy on both sides at
    roughly ninety nine virtual bytes per output.
    """
    total = (
        BASE_VSIZE
        + (output_count + 1) * P2WPKH_INPUT_VSIZE
        + (output_count + 1) * P2WPKH_OUTPUT_VSIZE
    )
    return math.ceil(total)


def classify_transfer(vsize: int) -> str:
    """Classify a transfer virtual size against the two ceilings."""
    if vsize <= RELAY_VSIZE_CEILING:
        return FEASIBLE_OPEN
    if vsize <= CONSENSUS_VSIZE_CEILING:
        return FEASIBLE_MINER
    return FEASIBLE_NEVER


# Transfer class names, aware of the sweep-and-re-mint route. The bands are by
# data-output count N, with every threshold derived from the same vsize model the
# validator uses, never from a hardcoded round number.
TRANSFER_RELAY = "relay-movable"
TRANSFER_TWO_TX = "two-tx"
TRANSFER_MUST_SHARD = "must-shard"
TRANSFER_V2 = "v2 multi-tx"

# A generous scan bound for the ceiling searches. No real piece approaches it.
_CEILING_SCAN_MAX = 40_000


def _max_outputs_under_relay(vsize_of_n: object) -> int:
    """Largest output count N whose modelled vsize stays at or under the relay ceiling."""
    n = 1
    while n <= _CEILING_SCAN_MAX and vsize_of_n(n) <= RELAY_VSIZE_CEILING:  # type: ignore[operator]
        n += 1
    return n - 1


def transfer_ceiling() -> int:
    """Single-tx combined transfer ceiling in data outputs, near 1010."""
    return _max_outputs_under_relay(transfer_vsize)


def sweep_ceiling() -> int:
    """Sweep leg ceiling in data outputs, N inputs to one output, near 1470."""
    return _max_outputs_under_relay(lambda n: tx_vsize(n, 1))


def remint_ceiling() -> int:
    """Re-mint leg ceiling in data outputs, equals the mint ceiling, near 3223."""
    return _max_outputs_under_relay(mint_vsize)


def transfer_class(output_count: int) -> str:
    """Classify how a piece of N data outputs can change hands.

    Bands by N, all thresholds computed from the vsize constants:
      relay-movable, one standard transfer fits the relay ceiling.
      two-tx, a single sweep then a re-mint fit, the sweep being the binding leg.
      must-shard, the sweep is split across transactions but one re-mint still
        holds every output.
      v2 multi-tx, beyond a single re-mint, needs the multi transaction form.
    """
    if output_count <= transfer_ceiling():
        return TRANSFER_RELAY
    if output_count <= sweep_ceiling():
        return TRANSFER_TWO_TX
    if output_count <= remint_ceiling():
        return TRANSFER_MUST_SHARD
    return TRANSFER_V2


def _to_usd(sats: int, price: float | None) -> float | None:
    """Convert satoshis to dollars at the given price, or None without a price."""
    if price is None:
        return None
    return sats / SATS_PER_BTC * price


@dataclass(frozen=True)
class Estimate:
    """The full cost and capacity picture for a piece.

    Satoshi fields are integers, virtual sizes are in virtual bytes, dollar
    fields are None when no price was available.
    """

    blob_size: int  # B, compressed bytes
    output_count: int  # number of data outputs
    side: int | None  # square side in pixels, None when estimating from a blob
    codec: Codec
    offset: int
    chunk_size: int
    fee_rate: float

    locked_sats: int
    mint_fee_sats: int
    transfer_fee_sats: int
    total_mint_sats: int  # locked plus the mint fee

    mint_vsize: int
    transfer_vsize: int
    mint_feasible: bool
    transfer_feasibility: str

    price_usd: float | None
    locked_usd: float | None
    mint_fee_usd: float | None
    transfer_fee_usd: float | None
    total_mint_usd: float | None

    warnings: tuple[str, ...] = ()
    # The two ceilings, reported as separate fields so a caller sees both. The
    # relay ceiling is a per node policy, the consensus ceiling is the block rule.
    relay_vsize_ceiling: int = RELAY_VSIZE_CEILING
    consensus_vsize_ceiling: int = CONSENSUS_VSIZE_CEILING

    def report(self) -> str:
        """Return a short human readable summary of the estimate."""
        lines = [
            f"blob {self.blob_size} bytes in {self.output_count} outputs"
            + (f", side {self.side}" if self.side is not None else ""),
            f"codec {self.codec.name}, offset {self.offset} sat, "
            f"chunk {self.chunk_size} byte, fee rate {self.fee_rate} sat/vB",
            f"locked {self.locked_sats} sat"
            + (f" (${self.locked_usd:,.2f})" if self.locked_usd is not None else ""),
            f"mint fee {self.mint_fee_sats} sat, mint vsize {self.mint_vsize} vB, "
            f"mint feasible {self.mint_feasible}",
            f"transfer fee {self.transfer_fee_sats} sat, "
            f"transfer vsize {self.transfer_vsize} vB, "
            f"transfer {self.transfer_feasibility}",
        ]
        lines.extend(f"warning {w}" for w in self.warnings)
        return "\n".join(lines)


def _blob_and_side(
    source: str | Path | bytes | PILImage, cfg: Config, side: int | None
) -> tuple[bytes, int | None]:
    """Resolve a source into a blob and an optional side.

    A bytes source is treated as an already compressed blob with no known side.
    Anything else is ingested, squared to bilevel at the requested side, and
    compressed. When ``side`` is None the native larger dimension is used.
    """
    if isinstance(source, bytes):
        return source, None
    img = to_bilevel_square(ingest(source), side)
    blob, resolved_side = compress(img, cfg.codec)
    return blob, resolved_side


def _chunk_warnings(chunk_size: int) -> tuple[str, ...]:
    """Warn when the chunk size leaves the byte aligned safe region.

    Above one byte per output the per output value grows as a power of two and
    the locked capital explodes, so anything above one byte is flagged.
    """
    if chunk_size > 1:
        return (
            f"chunk_size {chunk_size} is above the safe byte aligned default of 1, "
            "the per output value and locked capital grow as a power of two",
        )
    return ()


def estimate(
    source: str | Path | bytes | PILImage, *, cfg: Config, side: int | None = None
) -> Estimate:
    """Estimate the cost and capacity of encoding a source.

    Args:
        source: An image path, an open image, or an already compressed blob.
        cfg: The configuration carrying offset, chunk size, codec, fee rate, and
            the price source.
        side: Target square side in pixels. When None the native larger
            dimension is used. A smaller side cuts the transition count, so the
            blob and the locked capital shrink. Ignored when source is a blob.

    Returns:
        An Estimate with the locked capital computed exactly from the real bytes,
        the mint and transfer fees, the virtual sizes, the feasibility classes,
        and the dollar figures when a price is available.
    """
    blob, side = _blob_and_side(source, cfg, side)
    values = blob_to_values(blob, offset=cfg.offset, chunk_size=cfg.chunk_size)
    output_count = len(values)
    locked_sats = sum(values)

    m_vsize = mint_vsize(output_count)
    t_vsize = transfer_vsize(output_count)
    mint_fee_sats = math.ceil(m_vsize * cfg.fee_rate)
    transfer_fee_sats = math.ceil(t_vsize * cfg.fee_rate)
    total_mint_sats = locked_sats + mint_fee_sats

    try:
        price: float | None = cfg.resolve_price()
    except PriceMissingError:
        price = None

    return Estimate(
        blob_size=len(blob),
        output_count=output_count,
        side=side,
        codec=cfg.codec,
        offset=cfg.offset,
        chunk_size=cfg.chunk_size,
        fee_rate=cfg.fee_rate,
        locked_sats=locked_sats,
        mint_fee_sats=mint_fee_sats,
        transfer_fee_sats=transfer_fee_sats,
        total_mint_sats=total_mint_sats,
        mint_vsize=m_vsize,
        transfer_vsize=t_vsize,
        mint_feasible=m_vsize <= RELAY_VSIZE_CEILING,
        transfer_feasibility=classify_transfer(t_vsize),
        price_usd=price,
        locked_usd=_to_usd(locked_sats, price),
        mint_fee_usd=_to_usd(mint_fee_sats, price),
        transfer_fee_usd=_to_usd(transfer_fee_sats, price),
        total_mint_usd=_to_usd(total_mint_sats, price),
        warnings=_chunk_warnings(cfg.chunk_size),
    )


def max_blob_for_budget(budget_usd: float, *, cfg: Config) -> int:
    """Return the largest blob size in bytes that fits a dollar budget.

    The budget covers the locked capital plus the mint fee. The worst case per
    byte cost is assumed, where every byte is 0xFF, so the returned size is safe
    for any image of that compressed size. The reverse of the cost estimate.

    Args:
        budget_usd: The dollar budget for locked capital plus mint fee.
        cfg: The configuration, must resolve to a price.

    Returns:
        The maximum blob size in bytes that stays within the budget.

    Raises:
        PriceMissingError: when no price is available.
    """
    price = cfg.resolve_price()
    budget_sats = int(budget_usd / price * SATS_PER_BTC)
    max_value = cfg.offset + ((1 << (8 * cfg.chunk_size)) - 1)
    count = 0
    while True:
        nxt = count + 1
        locked = nxt * max_value
        fee = math.ceil(mint_vsize(nxt) * cfg.fee_rate)
        if locked + fee > budget_sats:
            break
        count = nxt
    return count * cfg.chunk_size
