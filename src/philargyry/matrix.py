# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""Cost matrix for the value-ladder explainer. Pure given a price, no IO.

Builds a grid of tiles that lock the same capital per row but differ in
resolution and compressibility across the columns, so the levers read at a
glance. Each cell is tuned by searching the square side until the exact locked
capital, the deterministic sum of offset plus each byte, lands within a tolerance
of the row target. Tuning matches locked satoshis, not byte count, so a row is
genuinely equal cost.

Compressibility is a property of the bitmap, not of artistic merit. The chain
prices compressibility, so a minimal field is cheap and a dense tangle is dear
regardless of which is the better picture.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from .config import Config
from .encode import blob_to_values
from .estimate import SATS_PER_BTC, remint_ceiling, transfer_class
from .image import PILImage, compress, to_bilevel_square

# Default column source designs, ordered by rising transition density. The names
# are neutral compressibility classes, not quality judgements.
_DESIGN_SIDE = 768
TOLERANCE = 0.02  # how close the tuned locked capital must be to the row target


def _minimal() -> PILImage:
    """A single filled block, very few transitions."""
    img = Image.new("L", (_DESIGN_SIDE, _DESIGN_SIDE), 255)
    m = _DESIGN_SIDE // 5
    ImageDraw.Draw(img).rectangle([m, m, _DESIGN_SIDE - m, _DESIGN_SIDE - m], fill=0)
    return img


def _line() -> PILImage:
    """A frame and two diagonals, a handful of transitions per row."""
    img = Image.new("L", (_DESIGN_SIDE, _DESIGN_SIDE), 255)
    d = ImageDraw.Draw(img)
    m = _DESIGN_SIDE // 8
    d.rectangle([m, m, _DESIGN_SIDE - m, _DESIGN_SIDE - m], outline=0, width=3)
    d.line([m, m, _DESIGN_SIDE - m, _DESIGN_SIDE - m], fill=0, width=3)
    d.line([_DESIGN_SIDE - m, m, m, _DESIGN_SIDE - m], fill=0, width=3)
    return img


def _detailed() -> PILImage:
    """A grid of blocks, moderate transition density."""
    img = Image.new("L", (_DESIGN_SIDE, _DESIGN_SIDE), 255)
    d = ImageDraw.Draw(img)
    step = _DESIGN_SIDE // 12
    for y in range(0, _DESIGN_SIDE, step * 2):
        for x in range(0, _DESIGN_SIDE, step * 2):
            d.rectangle([x, y, x + step, y + step], fill=0)
    return img


def _dense() -> PILImage:
    """A fine checker, high transition density."""
    img = Image.new("L", (_DESIGN_SIDE, _DESIGN_SIDE), 255)
    px = img.load()
    cell = 6
    assert px is not None
    for y in range(_DESIGN_SIDE):
        for x in range(_DESIGN_SIDE):
            if ((x // cell) + (y // cell)) % 2 == 0:
                px[x, y] = 0
    return img


def default_sources() -> dict[str, PILImage]:
    """The four neutral column sources, minimal to dense."""
    return {
        "minimal": _minimal(),
        "line": _line(),
        "detailed": _detailed(),
        "dense": _dense(),
    }


@dataclass
class Cell:
    """One tuned tile. Satoshi fields are integers, dollars at the stated price."""

    column: str
    budget_usd: float
    side: int
    output_count: int
    locked_sats: int
    locked_usd: float
    blob_bytes: int
    capped: bool
    mint_ok: bool
    transfer_class: str
    image: PILImage = field(repr=False)


def _measure(img: PILImage, side: int, cfg: Config) -> tuple[int, int, int, PILImage]:
    """Return (output_count, locked_sats, blob_bytes, tuned image) at a side."""
    square = to_bilevel_square(img, side)
    blob, _ = compress(square, cfg.codec)
    values = blob_to_values(blob, offset=cfg.offset, chunk_size=cfg.chunk_size)
    return len(values), sum(values), len(blob), square


def _tune(
    img: PILImage, target_sats: int, cfg: Config, *, min_side: int = 16, max_side: int = 1024
) -> tuple[int, int, int, int, PILImage, bool]:
    """Search the side so locked satoshis approach the target.

    Returns (side, output_count, locked_sats, blob_bytes, image, capped). Capped
    is true when the target cannot be met within tolerance, either because the
    relay-ceiling cap on outputs is hit before the target, or the smallest side
    already locks more than the target.
    """
    cap = remint_ceiling()  # never tune past a single mint
    feasible: list[tuple[int, int, int, int, PILImage]] = []
    for s in range(min_side, max_side + 1, 8):
        n, locked, nbytes, sq = _measure(img, s, cfg)
        if n > cap:
            break  # larger sides only add outputs, stop at the cap
        feasible.append((s, n, locked, nbytes, sq))
    if not feasible:
        n, locked, nbytes, sq = _measure(img, min_side, cfg)
        return min_side, n, locked, nbytes, sq, True

    def dist(item: tuple[int, int, int, int, PILImage]) -> int:
        return abs(item[2] - target_sats)

    best = min(feasible, key=dist)
    s0 = best[0]
    for s in range(max(min_side, s0 - 8), min(max_side, s0 + 8) + 1):
        n, locked, nbytes, sq = _measure(img, s, cfg)
        if n > cap:
            continue
        cand = (s, n, locked, nbytes, sq)
        if dist(cand) < dist(best):
            best = cand
    side, n, locked, nbytes, sq = best
    capped = abs(locked - target_sats) > TOLERANCE * target_sats
    return side, n, locked, nbytes, sq, capped


def cost_matrix(
    sources: dict[str, PILImage],
    budgets_usd: list[float],
    price: float,
    cfg: Config,
) -> list[list[Cell]]:
    """Build a grid, rows are dollar targets, columns are the source designs.

    Args:
        sources: Ordered column label to source image.
        budgets_usd: Row locked-capital targets in dollars.
        price: Dollars per whole bitcoin, used to convert targets and report.
        cfg: The configuration, supplies offset, chunk size, and codec.

    Returns:
        A list of rows, each a list of Cell, one per source column.
    """
    rows: list[list[Cell]] = []
    for budget in budgets_usd:
        target_sats = int(budget / price * SATS_PER_BTC)
        row: list[Cell] = []
        for label, img in sources.items():
            side, n, locked, nbytes, sq, capped = _tune(img, target_sats, cfg)
            row.append(
                Cell(
                    column=label,
                    budget_usd=budget,
                    side=side,
                    output_count=n,
                    locked_sats=locked,
                    locked_usd=locked / SATS_PER_BTC * price,
                    blob_bytes=nbytes,
                    capped=capped,
                    mint_ok=n <= remint_ceiling(),
                    transfer_class=transfer_class(n),
                    image=sq,
                )
            )
        rows.append(row)
    return rows
