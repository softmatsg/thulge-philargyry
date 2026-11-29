# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Configuration and switchability.

A single immutable Config object carries every choice and threads through every
function. The same code paths serve all networks without branching on string
literals scattered through the code. Nothing about the network or the addresses
is hardcoded in logic.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum

from .errors import NonStandardError, PriceMissingError

PRICE_ENV_VAR = "PHILARGYRY_BTC_USD"

# The relay dust floor for a native segwit P2WPKH output, in satoshis. An output
# at or above this value is not dust and will relay.
DUST_P2WPKH_SATS = 294

# The relay dust floor per output script type, Bitcoin Core's rule at its default
# 3 sat/vB dust relay fee. A change or sweep output takes the floor of its own
# address type, a taproot change output of 294 sat would not relay.
DUST_BY_SCRIPT_TYPE = {"p2wpkh": 294, "p2tr": 330, "p2wsh": 330, "p2sh": 540, "p2pkh": 546}

# Below 1 sat/vB many nodes still drop a transaction, so it may never confirm.
DEFAULT_MIN_FEE_RATE = 1.0


def dust_floor(address: str) -> int:
    """The smallest relayable output value for an address, by its script type.

    Raises:
        NonStandardError: when the address type has no standard dust floor.
    """
    from bitcoinlib.keys import Address

    script_type = Address.parse(address).script_type
    if script_type not in DUST_BY_SCRIPT_TYPE:
        raise NonStandardError(f"No standard dust floor for a {script_type} address.")
    return DUST_BY_SCRIPT_TYPE[script_type]


class Network(Enum):
    """The target networks. The value is the protocol level name.

    TESTNET is testnet3, kept under its original name for compatibility.
    """

    REGTEST = "regtest"
    TESTNET = "testnet"
    TESTNET4 = "testnet4"
    SIGNET = "signet"
    MAINNET = "mainnet"

    @property
    def bitcoinlib_name(self) -> str:
        """Map to the network name bitcoinlib understands.

        Mainnet is named ``bitcoin``. Signet and testnet4 share the testnet
        address format and transaction parameters, so they are constructed as
        testnet and differ only in the broadcast provider.
        """
        return {
            Network.REGTEST: "regtest",
            Network.TESTNET: "testnet",
            Network.TESTNET4: "testnet",
            Network.SIGNET: "testnet",
            Network.MAINNET: "bitcoin",
        }[self]

    @property
    def is_mainnet(self) -> bool:
        """True only for the mainnet network."""
        return self is Network.MAINNET


class Codec(Enum):
    """The compression codec used for the bilevel blob."""

    G4 = 1
    JBIG2 = 2


# Default explorer and esplora style endpoints keyed by network. These are used
# for explorer links and as the optional custom provider for the broadcast and
# fetch clients. A local regtest or a private esplora can be supplied through
# Config.esplora_url to override the entry for the active network.
_ENDPOINTS: dict[Network, str] = {
    Network.REGTEST: "http://localhost:3002",
    Network.TESTNET: "https://blockstream.info/testnet/api",
    Network.TESTNET4: "https://mempool.space/testnet4/api",
    Network.SIGNET: "https://mempool.space/signet/api",
    Network.MAINNET: "https://blockstream.info/api",
}


@dataclass(frozen=True)
class Config:
    """Immutable carrier of every network and encoding choice.

    Units: ``offset`` and the encoded output values are in satoshis,
    ``fee_rate`` is in satoshis per virtual byte, ``btc_usd`` is United States
    dollars per whole bitcoin.
    """

    network: Network
    offset: int = 294  # dust safe floor in satoshis, 330 available as a margin
    chunk_size: int = 1  # bytes per output, near capital optimal at 1
    codec: Codec = Codec.G4
    magic: int = 0x50  # 'P'
    fee_rate: float = 2.0  # satoshis per virtual byte, override per call
    min_fee_rate: float = DEFAULT_MIN_FEE_RATE  # builds below this rate are refused
    esplora_url: str | None = None  # resolved from network when None
    btc_usd: float | None = None  # read from PHILARGYRY_BTC_USD when None
    allow_mainnet: bool = False  # hard gate, must be true to touch mainnet

    def resolve_endpoint(self) -> str:
        """Return the explorer endpoint for the active network.

        The explicit ``esplora_url`` wins when set, otherwise the value comes
        from the per network table. The result never depends on a string literal
        scattered through calling code.
        """
        if self.esplora_url is not None:
            return self.esplora_url
        return _ENDPOINTS[self.network]

    def resolve_price(self) -> float:
        """Return the Bitcoin price in dollars per whole bitcoin.

        The explicit ``btc_usd`` field wins, then the environment variable
        ``PHILARGYRY_BTC_USD``. There is no hardcoded fallback constant.

        Raises:
            PriceMissingError: when neither source supplies a price.
        """
        if self.btc_usd is not None:
            return self.btc_usd
        env = os.environ.get(PRICE_ENV_VAR)
        if env is not None and env.strip() != "":
            return float(env)
        raise PriceMissingError(
            f"No Bitcoin price supplied. Set Config.btc_usd or {PRICE_ENV_VAR}."
        )
