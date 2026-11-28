# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Wallet boundary, address roles, and the signing boundary.

Addresses are roles, not constants. The library accepts the canvas, change, and
funding addresses as arguments while the wallet supplies them. This module is the
one place private keys live, and it never writes a key, seed, or mnemonic to
disk. Secrets are read from the environment or from a value supplied at runtime.

The wallet derives BIP84 native segwit P2WPKH keys. A development flow can reuse
one funded address for every role, and a production flow can issue a fresh
address per role. The library never assumes reuse and never assumes distinctness.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from bitcoinlib.keys import HDKey
from bitcoinlib.mnemonic import Mnemonic

from .config import Network

MNEMONIC_ENV_VAR = "PHILARGYRY_MNEMONIC"
WIF_ENV_VAR = "PHILARGYRY_WIF"

# BIP84 coin type, 0 for mainnet and 1 for every test network.
_COIN_TYPE = {
    Network.MAINNET: 0,
    Network.TESTNET: 1,
    Network.TESTNET4: 1,
    Network.SIGNET: 1,
    Network.REGTEST: 1,
}


@dataclass
class Wallet:
    """A segwit key source and signer for one network.

    The wallet holds either a master key derived from a mnemonic, or a single
    imported key for the simplest development flow. Keys stay in memory only.
    """

    network: Network
    _master: HDKey
    _single: bool = False  # True when built from one imported key
    _next_index: int = field(default=0)

    @classmethod
    def from_mnemonic(cls, words: str, network: Network) -> Wallet:
        """Build a hierarchical wallet from a BIP39 mnemonic."""
        seed = Mnemonic().to_seed(words)
        master = HDKey.from_seed(seed, network=network.bitcoinlib_name, witness_type="segwit")
        return cls(network=network, _master=master)

    @classmethod
    def from_wif(cls, wif: str, network: Network) -> Wallet:
        """Build a single key wallet from a WIF private key, the dev flow."""
        key = HDKey(wif, network=network.bitcoinlib_name, witness_type="segwit")
        return cls(network=network, _master=key, _single=True)

    @classmethod
    def from_env(cls, network: Network) -> Wallet:
        """Build a wallet from the environment.

        Reads ``PHILARGYRY_MNEMONIC`` first, then ``PHILARGYRY_WIF``. Raises when
        neither is set so a missing secret fails loudly instead of silently.
        """
        words = os.environ.get(MNEMONIC_ENV_VAR)
        if words and words.strip():
            return cls.from_mnemonic(words.strip(), network)
        wif = os.environ.get(WIF_ENV_VAR)
        if wif and wif.strip():
            return cls.from_wif(wif.strip(), network)
        raise ValueError(f"No wallet secret found. Set {MNEMONIC_ENV_VAR} or {WIF_ENV_VAR}.")

    def _account_key(self) -> HDKey:
        """Return the external chain account key m/84'/coin'/0'/0."""
        coin = _COIN_TYPE[self.network]
        return self._master.subkey_for_path(f"m/84'/{coin}'/0'/0")

    def key_at(self, index: int) -> HDKey:
        """Return the segwit key at a derivation index."""
        if self._single:
            return self._master
        sub = self._account_key().subkey_for_path(str(index))
        # Re-wrap so the address and signing use the segwit witness type.
        return HDKey(
            sub.wif(is_private=True),
            network=self.network.bitcoinlib_name,
            witness_type="segwit",
        )

    def address_at(self, index: int) -> str:
        """Return the P2WPKH address at a derivation index."""
        return str(self.key_at(index).address())

    def main_address(self) -> str:
        """Return the index zero address, reused across roles in the dev flow."""
        return self.address_at(0)

    def fresh_address(self) -> str:
        """Issue a new P2WPKH address, advancing the issuance index.

        A single key wallet has only one address, so this returns it.
        """
        if self._single:
            return self.main_address()
        addr = self.address_at(self._next_index)
        self._next_index += 1
        return addr

    def key_for_address(self, address: str, *, search: int = 100) -> HDKey | None:
        """Find the key whose P2WPKH address matches, scanning the first keys.

        Args:
            address: The address to match.
            search: How many derivation indices to scan.

        Returns:
            The matching key, or None when no key in range produces the address.
        """
        if self._single:
            return self._master if self.main_address() == address else None
        for index in range(search):
            if self.address_at(index) == address:
                return self.key_at(index)
        return None

    def sign(self, tx: object, *, search: int = 100) -> object:
        """Sign every input of a bitcoinlib transaction in place.

        The key for each input is found by matching the input address. Signing
        must happen after the nLockTime is final, since the nLockTime is part of
        the sighash. The transaction is modified in place and also returned.

        Args:
            tx: A bitcoinlib Transaction with inputs already added.
            search: How many derivation indices to scan per input address.

        Returns:
            The same transaction, now signed.

        Raises:
            ValueError: when no key can be found for an input address.

        Note:
            Each input is signed individually with its own key and explicit input
            index. A single list passed to bitcoinlib does not map positionally
            when many inputs share one address, which is exactly the transfer
            shape, so it would sign the lone funding input with the canvas key.
        """
        for index, txin in enumerate(tx.inputs):  # type: ignore[attr-defined]
            address = str(txin.address)
            key = self.key_for_address(address, search=search)
            if key is None:
                raise ValueError(f"No signing key for input {index} at address {address}")
            tx.sign(keys=key, index_n=index)  # type: ignore[attr-defined]
        return tx
