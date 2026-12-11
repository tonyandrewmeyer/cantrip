"""Run blocking subprocesses without stalling the asyncio event loop.

Cantrip is concurrent in several places that matter:

* :class:`~cantrip.agent.executor.core.BackgroundExecutor` runs up to
  ``max_concurrency`` subagent tasks as sibling ``asyncio.Task``
  objects.
* A subagent dispatches every tool call in one model round through
  ``asyncio.gather``.
* ``race`` and ``arena`` mode run whole candidate builds side by side.
* The watcher, the event bus and the TUI's own refresh all live on the
  same loop as the agent.

A plain :func:`subprocess.run` inside an ``async def`` blocks *all* of
that for as long as the child process takes — and the timeouts in play
are not small: ``charmcraft pack`` is given ten minutes, ``skopeo copy``
the same, ``pytest`` whatever the caller asked for.  For that whole
window nothing else on the loop makes progress, so "concurrent"
candidates serialise and the UI stops repainting.

:func:`run` is the fix: a thin wrapper that hands :func:`subprocess.run`
to :func:`asyncio.to_thread` so the wait happens on a worker thread and
the loop stays free.  It takes and returns exactly what
:func:`subprocess.run` does, so a call site converts by adding ``await``
and swapping the module prefix::

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    result = await async_subprocess.run(cmd, capture_output=True, text=True, timeout=60)

Exceptions propagate untouched, so ``except subprocess.TimeoutExpired``
around the call keeps working.

Two caveats worth knowing:

* ``asyncio.to_thread`` cannot interrupt a thread, so cancelling the
  awaiting task does not kill the child.  Always pass ``timeout`` —
  that, not cancellation, is what bounds the wait.
* The callable runs on a worker thread, so anything it touches needs to
  be thread-safe.  ``subprocess.run`` itself is.

``tests/unit/test_no_blocking_calls.py`` walks the AST of every module
under ``src/cantrip/`` and fails if a blocking call reappears inside an
``async def``, or if a coroutine calls a plain ``def`` that blocks, so
the convention cannot quietly rot.
"""

from __future__ import annotations

import asyncio
import functools
import subprocess
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence


async def run(args: Sequence[str] | str, **kwargs: Any) -> subprocess.CompletedProcess[Any]:
    """Await :func:`subprocess.run` on a worker thread.

    *args* and *kwargs* pass straight through, and the
    :class:`subprocess.CompletedProcess` comes straight back, so this is
    a drop-in replacement for a blocking call in async code.  Pass a
    ``timeout``: it is the only thing that bounds the wait, because the
    worker thread cannot be cancelled.
    """
    return await asyncio.to_thread(functools.partial(subprocess.run, args, **kwargs))


__all__ = ["run"]
