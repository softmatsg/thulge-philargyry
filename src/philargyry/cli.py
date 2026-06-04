# Copyright (c) 2026 Nikodem Tomczak, Thulge Labs. All rights reserved.
"""A thin command line over the library.

The commands are estimate, mint, decode, transfer, and sweep. Every command
takes a network flag that defaults to signet, the relevant address flags, an
optional price flag, and an optional fee rate flag. Mainnet is refused unless an
explicit confirm flag is present. The CLI does no logic of its own, it parses
arguments into a Config and calls the library. Keys come from the environment
through the wallet, never from the command line.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence

from .broadcast import broadcast
from .config import Codec, Config, Network
from .estimate import estimate
from .fetch import fetch_utxos
from .render import decode_from_txid
from .transfer import build_transfer, sweep
from .tx import BuiltTx, build_mint
from .validate import validate
from .wallet import Wallet


def _add_common(parser: argparse.ArgumentParser) -> None:
    """Add the flags shared by every command."""
    parser.add_argument(
        "--network",
        choices=[n.value for n in Network],
        default=Network.SIGNET.value,
        help="target network, defaults to signet",
    )
    parser.add_argument("--price", type=float, default=None, help="dollars per bitcoin")
    parser.add_argument("--fee-rate", type=float, default=2.0, help="satoshis per vByte")
    parser.add_argument("--offset", type=int, default=294, help="dust safe offset in sat")
    parser.add_argument("--chunk-size", type=int, default=1, help="bytes per output")
    parser.add_argument(
        "--codec", choices=[c.name for c in Codec], default=Codec.G4.name, help="codec"
    )
    parser.add_argument("--confirm", action="store_true", help="confirm a mainnet broadcast")
    parser.add_argument("--allow-mainnet", action="store_true", help="open the mainnet gate")


def _config_from_args(args: argparse.Namespace) -> Config:
    """Build an immutable Config from parsed arguments."""
    return Config(
        network=Network(args.network),
        offset=args.offset,
        chunk_size=args.chunk_size,
        codec=Codec[args.codec],
        fee_rate=args.fee_rate,
        btc_usd=args.price,
        allow_mainnet=args.allow_mainnet,
    )


def _send(built: BuiltTx, cfg: Config, confirm: bool) -> str:
    """Validate, sign with the env wallet, and broadcast a built transaction."""
    validate(built, cfg=cfg).raise_for_status()
    wallet = Wallet.from_env(cfg.network)
    wallet.sign(built.tx)
    return broadcast(built, cfg=cfg, confirm=confirm)


def _cmd_estimate(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    print(estimate(args.image, cfg=cfg).report())
    return 0


def _cmd_mint(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    funding = fetch_utxos(args.funding, cfg=cfg)
    built = build_mint(
        args.image,
        canvas_address=args.canvas,
        change_address=args.change,
        funding_utxos=funding,
        cfg=cfg,
    )
    print(validate(built, cfg=cfg).report())
    print("txid", _send(built, cfg, args.confirm))
    return 0


def _cmd_decode(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    img = decode_from_txid(args.txid, canvas_address=args.canvas, cfg=cfg)
    img.save(args.out)
    print("wrote", args.out)
    return 0


def _cmd_transfer(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    funding = fetch_utxos(args.funding, cfg=cfg)
    built = build_transfer(
        args.source_txid,
        source_canvas_address=args.source_canvas,
        recipient_canvas_address=args.recipient_canvas,
        change_address=args.change,
        funding_utxos=funding,
        cfg=cfg,
    )
    print(validate(built, cfg=cfg).report())
    print("txid", _send(built, cfg, args.confirm))
    return 0


def _cmd_sweep(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    funding = fetch_utxos(args.funding, cfg=cfg) if args.funding else []
    built = sweep(
        args.source_txid,
        source_canvas_address=args.source_canvas,
        destination_address=args.destination,
        funding_utxos=funding,
        cfg=cfg,
    )
    print(validate(built, cfg=cfg).report())
    print("txid", _send(built, cfg, args.confirm))
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for every command."""
    parser = argparse.ArgumentParser(prog="philargyry", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_est = sub.add_parser("estimate", help="estimate cost and capacity")
    p_est.add_argument("image", help="path to the source image")
    _add_common(p_est)
    p_est.set_defaults(func=_cmd_estimate)

    p_mint = sub.add_parser("mint", help="build, validate, sign, and broadcast a mint")
    p_mint.add_argument("image", help="path to the source image")
    p_mint.add_argument("--canvas", required=True, help="canvas address for data outputs")
    p_mint.add_argument("--change", required=True, help="change address, must differ")
    p_mint.add_argument("--funding", required=True, help="address to fund from")
    _add_common(p_mint)
    p_mint.set_defaults(func=_cmd_mint)

    p_dec = sub.add_parser("decode", help="reconstruct an image from a txid")
    p_dec.add_argument("txid", help="the transaction id")
    p_dec.add_argument("--canvas", required=True, help="canvas address")
    p_dec.add_argument("--out", required=True, help="output PNG path")
    _add_common(p_dec)
    p_dec.set_defaults(func=_cmd_decode)

    p_tr = sub.add_parser("transfer", help="transfer ownership to a new canvas address")
    p_tr.add_argument("source_txid", help="the source transaction id")
    p_tr.add_argument("--source-canvas", required=True, help="source canvas address")
    p_tr.add_argument("--recipient-canvas", required=True, help="new owner canvas address")
    p_tr.add_argument("--change", required=True, help="change address, must differ")
    p_tr.add_argument("--funding", required=True, help="address to fund the fee from")
    _add_common(p_tr)
    p_tr.set_defaults(func=_cmd_transfer)

    p_sw = sub.add_parser("sweep", help="reclaim the locked capital to one address")
    p_sw.add_argument("source_txid", help="the source transaction id")
    p_sw.add_argument("--source-canvas", required=True, help="source canvas address")
    p_sw.add_argument("--destination", required=True, help="where to send the reclaimed capital")
    p_sw.add_argument("--funding", default=None, help="optional address to add inputs from")
    _add_common(p_sw)
    p_sw.set_defaults(func=_cmd_sweep)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point. Parse arguments and dispatch to the chosen command."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)
    func = args.func
    return int(func(args))


if __name__ == "__main__":
    sys.exit(main())
