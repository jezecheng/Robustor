"""Business HTTP + actual worker/persisted guards, always in a child sandbox.

The provider is an injected fake HTTP transport. Real-paper fixtures are private
context-model outputs, not measured tokens, a production bill or a full answer key.
"""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("scenario", ["synthetic", "real_math_week4", "controls", "answers"])
def test_business_http_vertical(tmp_path, scenario):
    approved = Path("/private/var/folders/ms/hth0clgn7m3fjszhn71m7t600000gn/T/opencode").resolve()
    assert tmp_path.resolve().is_relative_to(approved), "Use an approved --basetemp"
    root = tmp_path / scenario
    root.mkdir()
    api = Path(__file__).resolve().parents[2]
    env = {**os.environ, "RB_DATA_DIR": str(root / "data"), "RB_DB_PATH": str(root / "data/app.db"),
           "PYTHONPATH": str(api), "VLM_API_KEY": "", "OPENAI_API_KEY": "", "CHAT_API_KEY": "",
           "VLM_BASE_URL": "https://sandbox-provider.invalid/v1", "VLM_MODEL": "sandbox-context-model",
           "RB_WORKER_HEARTBEAT_SECONDS": "0.1", "INGEST_WORKERS": "1", "ANALYSIS_WORKERS": "1"}
    process = subprocess.run([sys.executable, str(Path(__file__).with_name("http_scenario.py")), scenario,
                              str(root / "report.json")], cwd=api, env=env, capture_output=True, text=True, timeout=90)
    assert process.returncode == 0, process.stdout[-3000:] + process.stderr[-5000:]
    report = json.loads((root / "report.json").read_text())
    assert report["published_retained_questions"] == 1
    assert report["production_provider_http_calls"] == 0
    assert report["unknown_tokens_and_cost_remained_null"]
    assert report["lock_protected"] and report["withdraw_preserved_user_note"]
    assert report["source_sha256_verified"]
    if scenario == "controls":
        assert report["mid_call_manual_version_protected"] and report["cancel_acknowledged_after_http"]
    if scenario == "answers":
        assert report["recognition_verify_skip_http_closed"]
