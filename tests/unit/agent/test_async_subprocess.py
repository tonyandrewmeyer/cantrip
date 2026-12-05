"""Tests for the off-the-event-loop subprocess wrapper.

``async_subprocess.run`` exists for one reason: a plain
``subprocess.run`` inside an ``async def`` freezes every other task on
the loop for the lifetime of the child process.  The tests below pin
both halves of that contract — the call behaves exactly like
``subprocess.run`` (arguments through, result back, exceptions
unswallowed) *and* the loop keeps turning while the child runs.
"""

from __future__ import annotations

import asyncio
import contextlib
import subprocess
import threading
import time
from typing import TYPE_CHECKING, Any

import pytest

from cantrip.agent import async_subprocess

if TYPE_CHECKING:
    from collections.abc import Sequence


def _completed(args: Sequence[str] | str) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=args, returncode=0, stdout="ok", stderr="")


class TestArgumentAndResultPassthrough:
    """The wrapper must be a drop-in replacement, not a new surface."""

    @pytest.mark.asyncio()
    async def test_positional_and_keyword_arguments_reach_subprocess_run(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[tuple[Any, dict[str, Any]]] = []

        def fake_run(args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            seen.append((args, kwargs))
            return _completed(args)

        monkeypatch.setattr(subprocess, "run", fake_run)

        await async_subprocess.run(
            ["echo", "hello"],
            cwd="/tmp",
            capture_output=True,
            text=True,
            timeout=12.5,
            check=False,
        )

        assert len(seen) == 1
        args, kwargs = seen[0]
        assert args == ["echo", "hello"]
        assert kwargs == {
            "cwd": "/tmp",
            "capture_output": True,
            "text": True,
            "timeout": 12.5,
            "check": False,
        }

    @pytest.mark.asyncio()
    async def test_the_completed_process_comes_straight_back(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        expected = subprocess.CompletedProcess(
            args=["true"], returncode=3, stdout="out", stderr="err"
        )
        monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: expected)

        result = await async_subprocess.run(["true"])

        assert result is expected
        assert result.returncode == 3

    @pytest.mark.asyncio()
    async def test_timeout_expired_propagates_to_the_caller(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd="sleep", timeout=1)

        monkeypatch.setattr(subprocess, "run", boom)

        with pytest.raises(subprocess.TimeoutExpired):
            await async_subprocess.run(["sleep", "99"], timeout=1)

    @pytest.mark.asyncio()
    async def test_launch_failure_propagates_to_the_caller(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            raise FileNotFoundError("no such binary")

        monkeypatch.setattr(subprocess, "run", boom)

        with pytest.raises(FileNotFoundError):
            await async_subprocess.run(["definitely-not-a-binary"])


class TestLoopIsNotBlocked:
    """The whole point: the wait happens off the event loop."""

    @pytest.mark.asyncio()
    async def test_the_child_is_waited_on_from_a_worker_thread(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        loop_thread = threading.get_ident()
        observed: list[int] = []

        def fake_run(args: Sequence[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            observed.append(threading.get_ident())
            return _completed(args)

        monkeypatch.setattr(subprocess, "run", fake_run)

        await async_subprocess.run(["true"])

        assert observed != []
        assert observed[0] != loop_thread

    @pytest.mark.asyncio()
    async def test_other_tasks_make_progress_while_the_child_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A sibling task must keep getting scheduled during the wait.

        ``time.sleep`` releases the GIL, so a correctly-threaded wait
        leaves the loop free to run the ticker.  A blocking call in the
        coroutine would pin the loop and the ticker would be stuck at
        its first iteration.
        """
        blocking_seconds = 0.2

        def fake_run(args: Sequence[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            time.sleep(blocking_seconds)
            return _completed(args)

        monkeypatch.setattr(subprocess, "run", fake_run)

        ticks = 0

        async def ticker() -> None:
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.005)

        ticker_task = asyncio.create_task(ticker())
        try:
            await async_subprocess.run(["sleep", "1"])
        finally:
            ticker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await ticker_task

        # A free loop manages dozens of ticks in 200 ms; a blocked one
        # manages exactly one.  Assert well clear of both.
        assert ticks > 5

    @pytest.mark.asyncio()
    async def test_concurrent_calls_overlap_rather_than_serialise(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        in_flight = 0
        peak = 0
        lock = threading.Lock()

        def fake_run(args: Sequence[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            nonlocal in_flight, peak
            with lock:
                in_flight += 1
                peak = max(peak, in_flight)
            time.sleep(0.1)
            with lock:
                in_flight -= 1
            return _completed(args)

        monkeypatch.setattr(subprocess, "run", fake_run)

        await asyncio.gather(
            async_subprocess.run(["a"]),
            async_subprocess.run(["b"]),
            async_subprocess.run(["c"]),
        )

        assert peak > 1
