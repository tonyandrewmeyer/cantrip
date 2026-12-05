"""Tests for acceptance testing tools."""

import pathlib
import time
from unittest.mock import MagicMock, patch

import pytest

from cantrip.agent.tools.acceptance import (
    _DESTRUCTIVE_PATTERNS,
    _INTERFACE_PARTNERS,
    AcceptanceReportTool,
    ActionExerciserTool,
    ConfigUnderLoadTool,
    ConfigVariationTool,
    RelationSmokeTool,
    WorkloadEndpointTool,
    _generate_action_params,
    _generate_test_value,
    _load_charm_metadata,
    _verify_relation_data,
)

# ---------------------------------------------------------------------------
# ActionExerciserTool
# ---------------------------------------------------------------------------


class TestActionExerciserTool:
    """Tests for ActionExerciserTool basics."""

    def test_tool_name(self) -> None:
        tool = ActionExerciserTool()
        assert tool.name == "action_exerciser"

    def test_parameters_schema(self) -> None:
        tool = ActionExerciserTool()
        params = tool.parameters
        props = params["properties"]
        assert "app" in props
        assert "path" in props
        assert "model" in props
        assert "skip_destructive" in props
        assert "timeout" in props
        assert params["required"] == ["app"]

    @pytest.mark.asyncio
    async def test_missing_app(self) -> None:
        tool = ActionExerciserTool()
        result = await tool.execute(app="")
        assert not result.success
        assert "app parameter is required" in (result.error or "")

    @pytest.mark.asyncio
    async def test_no_juju(self) -> None:
        tool = ActionExerciserTool()
        with patch("shutil.which", return_value=None):
            result = await tool.execute(app="myapp")
        assert not result.success
        assert "juju CLI not found" in (result.error or "")

    @pytest.mark.asyncio
    async def test_no_actions(self, tmp_path: pathlib.Path) -> None:
        """Charm with no actions produces a clean report."""
        charmcraft = tmp_path / "charmcraft.yaml"
        charmcraft.write_text("name: test-charm\n")

        tool = ActionExerciserTool()
        with patch("shutil.which", return_value="/usr/bin/juju"):
            result = await tool.execute(app="test-charm", path=str(tmp_path))
        assert result.success
        assert result.data["actions_tested"] == 0

    @pytest.mark.asyncio
    async def test_destructive_actions_skipped(self, tmp_path: pathlib.Path) -> None:
        """Destructive actions are skipped by default."""
        charmcraft = tmp_path / "charmcraft.yaml"
        charmcraft.write_text(
            "name: test-charm\n"
            "actions:\n"
            "  delete-data:\n"
            "    description: Dangerous\n"
            "  get-status:\n"
            "    description: Safe\n"
        )

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = '{"status": "completed"}'
        mock_proc.stderr = ""

        tool = ActionExerciserTool()
        with (
            patch("shutil.which", return_value="/usr/bin/juju"),
            patch("subprocess.run", return_value=mock_proc),
        ):
            result = await tool.execute(app="test-charm", path=str(tmp_path))

        assert result.data["actions_skipped"] == 1
        assert result.data["actions_tested"] == 1

    @pytest.mark.asyncio
    async def test_skip_destructive_false(self, tmp_path: pathlib.Path) -> None:
        """When skip_destructive=False, all actions run."""
        charmcraft = tmp_path / "charmcraft.yaml"
        charmcraft.write_text(
            "name: test-charm\n"
            "actions:\n"
            "  delete-data:\n"
            "    description: Dangerous\n"
            "  get-status:\n"
            "    description: Safe\n"
        )

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = "{}"
        mock_proc.stderr = ""

        tool = ActionExerciserTool()
        with (
            patch("shutil.which", return_value="/usr/bin/juju"),
            patch("subprocess.run", return_value=mock_proc),
        ):
            result = await tool.execute(
                app="test-charm",
                path=str(tmp_path),
                skip_destructive=False,
            )

        assert result.data["actions_skipped"] == 0
        assert result.data["actions_tested"] == 2


# ---------------------------------------------------------------------------
# _load_charm_metadata — split-yaml legacy shape
# ---------------------------------------------------------------------------


class TestLoadCharmMetadata:
    """``_load_charm_metadata`` must merge legacy split-yaml charms.

    Pre-fix the helper read only ``charmcraft.yaml``, so a charm with
    actions in ``actions.yaml`` (or relations in ``metadata.yaml``,
    options in ``config.yaml``) would silently report "nothing to
    test" from every acceptance tool.  Each test pins one shape.
    """

    def test_no_files_returns_none(self, tmp_path: pathlib.Path) -> None:
        assert _load_charm_metadata(tmp_path) is None

    def test_charmcraft_only(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "charmcraft.yaml").write_text("name: c\nactions:\n  go: {description: ok}\n")
        merged = _load_charm_metadata(tmp_path)
        assert merged is not None
        assert merged["actions"] == {"go": {"description": "ok"}}

    def test_legacy_actions_yaml(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "charmcraft.yaml").write_text("name: c\n")
        (tmp_path / "actions.yaml").write_text(
            "go:\n  description: ok\nstop:\n  description: also ok\n"
        )
        merged = _load_charm_metadata(tmp_path)
        assert merged is not None
        assert set(merged["actions"]) == {"go", "stop"}

    def test_charmcraft_actions_win_over_legacy(self, tmp_path: pathlib.Path) -> None:
        """charmcraft.yaml's ``actions:`` block beats a legacy actions.yaml."""
        (tmp_path / "charmcraft.yaml").write_text(
            "name: c\nactions:\n  go: {description: from-charmcraft}\n"
        )
        (tmp_path / "actions.yaml").write_text("ignored: {description: legacy}\n")
        merged = _load_charm_metadata(tmp_path)
        assert merged is not None
        assert merged["actions"] == {"go": {"description": "from-charmcraft"}}

    def test_legacy_metadata_yaml_relations(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "metadata.yaml").write_text(
            "name: c\nrequires:\n  db:\n    interface: pgsql\n"
        )
        merged = _load_charm_metadata(tmp_path)
        assert merged is not None
        assert merged["requires"] == {"db": {"interface": "pgsql"}}

    def test_legacy_config_yaml(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "charmcraft.yaml").write_text("name: c\n")
        (tmp_path / "config.yaml").write_text(
            "options:\n  port:\n    type: int\n    default: 80\n"
        )
        merged = _load_charm_metadata(tmp_path)
        assert merged is not None
        # Promoted into the charmcraft.yaml shape: config.options.<key>.
        assert merged["config"]["options"]["port"]["type"] == "int"

    def test_charmcraft_config_wins_over_legacy(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "charmcraft.yaml").write_text(
            "name: c\nconfig:\n  options:\n    port: {type: int, default: 80}\n"
        )
        (tmp_path / "config.yaml").write_text("options:\n  ignored:\n    type: string\n")
        merged = _load_charm_metadata(tmp_path)
        assert merged is not None
        assert "ignored" not in merged["config"]["options"]
        assert merged["config"]["options"]["port"]["default"] == 80

    def test_malformed_yaml_falls_back(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "charmcraft.yaml").write_text("name: c\n: bad\n")
        # Malformed file is treated as empty; no crash even if every file
        # is malformed except none — return None.
        assert _load_charm_metadata(tmp_path) is None

    def test_split_only_no_charmcraft(self, tmp_path: pathlib.Path) -> None:
        """A pure legacy charm (no charmcraft.yaml) still parses."""
        (tmp_path / "metadata.yaml").write_text(
            "name: legacy\nprovides:\n  http:\n    interface: http\n"
        )
        (tmp_path / "actions.yaml").write_text("ping: {description: pong}\n")
        merged = _load_charm_metadata(tmp_path)
        assert merged is not None
        assert merged["name"] == "legacy"
        assert merged["provides"] == {"http": {"interface": "http"}}
        assert merged["actions"] == {"ping": {"description": "pong"}}


# ---------------------------------------------------------------------------
# Destructive pattern matching
# ---------------------------------------------------------------------------


class TestDestructivePatterns:
    """Tests for the destructive action name regex."""

    @pytest.mark.parametrize(
        "name",
        [
            "delete-data",
            "destroy-cluster",
            "reset-config",
            "purge-logs",
            "wipe-storage",
            "remove-user",
            "drop-table",
            "erase-history",
            "nuke-everything",
        ],
    )
    def test_destructive_names_match(self, name: str) -> None:
        assert _DESTRUCTIVE_PATTERNS.match(name)

    @pytest.mark.parametrize(
        "name",
        ["get-status", "create-backup", "list-users", "health-check", "restart"],
    )
    def test_safe_names_do_not_match(self, name: str) -> None:
        assert not _DESTRUCTIVE_PATTERNS.match(name)


# ---------------------------------------------------------------------------
# Action parameter generation
# ---------------------------------------------------------------------------


class TestGenerateActionParams:
    """Tests for _generate_action_params helper."""

    def test_empty_spec(self) -> None:
        assert _generate_action_params({}) == {}

    def test_default_values(self) -> None:
        spec = {"params": {"name": {"type": "string", "default": "hello"}}}
        assert _generate_action_params(spec) == {"name": "hello"}

    def test_boolean_type(self) -> None:
        spec = {"params": {"force": {"type": "boolean"}}}
        assert _generate_action_params(spec) == {"force": "true"}

    def test_integer_with_minimum(self) -> None:
        spec = {"params": {"count": {"type": "integer", "minimum": 5}}}
        assert _generate_action_params(spec) == {"count": "5"}

    def test_string_with_enum(self) -> None:
        spec = {"params": {"level": {"type": "string", "enum": ["low", "high"]}}}
        assert _generate_action_params(spec) == {"level": "low"}

    def test_string_without_enum(self) -> None:
        spec = {"params": {"name": {"type": "string"}}}
        assert _generate_action_params(spec) == {"name": "test"}


# ---------------------------------------------------------------------------
# Config test value generation
# ---------------------------------------------------------------------------


class TestGenerateTestValue:
    """Tests for _generate_test_value helper."""

    def test_boolean_toggle_true(self) -> None:
        assert _generate_test_value("boolean", True) == "false"

    def test_boolean_toggle_false(self) -> None:
        assert _generate_test_value("boolean", False) == "true"

    def test_boolean_toggle_none(self) -> None:
        assert _generate_test_value("boolean", None) == "true"

    def test_int_increment(self) -> None:
        assert _generate_test_value("int", 8080) == "8081"

    def test_int_from_none(self) -> None:
        assert _generate_test_value("int", None) == "1"

    def test_float_increment(self) -> None:
        assert _generate_test_value("float", 1.0) == "1.5"

    def test_string_with_default(self) -> None:
        assert _generate_test_value("string", "foo") == "foo-test"

    def test_string_empty(self) -> None:
        assert _generate_test_value("string", "") == "test-value"

    def test_unknown_type(self) -> None:
        assert _generate_test_value("unknown", None) is None


# ---------------------------------------------------------------------------
# RelationSmokeTool
# ---------------------------------------------------------------------------


class TestRelationSmokeTool:
    """Tests for RelationSmokeTool basics."""

    def test_tool_name(self) -> None:
        tool = RelationSmokeTool()
        assert tool.name == "relation_smoke_test"

    def test_parameters_schema(self) -> None:
        tool = RelationSmokeTool()
        params = tool.parameters
        props = params["properties"]
        assert "app" in props
        assert "path" in props
        assert "skip_endpoints" in props
        assert params["required"] == ["app"]

    @pytest.mark.asyncio
    async def test_missing_app(self) -> None:
        tool = RelationSmokeTool()
        result = await tool.execute(app="")
        assert not result.success

    @pytest.mark.asyncio
    async def test_no_relations(self, tmp_path: pathlib.Path) -> None:
        """Charm with no relations produces a clean report."""
        charmcraft = tmp_path / "charmcraft.yaml"
        charmcraft.write_text("name: test-charm\n")

        tool = RelationSmokeTool()
        with patch("shutil.which", return_value="/usr/bin/juju"):
            result = await tool.execute(app="test-charm", path=str(tmp_path))
        assert result.success
        assert result.data["endpoints_tested"] == 0

    @pytest.mark.asyncio
    async def test_peer_relations_skipped(self, tmp_path: pathlib.Path) -> None:
        """Peer relations should be skipped (tested via scaling instead)."""
        charmcraft = tmp_path / "charmcraft.yaml"
        charmcraft.write_text("name: test-charm\npeers:\n  cluster:\n    interface: cluster\n")

        tool = RelationSmokeTool()
        with patch("shutil.which", return_value="/usr/bin/juju"):
            result = await tool.execute(app="test-charm", path=str(tmp_path))
        assert result.success
        # Peer was recorded but not "tested" (skipped).
        assert result.data["endpoints_tested"] == 0


# ---------------------------------------------------------------------------
# Interface partner mapping
# ---------------------------------------------------------------------------


class TestInterfacePartners:
    """Tests for the _INTERFACE_PARTNERS mapping."""

    def test_common_interfaces_covered(self) -> None:
        for interface in (
            "mysql_client",
            "pgsql",
            "ingress",
            "grafana-dashboard",
            "metrics-endpoint",
            "logging",
            "tracing",
        ):
            assert interface in _INTERFACE_PARTNERS, f"{interface} missing"

    def test_partners_are_strings(self) -> None:
        for interface, partner in _INTERFACE_PARTNERS.items():
            assert isinstance(partner, str), f"{interface} partner is not a string"

    def test_identity_platform_interfaces_covered(self) -> None:
        # Smoke-test partners for the five Canonical Identity Platform
        # relations the identity-platform skill teaches the agent to use.
        assert _INTERFACE_PARTNERS["oauth"] == "hydra"
        assert _INTERFACE_PARTNERS["oauth-cli"] == "hydra"
        assert _INTERFACE_PARTNERS["oidc-info"] == "hydra"
        assert _INTERFACE_PARTNERS["hydra-token-introspect"] == "hydra"
        assert _INTERFACE_PARTNERS["kratos-external-idp"] == "kratos"


# ---------------------------------------------------------------------------
# WorkloadEndpointTool
# ---------------------------------------------------------------------------


class TestWorkloadEndpointTool:
    """Tests for WorkloadEndpointTool basics."""

    def test_tool_name(self) -> None:
        tool = WorkloadEndpointTool()
        assert tool.name == "workload_endpoint_test"

    def test_parameters_schema(self) -> None:
        tool = WorkloadEndpointTool()
        params = tool.parameters
        props = params["properties"]
        assert "app" in props
        assert "endpoints" in props
        assert "timeout" in props
        assert params["required"] == ["app"]

    @pytest.mark.asyncio
    async def test_missing_app(self) -> None:
        tool = WorkloadEndpointTool()
        result = await tool.execute(app="")
        assert not result.success

    @pytest.mark.asyncio
    async def test_no_endpoints(self, tmp_path: pathlib.Path) -> None:
        """Charm with no container ports produces a clean report."""
        charmcraft = tmp_path / "charmcraft.yaml"
        charmcraft.write_text("name: test-charm\n")

        mock_status = MagicMock()
        mock_status.returncode = 0
        mock_status.stdout = '{"applications": {}}'

        tool = WorkloadEndpointTool()
        with (
            patch("shutil.which", return_value="/usr/bin/juju"),
            patch(
                "cantrip.agent.tools.juju_subprocess.run_juju",
                return_value=mock_status,
            ),
        ):
            result = await tool.execute(app="test-charm", path=str(tmp_path))
        assert result.success
        assert result.data["endpoints_tested"] == 0

    def test_discover_endpoints_from_metadata(self, tmp_path: pathlib.Path) -> None:
        """Container ports in charmcraft.yaml are discovered."""
        charmcraft = tmp_path / "charmcraft.yaml"
        charmcraft.write_text(
            "name: test-charm\ncontainers:\n  app:\n    ports:\n      - target: 8080\n"
        )
        probes = WorkloadEndpointTool._discover_endpoints(str(tmp_path), "10.0.0.1")
        # Should find port 8080 plus health paths.
        ports = [p.get("port") for p in probes if p.get("port")]
        assert 8080 in ports


# ---------------------------------------------------------------------------
# ConfigVariationTool
# ---------------------------------------------------------------------------


class TestConfigVariationTool:
    """Tests for ConfigVariationTool basics."""

    def test_tool_name(self) -> None:
        tool = ConfigVariationTool()
        assert tool.name == "config_variation_test"

    def test_parameters_schema(self) -> None:
        tool = ConfigVariationTool()
        params = tool.parameters
        props = params["properties"]
        assert "app" in props
        assert "skip_options" in props
        assert params["required"] == ["app"]

    @pytest.mark.asyncio
    async def test_missing_app(self) -> None:
        tool = ConfigVariationTool()
        result = await tool.execute(app="")
        assert not result.success

    @pytest.mark.asyncio
    async def test_no_config(self, tmp_path: pathlib.Path) -> None:
        """Charm with no config produces a clean report."""
        charmcraft = tmp_path / "charmcraft.yaml"
        charmcraft.write_text("name: test-charm\n")

        tool = ConfigVariationTool()
        with patch("shutil.which", return_value="/usr/bin/juju"):
            result = await tool.execute(app="test-charm", path=str(tmp_path))
        assert result.success
        assert result.data["options_tested"] == 0

    @pytest.mark.asyncio
    async def test_path_options_skipped(self, tmp_path: pathlib.Path) -> None:
        """Config options with 'path' in the name should be skipped."""
        charmcraft = tmp_path / "charmcraft.yaml"
        charmcraft.write_text(
            "name: test-charm\n"
            "config:\n"
            "  options:\n"
            "    data-path:\n"
            "      type: string\n"
            "      default: /data\n"
            "    port:\n"
            "      type: int\n"
            "      default: 8080\n"
        )

        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_proc.stdout = ""
        mock_proc.stderr = ""

        tool = ConfigVariationTool()
        with (
            patch("shutil.which", return_value="/usr/bin/juju"),
            patch(
                "cantrip.agent.tools.juju_subprocess.run_juju",
                return_value=mock_proc,
            ),
            patch(
                "cantrip.agent.tools.juju_subprocess.wait_for_app",
                return_value=True,
            ),
        ):
            result = await tool.execute(app="test-charm", path=str(tmp_path))

        # data-path should be skipped, port should be tested.
        assert result.data["options_tested"] == 1


# ---------------------------------------------------------------------------
# AcceptanceReportTool
# ---------------------------------------------------------------------------


class TestAcceptanceReportTool:
    """Tests for AcceptanceReportTool basics."""

    def test_tool_name(self) -> None:
        tool = AcceptanceReportTool()
        assert tool.name == "acceptance_report"

    def test_parameters_schema(self) -> None:
        tool = AcceptanceReportTool()
        params = tool.parameters
        props = params["properties"]
        assert "app" in props
        assert "actions" in props
        assert "relations" in props
        assert "endpoints" in props
        assert "config" in props
        assert "lifecycle" in props
        assert params["required"] == ["app"]

    @pytest.mark.asyncio
    async def test_missing_app(self) -> None:
        tool = AcceptanceReportTool()
        result = await tool.execute(app="")
        assert not result.success

    @pytest.mark.asyncio
    async def test_no_sections(self, tmp_path: pathlib.Path) -> None:
        """No sections provided should fail."""
        tool = AcceptanceReportTool()
        result = await tool.execute(app="myapp", path=str(tmp_path))
        assert not result.success
        assert "No acceptance test results" in (result.error or "")

    @pytest.mark.asyncio
    async def test_writes_acceptance_md(self, tmp_path: pathlib.Path) -> None:
        """Report tool writes ACCEPTANCE.md to the charm directory."""
        tool = AcceptanceReportTool()
        result = await tool.execute(
            app="myapp",
            path=str(tmp_path),
            actions="## Actions\nAll passed.",
            config="## Config\nAll settled.",
        )
        assert result.success
        assert result.data["section_count"] == 2
        acceptance_file = tmp_path / "ACCEPTANCE.md"
        assert acceptance_file.exists()
        content = acceptance_file.read_text()
        assert "myapp" in content
        assert "Actions" in content
        assert "Config" in content


# ---------------------------------------------------------------------------
# Autodeploy chaining
# ---------------------------------------------------------------------------


class TestAcceptanceAutodeploy:
    """Tests for acceptance test chaining in autodeploy."""

    def test_test_task_chains_to_acceptance(self) -> None:
        from cantrip.agent.autodeploy import tasks_after_test
        from cantrip.agent.queue import AgentTask, TaskCategory, TaskStatus

        task = AgentTask(
            id="test-1",
            title="Run integration tests",
            category=TaskCategory.TEST,
        )
        task.status = TaskStatus.DONE

        follow_ups = tasks_after_test(task)
        assert len(follow_ups) == 1
        assert follow_ups[0].title.startswith("Acceptance test:")
        assert follow_ups[0].category == TaskCategory.TEST

    def test_acceptance_chains_to_demo(self) -> None:
        from cantrip.agent.autodeploy import tasks_after_acceptance
        from cantrip.agent.queue import AgentTask, TaskCategory, TaskStatus

        task = AgentTask(
            id="accept-1",
            title="Acceptance test: put the charm through its paces",
            category=TaskCategory.TEST,
        )
        task.status = TaskStatus.DONE

        follow_ups = tasks_after_acceptance(task)
        assert len(follow_ups) == 2
        assert "demo" in follow_ups[0].title.lower()
        assert follow_ups[0].category == TaskCategory.BUILD
        # Second follow-up is the operability assessment.
        assert "operability" in follow_ups[1].title.lower()
        assert follow_ups[1].category == TaskCategory.RESEARCH

    def test_acceptance_does_not_chain_to_itself(self) -> None:
        from cantrip.agent.autodeploy import tasks_after_test
        from cantrip.agent.queue import AgentTask, TaskCategory, TaskStatus

        task = AgentTask(
            id="accept-1",
            title="Acceptance test: put the charm through its paces",
            category=TaskCategory.TEST,
        )
        task.status = TaskStatus.DONE

        follow_ups = tasks_after_test(task)
        assert len(follow_ups) == 0

    def test_demo_does_not_chain_to_acceptance(self) -> None:
        from cantrip.agent.autodeploy import tasks_after_test
        from cantrip.agent.queue import AgentTask, TaskCategory, TaskStatus

        task = AgentTask(
            id="demo-test-1",
            title="Generate demo validation",
            category=TaskCategory.TEST,
        )
        task.status = TaskStatus.DONE

        follow_ups = tasks_after_test(task)
        assert len(follow_ups) == 0

    def test_non_acceptance_does_not_trigger_demo(self) -> None:
        from cantrip.agent.autodeploy import tasks_after_acceptance
        from cantrip.agent.queue import AgentTask, TaskCategory, TaskStatus

        task = AgentTask(
            id="test-1",
            title="Run integration tests",
            category=TaskCategory.TEST,
        )
        task.status = TaskStatus.DONE

        follow_ups = tasks_after_acceptance(task)
        assert len(follow_ups) == 0


# ---------------------------------------------------------------------------
# TestVerifyRelationData
# ---------------------------------------------------------------------------


class TestVerifyRelationData:
    """Tests for _verify_relation_data — databag content verification."""

    def test_detects_meaningful_app_data(self) -> None:
        show_output = {
            "myapp/0": {
                "relation-info": [
                    {
                        "endpoint": "database",
                        "application-data": {"connection-string": "postgresql://..."},
                        "related-units": {},
                    }
                ]
            }
        }
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = __import__("json").dumps(show_output)

        with patch("subprocess.run", return_value=mock_result):
            has_data, notes = _verify_relation_data("myapp/0", "database", None)

        assert has_data is True
        assert "connection-string" in notes

    def test_address_only_is_empty(self) -> None:
        show_output = {
            "myapp/0": {
                "relation-info": [
                    {
                        "endpoint": "database",
                        "application-data": {},
                        "related-units": {
                            "pg/0": {
                                "data": {
                                    "ingress-address": "10.0.0.1",
                                    "private-address": "10.0.0.1",
                                }
                            }
                        },
                    }
                ]
            }
        }
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = __import__("json").dumps(show_output)

        with patch("subprocess.run", return_value=mock_result):
            has_data, notes = _verify_relation_data("myapp/0", "database", None)

        assert has_data is False
        assert "empty" in notes.lower()

    def test_cli_failure(self) -> None:
        mock_result = MagicMock()
        mock_result.returncode = 1

        with patch("subprocess.run", return_value=mock_result):
            has_data, _notes = _verify_relation_data("myapp/0", "database", None)

        assert has_data is False


# ---------------------------------------------------------------------------
# TestConfigUnderLoadTool
# ---------------------------------------------------------------------------


class TestConfigUnderLoadTool:
    """Tests for ConfigUnderLoadTool."""

    def test_tool_properties(self) -> None:
        tool = ConfigUnderLoadTool()
        assert tool.name == "config_under_load_test"
        assert "app" in tool.parameters["required"]
        assert "config_key" in tool.parameters["required"]
        assert "health_url" in tool.parameters["required"]

    @pytest.mark.asyncio()
    async def test_no_juju(self) -> None:
        tool = ConfigUnderLoadTool()
        with patch("shutil.which", return_value=None):
            result = await tool.execute(
                app="myapp",
                config_key="port",
                config_value="9090",
                health_url="http://10.0.0.1:8080/health",
            )
        assert result.success is False

    @pytest.mark.asyncio()
    async def test_all_probes_pass(self) -> None:
        tool = ConfigUnderLoadTool()

        # Mock curl returning 200 for all probes.
        curl_result = MagicMock()
        curl_result.returncode = 0
        curl_result.stdout = "200"

        config_result = MagicMock()
        config_result.returncode = 0

        def _mock_run(cmd, **_kwargs):
            if cmd[0] == "curl":
                return curl_result
            return config_result

        with (
            patch("shutil.which", return_value="/usr/bin/juju"),
            patch("subprocess.run", side_effect=_mock_run),
        ):
            result = await tool.execute(
                app="myapp",
                config_key="port",
                config_value="9090",
                health_url="http://10.0.0.1:8080/health",
                probe_count=3,
                probe_interval=0.01,
            )

        assert result.success is True
        assert result.data["errors"] == 0
        assert result.data["verdict"] == "pass"
        assert len(result.data["probes"]) == 3

    @pytest.mark.asyncio()
    async def test_probes_continue_while_the_config_change_is_in_flight(self) -> None:
        """The whole point of the tool: probe *during* the config change.

        ``execute`` gathers the probe loop and the config change as two
        coroutines, but a blocking ``subprocess.run`` in either one pins
        the event loop — so ``juju config`` taking a second or two meant
        no probe was recorded for exactly the window the test exists to
        measure.  Make the config call slow and assert at least one
        probe lands between its start and its end.
        """
        tool = ConfigUnderLoadTool()
        timeline: list[str] = []
        config_seconds = 0.1

        curl_result = MagicMock()
        curl_result.returncode = 0
        curl_result.stdout = "200"

        config_result = MagicMock()
        config_result.returncode = 0

        def _mock_run(cmd, **_kwargs):
            if cmd[0] == "curl":
                timeline.append("probe")
                return curl_result
            if "--reset" in cmd:
                return config_result
            timeline.append("config-start")
            time.sleep(config_seconds)
            timeline.append("config-end")
            return config_result

        with (
            patch("shutil.which", return_value="/usr/bin/juju"),
            patch("subprocess.run", side_effect=_mock_run),
        ):
            result = await tool.execute(
                app="myapp",
                config_key="port",
                config_value="9090",
                health_url="http://10.0.0.1:8080/health",
                probe_count=30,
                probe_interval=0.01,
            )

        assert result.success is True
        start = timeline.index("config-start")
        end = timeline.index("config-end")
        overlapping = timeline[start + 1 : end].count("probe")
        assert overlapping >= 1, f"no probe overlapped the config change: {timeline}"
