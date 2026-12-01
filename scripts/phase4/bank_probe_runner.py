"""Explicit, fresh-only PostgreSQL runner for registered bank probes."""

import json
import ntpath
import os
import re
from contextvars import ContextVar
from pathlib import Path, PureWindowsPath
from types import MappingProxyType

LABEL_MODES = {
    "bank.test_login_context.BankLoginContextTests": "bank-native",
    "bank.test_password.PasswordTests": "bank-native",
    "bank.tests.TransferTests": "bank-native",
    "bank.test_financial_payments.FinancialPaymentTests": "bank-native",
    "bank.test_ato_manual_contract.BankAtoManualContractTests": "bank-native",
    "bank.test_bank_feasibility_contract.BankFeasibilityContractTests": "bank-native",
    "bank.test_bank_receiver_admission.BankReceiverAdmissionTests": "receiver",
}
PREFIXES = {"bank-native": "safeflow_bank_feasibility", "receiver": "safeflow_receiver_admission"}
_active_probe = ContextVar("active_bank_probe", default=None)


class ProbeCaseGuardMixin:
    """Reject cached enabled probe classes before database discovery/setup."""

    def __init__(self, *args, **kwargs):
        if getattr(self, "probe_enabled", False):
            self.require_probe_case_context()
        super().__init__(*args, **kwargs)


def _directory(value):
    if type(value) is not str or not PureWindowsPath(value).is_absolute() or ".." in PureWindowsPath(value).parts:
        raise ValueError("absolute_owned_postgres_data_required")
    return ntpath.normcase(ntpath.normpath(value))


def validate_probe_config(config, environ, configured, mode):
    """Validate exact private scope without opening any database."""
    if (
        mode not in PREFIXES
        or type(config) is not dict
        or set(config) != {"database", "test_database", "postgres_data"}
    ):
        raise ValueError("explicit_bank_probe_config_required")
    database, test_database = config["database"], config["test_database"]
    if (
        type(database) is not str
        or not re.fullmatch(PREFIXES[mode] + r"_[a-z0-9_]+", database)
        or len(database) > 58
        or test_database != "test_" + database
        or environ.get("SAFEFLOW_DATABASE") != database
        or environ.get("SAFEFLOW_TEST_DATABASE") != test_database
        or any(environ.get(key) for key in ("PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS"))
        or configured.get("ENGINE") != "django.db.backends.postgresql"
        or configured.get("HOST") not in ("127.0.0.1", "localhost")
        or configured.get("NAME") != database
        or not str(configured.get("PORT", "")).isdigit()
        or not 1 <= int(configured["PORT"]) <= 65535
    ):
        raise ValueError("bank_probe_database_scope_mismatch")
    options, test = configured.get("OPTIONS", {}), configured.get("TEST", {})
    if (
        type(options) is not dict
        or set(options) - {"connect_timeout"}
        or type(test) is not dict
        or test.get("NAME") != test_database
        or any(test.get(key) is not None for key in ("MIRROR", "CHARSET", "TEMPLATE", "COLLATION"))
        or test.get("MIGRATE", True) is not True
    ):
        raise ValueError("unsupported_bank_probe_database_options")
    return MappingProxyType(
        {
            "mode": mode,
            "database": database,
            "test_database": test_database,
            "postgres_data": _directory(config["postgres_data"]),
            "host": configured["HOST"],
            "port": str(configured["PORT"]),
        }
    )


def verify_fresh_cluster(cursor, metadata):
    """Maintenance connection only: verify owned cluster and reject either name."""
    cursor.execute("SHOW data_directory")
    if _directory(cursor.fetchone()[0]) != metadata["postgres_data"]:
        raise ValueError("bank_probe_postgres_data_mismatch")
    cursor.execute(
        "SELECT datname FROM pg_database WHERE datname IN (%s, %s)",
        (metadata["database"], metadata["test_database"]),
    )
    if cursor.fetchall():
        raise ValueError("bank_probe_database_already_exists")


def safe_creation_class(base_class, maintenance, metadata):
    """Subclass Django 6.1.1 PostgreSQL creation on one owned connection only.

    Deliberately bypass _execute_create_test_db and its autoclobber chain.
    PostgreSQL CREATE DATABASE arbitrates races; every error propagates unchanged.
    """

    class FreshOnlyCreation(base_class):
        _probe_created = False

        def _nodb_cursor(self):
            # Never use Django's fallback from postgres to an arbitrary/base DB.
            return maintenance.cursor()

        def _create_test_db(self, verbosity, autoclobber, keepdb=False):
            if keepdb:
                raise ValueError("bank_probe_keepdb_forbidden")
            name = self._get_test_db_name()
            if name != metadata["test_database"] or self._probe_created:
                raise ValueError("bank_probe_create_scope_mismatch")
            with self._nodb_cursor() as cursor:
                cursor.execute("CREATE DATABASE " + self.connection.ops.quote_name(name))
            self._probe_created = True
            return name

        def clone_test_db(self, *args, **kwargs):
            raise ValueError("bank_probe_clone_forbidden")

        def _destroy_test_db(self, test_database_name, verbosity):
            if not self._probe_created or test_database_name != metadata["test_database"]:
                raise ValueError("bank_probe_database_not_owned")
            super()._destroy_test_db(test_database_name, verbosity)
            self._probe_created = False

    return FreshOnlyCreation


def require_probe_context(mode, configured):
    """Discovery gate required by each opt-in probe before Django database setup."""
    active = _active_probe.get()
    if active is None:
        raise ValueError("active_bank_probe_runner_required")
    config = {key: active[key] for key in ("database", "test_database", "postgres_data")}
    checked = validate_probe_config(config, os.environ, configured, mode)
    if dict(checked) != dict(active):
        raise ValueError("active_bank_probe_context_mismatch")
    return checked


def _runner_class(discover_runner, creation_class, connections, version):
    """Lazy Django integration; injected bases let literal tests exercise ordering."""

    class BankProbeRunner(discover_runner):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            if version != "6.1.1":
                raise ValueError("bank_probe_runner_requires_django_6_1_1")
            if self.keepdb or self.parallel or kwargs.get("reuse_db"):
                raise ValueError("bank_probe_keepdb_parallel_reuse_forbidden")
            self.interactive = False

        def run_tests(self, test_labels, **kwargs):
            labels = list(test_labels or ())
            if len(labels) != 1 or labels[0] not in LABEL_MODES:
                raise ValueError("one_explicit_bank_probe_class_label_required")
            if _active_probe.get() is not None:
                raise ValueError("nested_bank_probe_runner_forbidden")
            config_path = os.environ.get("SAFEFLOW_PROBE_CONFIG")
            if not config_path:
                raise ValueError("private_bank_probe_config_required")
            config = json.loads(Path(config_path).read_text(encoding="utf-8"))
            owned = connections["default"]
            metadata = validate_probe_config(config, os.environ, owned.settings_dict, LABEL_MODES[labels[0]])
            if not Path(metadata["postgres_data"]).is_dir():
                raise ValueError("owned_postgres_data_directory_missing")
            maintenance = owned.copy(alias="bank_probe_maintenance")
            maintenance.settings_dict["NAME"] = "postgres"
            original = owned.creation
            token = None
            try:
                with maintenance.cursor() as cursor:
                    verify_fresh_cluster(cursor, metadata)
                owned.creation = safe_creation_class(creation_class, maintenance, metadata)(owned)
                # Active before super.run_tests -> build_suite -> opt-in discovery.
                token = _active_probe.set(metadata)
                return super().run_tests(labels, **kwargs)
            finally:
                if token is not None:
                    _active_probe.reset(token)
                owned.creation = original
                maintenance.close()

        def setup_databases(self, **kwargs):
            aliases = kwargs.get("aliases")
            if aliases is None or set(aliases) != {"default"} or _active_probe.get() is None:
                raise ValueError("bank_probe_only_default_database_allowed")
            return super().setup_databases(**kwargs)

    return BankProbeRunner


def __getattr__(name):
    if name != "BankProbeRunner":
        raise AttributeError(name)
    import django
    from django.db import connections
    from django.db.backends.postgresql.creation import DatabaseCreation
    from django.test.runner import DiscoverRunner

    return _runner_class(DiscoverRunner, DatabaseCreation, connections, django.get_version())
