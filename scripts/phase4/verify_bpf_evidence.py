"""Verify the BPF01/BPF02 evidence available in a public Git revision."""

import json
import subprocess
from collections import Counter
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = "docs/phase4"


def registrations(provenance):
    records = provenance["registrations"]
    packets = sorted(record["packet"] for record in records)
    if packets != ["BPF01", "BPF02"] or {item["packet"] for item in provenance["files"]} != set(packets):
        raise ValueError("Expected one registration each for BPF01 and BPF02 and files for exactly those packets")
    return records


def source_status(pin, blob):
    if blob is None:
        return "missing"
    raw_pin = (pin["original_executed_raw_sha256"], pin["original_executed_size_bytes"])
    current = (sha256(blob).hexdigest(), len(blob))
    if current == raw_pin:
        return "exact"
    if current != (pin["git_blob_sha256"], pin["git_blob_size_bytes"]):
        return "changed"
    if pin["byte_transform"] == "lf_to_crlf" and b"\r" not in blob:
        blob = blob.replace(b"\n", b"\r\n")
    elif pin["byte_transform"] != "identity":
        raise ValueError("Invalid byte transform for historical blob")
    if (sha256(blob).hexdigest(), len(blob)) != raw_pin:
        raise ValueError("Reconstructed content differs from the executed-byte pin")
    return "exact"


def main():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT)

    revision = git("rev-parse", "--verify", "HEAD").decode("ascii").strip()
    paths = set(git("ls-tree", "-r", "--name-only", "-z", revision).decode("utf-8").split("\0"))

    def read(path):
        return git("cat-file", "blob", f"{revision}:{path}")

    provenance = json.loads(read(f"{DOCS}/BANK_FEASIBILITY_SOURCE_PROVENANCE.json"))
    for record in registrations(provenance):
        raw = read(record["logical_path"])
        if sha256(raw).hexdigest() != record["original_registration_raw_sha256"]:
            raise ValueError(f"Registration digest mismatch: {record['logical_path']}")
        registration = json.loads(raw)
        if registration["registration"] != record["packet"]:
            raise ValueError(f"Wrong registration for {record['packet']}")
        expected = {**registration["source_sha256"], registration["protocol"]: registration["protocol_sha256"]}
        entries = [item for item in provenance["files"] if item["packet"] == record["packet"]]
        listed = {item["logical_path"]: item["original_executed_raw_sha256"] for item in entries}
        if listed != expected or len(entries) != len(expected):
            raise ValueError(f"Source and protocol pins differ from {record['packet']} registration")
        counts = Counter()
        for item in entries:
            path = item["logical_path"]
            status = source_status(item, read(path) if path in paths else None)
            counts[status] += 1
        print(
            f"{record['packet']} registration verified ({len(entries)} pins). "
            f"Exact {counts['exact']}, changed {counts['changed']}, missing {counts['missing']}."
        )
    print(f"Checked public revision {revision}. No experiment was run.")


if __name__ == "__main__":
    main()
