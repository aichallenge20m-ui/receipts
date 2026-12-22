# Contributing to Receipts

Thanks for helping. Receipts is small on purpose: zero required dependencies, deterministic checks, no AI judge.

## Most useful contributions

1. **Real false "done"s.** An agent said it finished and it hadn't? Open an issue with the *Missed or wrong verdict* template. Redact anything private.
2. **False alarms.** Receipts blocked honest work? Same template.
3. **Bug reports and fixes**, especially for Windows, macOS and other test runners.

## Development

```bash
git clone https://github.com/aichallenge20m-ui/receipts && cd receipts
pip install -e ".[dev,sign]"
python3 -m pytest -q
```

- Keep the core free of required dependencies.
- Add a test for every behaviour change (`tests/`).
- Don't change benchmark numbers in docs by hand: re-run the script in `bench/` and commit its results file.
- Claims in docs must be backed by a test, a benchmark or a citation.

## Pull requests

One topic per PR, with a short description of what changed and how you tested it. By contributing you agree your work is released under the MIT license.

## Conduct

Be kind, assume good faith, and keep discussion about the work. Harassment isn't tolerated; maintainers may remove comments or block accounts that break this.
