"""Exit-status regression at the CLI boundary; no research computation or fit."""

import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from scripts.phase4.nr_null_control import main


@pytest.mark.parametrize(
    ("status", "expected_exit"),
    [("invalid", 2), ("inconclusive", 2), ("scoped_pass", 0)],
)
def test_cli_preserves_report_and_fails_closed_for_nonpassing_control(tmp_path, status, expected_exit):
    protocol = Path(__file__).resolve().parents[2] / "docs/phase4/NR01_NR02_PROTOCOL.json"
    output = tmp_path / "result"
    # Expensive scientific workers are replaced at their result boundary. This
    # tests CLI reporting/exit propagation, not the statistics already tested separately.
    with (
        patch("scripts.phase4.nr_null_control.generate_public", return_value=({"fixture": np.zeros(1)}, {})),
        patch("scripts.phase4.nr_null_stats.position_leakage_fixture", return_value={"status": "invalid", "p_value": 0.0005}),
        patch("scripts.phase4.nr_null_stats.run_control", return_value={"status": status, "p_value": 0.5}),
    ):
        exit_code = main(["--output", str(output), "--protocol", str(protocol)])
    saved = json.loads((output / "report.json").read_text(encoding="utf-8"))
    assert saved["status"] == status
    assert exit_code == expected_exit
