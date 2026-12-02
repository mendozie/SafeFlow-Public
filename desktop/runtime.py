"""UTF-8 line protocol for the Windows launcher; run from the installed app directory."""

import io
import logging
import os
import queue
import secrets
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from packaging.version import Version

from desktop.postgres import APP_ROLE, DATABASE, Cluster
from desktop.storage import DesktopError, Profile, profile_lock, refuse_link

LOG = logging.getLogger("safeflow.desktop")
DEPLOYMENT = Path("artifacts/financial-policy/b179/deployment.json")


class Stopped(Exception):
    pass


class Commands:
    def __init__(self):
        self.stopped = threading.Event()
        self.answers = queue.Queue()
        self.first_line = True

    def receive(self, line):
        if self.first_line:
            # .NET Framework may prefix its redirected stdin with the UTF-8 BOM.
            line = line.removeprefix("\ufeff")
            self.first_line = False
        line = line.removesuffix("\n").removesuffix("\r")
        if line.startswith("PASSWORD "):
            self.answers.put(line[len("PASSWORD "):])
        elif line == "STOP" or not line:
            self.stopped.set()

    def listen(self):
        def read():
            try:
                if os.name == "nt":
                    # A pending ReadFile on the launcher's pipe can also block
                    # Windows DLL initialization. Read only bytes already waiting.
                    import _winapi
                    import msvcrt

                    handle = msvcrt.get_osfhandle(sys.stdin.fileno())
                    pending = bytearray()
                    while not self.stopped.is_set():
                        available, _ = _winapi.PeekNamedPipe(handle, 0)
                        if not available:
                            self.stopped.wait(0.1)
                            continue
                        pending.extend(os.read(sys.stdin.fileno(), min(available, 4096)))
                        while b"\n" in pending:
                            line, _, pending = pending.partition(b"\n")
                            self.receive(line.decode("utf-8"))
                        if len(pending) > 4096:
                            return
                else:
                    for line in sys.stdin:
                        self.receive(line)
                        if self.stopped.is_set():
                            return
            except (OSError, UnicodeError):
                pass
            finally:
                self.stopped.set()

        threading.Thread(target=read, name="launcher-input", daemon=True).start()

    def check(self):
        if self.stopped.is_set():
            raise Stopped

    def password(self):
        while True:
            self.check()
            try:
                return self.answers.get(timeout=0.1)
            except queue.Empty:
                continue


def send(line):
    try:
        print(line, flush=True)
    except (BrokenPipeError, OSError) as exc:
        raise Stopped from exc


def status(message):
    LOG.info("%s", message)
    send("STATUS " + message)


def configure(app, profile):
    selected = os.environ.get("SAFEFLOW_FINANCIAL_DEPLOYMENT")
    registration = os.environ.get("SAFEFLOW_REGISTRATION_ENABLED", "1")
    for key in list(os.environ):
        if key.upper().startswith(("PG", "SAFEFLOW_")):
            del os.environ[key]
    if selected:
        if (app / selected).resolve() != (app / DEPLOYMENT).resolve():
            raise DesktopError("Выбран неизвестный файл модели B179.")
        os.environ["SAFEFLOW_FINANCIAL_DEPLOYMENT"] = str(app / DEPLOYMENT)
    os.environ.update({
        "DJANGO_SETTINGS_MODULE": "desktop.settings",
        "SAFEFLOW_SECRET_KEY": profile.values["django"], "SAFEFLOW_DATABASE": DATABASE,
        "PGUSER": APP_ROLE, "PGPASSWORD": profile.values["user"],
        "SAFEFLOW_REGISTRATION_ENABLED": registration,
        "SAFEFLOW_DESKTOP_DATA": str(profile.root),
    })


def check_version(saved, current):
    new = Version(current)
    if saved and Version(saved) > new:
        raise DesktopError("База создана более новой версией SafeFlow. Откройте её в этой или более новой версии.")
    return bool(saved and Version(saved) < new)


def prepare_database(profile, cluster, version, commands):
    from django.contrib.auth import get_user_model
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError
    from django.core.management import call_command
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    upgraded = check_version(profile.values.get("version"), version)
    cluster.ensure_database()
    executor = MigrationExecutor(connection)
    pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
    if upgraded or (pending and profile.values.get("version")):
        status("Сохраняем резервную копию базы.")
        cluster.backup()
    commands.check()
    if pending:
        status("Готовим таблицы банка.")
        call_command("migrate", interactive=False, verbosity=0, stdout=io.StringIO())
    commands.check()
    User = get_user_model()
    if not User.objects.filter(username="demo").exists():
        if profile.values.get("version"):
            raise DesktopError("В сохранённой базе отсутствует пользователь demo. Проверьте данные SafeFlow.")
        while True:
            send("PASSWORD")
            password = commands.password()
            try:
                if len(password) > 128:
                    raise ValidationError("length")
                validate_password(password, User(username="demo"))
            except ValidationError:
                status("Используйте 10–128 символов. Избегайте простых паролей, имени demo и паролей из одних цифр.")
                continue
            break
        passwords = {"SAFEFLOW_SEED_PASSWORD_" + name: secrets.token_urlsafe(36)
                     for name in ("ALICE", "BOB", "ANALYST", "RESEARCHER")}
        passwords["SAFEFLOW_SEED_PASSWORD_DEMO"] = password
        status("Создаём учебные счета.")
        try:
            os.environ.update(passwords)
            call_command("seed_demo", verbosity=0, stdout=io.StringIO())
        finally:
            for key in passwords:
                os.environ.pop(key, None)
    if profile.values.get("version") != version:
        profile.values["version"] = version
        profile.save()


def run(app, pg_bin, root, web_root, version):
    import django
    from django.core.wsgi import get_wsgi_application
    from django.db import connections

    from desktop import web, worker

    commands = Commands()
    commands.listen()
    with profile_lock(root):
        logs = root / "logs"
        refuse_link(logs)
        logs.mkdir(exist_ok=True, mode=0o700)
        logfile = logs / "desktop.log"
        refuse_link(logfile)
        handler = RotatingFileHandler(logfile, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOG.setLevel(logging.INFO)
        LOG.addHandler(handler)
        try:
            commands.check()
            status("Проверяем профиль и версию SafeFlow.")
            profile = Profile.open(root)
            check_version(profile.values.get("version"), version)
            configure(app, profile)
            cluster = Cluster(profile, pg_bin)
            status("Открываем локальную базу.")
            with cluster.running():
                os.environ["PGPORT"] = str(cluster.port)
                django.setup()
                try:
                    commands.check()
                    prepare_database(profile, cluster, version, commands)
                    status("Проверяем профиль детектора.")
                    from bank.financial_deployment import deployment_policy

                    deployment_policy()
                    commands.check()
                    status("Запускаем фоновую обработку и веб-интерфейс.")
                    with worker.running() as consumer, web.running(get_wsgi_application(), web_root) as (url, http):
                        commands.check()
                        LOG.info("Стенд готов.")
                        send("READY " + url)
                        while not commands.stopped.wait(0.5):
                            if not consumer.is_alive() or not http.is_alive():
                                raise DesktopError("Остановился внутренний сервис SafeFlow. Перезапустите стенд.")
                finally:
                    connections.close_all()
            LOG.info("Стенд остановлен.")
        except Stopped:
            LOG.info("Запуск или работа завершены по запросу.")
            raise
        except Exception as exc:
            # A database exception may contain SQL parameters. Retain the operating
            # stage and error class; disclose only messages authored for the launcher.
            import traceback

            location = traceback.extract_tb(exc.__traceback__)[-1]
            LOG.error("%s (%s:%d): %s", type(exc).__name__, Path(location.filename).name, location.lineno,
                      str(exc) if isinstance(exc, DesktopError) else "Сбой операции.")
            raise
        finally:
            LOG.removeHandler(handler)
            handler.close()


def main(app=None, pg_bin=None, root=None, web_root=None, version=None):
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    try:
        app = app or Path(__file__).resolve().parents[1]
        pg_bin = pg_bin or app.parent / "postgres" / "bin"
        root = root or Path(os.environ["LOCALAPPDATA"]) / "SafeFlow"
        web_root = web_root or app / "web"
        version = version or (app / "VERSION").read_text(encoding="utf-8-sig").strip()
        run(app, pg_bin, root, web_root, version)
    except Stopped:
        return 0
    except Exception as exc:
        description = str(exc) if isinstance(exc, DesktopError) else "Не удалось открыть стенд. Проверьте журнал SafeFlow."
        try:
            send("ERROR " + description)
        except Stopped:
            pass
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
