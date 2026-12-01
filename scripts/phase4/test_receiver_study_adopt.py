"""Literal file fixtures only: no world generation, seeds, inference or fits."""

import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.phase4.event_v2_run import (
    capture_stage_outputs,
    digest,
    load_checkpoint,
    read_json,
    save_json,
    verify_outputs,
)
from scripts.phase4.receiver_study_adopt import bind_adopted_checkpoint, prepare_adoption
from scripts.phase4.receiver_study_run import authorize_stage
from scripts.phase4.test_receiver_study_run import fixture_protocol

ALGORITHMS = (
    "scripts/phase4/receiver_study_world.py",
    "scripts/phase4/receiver_observation_v1.py",
    "scripts/phase4/receiver_study_diagnostics.py",
    "scripts/phase4/receiver_study_report.py",
)


class AdoptionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.old = self.root / "r1"
        self.old.mkdir()
        self.new = self.root / "r2"
        self.protocol = fixture_protocol()
        self.old_protocol = copy.deepcopy(self.protocol)
        self.old_protocol["resources"]["minimum_free_ram_before_start_bytes"] = 6 * 1024**3
        save_json(self.old / "protocol.json", self.old_protocol)
        save_json(
            self.old / "local-config.json",
            {"output": str(self.old), "temporary": str(self.old / "tmp"), "historical_archives": []},
        )
        snapshot = self.old / "source-snapshot"
        self.sources = {}
        self.sizes = {}
        for index, name in enumerate(
            (*ALGORITHMS, "scripts/phase4/event_v2_run.py", "scripts/phase4/receiver_study_run.py")
        ):
            path = snapshot / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(f"# immutable technical source {index}\r\n".encode())
            self.sources[name] = digest(path)
            self.sizes[name] = path.stat().st_size
        self.runtime = {"python": "3.14.7", "numpy": "2.5.3"}
        self.registration = {
            "protocol_sha256": digest(self.old / "protocol.json"),
            "local_config_sha256": digest(self.old / "local-config.json"),
            "sources": self.sources,
            "runtime_versions": self.runtime,
            "output_location": str(self.old),
            "source_snapshot": {"directory": "source-snapshot", "files": len(self.sources), "sizes": self.sizes},
        }
        save_json(self.old / "registration.json", self.registration)
        self.reg_sha = digest(self.old / "registration.json")
        self.rows = []
        for stage, elapsed in (("development", 3.0), ("sources", 229.0)):
            target = self.old / stage
            target.mkdir()
            (target / "payload.bin").write_bytes(b"literal fixture\x00\r\n")
            manifest = capture_stage_outputs(target)
            report = {
                "stage": stage,
                "status": "succeeded",
                "elapsed_seconds": elapsed - 0.25,
                "peak_rss_bytes": 512,
                "job_commit_limit_bytes": 6 * 1024**3,
                "cpu_affinity": [0, 1, 2, 3],
                "numerical_threads": 1,
                "sampling_interval_seconds": 0.25,
                "returncode": 0,
                "limit_exceeded": None,
                "monitor_error": None,
                "descendants_after_cleanup": False,
                "descendants_after_worker_exit": False,
            }
            name = f"resources-{stage}.json"
            save_json(self.old / name, report)
            terminal = f"runner-terminal-{stage}.json"
            save_json(self.old / terminal, {"stage": stage, "status": "succeeded"})
            self.rows.append(
                {
                    "stage": stage,
                    "status": "succeeded",
                    "elapsed_seconds": elapsed,
                    "registration_sha256": self.reg_sha,
                    "manifest_sha256": manifest,
                    "evidence_files": {name: digest(self.old / name), terminal: digest(self.old / terminal)},
                }
            )
        save_json(self.old / "attempts.json", self.rows)
        self.checkpoint_sha = digest(self.old / "attempts.json")
        files = {
            p.relative_to(self.old).as_posix(): {"sha256": digest(p), "bytes": p.stat().st_size}
            for p in self.old.rglob("*")
            if p.is_file()
        }
        save_json(
            self.old / "CATALOG_CLOSURE.json",
            {
                "state": "source_stages_complete_controls_not_started",
                "fit_attempts": 0,
                "scientific_attempts": 2,
                "scientific_elapsed_seconds": 232.0,
                "registration_sha256": self.reg_sha,
                "checkpoint_sha256": self.checkpoint_sha,
                "files": files,
                "total_bytes": sum(row["bytes"] for row in files.values()),
            },
        )

    def adopt(self):
        return prepare_adoption(
            self.old, self.reg_sha, self.checkpoint_sha, self.new, self.protocol, self.runtime, self.sources
        )

    def reanchor_checkpoint(self):
        save_json(self.old / "attempts.json", self.rows)
        self.checkpoint_sha = digest(self.old / "attempts.json")

    def test_raw_source_normalization_is_not_an_equivalent_snapshot(self):
        path = self.old / "source-snapshot" / ALGORITHMS[0]
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
        with self.assertRaisesRegex(ValueError, "source_snapshot"):
            self.adopt()
        self.assertFalse(self.new.exists())

    def test_unregistered_snapshot_file_is_rejected(self):
        (self.old / "source-snapshot" / "extra.py").write_bytes(b"# unregistered")
        with self.assertRaisesRegex(ValueError, "source_snapshot"):
            self.adopt()

    def test_configuration_and_registration_anchors_are_verified(self):
        self.reg_sha = "0" * 64
        with self.assertRaisesRegex(ValueError, "registration_anchor"):
            self.adopt()
        self.reg_sha = digest(self.old / "registration.json")
        self.checkpoint_sha = "0" * 64
        with self.assertRaisesRegex(ValueError, "checkpoint_anchor"):
            self.adopt()
        self.checkpoint_sha = digest(self.old / "attempts.json")
        save_json(self.old / "local-config.json", {"output": "other"})
        with self.assertRaisesRegex(ValueError, "config_anchor"):
            self.adopt()
        self.assertFalse(self.new.exists())

    def test_downstream_directory_even_without_attempt_blocks_adoption(self):
        (self.old / "controls").mkdir()
        with self.assertRaisesRegex(ValueError, "downstream"):
            self.adopt()

    def test_failed_or_missing_source_is_not_adoptable(self):
        self.rows[1]["status"] = "failed"
        self.reanchor_checkpoint()
        with self.assertRaisesRegex(ValueError, "exact_two_succeeded"):
            self.adopt()
        self.rows = self.rows[:1]
        self.reanchor_checkpoint()
        with self.assertRaisesRegex(ValueError, "exact_two_succeeded"):
            self.adopt()

    def test_pinned_resource_report_must_prove_caps_and_clean_completion(self):
        path = self.old / "resources-sources.json"
        report = read_json(path)
        for field, value in (
            ("peak_rss_bytes", 5 * 1024**3 + 1),
            ("descendants_after_cleanup", True),
            ("returncode", 1),
            ("sampling_interval_seconds", 1),
            ("elapsed_seconds", 230.0),
        ):
            with self.subTest(field=field):
                save_json(path, report | {field: value})
                self.rows[1]["evidence_files"][path.name] = digest(path)
                self.reanchor_checkpoint()
                with self.assertRaisesRegex(ValueError, "resource_report"):
                    self.adopt()
                self.assertFalse(self.new.exists())

    def test_overlap_and_existing_output_are_preserved(self):
        self.new = self.old / "nested"
        with self.assertRaisesRegex(ValueError, "overlap"):
            self.adopt()
        self.assertFalse(self.new.exists())
        self.new = self.root / "r2"
        self.new.mkdir()
        sentinel = self.new / "sentinel"
        sentinel.write_bytes(b"preserve")
        with self.assertRaisesRegex(ValueError, "fresh_output"):
            self.adopt()
        self.assertEqual(sentinel.read_bytes(), b"preserve")

    def test_source_symlink_is_rejected_even_when_pointing_inside_snapshot(self):
        target = self.old / "source-snapshot" / ALGORITHMS[0]
        link = self.old / "source-snapshot" / "alias.py"
        try:
            os.symlink(target, link)
        except OSError as error:
            self.skipTest(f"host does not permit technical symlink fixture: {error}")
        with self.assertRaisesRegex(ValueError, "linked_path"):
            self.adopt()

    @unittest.skipUnless(os.name == "nt", "Windows junction regression")
    def test_native_junction_in_snapshot_is_rejected(self):
        import _winapi

        _winapi.CreateJunction(
            str(self.old / "source-snapshot" / "scripts"), str(self.old / "source-snapshot" / "alias")
        )
        with self.assertRaisesRegex(ValueError, "linked_path"):
            self.adopt()
        self.assertFalse(self.new.exists())

    def test_prior_elapsed_exhaustion_cannot_create_a_fresh_budget(self):
        self.rows[1]["elapsed_seconds"] = 1797.0
        self.reanchor_checkpoint()
        with self.assertRaisesRegex(ValueError, "total_compute_exhausted"):
            self.adopt()
        self.assertFalse(self.new.exists())

    def test_payload_and_evidence_tampering_are_detected(self):
        payload = self.old / "sources" / "payload.bin"
        payload.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "stage_output_mismatch"):
            self.adopt()
        payload.write_bytes(b"literal fixture\x00\r\n")
        (self.old / "runner-terminal-sources.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.adopt()
        self.assertFalse(self.new.exists())

    def test_nonfinite_duplicate_keys_and_private_python_inputs_are_rejected(self):
        self.protocol["hypothetical"] = float("nan")
        with self.assertRaisesRegex(ValueError, "nonfinite"):
            self.adopt()
        self.protocol = fixture_protocol()

        class PrivateString(str):
            role = "hidden"

        self.runtime["python"] = PrivateString("3.14.7")
        with self.assertRaisesRegex(ValueError, "native_json"):
            self.adopt()
        self.runtime["python"] = "3.14.7"
        path = self.old / "registration.json"
        path.write_text('{"sources": {}, "sources": {}}', encoding="utf-8")
        self.reg_sha = digest(path)
        for row in self.rows:
            row["registration_sha256"] = self.reg_sha
        self.reanchor_checkpoint()
        with self.assertRaisesRegex(ValueError, "duplicate_json_key"):
            self.adopt()

    def test_binding_rejects_budget_or_original_receipt_changes_and_invalid_anchor(self):
        template = self.adopt()["checkpoint_template"]
        changed = copy.deepcopy(template)
        changed[1]["elapsed_seconds"] = 0.0
        with self.assertRaisesRegex(ValueError, "adoption_template"):
            bind_adopted_checkpoint(changed, "b" * 64)
        changed = copy.deepcopy(template)
        changed[1]["original_attempt"]["stage"] = "controls"
        with self.assertRaisesRegex(ValueError, "adoption_template"):
            bind_adopted_checkpoint(changed, "b" * 64)
        with self.assertRaisesRegex(ValueError, "invalid_sha256"):
            bind_adopted_checkpoint(template, "unfrozen")

    def test_adopted_producer_snapshot_is_guarded_by_regular_output_verification(self):
        bound = bind_adopted_checkpoint(self.adopt()["checkpoint_template"], "b" * 64)
        (self.new / "producer-r1" / "source-snapshot" / ALGORITHMS[0]).write_bytes(b"altered proof")
        with self.assertRaisesRegex(ValueError, "resource_evidence_mismatch"):
            verify_outputs(self.new, bound)

    def test_failed_or_changed_copy_preserves_partial_output_without_checkpoint(self):
        def changed_copy(incoming, outgoing, length):
            outgoing.write(b"corrupted by technical IO fixture")

        with patch("scripts.phase4.receiver_study_adopt.shutil.copyfileobj", side_effect=changed_copy):
            with self.assertRaisesRegex(ValueError, "copied_producer_changed"):
                self.adopt()
        self.assertTrue(self.new.exists())
        self.assertFalse((self.new / "attempts.json").exists())
        self.assertFalse((self.new / "adopted-checkpoint-template.json").exists())
        with self.assertRaisesRegex(ValueError, "fresh_output"):
            self.adopt()

    def test_copy_size_budget_is_checked_before_any_output_is_created(self):
        original_stat = Path.stat
        closure_path = self.old / "CATALOG_CLOSURE.json"
        closure = read_json(closure_path)
        receipt = closure["files"]["sources/payload.bin"]
        closure["total_bytes"] += 513 * 1024**2 - receipt["bytes"]
        receipt["bytes"] = 513 * 1024**2
        save_json(closure_path, closure)

        def reported_stat(path, *args, **kwargs):
            result = original_stat(path, *args, **kwargs)
            if path == self.old / "sources" / "payload.bin":
                values = list(result)
                values[6] = 513 * 1024**2
                return os.stat_result(values)
            return result

        with patch.object(Path, "stat", reported_stat):
            with self.assertRaisesRegex(ValueError, "output_budget"):
                self.adopt()
        self.assertFalse(self.new.exists())

    @unittest.skipUnless(os.name == "nt", "Windows destination junction regression")
    def test_destination_junction_ancestor_cannot_alias_another_output(self):
        import _winapi

        target = self.root / "preserved"
        target.mkdir()
        alias = self.root / "alias"
        _winapi.CreateJunction(str(target), str(alias))
        self.new = alias / "r2"
        with self.assertRaisesRegex(ValueError, "linked_path"):
            self.adopt()
        self.assertFalse((target / "r2").exists())

    def test_only_six_to_two_gib_reserve_can_change(self):
        for field, value in (("fit_budget", 1), ("activation_allowed", True), ("scientific_choice", "unregistered")):
            with self.subTest(field=field):
                self.protocol[field] = value
                with self.assertRaisesRegex(ValueError, "protocol_delta"):
                    self.adopt()
                self.assertFalse(self.new.exists())
                self.protocol = fixture_protocol()
        for field, value in (
            ("minimum_free_ram_before_start_bytes", 3 * 1024**3),
            ("sampled_total_rss_bytes", 6 * 1024**3),
        ):
            with self.subTest(resource=field):
                self.protocol["resources"][field] = value
                with self.assertRaisesRegex(ValueError, "protocol_delta"):
                    self.adopt()
                self.protocol = fixture_protocol()

    def test_common_helpers_cannot_change_or_disappear_but_resource_runner_can(self):
        name = "scripts/phase4/event_v2_run.py"
        original = self.sources[name]
        self.sources[name] = "f" * 64
        with self.assertRaisesRegex(ValueError, "registered_source_change"):
            self.adopt()
        self.sources.pop(name)
        with self.assertRaisesRegex(ValueError, "registered_source_missing"):
            self.adopt()
        self.sources[name] = original
        self.sources["scripts/phase4/receiver_study_run.py"] = "f" * 64
        self.sources["scripts/phase4/receiver_study_adopt.py"] = "e" * 64
        self.assertEqual(self.adopt()["metadata"]["elapsed_seconds"], 232.0)

    def test_unexpected_new_source_is_not_a_resource_amendment(self):
        self.sources["scripts/phase4/hidden_new_helper.py"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "unexpected_new_source"):
            self.adopt()
        self.assertFalse(self.new.exists())

    def test_closed_producer_is_required_and_full_closure_set_is_verified(self):
        closure = self.old / "CATALOG_CLOSURE.json"
        closure.rename(self.old / "saved-closure.json")
        with self.assertRaisesRegex(ValueError, "closed_producer"):
            self.adopt()
        (self.old / "saved-closure.json").rename(closure)
        (self.old / "unrecorded.txt").write_bytes(b"not in closure")
        with self.assertRaisesRegex(ValueError, "closure_file_set"):
            self.adopt()
        self.assertFalse(self.new.exists())

    def test_changed_runtime_or_algorithm_source_is_rejected_before_copy(self):
        self.runtime = self.runtime | {"python": "3.15.0"}
        with self.assertRaisesRegex(ValueError, "runtime_mismatch"):
            self.adopt()
        self.runtime = {"python": "3.14.7", "numpy": "2.5.3"}
        for name in ALGORITHMS:
            with self.subTest(name=name):
                saved = self.sources[name]
                self.sources[name] = "f" * 64
                with self.assertRaisesRegex(ValueError, "algorithm_source_mismatch"):
                    self.adopt()
                self.sources[name] = saved
        self.assertFalse(self.new.exists())

    def test_payload_evidence_producer_and_budget_survive_separate_binding(self):
        original = {p.relative_to(self.old).as_posix(): digest(p) for p in self.old.rglob("*") if p.is_file()}
        result = self.adopt()
        template = result["checkpoint_template"]
        self.assertEqual(len(template), 2)
        self.assertFalse((self.new / "attempts.json").exists())
        self.assertFalse((self.new / "registration.json").exists())
        self.assertEqual(result["metadata"]["elapsed_seconds"], 232.0)
        self.assertEqual(result["metadata"]["remaining_wall_seconds"], 1568.0)
        self.assertEqual(result["metadata"]["template_sha256"], digest(self.new / "adopted-checkpoint-template.json"))
        new_sha = "b" * 64
        bound = bind_adopted_checkpoint(template, new_sha)
        self.assertEqual([row["registration_sha256"] for row in bound], [new_sha, new_sha])
        for index, row in enumerate(bound):
            self.assertEqual(row["original_attempt"], self.rows[index])
            self.assertEqual(row["producer_sha256"], self.reg_sha)
            self.assertEqual(row["elapsed_seconds"], (3.0, 229.0)[index])
        self.assertEqual(template[0]["registration_sha256"], self.reg_sha)
        self.assertEqual(verify_outputs(self.new, bound), {"development": True, "sources": True})
        save_json(self.new / "attempts.json", bound)
        resumed = load_checkpoint(self.new / "attempts.json", digest(self.new / "attempts.json"), new_sha)
        self.assertTrue(authorize_stage("controls", self.protocol, resumed, verify_outputs(self.new, resumed)))
        with self.assertRaisesRegex(ValueError, "already_attempted"):
            authorize_stage("sources", self.protocol, resumed, verify_outputs(self.new, resumed))
        for name, expected in original.items():
            self.assertEqual(digest(self.old / name), expected)
            if name.startswith(("development/", "sources/", "resources-", "runner-terminal-")):
                self.assertEqual(digest(self.new / name), expected)
            else:
                self.assertEqual(digest(self.new / "producer-r1" / name), expected)


if __name__ == "__main__":
    unittest.main()
