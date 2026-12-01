from hashlib import sha256

import pytest

from scripts.phase4.verify_bpf_evidence import registrations, source_status


@pytest.mark.parametrize(
    ("registered", "files"),
    [
        ([], []),
        (["BPF01"], ["BPF01"]),
        (["BPF01", "BPF01"], ["BPF01", "BPF02"]),
        (["BPF01", "BPF02"], ["BPF01"]),
        (["BPF01", "BPF02"], ["BPF01", "BPF02", "BPF03"]),
    ],
)
def test_incomplete_or_unaccounted_packets_cannot_pass_verification(registered, files):
    inventory = {
        "registrations": [{"packet": p} for p in registered],
        "files": [{"packet": p} for p in files],
    }
    with pytest.raises(ValueError, match="BPF01 and BPF02"):
        registrations(inventory)


def test_current_file_only_counts_if_its_executed_bytes_can_be_verified():
    original, executed = b"abc\n", b"abc\r\n"
    pin = {
        "git_blob_sha256": sha256(original).hexdigest(),
        "git_blob_size_bytes": len(original),
        "original_executed_raw_sha256": sha256(executed).hexdigest(),
        "original_executed_size_bytes": len(executed),
        "byte_transform": "lf_to_crlf",
    }
    assert source_status(pin, None) == "missing"
    assert source_status(pin, b"updated\n") == "changed"
    assert source_status(pin, original) == "exact"
    assert source_status(pin, executed) == "exact"
    with pytest.raises(ValueError):
        source_status({**pin, "byte_transform": "identity"}, original)
