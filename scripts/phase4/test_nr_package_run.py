"""Package execution must preserve history and its predeclared bounds."""

import hashlib
import json

import pytest

from scripts.phase4.nr_package_run import validate_registration, validate_storage


def test_output_and_temp_cannot_touch_historical_archive(tmp_path):
    archive = tmp_path / "archive"
    output = archive / "new"
    with pytest.raises(ValueError, match="historical"):
        validate_storage(archive, output, output / "tmp")
    output = tmp_path / "new"
    with pytest.raises(ValueError, match="temporary"):
        validate_storage(archive, output, tmp_path / "system-temp")
    validate_storage(archive, output, output / "tmp")


def test_changed_registered_source_or_protocol_refuses_execution(tmp_path):
    source = tmp_path / "code.py"
    source.write_text("original", encoding="utf-8")
    protocol = tmp_path / "protocol.json"
    protocol.write_text(json.dumps({"fit_budget": 0}), encoding="utf-8")
    registration = {
        "protocol_sha256": hashlib.sha256(protocol.read_bytes()).hexdigest(),
        "sources": {"code.py": hashlib.sha256(source.read_bytes()).hexdigest()},
    }
    validate_registration(tmp_path, protocol, registration)
    source.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="source"):
        validate_registration(tmp_path, protocol, registration)
    source.write_text("original", encoding="utf-8")
    protocol.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="protocol"):
        validate_registration(tmp_path, protocol, registration)
