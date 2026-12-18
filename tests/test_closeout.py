import contextlib
import hashlib
import io
import json
import shutil
from subprocess import CompletedProcess
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import closeout

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "healthy-end"


class CloseoutTests(unittest.TestCase):
    def setUp(self):
        self.evaluated = json.loads((EXAMPLE / "verdict.json").read_bytes())
        self.stability = {
            **{key: self.evaluated[key] for key in ("approval_verdict_sha256", "approved_baseline_sha256",
                                                   "restored_at", "evaluated_at")},
            "status": "stable", "passing_snapshots": 3, "healthy_seconds": 300,
        }

    def test_exact_stable_pack_is_ready(self):
        report = closeout.decide(self.stability, self.evaluated, self.evaluated, "a", "a")
        self.assertEqual(report["status"], "ready_to_close")
        self.assertEqual(report["evaluated_manifest_sha256"], report["latest_manifest_sha256"])
        self.assertIn("**READY TO CLOSE**", closeout.markdown(report))

    def test_same_time_different_manifest_and_older_pack_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "different packs share"):
            closeout.decide(self.stability, self.evaluated, self.evaluated, "a", "b")
        older = {**self.evaluated, "evaluated_at": "2026-12-20T04:09:59Z"}
        with self.assertRaisesRegex(ValueError, "predates"):
            closeout.decide(self.stability, self.evaluated, older, "a", "b")

    def test_newer_healthy_pack_requires_recheck(self):
        newer = {**self.evaluated, "evaluated_at": "2026-12-20T04:12:00Z"}
        report = closeout.decide(self.stability, self.evaluated, newer, "a", "b")
        self.assertEqual(report["status"], "recheck_stability")
        self.assertNotEqual(report["evaluated_manifest_sha256"], report["latest_manifest_sha256"])

    def test_newer_failed_or_stale_check_keeps_restore_open(self):
        for name, reason in (("Site A routing neighbor", "Differs from expectation"),
                             ("Site B optics", "Observation is stale")):
            with self.subTest(name=name):
                newer = {**self.evaluated, "evaluated_at": "2026-12-20T04:12:00Z", "status": "keep_open",
                         "open_checks": [{"check": name, "reason": reason}]}
                report = closeout.decide(self.stability, self.evaluated, newer, "a", "b")
                self.assertEqual(report["status"], "keep_open")
                self.assertIn(f"{name}**. {reason}.", closeout.markdown(report))

    def test_mixed_restore_and_unstable_history(self):
        mixed = {**self.evaluated, "restored_at": "2026-12-20T04:00:01Z"}
        with self.assertRaisesRegex(ValueError, "mixed restores"):
            closeout.decide(self.stability, self.evaluated, mixed, "a", "b")
        report = closeout.decide({**self.stability, "status": "observing"},
                                 self.evaluated, self.evaluated, "a", "a")
        self.assertEqual(report["status"], "keep_open")

    def test_staging_preserves_bytes_and_refuses_extra_files(self):
        with tempfile.TemporaryDirectory() as temp:
            staged = Path(temp) / "stage"
            digest = closeout.stage_pack(EXAMPLE, staged)
            self.assertEqual(digest, hashlib.sha256((EXAMPLE / "SHA256SUMS").read_bytes()).hexdigest())
            self.assertEqual((staged / "verdict.json").read_bytes(), (EXAMPLE / "verdict.json").read_bytes())
            (staged / "unexpected.txt").touch()
            with self.assertRaisesRegex(ValueError, "exactly the Restore Evidence Pack files"):
                closeout.stage_pack(staged, Path(temp) / "rejected")

    def test_cli_exports_exact_verdict_and_refuses_existing_output(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "result"
            args = ["--verifier", "verifier.py", "--stability", "stability.py", "--evaluated-pack", str(EXAMPLE),
                    "--latest", str(EXAMPLE), "--output", str(output)]
            report = closeout.decide(self.stability, self.evaluated, self.evaluated, "a", "a")
            with patch.object(closeout, "evaluate_history", return_value=report):
                with contextlib.redirect_stdout(io.StringIO()) as stdout:
                    self.assertEqual(closeout.main(args), 0)
                self.assertEqual(json.loads(stdout.getvalue()), json.loads((output / "verdict.json").read_bytes()))
                with contextlib.redirect_stdout(io.StringIO()) as stdout:
                    self.assertEqual(closeout.main(args), 2)
                self.assertIn("output must be new", json.loads(stdout.getvalue())["error"])
            self.assertIn("READY TO CLOSE", (output / "receipt.md").read_text())

    def test_history_stages_both_inputs_and_passes_policy_to_stability(self):
        args = SimpleNamespace(
            evaluated_pack=[EXAMPLE], latest=EXAMPLE, verifier=Path("evidence_pack.py"),
            stability=Path("stability.py"), minimum_passing_snapshots=4,
            minimum_healthy_seconds=360, maximum_gap_seconds=150,
        )
        stability = {**self.stability, "policy": {"minimum_passing_snapshots": 4,
                                                 "minimum_healthy_seconds": 360, "maximum_gap_seconds": 150}}

        def run_tool(command, **kwargs):
            self.assertTrue(kwargs["capture_output"])
            pack = Path(command[command.index("--pack") + 1])
            self.assertNotEqual(pack, EXAMPLE)
            self.assertEqual((pack / "SHA256SUMS").read_bytes(), (EXAMPLE / "SHA256SUMS").read_bytes())
            if Path(command[2]).name == "stability.py":
                self.assertEqual(command[command.index("--minimum-passing-snapshots") + 1], "4")
                self.assertEqual(command[command.index("--minimum-healthy-seconds") + 1], "360")
                self.assertEqual(command[command.index("--maximum-gap-seconds") + 1], "150")
                return CompletedProcess(command, 0, json.dumps(stability), "")
            self.assertEqual(command[3], "verify")
            return CompletedProcess(command, 0, json.dumps(self.evaluated), "")

        with patch.object(closeout.subprocess, "run", side_effect=run_tool) as invoke:
            report = closeout.evaluate_history(args)
        self.assertEqual(invoke.call_count, 3)
        self.assertEqual(report["status"], "ready_to_close")
        self.assertEqual(report["stability"]["policy"], stability["policy"])
        digest = hashlib.sha256((EXAMPLE / "SHA256SUMS").read_bytes()).hexdigest()
        self.assertEqual((report["evaluated_manifest_sha256"], report["latest_manifest_sha256"]), (digest, digest))

    def test_rejects_failed_or_inconsistent_dependency_results(self):
        args = SimpleNamespace(
            evaluated_pack=[EXAMPLE], latest=EXAMPLE, verifier=Path("evidence_pack.py"),
            stability=Path("stability.py"), minimum_passing_snapshots=3,
            minimum_healthy_seconds=300, maximum_gap_seconds=180,
        )
        for code, stdout, reason in (
            (2, '{"error":"checksum mismatch"}', "stability evaluation failed"),
            (0, '[]', "expected a JSON verdict"),
            (1, '{"status":"stable"}', "stability gate returned an inconsistent verdict"),
        ):
            with self.subTest(reason=reason), patch.object(
                closeout.subprocess, "run", return_value=CompletedProcess([], code, stdout, "")
            ):
                with self.assertRaisesRegex(ValueError, reason):
                    closeout.evaluate_history(args)
        with patch.object(closeout.subprocess, "run",
                          return_value=CompletedProcess([], 1, '{"status":"ready_to_file"}', "")):
            with self.assertRaisesRegex(ValueError, "evidence verifier returned an inconsistent verdict"):
                closeout.read_pack(Path("evidence_pack.py"), EXAMPLE)

    def test_inconsistent_evaluation_time_and_ambiguous_timestamps(self):
        changed = {**self.evaluated, "evaluated_at": "2026-12-20T04:09:59Z"}
        with self.assertRaisesRegex(ValueError, "stability verdict time differs"):
            closeout.decide(self.stability, changed, self.evaluated, "a", "a")
        for value in (None, "2026-12-20T04:10:00"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "UTC offset"):
                closeout.timestamp(value)

    def test_rejects_symbolic_links_in_evidence_packs(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source"
            shutil.copytree(EXAMPLE, source)
            path = source / "approval.json"
            path.unlink()
            path.symlink_to(EXAMPLE / "approval.json")
            with self.assertRaisesRegex(ValueError, "approval.json must be a regular file"):
                closeout.stage_pack(source, Path(temp) / "staged")

    def test_baseline_changes_appear_in_receipt(self):
        changed = {**self.evaluated, "status": "keep_open", "evaluated_at": "2026-12-20T04:12:00Z",
                   "report_changes": [{"change": "modified", "report": "summary.json"}]}
        report = closeout.decide(self.stability, self.evaluated, changed, "a", "b")
        self.assertEqual(report["status"], "keep_open")
        self.assertIn("Modified: summary.json", closeout.markdown(report))

    def test_failed_export_removes_partial_receipt(self):
        report = closeout.decide(self.stability, self.evaluated, self.evaluated, "a", "a")
        write_text = Path.write_text

        def fail_json(path, data, **kwargs):
            if path.name == "verdict.json":
                raise OSError("simulated write failure")
            return write_text(path, data, **kwargs)

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "out"
            with patch.object(Path, "write_text", fail_json):
                with self.assertRaisesRegex(OSError, "simulated write failure"):
                    closeout.write_reports(output, report)
            self.assertFalse(output.exists())
