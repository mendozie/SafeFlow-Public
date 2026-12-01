"""Literal no-server safety checks for fresh-only Django bank probes."""

import copy
import json
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from scripts.phase4 import bank_probe_runner as probe


def fixture(mode="receiver"):
    prefix = "safeflow_receiver_admission" if mode == "receiver" else "safeflow_bank_feasibility"
    config = {
        "database": prefix + "_bpf03",
        "test_database": "test_" + prefix + "_bpf03",
        "postgres_data": "H:/Owned/pgdata",
    }
    environment = {"SAFEFLOW_DATABASE": config["database"], "SAFEFLOW_TEST_DATABASE": config["test_database"]}
    configured = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": config["database"],
        "HOST": "127.0.0.1",
        "PORT": "55432",
        "OPTIONS": {"connect_timeout": 5},
        "TEST": {"NAME": config["test_database"], "MIRROR": None, "CHARSET": None, "TEMPLATE": None, "COLLATION": None},
    }
    return config, environment, configured


class Collision(Exception):
    pass


class FakeCursor:
    def __init__(self, names=(), directory="h:\\owned\\pgdata", collide=False):
        self.names = set(names)
        self.directory = directory
        self.collide = collide
        self.statements = []
        self.answer = None

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        if sql == "SHOW data_directory":
            self.answer = [(self.directory,)]
        elif sql.startswith("SELECT datname"):
            self.answer = [(name,) for name in self.names if name in params]
        elif sql.startswith("CREATE DATABASE"):
            name = sql.split('"')[1]
            if self.collide or name in self.names:
                self.names.add(name)
                raise Collision("concurrent database exists")
            self.names.add(name)
        elif sql.startswith("DROP"):
            raise AssertionError("destructive fallback reached")
        else:
            raise AssertionError(sql)

    def fetchone(self):
        return self.answer[0]

    def fetchall(self):
        return self.answer


class FakeMaintenance:
    def __init__(self, cursor):
        self.observed = cursor
        self.settings_dict = {"NAME": "original-base"}
        self.closed = False

    @contextmanager
    def cursor(self):
        if self.settings_dict["NAME"] != "postgres" and getattr(self, "runner_owned", False):
            raise AssertionError("base database connection attempted")
        yield self.observed

    def close(self):
        self.closed = True


class FakeCreation:
    def __init__(self, connection):
        self.connection = connection

    def _get_test_db_name(self):
        return self.connection.settings_dict["TEST"]["NAME"]

    def _destroy_test_db(self, name, verbosity):
        self.connection.destroyed.append(name)

    def _execute_create_test_db(self, *args):
        raise AssertionError("Django autoclobber helper must never run")


class FakeConnection:
    def __init__(self, configured):
        self.settings_dict = configured
        self.ops = self
        self.destroyed = []
        self.creation = object()

    def copy(self, alias):
        self.maintenance.alias = alias
        self.maintenance.runner_owned = True
        self.maintenance.settings_dict = copy.deepcopy(self.settings_dict)
        return self.maintenance

    def quote_name(self, name):
        return '"' + name + '"'


class BankProbeRunnerSafetyTests(unittest.TestCase):
    def test_manual_ato_exact_class_uses_existing_native_scope(self):
        label = "bank.test_ato_manual_contract.BankAtoManualContractTests"
        self.assertEqual(probe.LABEL_MODES.get(label), "bank-native")
        self.assertNotIn("bank.test_ato_manual_contract", probe.LABEL_MODES)
        self.assertNotIn(label + ".test_manual_parity", probe.LABEL_MODES)
        config, environment, configured = fixture("bank-native")
        metadata = probe.validate_probe_config(config, environment, configured, probe.LABEL_MODES[label])
        self.assertEqual(metadata["database"], config["database"])
        self.assertEqual(metadata["test_database"], config["test_database"])

    def metadata(self):
        config, environment, configured = fixture()
        return probe.validate_probe_config(config, environment, configured, "receiver"), configured

    def test_valid_fresh_cluster_and_plain_create(self):
        metadata, configured = self.metadata()
        cursor = FakeCursor()
        probe.verify_fresh_cluster(cursor, metadata)
        creation = probe.safe_creation_class(FakeCreation, FakeMaintenance(cursor), metadata)(
            FakeConnection(configured)
        )
        self.assertEqual(creation._create_test_db(0, autoclobber=True), metadata["test_database"])
        self.assertEqual(cursor.names, {metadata["test_database"]})
        self.assertEqual(
            [sql for sql, _ in cursor.statements if sql.startswith("CREATE")],
            ['CREATE DATABASE "' + metadata["test_database"] + '"'],
        )

    def test_preexisting_base_or_test_database_is_unchanged(self):
        metadata, _ = self.metadata()
        for name in (metadata["database"], metadata["test_database"]):
            cursor = FakeCursor(names=[name, "unrelated-user-db"])
            before = set(cursor.names)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "already_exists"):
                probe.verify_fresh_cluster(cursor, metadata)
            self.assertEqual(cursor.names, before)
            self.assertFalse(any(sql.startswith(("CREATE", "DROP")) for sql, _ in cursor.statements))

    def test_create_race_collision_propagates_without_drop_or_retry(self):
        metadata, configured = self.metadata()
        cursor = FakeCursor()
        probe.verify_fresh_cluster(cursor, metadata)
        cursor.collide = True
        connection = FakeConnection(configured)
        creation = probe.safe_creation_class(FakeCreation, FakeMaintenance(cursor), metadata)(connection)
        with self.assertRaises(Collision):
            creation._create_test_db(0, autoclobber=True)
        self.assertEqual(cursor.names, {metadata["test_database"]})
        self.assertEqual(sum(sql.startswith("CREATE") for sql, _ in cursor.statements), 1)
        with self.assertRaisesRegex(ValueError, "not_owned"):
            creation._destroy_test_db(metadata["test_database"], 0)
        self.assertEqual(connection.destroyed, [])

    def test_wrong_cluster_directory_is_rejected_before_catalog_or_create(self):
        metadata, _ = self.metadata()
        cursor = FakeCursor(directory="H:/SomeoneElse/pgdata")
        with self.assertRaisesRegex(ValueError, "postgres_data_mismatch"):
            probe.verify_fresh_cluster(cursor, metadata)
        self.assertEqual(cursor.statements, [("SHOW data_directory", None)])

    def test_private_config_scope_env_host_and_connection_options_are_exact(self):
        config, environment, configured = fixture()
        cases = [
            ({**config, "database": "safeflow_product"}, environment, configured, "receiver"),
            (config, {**environment, "SAFEFLOW_TEST_DATABASE": "test_other"}, configured, "receiver"),
            (config, environment, {**configured, "HOST": "example.com"}, "receiver"),
            (config, environment, {**configured, "OPTIONS": {"service": "remote"}}, "receiver"),
            (config, {**environment, "PGHOSTADDR": "203.0.113.1"}, configured, "receiver"),
            (
                config,
                environment,
                {**configured, "TEST": {"NAME": config["test_database"], "TEMPLATE": "user_db"}},
                "receiver",
            ),
            ({**config, "postgres_data": "../pgdata"}, environment, configured, "receiver"),
            ({**config, "private_extra": True}, environment, configured, "receiver"),
            (config, environment, configured, "bank-native"),
        ]
        for args in cases:
            with self.subTest(args=args), self.assertRaises(ValueError):
                probe.validate_probe_config(*args)
        self.assertEqual(probe.validate_probe_config(*fixture("bank-native"), "bank-native")["mode"], "bank-native")

    def test_ordinary_discovery_has_no_active_runner_context(self):
        _, _, configured = fixture()
        with self.assertRaisesRegex(ValueError, "active_bank_probe_runner_required"):
            probe.require_probe_context("receiver", configured)

    def test_cached_probe_class_cannot_be_loaded_after_runner_context_is_reset(self):
        config, environment, configured = fixture()
        metadata = probe.validate_probe_config(config, environment, configured, "receiver")

        class CachedProbeCase(probe.ProbeCaseGuardMixin, unittest.TestCase):
            probe_enabled = True

            def require_probe_case_context(self):
                return probe.require_probe_context("receiver", configured)

            def test_literal_case(self):
                pass

        loader = unittest.TestLoader()
        with patch.dict(os.environ, environment, clear=True):
            token = probe._active_probe.set(metadata)
            try:
                # Selected runner may construct/discover the enabled test case.
                self.assertIsInstance(CachedProbeCase("test_literal_case"), CachedProbeCase)
                self.assertEqual(loader.loadTestsFromTestCase(CachedProbeCase).countTestCases(), 1)
            finally:
                probe._active_probe.reset(token)
            # Same cached class, as loaded by standard DiscoverRunner's loader.
            with self.assertRaisesRegex(ValueError, "active_bank_probe_runner_required"):
                loader.loadTestsFromTestCase(CachedProbeCase)

    def test_disabled_probe_case_does_not_require_active_context(self):
        class DisabledProbeCase(probe.ProbeCaseGuardMixin, unittest.TestCase):
            probe_enabled = False

            def require_probe_case_context(self):
                raise AssertionError("disabled probe must not require DB or runner")

            def test_literal_case(self):
                pass

        self.assertEqual(unittest.TestLoader().loadTestsFromTestCase(DisabledProbeCase).countTestCases(), 1)

    def test_creation_rejects_keepdb_clone_and_unowned_teardown(self):
        metadata, configured = self.metadata()
        connection = FakeConnection(configured)
        cursor = FakeCursor()
        creation = probe.safe_creation_class(FakeCreation, FakeMaintenance(cursor), metadata)(connection)
        with self.assertRaisesRegex(ValueError, "keepdb"):
            creation._create_test_db(0, True, keepdb=True)
        with self.assertRaisesRegex(ValueError, "clone"):
            creation.clone_test_db(suffix="1")
        with self.assertRaisesRegex(ValueError, "not_owned"):
            creation._destroy_test_db(metadata["test_database"], 0)
        self.assertEqual(cursor.statements, [])
        creation._create_test_db(0, True)
        with self.assertRaisesRegex(ValueError, "not_owned"):
            creation._destroy_test_db("other-db", 0)
        creation._destroy_test_db(metadata["test_database"], 0)
        self.assertEqual(connection.destroyed, [metadata["test_database"]])

    def runner_fixture(self, *, names=(), fail_discovery=False):
        config, environment, configured = fixture()
        connection = FakeConnection(configured)
        cursor = FakeCursor(names=names)
        connection.maintenance = FakeMaintenance(cursor)
        untouched = FakeConnection(copy.deepcopy(configured))
        connections = {"default": connection, "unrelated": untouched}

        class FakeDiscoverRunner:
            def __init__(self, **kwargs):
                self.keepdb = kwargs.get("keepdb", False)
                self.parallel = kwargs.get("parallel", 0)
                self.discovered = False

            def run_tests(self, labels, **kwargs):
                self.discovered = True
                # This represents build_suite importing an opt-in module.
                self.context = probe.require_probe_context("receiver", connection.settings_dict)
                if fail_discovery:
                    raise RuntimeError("discovery failed")
                return self.setup_databases(aliases={"default": False})

            def setup_databases(self, **kwargs):
                return connection.creation._create_test_db(0, autoclobber=True)

        class FakePath:
            def __init__(self, value):
                self.value = value

            def read_text(self, **kwargs):
                if self.value != "private.json":
                    raise AssertionError("wrong private config path")
                return json.dumps(config)

            def is_dir(self):
                return True

        runner_class = probe._runner_class(FakeDiscoverRunner, FakeCreation, connections, "6.1.1")
        environment["SAFEFLOW_PROBE_CONFIG"] = "private.json"
        return runner_class, connection, untouched, environment, FakePath

    def test_runner_activates_context_before_discovery_and_only_replaces_owned_creation(self):
        runner_class, connection, untouched, environment, fake_path = self.runner_fixture()
        original, other_original = connection.creation, untouched.creation
        with patch.dict(os.environ, environment, clear=True), patch.object(probe, "Path", fake_path):
            runner = runner_class()
            result = runner.run_tests(["bank.test_bank_receiver_admission.BankReceiverAdmissionTests"])
            self.assertEqual(result, environment["SAFEFLOW_TEST_DATABASE"])
            self.assertEqual(runner.context["mode"], "receiver")
            self.assertTrue(runner.discovered)
            self.assertIs(connection.creation, original)
            self.assertIs(untouched.creation, other_original)
            self.assertTrue(connection.maintenance.closed)
            with self.assertRaisesRegex(ValueError, "active_bank_probe_runner_required"):
                probe.require_probe_context("receiver", connection.settings_dict)

    def test_runner_rejects_preexisting_database_before_discovery_and_restores_creation(self):
        config, _, _ = fixture()
        runner_class, connection, _, environment, fake_path = self.runner_fixture(names=[config["test_database"]])
        original = connection.creation
        with patch.dict(os.environ, environment, clear=True), patch.object(probe, "Path", fake_path):
            runner = runner_class()
            with self.assertRaisesRegex(ValueError, "already_exists"):
                runner.run_tests(["bank.test_bank_receiver_admission.BankReceiverAdmissionTests"])
            self.assertFalse(runner.discovered)
            self.assertIs(connection.creation, original)
            self.assertTrue(connection.maintenance.closed)
            self.assertEqual(connection.maintenance.observed.names, {config["test_database"]})

    def test_discovery_failure_restores_context_and_connection_without_creating_database(self):
        runner_class, connection, _, environment, fake_path = self.runner_fixture(fail_discovery=True)
        original = connection.creation
        with patch.dict(os.environ, environment, clear=True), patch.object(probe, "Path", fake_path):
            with self.assertRaisesRegex(RuntimeError, "discovery failed"):
                runner_class().run_tests(["bank.test_bank_receiver_admission.BankReceiverAdmissionTests"])
            self.assertIs(connection.creation, original)
            self.assertEqual(connection.maintenance.observed.names, set())
            self.assertIsNone(probe._active_probe.get())

    def test_runner_rejects_broad_labels_keepdb_parallel_and_reuse(self):
        runner_class, connection, _, _, _ = self.runner_fixture()
        for options in ({"keepdb": True}, {"parallel": 1}, {"reuse_db": True}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "forbidden"):
                runner_class(**options)
        for labels in ([], ["bank"], list(probe.LABEL_MODES)):
            with self.subTest(labels=labels), self.assertRaisesRegex(ValueError, "explicit_bank_probe_class"):
                runner_class().run_tests(labels)
        self.assertEqual(connection.maintenance.observed.statements, [])


if __name__ == "__main__":
    unittest.main()
