# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Submit a signed transaction and check status. Network aware IO.

Broadcasting uses bitcoinlib's native Service and its default public providers
for testnet, mainnet, and regtest, and a mempool style esplora endpoint for
signet and testnet4. There is no local node and there are no RPC calls, so the library rides
the default public nodes and must respect their relay policies. Mainnet is gated
hard, it is reachable only when allow_mainnet is true on the Config and confirm
is true on this call.
"""

from __future__ import annotations

import logging

import requests
from bitcoinlib.services.services import Service

from .config import Config, Network
from .errors import MainnetGateError, PhilargyryError
from .fetch import _esplora_base, _use_esplora, fetch_tx
from .tx import BuiltTx
from .validate import validate

logger = logging.getLogger("philargyry")

_HTTP_TIMEOUT = 30


def _check_mainnet_gate(cfg: Config, confirm: bool) -> None:
    """Refuse a mainnet broadcast unless explicitly allowed and confirmed."""
    if cfg.network is Network.MAINNET and not (cfg.allow_mainnet and confirm):
        raise MainnetGateError(
            "Mainnet broadcast refused. Set Config.allow_mainnet=True and pass "
            "confirm=True to spend real money."
        )


def broadcast(
    built: BuiltTx,
    *,
    cfg: Config,
    confirm: bool = False,
    revalidate: bool = True,
) -> str:
    """Broadcast a signed transaction and return its transaction id.

    Args:
        built: The built transaction. Its wrapped tx must already be signed.
        cfg: The configuration selecting network and backend.
        confirm: Required true alongside Config.allow_mainnet to touch mainnet.
        revalidate: When true, run the local validator one last time before
            sending so an oversized or non standard transaction fails loudly.

    Returns:
        The broadcast transaction id.

    Raises:
        MainnetGateError: when broadcasting to mainnet without the explicit gate.
        PhilargyryError: when the transaction is unsigned or the node rejects it.
    """
    _check_mainnet_gate(cfg, confirm)
    if revalidate:
        validate(built, cfg=cfg).raise_for_status()

    if not built.tx.verify():
        raise PhilargyryError("Transaction is not fully signed, sign before broadcast.")
    raw_hex = built.tx.raw_hex()

    if _use_esplora(cfg):
        txid = _broadcast_esplora(raw_hex, cfg)
    else:
        txid = _broadcast_service(raw_hex, cfg)
    logger.info("broadcast network=%s txid=%s", cfg.network.value, txid)
    return txid


def _broadcast_esplora(raw_hex: str, cfg: Config) -> str:
    """POST a raw transaction to a mempool style endpoint, return the txid."""
    url = f"{_esplora_base(cfg)}/tx"
    try:
        resp = requests.post(url, data=raw_hex, timeout=_HTTP_TIMEOUT)
        resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001 - uniform failure surface
        body = getattr(getattr(exc, "response", None), "text", "")
        raise PhilargyryError(f"esplora broadcast rejected: {exc} {body}") from exc
    return resp.text.strip()


def _broadcast_service(raw_hex: str, cfg: Config) -> str:
    """Send a raw transaction through bitcoinlib Service, return the txid."""
    srv = Service(network=cfg.network.bitcoinlib_name)
    result = srv.sendrawtransaction(raw_hex)
    if not result:
        raise PhilargyryError(f"service broadcast failed: {srv.errors}")
    txid = (result.get("txid") or result.get("result")) if isinstance(result, dict) else result
    if not txid:
        raise PhilargyryError(f"service broadcast returned no txid: {srv.errors}")
    return str(txid)


def status(txid: str, *, cfg: Config) -> dict[str, bool]:
    """Report whether a transaction is visible on the network.

    Args:
        txid: The transaction id to check.
        cfg: The configuration selecting network and backend.

    Returns:
        A dict with ``found`` set true when the transaction can be fetched.
    """
    try:
        fetch_tx(txid, cfg=cfg)
        return {"found": True}
    except PhilargyryError:
        return {"found": False}
