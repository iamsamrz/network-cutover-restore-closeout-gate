"""Replay closeout decisions with real packs from the released cutover tools."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

EXAMPLES = Path(__file__).resolve().parent
GATE = EXAMPLES.parent / "closeout.py"


def run(script, *args, code=0):
    result = subprocess.run([sys.executable, str(script), *map(str, args)],
                            capture_output=True, text=True, check=False)
    if result.returncode != code:
        raise RuntimeError(f"{script.name}: expected {code}, got {result.returncode}\n"
                           f"{result.stdout}\n{result.stderr}")
    return result.stdout


def replay(args):
    root = args.output
    root.mkdir()
    history = root / "history"
    run(args.stability.parent / "examples" / "two_site.py",
        "--verifier", args.verifier, "--tracker", args.tracker, "--reconciler", args.reconciler,
        "--analyzer", args.analyzer, "--evaluator", args.evaluator, "--output", history)
    recovered = args.tracker.parent / "examples" / "recovered"
    approved_baseline = args.analyzer.parent / "examples" / "label-only" / "restore" / "restored-baseline"
    evaluated = [recovered, history / "healthy-middle", history / "healthy-end"]
    for expected, source in zip(("recovered", "healthy-middle", "healthy-end"), evaluated):
        fixture = EXAMPLES / expected
        assert {path.name: path.read_bytes() for path in fixture.iterdir()} == {
            path.name: path.read_bytes() for path in source.iterdir()
        }, expected

    packs = {"exact": evaluated[-1]}
    cases = [
        ("newer", "established", "2026-12-20T04:11:30Z", "2026-12-20T04:00:00Z", 0),
        ("failed", "idle", "2026-12-20T04:11:30Z", "2026-12-20T04:00:00Z", 1),
        ("stale", "established", "2026-12-20T04:08:00Z", "2026-12-20T04:00:00Z", 1),
        ("mixed", "established", "2026-12-20T04:11:30Z", "2026-12-20T04:00:01Z", 0),
    ]
    for case, routing, optics_at, restored_at, code in cases:
        observations = root / f"{case}.json"
        observations.write_text(json.dumps({
            "site_a_bgp": {"value": routing, "observed_at": "2026-12-20T04:11:15Z"},
            "site_b_optics": {"value": "up", "observed_at": optics_at},
        }), encoding="utf-8")
        reconciled = root / f"{case}-reconciliation"
        approval = recovered / "approval.json"
        run(args.reconciler, "--approval", approval, "--expected", approved_baseline, "--active", approved_baseline,
            "--observations", observations, "--rules", args.reconciler.parent / "examples" / "rules.json",
            "--evaluator", args.evaluator, "--restored-at", restored_at, "--at", "2026-12-20T04:12:00Z",
            "--output", reconciled, code=code)
        packs[case] = root / f"{case}-pack"
        run(args.verifier, "build", "--approval", approval, "--reconciliation", reconciled / "verdict.json",
            "--output", packs[case], code=code)

    reports = root / "reports"
    reports.mkdir()
    history_args = [arg for path in evaluated for arg in ("--evaluated-pack", path)]
    for name, result, code in [
        ("exact", "ready_to_close", 0), ("newer", "recheck_stability", 1), ("failed", "keep_open", 1),
        ("stale", "keep_open", 1), ("mixed", "invalid_evidence", 2),
    ]:
        output = reports / name
        stdout = run(GATE, "--verifier", args.verifier, "--stability", args.stability, *history_args,
                     "--latest", packs[name], "--output", output, code=code)
        report = json.loads(stdout)
        assert report["status"] == result, name
        if code == 2:
            assert "mixed restores" in report["error"] and not output.exists(), name
            (reports / "mixed.json").write_text(stdout, encoding="utf-8")
        else:
            assert report == json.loads((output / "verdict.json").read_bytes()), name
            brief = (output / "receipt.md").read_text(encoding="utf-8")
            assert result.replace("_", " ").upper() in brief, name
            if name == "exact":
                assert report["evaluated_manifest_sha256"] == report["latest_manifest_sha256"], name
                assert report["stability"]["healthy_seconds"] == 300, name
            if name == "newer":
                assert report["latest_evaluated_at"] > report["stability_evaluated_at"], name
                assert report["evaluated_manifest_sha256"] != report["latest_manifest_sha256"], name
            if name in ("failed", "stale"):
                detail = ("Site A routing neighbor", "Differs from expectation") if name == "failed" else (
                    "Site B optics", "Observation is stale")
                assert [(item["check"], item["reason"]) for item in report["open_checks"]] == [detail], name
                assert f"{detail[0]}**. {detail[1]}." in brief, name
        print(f"{name}: {result} (exit {code})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("verifier", "stability", "tracker", "reconciler", "analyzer", "evaluator", "output"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    replay(parser.parse_args())
