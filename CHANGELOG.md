# Changelog

## Unreleased

- Real-data analysis on 2,624 tau2-bench trajectories (`bench/tau2_eval.py`)
- Demo GIF; install straight from GitHub

## 0.2.0 (2026-12-17)

- Signed receipts: Ed25519 with the `[sign]` extra, HMAC-SHA256 fallback; new `receipts check`
- Claude Code Stop hook (`receipts hook claude`) that blocks unverified "done", with at most 3 retries
- `receipts install claude | agents-md`
- CI mode `verify --base REF`: contract read from the base branch; GitHub Action (`action.yml`)
- Hidden tests (`init --holdout`) to catch hardcoded answers; their output is withheld from receipts
- `receipts export` for a committed CI contract
- LiarBench-Synthetic v0.1 benchmark (`bench/`)

## 0.1.0 (2026-12-17)

- Core CLI: `init`, `verify`, `approve`, `show`
- Locked contract and baseline, scope rules, protected tests, claim-by-claim matching
