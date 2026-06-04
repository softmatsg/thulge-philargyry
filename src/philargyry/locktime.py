# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Pack and unpack the nLockTime field. Pure, no IO.

The 32 bit nLockTime carries three values laid out from the most significant
byte down::

    [ magic : 8 bits ][ codec id : 8 bits ][ side : 16 bits ]

With the default magic 0x50 the field is always at least 0x50000000, which is
1342177280. That is above the 500000000 boundary, so Bitcoin reads it as a Unix
timestamp in the past rather than a block height. The transaction is therefore
final the moment it is built, for any codec id or side.
"""

from __future__ import annotations

from .errors import LockTimeRangeError

_BYTE_MAX = 0xFF
_SIDE_MAX = 0xFFFF
_UINT32_MAX = 0xFFFFFFFF


def pack_locktime(codec_id: int, side: int, *, magic: int = 0x50) -> int:
    """Pack a codec id and image side into a 32 bit nLockTime integer.

    Args:
        codec_id: Codec identifier, 0 to 255. See Codec for the meaning.
        side: Square image side in pixels, 0 to 65535.
        magic: Protocol marker byte, 0 to 255, default 0x50 for 'P'.

    Returns:
        The nLockTime as an integer in the range 0 to 4294967295.

    Raises:
        LockTimeRangeError: when any field is outside its allowed range.
    """
    if not 0 <= magic <= _BYTE_MAX:
        raise LockTimeRangeError(f"magic must be 0 to {_BYTE_MAX}, got {magic}")
    if not 0 <= codec_id <= _BYTE_MAX:
        raise LockTimeRangeError(f"codec_id must be 0 to {_BYTE_MAX}, got {codec_id}")
    if not 0 <= side <= _SIDE_MAX:
        raise LockTimeRangeError(f"side must be 0 to {_SIDE_MAX}, got {side}")
    return (magic << 24) | (codec_id << 16) | side


def unpack_locktime(nlocktime: int) -> tuple[int, int, int]:
    """Unpack a 32 bit nLockTime integer into its fields.

    Args:
        nlocktime: The nLockTime integer, 0 to 4294967295.

    Returns:
        A tuple of (magic, codec_id, side).

    Raises:
        LockTimeRangeError: when nlocktime is outside the 32 bit range.
    """
    if not 0 <= nlocktime <= _UINT32_MAX:
        raise LockTimeRangeError(f"nlocktime must be 0 to {_UINT32_MAX}, got {nlocktime}")
    magic = (nlocktime >> 24) & _BYTE_MAX
    codec_id = (nlocktime >> 16) & _BYTE_MAX
    side = nlocktime & _SIDE_MAX
    return magic, codec_id, side
