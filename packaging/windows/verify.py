"""Acceptance checks run on the assembled tree before Inno Setup reads it."""

import hashlib
import json
import sys
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def app_files():
    manifest = Path(__file__).with_name("app-files.txt")
    names = [s for s in manifest.read_text(encoding="utf-8").splitlines() if s and not s.startswith("#")]
    for name in names:
        rel = Path(name)
        if rel.anchor or ".." in rel.parts or rel.as_posix() != name:
            raise ValueError(f"Expected a relative repository path: {name}")
    return names


def verify(payload):
    app = payload / "app"
    required = (
        "SafeFlow.exe", "app/VERSION", "app/web/index.html", "app/desktop/__init__.py",
        "python/python.exe", "postgres/bin/postgres.exe", "postgres/bin/initdb.exe",
        "postgres/bin/pg_ctl.exe", "postgres/bin/pg_controldata.exe",
        "postgres/bin/pg_dump.exe", "postgres/bin/pg_restore.exe",
        "postgres/lib/plpgsql.dll", "postgres/share/postgres.bki",
        "postgres/bin/libpq.dll", "python/sitecustomize.py", "python/LICENSE.txt",
        "licenses/frontend.md", "licenses/Visual-Cpp.txt", "licenses/postgresql.txt",
        "licenses/Windows-distribution.txt", "licenses/postgresql-libraries.txt",
        "licenses/InnoSetup.txt", "LICENSE", "NOTICE",
    )
    for name in required:
        if not (payload / name).is_file():
            raise ValueError(f"Missing payload file: {name}")
    expected_app = set(app_files()) | {"VERSION", "web/index.html"}
    actual_app = {p.relative_to(app).as_posix() for p in app.rglob("*")
                  if p.is_file() and not p.is_relative_to(app / "web/assets")}
    if actual_app != expected_app:
        raise ValueError(f"Application payload differs from the allowlist: {sorted(actual_app ^ expected_app)}")
    descriptor = json.loads((app / "artifacts/financial-policy/b179/deployment.json").read_bytes())
    pinned = {"artifacts/financial-policy/b179/model.ubj": descriptor["model_sha256"], **descriptor["source_sha256"]}
    if len(pinned) != 16 or descriptor["model_sha256"] != "164a38371e9becc3cf8b6cdad38e5696f0e6f36e29309ae37e27c91b4128805f":
        raise ValueError("Unexpected B179 deployment descriptor")
    for name, expected in pinned.items():
        if digest(app / name) != expected:
            raise ValueError(f"B179 checksum differs: {name}")

    files = sorted(p for p in payload.rglob("*") if p.is_file())
    forbidden = {".pdb", ".map", ".pyc", ".pyo", ".joblib", ".pem", ".key"}
    roots = [str(p).lower() for p in (Path.home(), Path(__file__).resolve().parents[2])]
    needles = [prefix.replace("\\", sep).encode(codec) for prefix in roots for sep in ("/", "\\") for codec in ("utf-8", "utf-16le")]
    for path in files:
        name = path.relative_to(payload)
        if (path.suffix.lower() in forbidden or path.name == ".env"
                or {"__pycache__", "node_modules", ".git", ".local", "pgdata"}.intersection(name.parts)):
            raise ValueError(f"Unexpected payload file: {name}")
        # Upstream Python's signed stdlib zip contains portable bytecode. Local
        # build paths are checked in every unpacked binary and text file.
        data = path.read_bytes().lower()
        if any(needle in data for needle in needles):
            raise ValueError(f"Local build path in payload file: {name}")
    print(f"Verified {len(files)} payload files, all 16 B179 hashes and local-path exclusions.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve())
