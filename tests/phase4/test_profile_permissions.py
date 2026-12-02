import os
import re
import subprocess

import pytest

from bank.local_secrets import installation_key, private_directory


@pytest.mark.skipif(os.name != "nt", reason="Windows execution policy")
def test_fresh_source_installation_supports_restricted_execution_policy(tmp_path, monkeypatch):
    monkeypatch.setenv("PSExecutionPolicyPreference", "Restricted")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("SAFEFLOW_SECRET_KEY", raising=False)
    key = installation_key()
    persisted = installation_key() == key
    assert persisted


@pytest.mark.skipif(os.name != "nt", reason="Windows junction")
def test_credential_junction_is_refused(tmp_path, monkeypatch):
    import _winapi

    from django.core.exceptions import ImproperlyConfigured

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("SAFEFLOW_SECRET_KEY", raising=False)
    profile = private_directory()
    other = tmp_path / "outside"
    other.mkdir()
    _winapi.CreateJunction(str(other), str(profile / "linked.json"))
    with pytest.raises(ImproperlyConfigured, match="regular files"):
        installation_key()
    assert not (profile / "django.key").exists()


def test_opening_the_profile_repairs_directory_and_existing_credential_permissions(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.delenv("SAFEFLOW_SECRET_KEY", raising=False)
    key = installation_key()
    if os.name == "nt":
        assert not (tmp_path / "SafeFlow").exists()
    profile = private_directory()
    saved = profile / "authorization-demo.json"
    saved.write_text("test data", encoding="utf-8")
    targets = (profile, profile / "django.key", saved)
    if os.name == "nt":
        for path in targets:
            subprocess.run(["icacls.exe", str(path), "/grant:r", "*S-1-5-32-545:(RX)"], capture_output=True, check=True)
    else:
        for path in targets:
            path.chmod(0o755 if path.is_dir() else 0o644)

    same_key = installation_key() == key
    assert same_key
    assert saved.read_text(encoding="utf-8") == "test data"
    for index, path in enumerate(targets):
        if os.name == "nt":
            receipt = tmp_path / f"acl-{index}.txt"
            subprocess.run(["icacls.exe", str(path), "/save", str(receipt), "/Q"], capture_output=True, check=True)
            descriptor = receipt.read_text(encoding="utf-16-le").splitlines()[1]
            assert descriptor.startswith("D:P")
            entries = [rule.split(";") for rule in re.findall(r"\(([^()]*)\)", descriptor)]
            assert len(entries) == 3
            assert {rule[-1] for rule in entries} == {"OW", "SY", "BA"}
            assert all(rule[0] == "A" and rule[2] == "FA" for rule in entries)
        else:
            assert path.stat().st_mode & 0o777 == (0o700 if path.is_dir() else 0o600)
