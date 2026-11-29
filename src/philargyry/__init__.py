# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""philargyry encodes a bilevel image into the satoshi values of P2WPKH outputs.

The public surface is small and typed. The pure parts (encoding, decoding,
nLockTime packing, image transforms, estimation) contain no network or disk IO.
The IO touching parts take a Config and return plain data or a transaction.
"""

__version__ = "1.1.0"

from .broadcast import broadcast, status
from .config import Codec, Config, Network
from .decode import decode_image
from .encode import blob_to_values, value_bounds, values_to_blob
from .errors import (
    CapacityError,
    DustError,
    FeeRateError,
    LockTimeRangeError,
    MainnetGateError,
    NonStandardError,
    PhilargyryError,
    PriceMissingError,
    SizeCeilingError,
)
from .estimate import (
    Estimate,
    estimate,
    max_blob_for_budget,
    remint_ceiling,
    sweep_ceiling,
    transfer_ceiling,
    transfer_class,
)
from .fetch import FetchedTx, fetch_tx, fetch_utxos
from .image import compress, decompress, ingest, to_bilevel_square
from .locktime import pack_locktime, unpack_locktime
from .matrix import Cell, cost_matrix, default_sources
from .models import Utxo
from .render import decode_from_txid, render_to_png
from .transfer import build_transfer, sweep
from .tx import BuiltTx, build_mint
from .validate import ValidationReport, validate
from .wallet import Wallet

__all__ = [
    "__version__",
    # config
    "Config",
    "Network",
    "Codec",
    # pure encode and decode
    "blob_to_values",
    "values_to_blob",
    "value_bounds",
    "decode_image",
    # locktime
    "pack_locktime",
    "unpack_locktime",
    # image
    "ingest",
    "to_bilevel_square",
    "compress",
    "decompress",
    # estimate
    "estimate",
    "Estimate",
    "max_blob_for_budget",
    "transfer_class",
    "transfer_ceiling",
    "sweep_ceiling",
    "remint_ceiling",
    "cost_matrix",
    "default_sources",
    "Cell",
    # io
    "Utxo",
    "Wallet",
    "BuiltTx",
    "build_mint",
    "build_transfer",
    "sweep",
    "validate",
    "ValidationReport",
    "broadcast",
    "status",
    "fetch_tx",
    "fetch_utxos",
    "FetchedTx",
    "decode_from_txid",
    "render_to_png",
    # errors
    "PhilargyryError",
    "DustError",
    "FeeRateError",
    "SizeCeilingError",
    "NonStandardError",
    "LockTimeRangeError",
    "PriceMissingError",
    "MainnetGateError",
    "CapacityError",
]
