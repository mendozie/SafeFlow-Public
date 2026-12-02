"""Private local state for this user's checkout, outside the source tree."""

import hashlib
import os
import secrets
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.core.exceptions import ImproperlyConfigured

RETIRED_KEY_SHA256 = "0a2e76c6e0ad4d94c398718cda8df832507ec8830864b468d0615710d9da4a46"


def private_directory():
    if os.name == "nt":
        home = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "SafeFlow-Source"
    else:
        home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "SafeFlow"
    if not home.is_absolute():
        raise ValueError("An absolute user data directory is required")
    checkout = os.path.normcase(str(Path(__file__).resolve().parents[1]))
    installation = hashlib.sha256(os.fsencode(checkout)).hexdigest()[:24]
    directory = home / "installations" / installation
    for component in (directory.parent.parent, directory.parent, directory):
        if component.is_symlink() or component.is_junction():
            raise ImproperlyConfigured("SafeFlow profile directories cannot be filesystem links")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "nt":
        from bank.windows_profile import restrict_windows as protect
    else:
        protect = restrict_posix
    protect(directory, 0o700)
    for path in directory.iterdir():
        if path.name == "django.key" or path.suffix.lower() == ".json":
            protect(path, 0o600)
    return directory


def restrict_posix(path, mode):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(path, flags | (os.O_DIRECTORY if mode == 0o700 else 0))
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid() or (mode == 0o600 and not stat.S_ISREG(info.st_mode)):
            raise ImproperlyConfigured("SafeFlow profile credentials must belong to the current user")
        if stat.S_IMODE(info.st_mode) != mode:
            os.fchmod(descriptor, mode)
    finally:
        os.close(descriptor)


def write_private_file(path, content):
    # Publish only complete files, including on simultaneous first starts.
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as pending:
        pending.write(content.encode("utf-8"))
        pending.flush()
        os.fsync(pending.fileno())
        pending.close()
        os.link(pending.name, path)


def validate_signing_key(key):
    fingerprint = hashlib.sha256(key.encode()).hexdigest()
    if fingerprint == RETIRED_KEY_SHA256:
        raise ImproperlyConfigured("Replace the retired signing key before starting SafeFlow")
    if len(key.strip()) < 50:
        raise ImproperlyConfigured(
            "Set a random SAFEFLOW_SECRET_KEY of at least 50 characters or use python -m bank.demo."
        )
    return key


def installation_key():
    if "SAFEFLOW_SECRET_KEY" in os.environ:
        return validate_signing_key(os.environ["SAFEFLOW_SECRET_KEY"])

    path = private_directory() / "django.key"
    if not path.exists():
        try:
            write_private_file(path, secrets.token_urlsafe(48))
        except FileExistsError:
            pass
    return validate_signing_key(path.read_text(encoding="ascii"))
