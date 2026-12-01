"""Per-user credentials and the lock shared by every installed desktop version."""

import ctypes
import json
import os
import secrets
import tempfile
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path


class DesktopError(Exception):
    """A message written for the launcher. Never include captured subprocess output."""


def refuse_link(path):
    if path.is_symlink() or path.is_junction():
        raise DesktopError("В каталоге данных обнаружена ссылка. Проверьте расположение данных SafeFlow.")


@contextmanager
def profile_lock(root):
    refuse_link(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "desktop.lock"
    refuse_link(path)
    with path.open("a+b") as lock:
        lock.seek(0, 2)
        if not lock.tell():
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise DesktopError("Этот профиль SafeFlow уже открыт в другом процессе.") from exc
        yield


class Blob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.c_void_p)]


def protect(data, *, decrypt=False):
    # Windows DPAPI ties the encrypted profile to the current Windows user.
    if os.name != "nt":
        return data
    buf = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.addressof(buf))
    dest = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not operation(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dest)):
        raise DesktopError("Windows не удалось открыть или сохранить защищённый профиль SafeFlow.")
    try:
        return ctypes.string_at(dest.data, dest.length)
    finally:
        ctypes.WinDLL("kernel32").LocalFree(ctypes.c_void_p(dest.data))


class Profile:
    def __init__(self, root, values):
        self.root = root
        self.values = values

    @classmethod
    def open(cls, root):
        path, data = root / "profile.dat", root / "pgdata"
        for item in (path, data, root / "backups", root / "logs"):
            refuse_link(item)
        if path.exists():
            try:
                values = json.loads(protect(path.read_bytes(), decrypt=True))
                if values["format"] != 1 or any(
                    not isinstance(values[key], str) or not values[key] for key in ("owner", "admin", "user", "django")
                ):
                    raise ValueError
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise DesktopError("Файл профиля повреждён. Для восстановления сохраните каталог данных.") from exc
            if values.get("cluster_id") and not data.is_dir():
                raise DesktopError("Каталог сохранённой базы отсутствует. Проверьте данные SafeFlow.")
            return cls(root, values)
        if any(p.name not in {"desktop.lock", "logs", "b179.enabled"} for p in root.iterdir()):
            raise DesktopError("В каталоге есть данные без профиля SafeFlow. Для их защиты запуск остановлен.")
        values = {key: secrets.token_urlsafe(48) for key in ("owner", "admin", "user", "django")}
        profile = cls(root, {"format": 1, **values})
        profile.save()
        return profile

    def save(self):
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False) as pending:
            try:
                pending.write(protect(json.dumps(self.values).encode()))
                pending.flush()
                os.fsync(pending.fileno())
                pending.close()
                os.replace(pending.name, self.root / "profile.dat")
            finally:
                Path(pending.name).unlink(missing_ok=True)
