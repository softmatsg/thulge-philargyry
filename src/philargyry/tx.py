# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Build the mint transaction, set the nLockTime metadata, and report it.

The builder returns an unsigned transaction with the nLockTime already packed.
The flow is build, validate, sign, broadcast. The nLockTime is finalised here
because it is committed in the sighash, so signing must come after it is set.
Signing happens in the wallet, not here. All values are in satoshis.

A mint spends one or more funding inputs and creates one data output per chunk,
each paid to the canvas address at value offset plus chunk, plus a change output
paid to a separate change address. The number of data outputs equals the blob
length, so the decoder recovers the length from the output count.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from bitcoinlib.transactions import Transaction

from .config import DUST_P2WPKH_SATS, Codec, Config
from .encode import blob_to_values
from .errors import PhilargyryError
from .estimate import mint_vsize
from .image import compress, ingest, to_bilevel_square
from .locktime import pack_locktime
from .models import Utxo


@dataclass
class BuiltTx:
    """An unsigned transaction with the metadata needed to validate and report.

    Satoshi fields are integers. The wrapped ``tx`` is a bitcoinlib Transaction
    that can later export to PSBT for a buyer funded transfer without changing
    this shape.
    """

    tx: Transaction
    kind: str  # 'mint', 'transfer', or 'sweep'
    canvas_address: str
    change_address: str
    values: list[int]  # data output values in vout order
    side: int | None
    codec: Codec
    locktime: int
    locked_sats: int
    fee_sats: int
    change_sats: int
    funding_total: int
    data_input_count: int = 0
    source_values: list[int] | None = None  # set for transfer, for the match check
    inputs: list[Utxo] = field(default_factory=list)


def _select_funding(
    funding_utxos: list[Utxo], required_without_fee: int, output_count_for_fee: int, cfg: Config
) -> tuple[list[Utxo], int, int]:
    """Greedily select funding inputs to cover the required amount plus the fee.

    The fee depends on the number of inputs, so it is recomputed as inputs are
    added. Returns the selected inputs, their total, and the final fee.

    Raises:
        PhilargyryError: when the funding cannot cover the required amount.
    """
    ordered = sorted(funding_utxos, key=lambda u: u.value, reverse=True)
    selected: list[Utxo] = []
    total = 0
    index = 0
    while True:
        fee = math.ceil(
            mint_vsize(output_count_for_fee, funding_inputs=max(1, len(selected))) * cfg.fee_rate
        )
        if total >= required_without_fee + fee and selected:
            return selected, total, fee
        if index >= len(ordered):
            raise PhilargyryError(
                f"Insufficient funding. Need {required_without_fee + fee} sat, "
                f"have {total} sat across {len(selected)} inputs."
            )
        selected.append(ordered[index])
        total += ordered[index].value
        index += 1


def _add_input(tx: Transaction, utxo: Utxo) -> None:
    """Add one P2WPKH input by reference, with no key, for later signing."""
    tx.add_input(
        prev_txid=utxo.txid,
        output_n=utxo.vout,
        value=utxo.value,
        address=utxo.address,
        witness_type="segwit",
    )


def build_mint(
    image_path: str,
    *,
    canvas_address: str,
    change_address: str,
    funding_utxos: list[Utxo],
    cfg: Config,
    side: int | None = None,
) -> BuiltTx:
    """Build an unsigned mint transaction carrying the image in its output values.

    Args:
        image_path: Path to the source image.
        canvas_address: Address that receives the data outputs and marks them
            for the decoder.
        change_address: Address that receives the leftover funding. Must differ
            from the canvas address so the decoder can tell change from data.
        funding_utxos: Spendable outputs that pay the locked capital and the fee.
        cfg: The configuration.
        side: Target square side in pixels. When None the native larger
            dimension is used. A smaller side lowers the blob size and the locked
            capital. The side actually used is packed into the nLockTime.

    Returns:
        A BuiltTx with the nLockTime packed and every output placed, unsigned.

    Raises:
        PhilargyryError: when funding is insufficient.
    """
    img = to_bilevel_square(ingest(image_path), side)
    blob, side = compress(img, cfg.codec)
    values = blob_to_values(blob, offset=cfg.offset, chunk_size=cfg.chunk_size)
    locked = sum(values)
    locktime = pack_locktime(cfg.codec.value, side, magic=cfg.magic)

    selected, funding_total, fee = _select_funding(
        funding_utxos, required_without_fee=locked, output_count_for_fee=len(values), cfg=cfg
    )
    change = funding_total - locked - fee
    keep_change = change >= DUST_P2WPKH_SATS

    tx = Transaction(network=cfg.network.bitcoinlib_name, witness_type="segwit", locktime=locktime)
    for utxo in selected:
        _add_input(tx, utxo)
    for value in values:
        tx.add_output(value=value, address=canvas_address)
    if keep_change:
        tx.add_output(value=change, address=change_address)
    else:
        # Change below the dust floor is absorbed into the fee rather than created.
        fee = funding_total - locked
        change = 0

    return BuiltTx(
        tx=tx,
        kind="mint",
        canvas_address=canvas_address,
        change_address=change_address,
        values=values,
        side=side,
        codec=cfg.codec,
        locktime=locktime,
        locked_sats=locked,
        fee_sats=fee,
        change_sats=change,
        funding_total=funding_total,
        data_input_count=0,
        inputs=selected,
    )
