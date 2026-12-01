"""Reject coordinated input and self-reported checksum edits before computation."""

import json
from pathlib import Path

import pytest

from scripts.phase4 import nr_diagnostic_tables as tables
from scripts.phase4 import nr_frozen_diagnosis as diagnosis


def test_archive_rejects_joint_array_and_sidecar_change(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    archive = root / ".local/phase4/credit-event-policy-20260929-r3"
    array = (archive / "data/audit/0-0.01-S3.npz").resolve()
    sidecar = array.with_suffix(".json")
    original_digest, original_read = diagnosis.digest, diagnosis.read
    changed_array_hash = "a" * 64

    # Simulate coordinated file edits at the read/hash boundary without touching
    # the historical archive. All other reads and digests remain real.
    def changed_digest(path):
        path = Path(path).resolve()
        if path == array:
            return changed_array_hash
        if path == sidecar:
            return "b" * 64
        return original_digest(path)

    def changed_read(path):
        value = original_read(path)
        return value | {"sha256": changed_array_hash} if Path(path).resolve() == sidecar else value

    monkeypatch.setattr(diagnosis, "digest", changed_digest)
    monkeypatch.setattr(diagnosis, "read", changed_read)
    with pytest.raises(ValueError, match="trusted_archive_hash_mismatch"):
        diagnosis.verify_archive(archive)


def test_supplement_rejects_unregistered_manifest_before_reading_its_entries(tmp_path):
    archive, nr02 = tmp_path / "archive", tmp_path / "nr02"
    archive.mkdir()
    nr02.mkdir()
    (nr02 / "manifest.json").write_text(json.dumps({"files": {}}), encoding="utf-8")
    with pytest.raises(ValueError, match="trusted_nr02_manifest_mismatch"):
        tables.run(archive, nr02, tmp_path / "output")
    assert not (tmp_path / "output").exists()
