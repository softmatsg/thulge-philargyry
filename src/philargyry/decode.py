# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Turn output values back into a blob and then an image. Pure, no IO.

This is the inverse of the encode and image compress steps. It takes the satoshi
values collected from the canvas outputs in vout order, subtracts the offset to
recover the blob, and decompresses at the recovered square side. No network or
disk access happens here. The fetch and render modules supply the values.
"""

from __future__ import annotations

from .config import Codec
from .encode import values_to_blob
from .image import PILImage, decompress


def decode_image(
    values: list[int],
    *,
    offset: int,
    chunk_size: int,
    side: int,
    codec: Codec,
) -> PILImage:
    """Decode canvas output values into the original one bit image.

    Args:
        values: Satoshi values of the canvas outputs in vout order.
        offset: The offset used at encode time, in satoshis.
        chunk_size: The chunk size used at encode time, in bytes.
        side: The square side in pixels, recovered from the nLockTime.
        codec: The codec recorded in the nLockTime.

    Returns:
        A Pillow image in mode '1', side by side.
    """
    blob = values_to_blob(values, offset=offset, chunk_size=chunk_size)
    return decompress(blob, side, codec)
