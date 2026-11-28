# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Fetch a transaction by id and parse its outputs. Network aware IO.

Two backends sit behind one interface. For testnet, mainnet, and regtest the
fetch goes through bitcoinlib's native Service and its default public providers.
For signet and testnet4 the fetch goes through a mempool style esplora REST
endpoint. An
explicit ``esplora_url`` on the Config forces the esplora backend for any
network. Both backends return the same plain data so the decoder never sees
which one was used. All values are in satoshis.
"""

from __future__ import annotations

from dataclasses import dataclass

import requests
from bitcoinlib.services.services import Service

from .config import Config, Network
from .errors import PhilargyryError
from .models import Utxo

_HTTP_TIMEOUT = 20


@dataclass(frozen=True)
class TxOutput:
    """One transaction output. Value is in satoshis."""

    vout: int
    address: str | None
    value: int


@dataclass(frozen=True)
class FetchedTx:
    """A fetched transaction, reduced to the fields the decoder needs."""

    txid: str
    locktime: int
    outputs: tuple[TxOutput, ...]

    def outputs_to(self, address: str) -> list[TxOutput]:
        """Return outputs paid to one address, in vout order."""
        return [o for o in self.outputs if o.address == address]


# Networks bitcoinlib's default providers do not serve, always fetched through
# a mempool style esplora endpoint.
_ESPLORA_NETWORKS = frozenset({Network.SIGNET, Network.TESTNET4})


def _use_esplora(cfg: Config) -> bool:
    """True when the esplora backend should serve this configuration."""
    return cfg.network in _ESPLORA_NETWORKS or cfg.esplora_url is not None


def _esplora_base(cfg: Config) -> str:
    """Return the esplora base URL without a trailing slash."""
    return cfg.resolve_endpoint().rstrip("/")


def fetch_tx(txid: str, *, cfg: Config) -> FetchedTx:
    """Fetch a transaction and parse its locktime and outputs.

    Args:
        txid: The transaction id to fetch.
        cfg: The configuration selecting the network and backend.

    Returns:
        A FetchedTx with the nLockTime and every output as address and value.

    Raises:
        PhilargyryError: when the transaction cannot be fetched.
    """
    if _use_esplora(cfg):
        return _fetch_tx_esplora(txid, cfg)
    return _fetch_tx_service(txid, cfg)


def _fetch_tx_esplora(txid: str, cfg: Config) -> FetchedTx:
    """Fetch through a mempool style esplora endpoint."""
    url = f"{_esplora_base(cfg)}/tx/{txid}"
    try:
        resp = requests.get(url, timeout=_HTTP_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # noqa: BLE001 - uniform failure surface
        raise PhilargyryError(f"esplora fetch failed for {txid}: {exc}") from exc
    outputs = tuple(
        TxOutput(
            vout=i,
            address=vout.get("scriptpubkey_address"),
            value=int(vout["value"]),
        )
        for i, vout in enumerate(data.get("vout", []))
    )
    return FetchedTx(txid=txid, locktime=int(data["locktime"]), outputs=outputs)


def _fetch_tx_service(txid: str, cfg: Config) -> FetchedTx:
    """Fetch through bitcoinlib's native Service."""
    srv = Service(network=cfg.network.bitcoinlib_name)
    try:
        tx = srv.gettransaction(txid)
    except Exception as exc:  # noqa: BLE001 - uniform failure surface
        raise PhilargyryError(f"service fetch failed for {txid}: {exc}") from exc
    if tx is None:
        raise PhilargyryError(f"transaction {txid} not found")
    outputs = tuple(
        TxOutput(vout=i, address=out.address, value=int(out.value))
        for i, out in enumerate(tx.outputs)
    )
    return FetchedTx(txid=txid, locktime=int(tx.locktime), outputs=outputs)


def fetch_utxos(address: str, *, cfg: Config) -> list[Utxo]:
    """Fetch the unspent outputs of an address. Used to fund fees.

    Args:
        address: The address to look up.
        cfg: The configuration selecting the network and backend.

    Returns:
        The unspent outputs at the address, values in satoshis.

    Raises:
        PhilargyryError: when the lookup fails.
    """
    if _use_esplora(cfg):
        url = f"{_esplora_base(cfg)}/address/{address}/utxo"
        try:
            resp = requests.get(url, timeout=_HTTP_TIMEOUT)
            resp.raise_for_status()
            rows = resp.json()
        except Exception as exc:  # noqa: BLE001 - uniform failure surface
            raise PhilargyryError(f"esplora utxo fetch failed: {exc}") from exc
        return [
            Utxo(txid=r["txid"], vout=int(r["vout"]), value=int(r["value"]), address=address)
            for r in rows
        ]
    srv = Service(network=cfg.network.bitcoinlib_name)
    try:
        rows = srv.getutxos(address)
    except Exception as exc:  # noqa: BLE001 - uniform failure surface
        raise PhilargyryError(f"service utxo fetch failed: {exc}") from exc
    result: list[Utxo] = []
    for r in rows or []:
        result.append(
            Utxo(
                txid=r["txid"],
                vout=int(r.get("output_n", r.get("vout", 0))),
                value=int(r["value"]),
                address=address,
            )
        )
    return result
