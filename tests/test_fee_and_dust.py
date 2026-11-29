# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs
"""The change dust floor follows the change address type, and fee rates below
the configured minimum are refused.

Each mint is built for real from a small image. The change is steered to an
exact value by first measuring what the mint needs, then funding it with that
amount plus the change wanted.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from philargyry import Config, DustError, FeeRateError, Network, validate
from philargyry.config import DUST_BY_SCRIPT_TYPE, dust_floor
from philargyry.models import Utxo
from philargyry.tx import build_mint, check_change

CANVAS = "tb1qxfq0ghfhe4lm9knxuzsxrwv2ska9xctr29j3st"
FUNDING = "tb1qltfl24yqttmkg8e3t98ssrm8d740lcugj6uyxt"
# One signet address per script type, with the dust floor each must respect.
CHANGE_BY_TYPE = {
    "p2wpkh": ("tb1qcu70080fvd3zf0v85ww9gxsgcdslfapvushfws", 294),
    "p2tr": ("tb1pqqqqp399et2xygdj5xreqhjjvcmzhxw4aywxecjdzew6hylgvsesf3hn0c", 330),
    "p2wsh": ("tb1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3q0sl5k7", 330),
    "p2sh": ("2MzQwSSnBHWHqSAqtTVQ6v47XtaisrJa1Vc", 540),
    "p2pkh": ("mipcBbFg9gMiCh81Kj8tqqdgoZub1ZJRfn", 546),
}
CFG = Config(network=Network.SIGNET, fee_rate=1.0)


@pytest.fixture(scope="module")
def image(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("img") / "ring.png"
    img = Image.new("1", (32, 32), 1)
    ImageDraw.Draw(img).ellipse((4, 4, 27, 27), outline=0, width=3)
    img.save(path)
    return path


def _mint(image: Path, funding: int, change: str, cfg: Config = CFG):  # type: ignore[no-untyped-def]
    return build_mint(
        str(image),
        canvas_address=CANVAS,
        change_address=change,
        funding_utxos=[Utxo("ab" * 32, 0, funding, FUNDING)],
        cfg=cfg,
    )


def _needed(image: Path) -> int:
    """Locked capital plus fee, the funding that leaves exactly zero change."""
    big = 10_000_000
    return big - _mint(image, big, CHANGE_BY_TYPE["p2wpkh"][0]).change_sats


@pytest.mark.parametrize("script_type", sorted(CHANGE_BY_TYPE))
def test_dust_floor_follows_the_address_type(script_type: str) -> None:
    address, floor = CHANGE_BY_TYPE[script_type]
    assert dust_floor(address) == floor == DUST_BY_SCRIPT_TYPE[script_type]


@pytest.mark.parametrize("script_type", sorted(CHANGE_BY_TYPE))
def test_change_just_below_its_floor_refuses_to_build(image: Path, script_type: str) -> None:
    address, floor = CHANGE_BY_TYPE[script_type]
    with pytest.raises(DustError, match=f"{floor} sat dust floor"):
        _mint(image, _needed(image) + floor - 1, address)


@pytest.mark.parametrize("script_type", sorted(CHANGE_BY_TYPE))
def test_change_at_its_floor_builds(image: Path, script_type: str) -> None:
    address, floor = CHANGE_BY_TYPE[script_type]
    built = _mint(image, _needed(image) + floor, address)
    assert built.change_sats == floor
    last = list(built.tx.outputs)[-1]
    assert (int(last.value), last.address) == (floor, address)


def test_exact_funding_leaves_no_change_output(image: Path) -> None:
    built = _mint(image, _needed(image), CHANGE_BY_TYPE["p2tr"][0])
    assert built.change_sats == 0
    assert all(o.address == CANVAS for o in built.tx.outputs)


def test_check_change_spans_one_below_to_the_floor() -> None:
    for address, floor in CHANGE_BY_TYPE.values():
        check_change(0, address)
        check_change(floor, address)
        for low in (1, floor - 1):
            with pytest.raises(DustError):
                check_change(low, address)


def test_fee_rate_below_the_minimum_refuses_to_build(image: Path) -> None:
    with pytest.raises(FeeRateError, match="below the minimum of 1 sat/vB"):
        _mint(image, 10_000_000, CHANGE_BY_TYPE["p2wpkh"][0], Config(network=Network.SIGNET, fee_rate=0.5))


def test_fee_rate_at_the_minimum_builds_and_validates(image: Path) -> None:
    built = _mint(image, 10_000_000, CHANGE_BY_TYPE["p2wpkh"][0])
    report = validate(built, cfg=CFG)
    assert report.fee_rate_ok
    assert report.fee_rate >= 1.0
    report.raise_for_status()


def test_minimum_fee_rate_is_configurable(image: Path) -> None:
    cheap = Config(network=Network.SIGNET, fee_rate=0.5, min_fee_rate=0.1)
    built = _mint(image, 10_000_000, CHANGE_BY_TYPE["p2wpkh"][0], cheap)
    assert validate(built, cfg=cheap).fee_rate_ok


def test_validator_flags_an_underpaying_transaction(image: Path) -> None:
    built = _mint(image, 10_000_000, CHANGE_BY_TYPE["p2wpkh"][0])
    starved = dataclasses.replace(built, fee_sats=built.fee_sats // 4)
    report = validate(starved, cfg=CFG)
    assert not report.fee_rate_ok
    with pytest.raises(FeeRateError):
        report.raise_for_status()
