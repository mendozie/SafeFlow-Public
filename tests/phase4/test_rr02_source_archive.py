"""Check the distributed RR02 source as bytes without importing its code."""

import ast
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "artifacts/rr02-layered-device-proof"
RECORDS = ROOT / "docs/phase4/risk-receiver"
REGISTRATION = "docs/phase4/risk-receiver/REGISTRATION.json"


def test_archived_settings_require_an_external_signing_key():
    (archive,) = PACKAGE.glob("*.zip")
    with ZipFile(archive) as source:
        tree = ast.parse(source.read("bank/settings.py"))
    (assignment,) = [
        stmt
        for stmt in tree.body
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SECRET_KEY" for t in stmt.targets)
    ]
    # Check the AST shape first so a failure cannot print an old embedded value.
    assert isinstance(assignment.value, ast.Subscript)
    assert ast.unparse(assignment.value.value) == "os.environ"
    assert isinstance(assignment.value.slice, ast.Constant)
    assert assignment.value.slice.value == "SAFEFLOW_SECRET_KEY"


def test_archive_uses_the_public_research_registration():
    (archive,) = PACKAGE.glob("*.zip")
    with ZipFile(archive) as source:
        assert (
            hashlib.sha256(source.read(REGISTRATION)).digest()
            == hashlib.sha256((ROOT / REGISTRATION).read_bytes()).digest()
        )


def test_public_inventory_preserves_historical_file_hashes_except_for_documented_changes():
    manifest = json.loads((PACKAGE / "publication.json").read_bytes())
    qualification = json.loads((RECORDS / "layered-device-proof/QUALIFICATION.json").read_bytes())
    historical = qualification["source_byte_archive"]
    assert manifest["historical_archive_sha256"] == historical["sha256"]
    (archive,) = PACKAGE.glob("*.zip")
    assert archive.name == manifest["archive"]
    assert archive.name != Path(historical["path"]).name
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == manifest["archive_sha256"]
    assert manifest["archive_sha256"] != historical["sha256"]
    replacements = manifest["replacement_sha256"]
    assert set(replacements) == {"bank/settings.py", REGISTRATION}
    preserved = qualification["source_hashes"]
    assert all(value != preserved[path] for path, value in replacements.items())
    with ZipFile(archive) as source:
        expected = preserved | replacements
        assert sorted(source.namelist()) == sorted(expected)
        assert {name: hashlib.sha256(source.read(name)).hexdigest() for name in expected} == expected
