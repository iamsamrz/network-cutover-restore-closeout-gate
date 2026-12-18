import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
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
