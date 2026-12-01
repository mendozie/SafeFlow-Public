"""Causal direct receiver account-device-account history for research."""

import hashlib
import hmac
import random
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import numpy as np

RECEIVER_FEATURE_NAMES = (
    "receiver_has_prior_login", "receiver_direct_reports",
    "receiver_linked_accounts", "receiver_linked_reported_accounts",
    "receiver_linked_reports", "receiver_max_device_degree",
)


def _time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _unit(seed, *parts):
    encoded = ":".join(map(str, (seed, *parts))).encode()
    return random.Random(int.from_bytes(hashlib.sha256(encoded).digest()[:8], "big")).random()


def _device(seed, manager):
    return hashlib.sha256(f"receiver-device:{seed}:{manager}".encode()).hexdigest()


def registered_receiver_credential(seed, account_id):
    return hashlib.sha256(f"receiver-credential:{seed}:{account_id}".encode()).hexdigest()


def verify_receiver_logins(attempts, registry):
    """A common account registry validates genuine submitted login attempts."""
    rows = []
    for attempt in attempts:
        logged_at, available_at = _time(attempt["logged_at"]), _time(attempt["available_at"])
        if logged_at >= available_at:
            raise ValueError("receiver login must precede availability")
        account = attempt["account_id"]
        expected = registry.get(account)
        success = (expected is not None
                   and hmac.compare_digest(expected, attempt["credential"]))
        rows.append({"account_id": account, "device_id": attempt["device_id"],
                     "logged_at": attempt["logged_at"],
                     "available_at": attempt["available_at"], "success": success})
    return rows


def project_receiver_graph(events, logins, reports):
    """Project only records available strictly before each proposed payment."""
    accesses = sorted(((_time(row["available_at"]), _time(row["logged_at"]), row)
                       for row in logins), key=lambda item: item[0])
    complaints = sorted(((_time(row["available_at"]),
                          _time(row["source_case_last_at"]), row)
                         for row in reports), key=lambda item: item[0])
    if any(logged > available for available, logged, _ in accesses):
        raise ValueError("receiver access cannot be available before login")
    if any(source >= available for available, source, _ in complaints):
        raise ValueError("receiver report cannot precede the reported case")
    if len({row["report_id"] for _, _, row in complaints}) != len(complaints):
        raise ValueError("duplicate receiver report identity")
    account_devices = defaultdict(set)
    device_accounts = defaultdict(set)
    account_reports = defaultdict(set)
    access_index = report_index = 0
    last_at = None
    rows = []
    for event in events:
        at = _time(event["occurred_at"])
        if last_at is not None and at < last_at:
            raise ValueError("receiver projection requires chronological payments")
        last_at = at
        while access_index < len(accesses) and accesses[access_index][0] < at:
            _, _, access = accesses[access_index]
            if access["success"]:
                account, device = access["account_id"], access["device_id"]
                account_devices[account].add(device)
                device_accounts[device].add(account)
            access_index += 1
        while report_index < len(complaints) and complaints[report_index][0] < at:
            _, _, report = complaints[report_index]
            account_reports[report["recipient"]].add(report["report_id"])
            report_index += 1
        target = event["target_account_id"]
        devices = account_devices[target]
        linked = set().union(*(device_accounts[d] for d in devices)) if devices else set()
        linked.discard(target)
        reported = {account for account in linked if account_reports[account]}
        report_ids = set().union(*(account_reports[a] for a in linked)) if linked else set()
        rows.append((float(bool(devices)), float(len(account_reports[target])),
                     float(len(linked)), float(len(reported)), float(len(report_ids)),
                     float(max((len(device_accounts[d]) for d in devices), default=0))))
    return np.asarray(rows, dtype=np.float64).reshape(-1, len(RECEIVER_FEATURE_NAMES))


def make_receiver_observations(events, truth, traces, *, seed, login_coverage,
                               report_coverage, fraud_report_probability,
                               lawful_report_probability, min_report_delay_hours,
                               max_report_delay_hours, client_by_account,
                               manager_rotation_fraction=0.0, manager_rotation_seed=0,
                               report_seed=None):
    """Plan real receiver logins and delayed reports; public rows omit roles."""
    if any(not 0 <= probability <= 1 for probability in
           (login_coverage, report_coverage, fraud_report_probability,
            lawful_report_probability, manager_rotation_fraction)):
        raise ValueError("receiver coverage and report rates must lie within [0, 1]")
    if min_report_delay_hours < 24 or max_report_delay_hours < min_report_delay_hours:
        raise ValueError("receiver reports require at least 24 hours delay")
    ids = [event["event_id"] for event in events]
    if ids != [row["event_id"] for row in truth] or len(set(ids)) != len(ids):
        raise ValueError("receiver events and private truth must align")
    by_event = dict(zip(ids, events, strict=True))
    private_by_event = dict(zip(ids, truth, strict=True))
    seen = set()
    attempts, reports = [], []
    report_seed = seed if report_seed is None else report_seed
    registry = {event["target_account_id"]:
                registered_receiver_credential(seed, event["target_account_id"])
                for event in events}
    by_scenario = defaultdict(Counter)
    for trace in traces:
        case, members = trace["case_id"], trace["event_ids"]
        if not members or any(eid not in by_event or eid in seen for eid in members):
            raise ValueError("receiver case membership missing or repeated")
        seen.update(members)
        recipients = {by_event[eid]["target_account_id"] for eid in members}
        scenarios = {private_by_event[eid]["scenario"] for eid in members}
        if len(recipients) != 1 or len(scenarios) != 1:
            raise ValueError("receiver case changes recipient or scenario")
        target = recipients.pop()
        scenario = scenarios.pop()
        if target != trace["target_account_id"]:
            raise ValueError("receiver trace target differs from public payment")
        times = [_time(by_event[eid]["occurred_at"]) for eid in members]
        first, last = min(times), max(times)
        by_scenario[scenario]["cases"] += 1
        if target not in client_by_account:
            raise ValueError("receiver lacks registered client ownership")
        manager = (f"operator:{trace['operator_id']}" if trace["operator_id"]
                   else f"client:{client_by_account[target]}")
        rotated = _unit(manager_rotation_seed, "manager-rotates", manager) < manager_rotation_fraction
        device_manager = f"{manager}:account:{target}" if rotated else manager
        if _unit(seed, "login-coverage", target) < login_coverage:
            logged_at = first - timedelta(minutes=5)
            attempts.append({"account_id": target, "device_id": _device(seed, device_manager),
                             "credential": registry[target],
                             "logged_at": logged_at.isoformat(),
                             "available_at": (logged_at + timedelta(seconds=1)).isoformat()})
            by_scenario[scenario]["logins"] += 1
        chance = fraud_report_probability if private_by_event[members[0]]["is_fraud"] \
            else lawful_report_probability
        if (_unit(report_seed, "report-coverage", target) < report_coverage
                and _unit(report_seed, "report-case", case) < chance):
            span = max_report_delay_hours - min_report_delay_hours
            delay = min_report_delay_hours + _unit(report_seed, "report-delay", case) * span
            available_at = last + timedelta(hours=delay)
            report_id = hashlib.sha256(f"receiver-report:{report_seed}:{case}".encode()).hexdigest()
            reports.append({"report_id": report_id, "recipient": target,
                            "source_case_last_at": last.isoformat(),
                            "available_at": available_at.isoformat()})
            by_scenario[scenario]["reports"] += 1
    if seen != set(ids):
        raise ValueError("every receiver event needs one case trace")
    logins = verify_receiver_logins(attempts, registry)
    if not all(log["success"] for log in logins):
        raise AssertionError("valid manager access failed common receiver verifier")
    audit = {"by_scenario": {name: dict(by_scenario[name]) for name in
                             ("legitimate", "ato", "social_engineering")},
             "device_policy": "one stable verified manager device; pool operators and peer clients may each manage multiple accounts",
             "manager_rotation_fraction": manager_rotation_fraction,
             "manager_rotation_seed": manager_rotation_seed,
             "verified_logins": len(logins), "private_credentials_persisted": False,
             "public_rows_include_private_role": False}
    return logins, reports, audit
