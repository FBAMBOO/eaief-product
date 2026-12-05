"""Verify that unfinished calls and finalizers fail through the normal pytest configuration."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
PROBE = "tests/contract/probes/stalled_item.py"


@pytest.mark.parametrize("node", ["test_stall_in_call", "test_stall_in_teardown"])
def test_stalled_item_exits_with_stacks_and_healthy_item_passes(node):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--no-cov",
            "--color=no",
            "-v",
            "-o",
            "faulthandler_timeout=2",
            f"{PROBE}::test_healthy",
            f"{PROBE}::{node}",
        ],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "test_healthy PASSED" in result.stdout
    assert f"{node} PASSED" not in result.stdout
    for diagnostic in (
        f"Stalled pytest item: {PROBE}::{node}",
        "Pending asyncio task:",
        "in unfinished",
        "Timeout (",
        "in blocked_worker",
        "in run_until_complete",
        "most recent call first",
    ):
        assert diagnostic in result.stderr, result.stderr


@pytest.mark.anyio
async def test_snapshot_lists_all_held_workers_then_reports_none(tmp_path, monkeypatch):
    from tempfile import TemporaryFile
    from time import monotonic, process_time

    import aiosqlite

    from tests import stall_diagnostics

    def lines():
        writes, at_heap_walk = [], []
        with TemporaryFile() as stream, monkeypatch.context() as patch:
            fd = stream.fileno()
            write = stall_diagnostics.os.write

            def observe_write(target, data):
                if target == fd:
                    writes.append(data)
                return write(target, data)

            def empty_heap():
                at_heap_walk.append(writes.copy())
                return []

            patch.setattr(stall_diagnostics.os, "write", observe_write)
            patch.setattr(stall_diagnostics.gc, "get_objects", empty_heap)
            stall_diagnostics.dump_tasks(
                "synthetic diagnostic", fd, monotonic(), process_time(), 50
            )
            stream.seek(0)
            assert stream.read() == b"".join(writes)
        assert at_heap_walk == [writes]
        assert all(data.endswith(b"\n") and data.count(b"\n") == 1 for data in writes)
        assert writes[0].startswith(b"Stalled pytest item: synthetic diagnostic sample=50% ")
        return [data.decode().rstrip("\n") for data in writes[1:]]

    assert lines() == ["aiosqlite connection: none found"]
    async with (
        aiosqlite.connect(tmp_path / "first.sqlite"),
        aiosqlite.connect(tmp_path / "second.sqlite"),
    ):
        assert lines() == ["aiosqlite connection: work_queue=0 thread_alive=True open=True"] * 2
    assert lines() == ["aiosqlite connection: none found"]


def test_healthy_run_prints_no_stall_or_connection_snapshot():
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--no-cov", "-q", f"{PROBE}::test_healthy"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "1 passed" in result.stdout
    assert "Stalled pytest item" not in result.stdout + result.stderr
    assert "aiosqlite connection:" not in result.stdout + result.stderr


def test_two_samples_show_main_thread_cpu_and_held_connection(request):
    observations = {}
    for mode in ("asleep", "spinning"):
        node = f"{PROBE}::test_main_thread_overruns_samples[{mode}]"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "--no-cov",
                "--color=no",
                "-q",
                "-o",
                "faulthandler_timeout=2",
                node,
            ],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        request.node.user_properties.extend(
            [(f"{mode}_stderr", result.stderr), (f"{mode}_stdout", result.stdout)]
        )
        before, marker, _ = result.stderr.partition("Timeout (")
        samples = []
        for block in before.split(f"Stalled pytest item: {node}")[1:]:
            header, _, remainder = block.partition("\n")
            match = re.fullmatch(
                r" sample=(\d+)% wall_seconds=([\d.]+) process_cpu_seconds=([\d.]+) live_threads=(\d+)",
                header,
            )
            if match:
                lines = remainder.splitlines()
                samples.append(
                    {
                        "percent": int(match[1]),
                        "wall": float(match[2]),
                        "cpu": float(match[3]),
                        "threads": int(match[4]),
                        "first_line_after_header": next(iter(lines), ""),
                        "task_after_connection": any(
                            s.startswith("Pending asyncio task:") for s in lines[1:]
                        ),
                    }
                )
        observations[mode] = {
            "exit": result.returncode,
            "timeout": bool(marker),
            "samples": samples,
        }

    request.node.user_properties.append(("observed", json.dumps(observations)))
    cpu_deltas = {}
    for mode, obs in observations.items():
        assert obs["exit"] == 1 and obs["timeout"], (mode, obs)
        assert len(obs["samples"]) == 2, (mode, obs)
        first, second = obs["samples"]
        assert [first["percent"], second["percent"]] == [50, 80]
        assert 0 < first["wall"] < second["wall"]
        assert 0 <= first["cpu"] <= second["cpu"]
        for sample in (first, second):
            assert sample["threads"] >= 2
            assert (
                sample["first_line_after_header"]
                == "aiosqlite connection: work_queue=0 thread_alive=True open=True"
            )
            assert sample["task_after_connection"]
        cpu_deltas[mode] = second["cpu"] - first["cpu"]
    assert cpu_deltas["spinning"] > cpu_deltas["asleep"] + 0.02, observations
