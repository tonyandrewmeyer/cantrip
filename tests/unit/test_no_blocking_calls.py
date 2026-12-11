"""Convention guard: no blocking waits inside an ``async def``.

Cantrip runs the conversation loop, the background executor, the
watcher, every concurrent subagent and (in the TUI) the UI refresh on
one event loop.  A ``subprocess.run`` called straight from a coroutine
stops all of it until the child exits, and the timeouts involved run to
ten minutes for ``charmcraft pack`` and ``skopeo copy``.  The fix is
:func:`cantrip.agent.async_subprocess.run`, or ``asyncio.to_thread``
around a nested synchronous helper.

Two guards live here, both walking the AST of every module under
``src/cantrip/``:

``test_no_blocking_call_inside_a_coroutine``
    The *direct* case — a blocking call written lexically inside an
    ``async def``.

``test_no_blocking_helper_called_from_a_coroutine``
    The *indirect* case — a coroutine calls a plain ``def`` in the same
    module and that helper is the one holding the thread.  Wrapping the
    offending line in ``subprocess.run`` is not what makes it blocking;
    being awaited-but-not-really is.  ``juju wait-for application
    --timeout 300s`` behind a one-line ``_wait_for_recovery()`` helper
    freezes the loop for five minutes just as surely as if the
    ``subprocess.run`` had been inlined, and the direct guard cannot
    see it.

Both exist so the convention cannot rot back in one careless edit —
reviewing the call sites once was the expensive part, and a regression
would be silent otherwise.

Known limitation: helper resolution is *module-local*, plus the handful
of cross-module seams named explicitly in :data:`BLOCKING_CALLS`.  A
helper imported by name from another module (``from
cantrip.llm.inference_snap import list_available_snaps``) is invisible
to both guards, because the call site is a bare name with nothing to
resolve it against.  Widening that would mean resolving imports across
the whole package; until then, registering the dotted seam in
:data:`BLOCKING_CALLS` is how a known-blocking export gets covered, and
that only works for call sites that import the module rather than the
name — which is the house style anyway.
"""

from __future__ import annotations

import ast
import pathlib
import textwrap

import cantrip

#: ``(module, attribute)`` pairs that wait on something while holding
#: the calling thread.  Deliberately conservative: ``subprocess.Popen``
#: is absent because constructing it does not block (its
#: ``.wait()`` / ``.communicate()`` do, but spotting those needs flow
#: analysis this guard does not attempt), and blocking file I/O is left
#: out because it is both pervasive and cheap by comparison.
#:
#: The synchronous network entries matter for the same reason the
#: subprocess ones do: ``httpx.Client`` and ``urllib.request.urlopen``
#: carry multi-second timeouts, and a probe against an unreachable host
#: burns the whole timeout with the loop stopped.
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
        # ``urllib.request.urlopen`` — matched on the trailing two
        # components, so the ``urllib.`` prefix is implied.
        ("request", "urlopen"),
        ("socket", "create_connection"),
        ("httpx", "Client"),
        ("httpx", "delete"),
        ("httpx", "get"),
        ("httpx", "head"),
        ("httpx", "patch"),
        ("httpx", "post"),
        ("httpx", "put"),
        ("httpx", "request"),
        ("httpx", "stream"),
        # Cantrip's own synchronous seams onto those primitives.  Both
        # shell out through Jubilant's ``Juju.cli``, and ``wait_for_app``
        # is the worst offender in the tree: it hands juju a
        # ``--timeout`` measured in minutes and waits it out.
        ("juju_subprocess", "run_juju"),
        ("juju_subprocess", "wait_for_app"),
    }
)

#: The wrapper itself hands ``subprocess.run`` to ``asyncio.to_thread``
#: rather than calling it, so it is not flagged — but name it here so a
#: future rewrite of the wrapper does not trip over its own guard.
EXEMPT_MODULES: frozenset[str] = frozenset({"cantrip/agent/async_subprocess.py"})

#: How many hops of same-module ``def`` → ``def`` the indirect guard
#: follows before giving up.  Three is enough for every helper chain in
#: the tree today (``execute`` → ``preflight`` → ``check_registry`` →
#: ``urlopen``) and keeps the fixed point cheap.
_MAX_HELPER_DEPTH = 4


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


def _is_blocking_reference(node: ast.expr) -> str | None:
    """Return the dotted text when *node* names a known blocking callable."""
    dotted = _dotted_name(node)
    if dotted is None or len(dotted) < 2:
        return None
    if (dotted[-2], dotted[-1]) not in BLOCKING_CALLS:
        return None
    return ".".join(dotted)


def _local_callee(node: ast.expr) -> str | None:
    """Return the name of a same-module helper *node* calls, if any.

    Only two shapes resolve: a bare ``helper(...)`` and a
    ``self.helper(...)`` / ``cls.helper(...)`` method call.  Anything
    reached through another object (``client.get(...)``,
    ``registry.run(...)``) is left alone — the attribute name alone is
    not enough to know which function it lands in, and guessing there
    costs false positives.
    """
    if isinstance(node, ast.Name):
        return node.id
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in {"self", "cls"}
    ):
        return node.attr
    return None


class _CoroutineBodyVisitor(ast.NodeVisitor):
    """Walk calls that sit lexically inside an ``async def``.

    A synchronous ``def`` or ``lambda`` nested inside a coroutine resets
    the depth counter: that is the ``asyncio.to_thread(_run)`` idiom,
    where blocking is the whole point.

    ``hits`` collects ``(lineno, description)`` for every call whose
    callee ``describe`` returns a description for.
    """

    def __init__(self) -> None:
        self.async_depth = 0
        self.hits: list[tuple[int, str]] = []

    def describe(self, node: ast.Call) -> str | None:
        """Return a description when *node* is an offending call."""
        raise NotImplementedError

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
            description = self.describe(node)
            if description is not None:
                self.hits.append((node.lineno, description))
        self.generic_visit(node)


class _BlockingCallVisitor(_CoroutineBodyVisitor):
    """Flag blocking calls written directly inside a coroutine."""

    def describe(self, node: ast.Call) -> str | None:
        return _is_blocking_reference(node.func)


class _BlockingHelperVisitor(_CoroutineBodyVisitor):
    """Flag same-module synchronous helpers called from a coroutine."""

    def __init__(self, blocking_helpers: dict[str, str]) -> None:
        super().__init__()
        self._blocking_helpers = blocking_helpers

    def describe(self, node: ast.Call) -> str | None:
        callee = _local_callee(node.func)
        if callee is None or callee not in self._blocking_helpers:
            return None
        return f"{callee}() → {self._blocking_helpers[callee]}"


def _sync_functions(tree: ast.Module) -> dict[str, list[ast.FunctionDef]]:
    """Index every plain ``def`` in *tree* by name.

    Names collide across classes, so each name keeps a list and the
    fixed point below treats a name as blocking when *any* definition
    under it blocks.  That is the conservative direction: the guard
    would rather ask for an ``asyncio.to_thread`` that turns out to be
    unnecessary than miss a frozen loop.
    """
    functions: dict[str, list[ast.FunctionDef]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            functions.setdefault(node.name, []).append(node)
    return functions


def _direct_blocking_call(function: ast.FunctionDef) -> str | None:
    """Return the first blocking call in *function*'s own body."""
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            description = _is_blocking_reference(node.func)
            if description is not None:
                return description
    return None


def _local_callees(function: ast.FunctionDef) -> set[str]:
    """Return the same-module helper names *function* calls."""
    callees: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            callee = _local_callee(node.func)
            if callee is not None:
                callees.add(callee)
    return callees


def _blocking_helpers(tree: ast.Module) -> dict[str, str]:
    """Map each blocking plain ``def`` in *tree* to why it blocks.

    A helper blocks when it calls something in :data:`BLOCKING_CALLS`
    itself, or when it calls another blocking helper in the same
    module.  The value is a human-readable chain
    (``check_registry() → urllib.request.urlopen``) so a failure says
    where to look.
    """
    functions = _sync_functions(tree)
    reasons: dict[str, str] = {}
    for name, definitions in functions.items():
        for definition in definitions:
            description = _direct_blocking_call(definition)
            if description is not None:
                reasons[name] = description
                break

    for _ in range(_MAX_HELPER_DEPTH):
        grew = False
        for name, definitions in functions.items():
            if name in reasons:
                continue
            for definition in definitions:
                culprit = next(
                    (c for c in sorted(_local_callees(definition)) if c in reasons),
                    None,
                )
                if culprit is not None:
                    reasons[name] = f"{culprit}() → {reasons[culprit]}"
                    grew = True
                    break
        if not grew:
            break
    return reasons


def _source_root() -> pathlib.Path:
    return pathlib.Path(cantrip.__file__).resolve().parent


def _modules() -> list[tuple[str, ast.Module]]:
    """Parse every shipped module, skipping the documented exemptions."""
    root = _source_root()
    parsed: list[tuple[str, ast.Module]] = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root.parent).as_posix()
        if relative in EXEMPT_MODULES:
            continue
        parsed.append((relative, ast.parse(path.read_text(encoding="utf-8"))))
    # Guard the guard: a packaging change that stopped finding modules
    # would make these tests pass vacuously.
    assert len(parsed) > 100, f"only parsed {len(parsed)} modules — is the source root right?"
    return parsed


def test_no_blocking_call_inside_a_coroutine() -> None:
    offenders: list[str] = []
    for relative, tree in _modules():
        visitor = _BlockingCallVisitor()
        visitor.visit(tree)
        offenders.extend(f"{relative}:{lineno}: {call}" for lineno, call in visitor.hits)

    assert not offenders, (
        "Blocking call(s) inside an async def — these freeze the whole event "
        "loop (executor, watcher, concurrent subagents, TUI refresh) until the "
        "child exits.  Use `await async_subprocess.run(...)` or wrap a nested "
        "synchronous helper in `asyncio.to_thread`:\n  " + "\n  ".join(offenders)
    )


def test_no_blocking_helper_called_from_a_coroutine() -> None:
    offenders: list[str] = []
    for relative, tree in _modules():
        helpers = _blocking_helpers(tree)
        if not helpers:
            continue
        visitor = _BlockingHelperVisitor(helpers)
        visitor.visit(tree)
        offenders.extend(f"{relative}:{lineno}: {call}" for lineno, call in visitor.hits)

    assert not offenders, (
        "Coroutine(s) calling a synchronous helper that blocks — the await "
        "boundary is missing, so the whole event loop stops for as long as the "
        "helper does.  Call it as `await asyncio.to_thread(helper, ...)`, or "
        "make the helper a coroutine over `async_subprocess.run`:\n  " + "\n  ".join(offenders)
    )


def _helper_offenders(source: str) -> list[str]:
    """Run the indirect guard over *source* and return its findings."""
    tree = ast.parse(textwrap.dedent(source))
    visitor = _BlockingHelperVisitor(_blocking_helpers(tree))
    visitor.visit(tree)
    return [call for _lineno, call in visitor.hits]


class TestIndirectGuardResolution:
    """Tests for the indirect guard's own resolution rules.

    A guard that quietly stops finding anything is worse than no guard,
    so each rule it relies on gets a fixture of its own.
    """

    def test_flags_a_one_hop_helper(self) -> None:
        assert _helper_offenders("""
            import subprocess

            def _probe():
                return subprocess.run(["juju", "status"])

            async def execute():
                return _probe()
        """) == ["_probe() → subprocess.run"]

    def test_flags_a_helper_chain(self) -> None:
        offenders = _helper_offenders("""
            import subprocess

            def _inner():
                return subprocess.run(["juju"])

            def _outer():
                return _inner()

            async def execute():
                return _outer()
        """)
        assert offenders == ["_outer() → _inner() → subprocess.run"]

    def test_flags_a_method_on_self(self) -> None:
        assert _helper_offenders("""
            import subprocess

            class Tool:
                def _probe(self):
                    return subprocess.run(["juju"])

                async def execute(self):
                    return self._probe()
        """) == ["_probe() → subprocess.run"]

    def test_accepts_a_helper_handed_to_to_thread(self) -> None:
        assert not _helper_offenders("""
            import asyncio
            import subprocess

            def _probe():
                return subprocess.run(["juju"])

            async def execute():
                return await asyncio.to_thread(_probe)
        """)

    def test_ignores_a_method_on_an_unrelated_object(self) -> None:
        """``client.run(...)`` is not the module's own ``run`` helper."""
        assert not _helper_offenders("""
            import subprocess

            def run():
                return subprocess.run(["juju"])

            async def execute(client):
                return await client.run()
        """)

    def test_ignores_a_blocking_helper_no_coroutine_calls(self) -> None:
        assert not _helper_offenders("""
            import subprocess

            def _probe():
                return subprocess.run(["juju"])

            def sync_caller():
                return _probe()
        """)

    def test_ignores_a_helper_called_from_a_nested_sync_def(self) -> None:
        """The ``to_thread(lambda: ...)`` shape, where blocking is the point."""
        assert not _helper_offenders("""
            import asyncio
            import subprocess

            def _probe():
                return subprocess.run(["juju"])

            async def execute():
                def _both():
                    return _probe(), _probe()

                return await asyncio.to_thread(_both)
        """)

    def test_flags_a_registered_cross_module_seam(self) -> None:
        """A dotted seam from :data:`BLOCKING_CALLS` resolves too."""
        assert _helper_offenders("""
            from cantrip.agent.tools import juju_subprocess

            def _status(app):
                return juju_subprocess.run_juju(["status", app])

            async def execute(app):
                return _status(app)
        """) == ["_status() → juju_subprocess.run_juju"]
