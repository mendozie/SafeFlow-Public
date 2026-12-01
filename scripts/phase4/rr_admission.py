"""Protected-check boundaries shared by generation and saved-input loaders."""

import copy
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QUARANTINED_CHECK_SEEDS = tuple(range(133001, 133013))
R2_CHECK_SEEDS = tuple(range(134001, 134013))
CHECK_REVISION_ROOT_COMMIT = "ab5275afe536afea4bb8255a6607457799e3c4a7"
CHECK_REVISION_JSON_SHA256 = "03a44364d0cc748359daa261f392d24a9f6e6917b2efc77c74f0def6f622e093"
CHECK_REVISION_MD_SHA256 = "cf20f59bfbffad58981872e18af423776a477e29a139217b614b33c992993cb6"


def registration_identity():
    directory = ROOT / "docs/phase4/risk-receiver"
    for name, digest in (("CHECK_REVISION_R2.json", CHECK_REVISION_JSON_SHA256),
                         ("CHECK_REVISION_R2.md", CHECK_REVISION_MD_SHA256)):
        if hashlib.sha256((directory / name).read_bytes()).hexdigest() != digest:
            raise ValueError("root check revision source pin changed")
    return {"id": "RR01-R1+RR01-L1+RR01-CHECK-R2", "check_revision_id": "RR01-CHECK-R2",
            "check_revision_root_commit": CHECK_REVISION_ROOT_COMMIT,
            "check_revision_json_sha256": CHECK_REVISION_JSON_SHA256,
            "check_revision_md_sha256": CHECK_REVISION_MD_SHA256}


def effective_registration(original):
    identity = registration_identity()
    revision = json.loads((ROOT / "docs/phase4/risk-receiver/CHECK_REVISION_R2.json").read_text(encoding="utf-8"))
    if (revision["id"] != identity["check_revision_id"]
            or revision["original_check_seeds_quarantined"] != original["splits"]["check_seeds"]
            or tuple(revision["original_check_seeds_quarantined"]) != QUARANTINED_CHECK_SEEDS
            or tuple(revision["replacement_check_seeds"]) != R2_CHECK_SEEDS
            or revision["development_seeds_unchanged"] != original["splits"]["development_seeds"]
            or revision["selection_seeds_unchanged"] != original["splits"]["selection_seeds"]
            or revision["hypotheses_gates_scores_thresholds_allocations_actors_actions_unchanged"] is not True
            or revision["fit"] != 0):
        raise ValueError("effective registration role mapping mismatch")
    result = copy.deepcopy(original)
    result["splits"]["check_seeds"] = list(R2_CHECK_SEEDS)
    result["effective_registration"] = identity
    return result


def validate_data_manifest(manifest, requested_split=None):
    if requested_split is not None and manifest.get("split") != requested_split:
        raise ValueError("input manifest split mismatch")
    if manifest.get("effective_registration") != registration_identity():
        raise ValueError("dataset effective registration mismatch; old cached inputs are ineligible")


def ensure_check_outside_unit_context(operation):
    context = None
    if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
        context = "pytest unit context"
    # Discovery/fixtures and worker threads need not contain TestCase.run.
    # Scientific check uses a fresh standalone CLI without a unit framework.
    if context is None and any(name == "unittest" or name.startswith("unittest.") for name in sys.modules):
        context = "unittest/Django ordinary unit context"
    if context is not None:
        raise ValueError("protected check " + operation + " forbidden in " + context + "; use opaque/control fixtures")


def ensure_seed_admitted(seed):
    if type(seed) is not int:
        raise ValueError("integer seed metadata required")
    if seed in QUARANTINED_CHECK_SEEDS:
        raise ValueError("quarantined check seed forbidden for generation or decoding")
    if seed in R2_CHECK_SEEDS:
        ensure_check_outside_unit_context("seed generation or decoding")
