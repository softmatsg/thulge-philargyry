# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Turn a byte blob into output values and back. Pure, no IO.

Each output carries ``chunk_size`` bytes encoded as a big endian integer added
to ``offset``. With the default ``chunk_size`` of 1 every output holds one byte
as ``offset + byte`` satoshis, which keeps each value at or above the dust floor
while staying near the capital optimal point. The number of data outputs equals
the number of chunks, so the blob length is recovered from the output count and
no separate length field is needed.

All values and the offset are in satoshis.
"""

from __future__ import annotations


def _max_chunk_int(chunk_size: int) -> int:
    """Largest integer that fits in ``chunk_size`` big endian bytes."""
    return (1 << (8 * chunk_size)) - 1


def value_bounds(offset: int, chunk_size: int) -> tuple[int, int]:
    """Return the inclusive satoshi range a data output value can take.

    A data output is ``offset + chunk`` where chunk is ``chunk_size`` bytes, so
    the value lies in ``[offset, offset + 256**chunk_size - 1]``. Values outside
    this range cannot be data and are rejected by the decoder range guard.
    """
    return offset, offset + _max_chunk_int(chunk_size)


def blob_to_values(blob: bytes, *, offset: int, chunk_size: int) -> list[int]:
    """Encode a blob into a list of output values in satoshis.

    Args:
        blob: The bytes to encode.
        offset: Satoshis added to every chunk integer, the dust safe floor.
        chunk_size: Bytes packed into each output, 1 or more.

    Returns:
        One satoshi value per chunk, in order. A final partial chunk is right
        padded with zero bytes, so the result has ``ceil(len(blob)/chunk_size)``
        entries. With ``chunk_size`` of 1 the encoding is exactly reversible for
        any blob.

    Raises:
        ValueError: when offset is negative or chunk_size is below 1.
    """
    if offset < 0:
        raise ValueError(f"offset must be 0 or more, got {offset}")
    if chunk_size < 1:
        raise ValueError(f"chunk_size must be 1 or more, got {chunk_size}")

    values: list[int] = []
    for start in range(0, len(blob), chunk_size):
        chunk = blob[start : start + chunk_size]
        if len(chunk) < chunk_size:
            chunk = chunk + b"\x00" * (chunk_size - len(chunk))
        values.append(offset + int.from_bytes(chunk, "big"))
    return values


def values_to_blob(values: list[int], *, offset: int, chunk_size: int) -> bytes:
    """Decode a list of output values back into a blob.

    Args:
        values: Satoshi values in output order.
        offset: The same offset used to encode.
        chunk_size: The same chunk size used to encode.

    Returns:
        The concatenated bytes, ``len(values) * chunk_size`` long. For a blob
        whose length is a multiple of ``chunk_size`` this is the exact inverse of
        :func:`blob_to_values`. For ``chunk_size`` of 1 it is the exact inverse
        for any blob.

    Raises:
        ValueError: when offset or chunk_size are invalid, or a value is below
            the offset, or a chunk integer does not fit ``chunk_size`` bytes.
    """
    if offset < 0:
        raise ValueError(f"offset must be 0 or more, got {offset}")
    if chunk_size < 1:
        raise ValueError(f"chunk_size must be 1 or more, got {chunk_size}")

    ceiling = _max_chunk_int(chunk_size)
    out = bytearray()
    for value in values:
        n = value - offset
        if n < 0:
            raise ValueError(f"value {value} is below offset {offset}")
        if n > ceiling:
            raise ValueError(f"value {value} minus offset does not fit {chunk_size} bytes")
        out.extend(n.to_bytes(chunk_size, "big"))
    return bytes(out)
