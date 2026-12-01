import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.phase4.event_policy_run import development_gate, digest, verify, verify_snapshot, write


class CompletionGateTests(unittest.TestCase):
    def test_failed_scientific_control_cannot_open_positive_route(self):
        protocol = {
            "seeds": {"audit": [93001, 93002, 93003]},
            "prevalences": [0.01, 0.05],
            "stress": ["primary", "S1", "S2", "S3", "S4"],
        }
        groups = {
            f"{family}-{prevalence}-{stress}": {"passed": True}
            for family in range(3)
            for prevalence in (0.01, 0.05)
            for stress in protocol["stress"]
        }
        invalid = {"status": "invalid", "registered_before_audit": True}
        self.assertFalse(development_gate(protocol, groups, invalid))

        for control in (
            None,
            {},
            {"status": "unverified"},
            {"status": "valid"},
            {"status": "valid", "registered_before_audit": False},
        ):
            with self.subTest(control=control):
                self.assertFalse(development_gate(protocol, groups, control))
        valid = {"status": "valid", "registered_before_audit": True}
        self.assertTrue(development_gate(protocol, groups, valid))
        groups["0-0.01-primary"]["passed"] = False
        self.assertFalse(development_gate(protocol, groups, valid))
        groups["0-0.01-primary"]["passed"] = True
        groups["unregistered"] = groups.pop("0-0.01-primary")
        self.assertFalse(development_gate(protocol, groups, valid))

    def test_archive_verification_does_not_allow_current_worker_source_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source-snapshot" / "example.py"
            source.parent.mkdir()
            source.write_bytes(b"frozen before execution\n")
            write(root / "protocol.json", {"version": "frozen"})
            write(
                root / "registration.json",
                {
                    "protocol_sha256": digest(root / "protocol.json"),
                    "sources": {"example.py": digest(source)},
                },
            )
            (root / "example.py").write_bytes(b"post-run publication code\n")
            with patch("scripts.phase4.event_policy_run.ROOT", root):
                with self.assertRaisesRegex(ValueError, "source_changed:example.py"):
                    verify(root)
                archived = verify_snapshot(root)
                self.assertTrue(archived["snapshot_verified"])
                self.assertFalse(archived["current_execution_sources_verified"])
                source.write_bytes(b"tampered snapshot\n")
                with self.assertRaisesRegex(ValueError, "source_changed:example.py"):
                    verify_snapshot(root)
