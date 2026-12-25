"""Integration tests: slash-command dispatch end to end.

The unit tests under ``tests/unit/agent/commands/`` pin argument
parsing and branch coverage for each handler, usually against a
``MagicMock`` agent.  These tests instead drive a real
:class:`~cantrip.agent.core.CantripAgent` through the dispatcher seam
(user text → :func:`slash.dispatch` → command module → effect on agent
state or output), so a wiring regression — a verb dropped from the
dispatcher, a handler reading a stale attribute, an exception escaping
the last-line-of-defence wrapper, or a slash command leaking through
to the LLM — fails here even when every unit test still passes.

The print-mode tests go one hop further out and enter through
``print_mode._run_async``, the same entry point ``cantrip run --print``
uses, so they also cover the "is this a slash command or a goal?"
decision a surface makes before the LLM is reached.
"""

import pathlib

import pytest

from cantrip import print_mode
from cantrip.agent.commands import budget as budget_commands
from cantrip.agent.commands import slash
from cantrip.agent.core import CantripAgent
from cantrip.agent.goal_budget import GoalBudget
from cantrip.agent.queue import AgentTask, TaskCategory, TaskStatus
from cantrip.llm import base as llm
from tests.support.providers import CallbackProvider


def _recording_provider() -> tuple[CallbackProvider, list[list[llm.Message]]]:
    """Return a provider that records each call's messages and replies with usage.

    Every reply carries a fixed token count so ``/cost`` has real
    numbers to report after an LLM turn.
    """
    calls: list[list[llm.Message]] = []

    def _reply(messages: list[llm.Message], _tools: list[llm.Tool] | None) -> llm.Response:
        calls.append(list(messages))
        return llm.Response(
            content="Plain reply.",
            usage={"prompt_tokens": 120, "completion_tokens": 30},
        )

    return CallbackProvider(_reply), calls


@pytest.fixture
def isolated_state(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """Point ``XDG_STATE_HOME`` at a temporary directory.

    The dispatcher's error path writes a traceback to the diagnostics
    log; without this the test would append to the developer's real
    ``~/.local/state/cantrip/diagnostics.log``.
    """
    state_home = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state_home))
    return state_home


@pytest.mark.integration
class TestPrintModeSlashDispatch:
    """Slash commands entered via ``cantrip run --print`` never reach the LLM."""

    @pytest.mark.asyncio
    async def test_budget_mutates_state_without_llm_call(
        self, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
    ):
        """``/budget --max-iterations N`` sets the cap on the live agent state."""
        provider, calls = _recording_provider()
        agent = CantripAgent(provider=provider, charm_path=tmp_path)
        assert agent.state.goal_budget is None

        exit_code = await print_mode._run_async(
            agent, "/budget --max-iterations 7", json_output=False
        )

        assert exit_code == 0
        assert calls == []
        assert agent.state.goal_budget is not None
        assert agent.state.goal_budget.max_iterations == 7
        out = capsys.readouterr().out
        assert "Goal budget updated" in out
        assert "iterations 0/7" in out

    @pytest.mark.asyncio
    async def test_cost_reports_usage_from_previous_turn(
        self, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
    ):
        """``/cost`` reads the token totals a real LLM turn wrote to the store."""
        provider, calls = _recording_provider()
        agent = CantripAgent(provider=provider, charm_path=tmp_path)
        await agent.process_message("hello")
        llm_calls_before = len(calls)
        assert llm_calls_before >= 1
        capsys.readouterr()

        exit_code = await print_mode._run_async(agent, "/cost", json_output=False)

        assert exit_code == 0
        assert len(calls) == llm_calls_before
        out = capsys.readouterr().out
        assert "Token usage" in out
        # Formatting is pinned by the unit tests; here it is enough that
        # the totals are non-zero rather than the "no tokens" fallback.
        assert "No tokens used yet" not in out
        assert "No usage data available" not in out

    @pytest.mark.asyncio
    async def test_unknown_slash_command_falls_through_to_llm(self, tmp_path: pathlib.Path):
        """An unrecognised ``/verb`` is treated as an ordinary goal.

        The dispatcher returns ``None`` for verbs it does not own, and
        print mode must then hand the text to the conversation loop
        rather than swallowing it or exiting early.
        """
        provider, calls = _recording_provider()
        agent = CantripAgent(provider=provider, charm_path=tmp_path)

        exit_code = await print_mode._run_async(
            agent, "/definitely-not-a-command please", json_output=False
        )

        assert exit_code == 0
        assert calls, "unknown slash command should have reached the LLM"
        user_texts = [m.content for m in calls[0] if m.role == llm.Role.USER]
        assert "/definitely-not-a-command please" in user_texts


@pytest.mark.integration
class TestDispatcherAgainstRealAgent:
    """Dispatcher behaviour that depends on real agent collaborators."""

    def test_unknown_verb_returns_none(self, tmp_path: pathlib.Path):
        """The dispatcher signals "not mine" with ``None`` on a real agent.

        A real agent carries a ``CustomCommandRegistry``, so this also
        checks the custom-command fall-through does not claim verbs it
        has no file for.
        """
        provider, _ = _recording_provider()
        agent = CantripAgent(provider=provider, charm_path=tmp_path)

        assert slash.dispatch(agent, "/definitely-not-a-command") is None

    def test_verb_matching_is_case_insensitive(self, tmp_path: pathlib.Path):
        """``/BUDGET`` routes to the same handler as ``/budget``."""
        provider, _ = _recording_provider()
        agent = CantripAgent(provider=provider, charm_path=tmp_path)

        result = slash.dispatch(agent, "/BUDGET --max-iterations 3")

        assert result is not None
        assert agent.state.goal_budget is not None
        assert agent.state.goal_budget.max_iterations == 3

    def test_budget_raise_unblocks_budget_blocked_tasks(self, tmp_path: pathlib.Path):
        """Raising the cap moves budget-blocked tasks back to pending.

        Only tasks blocked by the goal budget move; a task blocked for
        another reason stays blocked.
        """
        provider, _ = _recording_provider()
        agent = CantripAgent(provider=provider, charm_path=tmp_path)
        agent.state.goal_budget = GoalBudget(max_iterations=1)
        queue = agent.work_queue
        queue.add_task(AgentTask(id="capped", title="Capped", category=TaskCategory.BUILD))
        queue.add_task(AgentTask(id="other", title="Other", category=TaskCategory.BUILD))
        queue.set_blocked("capped", "Goal budget exceeded: 1 iterations (cap: 1).")
        queue.set_blocked("other", "Waiting on user input.")

        result = slash.dispatch(agent, "/budget --max-iterations 10")

        assert result is not None
        assert "Goal budget updated" in result.text
        capped = queue.get_task("capped")
        other = queue.get_task("other")
        assert capped is not None
        assert other is not None
        assert capped.status == TaskStatus.PENDING
        assert other.status == TaskStatus.BLOCKED

    def test_handler_exception_is_contained_and_logged(
        self,
        tmp_path: pathlib.Path,
        isolated_state: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """A failure deep in a command module becomes a friendly chat message.

        The traceback lands in the diagnostics log rather than
        propagating to the surface, and the agent remains usable for
        the next command.
        """
        provider, _ = _recording_provider()
        agent = CantripAgent(provider=provider, charm_path=tmp_path)
        agent.state.goal_budget = GoalBudget(max_iterations=5)

        def _boom(*_args: object, **_kwargs: object) -> object:
            raise RuntimeError("simulated store failure")

        monkeypatch.setattr(budget_commands, "measure_usage", _boom)

        result = slash.dispatch(agent, "/budget")

        assert result is not None
        assert "something went wrong" in result.text
        assert "simulated store failure" not in result.text
        log_file = isolated_state / "cantrip" / "diagnostics.log"
        assert log_file.exists()
        assert "simulated store failure" in log_file.read_text(encoding="utf-8")

        # The dispatcher must still route subsequent commands normally.
        follow_up = slash.dispatch(agent, "/budget --clear")
        assert follow_up is not None
        assert agent.state.goal_budget is None
