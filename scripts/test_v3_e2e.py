"""Run API baseline/acceptance tests without a server or real network requests.

Use an API venv with the existing dependencies; no dependencies are installed.
Every invocation creates fresh data under an explicitly supplied scratch root.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
API = REPO / "apps" / "api"
TMP_ROOT_ENV = "RB_V3_QA_TMP_ROOT"


class NetworkForbidden(RuntimeError):
    """A test tried to leave the in-process mock/ASGI boundary."""


class SafetyPlugin:
    def __init__(self) -> None:
        self.blocked_network: list[str] = []
        self.reports: list[dict] = []
        self.collected = 0

    def reject(self, kind: str) -> None:
        # Do not include URLs, headers or credentials in the safety log.
        self.blocked_network.append(kind)
        raise NetworkForbidden(f"V3 QA forbids real network access ({kind})")

    def pytest_collection_finish(self, session) -> None:
        self.collected = len(session.items)

    def pytest_runtest_logreport(self, report) -> None:
        if report.when == "call" or report.outcome != "passed":
            self.reports.append(
                {
                    "nodeid": report.nodeid,
                    "phase": report.when,
                    "outcome": report.outcome,
                    "reason": str(report.longrepr) if report.longrepr else "",
                }
            )

    def pytest_collectreport(self, report) -> None:
        if report.failed:
            self.reports.append(
                {
                    "nodeid": report.nodeid,
                    "phase": "collection",
                    "outcome": "failed",
                    "reason": str(report.longrepr),
                }
            )


class Tee:
    def __init__(self, stream, log) -> None:
        self.stream = stream
        self.log = log

    def write(self, text):
        self.log.write(text)
        self.log.flush()
        return self.stream.write(text)

    def flush(self) -> None:
        self.stream.flush()
        self.log.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def prompt_hashes() -> dict:
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "apps/api/app/exam/prompts"], cwd=REPO
    ).decode().split("\0")
    files = {
        path: hashlib.sha256((REPO / path).read_bytes()).hexdigest()
        for path in sorted(filter(None, paths))
    }
    aggregate = hashlib.sha256(
        json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {"sha256": aggregate, "files": files}


def isolate(artifacts: Path) -> None:
    for key in list(os.environ):
        name = key.upper()
        if (
            "API_KEY" in name
            or "BASE_URL" in name
            or name.startswith(("VLM_", "OPENAI_", "ANTHROPIC_", "AZURE_OPENAI_"))
            or name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")
        ):
            os.environ.pop(key, None)
    tmp = artifacts / "tmp"
    tmp.mkdir()
    data = artifacts / "data"
    os.environ.update(
        RB_DATA_DIR=str(data),
        RB_DB_PATH=str(data / "app.db"),
        ROBUSTOR_DATA_DIR=str(data),
        RB_SECRET_KEY="isolated-v3-qa-only",
        RB_PORT="0",
        OCR_PROVIDER="mock",
        LAYOUT_PROVIDER="mock",
        VLM_API_KEY="",
        VLM_BASE_URL="",
        PYTHONPATH=str(API),
        PYTHONDONTWRITEBYTECODE="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        TMPDIR=str(tmp),
    )
    tempfile.tempdir = str(tmp)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(API))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=("baseline", "e2e"), default="e2e")
    parser.add_argument(
        "--tmp-root", type=Path,
        help=f"Existing caller-approved scratch directory (or {TMP_ROOT_ENV}); no implicit default",
    )
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--prepare-fixtures", action="store_true")
    parser.add_argument("--require-v3", action="store_true")
    parser.add_argument(
        "--exit-after-report", action="store_true",
        help="Flush reports then exit the isolated process, bypassing legacy worker atexit joins",
    )
    args = parser.parse_args()

    root_value = args.tmp_root or os.environ.get(TMP_ROOT_ENV)
    if not root_value:
        parser.error(f"Provide --tmp-root or {TMP_ROOT_ENV}; refusing an implicit temp directory")
    tmp_root = Path(root_value).expanduser().resolve()
    if not tmp_root.is_dir():
        parser.error("The supplied scratch root must be an existing directory")
    os.environ[TMP_ROOT_ENV] = str(tmp_root)

    if args.artifacts:
        artifacts = args.artifacts.expanduser().resolve()
        if not artifacts.is_relative_to(tmp_root) or artifacts == tmp_root:
            parser.error("--artifacts must be a new directory inside the supplied scratch root")
        artifacts.mkdir(parents=True, exist_ok=False)
    else:
        artifacts = Path(tempfile.mkdtemp(prefix="v3-baseline-qa-", dir=tmp_root))

    baseline = prompt_hashes()
    (artifacts / "prompt-baseline.json").write_text(
        json.dumps(baseline, indent=2) + "\n"
    )
    isolate(artifacts)
    if args.require_v3:
        os.environ["RB_V3_ACCEPTANCE_REQUIRED"] = "1"
    else:
        os.environ.pop("RB_V3_ACCEPTANCE_REQUIRED", None)

    import httpx
    import pytest

    plugin = SafetyPlugin()
    patch = pytest.MonkeyPatch()
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex

    def guarded_connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            plugin.reject("socket.connect")
        return connect(sock, address)

    def guarded_connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            plugin.reject("socket.connect_ex")
        return connect_ex(sock, address)

    def reject_http(*_args, **_kwargs):
        plugin.reject("httpx.HTTPTransport")

    async def reject_async_http(*_args, **_kwargs):
        plugin.reject("httpx.AsyncHTTPTransport")

    patch.setattr(socket.socket, "connect", guarded_connect)
    patch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    patch.setattr(httpx.HTTPTransport, "handle_request", reject_http)
    patch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_async_http)

    # Existing test fixtures import these constants. Redirect them in memory,
    # so canonical demo generation never writes to app/fixtures or real data/.
    from app import config

    config.FIXTURE_DIR = artifacts / "fixtures"
    config.FIXTURE_DEMO_DIR = config.FIXTURE_DIR / "demo"
    config.CANNED_PATH = config.FIXTURE_DIR / "canned.json"

    pytest_args = [
        "-q",
        "--tb=short",
        "-p", "no:cacheprovider",
        "-c", str(API / "pyproject.toml"),
        "--basetemp", str(artifacts / "pytest-temp"),
        f"--junitxml={artifacts / 'junit.xml'}",
    ]
    if args.suite == "baseline":
        pytest_args += [
            str(API / "tests"),
            f"--ignore={API / 'tests' / 'test_ingest_integration.py'}",
        ]
    else:
        pytest_args += [
            str(REPO / "tests" / "v3_e2e"),
            f"--rootdir={REPO}",
            f"--confcutdir={REPO / 'tests' / 'v3_e2e'}",
        ]

    stdout, stderr = sys.stdout, sys.stderr
    started = time.monotonic()
    with (artifacts / "pytest.log").open("w") as log:
        sys.stdout, sys.stderr = Tee(stdout, log), Tee(stderr, log)
        try:
            print(f"QA artifacts: {artifacts}", flush=True)
            print(f"pytest arguments: {json.dumps(pytest_args)}", flush=True)
            if args.prepare_fixtures:
                generator = runpy.run_path(str(REPO / "scripts" / "gen_fixtures.py"))
                generator["main"].__globals__["REPO"] = artifacts
                generator["main"]()
            exit_code = int(pytest.main(pytest_args, plugins=[plugin]))
        finally:
            sys.stdout, sys.stderr = stdout, stderr

    after = prompt_hashes()
    result = {
        "suite": args.suite,
        "tmp_root": str(tmp_root),
        "artifacts": str(artifacts),
        "prepared_fixtures": args.prepare_fixtures,
        "pytest_args": pytest_args,
        "pytest_exit_code": exit_code,
        "exit_code": exit_code or int(bool(plugin.blocked_network) or after != baseline),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "collected": plugin.collected,
        "reports": plugin.reports,
        "blocked_network": plugin.blocked_network,
        "prompt_hash_unchanged": after == baseline,
        "prompt_sha256": baseline["sha256"],
        "non_daemon_threads_after_tests": [
            thread.name for thread in threading.enumerate()
            if thread is not threading.main_thread() and not thread.daemon
        ],
        "exit_after_report": args.exit_after_report,
    }
    (artifacts / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"QA exit code: {result['exit_code']}; network attempts: {len(plugin.blocked_network)}")
    print(f"QA result: {artifacts / 'result.json'}")
    if args.exit_after_report:
        # Only this disposable QA process is terminated. Preserve pytest's
        # actual exit code and disclose live threads rather than claim a fix.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(result["exit_code"])
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
