# Changelog

## v1.1, 2026-12-08

### Fixed

- Change dust follows the change address type. The floor is 294 sat for P2WPKH, 330 for Taproot and P2WSH, 540 for P2SH and 546 for P2PKH. Before, every change output was held to the P2WPKH floor of 294, so a Taproot or P2SH change address could get change that no node would relay. Change between zero and its floor is now refused with DustError, not handed to the miner, so the caller can choose funding that leaves real change. The same floor applies to transfer change and to the sweep output.
- A minimum fee rate is enforced. Config.min_fee_rate defaults to 1.0 sat/vB. Building a mint, transfer or sweep below it raises FeeRateError, and validate reports the fee rate the transaction pays and fails it below the minimum. Lower it in Config only for a network known to relay cheaper transactions.

### Added

- testnet4 as a network.
- Tests for both fixes, run with uv run pytest.

### Security

- Vulnerable dependency versions patched.
