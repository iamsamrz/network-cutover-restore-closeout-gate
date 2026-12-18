"""Bind a restore closeout decision to the latest verified evidence pack."""

import argparse
from datetime import datetime, timezone
import hashlib
from html import escape
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PACK_FILES = ("SHA256SUMS", "approval.json", "reconciliation.json", "summary.md", "verdict.json")


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("timestamps require a UTC offset")
    result = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if result.utcoffset() is None:
        raise ValueError("timestamps require a UTC offset")
    return result.astimezone(timezone.utc)


def stage_pack(source, target):
    if not source.is_dir() or {entry.name for entry in source.iterdir()} != set(PACK_FILES):
        raise ValueError(f"{source}: expected exactly the Restore Evidence Pack files")
    target.mkdir()
    for name in PACK_FILES:
        path = source / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"{source}: {name} must be a regular file")
        (target / name).write_bytes(path.read_bytes())
    return hashlib.sha256((target / "SHA256SUMS").read_bytes()).hexdigest()


def run_tool(label, script, arguments):
    result = subprocess.run([sys.executable, "-I", str(script.resolve()), *map(str, arguments)],
                            text=True, capture_output=True, timeout=90, check=False)
    if result.returncode not in (0, 1):
        raise ValueError(f"{label}: {(result.stdout or result.stderr).strip()}")
    value = json.loads(result.stdout)
    if not isinstance(value, dict):
        raise ValueError(f"{label}: expected a JSON verdict")
    return result.returncode, value


def read_pack(verifier, pack):
    code, report = run_tool("evidence verification failed", verifier, ["verify", "--pack", pack])
    if report["status"] != ("ready_to_file" if code == 0 else "keep_open"):
        raise ValueError("evidence verifier returned an inconsistent verdict")
    return report


def evaluate_history(args):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        staged = [root / f"history-{index}" for index in range(len(args.evaluated_pack))]
        digests = [stage_pack(source, target) for source, target in zip(args.evaluated_pack, staged)]
        latest = root / "latest"
        latest_digest = stage_pack(args.latest, latest)
        arguments = [part for path in staged for part in ("--pack", path)]
        code, stability = run_tool("stability evaluation failed", args.stability, [
            *arguments, "--verifier", args.verifier.resolve(), "--output", root / "stability",
            "--minimum-passing-snapshots", args.minimum_passing_snapshots,
            "--minimum-healthy-seconds", args.minimum_healthy_seconds,
            "--maximum-gap-seconds", args.maximum_gap_seconds,
        ])
        if (stability["status"] not in {"stable", "observing", "reset", "insufficient_evidence"}
                or code != int(stability["status"] != "stable")):
            raise ValueError("stability gate returned an inconsistent verdict")
        evaluated = read_pack(args.verifier, staged[-1])
        current = read_pack(args.verifier, latest)
        return decide(stability, evaluated, current, digests[-1], latest_digest)


def identity(value):
    return (value["approval_verdict_sha256"], value["approved_baseline_sha256"], timestamp(value["restored_at"]))


def decide(stability, evaluated, latest, evaluated_digest, latest_digest):
    if identity(stability) != identity(evaluated) or identity(stability) != identity(latest):
        raise ValueError("mixed restores: approval, approved baseline or restore time differs")
    stable_at = timestamp(stability["evaluated_at"])
    current_at = timestamp(latest["evaluated_at"])
    if timestamp(evaluated["evaluated_at"]) != stable_at:
        raise ValueError("stability verdict time differs from the evaluated evidence pack")
    if current_at < stable_at:
        raise ValueError("latest evidence predates the stability evaluation")
    if current_at == stable_at and evaluated_digest != latest_digest:
        raise ValueError("conflicting evidence: different packs share the evaluation time")

    open_checks = latest["open_checks"]
    baseline_changes = latest["report_changes"]
    if latest["status"] == "keep_open":
        decision, reason = "keep_open", "The latest pack contains open checks or baseline changes."
    elif current_at > stable_at:
        decision, reason = "recheck_stability", "The newer healthy pack has not been included in the stability evaluation."
    elif stability["status"] != "stable":
        decision, reason = "keep_open", "The evaluated history has not met the stability policy."
    else:
        decision, reason = "ready_to_close", "The stable verdict covers this exact verified evidence pack."

    return {
        "status": decision,
        "reason": reason,
        "approval_verdict_sha256": stability["approval_verdict_sha256"],
        "approved_baseline_sha256": stability["approved_baseline_sha256"],
        "restored_at": timestamp(latest["restored_at"]).isoformat(),
        "stability_evaluated_at": stable_at.isoformat(),
        "latest_evaluated_at": current_at.isoformat(),
        "evaluated_manifest_sha256": evaluated_digest,
        "latest_manifest_sha256": latest_digest,
        "open_checks": open_checks,
        "report_changes": baseline_changes,
        "stability": stability,
    }


def markdown(report):
    def safe(value):
        return "".join("\\" + char if char in "\\`*_{}[]|~" else char
                       for char in escape(" ".join(value.split()), quote=False))

    stability = report["stability"]
    lines = ["# Network cutover restore closeout gate", "",
             f"**{report['status'].replace('_', ' ').upper()}**", "", report["reason"], "",
             f"- Approval verdict SHA-256: `{report['approval_verdict_sha256']}`",
             f"- Approved baseline SHA-256: `{report['approved_baseline_sha256']}`",
             f"- Stability evaluated at: {report['stability_evaluated_at']}",
             f"- Latest evidence evaluated at: {report['latest_evaluated_at']}",
             f"- Evaluated manifest SHA-256: `{report['evaluated_manifest_sha256']}`",
             f"- Latest manifest SHA-256: `{report['latest_manifest_sha256']}`",
             f"- Passing snapshots: {stability['passing_snapshots']}",
             f"- Healthy duration: {stability['healthy_seconds']:g} seconds"]
    if report["open_checks"]:
        lines.extend(["", "## Open checks", ""])
        lines.extend(f"- **{safe(row['check'])}**. {safe(row['reason'])}." for row in report["open_checks"])
    if report["report_changes"]:
        lines.extend(["", "## Baseline report changes", ""])
        lines.extend(f"- {safe(row['change'].title())}: {safe(row['report'])}" for row in report["report_changes"])
    return "\n".join(lines) + "\n"


def write_reports(output, report):
    output.mkdir()
    try:
        (output / "receipt.md").write_text(markdown(report), encoding="utf-8")
        (output / "verdict.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    except OSError:
        shutil.rmtree(output)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("verifier", "stability", "latest", "output"):
        parser.add_argument(f"--{name}", required=True, type=Path)
    parser.add_argument("--evaluated-pack", action="append", required=True, type=Path,
                        help="repeat for each pack in the stability window, in evaluation order")
    parser.add_argument("--minimum-passing-snapshots", type=int, default=3)
    parser.add_argument("--minimum-healthy-seconds", type=int, default=300)
    parser.add_argument("--maximum-gap-seconds", type=int, default=180)
    args = parser.parse_args(argv)
    try:
        output = args.output.resolve()
        if output.exists() or any(output.is_relative_to(path.resolve()) for path in [*args.evaluated_pack, args.latest]):
            raise ValueError("output must be new and outside the evidence packs")
        report = evaluate_history(args)
        write_reports(output, report)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"status": "invalid_evidence", "error": str(exc)}, indent=2))
        return 2
    print(json.dumps(report, indent=2))
    return int(report["status"] != "ready_to_close")


if __name__ == "__main__":
    raise SystemExit(main())
