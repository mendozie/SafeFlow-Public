"""Acceptance checks run on the assembled tree before Inno Setup reads it."""

import hashlib
import json
import sys
import zipfile
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def app_files(manifest):
    names = [s for s in manifest.read_text(encoding="utf-8").splitlines() if s and not s.startswith("#")]
    for name in names:
        rel = Path(name)
        if rel.anchor or ".." in rel.parts or rel.as_posix() != name:
            raise ValueError(f"Expected a relative repository path: {name}")
    return names


def verify(payload, source_root=Path(__file__).resolve().parents[2]):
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
    expected_app = set(app_files(source_root / "packaging/windows/app-files.txt")) | {"VERSION", "web/index.html"}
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
    verify_paths(payload, files, source_root)
    print(f"Verified {len(files)} payload files, all 16 B179 hashes and local-path exclusions.")


def path_needles(path):
    normalized = str(path).lower().replace("\\", "/")
    return {normalized.replace("/", sep).encode(codec)
            for sep in ("/", "\\") for codec in ("utf-8", "utf-16le")}


def verify_wheel_members(source_root, members):
    # Only the tagged lock is trusted. Read the member from the same open file
    # whose archive hash was verified, and compare the original, case-sensitive bytes.
    cache = source_root / ".local/desktop-beta1/build/downloads/wheels"
    lock = source_root / "packaging/windows/wheels.lock"
    for line in lock.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        expected, url = line.split()
        wheel = cache / url.rsplit("/", 1)[1]
        with wheel.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Cached checksum differs: {wheel.name}")
            stream.seek(0)
            with zipfile.ZipFile(stream) as archive:
                for member in members.keys() & archive.namelist():
                    if archive.read(member) != members[member].read_bytes():
                        raise ValueError(f"Payload differs from pinned wheel {wheel.name}: {member}")
                    del members[member]
        if not members:
            return
    raise ValueError(f"Local build path outside pinned wheel members: {sorted(members)}")


def verify_paths(payload, files, source_root):
    forbidden = {".pdb", ".map", ".pyc", ".pyo", ".joblib", ".pem", ".key"}
    checkout_paths = path_needles(source_root) | path_needles(Path(__file__).resolve().parents[2])
    home = Path.home()
    home_paths = path_needles(home)
    runner_profile = str(home).replace("/", "\\").lower() == r"c:\users\runneradmin"
    site = payload / "python/Lib/site-packages"
    members = {}
    for path in files:
        name = path.relative_to(payload)
        if (path.suffix.lower() in forbidden or path.name == ".env"
                or {"__pycache__", "node_modules", ".git", ".local", "pgdata"}.intersection(name.parts)):
            raise ValueError(f"Unexpected payload file: {name}")
        # Upstream Python's signed stdlib zip contains portable bytecode. Local
        # build paths are checked in every unpacked binary and text file.
        data = path.read_bytes().lower()
        if any(needle in data for needle in checkout_paths):
            raise ValueError(f"Local build path in payload file: {name}")
        if any(needle in data for needle in home_paths):
            if not runner_profile or not path.is_relative_to(site):
                raise ValueError(f"Local build path in payload file: {name}")
            members[path.relative_to(site).as_posix()] = path
    if members:
        verify_wheel_members(source_root, members)


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve())
