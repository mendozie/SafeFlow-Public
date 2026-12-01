"""Own one PostgreSQL 18 cluster. Never stop a server identified only by a port or PID."""

import os
import re
import secrets
import socket
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import psutil
import psycopg
from psycopg import sql

from desktop.storage import DesktopError, refuse_link

ADMIN = "safeflow_owner"
APP_ROLE = "safeflow_app"
DATABASE = "safeflow_desktop"


def child_environment():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("PG", "SAFEFLOW_"))} | {
        "LC_ALL": "C", "LANG": "C",
    }


class Cluster:
    def __init__(self, profile, binaries):
        self.profile = profile
        self.bin = binaries
        self.data = profile.root / "pgdata"
        self.port = None

    def command(self, name, *args, timeout=90, env=None, capture=False, check=True):
        binary = self.bin / (name + (".exe" if os.name == "nt" else ""))
        result = subprocess.run(
            [binary, *args], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env=env or child_environment(), timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if check and result.returncode:
            raise DesktopError(f"PostgreSQL: команда {name} завершилась с кодом {result.returncode}.")
        return result

    def prepare(self):
        owner = self.profile.values["owner"]
        if not self.data.exists():
            stage = Path(tempfile.mkdtemp(prefix="pg-init-", dir=self.profile.root))
            # initdb requires a filename. Only this profile owns the temporary file;
            # truncating it on the next launch also recovers an interrupted initdb.
            credential = self.profile.root / "initdb.pw"
            refuse_link(credential)
            try:
                fd = os.open(credential, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write((self.profile.values["admin"] + "\n").encode())
                self.command(
                    "initdb", "-D", stage, "-U", ADMIN, "-A", "scram-sha-256", "-E", "UTF8", "--locale=C",
                    "--pwfile", credential,
                )
            finally:
                credential.unlink(missing_ok=True)
            (stage / "desktop-owner").write_text(owner, encoding="ascii")
            stage.rename(self.data)
        marker = self.data / "desktop-owner"
        refuse_link(marker)
        if not marker.is_file() or marker.read_text(encoding="ascii") != owner:
            raise DesktopError("Идентификатор каталога базы не совпал с профилем SafeFlow.")
        if (self.data / "PG_VERSION").read_text(encoding="ascii").strip() != "18":
            raise DesktopError("Для этой версии SafeFlow требуется каталог PostgreSQL 18.")
        control = self.command("pg_controldata", "-D", self.data, capture=True).stdout
        match = re.search(rb"(?m)^Database system identifier:\s*(\d+)\s*$", control)
        cluster_id = match.group(1).decode() if match else None
        if not cluster_id or self.profile.values.get("cluster_id", cluster_id) != cluster_id:
            raise DesktopError("Не удалось подтвердить принадлежность базы этому профилю.")
        if "cluster_id" not in self.profile.values:
            self.profile.values["cluster_id"] = cluster_id
            self.profile.save()

    def connect(self):
        return psycopg.connect(
            host="127.0.0.1", port=self.port, dbname="postgres", user=ADMIN, password=self.profile.values["admin"],
            connect_timeout=3, autocommit=True,
        )

    def matches_directory(self, raw):
        # PostgreSQL's Windows tools can report an OS path in the ANSI code
        # page even for a UTF-8 database. Compare only fully decoded paths.
        for encoding in (("utf-8", "mbcs") if os.name == "nt" else ("utf-8",)):
            try:
                if Path(raw.decode(encoding)).resolve() == self.data.resolve():
                    return True
            except UnicodeDecodeError:
                continue
        return False

    def verify(self, conn):
        directory, identity, interfaces, owner = conn.execute(
            "SELECT pg_catalog.textsend(current_setting('data_directory')), system_identifier::text, "
            "current_setting('listen_addresses'), current_user FROM pg_control_system()"
        ).fetchone()
        if (
            not self.matches_directory(directory)
            or identity != self.profile.values["cluster_id"]
            or interfaces != "127.0.0.1"
            or owner != ADMIN
        ):
            raise DesktopError("Сервер базы не принадлежит этому профилю SafeFlow.")

    def stop_started_server(self):
        # Authentication can fail during startup. Check the actual process before
        # signalling the server: a stale PID alone identifies no specific cluster.
        pidfile = self.data / "postmaster.pid"
        if not pidfile.exists():
            return
        fields = pidfile.read_bytes().splitlines()
        try:
            process = psutil.Process(int(fields[0]))
            binary = self.bin / ("postgres.exe" if os.name == "nt" else "postgres")
            args = process.cmdline()
            owned = (
                self.matches_directory(fields[1])
                and abs(process.create_time() - int(fields[2])) < 30
                and int(fields[3]) == self.port
                and Path(process.exe()).samefile(binary)
                and "-D" in args
                and Path(args[args.index("-D") + 1]).resolve() == self.data.resolve()
            )
        except psutil.NoSuchProcess:
            return
        except (IndexError, ValueError, OSError, psutil.AccessDenied):
            owned = False
        if not owned:
            raise DesktopError("Не удалось подтвердить процесс PostgreSQL для остановки. Проверьте журнал базы.")
        self.command("pg_ctl", "-D", self.data, "-m", "fast", "-w", "-t", "45", "stop")

    @contextmanager
    def running(self):
        self.prepare()
        status = self.command("pg_ctl", "-D", self.data, "status", check=False)
        if status.returncode == 0:
            self.port = int((self.data / "postmaster.pid").read_bytes().splitlines()[3])
            # Only take ownership of an already running cluster after server-side
            # identity verification with this profile's administrative credential.
            with self.connect() as conn:
                self.verify(conn)
        elif status.returncode == 3:
            with socket.socket() as available:
                available.bind(("127.0.0.1", 0))
                self.port = available.getsockname()[1]
            args = f"-h 127.0.0.1 -p {self.port} -c log_statement=none -c log_min_error_statement=panic"
            logfile = self.profile.root / "logs" / "postgres.log"
            refuse_link(logfile)
            try:
                self.command("pg_ctl", "-D", self.data, "-o", args, "-l", logfile, "-w", "-t", "45", "start")
                with self.connect() as conn:
                    self.verify(conn)
            except BaseException:
                self.stop_started_server()
                raise
        else:
            raise DesktopError("Не удалось определить состояние сохранённой базы.")
        try:
            yield
        finally:
            self.stop_started_server()

    def ensure_database(self):
        with self.connect() as conn:
            role = conn.execute(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolcanlogin "
                "FROM pg_roles WHERE rolname=%s", (APP_ROLE,),
            ).fetchone()
            if role is None:
                verifier = conn.pgconn.encrypt_password(
                    self.profile.values["user"].encode(), APP_ROLE.encode(), b"scram-sha-256",
                ).decode()
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    sql.Identifier(APP_ROLE), sql.Literal(verifier),
                ))
            elif role != (False, False, False, False, False, True):
                raise DesktopError("У роли приложения неожиданные права. Запуск остановлен.")
            row = conn.execute(
                "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname=%s", (DATABASE,),
            ).fetchone()
            if row is None:
                conn.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(DATABASE), sql.Identifier(APP_ROLE)))
            elif row != (APP_ROLE,):
                raise DesktopError("Владелец базы приложения не совпадает с профилем.")

    def backup(self):
        backups = self.profile.root / "backups"
        backups.mkdir(mode=0o700, exist_ok=True)
        from datetime import UTC, datetime

        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(4)
        pending = backups / (stamp + ".partial")
        env = child_environment() | {"PGPASSWORD": self.profile.values["user"]}
        self.command(
            "pg_dump", "--no-password", "-h", "127.0.0.1", "-p", str(self.port),
            "-U", APP_ROLE, "-d", DATABASE, "-Fc", "-f", pending, env=env, timeout=1800,
        )
        self.command("pg_restore", "--list", pending, timeout=1800)
        pending.rename(backups / (stamp + ".dump"))
