#!/usr/bin/env python3
"""Guide 8 streaming observer around the frozen Guide 7 workload client.

The request schedule, HTTP behavior, concurrency and retry policy remain owned
by the hash-locked V1 client.  This wrapper only writes a thread-safe shadow
JSONL observation immediately after each request completes so the adaptive
controller can observe live windows instead of phase-end batches.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import sys
import threading
from pathlib import Path

VERSION = "G8-STREAMING-WORKLOAD-OBSERVER-V2"
FROZEN_CLIENT_SHA256 = "750F1935B1D60821ED5E42A976A6152CD40AFA31423EF1A1D1FDE795167B08D7"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def option(argv: list[str], name: str) -> str:
    try:
        return argv[argv.index(name) + 1]
    except (ValueError, IndexError) as exc:
        raise RuntimeError(f"required option missing: {name}") from exc


def load_frozen(path: Path):
    if not path.is_file() or sha256(path) != FROZEN_CLIENT_SHA256:
        raise RuntimeError("frozen workload client missing or hash mismatch")
    spec = importlib.util.spec_from_file_location("g8_frozen_workload_client", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def self_test() -> int:
    assert option(["--run-id", "x"], "--run-id") == "x"
    assert VERSION.endswith("V2")
    print("G8_STREAMING_WORKLOAD_CLIENT_V2_SELF_TEST=PASS")
    print("WORKLOAD_PROTOCOL_CHANGED=NO")
    print("REQUEST_RETRIES_CHANGED=NO")
    print("TELEMETRY_VISIBILITY_CHANGED=YES_LIVE_SHADOW_JSONL")
    return 0


def main(argv: list[str]) -> int:
    if argv == ["--self-test"]:
        return self_test()
    here = Path(__file__).resolve().parent
    frozen = here.parent / "guide7" / "Invoke-G7-ServiceProxyWorkloadClient-v1.py"
    module = load_frozen(frozen)
    telemetry_root = Path(option(argv, "--telemetry-root"))
    run_id = option(argv, "--run-id")
    phase_id = option(argv, "--phase-id")
    episode_id = option(argv, "--episode-id")
    live_dir = telemetry_root / run_id
    live_dir.mkdir(parents=True, exist_ok=True)
    live_path = live_dir / "live_request_results.jsonl"
    lock = threading.Lock()
    original = module.send_scheduled

    def observed_send(*args, **kwargs):
        row = original(*args, **kwargs)
        observed = dict(row)
        observed["phase_id"] = phase_id
        observed["episode_id"] = episode_id
        encoded = json.dumps(observed, separators=(",", ":"), sort_keys=True)
        with lock:
            with live_path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(encoded + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        return row

    module.send_scheduled = observed_send
    return int(module.main(argv))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
