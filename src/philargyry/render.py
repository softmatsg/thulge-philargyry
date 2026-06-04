# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Reconstruct an image from a transaction id end to end. Network aware IO.

The decoder works from the chain alone. It needs only a transaction id, a
network, and the canvas address. It fetches the transaction, reads the nLockTime
to recover the magic, codec id, and side, confirms the magic before trusting the
rest, collects the outputs paid to the canvas address in vout order, computes
each byte as the value minus the offset, and decompresses at the recovered side.
"""

from __future__ import annotations

from pathlib import Path

from .config import Codec, Config
from .decode import decode_image
from .encode import value_bounds
from .errors import PhilargyryError
from .fetch import fetch_tx
from .image import PILImage
from .locktime import unpack_locktime


def decode_from_txid(txid: str, *, canvas_address: str, cfg: Config) -> PILImage:
    """Reconstruct the image from a transaction id and a canvas address.

    Args:
        txid: The transaction holding the artwork.
        canvas_address: The address the data outputs pay to.
        cfg: The configuration selecting the network and backend.

    Returns:
        The reconstructed Pillow image in mode '1'.

    Raises:
        PhilargyryError: when the nLockTime magic does not match, so the
            transaction is not a philargyry piece for this configuration.
    """
    fetched = fetch_tx(txid, cfg=cfg)
    magic, codec_id, side = unpack_locktime(fetched.locktime)
    if magic != cfg.magic:
        raise PhilargyryError(
            f"nLockTime magic 0x{magic:02X} does not match the configured "
            f"0x{cfg.magic:02X}, this is not a philargyry transaction."
        )
    # Range guard. After the magic filter, keep only canvas outputs whose value
    # is a possible data value, so a stray out of range payment to the canvas is
    # rejected as non-data rather than read as a byte.
    low, high = value_bounds(cfg.offset, cfg.chunk_size)
    values = [o.value for o in fetched.outputs_to(canvas_address) if low <= o.value <= high]
    if not values:
        raise PhilargyryError(f"No outputs paid to the canvas address {canvas_address} in {txid}.")
    return decode_image(
        values,
        offset=cfg.offset,
        chunk_size=cfg.chunk_size,
        side=side,
        codec=Codec(codec_id),
    )


def render_to_png(txid: str, destination: str | Path, *, canvas_address: str, cfg: Config) -> Path:
    """Decode a transaction id and write the image to a PNG file.

    Args:
        txid: The transaction holding the artwork.
        destination: Where to write the PNG.
        canvas_address: The address the data outputs pay to.
        cfg: The configuration.

    Returns:
        The path written.
    """
    img = decode_from_txid(txid, canvas_address=canvas_address, cfg=cfg)
    path = Path(destination)
    img.save(path)
    return path
