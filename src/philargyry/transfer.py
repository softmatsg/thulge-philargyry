# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Build the transfer transaction and the sweep helper. Network aware IO.

Transfer is a first class operation. The artwork changes hands by spending its
data outputs and recreating them for a new owner. The current holder spends all
N data outputs together with one funding input, recreates the N data values
unchanged and in the same order paid to the new owner canvas address, and pays
any leftover to a change output on a separate address. The data values appear
identically on the input and output sides, so the fee is paid entirely by the
funding input. The funding input is placed last and the change never lands on
the canvas address, so the decoder still collects only the canvas outputs in
order. The new transaction keeps the same nLockTime metadata, so it decodes as
the same artwork.

Sweep reclaims the locked capital. It spends all data outputs to one address and
is mechanically a transfer to oneself with no value preservation, so the fee may
come from the data values themselves. All values are in satoshis.
"""

from __future__ import annotations

import math

from bitcoinlib.transactions import Transaction

from .config import Codec, Config, dust_floor
from .errors import DustError, PhilargyryError
from .estimate import tx_vsize
from .fetch import fetch_tx
from .locktime import unpack_locktime
from .models import Utxo
from .tx import BuiltTx, _add_input, check_change


def _source_data_inputs(
    source_txid: str, source_canvas_address: str, cfg: Config
) -> tuple[list[Utxo], list[int], int]:
    """Fetch the source and return its canvas data inputs, values, and locktime."""
    fetched = fetch_tx(source_txid, cfg=cfg)
    data_outs = fetched.outputs_to(source_canvas_address)
    if not data_outs:
        raise PhilargyryError(
            f"No data outputs found at canvas address {source_canvas_address} "
            f"in transaction {source_txid}."
        )
    inputs = [
        Utxo(txid=source_txid, vout=o.vout, value=o.value, address=source_canvas_address)
        for o in data_outs
    ]
    values = [o.value for o in data_outs]
    return inputs, values, fetched.locktime


def _select_for_fee(
    funding_utxos: list[Utxo], n_data: int, n_outputs: int, cfg: Config
) -> tuple[list[Utxo], int, int]:
    """Select funding inputs to cover only the fee, since data values pass through.

    Returns the selected inputs, their total, and the final fee. Raises when the
    funding cannot cover the fee.
    """
    ordered = sorted(funding_utxos, key=lambda u: u.value, reverse=True)
    selected: list[Utxo] = []
    total = 0
    index = 0
    while True:
        k = max(1, len(selected))
        fee = math.ceil(tx_vsize(n_data + k, n_outputs) * cfg.fee_rate)
        if total >= fee and selected:
            return selected, total, fee
        if index >= len(ordered):
            raise PhilargyryError(
                f"Insufficient funding for the transfer fee. Need {fee} sat, have {total} sat."
            )
        selected.append(ordered[index])
        total += ordered[index].value
        index += 1


def build_transfer(
    source_txid: str,
    *,
    source_canvas_address: str,
    recipient_canvas_address: str,
    change_address: str,
    funding_utxos: list[Utxo],
    cfg: Config,
) -> BuiltTx:
    """Build an unsigned transfer that recreates the value vector for a new owner.

    Args:
        source_txid: The transaction holding the artwork now.
        source_canvas_address: The canvas address the source data outputs pay to.
        recipient_canvas_address: The new owner canvas address.
        change_address: Address for the leftover funding. Must differ from the
            recipient canvas address.
        funding_utxos: Spendable outputs that pay the fee.
        cfg: The configuration.

    Returns:
        A BuiltTx that recreates the source values in order, unsigned, with the
        source nLockTime preserved.

    Raises:
        PhilargyryError: when no source data is found or funding is insufficient.
        DustError: when the change would be dust for the change address type.
        FeeRateError: when the fee rate is below cfg.min_fee_rate.
    """
    from .validate import check_fee_rate  # validate imports the tx module

    check_fee_rate(cfg.fee_rate, cfg)
    data_inputs, source_values, locktime = _source_data_inputs(
        source_txid, source_canvas_address, cfg
    )
    _, codec_id, _ = unpack_locktime(locktime)
    n_data = len(source_values)
    locked = sum(source_values)

    selected, funding_total, fee = _select_for_fee(
        funding_utxos, n_data=n_data, n_outputs=n_data + 1, cfg=cfg
    )
    change = funding_total - fee
    check_change(change, change_address)

    tx = Transaction(network=cfg.network.bitcoinlib_name, witness_type="segwit", locktime=locktime)
    for utxo in data_inputs:  # data inputs first
        _add_input(tx, utxo)
    for utxo in selected:  # funding input placed last
        _add_input(tx, utxo)
    for value in source_values:  # recreate the value vector in order
        tx.add_output(value=value, address=recipient_canvas_address)
    if change > 0:
        tx.add_output(value=change, address=change_address)

    return BuiltTx(
        tx=tx,
        kind="transfer",
        canvas_address=recipient_canvas_address,
        change_address=change_address,
        values=list(source_values),
        side=unpack_locktime(locktime)[2],
        codec=Codec(codec_id),
        locktime=locktime,
        locked_sats=locked,
        fee_sats=fee,
        change_sats=change,
        funding_total=funding_total,
        data_input_count=n_data,
        source_values=list(source_values),
        inputs=data_inputs + selected,
    )


def sweep(
    source_txid: str,
    *,
    source_canvas_address: str,
    destination_address: str,
    funding_utxos: list[Utxo],
    cfg: Config,
) -> BuiltTx:
    """Build an unsigned sweep that reclaims the locked capital to one address.

    The sweep spends all data outputs and any supplied funding to a single
    destination output. There is no value preservation, so the fee may be drawn
    from the data values themselves and funding is optional.

    Args:
        source_txid: The transaction holding the data outputs.
        source_canvas_address: The canvas address the data outputs pay to.
        destination_address: Where the reclaimed capital is sent.
        funding_utxos: Optional extra inputs.
        cfg: The configuration.

    Returns:
        A BuiltTx with a single destination output, unsigned.

    Raises:
        DustError: when the swept amount would be dust for the destination type.
        FeeRateError: when the fee rate is below cfg.min_fee_rate.
    """
    from .validate import check_fee_rate  # validate imports the tx module

    check_fee_rate(cfg.fee_rate, cfg)
    data_inputs, source_values, _ = _source_data_inputs(source_txid, source_canvas_address, cfg)
    inputs = data_inputs + list(funding_utxos)
    total_in = sum(u.value for u in inputs)
    fee = math.ceil(tx_vsize(len(inputs), 1) * cfg.fee_rate)
    out_value = total_in - fee
    floor = dust_floor(destination_address)
    if out_value < floor:
        raise DustError(
            f"Swept amount {out_value} sat is below the {floor} sat dust floor for the "
            f"destination address type after a {fee} sat fee."
        )

    tx = Transaction(network=cfg.network.bitcoinlib_name, witness_type="segwit", locktime=0)
    for utxo in inputs:
        _add_input(tx, utxo)
    tx.add_output(value=out_value, address=destination_address)

    return BuiltTx(
        tx=tx,
        kind="sweep",
        canvas_address=destination_address,
        change_address=destination_address,
        values=[],
        side=None,
        codec=cfg.codec,
        locktime=0,
        locked_sats=sum(source_values),
        fee_sats=fee,
        change_sats=0,
        funding_total=sum(u.value for u in funding_utxos),
        data_input_count=len(data_inputs),
        inputs=inputs,
    )
