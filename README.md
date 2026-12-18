# Network Cutover Restore Closeout Gate

[![Tests](https://github.com/iamsamrz/network-cutover-restore-closeout-gate/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/iamsamrz/network-cutover-restore-closeout-gate/actions/workflows/tests.yml)
[![Latest release](https://img.shields.io/github/v/release/iamsamrz/network-cutover-restore-closeout-gate)](https://github.com/iamsamrz/network-cutover-restore-closeout-gate/releases/latest)
[![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)](#quick-start)

Check whether a cutover restore is ready to close against the latest saved evidence. The CLI reruns the [Restore Stability Gate](https://github.com/iamsamrz/network-cutover-restore-stability-gate) on the supplied history and verifies the latest [Restore Evidence Pack](https://github.com/iamsamrz/network-cutover-restore-evidence-pack) separately. Both the evaluated and latest manifest digests appear in the receipt.

[Read the two-site restore walkthrough](docs/two-site/README.md) for the full approval-to-closeout flow and sample reports.

[Try the live two-site closeout demo](https://www.samzemeer.com/#restore-closeout-demo) to compare healthy evidence with stale Site B optics.

## Quick start

From this checkout with Python 3.9 or later, fetch the two released tools and try the bundled fictional two-site packs:

```bash
tools=$(mktemp -d)
git clone --depth 1 --branch v1.0.0 https://github.com/iamsamrz/network-cutover-restore-evidence-pack.git "$tools/evidence"
git clone --depth 1 --branch v1.0.0 https://github.com/iamsamrz/network-cutover-restore-stability-gate.git "$tools/stability"
python3 closeout.py --verifier "$tools/evidence/evidence_pack.py" --stability "$tools/stability/stability.py" \
  --evaluated-pack examples/recovered --evaluated-pack examples/healthy-middle \
  --evaluated-pack examples/healthy-end --latest examples/healthy-end --output ticket-receipt
cat ticket-receipt/receipt.md
```

| Two-site case | Decision | Exit |
| --- | --- | --- |
| Stable history covers the exact latest pack | READY TO CLOSE | 0 |
| A newer healthy pack is outside the evaluated history | RECHECK STABILITY | 1 |
| Site A routing fails after the stable window | KEEP OPEN, naming Site A | 1 |
| Site B optics goes stale after the stable window | KEEP OPEN, naming Site B | 1 |
| The latest pack belongs to a different restore | INVALID EVIDENCE | 2 |

Pass all packs from the evaluated history in chronological order and supply the latest available pack independently. If a newer healthy pack arrives, include it in the evaluated sequence on the next run. The default stability policy requires three passing snapshots spanning five minutes, with no gap above three minutes. Override it with `--minimum-passing-snapshots`, `--minimum-healthy-seconds`, and `--maximum-gap-seconds`.

Valid decisions write `receipt.md` and `verdict.json` to a new directory. Mixed restores, older latest evidence, and same-timestamp packs with different manifests exit 2 with a JSON diagnostic. Use trusted input packs and pinned verifier and stability scripts. The CLI runs offline once the tools and packs are present. Operators supply the latest pack from their evidence source and close the ticket separately.

Run unit tests with `python3 -m unittest discover -s tests -v`. GitHub Actions rebuilds the example packs and verifies all five outcomes against released dependencies.

CI requires at least 95% combined line and branch coverage for the closeout gate. To check it locally with Python 3.14:

```bash
python -m pip install coverage==7.15.4
python -m coverage run --branch --source=closeout -m unittest discover -s tests -v
python -m coverage json -o coverage.json
python -c 'import json; raise SystemExit(json.load(open("coverage.json"))["totals"]["percent_covered"] < 95)'
```

[Changelog](CHANGELOG.md)
