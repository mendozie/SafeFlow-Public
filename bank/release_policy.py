"""Finite server-owned execution scope; importing this module has no app effects."""

import os
from dataclasses import dataclass
from uuid import UUID

_SETTINGS = {
    "SAFEFLOW_EXECUTION_MODE": "mode",
    "SAFEFLOW_ENGINEERING_WORLD_IDS": "world_ids",
    "SAFEFLOW_ENGINEERING_RUN_IDS": "run_ids",
    "SAFEFLOW_FROZEN_WORLD_IDS": "frozen_world_ids",
    "SAFEFLOW_FROZEN_RUN_IDS": "frozen_run_ids",
    "SAFEFLOW_ENGINEERING_MAX_ROWS": "max_rows",
}


class PolicyDenied(ValueError):
    """An operation is outside the explicit server execution scope."""


def task_target(task_name, args):
    """Validate a release worker envelope before resolving any database object."""
    supported = {"bank.sandbox": ("sandbox", "sandbox_id"), "bank.process_due": ("world", "world_id")}
    if type(task_name) is not str or task_name not in supported or type(args) is not dict:
        raise PolicyDenied("task_not_admitted")
    kind, key = supported[task_name]
    value = args.get(key)
    try:
        valid = type(value) is str and str(UUID(value)) == value
    except ValueError:
        valid = False
    if set(args) != {key} or not valid:
        raise PolicyDenied("task_not_admitted")
    return kind, value


@dataclass(frozen=True)
class ReleasePolicy:
    mode: str = "private_research"
    world_ids: tuple[str, ...] = ()
    run_ids: tuple[str, ...] = ()
    frozen_world_ids: tuple[str, ...] = ()
    frozen_run_ids: tuple[str, ...] = ()
    max_rows: int = 30

    @classmethod
    def from_mapping(cls, values):
        if type(values) is not dict or set(values) - _SETTINGS.keys():
            raise ValueError("invalid_release_scope: unknown settings")
        return cls(**{_SETTINGS[key]: value for key, value in values.items()})

    def __post_init__(self):
        if self.mode not in ("private_research", "saved_read", "rules_engineering"):
            raise ValueError("invalid_release_scope: mode")
        for field in ("world_ids", "run_ids", "frozen_world_ids", "frozen_run_ids"):
            values = getattr(self, field)
            if type(values) not in (list, tuple):
                raise ValueError("invalid_release_scope: UUID list required")
            try:
                valid = all(type(value) is str and str(UUID(value)) == value for value in values)
            except ValueError, AttributeError:
                valid = False
            if not valid or len(set(values)) != len(values):
                raise ValueError("invalid_release_scope: canonical unique UUIDs required")
            object.__setattr__(self, field, tuple(values))
        if set(self.world_ids) & set(self.frozen_world_ids) or set(self.run_ids) & set(self.frozen_run_ids):
            raise ValueError("invalid_release_scope: engineering and frozen scopes overlap")
        if type(self.max_rows) is not int or not 1 <= self.max_rows <= 30:
            raise ValueError("invalid_release_scope: max_rows must be 1..30")

    def require_world(self, world_id, *, artifact_id, detector_mode, financial_policy):
        """Admit an existing locked World before its first write."""
        if str(world_id) in self.frozen_world_ids:
            raise PolicyDenied("frozen_world")
        if self.mode == "saved_read":
            raise PolicyDenied("saved_read_only")
        if self.mode == "rules_engineering":
            if str(world_id) not in self.world_ids:
                raise PolicyDenied("world_not_admitted")
            if (
                artifact_id is not None
                or detector_mode != "rules"
                or type(financial_policy) is not dict
                or financial_policy.get("mode", "rules") != "rules"
                or {"artifact", "artifact_id", "model_path", "model_file", "rr01_policy"} & financial_policy.keys()
            ):
                raise PolicyDenied("rules_only_world_required")

    def require_private_compute(self):
        """Admit the historical private research capability."""
        if self.mode != "private_research":
            raise PolicyDenied("compute_disabled")

    def require_run(self, run_id):
        if str(run_id) in self.frozen_run_ids:
            raise PolicyDenied("frozen_run")
        if self.mode == "saved_read":
            raise PolicyDenied("saved_read_only")
        if self.mode == "rules_engineering" and str(run_id) not in self.run_ids:
            raise PolicyDenied("run_not_admitted")

    def require_sandbox(self, run_id, config, row_count, source_config):
        """Admit rules work on a finite literal engineering source."""
        self.require_run(run_id)
        if self.mode == "private_research":
            return
        if (
            type(config) is not dict
            or set(config) - {"basis", "rules", "threshold", "hidden_signals"}
            or config.get("basis") != "rules"
            or config.get("threshold") is not None
            or config.get("hidden_signals", []) != []
            or type(row_count) is not int
            or not 1 <= row_count <= self.max_rows
            or type(source_config) is not dict
            or "artifact_id" not in source_config
            or source_config.get("artifact_id") is not None
            or source_config.get("mode") != "analytical"
        ):
            raise PolicyDenied("literal_rules_work_required")


def get_release_policy():
    """Read server settings lazily, so source admission needs no Django import."""
    from django.conf import settings
    from django.core.exceptions import ImproperlyConfigured

    # Standalone private research callers historically need no Django settings.
    # App/worker launchers configure settings before invoking this boundary.
    if not settings.configured and not os.environ.get("DJANGO_SETTINGS_MODULE"):
        return ReleasePolicy()
    defaults = ReleasePolicy()
    values = {key: getattr(settings, key, getattr(defaults, field)) for key, field in _SETTINGS.items()}
    try:
        return ReleasePolicy.from_mapping(values)
    except ValueError as exc:
        raise ImproperlyConfigured(str(exc)) from exc


def _deny(detail):
    from rest_framework.exceptions import PermissionDenied

    raise PermissionDenied(detail)


def _enforce(check, *args, **kwargs):
    try:
        return check(*args, **kwargs)
    except PolicyDenied as exc:
        _deny(str(exc))


def require_private_compute():
    _enforce(get_release_policy().require_private_compute)


def require_world_write(world):
    """Caller holds the existing World lock before any effects/deferred task."""
    _enforce(
        get_release_policy().require_world,
        world.pk,
        artifact_id=world.artifact_id,
        detector_mode=world.detector_mode,
        financial_policy=world.financial_policy,
    )


def world_write_status(world):
    policy = get_release_policy()
    try:
        policy.require_world(
            world.pk,
            artifact_id=world.artifact_id,
            detector_mode=world.detector_mode,
            financial_policy=world.financial_policy,
        )
    except PolicyDenied as exc:
        return {"writable": False, "write_restriction": str(exc)}
    return {"writable": True, "write_restriction": None}


def world_write_allowed(world):
    return world_write_status(world)["writable"]


def require_run_write(run):
    policy = get_release_policy()
    if str(run.world_id) in policy.frozen_world_ids:
        _deny("frozen_world")
    _enforce(policy.require_run, run.pk)


def require_sandbox_work(run, config, row_count=None):
    require_run_write(run)
    _enforce(
        get_release_policy().require_sandbox, run.pk, config, run.total if row_count is None else row_count, run.config
    )


def admit_task(task_name, args):
    """Additional admission for an owned release worker, before claim/recovery.

    The controller still validates its exact queue/job IDs and process/DB scope.
    This function does not execute, claim, retry or mutate a task.
    """
    kind, identity = _enforce(task_target, task_name, args)
    from bank.models import LabSandboxRun, World

    if kind == "world":
        require_world_write(World.objects.get(pk=identity))
    else:
        from bank.lab_sandbox_service import checked_source

        record = LabSandboxRun.objects.select_related("source").get(pk=identity)
        require_sandbox_work(record.source, record.config)
        rows, digest = checked_source(record.source)
        require_sandbox_work(record.source, record.config, len(rows))
        if digest != record.source_sha256:
            _deny("sandbox_source_changed")
