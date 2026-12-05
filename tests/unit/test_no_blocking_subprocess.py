"""Convention guard: no blocking waits inside an ``async def``.

Cantrip runs the conversation loop, the background executor, the
watcher, every concurrent subagent and (in the TUI) the UI refresh on
one event loop.  A ``subprocess.run`` called straight from a coroutine
stops all of it until the child exits, and the timeouts involved run to
ten minutes for ``charmcraft pack`` and ``skopeo copy``.  The fix is
:func:`cantrip.agent.async_subprocess.run`, or ``asyncio.to_thread``
around a nested synchronous helper.

This test walks the AST of every module under ``src/cantrip/`` so the
convention cannot rot back in one careless edit — reviewing 34 call
sites once was the expensive part, and a regression would be silent
otherwise.
"""

from __future__ import annotations

import ast
import pathlib

import cantrip

#: ``(module, attribute)`` pairs that wait on something while holding
#: the calling thread.  Deliberately conservative: ``subprocess.Popen``
#: is absent because constructing it does not block (its
#: ``.wait()`` / ``.communicate()`` do, but spotting those needs flow
#: analysis this guard does not attempt), and blocking file I/O is left
#: out because it is both pervasive and cheap by comparison.
BLOCKING_CALLS: frozenset[tuple[str, str]] = frozenset(
    {
        ("subprocess", "call"),
        ("subprocess", "check_call"),
        ("subprocess", "check_output"),
        ("subprocess", "getoutput"),
        ("subprocess", "getstatusoutput"),
        ("subprocess", "run"),
        ("os", "system"),
        ("os", "waitpid"),
        ("time", "sleep"),
    }
)

#: The wrapper itself hands ``subprocess.run`` to ``asyncio.to_thread``
#: rather than calling it, so it is not flagged — but name it here so a
#: future rewrite of the wrapper does not trip over its own guard.
EXEMPT_MODULES: frozenset[str] = frozenset({"cantrip/agent/async_subprocess.py"})


def _dotted_name(node: ast.expr) -> tuple[str, ...] | None:
    """Return ``("subprocess", "run")`` for a ``subprocess.run`` reference."""
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return tuple(reversed(parts))


class _BlockingCallVisitor(ast.NodeVisitor):
    """Collect blocking calls that sit lexically inside an ``async def``.

    A synchronous ``def`` or ``lambda`` nested inside a coroutine resets
    the depth counter: that is the ``asyncio.to_thread(_run)`` idiom,
    where blocking is the whole point.
    """

    def __init__(self) -> None:
        self.async_depth = 0
        self.hits: list[tuple[int, str]] = []

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.async_depth += 1
        self.generic_visit(node)
        self.async_depth -= 1

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        outer = self.async_depth
        self.async_depth = 0
        self.generic_visit(node)
        self.async_depth = outer

    def visit_Lambda(self, node: ast.Lambda) -> None:
        outer = self.async_depth
        self.async_depth = 0
        self.generic_visit(node)
        self.async_depth = outer

    def visit_Call(self, node: ast.Call) -> None:
        if self.async_depth > 0:
            dotted = _dotted_name(node.func)
            if (
                dotted is not None
                and len(dotted) >= 2
                and (dotted[-2], dotted[-1]) in BLOCKING_CALLS
            ):
                self.hits.append((node.lineno, ".".join(dotted)))
        self.generic_visit(node)


def _source_root() -> pathlib.Path:
    return pathlib.Path(cantrip.__file__).resolve().parent


def test_no_blocking_call_inside_a_coroutine() -> None:
    root = _source_root()
    offenders: list[str] = []
    scanned = 0
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root.parent).as_posix()
        if relative in EXEMPT_MODULES:
            continue
        scanned += 1
        visitor = _BlockingCallVisitor()
        visitor.visit(ast.parse(path.read_text(encoding="utf-8")))
        offenders.extend(f"{relative}:{lineno}: {call}" for lineno, call in visitor.hits)

    # Guard the guard: a packaging change that stopped finding modules
    # would make this test pass vacuously.
    assert scanned > 100, f"only scanned {scanned} modules — is the source root right?"

    assert not offenders, (
        "Blocking call(s) inside an async def — these freeze the whole event "
        "loop (executor, watcher, concurrent subagents, TUI refresh) until the "
        "child exits.  Use `await async_subprocess.run(...)` or wrap a nested "
        "synchronous helper in `asyncio.to_thread`:\n  " + "\n  ".join(offenders)
    )
