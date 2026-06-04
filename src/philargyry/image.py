# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Image ingest, bilevel squaring, and the compression codec. Pure, no network.

The pipeline turns any input image into a one bit square raster, compresses it
to a byte blob, and reverses that exactly. The default codec is CCITT Group 4,
written through a one bit TIFF by Pillow, from which the raw compressed strip is
extracted so the TIFF container overhead is not paid for in locked capital. The
square side is returned alongside the blob because the side cannot be recovered
from the compressed byte count and must be carried in the nLockTime.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

from PIL import Image, TiffImagePlugin
from PIL.TiffImagePlugin import TiffImageFile

from .config import Codec
from .errors import CapacityError, PhilargyryError

# A binary image. Pillow has no static type, so we alias for readability.
PILImage = Image.Image

_THRESHOLD = 128  # grayscale cut, values below are black in the bilevel raster


def ingest(source: str | Path | PILImage) -> PILImage:
    """Load an image from a path or accept an already open image.

    Common raster formats such as png and jpg load directly. SVG is vector and
    needs an external rasteriser, which is not a dependency of this library, so
    an SVG path raises a clear error rather than guessing a size.

    Args:
        source: A filesystem path, or an already open Pillow image.

    Returns:
        An open Pillow image in its original mode.

    Raises:
        PhilargyryError: when the source is an SVG or cannot be opened.
    """
    if isinstance(source, Image.Image):
        return source
    path = Path(source)
    if path.suffix.lower() == ".svg":
        raise PhilargyryError("SVG input needs an external rasteriser. Convert to PNG first.")
    try:
        return Image.open(path)
    except Exception as exc:  # noqa: BLE001 - surface any decode failure uniformly
        raise PhilargyryError(f"Could not open image {path}: {exc}") from exc


def to_bilevel_square(img: PILImage, side: int | None = None) -> PILImage:
    """Convert an image to a one bit square raster.

    The image is flattened to grayscale, padded with white to a square if it is
    not already square, optionally resized to ``side`` by ``side``, and then
    thresholded to one bit with no dithering so that line art stays crisp and
    cheap. Dithering would scatter transitions and inflate the compressed size.

    Args:
        img: The source image in any mode.
        side: Target square side in pixels. When None the side is the larger of
            the input width and height.

    Returns:
        A Pillow image in mode '1', square, with crisp black on white.
    """
    gray = img.convert("L")
    width, height = gray.size
    target = max(width, height)
    if width != height:
        square = Image.new("L", (target, target), color=255)
        square.paste(gray, ((target - width) // 2, (target - height) // 2))
        gray = square
    if side is not None and side != gray.width:
        gray = gray.resize((side, side), Image.Resampling.LANCZOS)
    return gray.point(lambda v: 255 if v >= _THRESHOLD else 0).convert(
        "1", dither=Image.Dither.NONE
    )


def _save_single_strip_g4(img1: PILImage) -> bytes:
    """Save a one bit image as a single strip CCITT Group 4 TIFF in memory."""
    saved = TiffImagePlugin.STRIP_SIZE
    try:
        # Force one strip so the whole bitmap is one contiguous G4 bitstream.
        TiffImagePlugin.STRIP_SIZE = 1 << 30
        buf = io.BytesIO()
        img1.save(buf, format="TIFF", compression="group4")
        return buf.getvalue()
    finally:
        TiffImagePlugin.STRIP_SIZE = saved


def _compress_g4(img1: PILImage) -> bytes:
    """Return the raw CCITT Group 4 strip bytes, container stripped."""
    data = _save_single_strip_g4(img1)
    opened = Image.open(io.BytesIO(data))
    assert isinstance(opened, TiffImageFile)
    tags = dict(opened.tag_v2)
    offsets, counts = tags[273], tags[279]
    if len(offsets) != 1:
        raise CapacityError("Image too large for a single Group 4 strip, reduce the side.")
    return data[offsets[0] : offsets[0] + counts[0]]


def _decompress_g4(blob: bytes, side: int) -> PILImage:
    """Rebuild a one bit image from the raw Group 4 strip and the square side.

    A blank template of the same side is written by Pillow so the tag set is
    exactly what Pillow expects, then its single strip is redirected to the real
    strip bytes appended at the end and the byte count is patched. This reuses
    Pillow's own known good TIFF structure rather than hand crafting tags.
    """
    template = bytearray(_save_single_strip_g4(Image.new("1", (side, side), 1)))
    order = "<" if template[:2] == b"II" else ">"
    ifd_offset = struct.unpack_from(order + "I", template, 4)[0]
    entry_count = struct.unpack_from(order + "H", template, ifd_offset)[0]
    new_strip_offset = len(template)
    for i in range(entry_count):
        base = ifd_offset + 2 + i * 12
        tag, field_type, _ = struct.unpack_from(order + "HHI", template, base)
        value_field = base + 8
        fmt = "H" if field_type == 3 else "I"
        if tag == 273:  # StripOffsets, point at the appended real strip
            struct.pack_into(order + fmt, template, value_field, new_strip_offset)
        elif tag == 279:  # StripByteCounts, set to the real strip length
            struct.pack_into(order + fmt, template, value_field, len(blob))
    template += blob
    return Image.open(io.BytesIO(bytes(template))).convert("1")


def compress(img: PILImage, codec: Codec) -> tuple[bytes, int]:
    """Compress a bilevel image to a blob and report the square side.

    Args:
        img: A square image, ideally already mode '1' from to_bilevel_square.
        codec: The codec to use. G4 is implemented. JBIG2 needs jbig2enc.

    Returns:
        A tuple of (blob bytes, side in pixels).

    Raises:
        CapacityError: when the image is not square.
        PhilargyryError: when JBIG2 is requested but jbig2enc is not available.
    """
    img1 = img.convert("1")
    if img1.width != img1.height:
        raise CapacityError(f"Image must be square, got {img1.width} by {img1.height}.")
    side = img1.width
    if codec is Codec.G4:
        return _compress_g4(img1), side
    raise PhilargyryError(
        "JBIG2 needs the external jbig2enc encoder, which is not installed. Use Codec.G4."
    )


def decompress(blob: bytes, side: int, codec: Codec) -> PILImage:
    """Decompress a blob back into a one bit square image.

    Args:
        blob: The compressed strip bytes.
        side: The square side in pixels, recovered from the nLockTime.
        codec: The codec the blob was written with.

    Returns:
        A Pillow image in mode '1', side by side.

    Raises:
        PhilargyryError: when JBIG2 is requested but jbig2dec is not available.
    """
    if codec is Codec.G4:
        return _decompress_g4(blob, side)
    raise PhilargyryError("JBIG2 needs the external jbig2dec decoder, which is not installed.")
