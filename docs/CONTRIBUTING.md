# Contributing to Clipsurge

Copyright (c) 2026 unlimitedera. All Rights Reserved.

Thanks for wanting to help. Bug reports and ideas are welcome as GitHub issues at any time.

## Permission to send changes

Clipsurge's [LICENSE](../LICENSE) does not normally allow modifying the code. As an exception, you may modify Clipsurge **only to prepare pull requests to this repository** (https://github.com/unlimitedera/Clipsurge). This does not allow publishing or distributing a modified version anywhere else.

By opening a pull request, you agree that:

1. The contribution is your own work, or you have the right to submit it.
2. You give unlimitedera all rights to it, including copyright, so it can be used, changed, relicensed or removed in Clipsurge without asking you again.
3. Clipsurge stays under its current license, and the contribution is covered by it.

If you cannot agree to this, please open an issue instead and describe the change.

## How to send a change

1. Open or pick an issue first, and say you are working on it, so work is not done twice.
2. Fork the repository and make one pull request per issue. Keep it small and focused.
3. Start every new source file with: `Copyright (c) 2026 unlimitedera. All Rights Reserved.`
4. Run the tests before sending: `python -m pytest tests -q` and `python tests/smoke_render.py`.
5. The automatic checks run on Windows, macOS and Linux. A pull request is only merged when they pass and it has been reviewed.

Merging is always the maintainer's decision.
