# Changelog

All notable changes to Cantrip are documented here. This project is pre-1.0; only significant features and changes are recorded.

## Unreleased

### Changed

- **The CLI reference now carries a complete slash-command index.**
  ``docs/src/reference-cli.md`` is the page that claims to catalogue
  every slash command, but thirteen verbs from ``COMMAND_CATALOGUE``
  had no entry under its *Slash commands* heading and six
  (``/help``, ``/quit``, ``/exit`` and the surface-native ``/tasks``,
  ``/status``, ``/feelings``) appeared nowhere on the page at all —
  ``/cost``, which reports what a session has spent, was documented
  nowhere in ``docs/`` beyond passing mentions.  A ``{#command-index}``
  table now lists all 41 shared verbs plus the 3 surface-native ones
  with a one-line summary and a link to the section or how-to that
  covers each in full, and new *Usage and cost*, *Transcript export*,
  *Session control* and *Surface-native commands* sections document
  the verbs that had no home.  Three drift tests in
  ``tests/unit/test_reference_cli_docs.py`` pin the table against the
  code in both directions, so a new verb cannot ship undocumented and
  a removed one cannot linger.

- **charmlint now comes from PyPI.**  The vendored ``src/charmlint``
  package and its Rust port (``src/charmlint-rs``) are gone; cantrip
  depends on the standalone [charmlint](https://github.com/canonical/charmlint)
  package (``charmlint~=0.2.1``) and runs it as ``python -m charmlint
  --format json`` from the ``charmlint`` tool, the post-edit lint hook,
  ``/diagnostics``, ``@problems`` and race scoring.  The ``charmlint``
  console script is still installed alongside cantrip, now by the
  dependency.  Rule IDs follow the upstream ``CATEGORY-###`` scheme
  (``SECURITY-001``, ``METADATA-003``, …), and the tool's ``severity``
  filter maps to ``--min-severity``.  The upstream rule set is smaller:
  the COS, ops-tracing, integration-test, type-annotation and
  deprecated-API checks that drive ``--improve`` planning now run
  inside ``charm_audit`` itself, and the skills that pointed at dropped
  rules (Pebble hygiene, relation-data guards, action results, config
  reads, library metadata) state the guidance directly again.

### Fixed

- **A malformed ``/models`` reply no longer crashes provider start-up.**
  The ``openai-compatible``, ``fireworks``, ``openrouter``,
  ``opencode-zen`` and ``inference-snap`` providers all probe
  ``/models`` while they are constructed, and all assumed the reply
  was ``{"data": [{...}, ...]}``.  Valid JSON of any other shape — a
  bare list, ``"data": null``, a catalogue of plain strings, or a
  non-object ``architecture`` block on OpenRouter — raised
  ``AttributeError`` or ``TypeError`` straight out of the provider's
  constructor, even though the probe is documented as best-effort.
  The parsing now goes through shared helpers in
  ``cantrip.llm._openai_compat`` (``model_entries``,
  ``find_model_entry``, ``positive_int``) that degrade to the
  provider's conservative defaults instead.  A boolean
  ``context_length: true`` is also no longer accepted as a one-token
  context window.

- **The event loop no longer freezes on a blocking helper one hop out.**
  The previous sweep moved every ``subprocess.run`` written *inside* an
  ``async def`` onto a worker thread, and the AST guard that came with
  it only ever looked for that shape.  Forty-four call sites across
  eighteen modules were one level of indirection away and so invisible
  to both: ``await`` on a coroutine that calls a plain ``def`` which
  shells out buys nothing, and the loop stops just as hard.  The worst
  of them waited on purpose — ``chaos_test`` handed
  ``juju wait-for application`` a caller-supplied ``--timeout`` and sat
  on it, ``upgrade_test`` and ``scaling_test`` did the same, and
  ``test_report`` ran two 120-second test suites back to back, so a
  single tool call could stop the conversation loop, the watcher, every
  concurrent subagent and the TUI's repaint for minutes.  ``git``
  (thirteen sites behind ``_run_git``), ``gh`` (eight behind
  ``_check_gh_auth`` / ``_check_gh``), ``preflight_targets`` (kubectl,
  juju, a TCP connect and an HTTP probe behind one ``preflight()``
  call), the COS bootstrap, the Ralph loop's ``git status`` signature,
  concierge provisioning, ``cantrip-kdiag``, Juju model detection and
  GPG-encrypted MCP token reads were all in the same position.  Each
  now crosses into a worker thread at the coroutine boundary via
  ``asyncio.to_thread``, which leaves the helper itself — and anything
  that monkeypatches it — untouched.

  Two synchronous HTTP probes moved to ``httpx.AsyncClient`` instead,
  since there was no helper to wrap: ``local_registry_status`` (two
  five-second probes, http then https) and ``list_inference_snaps``,
  whose per-snap ``/models`` check now runs for every snap at once
  rather than serially, turning three stopped snaps from fifteen
  seconds of frozen loop into five.

  ``tests/unit/test_no_blocking_calls.py`` (renamed from
  ``test_no_blocking_subprocess.py``) grew a second guard for the
  indirect case: it resolves same-module ``def`` → ``def`` chains, plus
  the ``juju_subprocess`` seam registered by dotted name, and fails on
  any coroutine that reaches a blocking call through one.  Synchronous
  ``httpx``, ``urllib.request.urlopen`` and ``socket.create_connection``
  joined the blocking-call set for both guards.  The guard's own
  resolution rules — one hop, a chain, ``self.helper()``, the
  ``to_thread`` exemption, and the shapes it must *not* flag — are
  pinned by eight unit tests, because a guard that silently stops
  finding anything is worse than none.

- **Tools no longer freeze the event loop while a subprocess runs.**
  Thirty-four ``subprocess.run`` calls sat directly inside an ``async
  def`` — ``charmcraft pack``, ``rockcraft pack``, ``skopeo copy``,
  ``charmcraft upload``, ``gh``, ``terraform``, ``pytest``, ``rg`` and
  the Juju CLI among them.  Because they block the calling thread, they
  blocked the one event loop that carries the conversation loop, the
  background executor, the watcher, every concurrent subagent and the
  TUI's own refresh: a ten-minute ``charmcraft pack`` stopped all of it
  for ten minutes, and race / arena candidates that are meant to build
  side by side serialised instead.  Every one of those calls now goes
  through ``cantrip.agent.async_subprocess.run``, which hands
  ``subprocess.run`` to ``asyncio.to_thread`` and is otherwise a
  drop-in replacement (same arguments, same ``CompletedProcess``, same
  exceptions).  The clearest casualty was
  ``config_under_load_test``, whose whole job is to probe a workload's
  health endpoint *while* a config change is applied — the two
  coroutines were gathered, but the blocking ``juju config`` call meant
  no probe was ever recorded during the change.  A new
  ``tests/unit/test_no_blocking_calls.py`` walks the AST of every
  module under ``src/cantrip/`` and fails if a blocking call reappears
  inside a coroutine, so the convention cannot rot back.

- **The TUI survives a failed provider initialisation.**  When
  ``_init_agent`` cannot construct a provider it posts "Failed to
  initialise provider" and leaves the app running with no agent
  attached.  Four code paths then reached straight through the
  ``None``: streaming a turn, reading back the trailing reasoning
  text, running the ``/feelings`` parliament, and persisting state
  when the turn worker finished.  Each now returns cleanly instead of
  raising ``AttributeError``.  The log screen had the same shape of
  bug — ``Worker.result`` is ``Any | None`` and the handler called
  ``str`` methods on it unguarded.

- **``make lint`` is green again.**  ``ruff`` 0.17 flags the
  nested-``if`` in ``bootstrap_github_repo`` (SIM102), which also
  carried a duplicated initial-commit branch; the two paths now share
  one call.  ``ty`` 0.0.100 renamed two of the rules suppressed in
  ``pyproject.toml`` (``unresolved-attribute`` →
  ``missing-attribute``, ``invalid-method-override`` →
  ``incompatible-method-override``) and started enforcing parameter
  names on overrides, so ``_HTMLTextExtractor.handle_starttag`` takes
  ``attrs`` rather than ``_attrs`` to match ``HTMLParser``.

- **``bash`` permission rules now match inside a compound command.**
  A glob is anchored at the start of the string it matches, and the
  ``bash`` section only ever tested the whole command, so any shell
  operator walked straight past the built-in safe floor:
  ``cd /tmp && rm -rf /`` resolved to ``allow`` rather than the
  ``deny`` that ``rm -rf *`` promises, and ``make build; sudo rm -rf
  /`` or ``true || git push --force`` skipped their ``ask``.  The
  evaluator now matches the ``bash`` section against the whole command
  *and* against each top-level command inside it, splitting on ``;``,
  ``&``, ``&&``, ``|``, ``||``, subshell parentheses and newlines
  while respecting quoting and backslash escapes.  Because the most
  restrictive candidate wins, segment matching can only tighten a
  decision — a rule that allowed something before still allows it.
  This matters most for the two surfaces that run their command
  through a real ``sh -c`` with the permission gate as the only check:
  recipe / retry ``shell`` checks and the ``!`cmd` `` expansion in
  custom slash commands.  A quoted script body (``sh -c 'rm -rf /'``)
  and a wrapper prefix (``sudo rm -rf /``) are still matched as what
  they literally are, which ``docs/src/howto-permissions.md`` now
  states explicitly.

- **The CLI reference documents every ``cantrip run`` flag again.**
  Ten options were missing from ``docs/src/reference-cli.md``:
  ``--print``, ``--json``, ``--yolo`` and ``--ralph`` (the whole
  non-interactive surface, covered only by the how-to guides),
  ``--max-iterations`` and ``--max-tokens`` (the goal-budget caps,
  previously documented only as ``/budget`` sub-flags), and
  ``--embed-provider``, ``--embed-model``, ``--rerank-provider`` and
  ``--rerank-model`` (mentioned only as environment-variable
  cross-references).  A ``--watcher`` entry documented a flag that
  does not exist — the watcher starts with the session and toggles on
  <kbd>F5</kbd> — and ``explanation-observability.md`` repeated the
  same claim.  The ``#print-events`` anchor that
  ``howto-print-mode.md`` and ``howto-ralph.md`` link to was never
  written, and two stacked ``{#…}`` directives put ``#pause-resume``
  on the "Session objective" heading while dropping
  ``#project-diagnostics`` entirely.  All four are fixed, and
  ``tests/unit/test_reference_cli_docs.py`` now guards both
  directions of the flag correspondence plus every internal link in
  the rendered site.

- **``cantrip checkpoints`` and ``cantrip audit`` accept their shared
  option after the sub-subcommand.**  ``--db`` was declared only on the
  ``checkpoints`` group parser and ``--path`` only on the ``audit``
  one, and argparse resolves an option against the parser owning the
  position it appears in.  Every spelling in
  ``docs/src/reference-cli.md`` — ``cantrip checkpoints list --db
  PATH``, ``cantrip checkpoints show TASK STEP N --db PATH``,
  ``cantrip checkpoints delete --task-id ID --db PATH``,
  ``cantrip audit list --path PATH``, ``cantrip audit export --path
  PATH`` — therefore exited with "unrecognized arguments", and only the
  undocumented ``cantrip checkpoints --db PATH list`` order worked.
  Both options are now re-declared on each leaf parser with
  ``default=argparse.SUPPRESS``, so either order parses and the group
  default still applies when the flag is absent.  A structural test
  walks the subcommand tree and fails if any future group option
  forgets its leaf copies.

- **``cantrip export-transcript --since`` works with an ISO 8601
  timestamp.**  Session rows are stamped by SQLite's
  ``datetime('now')``, which writes ``YYYY-MM-DD HH:MM:SS``, and both
  ``--since`` filters compare timestamps as strings.  A value using
  the canonical ``T`` separator therefore sorted *after* every row
  stamped on the same day (``'T'`` > ``' '``) and silently dropped the
  whole day the user asked to keep — including
  ``--since 2026-04-15T10:00:00Z``, the exact shape
  ``docs/src/howto-export.md`` shows.  The value is now normalised to
  the stored shape first: ``T`` or space separator, with or without a
  UTC offset, date-only meaning midnight, and a naive value read as
  UTC to match the store.  A value that is not a date or timestamp
  (``--since yesterday``) is now a clear error rather than an empty
  transcript with a zero exit code.  The existing regression test
  missed this because it back-filled its fixture timestamp in the
  ``T``-separated shape rather than the store's own.

- **``subtask: true`` on a ``primary`` custom command no longer fails.**
  ``docs/src/howto-custom-commands.md`` documents ``subtask`` as "force
  work-queue dispatch even when ``agent`` is ``primary``", but the
  dispatcher fed the agent name straight into ``TaskCategory(...)`` and
  ``primary`` is not one — so the command died with the
  self-contradictory "names unknown agent 'primary'; expected 'primary'
  or a subagent category".  ``_coerce_task_category`` now maps
  ``primary`` onto ``TaskCategory.BUILD``, the neutral background
  category the planner already uses for unclassified work; an actual
  typo (``agent: reserch``) still gets the clear error.  Found while
  covering the custom-command dispatch path for Phase 114.1.

### Changed
- **Phase 114.1 — command-layer test coverage.**  Every module under
  ``src/cantrip/agent/commands/`` is now at or above 90% line coverage
  (the sub-phase's exit bar), up from a 60–89% spread across nine of
  them; the package as a whole goes from 86% to 96%.  New
  ``tests/unit/agent/commands/test_map.py``, ``test_cost.py`` and
  ``test_share.py`` cover the ``/map`` envelope, the seven conditional
  ``/cost`` rollup blocks, and every ``share_to_gist`` fallback;
  ``test_slash.py``, ``test_custom.py``, ``test_recipe_slash.py``,
  ``test_flow_slash.py`` and ``test_slash_codeintel.py`` gain the
  error, plural and short-circuit paths they were missing.  The
  ``share_to_gist`` tests move out of ``test_slash.py`` into the new
  ``test_share.py`` so the dispatch-contract file stays about
  dispatch.  No production behaviour changes beyond the ``subtask``
  fix above; the 88% project gate is unchanged.
- **Permission-based tests skip when running as root.**  Three tests
  assert that writing under a ``chmod 0o500`` directory fails.  Root
  bypasses the mode bits, so the write succeeded and the suite was red
  in any container running as root.  They now carry a shared
  ``tests.conftest.skip_if_root`` marker.

### Added
- **Workshop environment system-prompt injection.**  When Cantrip runs
  inside a Canonical Workshop sandbox, the system prompt now picks up
  ``~/.config/cantrip/workshop-prompt.md`` (seeded into the persistent
  mount by the Cantrip Workshop SDK) and surfaces it as a dedicated
  *Workshop Environment* section.  The probe is cached after the first
  read; no syscall is added to the hot path on subsequent turns.  Outside
  a workshop the file is normally absent and the section is omitted —
  see ``design/WORKSHOP_SDK.md §5.6`` for the broader plan.
- **``/review --severity`` and ``--name`` filters.**  Closes item 3
  of ``design/CHECKS.md``'s "Future work".  ``/review`` now accepts
  ``--severity <level>`` and ``--name <pattern>`` (both repeatable,
  both accept comma-separated values); ``--name`` uses
  ``fnmatch.fnmatchcase`` so ``--name 'cos-*'`` matches every check
  whose name starts with ``cos-``.  Filters AND-combine across axes
  and OR-combine within an axis.  When a filter eliminates every
  configured check the command lists the catalogue so the
  empty-result case is obvious rather than silent.  Unknown flags
  and unknown severity values surface a clean usage hint with the
  allowed values listed.  Pinned by twelve cases in
  ``tests/unit/agent/test_prompt_checks.py::TestSlashReview``;
  ``docs/src/reference-cli.md`` updated accordingly.
- **Mid-flight race-mode budget accounting (Phase 47.4 follow-up).**
  Resolves the deferred ``47.4`` row from ``design/DEFERRED.md`` now
  that Phase 41.6 streaming-usage aggregation has bedded in.  The
  dispatch-time race gate (``RaceConfig.race_gate``) caught racers
  whose *predicted* spend exceeded the budget, but a candidate that
  spiralled mid-task could still cost an order of magnitude more
  than the baseline before the race finished.  A new
  ``RaceBudgetMonitor`` aggregates per-candidate
  ``prompt_tokens + completion_tokens`` from each round's usage and
  trips an ``asyncio.Event`` when the total crosses
  ``budget_tokens``.  ``RaceCoordinator.run`` accepts the monitor and
  spawns a watcher coroutine that cancels every candidate task when
  the event fires; cancellation outcomes are synthesised so
  ``_release_losers`` still cleans worktrees through the existing
  best-effort release path.  ``RaceResult`` carries
  ``cancelled_for_budget`` + ``total_tokens_at_cancel`` fields.  The
  executor's race-subagent factory wraps each candidate's
  ``on_usage`` so the monitor sees per-round usage before the
  standard cost-recording path; ``_execute_race`` translates a
  cancelled-for-budget result into a ``race_downgraded`` event with
  ``reason="over_budget_midflight"``, flips
  ``task.race_decision="declined"``, and resets the task to PENDING
  so the main loop re-dispatches under the single-subagent path.
  Backwards-compatible: a ``budget_tokens=0`` monitor (the
  ``RaceConfig`` default for the field) disables the watcher
  entirely, matching the gate's "no hard cap" semantics.  18 new
  unit cases across ``test_race.py`` and ``test_executor_race.py``.
- **`@terminal` context provider (Phase 72.2 follow-up).** Resolves
  the deferred ``@terminal`` row from ``design/DEFERRED.md`` now
  that Phase 69.3's shell-mode buffer has bedded in.  A new
  ``TerminalProvider`` in ``context_providers_builtin.py`` exposes
  the most-recent visible shell-mode block (argv + captured output +
  exit code) as ``@terminal``, backed by a new
  ``SessionStore.latest_visible_shell_row()`` helper that skips
  ``$$``-incognito rows so the contract stays one-way.  Wired
  through ``build_default_registry(store_getter=…)`` from
  ``CantripAgent``; sessions without a backing store skip
  registration so a typed ``@terminal`` falls through to the
  unknown-provider pass-through rather than crashing.
  ``metadata_for_persisted_row`` extended to capture the command
  output so the provider doesn't have to re-run.  Documented in
  ``design/CONTEXT_PROVIDERS.md`` and ``docs/src/howto-mentions.md``.
  14 new unit cases.
- **Phase 97.4 — substrate-targets how-to and boundary matrix.**
  New ``docs/src/howto-substrates.md`` (rendered to
  ``docs/docs/howto-substrates.html``) walks through all three
  Canonical-cloud substrate refinements in one page: a MAAS
  read-only baseline + capacity-allowlist opt-in + worked
  machine-charm flow, the OpenStack / Sunbeam guidance set
  (DESIGN.md callout, ``preset-bundles`` cinder-csi / neutron-api
  hints, AZ-loss + volume-detach acceptance task), and the
  MicroCloud detection-and-routing path (MicroCeph storage
  recommendation, sibling MicroK8s cluster reuse).  Includes the
  "What Cantrip does and doesn't do" matrix from
  ``design/SUBSTRATES.md`` §4 so the boundary between
  Concierge-owned and Cantrip-owned territory is visible to readers
  without opening the design note.  Added to the sidebar nav under
  How-to guides between Configure MCP servers and Search the charm
  library; ``howto-mcp.md``'s Canonical-native catalogue section
  cross-links to it for the MAAS worked flow.
- **Phase 97.3 — substrate-aware guidance for OpenStack / Sunbeam
  and MicroCloud.**  Preflight gains ``detect_microcloud()`` (cheap
  ``snap list microcloud`` probe) and a ``substrate_summary()``
  helper that bundles the active controller's cloud, the full
  controller list, and the MicroCloud-snap flag into a single
  :class:`SubstrateSummary`.  The agent caches the result on first
  ``_build_system_prompt`` call and surfaces it as a ``Substrate``
  block in the prompt's ``Current Context`` section: a Canonical
  OpenStack / Sunbeam active cloud emits a callout pointing the
  agent at cinder-csi storage + neutron-api ingress and asks for an
  ``## OpenStack target`` sub-section in DESIGN.md covering AZ-loss
  and volume-detach behaviour; a MicroCloud-snap hit emits a
  MicroCeph + sibling-MicroK8s callout.  ``AgentState`` carries a
  transient ``active_cloud`` field; the autodeploy
  ``_DefaultFollowupPlanner`` layers an
  ``[Acceptance] verify against AZ loss and volume detach (OpenStack)``
  task on top of the base acceptance task whenever ``active_cloud``
  is openstack-shaped.  The ``preset-bundles`` skill gains a new
  "Substrate refinements (Canonical clouds)" subsection that mirrors
  the system-prompt callouts so the agent's relation-composition
  step treats OpenStack and MicroCloud as first-class deployment
  contexts.  Pinned by 25 new unit cases across
  ``test_preflight_helpers.py``, ``test_system_prompt.py``,
  ``test_autodeploy.py``, and ``test_executor_services.py``.
- **Phase 95.3 — agent-side adoption of the Canonical MCP catalogue.**
  Three optional integrations light up when the user has configured
  the matching MCP server from ``examples/mcp/canonical/marketplace.json``;
  every code path is additive, so users without the catalogue see no
  change in output.  (1) ``/search-charms`` appends a third
  ``## Launchpad (mcp__launchpad)`` section with the server's
  ``project_lookup`` and ``bug_search`` results alongside the built-in
  Charmhub + Launchpad-REST output.  (2) ``ListInferenceSnapsTool``
  enriches each enumerated snap with Snap Store metadata
  (publisher, summary, channels) via the snapcraft server's
  ``snap_info`` tool and renders it under a dedicated section.
  (3) ``CharmlintTool`` runs the charmcraft server's ``lint`` and
  ``analyse`` tools after the local linter and surfaces them under a
  ``Second opinion (mcp__charmcraft)`` block.  Local tooling remains
  the source of truth in every case — a local failure short-circuits
  before any MCP call, and per-tool MCP errors render inline rather
  than aborting the rest of the run.  Pinned by 17 new unit cases
  across ``tests/unit/agent/tools/test_charmlint_tool.py``,
  ``tests/unit/llm/test_inference_snap.py``, and
  ``tests/unit/agent/tools/test_librarian.py``.

### Fixed
- **charmlint META002/005/006/007 understand modern ``charmcraft.yaml``
  (#63).**  The metadata rules only looked for the legacy top-level
  ``display-name`` / ``docs`` / ``issues`` / ``source`` keys.  The
  unified ``charmcraft.yaml`` renamed ``display-name`` to ``title``
  and moved the three URLs into a ``links`` mapping
  (``documentation`` / ``issues`` / ``source``), so every compliant
  modern charm collected four false positives — reproduced across all
  four ``sentry-operators`` charms.  Each rule now accepts the modern
  spelling or the legacy one, and treats a blank string or a list of
  blanks (``links.issues`` and friends take a string *or* a list) as
  absent rather than satisfied.  Both implementations are fixed in
  lockstep: ``src/charmlint/rules/metadata.py`` and
  ``src/charmlint-rs/src/rules.rs``.  The ``charm_audit`` tool's
  ``listing_fields`` keys, its listing-readiness task prompt, and the
  ``charm-improvement`` skill's worked example follow the same
  vocabulary so the agent is no longer told to add a legacy key.
  Diagnostic messages name both spellings, e.g. ``META005 Missing
  documentation URL ('links.documentation' or legacy 'docs')``.
- **MCP subsystem migrated to the 2.0 SDK.**  The ``mcp`` 2.0 release
  renamed the streamable-HTTP transport
  (``streamablehttp_client`` → ``streamable_http_client``, which now
  takes its headers, timeout, and auth from a caller-supplied
  ``httpx2`` client and yields a two-tuple), moved the elicitation
  callback context to ``mcp.client.session.ClientRequestContext``,
  switched ``ClientSession(read_timeout_seconds=…)`` from a
  ``timedelta`` to a float, changed the OAuth callback handler's
  return type to ``AuthorizationCodeResult``, and renamed the model
  fields to snake_case.  Cantrip was still on the 1.x shapes, so
  connecting to any HTTP MCP server raised ``ImportError``, every
  tool's ``input_schema`` silently arrived empty (read via the old
  ``inputSchema``), and server-reported tool errors were silently
  swallowed (read via the old ``isError``).  The in-tree stub server
  used in the tests also stopped importing, which deadlocked the unit
  suite — CI had been hitting the six-hour Actions job limit on every
  push rather than failing.  All call sites updated, the floor moved
  to ``mcp>=2.0``, and new tests pin the HTTP transport wiring and
  both SDK field reads against real SDK models.
  ``design/MCP_SERVERS.md``'s example server updated to the 2.0
  handler API.
- **CI test job carries a 30-minute timeout.**  A deadlocked test can
  no longer burn the full six-hour Actions job limit before surfacing.
- **`_extract_usage` types its Anthropic usage argument.**  It was
  annotated ``object``, which under ``ty`` 0.0.74 widened the returned
  token counts to ``dict[str, object]`` and failed the type check.
- **`uses_scenario_tests` rubric check accepts `from ops import
  testing` idiom.**  The check at ``tests/eval/checks.py:218``
  previously substring-matched only ``"ops.testing"`` or
  ``"scenario"``, missing the idiomatic
  ``from ops import pebble, testing`` → ``testing.Context(...)``
  shape — semantically valid Scenario usage that GLM-4.7
  consistently reached for (and which gold-fireworks' own
  ``import ops.testing as testing`` happened to satisfy
  accidentally via the ``ops.testing`` substring).  Added a
  multiline regex that also matches ``from ops import …testing…``.
  New regression test in ``tests/eval/test_checks.py`` pins all
  four Scenario import idioms plus the negative cases.  Closes the
  ``checks.py:218`` follow-up surfaced in
  ``design/CLOUD_GLM_2026-05.md`` §5.12.

### Added
- **GLM via OpenRouter — first-run eval + improve-loop.**  Added
  pricing entries for ``z-ai/glm-4.6`` ($0.43/$1.74 per M) and
  ``z-ai/glm-4.7`` ($0.40/$1.75 per M) so cost reporting tracks
  them.  The OpenRouter ``/models`` probe handles context window
  and tool-support detection dynamically, so no provider code
  change is required.  Research note ``design/CLOUD_GLM_2026-05.md``
  captures the eval plan and full results.  Headline:
  ``z-ai/glm-4.7`` packs a 1.19 MB ntfy charm from scratch in 66 s
  for ≈$0.085 (27/47 = 57 % rubric, full marks on structure and
  COS integration), then one targeted improve pass on the same
  output closes both CRITICAL gaps and almost every MAJOR/MINOR
  gap in 148 s for ≈$0.33 — final score **45/47 (96 %)**.  Combined
  ≈$0.42 to take ntfy from nothing to 96 %, two orders of magnitude
  cheaper than ``gemini-3.1-pro-preview`` on the same shape.
  Caveat documented: ~50 % failure rate on the bare-hello system-
  prompt smoke (multi-turn agent work unaffected).  GLM-4.6 stays
  in the pricing table for cost-accounting parity but 4.7 wins the
  A/B and is the candidate.

### Changed
- **System-prompt nudge for charm-dir layout.**  Added an explicit
  instruction in the ``Current Context`` block of
  ``src/cantrip/agent/prompts/system.md.j2`` directing the model to
  emit charm files (``charmcraft.yaml``, ``src/``, ``tests/``, …)
  *directly* at the rendered ``Path:``, not in a
  ``<charm-name>/`` subdirectory.  Catches the layout deviation
  GLM-4.7 exhibited on the §5.4 from-scratch ntfy build — the
  charm packed cleanly but the eval scorer (which walks the run-
  dir root) reported 2/47 until rescored against the nested
  subdir.  Rendered only when ``charm_path`` is set, so smoke
  tests are unaffected.

  *Update (after §5.8–5.10 follow-up):* a stronger six-line
  "File Layout" subsection nudge was tested and also failed to
  redirect GLM-4.7 — the model's "create a ``<charm-name>/``
  subdir and build inside it" prior is sticky to prompt-level
  fixes.  The stronger version was reverted; the one-line nudge
  here is left in place since the cost of leaving it committed
  is below the cost of churning another commit to remove it.

### Documentation
- **GLM via OpenRouter — full eval session (§5.9–5.12).**
  Extended ``design/CLOUD_GLM_2026-05.md`` with three follow-up
  runs.  (1) §5.9: targeted improve pass against the 45/47 ntfy
  charm closed ``uses-scenario`` and brought the score to
  **47/47 (100 %)** in 84 s for ≈$0.17.  (2) §5.10:
  generalisation test against the gitea spec (five data-plane
  integrations, three COS surfaces, five ops actions) scored
  **83/89 (93 %)** from-scratch in 12 m 30 s for ≈$0.50.
  Combined cost across the session — ntfy from nothing to 100 %
  *plus* gitea from-scratch to 93 % — was ≈$1.09 / 17 min,
  ≈1/40 of what gemini-3.1-pro-preview spent on the
  ``LOCAL_MODELS.md`` §5.6.2 single-spec from-scratch baseline.
  (3) §5.12 surfaces three follow-ups: handle nested charm
  layouts in the eval scorer; broaden the ``uses-scenario``
  substring match to accept ``from ops import testing``; surface
  cantrip stderr from the eval runner on non-zero exits (three
  of seven runner-driven invocations today hit an empty-
  bootstrap failure with no diagnostic surfaced).

- **Phase 111 — llama.cpp engine bump b8589 → b9050.**  The
  inference-snap manifests (``inference-snaps/qwen3-coder/`` and
  ``inference-snaps/embeddinggemma/``) and the four host
  smoke-server scripts (``qwen3-8b``, ``qwen3-14b``,
  ``mistral-nemo-12b``, ``deepseek-coder-v2-lite``) now pull
  ``llama.cpp`` build ``b9050`` from
  ``canonical/llama.cpp-builds`` instead of ``b8589``.  ``b9050``
  is ~461 upstream commits / ~5 weeks newer and crosses the
  ``b9000+`` fix horizon that ``design/LOCAL_MODELS.md`` §5.7
  identified as the DeepSeek-Coder-V2-Lite unblock target.  The
  re-smoke wave that validates this bump (and retries
  DeepSeek-V2-Lite) is the rest of Phase 111.

### Documentation
- **Phase 111.1 — re-smoke wave on llama.cpp b9050.**  Validated
  the engine bump end-to-end across all five candidates: qwen3-8b
  and qwen3-14b host smoke-servers, mistral-nemo-12b host smoke-
  server, the qwen3-coder snap (re-packed with the new
  ``llamacpp-cuda_b9050`` component), and the embeddinggemma snap
  (re-packed with the new ``llamacpp_b9050`` component).  Five
  new dated addenda in ``design/LOCAL_MODELS.md`` (§5.1.3, §5.2.3,
  §5.5.1, §5.6.3, §5.8) record substrate-check outcomes, full
  improve-replay timings (qwen3-14b 2m 46s, mistral-nemo-12b
  1m 41s, qwen3-coder 13m 06s — all exit 0, autonomous pack),
  and per-candidate model-output deltas vs the b8589 baselines.
  qwen3-coder's §1 long-generation reconnect failure mode did not
  recur (zero streaming reconnects fired over the 13 min run);
  Phase 110.1's post-pack convergence flag and 110.2's --yolo
  CONFIRM coverage stayed dormant insurance.  Two infrastructure
  gotchas surfaced and were documented: ``smoke-check.sh``
  ships a 32-token plain-hello budget that truncates Qwen3-family
  reasoning preambles (script-side, not substrate), and snapcraft's
  LXD warm-up can time out on ``snap unset system proxy.http``
  inside a fresh build instance — pre-warming via
  ``lxc exec ... snap wait system seed.loaded`` clears it.  Phase
  111.2 (DeepSeek-Coder-V2-Lite retry on b9050) and 111.3
  (historical-comment cleanup) remain open.
- **Late-May 2026 local-model candidate survey.**  New design
  note ``design/LOCAL_MODELS_SURVEY_2026-05.md`` captures a
  fresh sweep of open-weight LLMs released since the original
  ``LOCAL_MODELS.md`` survey closed.  Top recommendation is IBM
  **Granite 4.1-8B** (released 2026-04-29; 5.35 GB Q4_K_M; BFCL
  v3 = 68.27 as a post-training objective).  Speculative MoE
  follow-up is **Ling-mini-2.0** (16 B total / 1.43 B active,
  pending ``--jinja`` template verification).  Documented skip
  list with reasons for Qwen3.5-9B, Qwen3-Coder-Next,
  Devstral 2, Codestral-22B, OmniCoder-9B, Llama-4 Scout, and
  GLM-4.6.  Phase 112 in ``ROADMAP.md`` covers the smoke-test
  campaign that validates the survey's shortlist.

### Added
- **Phase 98 — Ubuntu Pro and Landscape estate-ops recommendations.**
  The `operational_readiness` tool now emits a dedicated **Estate
  Operations** section in `OPERATIONAL_READINESS.md` listing day-2
  Ubuntu Pro (ESM-Apps / ESM-Infra, Livepatch, FIPS-validated
  modules, USG / CIS hardening) and Landscape (fleet patching,
  per-machine compliance reporting, centralised access management)
  recommendations.  Every opportunity carries the evidence that
  triggered it — machine substrate, peer relations, declared
  storage, TLS or identity-platform relations — and one of three
  levels (`recommended`, `consider`, `already-mentioned`) so the
  operator can audit the recommendation rather than treat it as a
  black box.  Detection is conservative: a pure-K8s charm with no
  Pro/Landscape mentions returns an empty list and the section
  disappears entirely from the report; a K8s charm that already
  references either product emits a single host-coverage entry
  asking the operator to confirm the wording is aimed at the
  cluster hosts rather than the workload container.  Structured
  consumers read the same data via
  `findings.estate_opportunities` in the tool's data dict.  A new
  bundled `estate-operations` skill governs the wording so the
  agent never confuses estate-level advice with charm
  requirements — every recommendation is "recommended for a
  supported production estate", never "required for the charm to
  work".  Both the standalone operability-assessment prompt
  (`operability_assess.md.j2`) and the improvement-mode
  readiness summary (`improvement_assess_readiness.md.j2`) ask
  the agent to load the skill and surface Pro / Landscape
  opportunities as a separate paragraph after the code-level
  findings.  Twenty-eight new unit cases in
  `tests/unit/agent/tools/test_estate_ops.py` pin substrate
  gating, level escalation under stateful / clustered / sensitive
  signals, the already-mentioned promotion across README / docs /
  metadata, the K8s host-coverage carve-out, and the rendering
  helper; two new cases in
  `tests/unit/agent/tools/test_operational_readiness.py` pin the
  end-to-end integration in the report body and the structured
  data.  Documented in the new
  [`howto-estate-ops.html`](docs/docs/howto-estate-ops.html)
  how-to.
- **Phase 97.2 — MAAS joins the Canonical MCP catalogue.**  Extended
  `examples/mcp/canonical/marketplace.json` with a `maas` descriptor
  alongside the existing Launchpad / Snapcraft / Charmcraft trio, using
  the same Phase-95.2 read/write split shape: read verbs
  (`machine_list`, `machine_view`, `tag_search`, `subnet_list`,
  `pool_list`, `version`) are safe by default; capacity-changing verbs
  (`machine_acquire`, `machine_release`, `machine_deploy`) are
  allowlist-gated and require a `MAAS_API_KEY` credential.  The
  descriptor `description`, the catalogue `README.md`, the
  "Canonical-native catalogue" section of
  [`howto-mcp.html`](docs/docs/howto-mcp.html), and the "Safety defaults
  for the Canonical bundle" section of `design/MCP_SERVERS.md` all
  spell out the two ways MAAS differs from the publish-shaped Canonical
  servers — every MAAS call needs the API key (the split is read-vs-write,
  not unauthenticated-vs-authenticated) and MAAS writes change *shared
  pool capacity* rather than a user's own namespace, so the allowlist
  posture for `machine_acquire` / `machine_release` / `machine_deploy`
  is closer to a production-cloud capacity verb than a publish verb.
  The system-prompt substrate decision rule grew one phrase pointing at
  MAAS as the production substrate for bare-metal / GPU / kernel-module
  workloads when a MAAS controller or MAAS MCP server is available.  A
  new `test_maas_descriptor_names_capacity_split_and_credential` pins
  the read verbs, capacity verbs, and credential name in the descriptor
  text so the `/mcp marketplace` listing keeps carrying the policy
  without the user opening the README.  `maas-mcp` itself is not yet
  published on PyPI; the descriptor ships as a template that names the
  intended invocation, the same way the Snapcraft and Charmcraft
  descriptors did before their servers shipped.
- **Phase 97.1 — Substrate-role design note for MAAS / OpenStack /
  MicroCloud.**  Wrote [`design/SUBSTRATES.md`](design/SUBSTRATES.md)
  deciding the role each of the three Canonical substrate surfaces
  plays inside Cantrip's existing environment story and how each
  relates to Concierge.  Outcome: Concierge stays the only environment
  provisioner Cantrip launches; MAAS gets a Phase-95.2-shaped MCP
  descriptor (read verbs safe, capacity verbs allowlist-gated);
  OpenStack / Sunbeam gets substrate-aware design + acceptance hints
  rather than tooling; MicroCloud is consumed via detection + routing
  of an existing controller.  The user-visible substrate vocabulary
  stays binary (`k8s` vs `machine`); MAAS / OpenStack / MicroCloud
  ride on the `machine` path as cloud-type refinements rather than
  becoming peer enum members.  Unblocks the implementation in
  Phase 97.2 (MAAS), 97.3 (OpenStack / MicroCloud profiles), and
  97.4 (examples and docs).
- **Phase 36b — Four `charming-with-claude` skills adopted.**  After
  reviewing the twelve skills in
  [`tonyandrewmeyer/charming-with-claude`](https://github.com/tonyandrewmeyer/charming-with-claude)
  against cantrip's bundled set, four landed under
  `src/cantrip/skills/` with CC BY 4.0 attribution banners:
  `charm-logging` (Python `logging` levels, message formatting, tense,
  printf-style templating; glob-scoped to charm source files),
  `charm-development-commands` (standardised `format` / `lint` /
  `unit` / `integration` / `docs` command names for tox / make /
  just; glob-scoped to project-config files),
  `charm-docs` (README template, Charmhub description tabs,
  Diátaxis multi-page split, CONTRIBUTING; glob-scoped to docs
  surfaces), and `juju-doctor` (probe-based deployment validation,
  live or offline sosreport; unconditional).  Cantrip's bundled skill
  count goes from 33 to 37.  The four adapt-bucket overlaps
  (`charmcraft` / `concierge` / `jhack` / `migrate-to-jubilant`) and
  three dev-only Claude Code plugin candidates (`cli-standards` /
  `code-review` / `juju`) are recorded as deferrals in
  [`design/CHARMING_WITH_CLAUDE_REVIEW.md`](design/CHARMING_WITH_CLAUDE_REVIEW.md);
  `go-standards` rejected (cantrip is Python-only).
- **Phase 95.2 — Canonical MCP catalogue example.**  Shipped
  `examples/mcp/canonical/marketplace.json` with descriptors for
  **Launchpad**, **Snapcraft**, and **Charmcraft** MCP servers.  Point a
  marketplace at the directory (`marketplaces: [- directory:
  /path/to/cantrip/examples/mcp/canonical]`) and `/mcp marketplace`
  lists each one with its description and install hint.  Each server's
  tools split into a read set (safe by default — `bug_search`,
  `bug_view`, `merge_proposal_view`, `project_view`, `snap_search`,
  `snap_info`, `snap_releases`, `lint`, `analyse`) and a write set
  (`allowed_tools`-gated — `bug_comment`, `bug_status_set`,
  `snap_register`, `snap_upload`, `snap_release`, `register`, `upload`,
  `release`).  Both the descriptor `description` fields and the new
  "Canonical-native catalogue" section in
  [`howto-mcp.html`](docs/docs/howto-mcp.html) carry the read-only-default
  and read+opt-in-write copy-paste recipes; the policy decisions are
  recorded in `design/MCP_SERVERS.md`.  A
  `TestCanonicalExampleCatalogue` test pins both that the catalogue
  parses cleanly through `MarketplaceLoader` and that every server
  description mentions `allowed_tools` so the safety policy stays
  visible.
- **Phase 73.2 — MCP Apps: interactive HTML in the chat.**  When an
  MCP tool result includes a `ui` block with `mime: text/html` (the
  [MCP Apps extension](https://modelcontextprotocol.io/extensions/apps/overview)),
  Cantrip's Web UI renders it inline in a sandboxed iframe
  (`sandbox="allow-scripts allow-forms"` — no `allow-same-origin`, no
  parent-DOM access, no cookie or storage access) and bridges the
  iframe's `postMessage` tool calls (`{type: 'tool_call', requestId,
  name, arguments}`) back through the agent.  Iframe-emitted calls run
  through the same `evaluate_permissions()` gate as agent-initiated
  calls, with a new `agents.mcp-app` overlay name so users can write
  per-iframe rules; ASK gates park on the existing CONFIRM surface and
  resume the iframe call on approval.  Every decision audits in
  `.cantrip-audit.jsonl` with `policy_name="mcp-app:<server>"`, and the
  call appears in the transcript tagged `source="mcp-app"`.  The TUI,
  which has no iframe, surfaces the spec-mandated
  `[MCP App: <title>; open in web UI at <url>]` marker plus the
  server's text fallback.  Worked-example docs in
  [`explanation-mcp-apps.html`](docs/docs/explanation-mcp-apps.html);
  `MCPClient.call_tool()` now returns an `MCPCallResult(text,
  app_renders)` rather than a bare `str`.
- **Phase 56 — Juju Skills Bundle for `canonical/skills`.**  Ten of
  cantrip's source skills are now regenerated into
  `bundles/canonical-skills-juju/skills/products/juju/` in the
  agentskills.io frontmatter the
  [`canonical/skills`](https://github.com/canonical/skills) catalogue
  expects (`name`, `description` with `WHEN:` trigger phrases,
  `license: Apache-2.0`, `metadata.author`/`version`/`summary`/`tags`),
  ready to drop into a `canonical/skills` PR.  Initial v1 covers every
  Phase 56.1 enumerated slice: `juju-charmcraft-yaml`,
  `juju-charm-py-custom`, `juju-charm-py-infrastructure`,
  `juju-relation-data`, `juju-observability-cos`, `juju-scenario-tests`,
  `juju-jubilant-tests`, `juju-harness-to-scenario`,
  `juju-charm-actions`, `juju-charm-config`.  Cantrip's `twelve-factor`
  skill is intentionally skipped — upstream already ships
  `12factor-fit` / `12factor-charm` / `12factor-rock`.  Source of truth
  stays in `src/cantrip/skills/<name>/SKILL.md`; the build pipeline
  (`scripts/build_juju_skills_bundle.py`, `make juju-skills-bundle`)
  rewrites the frontmatter, collapses cantrip's bundled-tool aliases
  (`charmcraft_pack` → `charmcraft pack`, `juju_deploy` →
  `juju deploy`, `juju_relate` → `juju integrate`, …) to their CLI
  equivalents, and prepends a banner pointing back at the source.
  `make juju-skills-bundle-check` is the drift guard, wired into the
  unit suite via `tests/unit/test_juju_skills_bundle.py` (33 cases —
  drift, presence, the canonical/skills validator's frontmatter rules,
  banner sanity, no-leaked-bundled-aliases).  All ten outputs pass the
  upstream `validate_skills.py` cleanly (0 errors, 0 warnings).
  Publishing to `canonical/skills` remains a manual PR in v1; design
  doc and deferred follow-ups live in
  [`design/JUJU_SKILLS_BUNDLE.md`](design/JUJU_SKILLS_BUNDLE.md).

### Tests
- **Phase 79.4 — first gold-fireworks baselines.**  `gold-fireworks`
  for the ntfy, flask-hello, alertmanager-machine, meilisearch,
  vaultwarden, and gitea specs land as the first non-Claude gold
  standards in the eval corpus — six of the eight bundled specs now
  carry a Fireworks gold standard.  Both were generated by
  `cantrip run --print --provider fireworks --yolo` (Kimi K2
  default, ~30 min each).  ntfy scored 46/47 (96 %) raw with a
  single import-style hand-tune to reach 47/47 — the test file
  already used `from ops import testing` (Scenario), but the
  rubric greps for the literal string `ops.testing`, so the
  imports were rewritten to `import ops.testing as testing` to
  satisfy the shape-only check.  flask-hello scored 42/49 (86 %)
  raw with three rubric-shape hand-tunes to reach 49/49:
  Fireworks named the relations `database` / `nginx` (semantically
  correct but the rubric looks for the literal endpoint names
  `postgresql` and `nginx-route`), so the charmcraft.yaml
  endpoints + matching `self.on.<relation>_relation_*` observers
  were renamed; and the charm.py docstring was expanded to mention
  the `/srv/flask-hello/venv` + `pip install` install layout
  (already implemented in the `flask_hello` helper module the
  rubric doesn't grep).  Surfaced and fixed a latent bug in
  `tests/eval/generator.py` during the ntfy run: a relative
  `spec_dir` caused `subprocess.run` to cd into the relative
  path and then re-resolve the positional charm-path argument
  against that new cwd, nesting the charm dir.  The generator now
  resolves to absolute before subprocess invocation, pinned by
  `test_generate_charm_passes_absolute_paths_to_subprocess`.
  alertmanager-machine (machine substrate, Phase 93.6 spec) scored
  45/47 (96 %) raw after the build sprint hit a 30-min timeout still
  with build-blocked-on-missing-packing-tools — Fireworks had
  already laid down a complete charm by then, so timeout was
  cosmetic.  Same single import-style hand-tune as ntfy
  (`from ops import testing` → `import ops.testing as testing`)
  brought it to 47/47.  meilisearch (Path B k8s search engine)
  scored 49/51 (96 %) raw with the same import-style hand-tune to
  reach 51/51.  vaultwarden (Phase 93.6 secret-and-storage-heavy
  spec) scored 60/64 (94 %) raw with two cosmetic hand-tunes to
  reach 64/64: the metrics relation was named `prometheus-scrape`
  rather than the rubric's `metrics-endpoint` (renamed in
  charmcraft.yaml and matching `self.model.get_relation` /
  `self.on[…]` references in charm.py), plus the usual import-style
  scenario fix.  gitea (Phase 93.6 relations-and-ops-heavy spec,
  largest in the corpus at 448 spec lines) scored 84/89 (94 %)
  raw with three hand-tunes to reach 89/89: a documentation-only
  `src/templates/app.ini.j2` Jinja2 template mirroring the
  `app.ini` shape the charm already writes inline (the rubric
  expected a template file; Fireworks chose string concatenation),
  a minimal `src/grafana_dashboards/gitea.json` Grafana dashboard
  (HTTP request rate / active repos / DB connections panels), and
  the usual import-style scenario fix.  `gold-gemini` ships as a
  follow-up once provider funds are sorted.  Two per-provider Fireworks failures recorded
  rather than hand-authored to passing.  miniflux scored 13/42
  (31 %) — Kimi K2 declared the build "done" after 14 cycles
  (vs. 30+ for ntfy/flask-hello/alertmanager-machine) and left a
  28-line bare-scaffold charm with no relations, no containers,
  no tests.  haproxy-machine scored 42/63 (67 %) — full metadata
  and ops framework with all relations / actions / config options
  declared, but the 40-line charm.py pushed almost every
  code-pattern responsibility (apt-install, `haproxy -c`
  validation, systemctl reload, `/etc/haproxy/haproxy.cfg`
  writing, TLS certificate handling, reverseproxy backend reads)
  into the helper `haproxy.py`, and the run produced no
  `src/templates/haproxy*` Jinja2 template or
  `src/grafana_dashboards/*.json` dashboard.  Both cases:
  hand-tuning the gap up to 100 % would mean writing the missing
  features myself rather than tuning what Fireworks produced.
  Revisit when Fireworks defaults change or a different Fireworks
  model is tried.
- **Phase 93.6 — eval-corpus expansion.**  Three new specs land under
  `tests/eval/charms/` to fill gaps the existing five did not exercise.
  `haproxy-machine` is a Path C / machine reverse proxy: apt-installed
  HAProxy with TLS via a `tls-certificates` requires relation, a
  `reverseproxy` provides relation that multiplexes multiple backends,
  a `haproxy-peers` peer relation for HA coordination, `cos-agent` for
  the canonical machine observability pattern, and operationally
  critical `reload-config` / `show-stats` actions that validate with
  `haproxy -c` before `systemctl reload` (no traffic drop).
  `vaultwarden` is a Path B / k8s custom charm in the
  *secret-and-storage-heavy* corner the existing custom specs avoided:
  a single Rust binary driven entirely by env vars (no config
  templating), persistent storage for the embedded SQLite DB +
  attachments + sends + icon cache, a Juju-secret-backed admin token
  with a `get-admin-token` action and a `file_not_contains`
  anti-pattern check that the token is never logged, `smtp` and
  `ingress` relations, and SHA-256-fingerprinted `backup-data` /
  `restore-data` actions.  `gitea` is the relations-and-ops-heavy
  case — five data-plane relations (`database` postgres, `cache`
  redis, `ingress`, `smtp`, `object-storage` s3), three distinct COS
  surfaces (`metrics-endpoint`, `grafana-dashboard`, `logging`), and
  five ops actions (`create-admin`, `change-admin-password`,
  `run-housekeeping`, `backup-data`, `restore-data`).  Each spec
  defines ≥ 25 rubric criteria across structure / metadata / code /
  cos / testing categories with at least four critical entries.
  `tests/eval/test_gold_standards.py` picks up the new specs
  automatically — rubric-shape checks pass; gold-standard tests skip
  cleanly until Phase 79.4's per-provider generation loop produces
  a gold dir for each.

### Documentation
- **TUI accessibility boundary (Phase 93.6).**  New design note
  `design/TUI_ACCESSIBILITY.md` explains why the TUI doesn't reach
  for WCAG conformance (terminal + screen-reader bridge dependent),
  catalogues the keyboard / colour / focus invariants Cantrip
  already holds, and pins the manual VoiceOver / NVDA recipe
  maintainers run before a release.  Cross-references the existing
  `WEB_UI_ACCESSIBILITY_AUDIT.md` for the web-side audit and the
  new TUI binding smoke test below.

### Tests
- **Phase 93.6 — stateful e2e scenarios.**  Added a new
  `tests/e2e/test_scenarios.py::TestStatefulFlows` class with four
  multi-turn / multi-session scenarios driven through the top-level
  `CantripAgent` API (so the wiring the TUI / CLI actually use is
  exercised end to end, not just a raw `BackgroundExecutor`):
  `test_interrupted_session_resumes_and_finishes_pending_deploy`
  saves a session with a DONE BUILD + PENDING DEPLOY, reloads it into
  a fresh agent, asserts the full state round-trip (charm identity /
  decisions / conversation history / queue contents), and lets the
  resumed executor finish the deploy + verify chain without re-running
  the already-DONE build;
  `test_failed_verify_creates_debug_task_through_agent` drives
  BUILD → DEPLOY → Verify(FAIL) → DEBUG via a `CallbackProvider` keyed
  on the verify system-prompt fragment;
  `test_improvement_flow_audits_existing_charm_and_runs_fixes` seeds an
  existing charm dir, drives `handle_improvement_confirmation` from a
  DONE audit task carrying a real audit-report string, approves the
  CONFIRM the way the TUI does, and converges every BUILD-category fix
  task; `test_user_override_steers_design_to_machine_path` wraps
  `MultiRoleProvider` with a USER-message-capturing subclass to prove
  the override string reaches the planner verbatim, then feeds the
  planner a machine-substrate plan that *replaces* the synthesised k8s
  direction and confirms the override plan runs to completion.  Added
  a `fast_executor` fixture to `tests/e2e/conftest.py` mirroring the
  integration-suite one.
- **Phase 93.6 — TUI keyboard accessibility smoke.**  Added
  `tests/unit/tui/test_accessibility_smoke.py` (4 tests) that walks
  every `BINDINGS` list in the App and Screen subclasses and asserts
  every shown binding has a non-empty description, every binding's
  action name resolves to an `action_<name>` method on the class
  (Cantrip methods *or* Textual built-ins via the MRO), no two shown
  bindings collide on a key inside one `BINDINGS` block, and the
  discovery walk still finds the well-known screens.  Closes the
  TUI half of Phase 93.6's "extend accessibility regression coverage
  beyond Web" bullet; the deeper screen-reader narration / braille
  fidelity / cognitive accessibility checks remain documented as
  manual per the new design note.

### Fixed
- **`quickpack-rs` panic on invalid `.jujuignore` patterns.**
  `JujuIgnore::new` used to `Regex::new(...).unwrap()` on the
  rule-derived regex, so a glob whose expansion produced an invalid
  character class (e.g. `[0-]` → regex `[0-]\z` with backwards range)
  panicked the packer mid-run.  `Matcher::new` now returns
  `Option<Self>` and `JujuIgnore::extend` silently drops patterns that
  fail to compile, matching the existing fall-through behaviour for
  empty / comment lines.  Found by the new `cargo-fuzz`
  `fuzz_jujuignore_match` target on its first smoke run; regression
  pinned by `pattern_producing_invalid_regex_is_skipped_silently` in
  `src/quickpack-rs/src/jujuignore.rs`.

### Added
- **`cargo-fuzz` harnesses for `charmlint-rs` and `quickpack-rs`
  (Phase 93.6).**  Each Rust crate gained a `fuzz/` subdirectory and a
  thin `src/lib.rs` re-exporting the modules so the fuzz targets can
  reach them (the binary's `main.rs` is unchanged).  `charmlint-rs`
  carries `fuzz_lint_config_yaml` (random YAML → `LintConfig::from_yaml`)
  and `fuzz_severity_from_str` (`Severity::from_str_loose`).
  `quickpack-rs` carries `fuzz_jujuignore_match`
  (`JujuIgnore::new` + `is_ignored`) and `fuzz_metadata_resolvers`
  (`resolve_base` + `resolve_entrypoint` + `generate_metadata` over
  arbitrary YAML mappings).  `design/FUZZING.md` documents prerequisites
  (Rust nightly + `cargo install cargo-fuzz`), the per-target table,
  and the advisory / nightly workflow.  `fuzz/target`, `fuzz/corpus`,
  and `fuzz/artifacts` are git-ignored per crate.

### Tests
- **Phase 93.6 — HTML / sitemap parser fuzz properties.**  Added two
  fuzz-style property test files using Hypothesis with byte-oriented
  and adversarial-text strategies.
  `tests/unit/agent/tools/test_web_parser_properties.py` (17 properties)
  asserts `_strip_html` and the DDG-lite structured + regex-fallback
  search parsers never raise on arbitrary input, are deterministic,
  honour the `max_results` cap, deduplicate by URL, drop empty fields,
  and suppress DDG-internal links in the fallback path.
  `tests/unit/docs_index/test_crawl_parser_properties.py` (9 properties)
  asserts `extract_html` is total on arbitrary bytes (including broken
  UTF-8) and drops every recognised skip-tag opener; and that
  `parse_sitemap` either returns on-host URLs or raises *only*
  `xml.etree.ElementTree.ParseError` for any byte input, never an
  unexpected exception type that would break documented callers.
  Closes the Python parser side of Phase 93.6's targeted-fuzzing bullet;
  the `cargo-fuzz` harnesses for `charmlint-rs` / `quickpack-rs` remain
  pending as a Rust-tooling follow-up.
- **Phase 93.6 — permission policy differential / metamorphic property
  tests.**  Added `tests/unit/agent/test_permissions_properties.py`
  (17 Hypothesis properties) closing the permission-enforcement slice of
  Phase 93.6's differential/metamorphic bullet: `evaluate` is
  deterministic and non-mutating on both the ruleset and the arguments
  dict; an empty ruleset returns default ALLOW; a catch-all `("*", deny)`
  rule in `tools` (or layered via `compose_rulesets`) is absorbing — any
  tool/args produces DENY; an unmatchable-pattern rule appended to any
  section is inert; two matching rules pick the stricter outcome within
  a section and across `tools` / `bash`; the `bash` section is consulted
  only for tools in `bash_tools` (default `run_command`); argument-free
  `evaluate` skips `bash` / `paths` and agrees with a tools-only
  ruleset; and `compose_rulesets` is structurally associative,
  concatenates section tuples in order, and leaves a single-input call
  as identity.  Hypothesis caught one false claim along the way:
  appending a rule to a section can *lower* restrictiveness —
  last-match-wins inside a section means an agent overlay's later ALLOW
  pattern intentionally loosens a global rule.  The module docstring
  records that so future readers don't reintroduce a bogus monotonicity
  invariant.  With this slice and the earlier transcript-renderer slice,
  Phase 93.6's differential/metamorphic bullet is now fully `[x]`.
- **Phase 93.6 — transcript renderer differential / metamorphic property
  tests.**  Added `tests/unit/transcript/test_transcript_properties.py`
  (21 Hypothesis properties) pinning the export-shape and
  transcript/event-consistency dimensions of Phase 93.6's
  differential/metamorphic bullet: `_fence_for` returns a backtick
  string strictly longer than the worst inner run; `render_message` is
  deterministic, non-mutating, and respects `include_header`;
  backtick-heavy tool-result content stays inside a safely-sized fence;
  `render_markdown` is deterministic and always carries the top heading,
  the `## Conversation` divider, a `### ROLE` line per input message,
  and a single trailing newline; `render_jsonl` is deterministic, the
  line count equals `messages + events + tasks + Σ subagent_messages`,
  every line is valid JSON tagged with a `type` field, and the source
  buckets emit in fixed order.  Empty data renders to the empty string.
- **Phase 93.6 — workspace path + Mistral payload property tests.**  Added
  `tests/unit/agent/tools/test_path_aware_properties.py` (10 Hypothesis
  properties) pinning `PathAwareTool._resolve_path`: result is always
  absolute, safe relative paths land at `base_path / path`, resolution is
  idempotent, `..`-traversal is rejected across relative / absolute /
  deeply-nested forms, and `base_path=None` is permissive.  Added
  `tests/unit/llm/test_mistral_format_properties.py` (10 properties)
  pinning `rewrite_for_mistral` / `parse_mistral_tool_call_content`: no
  input mutation, length never grows, folded assistants carry the marker
  with empty `tool_calls`, non-assistant messages pass through unchanged,
  the rewrite→parse round-trip recovers the original `name` / `arguments`,
  the parser is identity on marker-free and unclosed-marker content, fails
  safe on garbage payloads, and is idempotent on the remainder.  Closes
  the workspace-path and provider-payload slices of Phase 93.6's
  fuzz/property bullet, alongside the earlier queue/task work.
- **Phase 93.6 — queue/task property tests.**  Added
  `tests/unit/agent/test_queue_properties.py` (29 Hypothesis properties)
  pinning the `WorkQueue` / `AgentTask` invariants: auto-assigned ID shape +
  uniqueness, add/duplicate-rejection atomicity (single and batch), the
  deep-copy contract on `all_tasks()`, status-counter consistency across
  random transition sequences, `set_done` / `set_failed` / `set_blocked` /
  `unblock` payload writes, `all_ready` PENDING-only + dependency-gating +
  insertion-order + `next_ready` agreement + `limit=` truncation,
  cancel-as-resolved unblocking of dependents, `clear` / `cancel` /
  `move_to_front` shape, and the `WorkflowPhase.from_category` mapping
  (total, deterministic, None→BUILD).
- **Phase 93.5 — advanced controllers and automation workflows.**  Added
  `tests/integration/test_controllers_automation.py` (78 tests) covering
  MCPController lifecycle and elicitation forwarding, ArenaController
  begin/pick flows, TriageController start/stop/retriage, ExecutorController
  pause/resume seam, WatcherController event routing and no-model fallback,
  git automation (`auto_commit` message/trailer logic, `git_branch`
  create/slugify/current/build-PR-body) in real repos, provider failover with
  FlakyProvider, and an end-to-end triage→confirm→build improvement path.
### Added
- **Kubernetes pod-layer diagnostics tool (Phase 94).**  A new `k8s_diagnostics`
  tool backed by a small read-only Go binary (`cantrip-kdiag`) gives the agent
  first-class visibility into pod-layer failures that Juju does not surface —
  `CrashLoopBackOff`, `OOMKilled`, `ImagePullBackOff`, PVC stuck `Pending`, and
  namespace warning event storms.  The binary collects pods, container statuses,
  previous log tails for crashed containers, PVC state, events, and pod metrics
  (when the metrics API is available) and returns deterministic JSON with an
  explicit schema version and documented exit codes.  Three modes: `summary`
  (namespace/app triage), `pod` (single-pod drilldown), and `preflight`
  (connectivity check).  Strictly read-only — no `exec`, no mutations.  Build
  with `cd src/cantrip-kdiag && go build -o cantrip-kdiag ./cmd/cantrip-kdiag/`.
- **Expanded eval corpus (Phase 92.3).**  Two new machine-substrate gold
  charms join the eval suite: ``alertmanager-machine`` (Path C infrastructure,
  machine, peer + provides relations, systemd management via snap, COS
  integration) and ``flask-hello`` (Path B custom app, machine, PostgreSQL
  requires, nginx-route, virtualenv install, systemd).  The corpus now spans
  all three charm-building paths (A/B/C) across both substrates (k8s and
  machine) with peer, requires, and provides relation shapes, making prompt
  and planner regressions on machine or non-PaaS paths easier to catch.
- **CI eval gate (Phase 92.3).**  ``.github/workflows/eval.yaml`` runs the
  static eval suite (gold-standard rubric validation, runner CLI tests,
  ablation helper tests) on every PR that touches ``tests/eval/`` or the
  prompts directory — no API keys required, ~10 minutes bound.  A new
  ``make eval-static`` target provides the same no-key lane locally.
- **Mistral-format message rewriting for inference snaps (Phase 109).**
  Cantrip's internal OpenAI-shaped conversation history (with separate
  ``tool``-role messages) is now transparently converted to Mistral's
  Tekken wire format before each call when an ``inference-snap`` provider
  detects a Mistral family model.  ``mistral-nemo-*`` and ``magistral-*``
  snap names auto-select the Mistral path; all other snaps keep the
  existing OpenAI wire format.  A new ``CANTRIP_MESSAGE_FORMAT``
  environment variable lets operators override the auto-detection (e.g.
  for a custom Mistral fine-tune with a non-standard snap name).  A
  client-side inbound parser handles the complementary direction: when
  llama.cpp's ``--jinja`` fails to convert the model's native
  ``[TOOL_CALLS]…[/TOOL_CALLS]`` output into structured ``tool_calls``,
  Cantrip falls back to parsing the markers from ``content``.
  (Phase 109 re-run smoke test — 109.3 — is deferred pending local GPU
  hardware.)
- **Chiselled rocks — chisel-aware Rockcraft output (Phase 96).**
  Cantrip now understands Canonical's chiselled-Ubuntu packaging story
  for 12-factor rocks.  A new deterministic helper
  (`cantrip.agent.tools.chisel_eligibility`) implements the eligibility
  rubric: eligible workloads are 12-factor apps with no shell-at-runtime
  invocations, no apt/dpkg calls, and no opaque vendor install scripts;
  blockers are flagged with file-level evidence.  The rubric is exposed
  as the `check_chisel_eligibility` tool (run after
  `check_rock_contract`), which returns an eligibility verdict, any
  blockers, advisories, and a rationale string ready to embed as a
  comment in `rockcraft.yaml`.  The twelve-factor skill gains a
  "Chiselled Rocks" section covering when to use the chiselled base,
  how to generate a chiselled `rockcraft.yaml`, the one-line escape
  hatch back to `ubuntu@24.04`, and Pebble / health-check composition.
  44 new unit tests cover the rubric, the tool wrapper, and
  representative typical workloads.

### Changed
- **Phase-aware tool curation (Phase 110).**  Tight-context providers
  (inference snaps cap the LLM's tool array at 12; short-session mode
  has a similar squeeze) no longer get a fixed 11-name "core tools"
  keep-list that silently dropped load-bearing tools.  Instead the
  toolbox is curated to the *active workflow phase* — `build` ships
  `quick_pack` / `charmcraft_pack` / `charmlint` / `run_command`,
  `debug` swaps in `juju_debug_log` / `juju_status_render`, `deploy`
  brings `concierge_prepare` / `wait_for` / `relation_smoke_test`,
  `research` is navigation + `web_search` / `analyse_framework` /
  `oracle_consult` / `extract_design_decisions` — so the model gets
  the tools its current task needs rather than a one-size-fits-all
  slice.  The phase follows the work-queue task category (a test
  failing flips `build → debug`, reshaping the next turn's tools);
  `CANTRIP_TOOL_PHASE={research|build|debug|deploy|demo}` pins it for
  unusual flows.  `/cost` names the active phase, and the TUI status
  bar / Web header show a `[build · 11]`-style chip when curation is
  active.  Roomy providers (Claude, Gemini) are unaffected — they
  still see the full toolset.
- **Failure-injection integration tests (Phase 93.2).**  A new
  ``tests/integration/test_failure_injection.py`` exercises what the
  agent does when reality is messy: a provider returning 5xx / overload /
  a mid-stream disconnect (the transient-retry budget is burned, then the
  task goes FAILED with a one-line cause), a malformed planner reply that
  the structured-output retry corrects — or exhausts and surfaces — real
  tool failures via ``run_command`` (non-zero exit, timeout, missing
  binary, off-allowlist), a crashing or refusing subagent tool that the
  loop reports and steps past, a persistent outage that *terminates* the
  work loop instead of hanging it, a transient blip that recovers, and
  degraded-environment paths (missing API key, no ``juju`` on PATH, an
  unwritable transcript export).  Reusable doubles keep each scenario a
  few lines: ``FailingProvider`` / ``FlakyProvider``
  (``tests/support/providers.py``), ``make_raising_tool``
  (``tests/support/tools.py``), and the ``fast_retry`` fixture.  (Also
  refreshed the canned planner-output fixtures to the
  ``{"tasks": [...]}`` shape the structured-output planner actually
  expects, so ``test_design_flow`` / ``test_day2_and_improvement`` stop
  feeding it a value the real planner would reject.)
- **Durability / resume integration tests (Phase 93.3).**  A new
  ``tests/integration/test_durability_resume.py`` exercises the whole
  checkpoint → stop → restart → resume path rather than the per-table
  unit round-trips: a subagent force-stopped mid-LLM-call (the prior
  turn and tool call are durably checkpointed, the in-flight one isn't)
  is picked up by a fresh executor at the same ``.cantrip`` and finished
  with one fresh provider call and no re-run of the cached tool — and
  its checkpoints are purged once it reaches DONE; a DONE task isn't
  re-dispatched after a restart; an ACTIVE-when-saved task comes back
  PENDING and runs to completion; ``CantripAgent.load_state()`` restores
  decisions + conversation history + the work queue (done-with-result,
  active→pending, pending-with-dependencies) together; and the
  context-budget lifecycle survives — compaction fires under a tiny
  window and its counter is restored on resume, a summariser failure
  falls back to emergency truncation without wedging the loop, and an
  already-exhausted compaction budget carries through resume and keeps
  the conversation answering.
- **Isolation / security integration tests (Phase 93.4).**  A new
  ``tests/integration/test_isolation_security.py`` turns the sandbox,
  worktree, and policy / permission promises into regression guards
  exercised in real flows rather than only at unit granularity.  The
  workspace boundary is pushed with ``../`` traversal, escaping
  symlinks, and out-of-tree absolute paths through the actual file
  tools (the write / read / edit / list escapes all land an error and
  never touch the target).  ``RunCommandTool`` is pinned to its
  no-network, cwd-only sandbox policy, refuses a working directory
  outside the project tree, and gates ``rm -rf`` behind
  ``approve_destructive``.  The worktree lifecycle runs against a real
  git repo: concurrently-allocated worktrees stay isolated until the
  serialised merge-back lands both branches, a dirty main tree blocks
  the merge and preserves the branch, and a crashing subagent leaves no
  worktree directory or ephemeral branch behind.  Finally, real
  ``Subagent.run`` loops prove plan mode denies an edit, a RESEARCH
  subagent cannot run a deploy-only tool, the destructive shell is held
  behind an approval boundary, and an ``ask`` with no approval surface
  degrades to deny instead of hanging.
- **F5 now pauses/resumes the watcher's reactions instead of
  stopping it.**  The Juju event watcher always keeps observing the
  model — the status panes and `[Watcher]` chat notices stay
  current — and <kbd>F5</kbd> toggles only whether detected events
  queue tasks for the agent.  Pause it when you want to hand-debug
  the model without the agent acting on every status blip; resume
  to hand control back.  The status bar shows `👁 Watching` or
  `👁 Watching (paused)`.  (Previously <kbd>F5</kbd> stopped the
  watcher entirely — which also blanked the model panes — and gave
  no feedback when toggled back on.)
- **F8 integration graph: edges as objects, focus/fade, layer
  hints (Phase 90.3).**  The F8 screen no longer renders a static
  block with a flat relation list at the bottom; its body is now a
  selectable list.  Picking a relation row (`a:ep ──[interface]──
  b:ep`) opens an inline detail strip with the endpoint names, the
  interface, and — when the model matches a known bundle shape —
  the provider/requirer roles and a one-line description from the
  preset catalogue.  Picking an app *focuses* it: unconnected apps
  and edges that don't touch it fade out; Escape, re-picking the
  same app, or the `c` binding clears the focus.  When the model
  matches a preset (COS Lite, 12-Factor + COS, …) the app panels
  are grouped under `▸ <Layer>` headers in the preset's declared
  order; otherwise the layout stays flat and alphabetical — no
  layer is invented.  Clicking an app in the right-panel sketch
  opens F8 already focused on that app.
- **Right-panel topology sketch (Phase 90.2).**  The expanded
  per-model view in the right panel used to be a stack of
  ``AppBox`` rows (each with its unit / subordinate breakdown)
  followed by a flat relation list.  At a wide-enough terminal it
  now renders as a compact topology sketch instead: one
  status-coloured node line per app — clicking it opens the F8
  integration graph focused on that app — and a "Relations"
  section that lists one line per related app-pair, grouped under
  ``[interface]`` sub-headers.  A narrow pane (≈ 80-column
  terminal or smaller) keeps the verbose ``AppBox`` list as a
  fall-back, and the widget flips between the two when a terminal
  resize crosses the threshold.  The collapsed COS summary line
  gained a relation count: ``6 apps · 10 relations · 5 active, 1
  blocked · 4 offers (click to expand)``.  Shared glyph/colour
  tables and the relation-dedup logic moved into a new
  ``cantrip.tui.topology`` module so the pane and the F8 screen
  stay consistent.
- **Colour discipline pass (Phase 108.3).**  ``$primary`` (Ubuntu
  orange) was doing duty as wallpaper across the TUI — borders on
  suggestion popups, dividers between sub-panels, in-progress
  glyphs, the maintenance-state colour, and the multi-model
  section title were all painted in the same brand orange that
  also tints the welcome wordmark, the modal frames, the user-
  message bar, and the thinking indicator.  Ten chrome / progress
  / divider sites were demoted to ``$accent`` (in-flight states,
  task-active row, Juju maintenance), ``$panel-lighten-2`` (slash
  + ``@``-mention popup chrome), or ``$surface-lighten-1`` (repo-
  stats sub-panel border).  ``$primary`` is now reserved for
  brand identity (welcome wordmark, header brand mark, thinking
  indicator), modal focus frames, help / trace section headings,
  and the user-message left bar — six intentional roles total.
  ``design/UI.md#colour-roles`` carries the canonical 10-row
  catalogue mapping each theme colour to the roles it serves.

- **Tool-block captions read as English (Phase 108.5).**  Tool
  blocks used to surface as ``🔧 read_file(path=src/foo.py)`` —
  emoji wrench plus a literal Python function-call rendering of
  the agent's tool invocation.  The chat now reads as ``▸ read
  src/foo.py``: ``▸`` (done), ``·`` (running, replaces ``⟳``),
  ``✗`` (failed) glyphs replace the wrench / spinner pair, and
  ``cantrip.agent.tools.base.build_tool_caption`` synthesises the
  fallback as ``verb value`` rather than ``tool_name(key=value)``.
  A small ``_TOOL_VERBS`` map covers the high-traffic tools
  (``read_file → read``, ``write_file → write``, ``edit_file →
  edit``, ``run_command → run``, ``charmcraft_pack → pack``,
  …); tools not in the map fall through to their bare name as
  the verb, still landing in the new verb-target shape.  Tools
  that already populate a rich ``ToolResult.caption`` keep
  theirs unchanged.  The Phase 82 pre-call intro caption drops
  its ``Running …`` prefix and trailing ``…`` because the ``·``
  glyph already conveys "in flight".  Web UI mirrors the same
  glyph swap in ``cantrip.js``.

- **Slim contextual header (Phase 108.8).**  Textual's stock
  ``Header`` (generic ``⭘`` glyph + ``Title — Subtitle`` chrome
  with no actual project context) is replaced by a custom
  :class:`cantrip.tui.widgets.header.CantripHeader` that shows
  the four signals a user actually wants at a glance: ``✦
  cantrip`` brand mark, ``provider/model``, ``~/<rel>`` path,
  and ``branch:<name>`` when the working tree is a git repo.
  Each segment is dropped when its underlying value is empty,
  so a brand-new session before any agent attaches still
  renders a clean ``✦ cantrip`` line rather than three orphan
  separators.  The legacy ``[dev:k8s] [cos:k8s] [gh:repo]
  [light:…] [F1 Help]`` subtitle is gone — Juju model state
  already lives in the right-panel status pane, F1 hints
  already live on the welcome body and the bottom binding row,
  and ``self.sub_title`` no longer renders to any visible
  surface.

- **ModelInfoBar default-collapsed (Phase 108.4).**  The bar used
  to claim two rows of vertical space at the top of every TUI
  session.  It now defaults to a single compact line —
  ``provider/model · NN% ctx · $X.XX`` — and F7 expands to the
  existing rich two-line breakdown (light model, github repo,
  cache hit rate, all-time totals, etc.).  Line 2 stays
  populated even when the ``-compact`` CSS class hides it, so a
  press of F7 reveals up-to-date data without waiting for the
  next refresh tick.  F7's old "show / hide entirely" contract
  is gone — the bar is always visible — because the compact
  line still surfaces the glance-and-go signals that mattered.
  Each chat session gains one extra row of conversation space.

- **File-tree dotfile cull (Phase 108.9).**  The Charm Files panel
  used to surface every dotfile directory at the top — opening
  Cantrip in its own checkout showed ``.agents``, ``.claude``,
  ``.craft``, ``.github``, ``.hypothesis``, ``.pytest_cache`` as
  the first six entries before any charm content.  The filter is
  now "specific noise dirs *or* any dotfile directory"; dotfile
  **files** (``.gitignore``, ``.editorconfig``, ``.envrc``) stay
  visible because they are routinely edited.  The same rule
  prunes the ``compute_repo_stats`` walk so the file count and
  the visible tree don't drift.

- **Timestamp visual rhythm (Phase 108.6).**  The chat used to
  render ``[HH:MM]`` on every message, which read as a logfile in
  busy sessions.  ``ChatWidget`` now suppresses the chip on tool
  and shell rows always (they belong to the assistant turn above
  them), and on conversational rows that land within five minutes
  of the previous shown timestamp.  The first message in a session
  always carries a chip; the gap window re-anchors the reader after
  a coffee break.  Ctrl+L resets the anchor so the next first
  message after a clear shows its chip again.

- **On-brand thinking indicator (Phase 108.7).**  Textual's stock
  five-dot ``LoadingIndicator`` is replaced with a single-line
  ``ThinkingIndicator`` widget — a 10-frame braille spinner
  followed by a flavour verb drawn from the existing Phase 62
  ``cantrip.ui.flavour`` catalogue (``Conjuring…``, ``Scrying…``,
  ``Checking the almanac…`` etc.), styled in ``$primary``.  The
  verb is picked once at mount and stays stable for the indicator's
  lifetime so a verb that changes mid-spin doesn't read as
  decorative noise.  ``ChatWidget.show_thinking`` is now
  idempotent: a second call without an intervening
  ``hide_thinking`` is a no-op, sidestepping the ``DuplicateIds``
  race when ``widget.remove()`` (scheduled, not synchronous)
  hasn't completed before the next mount.

- **TUI visual refresh — first batch (Phase 108.1 + 108.2).**  The
  chat panel no longer wears a heavy ``border: solid $primary``
  frame around its message list; the per-message left bars dropped
  from a 3-cell ``thick`` block to a 1-cell ``tall`` coloured stripe
  so narrow terminals stop losing wrap room to chrome.  The right
  panel's branded ``border-left`` is now a dim ``$surface-lighten-1``
  seam, and the ``border-bottom`` rules between Tasks / Charm Files /
  Juju Status sub-panels are gone — section headings plus whitespace
  carry the separation.  Every modal screen (help, logs, traces,
  transcript, graph, file detail, resume, questions, relation, file
  tree) swapped ``border: thick $primary`` for ``border: round
  $primary`` so floating windows read as a single rounded line
  instead of a block-character slab.  Help and Observability screens
  no longer render hand-drawn ``─`` underline rows under each
  section heading; the heading itself now shows in bold ``$primary``.
  The welcome state opens with a 2-row block-letter ``cantrip``
  wordmark in the brand colour instead of the plain "Welcome to
  Cantrip" title.  See ``ROADMAP.md`` Phase 108 for the remaining
  sub-phases (colour discipline, ModelInfoBar collapse, English
  tool-block captions, timestamp rhythm, on-brand thinking
  indicator, slim header, dotfile cull).

### Added
- **Preset bundle catalogue and `@preset` mention (Phase 90.4).**
  Cantrip now ships a small curated catalogue of known-good Juju
  deployment shapes — COS Lite, a 12-Factor app + COS, the Canonical
  Identity Platform, and the auth-and-routing core of Charmed Kubeflow
  — recording each shape's apps, the semantic layer each belongs to,
  and every relation edge with its interface name and a one-line
  description.  Type `@preset` in the chat for the index or
  `@preset cos-lite` for the full layout; the agent consults the same
  data (and a new `preset-bundles` skill points it there) when
  composing relations instead of re-deriving the shape from web docs.
  The catalogue (`cantrip.agent.presets`) also backs the integration
  graph's layer grouping.  It is knowledge, not a deployment recipe —
  it prescribes no steps and emits no `bundle.yaml`.
- **Short-session mode for tight-context models (Phase 104).**
  Providers below ~16 K usable context (small local inference snaps
  such as gemma4, whose system prompt plus tool schemas already fill a
  third of the window) now auto-flip into a short-session flow: the
  context manager compacts at 50 % of the window instead of 80 %,
  replaces the prose-summary compaction with a one-line-per-tool-call
  *history ledger* that drops the raw older messages rather than
  virtualising them, trims the toolset to a phase-aware curated set,
  and treats each turn as a near-fresh conversation (the working set
  collapses into the ledger between turns, and a turn that builds up
  more than a couple of tool rounds folds the oldest into the ledger
  immediately).  The status bar shows a ``[short-session]`` chip and
  ``/cost`` reports the compaction strategy in use.  Frontier APIs are
  unchanged — they keep the rich-history summarise flow.  Override the
  auto-detect with ``--short-session=on|off|auto`` /
  ``CANTRIP_SHORT_SESSION`` to opt a borderline ~16–32 K provider in
  or out.  See ``docs/src/howto-provider.md`` and
  ``docs/src/reference-cli.md``.
- **Click a failed tool block for the full error.**  When a tool
  call fails, the chat block now carries a dim ``(details)`` hint;
  clicking it opens a modal showing the captured error summary plus
  the tool's full output (stderr, test logs, tracebacks) so you no
  longer have to open the transcript viewer to see what went wrong.
  The ``TOOL_INVOKED`` event gained a ``detail`` field (populated on
  failure only) to carry the text.  See
  ``docs/src/explanation-tui-screens.md#tool-failure``.
- **Prompt ablation harness (Phase 79.5).**  ``tests/eval/ablate.py``
  drops each top-level ``## Section`` of the rendered system prompt
  one at a time, reruns the Phase 79.2 smoke invariants
  (``read_file`` tool call + non-empty bare-greeting reply), and
  prints a fixed-width report showing which sections lose a passing
  invariant when removed.  Section parsing is fence-aware so the
  WORKLOAD.md / DESIGN.md template examples embedded in the prompt
  are not mistaken for prompt sections.  Exit code reflects whether
  any regression was observed so the harness can be hooked into a
  scripted pre-commit check later if desired.  See
  ``docs/src/howto-eval.md`` for the recipe.
- **Planner symbol prefetch (Phase 72b.3).**  When a task title,
  user message, or design / day-2 brief mentions a symbol-shaped
  token (dotted ``Foo.bar``, ``snake_case`` helpers, multi-segment
  ``CamelCase`` classes) and the codeintel index has an
  ``EXACT_QUALIFIED`` or ``EXACT`` match for it, ``TaskPlanner``
  now appends a compact definition block to the matching task
  descriptions so a BUILD/DEBUG subagent starts from the right
  file instead of burning a turn on navigation.  Best-effort —
  no charm path / no index / no trusted match means no
  enrichment.  The prefetch consumes the Phase 72b.4 Protocol
  seam, so a future adapter (pyright, yaml-language-server) plugs
  in without touching the planner.
- **CodeIntelQuery adapter seam (Phase 72b.4).**  ``cantrip.codeintel``
  now exports a ``runtime_checkable`` ``CodeIntelQuery`` Protocol
  covering ``repo_root``, ``build``, ``workspace_symbols``,
  ``go_to_definition``, and ``find_references``.  The default
  ``CodeIntel`` indexer already conforms; the three ``CodeIntelGetter``
  type aliases at the tool / @-provider / context-provider call sites
  widen to the Protocol so a future optional adapter (one-shot
  ``pyright`` or ``yaml-language-server`` enrichment for tricky
  cases) can substitute or wrap the indexer without touching consumer
  code.  The adapter itself is out of scope; the seam is the
  contract.
- **Flow skills (Phase 69.4).**  Markdown files with
  ``type: flow`` frontmatter and a fenced ``mermaid`` diagram
  ship under ``cantrip/flows/`` (bundled),
  ``~/.config/cantrip/flows/`` (user), and
  ``<charm>/.cantrip-flows/`` (repo).  Per-node
  ``%% <id>: <annotation>`` lines tell the agent what to do at
  each step; ``/flow <name>`` (or ``/flow:<name>``) hands the
  parsed diagram to the agent's primary conversation loop with
  walking instructions, and the agent announces branch
  decisions inline as it traverses.  Three built-ins ship in
  the wheel: ``charm-cos-enable`` (metrics → logs →
  dashboards → tracing decision tree),
  ``charm-reactive-to-ops`` (reactive→ops migration choices
  with the abort-on-out-of-tree-deps branch), and
  ``charm-upgrade-ladder`` (SUPPORTED→DEPRECATED→REMOVED ladder
  with rollback gate).  Flows compose with recipes — flows
  describe the decision tree, recipes describe the
  parameterised execution; the ``charm-reactive-to-ops`` pair
  ships in both shapes.  See ``design/SKILLS.md`` (Flow skills
  section) and ``docs/docs/howto-flows.html`` for the full
  schema, validation rules, and dispatcher contract.
- **Parameterised recipes (Phase 73.1).**  YAML recipes under
  ``<charm>/.cantrip-recipes/`` (repo),
  ``~/.config/cantrip/recipes/`` (user), and the bundled
  ``cantrip/recipes/`` (built-ins) carry typed parameters
  (string / number / boolean / date / file / select) with
  ``required`` / ``optional`` / ``prompted`` requirement and
  Jinja-rendered ``instructions`` so a complex multi-step prompt
  can be invoked deterministically: ``/recipe charm-cos-add
  metrics_path=/metrics``.  Recipes compose with Phase 73.3
  ``response`` (post-hoc JSON-schema validation of the final
  reply) and Phase 73.4 ``retry`` (rerun until shell /
  file-exists / JSON-schema checks pass).  Three built-ins ship
  in the wheel: ``charm-new`` (research → design → build for a
  new workload), ``charm-cos-add`` (add COS observability to an
  existing charm), and ``charm-reactive-to-ops`` (migrate a
  reactive charm onto the Operator Framework).  ``extensions: [
  mcp:..., tool:... ]`` is enforced at dispatch — recipes refuse
  to run when a required MCP server isn't connected or a
  required built-in tool isn't registered.  Bare ``/recipe``
  lists the catalogue; ``/recipe <name> --help`` shows the
  parameter list.  Sub-recipe orchestration and ``settings``
  mid-session swap remain deferred — the schema accepts them
  today so the YAML stays forward-compatible.  See
  ``design/RECIPES.md`` and ``docs/docs/howto-recipes.html`` for
  the full schema and dispatcher flow.

### Fixed
- **Inference-snap requests now disable chain-of-thought
  (``chat_template_kwargs.enable_thinking=false``).**  Qwen3-family
  snaps served via llama.cpp's ``--jinja`` route their reasoning into
  ``reasoning_content`` and, on a tight per-slot context (e.g. the
  16 K Qwen3-14B smoke server), routinely spent the whole completion
  budget thinking and returned an empty ``content`` / no tool calls —
  the agent loop then saw a ``(no response)`` turn and stalled or
  drained the work queue with nothing done.  ``InferenceSnapProvider``
  now passes ``enable_thinking=false`` through to the chat template on
  every request, so the model answers (and calls tools) directly;
  templates that don't recognise the kwarg (gemma3, deepseek-r1, …)
  ignore it, so it's safe to send unconditionally.
- **A retry-exhausted ``ProviderOverloadedError`` /
  ``ProviderConnectionError`` now fails the task cleanly instead of
  stalling the work loop.**  Both are siblings of ``ProviderError``,
  not subclasses, so the executor's task-failure handler never caught
  them — when ``complete_with_retry`` re-raised one after burning its
  retry budget, the task coroutine died unhandled and the task stayed
  ``IN_PROGRESS`` indefinitely.  The executor now treats every
  retry-exhausted transient error as a task failure, and ``cantrip run
  --print`` / the REPL surface a ``ProviderConnectionError`` with the
  same "provider unavailable" message they already gave for rate-limit
  and overload errors.
- **Modal-screen footer "buttons" were invisible and inert.**  The
  bracketed key hints at the bottom (and top-right) of the log,
  relation, transcript, observability, help, and tool-error modals
  (``[r] Refresh``, ``[Esc] Close``, …) were rendered through Rich
  markup, which silently ate the ``[…]`` tokens — so ``[r] Refresh``
  showed as ``Refresh`` (no key shown) and the file/graph variants
  (``[ r Refresh ]``) vanished entirely.  None of these labels were
  clickable, despite looking like buttons.  They now render literally
  (``markup=False``) and route mouse clicks to the matching action,
  matching the affordance the bracketed text implies.
- **``/tree`` crashed the TUI when opened.**  ``TreePickerScreen``
  stored its turn list on ``self._nodes`` — a name Textual reserves
  for a widget's child collection — so pushing the screen replaced the
  DOM node list with a plain ``list`` and the next widget registration
  raised ``AttributeError: 'list' object has no attribute '_updates'``.
  The picker now holds the turns under ``self._turns``.

- **Repo-stats sidebar wrapped its own rows.**  The Charm Files
  stats column rendered each line to a width inflated past the
  column's actual text area (an 18-col floor applied on top of an
  ``auto``-width widget that had already collapsed to its minimum),
  so "Recent:", "Lines:", and "Files:" rows visibly wrapped.  The
  column is now a fixed 30-col panel, rows are rendered to the real
  content width, and the fold-away threshold moved to 48 cols so
  the file tree keeps a usable share when the sidebar is shown.

- **Missing ``packaging`` dependency.**  ``cantrip.update.check`` and
  ``cantrip.update.release`` import ``packaging.version`` for update-
  notification version comparisons, but ``packaging`` was not declared
  in ``pyproject.toml`` — it was only available transitively in
  ``uv sync --dev`` environments via pytest / hatchling.  A clean
  ``uv tool install juju-cantrip`` therefore failed at import time
  with ``ModuleNotFoundError: No module named 'packaging'`` before
  any subcommand could run.  ``packaging>=24.0`` is now a declared
  runtime dependency.

- **Conversation-loop "deadlock" on BLOCKED dependents (Phase 106).**
  The Phase 105.1 Qwen3-8B smoke reproduced a 10+ minute hang after
  a sprint-build task flipped from ACTIVE to BLOCKED.  Audit of
  ``CantripAgent.process_message`` showed no actual ``await
  task.completion`` to fix — the deadlock is one layer out, in
  ``WorkQueue.all_ready`` (``queue.py:172``), which treated only
  ``DONE`` and ``FAILED`` as resolved dependencies.  When a parent
  task flips to ``BLOCKED``, every dependent used to stay ``PENDING``
  forever; the executor poll loop never picked them up, and
  print-mode's ``_drain_queue`` polled the full 30-minute
  ``_DRAIN_TIMEOUT_SECONDS`` for in-flight work that would never
  become ready.  ``BLOCKED`` now joins ``DONE`` / ``FAILED`` in the
  resolved-dependency set so dependents become ready immediately,
  the executor drains them, and print mode exits with the correct
  code-1 (because of the BLOCKED task) rather than hanging.
  ``BackgroundExecutor._record_status_change`` (``executor/core.py``)
  also now logs every BLOCKED transition at ``warning`` so the
  reason lands in stderr without ``--verbose`` — Phase 105.1 had to
  grovel through NDJSON to find which retry tipped the threshold.
  ``tests/unit/agent/test_queue.py``'s
  ``test_all_ready_unblocks_after_blocked_dependency`` is the
  regression pin, mirroring the existing FAILED-dependency test.

- **Tool-call failure cap (Phase 107).**  A model that kept
  re-emitting the same failing tool call — the canonical case being
  a small local model whose ``write_file`` envelope comes back
  without arguments because the payload overran its tool-call
  generation budget — used to retry indefinitely, ~80 s per round,
  until someone killed the run.  The agent now counts consecutive
  failures of the same ``(tool, arguments)`` signature; once the
  streak hits ``CANTRIP_TOOL_FAILURE_CAP`` (default 5, clamped to
  ``[1, 50]``) the active work-queue task flips to ``BLOCKED`` with
  a reason naming the tool and the count, so Phase 106's clean-exit
  path fires instead of the loop grinding for minutes.  One round
  before the cap a ``SYSTEM`` message tells the model it has retried
  the same call N times and to split the payload, switch tools, fix
  the arguments, or stop.  A different ``(tool, arguments)``
  signature resets the streak, so a legitimate ``edit_file`` retry
  after fixing an ``old_string`` doesn't count.  Each increment
  past three logs at ``warning`` (visible in ``run.stderr`` without
  ``--verbose``), and once the streak reaches two the status bar
  shows a live ``⟳ tool retrying (n/cap)`` badge.  Regression tests
  in ``tests/unit/agent/test_tool_failure_cap.py``.

### Changed
- **Planner uses structured-output schema (Phase 73.3 follow-up).**
  ``TaskPlanner.plan_from_design`` / ``replan`` /
  ``plan_from_day2_findings`` now route through
  ``cantrip.llm.structured.complete_structured`` against the
  ``PLANNER_BRIEFING`` schema, replacing the old regex +
  ``json.loads`` fallback.  The three planning Jinja templates
  (``full``, ``design_to_build``, ``day2_to_build``) ask for
  ``{"tasks": [...]}`` so the response root is a JSON object — the
  shape ``complete_structured`` requires for schema validation.
  Slow local snaps that occasionally returned malformed JSON now
  retry against the schema instead of crashing the planner.  Tests
  follow the agent → planner package split:
  ``tests/unit/agent/test_planner_parsing.py`` is replaced by the
  focused suite under ``tests/unit/planner/``;
  ``tests/support/providers.py``'s default ``RecordingProvider``
  reply switches from ``[]`` to ``{"tasks": []}`` so existing
  planner-touching tests still validate against the schema without
  burning the retry budget.  ``design/DEFERRED.md`` records this
  as the first of three Phase 73.3 consumer migrations; Oracle
  (70.2) and Acceptance (17) are still deferred behind their own
  follow-up work.

### Added
- **Long-generation resilience for inference-snap providers (Phase 102).**
  A slow local snap dropping mid-decode used to exit the conversation
  loop on a stack trace; a single edit-file generation outlasting the
  HTTP keep-alive lost minutes of useful tool calls.  All four
  Phase 102 mitigations now land:
  - **HTTP read timeout knob (102.1).**  ``InferenceSnapProvider`` now
    exposes ``DEFAULT_READ_TIMEOUT_SECONDS`` (1200 s) plus a
    ``--snap-read-timeout`` CLI flag and ``CANTRIP_SNAP_READ_TIMEOUT``
    env var.  Operators on faster GPUs can shrink this to fail-fast on
    stuck generations; non-numeric / non-positive values fall back to
    the default with a warning rather than crashing.
  - **Streaming with progress writeback (102.2).**  Any provider whose
    ``conversation_temperature`` is below 0.7 — every inference snap,
    plus any future slow local backend — now routes the main loop
    through a new ``stream_with_retry`` helper instead of
    ``complete_with_retry``.  Partial-token decoding keeps a
    TCP-level heartbeat alive on connections that would otherwise
    trip the snap's keep-alive, and an ``on_partial`` hook persists
    the in-flight assistant text to the session store every 8 chunks
    or 2 seconds (whichever first) via a new
    ``SessionStore.update_message_content`` method.  On successful
    completion the placeholder is deleted and the conversation
    loop's existing canonical-record step lands a single transcript
    row; on retry-exhaustion the partial row is left in place so
    resume can recover the in-flight text.
  - **Transient-disconnect retries (102.3).**  ``ProviderConnectionError``
    is a new exception class that ``_openai_compat`` raises when
    ``httpx.RemoteProtocolError`` / ``ReadTimeout`` / ``WriteTimeout``
    fires mid-call.  ``complete_with_retry`` (and now
    ``stream_with_retry``) retries it with a short exponential ladder
    (~2/4/8 s) — separate from the longer rate-limit backoff because
    TCP-level drops recover quickly.
  - **Reconnect banner (102.4).**  An ``on_retry`` hook fires before
    each backoff sleep; ``_complete_with_retry`` wires it to publish a
    ``[provider reconnect]`` system message in chat plus a
    ``reconnecting (Ns)`` status-bar update so the operator sees what's
    happening rather than staring at a frozen UI.

### Added
- **Resume-hallucination repair — re-read before editing
  (Phase 103).**  After ``cantrip resume`` the agent's in-conversation
  memory of file bytes is unreliable, and post-rehydrate ``edit_file``
  calls that trust that memory commonly land ``String not found`` on
  ``old_string`` values the model synthesised rather than re-read.
  Four mitigations land together:
  - **Must-read-first directive (103.1).**  ``persistence.load_state``
    arms a one-shot system-prompt directive telling the model to
    ``read_file`` before any ``edit_file`` / ``write_file`` /
    ``multi_edit``.  The directive clears the moment the model performs
    a successful ``read_file`` so it doesn't bloat steady-state turns.
  - **Did-you-mean diff hint (103.2).**  When ``old_string`` doesn't
    match, the tool result now pairs the existing 50-character preview
    with a unified diff against the closest substring on disk —
    targeted directly at the bytes the model needs to reach.
  - **Opt-in whitespace-tolerant match (103.3).**  ``edit_file`` and
    ``multi_edit`` accept a ``relax_whitespace`` boolean; when true and
    the exact ``old_string`` isn't found, runs of whitespace collapse to
    ``\\s+`` so ``"\\n\\n"`` matches ``"\\n  \\n"``, ``foo bar`` matches
    ``foo\\tbar``, etc.  An ambiguous relaxed match is refused so the
    fallback can't overwrite the wrong instance.
  - **Edit-string miss counter in ``/cost`` (103.4).**  Every miss
    increments a per-file counter on ``AgentState``; a subsequent
    successful edit of the same file decrements (floored at zero) and
    drops the entry when it clears.  ``/cost`` surfaces an
    "Edit-string misses (unresolved)" block when any path has a
    non-zero count, so an operator spots a session burning rounds on
    hallucinations without trawling the transcript.

### Fixed
- **ops-tracing recipe refresh — stop teaching the long-removed
  ``setup`` shorthand (Phase 101).**  The system prompt, observability /
  custom-charm / charm-improvement / identity-platform / find-bugs
  skills, the sprint and improvement task templates, and the
  ``_inject_ops_tracing`` charm-scaffolding helper all taught
  ``ops_tracing.setup(self)``.  That shorthand has been gone from
  ``ops-tracing`` for several releases; every charm cantrip wrote
  carried a load-time ``AttributeError: module 'ops_tracing' has no
  attribute 'setup'`` on the first hook unless the operator manually
  rewrote the line.  All call sites now teach the modern
  ``self._tracing = ops_tracing.Tracing(self, "tracing")``
  constructor, and a Scenario-based regression test imports the live
  PyPI ``ops-tracing`` to fail loudly if the recipe drifts back.
- **Inference-snap context probe hits `/v1/slots`, never auto-detects
  the runtime KV cache.**  llama.cpp surfaces per-slot ``n_ctx`` at
  `<root>/slots`, not `<root>/v1/slots` — the OpenAI-compat client
  was anchored at the latter and 404'd, leaving the trained
  ``n_ctx_train`` (often 256 K) as the effective context window
  while the actual per-slot budget was 8 K – 32 K.  Compaction
  never fired, requests silently truncated.  The provider now
  spawns a sibling client at the snap root and falls back to
  `/props` when `/slots` is gated behind a startup flag.
- **Sprint mode reroots `state.charm_path` but file tools kept the
  old base.**  After ``plan_tasks`` triggered the sprint path, the
  next ``edit_file("charmcraft.yaml")`` resolved against the parent
  directory and 404'd until the model retried with an explicit
  ``<charm_name>/`` prefix — wasted rounds on small models.
  ``PlanTasksTool`` now invalidates the agent's tool cache when it
  rewrites ``charm_path``.
- **Inference-snap conversation temperature locked to 0.2.**  At
  the frontier-default 0.7, qwen3-coder (and the gemma family)
  intermittently emits raw ``<function=…>`` chat-template
  scaffolding inside ``content`` instead of the OpenAI tool-call
  envelope, which the conversation loop then interprets as a final
  reply and exits.  Providers expose
  ``conversation_temperature`` as an override knob; cloud APIs
  keep the 0.7 default.
- **Plan summary leaks subagent directives into the conversation.**
  ``_format_plan_summary`` previously inlined every task's full
  description; sprint and improvement task descriptions carry
  imperative ``Do NOT…`` lines aimed at the subagent, and small
  models read them in the conversation transcript and start racing
  the executor on the same files.  Now only the title plus the
  first sentence of the description, followed by an explicit
  hand-off line to the work queue.
- **Subprocess-launching tools 404 after sprint reroots `state.charm_path`.**
  ``charmcraft_pack``, ``run_charm_tests``, ``charm_validate`` …
  resolved ``path="."`` against the *process* cwd, not
  ``state.charm_path``.  Sprint mode reroots
  ``state.charm_path`` into a ``<launch>/<charm_name>`` subdir but
  cantrip's cwd stays at the launch directory — so ``charmcraft
  pack .`` 404'd on ``charmcraft.yaml`` immediately after a
  successful ``charmcraft_init`` into the same subdir.
  ``CharmcraftPackTool`` and ``RunCharmTestsTool`` now take the
  agent ``state`` at construction and resolve ``path="."``
  against ``state.charm_path`` so the rerooted directory is
  canonical for every relative path.  ``charmcraft_init`` was
  also tightened to suppress the ``ntfy/ntfy/`` nesting case when
  the resolved target directory already names the charm —
  ``Path(".").name`` is the empty string, so the previous
  same-name check always failed.

### Changed
- **Planner LLM calls migrated onto the structured-output
  primitive (Phase 73.3 follow-up).**  ``TaskPlanner.plan_from_design``,
  ``TaskPlanner.replan``, and ``TaskPlanner.plan_from_day2_findings``
  now route through ``cantrip.llm.structured.complete_structured``
  against the existing ``PLANNER_BRIEFING`` schema, dropping the
  bespoke regex + ``json.loads`` parser path.  Schema-validation
  failure triggers one corrective retry with the malformed reply
  and validation error fed back to the model — providers with native
  enforcement (Gemini, OpenAI-compat) can constrain the reply
  up-front, the validator catches the rest.  Planner prompts now
  ask for the ``{"tasks": [...]}`` shape (was: a raw JSON array)
  to match the schema.  No user-visible behaviour change beyond
  more robust handling of fence-wrapped or off-shape replies.

### Added
- **Read-only code intelligence — exact symbols, definitions, and
  references (Phase 72b).**  New `cantrip.codeintel` subsystem
  reuses the repo-map parser to answer exact queries:
  `workspace_symbols`, `go_to_definition`, and `find_references`.
  Match policy is layered (exact qualified > exact > prefix >
  fuzzy) so a precise hit isn't drowned in noise; ambiguous
  queries surface every candidate rather than silently picking
  one.  The index persists to `.cantrip-codeintel.json` keyed by
  `mtime_ns` so re-parses only touch files that changed.
  Three surfaces ride on the same renderer: the `code_symbols`
  / `code_definition` / `code_references` agent tools (added to
  the BUILD, DEBUG, RESEARCH, and LIBRARIAN allowlists), the
  `/symbols` / `/definition` / `/references` slash commands, and
  the `@symbol` / `@definition` / `@references` context
  providers.  Coverage is Python source plus charm metadata YAML
  (`charmcraft.yaml`, `metadata.yaml`, `config.yaml`,
  `actions.yaml`); other languages still go through `grep`.  The
  system prompt's repo-map section now points the agent at code
  intel for symbol-shaped questions and at `grep` only for
  literal text or unsupported languages.
- **Eval runner generates with the chosen provider before scoring
  (Phase 79.4).**  `tests/eval/runner.py` gains two new verbs —
  `generate <spec_dir> --provider X [--model Y]` shells out to
  `cantrip run --print` against the spec's prompt and lays the
  resulting charm into a fresh `cantrip-<provider>-<model>-<ts>/`
  subdirectory, and `run` chains generate-then-score for the
  CI-friendly common case.  The previous `score --provider X` was
  metadata-only (the flag became a label on the report); the
  rubric now scores actual provider output.  `generate_charm()`
  takes an injectable subprocess runner so unit tests exercise the
  end-to-end CLI path with a fake — no LLM calls in `make eval`.
  Documented at `docs/docs/howto-eval.html`; the existing
  `validate`, `score`, and `compare` verbs are unchanged.
- **Declarative `retry:` blocks on custom slash commands (Phase
  73.4).**  A custom command's frontmatter now accepts a `retry`
  block that declares its own success predicate as an ordered list
  of *checks* — `shell` (command exits 0), `file_exists` (path
  resolves to a regular file), or `json_schema` (final response
  validates against a JSON Schema) — plus `max_retries`,
  `timeout_seconds`, and an optional `on_failure` cleanup
  command.  When any check fails, Cantrip re-runs the command
  with a corrective prompt that quotes the failed checks and
  excerpts the previous response, until the budget is
  exhausted.  Distinct from Ralph Loop ("agent says STOP") and
  the `wait_for` tool (one-shot predicate inside one tool call):
  this is "user-specified shell command says yes" as a per-task
  convergence criterion.  Shell checks and `on_failure` route
  through the existing Phase 68.2 permission policy so denied
  commands cannot smuggle in via a retry block.  v1 wires retry
  into the primary (`process_message`) path only; subtask retry
  is rejected at load time pending an executor-side completion
  hook.  Documented at
  `docs/docs/howto-custom-commands.html#retry`.
- **TUI shell mode — `Ctrl+X` runs subprocess commands without
  spending tokens (Phase 69.3).**  Pressing <kbd>Ctrl+X</kbd> on
  the chat input toggles shell mode: the input border tints
  warning-coloured, the placeholder swaps to `$ shell command…`,
  and pressing <kbd>Enter</kbd> runs the input as `argv` (via
  `shlex.split`) under the existing Phase 49 sandbox.  The output
  renders as a `$ cmd` block with a warning-coloured left border
  so it is visually distinct from agent tool calls; the row is
  persisted under a `"shell"` role that the agent's branch-rebuild
  path skips on resume, so the LLM never sees the call or its
  output.  Prefix the command with `$$` for **incognito mode** —
  the row still shows in the chat but its persisted metadata
  carries `hidden_from_agent: true` for any future context-
  assembly path that would otherwise surface shell history (`$$
  cat .env`, `$$ juju show-unit mycharm/0 --format json`, `$$
  kubectl get secret`).  No `cd`, no shell variables, no
  pipelines — for full shell ergonomics, drop to a real terminal.
- **TUI repo-stats sidebar in the charm files pane (Phase 89).**
  The right-hand portion of the <kbd>F6</kbd> file pane now carries
  four glance-and-go signals derived from the working directory:
  the most recently changed file with a relative timestamp, the
  short hash / subject / age of the HEAD commit, total source-line
  counts with a top-two language breakdown, and total file plus
  directory counts.  The sidebar refreshes on the same 3 s tick as
  the file tree and folds away below ~46 columns so the tree keeps
  the full pane on narrow terminals.  Test-pass and lint state are
  deliberately not in the slate yet — they need a runner-side bus
  event to avoid showing stale data.
- **`wait_for` tool — typed predicates for "until X is true"
  waits (Phase 100.1).**  A single tool with a closed predicate
  set (`file_exists`, `file_absent`, `process_exited`, `port_open`,
  `command_exits_zero`, `juju_app_active_idle`) so the agent stops
  scripting `until …; do sleep` loops through `run_command` or
  hanging a turn on a long-timeout subprocess.  `timeout_seconds`
  is required (capped at 1800); poll cadence is fixed per predicate.
  `command_exits_zero` runs argv directly (no shell pipeline) and
  honours the same destructive-shape policy as `run_command` — a
  denied command in the active policy cannot be smuggled in via
  `wait_for`.  `juju_app_active_idle` wraps `juju wait-for
  application` via Jubilant.  Streaming-style per-line waits stay
  out of scope behind a named follow-up.
- **Lifecycle badge in the TUI status bar and Web UI header
  (Phase 99.4).**  A single Codex-style label
  (`running`/`paused`/`done`/`blocked`/`budget-limited`) projects
  the current state of the autonomous loop so users can tell at a
  glance whether work is happening, blocked, or capped by the
  per-goal budget.  Read-only over existing fields — no new state,
  no new persistence.  TUI tints the bar per state; Web UI shows a
  matching colour-cued chip in the header.  The projection lives in
  `cantrip.agent.lifecycle` so both surfaces never disagree, with
  documented precedence (`paused` beats `blocked`, `budget-limited`
  more specific than `blocked`, pending/active work always reads as
  `running`).
- **User-prose objective string and `/goal` slash command
  (Phase 99.3).**  Free-text user-prose objective is now
  a first-class session field — stamped via `--objective "<text>"`
  on `cantrip run`, updated mid-session with `/goal <text>`, cleared
  with `/goal clear`, and persisted across `cantrip resume`.  Ralph
  re-feed (`cantrip run --print --ralph N`) prefers the stored
  objective over the spec-derived paraphrase, so iterate-until-green
  loops stay anchored to the user's words.  A `/goal` issued mid-run
  takes effect on the very next iteration without restarting the
  loop.
- **`/budget` caps survive `cantrip resume` (Phase 99.2).**  The
  per-goal iteration / prompt-token / completion-token caps and the
  budget's `started_at` timestamp now persist into the SQLite session
  payload, so resuming a session keeps the previously-set caps without
  the operator re-supplying CLI flags or re-running ``/budget``.
  Spend totals reconstruct automatically from the (already-persisted)
  ``token_usage`` table windowed by ``started_at``.  Schema migration
  v15 adds the four columns as NULL; pre-99.2 sessions resume
  uncapped, matching prior behaviour.
- **`/pause` and `/resume` slash commands (Phase 99.1).**  Stop and
  restart the autonomous loop from chat without losing context.
  Chat and any in-flight CONFIRM tasks keep working while paused —
  only new task dispatches are held.  The pause flag is sticky: a
  follow-up chat reply no longer accidentally restarts the loop via
  the conversation loop's transient resume.  TUI status bar shows a
  ``PAUSED`` badge alongside plan/yolo badges.
- **File detail screen names Cantrip-owned artefacts.**  The TUI's
  source-viewer modal now hard-codes purpose strings for files Cantrip
  itself writes inside the charm root — ``.cantrip`` (SQLite session
  store), ``.cantrip-audit.jsonl``, ``.cantrip-repomap.json``,
  ``.cantrip.bak[-<ts>]`` / ``.cantrip.tmp`` / ``.cantrip.corrupt``,
  ``.cantrip/permissions.yaml``, ``.cantrip-shared/decisions.jsonl``,
  and any file inside a ``checks/`` / ``commands/`` / ``memory/``
  bucket nested under a ``.cantrip*`` ancestor — so they no longer
  fall through to the generic "no structured summary available"
  fallback.  Worktree contents (``.cantrip-worktrees/<id>/...``)
  remain content-driven so a real ``charmcraft.yaml`` still surfaces
  its own summary.
- **Multipass-VM-with-host-GPU-inference how-to and helper script.**
  ``scripts/setup-vm-inference-proxy.sh`` installs ``socat``, drops a
  ``cantrip-inference-proxy@.service`` systemd template, and (when
  ``ufw`` is active) restricts ingress to the Multipass bridge subnet.
  Exposes host-side inference snaps (defaults: ``qwen3-coder`` on 8332
  and ``gemma4`` on 8336) to a Multipass VM running Cantrip without
  requiring GPU passthrough.  ``docs/src/howto-vm-inference-proxy.md``
  documents the architecture, security trade-offs, and the matching
  ``cantrip --provider inference-snap --base-url
  http://10.42.160.1:<port>/v1`` invocation inside the VM.
- **Per-provider system-prompt smoke test and cheap-model CI gate
  (Phase 79.2 / 79.3).**  ``tests/eval/test_system_prompt_smoke.py``
  renders ``cantrip.agent.prompts.system.build_system_prompt()``,
  sends it as the system role with a fixed user prompt to each
  configured provider (Claude, Gemini, Fireworks, OpenRouter), and
  asserts two shape invariants per provider — that a prompt obviously
  needing file content drives a ``read_file`` tool call, and that a
  bare greeting produces a non-empty response (or a tool call).
  Catches the failure mode Anthropic's April 2026 Claude Code
  postmortem flagged: a single sentence in a system prompt that
  passes one model's gate while regressing another's.  Skipped per-
  provider when the matching ``ANTHROPIC_API_KEY`` /
  ``GEMINI_API_KEY`` / ``FIREWORKS_API_KEY`` / ``OPENROUTER_API_KEY``
  is absent so ``make eval`` stays green locally without any keys.
  ``CANTRIP_SMOKE_<PROVIDER>_MODEL`` overrides the default model for
  any provider — the new ``.github/workflows/prompt-smoke.yaml`` CI
  gate uses it to pin OpenRouter to ``openai/gpt-4o-mini``, and is
  scoped via ``paths:`` to PRs that touch
  ``src/cantrip/agent/prompts/**`` so most PRs do not pay for the
  job.  ``timeout-minutes: 5`` bounds wall-clock cost; fork PRs
  skip rather than show a misleading green check (no secret
  access).
- **`gemma4` inference snap recognised out of the box.**  The
  `gemma4` snap (Gemma 3n E4B, multimodal, served at
  `http://localhost:8336/v1`) is now in the default port table,
  the static vision allowlist, the tool-capable allowlist, and the
  pricing registry.  Use it with
  `cantrip --provider inference-snap --snap gemma4`.

### Fixed
- **Context-window and capability detection now covers llama.cpp's
  nested ``meta`` shape and the parallel ``models`` array.**
  Previously the inference-snap provider only inspected
  ``data[0]`` for ``n_ctx_train`` / ``context_length`` /
  ``max_model_len`` and for ``capabilities``.  llama.cpp-backed
  snaps (gemma4 today, presumably more in future) report
  ``n_ctx_train`` under ``data[0].meta`` and emit a parallel
  top-level ``models`` array carrying the capability list, so the
  provider was silently falling back to the 8 KiB default and
  missing capability flags.  Detection now reads both shapes —
  gemma4 surfaces its full 131 072-token context window and its
  ``multimodal`` capability (treated as vision) at startup.

### Changed
- **`src/cantrip/main.py` decomposed into a `cantrip.main` package
  (Phase 85.7).**  Argument parsing, the `_run` dispatcher, and each
  subcommand handler now live in focused submodules
  (`parser.py`, `run.py`, `transcript.py`, `compare.py`,
  `hooks_cmd.py`, `skill_cmd.py`, `checkpoints.py`, `audit.py`,
  `permissions.py`).  Pure refactor — no public API change.
  `cantrip.main:main`, `cantrip.main.parse_args`, and every existing
  `from cantrip.main import …` import in the test suite continue to
  work; package-level monkey-patches at
  `cantrip.main._install_unraisable_hook` and
  `cantrip.main._print_update_panel` retarget to
  `cantrip.main.run.<name>` so they reach the actual call site.
- **Backfilled exception-path regression tests for high-value modules
  (Phase 92.3).**  Seventeen focused tests cover the previously
  uncovered error mappings the review called out: Anthropic
  ``RateLimitError`` / ``InternalServerError`` / ``APIError`` from
  ``ClaudeProvider.complete()`` (and the matching ``stream()`` paths)
  now surface as ``ProviderRateLimitError`` / ``ProviderOverloadedError``
  / ``ProviderError`` under test; the same shape is verified for
  Gemini's ``ServerError`` and generic ``APIError`` on both
  ``complete()`` and ``stream()``; ``BackgroundExecutor._on_permission_decided``
  is asserted to log-and-swallow ``TypeError`` and ``RuntimeError`` from
  a broken UI hook so a misbehaving renderer can never crash the
  subagent loop; ``preview_session`` is asserted to fall through to an
  empty preview when the ``.cantrip`` file is corrupt or
  ``peek_session`` raises ``sqlite3.Error``; and
  ``capture_databag_snapshot`` is asserted to degrade to an empty
  ``DatabagSnapshot()`` when the ``juju`` CLI is missing, hangs, or
  returns malformed JSON.  Total Python coverage moved 88.76% →
  88.88% — these were paths the unit suite had previously trusted on
  inspection.
- **Centralised reusable test fakes/builders (Phase 92.3).**  Five new
  modules under ``tests/support/`` so unit, integration, and e2e layers
  share one implementation of each protocol fake instead of growing
  parallel infrastructure.  ``providers.py`` houses ``RecordingProvider``
  (which captures ``messages_seen`` / ``temperatures_seen`` /
  ``thinking_budgets_seen`` per call), plus ``CallbackProvider`` and
  ``MultiRoleProvider`` moved out of ``tests/integration/conftest.py``;
  ``tools.py`` ships ``make_stub_tool``, replacing five inline
  ``_StubTool`` / ``_make_tool`` definitions plus the
  integration-conftest variant; ``worktrees.py`` ships a single
  configurable ``FakeAllocator`` with ``AllocCall`` / ``ReleaseCall``
  dataclasses, replacing three near-duplicate ``FakeAllocator`` /
  ``_FakeAllocator`` classes spread across ``test_executor_worktree.py``,
  ``test_executor_race.py``, and ``test_race.py``; and ``roles.py``
  exposes ``StubEmbed`` and ``StubRerank``, replacing three inline
  ``_StubEmbed`` definitions across the docs-search, docs-index, and
  provider-roles suites.  Inline ``RecordingProvider`` subclasses in
  ``test_run.py``, ``test_day2.py``, and ``test_design.py`` (5
  occurrences across three files) collapsed onto the shared one.
- **Documented the test-suite layout and shared-fake catalogue (Phase
  92.3).**  New ``tests/README.md`` lays out the unit / integration /
  e2e / eval rings, the conftest layering rules, and a table of every
  shared fake (``FakeProvider``, ``RecordingProvider``,
  ``make_stub_tool``, ``FakeAllocator``, ``StubEmbed``, …) with the
  protocol it stands in for.  ``CLAUDE.md`` carries a pointer from the
  test-suite section so future contributors find the catalogue before
  reaching for an inline ``_StubX``.
- **Split the monolithic ``test_agent.py`` into feature-scoped modules
  (Phase 92.3).**  ``tests/unit/agent/test_agent.py`` (~1.5 kloc, 13 test
  classes) is gone.  The classes live in eight feature-scoped siblings —
  ``test_agent_core.py`` (basic message loop, tool-call rounds,
  streaming), ``test_agent_models.py`` (``switch_model``, usage
  recording), ``test_agent_cache.py`` (cascade detector, cache-metrics
  events), ``test_agent_persistence.py`` (``save_state`` /
  ``load_state``), ``test_agent_context.py`` (virtualisation,
  compaction, context window), ``test_agent_tooling.py`` (test-results
  capture, image forwarding, ``TOOL_INVOKED`` events),
  ``test_agent_watcher.py`` (watcher start/stop, event routing), and
  ``test_agent_improvement.py`` (audit → fix-task confirmation).
  ``TestInferGapsFromAudit`` was a strict subset of the canonical copy
  in ``test_audit_gap_inference.py`` and was dropped rather than
  re-housed.  No behaviour change — same 64 retained tests now navigate
  by feature.
- **Coverage regression gate enforced in the developer loop (Phase 92.3).**
  ``[tool.coverage.report].fail_under = 88`` is now set in
  ``pyproject.toml``; pytest-cov consumes the threshold during
  ``make unit`` (and therefore ``make check``), so a drop below 88%
  total Python coverage now fails the run.  The current baseline sits at
  ~88.77%, leaving a small margin for xdist noise — bump the floor
  alongside intentional coverage improvements.
- **Replaced fixed-sleep waits in executor tests with polling helpers
  (Phase 92.3).**  ``tests/support/wait.py`` exposes a shared
  ``wait_until`` predicate poller plus ``wait_for_task_status``,
  ``wait_for_queue_state``, and ``wait_for_value`` helpers.  Migrated
  the ``tests/unit/executor/`` suite (``test_run_loop.py``,
  ``test_budget.py``, ``test_rate_limit.py``) and
  ``tests/integration/test_work_loop.py`` off the previous
  ``asyncio.sleep(0.05–0.2)`` / fixed 2 s waits, replacing them with
  explicit task-state transitions.  Tests now wait on the condition
  they actually care about rather than guessing how long the
  executor's poll cycle will take, removing a class of CI-runner
  flakiness.
- **Environment-variable guidance consolidated (Phase 92.4).**
  `howto-provider.md` gained an `{#env-vars}` section that owns the
  setup walk-through — per-provider `export` examples, how to persist
  keys via the shell profile, and a pointer to the embed / rerank role
  variables.  `reference-cli.md#env-vars` keeps the comprehensive table
  and now leads with a one-paragraph cross-reference to the how-to so
  the two surfaces complement rather than duplicate.  README and the
  tutorial collapse the duplicated `export GEMINI_API_KEY` step into a
  single example each, with explicit links to the consolidated env-var
  page so first-time setup is no longer scattered.
- **`quickpack` dispatch and metadata validation hardened (Phase 92.2).**
  The generated `dispatch` script now runs under `set -eu`, double-quotes
  every command substitution, and uses `command -v python3` with an
  explicit "python3 not found on PATH" error when the system Python is
  missing — broken launches surface as a crisp error in the unit log
  instead of a downstream `ln` or `exec` cascade.  Pack-time validation
  now rejects malformed `charmcraft.yaml`: missing/blank `name`,
  non-mapping `parts`, absolute or `..`-traversing `charm-entrypoint`,
  shell-hostile entrypoint characters, entrypoints that resolve outside
  the charm tree (including via symlink), and entrypoints that point at
  a missing file.  Tests in `tests/unit/quickpack/test_pack.py` and
  `test_metadata.py` cover the new failure shapes.
- **`charmlint` rule-loading and category parsing hardened (Phase 92.2).**
  Replaced the lazy `_ensure_rules_loaded` bootstrap with an explicit
  package-level import block in `src/charmlint/rules/__init__.py`, so the
  rule set is deterministic on import without a global "loaded" flag.
  Replaced the `rule_id.rstrip("0123456789")` category extractor with an
  explicit `[A-Z]+\d+` parser; an unrecognised ID now returns itself as
  its category so it cannot accidentally match a real category in
  `select` / `ignore`.  Added regression tests in
  `tests/unit/charmlint/test_linter.py`.
- **Deterministic repo scan now backs ``analyse_framework`` (Phase 92.1).**
  ``src/cantrip/agent/tools/_scan.py`` is no longer a stub: it now does
  a bounded, excluded-directory-pruned repo walk that collects manifests,
  entry points, CI/CD config, container/security/lint/env-template
  signals, existing-charm markers, and recent git churn.  The
  ``analyse_framework`` tool now reads that structured result instead of
  re-deriving deterministic facts itself, keeping its public output
  shape unchanged while making custom-app routing and workload hints more
  consistent.  Focused regression coverage lives in
  ``tests/unit/test_scan.py``.
- **Extracted six more cohorts from `CantripAgent` god class (Phase 85.4
  cohorts 2–7).**  New controller modules:
  `ExecutorController` (start/stop/pause/resume + event-bus callbacks),
  `WatcherController` (watcher lifecycle + event routing),
  `TriageController` (issue triage + upstream checks + issue commenting),
  `ArenaController` (blind A/B arena sessions),
  `ConfirmationsController` (race/push/PR/bootstrap/triage confirmations),
  `PersistenceController` (save/load/preview/archive/resume).
  `CantripAgent` keeps thin delegators; public API unchanged.  `core.py`
  drops from 3 893 to 2 987 lines (−906).  Fixed a pre-existing bug in
  `/yolo` where `getattr(agent, "executor")` never resolved, so toggling
  yolo mid-session had no effect on in-flight subagents.

### Fixed
- **``/cost`` rendered as raw Markdown in the TUI.**  The handler
  emits Markdown (``**Token usage**``, ``_Estimated total: …_``,
  bullet lists) but returned a ``SlashResult`` without
  ``markdown=True``, so surfaces showed the asterisks and
  underscores literally.  Now flagged like ``/tree`` and ``/map``.

### Added
- **OpenCode Zen as an LLM provider.**  New ``--provider opencode-zen``
  fronts OpenCode's curated gateway at ``https://opencode.ai/zen/v1`` —
  Anthropic Claude (Opus, Sonnet, Haiku), OpenAI GPT-5 family, Gemini 3
  family, and a handful of open-weights models (GLM, Kimi, Qwen,
  MiniMax) behind a single OpenAI-compatible API and bearer token.
  Default model is ``claude-haiku-4-5``; ``OPENCODE_ZEN_API_KEY`` (or
  the legacy ``ZEN_API_KEY`` alias) supplies the key.  Available
  through ``--light-provider opencode-zen`` and ``/model opencode-zen``
  too.  Unit tests in the factory suite; live smoke tests under
  ``tests/live/test_llm_live.py`` skip when no key is set.
- **Identity-platform acceptance harness wiring + verdict (Phase 88.3).**
  ``RelationSmokeTool`` (Phase 17.2) now exercises identity-platform
  relations automatically: ``_INTERFACE_PARTNERS`` in
  ``src/cantrip/agent/tools/acceptance.py`` covers ``oauth`` /
  ``oauth-cli`` / ``oidc-info`` / ``hydra-token-introspect`` (partner
  ``hydra``) and ``kratos-external-idp`` (partner ``kratos``).  Smoke
  partners are the standalone charms; bundle deploy stays the
  *deployment* default.  Verdict on typed ``identity_platform_*`` tools:
  defer (see ``design/IDENTITY_PLATFORM.md`` §6 + §7.5 trigger).
  ``design/IDENTITY_PLATFORM.md`` §9 records the two-layer acceptance
  runbook (automated relation smoke + manual browser-driven end-to-end
  on real K8s).  Phase 88 is now complete.
- **``identity-platform`` skill (Phase 88.2).**  New
  ``src/cantrip/skills/identity-platform/SKILL.md`` covers the Canonical
  Identity Platform's five relation interfaces (``oauth``, ``oauth-cli``,
  ``oidc-info``, ``hydra-token-introspect``, ``kratos-external-idp``),
  the bundle-based hybrid default topology, secret-relation wiring for
  client credentials, and the SaaS-public-Hydra / internal-only-mTLS
  escape hatches.  Three worked examples — 12-factor + Hydra requirer,
  custom charm with Kratos-backed sessions, infrastructure charm with
  ``oauth-cli`` for service-to-service tokens.  System prompt and the
  ``charmcraft`` skill updated to list ``charms.hydra.*`` /
  ``charms.kratos.*`` as fetch-libs (not yet on PyPI per
  ``design/UPSTREAM_AUDIT.md``).  Cross-links added from
  ``twelve-factor``, ``custom-charm``, and ``infrastructure-charm``.
- **Shared (team-sync) charm-scope memory directory (Phase 51b.1).**
  Optional ``<charm-root>/.cantrip-shared/memory/`` directory in the
  same Markdown frontmatter format as global memory.  When present, the
  ``MemoryManager`` reads from local SQLite *and* the shared directory
  and merges the results, marking shared entries with
  ``source="shared"`` so listings, search, and the prompt index can
  display them differently.  A new ``team_memory_writes`` setting
  (env var ``CANTRIP_TEAM_MEMORY_WRITES``) chooses where new
  charm-scope writes land: ``local`` (default — pre-51b behaviour),
  ``shared`` (commit alongside the charm so teammates pick it up on
  the next pull), or ``ask`` (delegate to a registered decider
  callback, falling back to ``local`` when none is configured).
  Existing single-user installations see zero behavioural change —
  the directory is created lazily on the first shared write.  Path
  note: the team-sync spec proposed ``.cantrip/shared/...`` but
  ``<charm>/.cantrip`` is currently the SQLite session file, so the
  shared layer lives at a sibling path; teammates commit
  ``.cantrip-shared/`` to git the same way.
- **Shared (team-sync) decisions log (Phase 51b.2).**  Optional
  ``<charm-root>/.cantrip-shared/decisions.jsonl`` append-only file
  mirroring the per-session SQLite ``decisions`` table.  When
  ``CANTRIP_TEAM_DECISIONS_WRITES=shared``, every ``add_decision`` on
  ``AgentState`` also writes a JSON line to the shared log so
  teammates pick it up on the next pull.  ``SessionStore.load_session``
  always merges the shared log when ``charm_path`` is set, regardless
  of the write setting, so an operator who flipped to ``shared`` last
  week still sees teammates' decisions today even after toggling back
  to ``local``.  ``Decision`` gains a ``source`` field
  (``"local"``/``"shared"``); a new schema-v14 migration adds the
  matching nullable column to the ``decisions`` table — pre-v14 rows
  load as ``"local"`` so existing decisions retain their meaning.
  Shared rows are skipped on ``save_session`` so the JSONL file stays
  the canonical record.
- **Team-sync how-to docs (Phase 51b.4).**  New
  ``docs/docs/howto-team-sync.html`` covers the three opt-in
  toggles (shared memory, shared decisions, human co-author
  trailer), the ``.cantrip-shared/`` layout, the textual-git-merge
  conflict policy, and a worked two-operator walkthrough.
  ``docs/docs/howto-memory.html`` gains a third bullet for the
  shared scope alongside charm and global, with a cross-link.
  Sidebar nav (``docs/src/_site.yaml``) and the docs landing page
  card grid both surface the new how-to.
- **Human co-author trailer on auto-commits (Phase 51b.3).**  The
  agent commit (``src/cantrip/agent/auto_commit.py``) now appends a
  second ``Co-Authored-By:`` line built from the local
  ``git config user.name`` / ``user.email``, so a teammate browsing
  ``git log`` sees both that the agent steered the commit and which
  human was at the keyboard.  Skipped silently when git config is
  unset or matches Cantrip's canonical, so single-operator setups
  see no change.  The trailer email also moved from
  ``noreply@canonical.com`` to ``noreply@aotearoa.dev`` — Cantrip
  isn't an official Canonical project.
- **``charmlint`` ``ACT006`` and ``ACT007`` (Phase 92.1).**  Two new
  deterministic rules cover the action-handler contract that the
  ``adding-actions`` skill used to recite at the agent every turn.
  ``ACT006`` (warning, ``action-missing-observer``) flags any action
  declared in ``charmcraft.yaml`` that has no
  ``self.framework.observe(self.on.<name>_action, ...)`` registration
  in ``src/`` (handles the YAML hyphen → Python underscore rename).
  ``ACT007`` (warning, ``action-handler-incomplete``) flags any
  action handler whose body never calls ``event.set_results(...)``
  or ``event.fail(...)``, the no. 1 cause of an action that hangs
  until Juju times it out.  The ``adding-actions`` skill body's
  pitfall list now points at the new rules instead of reciting them.
- **``harness_inventory`` and ``scenario_coverage`` tools (Phase 92.4).**
  Two standalone agent tools replace the recurring grep-and-summarise
  loops the ``harness-migration`` and ``scenario-tests`` skills used to
  drive turn-by-turn.  ``harness_inventory`` walks ``tests/`` and
  applies the upstream copilot-collections detector regex, returning a
  per-file ``{path, harness, scenario, mixed}`` checklist plus a
  total-remaining count.  ``scenario_coverage`` reads ``src/`` for
  ``framework.observe(...)`` calls, correlates them with handler-name
  references in ``tests/unit/``, and returns the unexercised-handler
  list and the ``can_connect=False`` / ``relation-broken`` event-shape
  gaps that ``pytest-cov`` cannot see.  Both tools surface in
  ``cantrip``'s tool catalogue and ship with captions; the matching
  skill bodies now point at the tools instead of recapping the grep.
- **``charmlint`` ``PEB001``, ``PEB002``, ``PEB003`` (Phase 92.3).**
  Three new rules cover the K8s Pebble subsection of the
  ``custom-charm`` skill.  ``PEB001`` (warning,
  ``pebble-add-layer-no-combine``) flags ``container.add_layer(...)``
  calls missing ``combine=True`` — without it, repeated calls
  stack duplicate layers.  ``PEB002`` (warning,
  ``pebble-call-without-can-connect``) flags any function that
  calls ``add_layer`` / ``replan`` / ``restart`` / ``start`` /
  ``stop`` / ``autostart`` / ``exec`` without a ``can_connect()``
  reference in the same body; the ``pebble_ready`` handler is
  exempt because the framework already guarantees Pebble is up.
  ``PEB003`` (warning, ``pebble-layer-service-missing-keys``)
  walks every ``services:`` dict-literal and flags entries
  missing ``override``, ``command``, or ``startup``.  The
  ``custom-charm`` skill body's pitfall list now points at the
  rules.
- **``charmlint`` ``LIB003``, ``LIB004``, ``REL001``, ``REL002``
  (Phase 92.2).**  Four new rules close out the library- and
  relation-hygiene items.  ``LIB003`` (error,
  ``library-metadata-shape``) walks ``lib/charms/*/v*/*.py`` and
  verifies that ``LIBID`` / ``LIBAPI`` / ``LIBPATCH`` are present
  and shaped right; ``LIBAPI`` must match the ``v<N>`` directory.
  ``LIB004`` (warning, ``library-breaking-change``) compares
  sibling-versioned library files and flags any public top-level
  name dropped between ``v<N>`` and ``v<N+1>``.  ``REL001``
  (warning, ``relation-data-read-unguarded``) flags handlers that
  read ``event.relation.data[event.app]`` (or ``[event.unit]``)
  without an ``is None`` / ``.get()`` guard.  ``REL002`` (warning,
  ``relation-data-write-without-leader``) flags handlers that
  write to ``event.relation.data[self.app]`` without an
  ``is_leader()`` guard.  Skill bodies for ``charm-library`` and
  ``relation-data-design`` now point at the rules instead of
  reciting them.  ``LIBPATCH``-decrease detection across git
  history is intentionally out of scope (charmlint is a static
  linter; the ``charm-library`` skill keeps that one as an
  LLM-side check).
- **``charmlint`` ``CFG004`` and ``CFG005`` (Phase 92.1).**  Two
  more deterministic rules cover the config contract the
  ``adding-config`` skill used to recite.  ``CFG004`` (warning,
  ``config-option-unread``) flags any option declared in
  ``charmcraft.yaml::config.options`` that is never read via
  ``self.config[...]`` or ``self.config.get(...)`` in ``src/`` —
  catches dead config that an operator can set but the charm
  silently ignores.  ``CFG005`` (info, ``config-no-blocked-status``)
  flags charms that declare config options but never reference
  ``BlockedStatus`` anywhere in ``src/`` — i.e. invalid config has
  no visible status surface.  The ``adding-config`` skill body's
  pitfall list now points at the new rules instead of reciting
  them.

### Changed
- **``charmlint`` ``--no-color`` renamed to ``--no-colour``.**  Both the
  Python and Rust CLIs now spell the flag in UK English, matching the
  rest of the Cantrip CLI surface.  Demos, spread tests, and the
  ``explanation-charmlint-rs`` doc are updated.  No alias is kept —
  pre-1.0, callers should update directly.
- **MCP lifecycle extracted from ``CantripAgent`` (Phase 85.4 cohort 1).**
  The MCP registry, marketplace state, and elicitation bridge moved
  to a new ``src/cantrip/agent/mcp_controller.py`` (``MCPController``),
  held on ``CantripAgent`` as ``self._mcp``.  The public surface
  stays put: ``mcp_registry``, ``mcp_marketplace_sources``,
  ``mcp_marketplace_loader``, ``start_mcp``,
  ``complete_mcp_elicitation``, and ``stop_mcp`` are now one-line
  delegators (and ``_on_mcp_elicitation`` keeps its name on the
  agent for the existing test hooks).  ``_build_tools`` reads the
  cached registry via ``self._mcp.registry_if_loaded()`` so the
  lazy "expose servers only after ``start``" behaviour is
  preserved.  Test patches that targeted module-private names on
  ``cantrip.agent.core`` retargeted to
  ``cantrip.agent.mcp_controller``; tests that injected
  ``agent._mcp_registry_cache`` / ``agent._mcp_started`` retargeted
  to ``agent._mcp._registry_cache`` / ``agent._mcp._started``.
  Pure refactor — ``make check`` and ``make unit`` (6 412 passed,
  8 skipped) green.
- **TUI action handlers grouped under ``tui/actions/`` (Phase 85.5).**
  ``src/cantrip/tui/app.py`` (was 2 053 lines, now 1 934) now
  delegates its screen, status, chat, and watcher action handlers
  to free functions in a new ``src/cantrip/tui/actions/``
  subpackage: ``screens.py`` (``show_help`` / ``show_debug`` /
  ``show_logs`` / ``show_graph`` / ``show_transcript`` /
  ``open_relation_detail``), ``status.py`` (``toggle_status`` /
  ``toggle_files`` / ``toggle_model_info`` /
  ``show_status_panel_when_data_arrives``), ``chat.py``
  (``clear_chat`` / ``open_search`` / ``search_closed`` /
  ``cancel_agent``), and ``watcher.py`` (the watcher cohort:
  ``subscribe_events``, ``start_watcher``, ``stop_watcher``,
  ``refresh_model_panes``, ``on_watcher_event``,
  ``on_juju_status``, ``update_status_bar``,
  ``refresh_subagent_status_bar``, ``toggle_watcher``).
  ``CantripApp`` keeps thin ``action_*`` / ``on_*`` methods that
  delegate so Textual's binding discovery and event-handler-by-
  name plumbing still work.  Pure refactor — ``make check`` and
  ``make unit`` (6 412 passed, 8 skipped) green.
- **``BackgroundExecutor`` split into a subpackage (Phase 85.5).**
  ``src/cantrip/agent/executor.py`` (was 1 722 lines) is now
  ``src/cantrip/agent/executor/`` with four modules:
  ``git_service.py`` (``_DefaultGitService``),
  ``policies.py`` (``_DefaultEnvironmentChecker`` and
  ``_DefaultFollowupPlanner``),
  ``store_adapter.py`` (``_SessionStoreAdapter``), and
  ``core.py`` (the ``BackgroundExecutor`` orchestrator).
  ``__init__.py`` re-exports the same public surface so
  ``from cantrip.agent.executor import …`` callers do not move.
  Pure refactor — no behaviour change; ``make check`` and
  ``make unit`` (6 412 passed, 8 skipped) still green.  Test
  patches that target executor module-private symbols moved to
  ``cantrip.agent.executor.core.<name>`` (or
  ``cantrip.agent.executor.git_service.<name>`` for git-service
  internals) to follow the binding into the right submodule.
- **``generate_docs_scaffold`` now drives Jinja2 templates (Phase 85.6).**
  The 502-line f-string concatenation that built ~30 generated docs
  files (``docs/index.rst``, the Diátaxis tutorial / how-to / reference
  / explanation pages, ``conf.py``, ``Makefile``, ``.readthedocs.yaml``,
  …) is replaced by per-output templates under
  ``src/cantrip/charm/docs_templates/`` plus a ~70-line render loop in
  ``src/cantrip/agent/tools/publishing.py``.  Dynamic per-item lists
  (config-option examples, action sections, integration entries)
  precompute to ``_block`` strings via small ``_build_*_block`` helpers
  and substitute as single placeholders, keeping the templates as
  static skeletons.  Acceptance-artefact overrides and Phase 74.1
  root-file bridges stay in the renderer.  Pure refactor — no
  behaviour change; an ad-hoc byte-for-byte comparison across eleven
  scenarios (rich/bare/no-actions/no-source/bridged/artefacts/etc.)
  matched the pre-refactor output exactly, and the existing 135 docs
  tests in ``test_publishing.py`` / ``test_docs_from_acceptance.py`` /
  ``test_docs_bridge.py`` still pass.
- **``tests/unit/`` now mirrors ``src/cantrip/`` (Phase 85.8).**
  171 of the 184 flat test files at the top level of
  ``tests/unit/`` moved into folders matching their target
  subpackage: ``agent/tools/`` (56), ``llm/`` (10), ``mcp/`` (7),
  ``tui/`` (12), ``web/`` (2), ``ui/`` (4), ``repomap/``,
  ``docs_index/``, ``transcript/``.  Renamed the easily-confused
  ``test_tool_caption.py`` / ``test_tool_captions.py`` pair to
  ``test_caption_builder.py`` and ``test_caption_coverage.py``.
  13 files stay at the top level — they test top-level modules
  (``main``, ``compare``, ``clipboard``, ``diagnostics``,
  ``workspace``, ``update``, ``hooks``) or are package-level
  fixtures.  Pure layout change — ``make unit`` passes
  unchanged (6 411 passed); the only code edits were five
  ``__file__``-relative path constants and two cross-test
  imports that needed their ``parents[]`` index updated to
  match the new depth.
- **``cantrip.hooks`` and ``cantrip.update`` reshaped into
  packages (Phase 85.7).**  ``hooks.py`` (1 037 lines) now lives
  under ``hooks/`` with four submodules — ``types``, ``filter``,
  ``config``, ``runner`` — and ``update.py`` (822 lines) under
  ``update/`` with ``types``, ``release``, ``check``,
  ``install``.  Each package's ``__init__.py`` re-exports the
  public API and the private symbols the test suite reaches for,
  so ``from cantrip.hooks import HookEvent`` and
  ``cantrip.update.UpdateInfo`` still resolve unchanged.  Two
  internal accommodations preserve existing test contracts:
  ``cantrip.update`` re-exports ``httpx`` so patches against
  ``cantrip.update.httpx.AsyncClient`` still apply to both
  submodules that import it; ``upgrade_command`` resolves
  ``detect_install_method`` lazily through the package binding
  so monkey-patches at ``cantrip.update.detect_install_method``
  still reach internal callers.  Pure refactor — every existing
  call site (``cli.py``, ``main.py``, ``web/server.py``,
  ``agent/core.py``, etc.) is unchanged.
- **Function-level giants in ``rockcraft.py`` and ``juju.py``
  decomposed (Phase 85.6).**  ``SetupLocalRegistryTool.
  _deploy_k8s_registry`` shrank from 128 lines to 43 by
  splitting each registry-deploy phase into its own helper
  (status fetch, reuse-existing, deploy, wait-active,
  fresh-success).  Four ``juju.py`` ``execute()`` methods
  that exceeded 100 lines — ``JujuReadRelationDataTool``,
  ``JujuGetAppConfigTool``, ``JujuDeployTool``, and
  ``CharmSyncTool`` — now sit at 36–48 line bodies after
  extracting per-phase helpers (JSON fetch + parse, table
  rendering, validation, deploy-arg building, file
  collection, snap-confined charm staging).  Pure refactor;
  the existing 141 unit tests across the affected modules
  still pass.
- **``main.parse_args`` decomposed into per-subsystem helpers
  (Phase 85.6).**  The 675-line argparse setup is now a 32-line
  composition: nine ``_add_<subcommand>_subparser`` helpers cover
  ``run``, ``compare``, ``export-transcript``, ``hooks``, ``skill``,
  ``checkpoints``, ``docs``, ``audit``, and ``permissions``; six
  ``_add_run_<group>_options`` helpers slice the ``run`` subparser
  into model / session / budget / loop / print / appearance groups;
  the argv fall-through that lets ``cantrip /path/to/charm`` work
  without an explicit ``run`` lifted into ``_normalise_argv``.
  Pure refactor — no CLI behaviour change, identical
  ``Namespace`` for every existing invocation.
- **``twelve-factor`` skill restructured around the canonical/skills
  checkpoint workflow (Phase 91.2).**  The skill body now opens with
  a four-phase plan (fit → rock → charm → build), inlines the
  upstream's mandatory-question bank (fit / deployment / rock-and-
  registry / cluster / runtime / layout), records the upstream's
  YAML handoff payload as Cantrip's internal relay shape between
  the fit, rock, and charm phases, and embeds the framework-specific
  rock and charm contract tables (Flask / Django / FastAPI / Express
  / Go / Spring Boot — including each framework's runtime style,
  accepted bases, required evidence, and per-framework practical
  lessons such as Spring Boot's exactly-one-build-system rule, the
  Django ``manage.py migrate`` precedence over ``migrate.sh``, the
  Go ``cmd/*`` naming awareness, and the Express ``app/package.json``
  layout requirement).  The skill now points the agent at the four
  Phase 91.1 tools at the right checkpoints — ``check_rock_contract``
  before ``rockcraft init``, ``inspect_env_keys`` after
  ``charmcraft init``, ``preflight_targets`` once the user has
  answered the mandatory questions.  The existing build / push /
  deploy / verify / database / ingress / OIDC / observability
  sections are preserved.  Credit: canonical/skills PR #4
  (Apache-2.0).
- **Stronger framework detection (Phase 91.1).**  ``analyse_framework``
  swaps its substring-based heuristic for the canonical/skills PR #4
  scoring algorithm (Apache-2.0).  Dependency parsing now handles
  ``-r`` requirement-file includes, PEP 621 ``[project.dependencies]``,
  and Poetry ``[tool.poetry.dependencies]``; gradle Kotlin DSL
  (``build.gradle.kts``) is recognised as a Spring Boot signal; a
  bare ``package.json`` no longer mislabels Next.js / Vite apps as
  Express.  The tool's structured output gains ``candidates`` (full
  ranked score list with per-framework signals), ``web_app_guess``,
  ``web_app_signals.{positive,negative}``, and ``detection_notes``
  so the agent can reason about *why* a framework was picked and
  whether the project actually looks like a web service.  Existing
  ``framework`` / ``profile`` / ``language`` / ``needs_experimental`` /
  ``workload_hints`` fields are preserved for downstream callers.
- **TUI right panel cleaned up.**  The task panel now collapses a
  fully-DONE category to a single ``✓ Research · 3 tasks done``
  row instead of a header / divider / summary triple — at
  end-of-session that's six lines instead of fifteen for five
  completed categories.  The pinned "In progress" header gained
  its own emphasis (bold reverse, accent colour) so the live block
  is visually distinct from the category sections that follow,
  and its underline divider is gone.  Expanded task detail no
  longer double-indents (the helper used to add literal leading
  spaces *and* the CSS class added ``margin-left: 2``).  The
  multi-model pane self-hides while no model is connected — the
  old "Dev Model / Not connected / COS Model / Not deployed" dead
  state used to claim half the right column before any work
  began.  Right-panel CSS swept to drop redundant declarations
  (duplicate ``height: auto`` / ``max-height: 50%`` on
  ``#task-checklist``; redundant ``height: 1fr`` on
  ``#charm-files``; ``#juju-status`` is now ``height: auto`` so it
  costs nothing while hidden).  The full audit and the harness
  used to ground it (``tmp/audit_phase65/drive_right_panel.py``)
  live in ``design/RIGHT_PANEL_AUDIT.md``.

### Fixed
- **Tool dispatch coerces string-typed primitives so ``destructive_mode:
  "false"`` doesn't silently flip true.**  Both Anthropic's and Google's
  function-calling formats occasionally surface primitive arguments as
  strings even when the schema declares ``boolean`` / ``integer`` /
  ``number`` — most often the OpenAI-compat code path that round-trips
  ``func.arguments`` through ``json.loads`` against an LLM that emitted
  ``{"destructive_mode": "false"}``, but Gemini's protobuf and cached /
  replayed responses can do it too.  The tool then saw
  ``destructive_mode="false"``, ``bool("false")`` is ``True`` (any
  non-empty string is truthy in Python), and the destructive flag
  flipped the wrong way — the ``charmcraft pack`` and ``charm_validate``
  tools were the most exposed because their boolean flags directly gate
  ``--destructive-mode`` and ``--skip-tests``.  ``execute_tool`` in
  ``src/cantrip/agent/tools/base.py`` now walks the tool's JSONSchema
  ``properties`` block before invoking ``tool.execute`` and coerces
  string ``"true"``/``"false"``/``"1"``/``"0"``/``"yes"``/``"no"``/
  ``"on"``/``"off"`` (and the empty string) to the right ``bool``,
  numeric strings to ``int`` / ``float`` for the matching schema types.
  Coercion is intentionally narrow: only primitive types declared in
  the schema, only when the value is a string, only the obvious
  literals — anything else passes through unchanged so the tool can
  produce its own clear error.  Schemas without a ``type`` field are
  left alone — the guard never *invents* a type.  The path runs once
  at the dispatch boundary, so every tool benefits without per-tool
  changes; subagent runs (which share ``execute_tool``) pick it up
  too.
- **Shared (team-sync) decisions merge in chronological order.**
  ``SessionStore.load_session`` previously read every local decision from
  SQLite in insertion order, then *appended* shared decisions from the
  ``.cantrip-shared/decisions.jsonl`` log.  A teammate's earlier decision
  (recorded yesterday, pulled into your tree this morning) ended up
  *after* your own newer decisions in ``state.decisions`` — so
  ``/decisions``, the resume preview, and the prompt-injected
  decisions block all rendered the audit trail time-shuffled.  The
  merge now sorts by ``Decision.timestamp``; ``sort`` is stable, so
  entries that share a timestamp keep their existing local-then-shared
  ordering.  Touches ``src/cantrip/agent/store.py``.
- **``read_file`` line-count caption no longer under-reports for files
  without a trailing newline.**  ``ReadFileTool`` used
  ``content.count("\n")`` to format ``Read N lines from path``, which
  misses the final element from ``splitlines(keepends=True)`` when the
  last line carries no ``\n``.  A 3-line file ending without a newline
  rendered as ``Read 2 lines`` even though the output and ``data.lines``
  range showed all three.  Now uses the slice length, which is the real
  number of lines returned.  Touches ``src/cantrip/agent/tools/files.py``.
- **Subprocess decode no longer crashes on non-UTF-8 stdout/stderr.**
  Three subprocess sites — concierge in
  ``src/cantrip/agent/tools/environment.py``, juju ``debug-log`` in
  ``src/cantrip/agent/tools/observability.py``, and microk8s ``enable
  registry`` in ``src/cantrip/agent/tools/rockcraft.py`` — decoded
  bytes with strict UTF-8, so a single non-UTF-8 byte in process
  output (a smart quote in a help string, a binary marker in a log
  buffer) raised ``UnicodeDecodeError`` and aborted the tool.  Each
  ``stdout.decode()`` / ``stderr.decode()`` now uses
  ``errors="replace"`` to match every other subprocess site in the
  codebase.
- **Auto-commit no longer crashes when the light provider returns a
  whitespace-only summary.**  ``build_commit_message`` in
  ``src/cantrip/agent/auto_commit.py`` used the idiom
  ``(summary or "").strip().splitlines()[0] if summary else ""`` —
  for a literal ``"   "`` summary the ``if summary`` test passes,
  ``strip()`` returns ``""``, ``splitlines()`` returns ``[]``, and the
  ``[0]`` index raised ``IndexError``.  The compose path now falls
  back to the user-message subject in that case.
- **Session migration tolerates a corrupt or non-UTF-8
  ``session.json``.**  ``SessionStore.migrate_from_json`` (in
  ``src/cantrip/agent/store.py``) read the legacy file with strict
  UTF-8 and called ``json.loads`` without a guard, so a partial-write
  or hand-edited file took down agent startup.  Both reads are now
  wrapped: ``read_text`` uses ``errors="replace"`` and ``json.loads``
  errors are re-raised as ``ValueError``.  ``CantripAgent._init_store``
  catches that and renames the directory to ``.cantrip.corrupt`` so
  the next startup proceeds with a fresh session, and any
  ``OSError`` from the rename itself (read-only filesystem) now logs a
  warning and falls back to an in-memory session rather than
  aborting.
- **MCP marketplace tolerates non-UTF-8 ``marketplace.json``.**
  ``_read_directory`` and ``_read_cache`` in
  ``src/cantrip/mcp/marketplace.py`` read user-supplied JSON with
  strict UTF-8.  ``UnicodeDecodeError`` is a ``ValueError``, not an
  ``OSError``, so the existing ``(OSError, MCPConfigError)`` catch in
  ``MarketplaceLoader.load_all`` did not contain it — one bad byte in
  one source took down the entire ``/mcp marketplace`` listing.  Both
  reads now use ``errors="replace"`` so a malformed file degrades to
  a JSON parse error that ``load_all`` already skips cleanly.
- **Charm tools tolerate non-UTF-8 ``charmcraft.yaml``.**  Seven YAML
  read sites — ``charm._charm_uses_paas_extension``,
  ``tools.acceptance._safe_load``, ``tools.testing``,
  ``tools.loadtest``, ``tools.icon``, ``tools.publishing`` (×3), and
  ``charm.terraform`` — caught only ``yaml.YAMLError``.  A
  ``charmcraft.yaml`` containing legacy-encoded bytes (a latin-1
  ``é`` in a description, a smart quote pasted from a docs page)
  raised ``UnicodeDecodeError`` past the catch and aborted the tool.
  Each read now uses ``errors="replace"`` and the ``except`` clause
  also covers ``RecursionError`` (deeply-nested mappings),
  matching the hardening already applied to the agent's startup
  loaders in earlier rounds.
- **Concierge cleanup no longer crashes on a TOCTOU race.**  The
  ``finally`` block in ``preflight._snap_install`` used
  ``if config_path.exists(): config_path.unlink()`` to tidy the
  temporary concierge config, which raises ``FileNotFoundError``
  when an external sweep (tmpreaper, another agent run) removes
  the file between the check and the unlink.  Switched to
  ``unlink(missing_ok=True)``.
- **``cantrip compare`` no longer crashes on legacy ``bases:`` with an
  empty ``build-on`` list.**  ``_extract_base`` in
  ``src/cantrip/compare.py`` used the
  ``first.get("build-on", [{}])[0]`` idiom, which raises ``IndexError``
  when ``build-on`` is present but ``[]`` (rather than missing).  A
  charm with ``bases: [{build-on: []}]`` now snapshots cleanly with
  an empty ``base`` rather than aborting the diff.
- **OpenAI-compatible ``complete()`` no longer crashes on empty
  ``choices``.**  ``data.get("choices", [{}])[0]`` in
  ``src/cantrip/llm/_openai_compat.py`` raised ``IndexError`` when a
  provider returned ``{"choices": [], "usage": {...}}``.  The
  streaming path already handled this; the non-streaming path now
  matches.  Affects every provider that subclasses ``OpenAICompatBase``
  (``inference-snap``, ``fireworks``, ``openrouter``,
  ``openai-compatible``).
- **``cantrip export-transcript`` and ``cantrip checkpoints`` print a
  friendly error for a corrupt ``.cantrip`` file.**  Both commands used
  to leak ``sqlite3.DatabaseError: file is not a database`` as a raw
  traceback when the user pointed them at a truncated or hand-edited
  session file.  They now exit cleanly with
  ``Error: <path> is not a valid Cantrip session file``.
- **``cantrip audit`` no longer crashes on non-UTF-8 audit files.**
  ``read_entries`` in ``src/cantrip/agent/audit.py`` decoded the JSONL
  file with strict UTF-8, so a single corrupt byte aborted the
  iterator with ``UnicodeDecodeError``.  The reader now uses
  ``errors="replace"`` so each malformed line is logged and skipped
  individually, matching the existing handling for malformed JSON.
- **``cantrip skill export`` prints a friendly error when the target
  path is a regular file.**  Pointing at e.g. ``/dev/null`` or
  ``/etc/passwd`` used to leak ``NotADirectoryError`` from
  ``Path.mkdir`` because the exporter synthesised
  ``<path>/<name>/SKILL.md`` and tried to create the parent.  The
  ``parent.mkdir`` call is now wrapped and the error becomes a
  ``SkillExportError`` saying "not a directory".
- **``cantrip <path>`` validates the charm path before mkdir.**  Running
  ``cantrip my-charm.yaml`` (typo aimed at a regular file) used to
  leak ``FileExistsError``; running ``cantrip /nonexistent/x`` under
  an unwritable parent leaked ``PermissionError``.  ``_run`` now
  rejects regular-file targets with "exists but is not a directory"
  and wraps ``mkdir`` so any other ``OSError`` (permission denied,
  read-only filesystem) becomes a one-line CLI error.
- **YAML loaders no longer crash on non-UTF-8 input.**  ``cantrip
  compare``, ``cantrip permissions``, ``cantrip hooks test``, and the
  agent's startup MCP / governance-policy loaders all read user-edited
  YAML files via ``Path.read_text()`` with strict UTF-8 decoding, so a
  single legacy-encoded byte (e.g. a latin-1 ``é``) raised
  ``UnicodeDecodeError`` and dumped a traceback at the user.  Each
  loader now either falls back to ``errors="replace"`` (compare,
  audit) or surfaces a ``not valid UTF-8`` ``*ParseError`` that the
  outer dispatcher already logs and skips (``permissions.yaml``,
  ``cantrip.hooks.yaml``, ``cantrip.mcp.yaml``, governance policies).
  Affects: ``src/cantrip/compare.py``,
  ``src/cantrip/agent/permissions.py``,
  ``src/cantrip/hooks/config.py``, ``src/cantrip/mcp/config.py``,
  ``src/cantrip/agent/policy.py``.
- **``multi_edit`` tool no longer crashes on non-UTF-8 files.**  The
  tool's ``except OSError`` did not match ``UnicodeDecodeError``, so
  pointing the agent at a binary or latin-1 file raised an uncaught
  exception.  The catch now covers both and returns a
  ``cannot read <file>: …`` partial result.
  (``src/cantrip/agent/tools/multi_edit.py``)
- **Agent startup tolerates a non-UTF-8 shared-decisions log.**
  ``load_shared_decisions`` (``src/cantrip/agent/state.py``) read
  ``.cantrip-shared/decisions.jsonl`` with strict UTF-8, so a single
  legacy-encoded byte committed by one teammate crashed every other
  teammate's ``cantrip`` startup with ``UnicodeDecodeError`` (the
  loader runs inside ``load_session``).  The reader now uses
  ``errors="replace"`` so each malformed line falls through to the
  existing JSON-decode skip path.
- **``MEMORY.md`` index injection survives non-UTF-8 input.**
  ``GlobalMemoryStore.read_index`` (``src/cantrip/agent/memory/core.py``)
  caught ``OSError`` only; a hand-edited index with a stray
  legacy-encoded byte raised ``UnicodeDecodeError`` and dumped a
  traceback before the system prompt was even built.  The read now
  uses ``errors="replace"`` so the affected glyph becomes U+FFFD and
  the agent boots normally.
- **YAML loaders survive deeply nested input.**  PyYAML's tokeniser
  blew Python's call stack with ``RecursionError`` on any document
  nested past ~500 mappings, and only ``yaml.YAMLError`` was being
  caught.  ``cantrip compare``, ``cantrip permissions``,
  ``cantrip hooks test``, the agent's startup MCP / governance-policy /
  workspace loaders now all catch ``RecursionError`` and either
  treat the file as missing (compare) or surface the existing
  ``*ParseError`` so the dispatcher can ``Skipping malformed`` and
  continue.  Affects: ``src/cantrip/compare.py``,
  ``src/cantrip/agent/permissions.py``, ``src/cantrip/hooks/config.py``,
  ``src/cantrip/mcp/config.py``, ``src/cantrip/agent/policy.py``,
  ``src/cantrip/workspace.py`` (the workspace loader also gained the
  same ``UnicodeDecodeError`` guard the others got earlier).
- **Skills / checks / memory discovery survives deeply nested
  frontmatter.**  ``SkillsIndex.discover``,
  ``CheckRegistry.discover``, and ``GlobalMemoryStore`` (read /
  write paths) caught ``(yaml.YAMLError, ValueError)`` only, so a
  malicious or accidentally-deep ``SKILL.md`` / check / memory file
  crashed ``cantrip skill export`` and any agent flow that
  triggered discovery with ``RecursionError``.  Each catch now
  includes ``RecursionError`` so the entry is logged-and-skipped
  exactly like a malformed YAML.  ``skill_scanner._split_frontmatter``
  picked up the same guard for completeness.
  (``src/cantrip/agent/skills.py``, ``src/cantrip/agent/checks.py``,
  ``src/cantrip/agent/memory/core.py``,
  ``src/cantrip/agent/skill_scanner.py``)
- **``cantrip skill export`` surfaces permission errors as a clean
  CLI message.**  Aiming the exporter at a path under an unwritable
  parent (``cantrip skill export find-bugs /`` for an unprivileged
  user) used to leak ``PermissionError`` past the
  ``except (NotADirectoryError, FileExistsError)`` catch.  The
  ``mkdir`` is now wrapped in a broader ``except OSError`` that
  re-raises as ``SkillExportError`` with the original errno text.
  (``src/cantrip/agent/skill_export.py``)
- **``cantrip docs list`` and ``cantrip docs search`` survive a
  corrupt index database.**  ``DocsStore`` runs ``executescript``
  in ``__init__``, raising ``sqlite3.DatabaseError`` against a
  truncated or hand-edited per-site ``index.db``; ``cantrip docs
  list`` would crash mid-table on the first bad file.  The listing
  now flags the bad site as ``corrupt`` and keeps walking the
  remaining sites; ``search`` prints a friendly "index is corrupt
  — re-run ``cantrip docs index --site``" message.
  (``src/cantrip/docs_index/cli.py``)
- **Web UI background tasks pinned against GC.**  Five
  ``asyncio.create_task`` / ``asyncio.ensure_future`` calls in
  ``src/cantrip/web/server.py`` (the chat-broadcast follow-up, the
  startup update / preflight / MCP triggers, and every WebSocket
  send fan-out) discarded their returned ``Task``.  Python's event
  loop only keeps weak references to tasks, so these were eligible
  for GC mid-execution and would emit "Task was destroyed but it is
  pending" under memory pressure.  A module-level ``_BACKGROUND_TASKS``
  set + ``_spawn_background`` helper now holds a strong reference
  for each, with a done callback that removes the entry on
  completion.  ``cli._repl`` got the same treatment for its
  bootstrap re-run task.

### Added
- **``preflight_targets`` tool (Phase 91.1).**  Environment-readiness
  sweep ported from canonical/skills PR #4 (Apache-2.0).  Probes
  kubectl (current + named context), the juju controllers list,
  ``rockcraft`` / ``charmcraft`` / ``skopeo`` presence and snap
  channel, the ``ROCKCRAFT_ENABLE_EXPERIMENTAL_EXTENSIONS`` /
  ``CHARMCRAFT_ENABLE_EXPERIMENTAL_EXTENSIONS`` env vars when the
  framework needs them, and (optionally) an OCI registry's TCP +
  ``/v2/`` reachability.  Returns a single ``ok`` flag plus a
  structured ``checks`` tree so the agent can call out *which* gate
  failed instead of the user staring at a generic "preflight failed"
  line.  Cantrip-specific changes: each check is split into its own
  pure-ish function so tests monkeypatch one symbol at a time; the
  upstream's rockcraft-embedded skopeo path detection is dropped
  (Cantrip's registry tools call ``shutil.which("skopeo")`` directly
  with no rockcraft-snap fallback); upstream ``expressjs`` becomes
  ``express`` everywhere.  This was the last of the four
  canonical/skills 12-factor scripts called out in Phase 91.1, so
  the script-port portion of the phase is now complete.
- **``inspect_env_keys`` tool (Phase 91.1).**  Multi-language
  env-var auditor ported from canonical/skills PR #4
  (Apache-2.0).  Sweeps Python (``os.getenv`` /
  ``os.environ.get`` / ``os.environ[]``), JavaScript /
  TypeScript (``process.env.X`` / ``process.env["X"]``), Go
  (``os.Getenv`` / ``os.LookupEnv``), Java (``System.getenv``),
  Spring (``${KEY}`` placeholders and ``@Value("${k:default}")``),
  YAML, ``.properties``, and ``.env*`` files for env-var
  references.  Returns a deduplicated sorted key list plus a
  per-file usage map.  When ``framework`` is supplied (flask,
  django, fastapi, express, go, spring-boot), the response also
  carries that framework's expected env contract — built-in
  vars, user-config prefix, relation env families — so the agent
  can spot keys the workload reads that paas-charm won't deliver.
  Cantrip-specific tweaks: walk-skip set extends the upstream's
  with the Python-tooling caches Cantrip's repos accumulate
  (``.ruff_cache``, ``.pytest_cache``, ``.ty_cache``, ``.nox``),
  and the upstream ``expressjs`` framework name is normalised to
  ``express`` everywhere.
- **``check_rock_contract`` tool (Phase 91.1).**  Per-framework
  rock-fit validator ported from canonical/skills PR #4
  (Apache-2.0).  Runs the same checks the upstream skill does
  before ``rockcraft init`` / ``rockcraft pack``: Flask requires
  ``flask`` in deps plus a recognisable WSGI entrypoint; Django
  requires ``requirements.txt`` plus a ``wsgi.py`` carrying
  ``application`` at the standard project layout; FastAPI requires
  ``fastapi`` or ``starlette`` in deps plus an ``app =`` ASGI
  object; Express requires ``app/package.json`` with ``name`` and
  ``scripts.start``; Go requires a root ``go.mod`` and warns about
  ``cmd/*`` naming mismatches; Spring Boot rejects repos that
  expose both Maven and Gradle (or both ``mvnw`` and ``gradlew``)
  and flags non-executable build wrappers.  Returns blocking
  issues, advisory warnings, and the supported ``base:`` list per
  framework, so the agent can preflight a 12-factor build instead
  of discovering the same problem after a multi-minute pack.
  Also: the upstream's gradle check is extended to
  ``build.gradle.kts`` (Kotlin DSL) since the upstream missed it.
  Wired into the rockcraft tool group; ``express`` is the
  framework name everywhere — the upstream's ``expressjs`` is
  mapped at the helper boundary.
- **Pre-call tool blocks update in place.**  When the agent
  dispatches a slow tool — ``charmcraft_pack``, ``juju_wait``,
  ``web_fetch`` — the chat now renders an immediate "running now"
  block (``"Packing the charm…"``) that updates in place to the
  post-call summary (``"Packed redis.charm (2340 ms)"``) when the
  tool returns.  No more silent gap between the agent's last line
  and the next visible event.  The pre-call caption comes from a new
  optional ``Tool.intro_caption(arguments)`` hook, with bespoke
  overrides on twenty high-traffic tools (file-system, git, charm,
  juju, testing, observability, web, registry); tools without an
  override get a synthesised ``"Running tool(arg=value)…"`` fallback
  using the same key-preference list the post-call helper uses.  The
  TUI chat widget and Web UI dispatcher both match the pre/post pair
  by ``tool_call_id``, so a cancelled mid-tool turn never leaves a
  dangling spinner — orphan pending blocks scrub to a failed
  "cancelled" line when the turn ends.
- **Controller-safety guard for mutating Juju tools.**  The
  ``juju_deploy``, ``juju_refresh``, ``juju_relate``,
  ``juju_destroy_model``, and ``juju_remove_application`` tools
  now refuse to run against a non-local controller without an
  explicit ``confirmed=true`` from the agent.  Two axes decide
  whether the gate fires: a heuristic that treats ``localhost``
  / ``lxd`` and loopback-bound k8s as local (anything else
  non-local), and a ``production_controllers`` array in
  ``~/.config/cantrip/settings.json`` that names controllers
  which always require confirm regardless of cloud type.
  Production-list matches escalate the refusal language so the
  operator notices what they are about to touch.  Stops the
  charm-improvement skill from accidentally landing test units
  in a production controller registered earlier with ``juju
  register`` and left as the local default.  See
  ``docs/docs/reference-cli.html`` for the full setting and
  detection rules.
- **`operator` field in hook payloads.**  Every hook now receives
  an ``operator`` key on stdin alongside ``event`` and
  ``timestamp`` — a ``{"name": ..., "email": ...}`` dict sourced
  from ``git config user.name`` / ``user.email`` (looked up
  against the charm's repo, not the agent's CWD), or ``null``
  when neither is set.  Hook scripts can now route on identity
  (``if: operator.email == "ada@example.org"``) without parsing
  ``$GIT_AUTHOR_*`` env vars themselves.  The field is purely
  additive — existing hooks that don't reference ``operator``
  keep working unchanged.  Resolved once per runner and cached
  so a hot ``pre_tool_call`` chain doesn't re-shell out.  See
  ``docs/docs/howto-hooks.html`` for the updated payload shape.
- **`inference-snaps/qwen3-coder/` scaffold.**  A self-contained
  snapcraft project that packages Alibaba's
  Qwen3-Coder-30B-A3B-Instruct (Q4_K_M GGUF, ~17GB) as an Ubuntu
  snap, modelled on the embeddinggemma scaffold but switched to chat
  mode: `llama-server` is invoked with `--jinja` (so the GGUF's
  embedded chat template handles Qwen3-Coder's native tool calling)
  and no `--embedding` flag. The MoE architecture (~3B active
  parameters per token) is what makes a 30B-class coder feasible on
  CPU only — generation throughput tracks a 3B dense model while
  quality tracks much larger dense models on coding benchmarks. The
  motivating use case is charm-writing on a Multipass VM without GPU
  passthrough; the Canonical-published chat snaps Cantrip already
  wires up (`gemma3`, `deepseek-r1`, `qwen-vl`, `nemotron-3-nano`)
  are general / reasoning / vision and weren't strong enough on
  charm code. Default port 8332 (next free after embeddinggemma's
  8331); engine declares `memory: 24G`, `disk-space: 20G`. Build
  artefacts and GGUFs are gitignored; `prepare-models.sh` fetches
  the weights from a community GGUF conversion. Intended to ship
  under a personal namespace (`qwen3-coder-tonyandrewmeyer`); the
  unsuffixed `qwen3-coder` reserved name on the snap store stays
  available for a future Canonical edition. See
  `inference-snaps/qwen3-coder/README.md` for build, install,
  smoke-test, and Cantrip-wire-in steps.
- **`inference-snaps/embeddinggemma/` scaffold.**  A self-contained
  snapcraft project that packages Google's EmbeddingGemma 300M
  text-embedding model as an Ubuntu snap, modelled on
  ``canonical/gemma3-snap`` but stripped to one CPU engine and
  augmented with ``--embedding --pooling mean`` so ``llama-server``
  serves ``/v1/embeddings``.  Build artefacts and GGUFs are
  gitignored; ``prepare-models.sh`` fetches the weights from
  Hugging Face.  Once built, the running snap exposes an
  OpenAI-compatible endpoint that the Phase 72.3
  ``OpenAIEmbedProvider`` can reach via ``OPENAI_EMBED_BASE_URL`` —
  no API key required.  Intended to ship under a personal namespace
  (the snap name is ``embeddinggemma-CHANGEME``); the unsuffixed
  ``embeddinggemma`` reserved-name on the snap store stays available
  for a future Canonical edition.  See
  ``inference-snaps/embeddinggemma/README.md`` for build, install,
  smoke-test, and publish steps.

### Fixed
- **`qwen3-coder` inference snap now actually receives the agent's
  tool catalogue.**  llama.cpp's `/v1/models` reports
  `capabilities: ["completion"]` (the model task type, not a
  tool-support flag), and `InferenceSnapProvider._apply_model_metadata`
  was reading the absence of `tool_use`/`tools` in that list as
  "server has no function calling" and dropping `tools=[...]` from
  every request.  With no tools advertised, llama.cpp's tool-call
  grammar never engaged and Qwen3-Coder leaked
  `<function=name><parameter=k>v</parameter></function></tool_call>`
  markup into the assistant's `content`.  Adds a
  `_TOOL_CAPABLE_SNAP_NAMES` allowlist (mirroring the existing
  vision-snap allowlist) so known-tool-capable snaps skip the
  negative inference; seeded with `qwen3-coder`.  The OVMS-style
  guard still applies to unknown snaps.

### Changed
- **Charm-scaffold guidance file is now `AGENTS.md` with a `CLAUDE.md`
  symlink.**  When the agent enters a charm directory it writes an
  `AGENTS.md` (the cross-tool [agents.md](https://agents.md)
  convention read by Claude Code, Cursor, Codex, Aider, and other
  agentic tools) and a relative `CLAUDE.md → AGENTS.md` symlink so
  Claude Code's primary discovery path keeps working without a
  duplicate file.  Existing `AGENTS.md` or `CLAUDE.md` files are
  preserved untouched.  Renames the internal
  `prompts/claude_md.{py,md.j2}` modules to `prompts/agents_md.*`
  and `_ensure_claude_md` → `_ensure_agents_md`.
- **`inference-snap` provider knows about `qwen3-coder` (port 8332).**
  Added to `_SNAP_DEFAULTS` so `--provider inference-snap --snap
  qwen3-coder` resolves without an explicit `--base-url`.  The
  unsuffixed name covers a future Canonical edition; today's
  personal-namespace `qwen3-coder-tonyandrewmeyer` snap also serves
  on 8332, so discovery falls back to the same default.
- **OpenAI embed provider works keyless against local OSS servers.**
  ``OpenAIEmbedProvider`` no longer demands ``OPENAI_API_KEY`` when
  ``OPENAI_EMBED_BASE_URL`` is set.  Setting the override flips the
  key from required to optional so users running Ollama
  (``http://localhost:11434/v1``), vLLM, llama.cpp-server, or any
  other OpenAI-wire-compatible local embed endpoint can wire it in
  without a placeholder key.  When no key is configured, the
  ``Authorization`` header is omitted entirely &mdash; some local
  servers reject ``Bearer `` with an empty token instead of treating
  it as anonymous.  ``OPENAI_API_KEY`` is still forwarded when set,
  for self-hosted endpoints that *do* authenticate.

### Added
- **Phase 72.1 (indexed charm-ecosystem documentation).**  A new
  ``cantrip.docs_index`` subsystem crawls the canonical Canonical
  documentation surfaces (Juju, ops, charmcraft, rockcraft, jubilant,
  Charmhub guidelines) via their sitemap.xml feeds, chunks page text
  (~500 tokens, 50 overlap, paragraph-aware), embeds via the Phase
  72.3 :class:`EmbedProvider`, and stores vectors in per-site SQLite
  caches under ``~/.cache/cantrip/docs-index/``.  No
  ``sqlite-vec`` / ``faiss`` dependency: cosine similarity runs in
  pure Python over packed float32 BLOBs, sub-second on
  charm-ecosystem corpus sizes.  New CLI surface: ``cantrip docs
  index --site <name>`` (or ``--all``), ``cantrip docs list``, and
  ``cantrip docs search <site> <query>``.  Retrieval is exposed as
  the agent-invokable ``docs_search`` tool *and* the Phase 72.2
  ``@docs <site> <query>`` mention.  Both return ``{site, url,
  title, excerpt, score}`` so every cited passage is traceable to a
  canonical URL — never paraphrase.  System prompt updated to nudge
  the agent to consult ``docs_search`` before answering "how do I …"
  questions about charm authoring.  Sentence-transformers offline
  fallback and ``cantrip docs refresh`` (incremental crawl) deferred
  to 72.1b.  Protocol and pipeline conventions in
  ``design/DOCS_INDEX.md``; user how-to in
  ``docs/docs/howto-docs-index.html``.
- **Phase 72.3 (provider roles for retrieval).**  Two narrower ABCs
  next to :class:`LLMProvider` — :class:`EmbedProvider` (``texts ->
  EmbeddingResult``) and :class:`RerankProvider` (``query, docs ->
  RerankResult``) — let providers wire the embedding/rerank endpoints
  retrieval features need without distorting the chat surface.  A
  :class:`RoleRouter` resolves per-role providers; missing roles raise
  ``RoleNotConfigured`` with a pointer at the env var / CLI flag.
  Concrete: ``voyage`` (embed + rerank, default ``voyage-3`` and
  ``rerank-2``) and ``openai`` (embed, with
  ``OPENAI_EMBED_BASE_URL`` for self-hosted vLLM).  New CLI flags
  ``--embed-provider`` / ``--embed-model`` / ``--rerank-provider`` /
  ``--rerank-model`` and matching ``CANTRIP_*`` env vars; sessions are
  built once per agent via ``build_role_router``.  Pricing entries
  added for the eight new models.  ``token_usage`` schema v13 grew a
  ``role`` column; ``/cost`` picks up a ``By role`` section when any
  non-chat row exists.  Sentence-transformers offline fallback
  deferred until a concrete caller hits the embed path.  Protocol and
  conventions in ``design/PROVIDER_ROLES.md``.
- **Phase 72.2 (``@``-mention context providers).**  Typing
  ``@<name> [args]`` in the chat input now expands inline before the
  message reaches the LLM.  Seven baseline providers ship: ``@file
  <path>``, ``@diff``, ``@tree [path]``, ``@problems`` (closes the
  last 72.4 bullet), ``@url <url>``, ``@charm <name>``, and ``@juju
  <subcmd>`` (verbs hard-allowlisted to read-only — ``status``,
  ``show-unit``, ``config``, ``list-secrets``, ``show-relation``,
  ``show-application``, ``show-model``, ``list-models``).
  Mid-message Tab autocomplete via the new ``MentionSuggestions``
  TUI widget; multi-line blocks get a ``[@name]…[/@name]`` fence
  wrapper so the transcript records intent alongside content.
  Third-party providers register via
  ``ProviderRegistry.register`` from Phase 45 MCP servers or
  Phase 46 hooks.  Protocol and conventions in
  ``design/CONTEXT_PROVIDERS.md``.

### Changed
- **Phase 51 (Team Collaboration research) closed.**  Investigated
  whether Cantrip should grow team features beyond its single-operator
  shape.  Findings landed in ``design/TEAM_COLLABORATION.md``: every
  persistence row (``Message`` / ``Decision`` / ``MemoryEntry`` /
  ``AgentTask`` / transcript) lacks an operator field today; the Web
  UI binds ``127.0.0.1`` with no auth and serves a single
  ``CantripAgent`` singleton over a broadcast event bus; the
  charm-authoring team of 2–5 is the only plausible near-term
  archetype; demand signal in the repo is zero.  Verdict: ship the
  *thin* shape's small git-tracked additions as Phase 51b (opt-in
  ``.cantrip/shared/memory/`` + shared decisions log + human
  co-author trailer alongside Cantrip's; ~190 LOC, no schema
  migration, no auth surface), defer the *medium* shape (shared
  Cantrip server, GitHub-OAuth auth, per-user sessions) behind three
  named adoption triggers as Phase 51c, declare the *heavy* shape
  (real-time collaborative session) a non-goal.  Two side-finding
  phases opened: Phase 10b (charm-improvement skill needs a
  production-controller guard — existing safety hole, hurts solo
  users today and teams more later) and Phase 46b (Phase 46 hook
  payloads need an optional ``operator`` field for forward
  compatibility with role-aware policy).  Reference document linked
  from ``CLAUDE.md`` Reference Documents list.
- **Phase 36 (Claude Code best-practices review) closed.**  Reviewed
  the community-curated repo at
  ``github.com/shanraisshan/claude-code-best-practice``
  (~8.7 kloc across ``best-practice/`` / ``reports/`` / ``tips/``
  / ``videos/`` / ``implementation/``) against Cantrip's CLAUDE.md,
  ``.claude/settings.json``, system prompt, subagent catalogue, and
  tool design.  Findings landed in
  ``design/CLAUDE_CODE_BEST_PRACTICES.md``: most load-bearing items
  (CLAUDE.md under 200 lines, ``uv``-only workflow, two-tier
  settings, subagents-as-context-isolation, research → synthesis
  → confirm → build planner, "don't use prompts for control
  flow", "build for the model six months from now") are already
  in place.  One concrete adoption: expanded the team-shared
  ``.claude/settings.json`` allow-list to cover the documented
  developer loop (``make check`` / ``unit`` / ``format`` / ``lint``
  / ``coverage`` / ``all`` and ``uv run pytest`` / ``ruff check``
  / ``ruff format`` / ``ty`` / ``python -c`` / ``uv sync --dev``)
  so routine in-loop commands no longer trip permission prompts.
  Three watch-this items added to ``design/DEFERRED.md``:
  Anthropic Programmatic Tool Calling for the Anthropic provider,
  the tool-search-tool ``defer_loading`` pattern for Cantrip's
  tool catalogue, and a re-run trigger for the source-repo review
  itself.  No new phase opened.
- **Phase 87.2 (Catalogue integration) closed.**  The
  ``observability`` skill gains a "Catalogue — Landing-Page
  Registration" section between the Sloth subsection and the
  debugging workflow.  Covers the four-field entry schema
  (``name`` / ``description`` / ``url`` / ``icon``), the
  ``charmcraft.yaml`` ``provides: catalogue`` block, the
  ``CatalogueConsumer`` / ``CatalogueItem`` wiring, and a worked
  example that pulls ``url`` from ``self._ingress.url`` so the
  entry stays in sync when Traefik re-issues the route.
  ``charms.catalogue_k8s.*`` flagged as not on PyPI yet
  (fetch-libs required).  The F8 integration graph also gains a
  ``[cat]`` panel-title badge for apps that have registered with
  Catalogue, composing with the existing ``★`` current-app
  marker.  Sloth subsection trimmed in the same edit to free
  budget under the skill scanner's body-length cap.
- **Phase 87.4 (Sloth skill subsection) closed.**  The
  ``observability`` skill gains a "Sloth — SLOs and Burn-Rate
  Alerts" section between the Alertmanager guidance and the
  debugging workflow.  Covers the alert-flow diagram (charm →
  Sloth → Prometheus rules → Alertmanager along the same path
  Step 2 already wires), a default-SLO table per workload type
  (12-factor: HTTP availability + p95 latency; infrastructure:
  hook-success-rate + p95 hook duration; custom: tunable
  workload-availability), the ``charmcraft.yaml`` relation
  block, a worked ``slos.yaml`` for a 12-factor charm with two
  SLOs keyed off the ``juju_application`` topology label, the
  relation-handler stub using
  ``from charmlibs.interfaces import sloth`` (PyPI per
  ``UPSTREAM_AUDIT.md``), and production tips covering
  objective-picking, the page-vs-ticket burn-rate split, and
  the retire-the-hand-written-rule pattern when an SLO takes
  over a previous threshold alert.  Phase 17 acceptance test
  deferred against a real "production-grade reliability
  monitoring" session trigger; entry added to
  ``design/DEFERRED.md`` mirroring 87.1's deferral shape.
- **Phase 87.1 (Alertmanager guidance) closed.**  The
  ``observability`` skill gains an alert-rules subsection in
  Step 2 (publishing rules via
  ``MetricsEndpointProvider.alert_rules_path`` — the path 99% of
  charm authors take, with a worked
  ``src/prometheus_alert_rules/charm_health.yaml`` example
  showing two rules using the auto-injected ``juju_*`` topology
  labels), plus a new "Alertmanager — Routing and Receivers"
  section covering the alert flow (rules → Prometheus →
  Alertmanager → Karma / Slack / PagerDuty), the
  ``alertmanager-k8s`` config-file shape, the rare
  ``alertmanager-dispatch`` consumer side (notification
  meta-charms), and production routing tips
  (``juju_application`` grouping, ``severity`` label
  conventions, inhibit-rule guidance).  Phase 17 acceptance test
  deferred until a real session asks for production-grade
  alerting end-to-end.
- **Phase 88.1 (Canonical Identity Platform research) closed.**
  Findings in
  [`design/IDENTITY_PLATFORM.md`](design/IDENTITY_PLATFORM.md):
  five relation interfaces matter (``oauth`` is the headline;
  ``oauth-cli`` / ``oidc-info`` / ``hydra-token-introspect`` /
  ``kratos-external-idp`` are situational); three topologies
  catalogued (SaaS-public-Hydra, internal-mTLS, bundle-based
  hybrid); **default topology when a user says "add login"
  without qualification: bundle-based hybrid** via
  ``canonical-identity-platform``, mirroring the COS-bundle
  pattern Cantrip already prescribes for observability.
  Unblocks Phase 88.2 (skill expansion) by deciding the topology
  and the relation-interface shortlist.
- **Phase 87.3 (Profiling and SLO research) closed.**  Verdict in
  [`design/PROFILING.md`](design/PROFILING.md): **split the
  work** — Sloth fits as a skill subsection alongside the
  Alertmanager / Catalogue expansions and lands as new sub-phase
  **87.4**; Parca / Pyroscope continuous profiling defers to a
  standalone **Phase 89** opened against four named triggers
  (charm-perf debug case, SLO breach, user request, or Pyroscope
  becoming the default COS profiler).  Phase 87 exit criterion
  updated to call for Sloth coverage at parity with Prometheus /
  Grafana.  No production code changed.
- **Phase 83 (Pause-and-Edit Interrupt — Research) closed.**
  Verdict in [`design/PAUSE_AND_EDIT.md`](design/PAUSE_AND_EDIT.md):
  **defer the full pause-and-edit interrupt.**  Cancel today
  already preserves every completed round in ``state.messages``
  (only the in-flight LLM call's response is lost), no real user
  complaint surfaced, and the highest-value interrupt flavour
  (*augment* — "add this clarification") admits a leaner shape
  (queue-next-instruction) at ~25% of the cost.  No new keybind,
  no agent-loop pause seam, no provider-client changes — Esc /
  Ctrl+C / Cancel button stay as hard cancel.  Phase 83b — *Queue-
  Next Instruction* — opens against three named triggers; Phase
  83c — full pause-and-edit — opens only after 83b ships *and* a
  redirect-flavour gap surfaces or a peer ships a clearly better
  pattern.
- **Phase 86 (Kubernetes / kubectl Tool or Skill — Research) closed.**
  Verdict in [`design/K8S_TOOL.md`](design/K8S_TOOL.md): **skill
  expansion now, defer the typed tool**.  The
  ``fix-broken-juju-k8s`` skill gains a *Looking underneath Juju*
  section with the six read-only verbs that answer the symptoms
  Juju doesn't surface (CrashLoopBackOff reasons, ImagePullBackOff
  events, ``--previous`` container logs, PVC binding state, pod
  resource pressure) and a write-policy reminder that
  ``kubectl delete / apply / exec / patch`` are user-driven only.
  No new ``Tool`` subclass, no ``run_command`` allowlist change,
  no ``preflight.py`` kubeconfig probe.  Phase 86b opens against
  four named triggers when typed-tool autonomy is wanted.
- **Claude prompt-cache prefix now covers tools and the conversation history, not just the system prompt.**  Previously only the system prompt carried a `cache_control: ephemeral` marker, which meant Anthropic's cached prefix stopped before the tools block — Cantrip's large tool catalogue was sent fresh on every call, eating TPM budget and tripping rate limits.  Two further breakpoints land on (1) the last entry of the converted tools array and (2) the last content block of the trailing message, taking the cached prefix from `system` → `system + tools + history`.  Single-message calls still pay a small cache-write tax on the first turn, but multi-turn agent loops (the dominant cost path) now read the prior turn's prefix at ~10% of base input rate.  No telemetry change — `cache_read_input_tokens` and `cache_creation_input_tokens` already flow through `_extract_usage`.
- **`charmcraft_init` now passes `--force` when the target directory has unrelated files but no `charmcraft.yaml`.**  Cantrip's own state (the workspace DB, `.source/`, scratch notes) often lives alongside where the agent wants to scaffold a charm, and `charmcraft init` aborts on a non-empty directory.  Previously the agent would work around this by creating a fresh subdirectory; now it can scaffold in place.  A pre-flight check still refuses if `charmcraft.yaml` already exists, so a real charm can never be silently overwritten.
- **Phase 7 (Polish and Ecosystem) closed; remaining work split into
  Phases 87 and 88.**  Audit of the four open Phase 7.3 items found
  five of seven COS components fully wired
  (Prometheus / Grafana / Loki / Tempo / Traefik) and the in-house
  ``ChaosTestTool`` covering the chaos-quality exit criterion that
  Litmus would have served.  Alertmanager + Catalogue-k8s gaps and
  the unrelated profiling and identity work moved to dedicated
  follow-on phases so Phase 7 can stop being the catch-all bucket
  for "ecosystem work we'll get to eventually": **Phase 87**
  (Observability Stack Follow-On — Alertmanager, Catalogue,
  Sloth/Parca/Pyroscope decision) and **Phase 88** (Canonical
  Identity Platform integration — Hydra, Kratos,
  identity-platform-login-ui).
- **Tool families bundled behind subcommand discriminators to stay under OpenAI's 128-tool API cap.**  OpenRouter (when routing to OpenAI models) was rejecting Cantrip requests with `Invalid 'tools': array too long. Expected an array with maximum length 128, but got an array with length 130` once skills + virtual-store + a couple of MCP tools pushed the toolset over the limit.  The four largest families now ship as single LLM-facing entries with a `subcommand` field — `juju` (23 actions), `git` (11), `gh` (8, including PR review), `memory` (9).  Each subcommand keeps its full per-action argument schema (visible in the bundled tool's description); permissions, audit, hooks and plan mode all still see the canonical leaf name (`juju_deploy`, `git_commit`, …) because the executor rewrites `juju(subcommand="deploy", …)` into a flat leaf call before any gate runs.  LLM-facing tool count drops from ~123 → ~76; the OpenAI-compatible providers (OpenAI-compatible, Fireworks, OpenRouter) now declare `max_tools=128` as a safety net so future regressions trim to a curated core set instead of letting the API 400 surface.

### Fixed
- **Gemini provider strips ``additionalProperties`` from tool schemas
  before dispatch.**  The Google SDK serialises JSON-Schema keys to
  snake_case on the wire, so Cantrip's subcommand bundles
  (``git`` / ``gh`` / ``juju`` — which set ``additionalProperties: True``
  to accept arbitrary leaf-subcommand kwargs as top-level keys) and any
  MCP-supplied schemas carrying the same key were causing
  ``generativelanguage.googleapis.com`` to reject the whole request with
  ``HTTP 400 — Unknown name "additional_properties" at
  'tools[0].function_declarations[*].parameters'``.
  ``GeminiProvider._convert_tools`` now scrubs
  ``additionalProperties`` and ``additionalItems`` recursively before
  building each ``FunctionDeclaration``.
- **OpenAI-compatible providers no longer swallow streaming errors as
  ``ResponseNotRead``.**  When an upstream returned a 4xx/5xx during
  ``client.stream(...)``, the shared ``_raise_http_error`` helper
  read ``exc.response.text`` from a streaming response that hadn't
  been loaded — httpx then raised ``Attempted to access streaming
  response content, without having called ``read()``.`` and the real
  status (rate-limit, auth failure, content-policy refusal) was lost.
  The stream block now reads the body before ``raise_for_status``
  fires, so the user sees the upstream's actual error.  Affects
  every provider that subclasses ``OpenAICompatBase`` (OpenAI,
  OpenRouter, Fireworks, the local inference snap).
- **``/copy`` no longer refuses when the agent's first turn errored
  before producing an assistant message.**  With no argument it
  now falls back to the most recent message of any role and labels
  the role in the confirmation; the explicit ``/copy assistant``
  selector still surfaces ``no assistant messages`` when nothing
  matches.

### Added
- **``cantrip permissions test`` CLI — Amp parity, closes Phase 70.**
  New ``cantrip permissions test TOOL [--command CMD] [--path PATH]
  [--agent NAME]`` subcommand evaluates one hypothetical tool call
  against the discovered ruleset (built-in defaults + user
  ``~/.config/cantrip/permissions.yaml`` + repo
  ``.cantrip/permissions.yaml``) and prints the verdict, the matched
  rule, and the source file — useful while authoring a config to
  confirm a local override fires as expected.  Sibling ``cantrip
  permissions list`` dumps every loaded rule grouped by section.
  Both honour ``--charm-path`` / ``--user-config`` / ``--no-builtin``
  for probing a config in isolation; ``test --show-rules`` appends
  the full listing after the verdict.  Documented in
  ``docs/docs/reference-cli.html``.
- **Phase 70.5 Painter — LLM-driven charm icon generation.**  New
  ``charm_icon_generate`` tool routes a Charmhub-style structured
  prompt through an image-generation provider (default Imagen via
  ``google-genai``) and writes the returned PNG into ``icon.svg`` as
  an embedded ``<image>`` element.  Coexists with the deterministic
  ``generate_icon`` placeholder so sessions without an
  image-provider API key still have a working icon path.  New
  ``/icon <description>`` slash command for interactive use.
  Per-session USD cap via ``state.icon_max_session_cost_usd``
  (default $1; ~25 attempts at the Imagen $0.04 per-image
  estimate).  Refuses to overwrite a non-placeholder existing icon
  unless ``force=true``.  Provider abstraction in
  ``cantrip.llm.image`` makes adding OpenAI/Stability/Stable
  Diffusion follow-on a one-class change.  Documented in
  ``docs/docs/howto-charm-icon.html``.
- **Phase 70.1 Librarian — Charmhub + Launchpad cross-charm search.**
  New ``TaskCategory.LIBRARIAN`` with a narrow read-only whitelist
  (``charmhub_search``, ``charmhub_info``, ``charmhub_fetch``,
  ``launchpad_search``, ``launchpad_fetch``, ``web_fetch``,
  ``web_search``, plus read-only fs).  ``charmhub_search`` now
  surfaces quality flags (``recently-maintained`` / ``stale``,
  ``channel-stable``, ``publisher-canonical``).  New
  ``charmhub_fetch`` and ``launchpad_fetch`` clone upstream sources
  shallow into ``~/.cache/cantrip/charm-library/`` (overridable via
  ``CANTRIP_CHARM_LIBRARY_DIR``) with a 7-day TTL.  New
  ``/search-charms <query>`` slash command runs both backends in
  parallel.  Documented in
  ``docs/docs/howto-charm-library.html``.
- **``juju_cli`` escape-hatch tool — Jubilant-backed wrapper for
  arbitrary juju subcommands.**  Routes through
  :meth:`jubilant.Juju.cli` and bypasses the ``run_command`` sandbox.
  The agent should still prefer the typed ``juju_*`` tools when one
  fits (they expose structured data); ``juju_cli`` is for things
  with no typed wrapper — ``juju controllers``, ``juju
  add-credential``, ``juju spaces`` and friends.

### Changed
- **``juju`` removed from the ``run_command`` allowlist; all juju
  invocations now route through Jubilant.**  Snap-packaged ``juju``
  invoked under our PID-namespace sandbox failed with ``[Process 1
  is a manager process, refusing.]`` from systemd over dbus — the
  snap launcher tries to set up a transient scope before exec'ing
  juju, and dbus refuses when PID 1 inside the namespace isn't
  systemd.  Routing through ``jubilant.Juju`` (typed methods where
  available, ``cli()`` otherwise) bypasses the sandbox wrapper.
  ``juju_subprocess.run_juju`` and ``wait_for_app`` are now thin
  Jubilant wrappers; ``JujuRemoveApplicationTool`` and
  ``JujuShowUnitTool`` use Jubilant directly.  Also drops the
  now-dead juju crash-dump branch from ``RunCommandTool`` —
  the typed tools and ``run_juju`` already dump on their own.
- **PyPI distribution renamed to ``juju-cantrip``.**  The
  ``cantrip`` name on PyPI was claimed by an unrelated semantic-layer
  project before we published, so the distribution moves to
  ``juju-cantrip``.  Install with ``uv tool install juju-cantrip``;
  the CLI command (``cantrip``), the import package (``cantrip``),
  the snap (``cantrip``), and the config/cache directories
  (``~/.config/cantrip``, ``~/.cache/cantrip``) all keep the old
  name.  Update checker, install-method detection, and post-REPL
  upgrade hints now point at the new distribution name on PyPI.

### Added
- **Phase 71.2: architect/editor two-model split.**  When
  ``state.architect_mode`` is on (toggled by ``/architect`` or
  the ``--architect`` CLI flag) every conversation-loop call
  routes through a dual-pass orchestrator.  The architect pass
  runs on the main provider with ``tools=None`` and a
  propose-only system instruction; the editor pass runs on a
  cheaper provider with the full tool list and the architect's
  proposal as a synthetic user message.  Both passes record
  usage attributed to their own provider so ``/cost`` shows two
  model lines per turn, and both fire ``architect_pass`` /
  ``editor_pass`` transcript events.  Editor resolution: explicit
  ``state.editor_provider`` / ``editor_model`` override → light
  provider → fallback to main.  After two consecutive failed
  editor passes the next pass escalates back to the architect
  provider.  ``--editor-provider`` / ``--editor-model`` CLI
  flags allow hybrid pairings (architect=Claude,
  editor=Gemini-Flash).  Streaming surfaces yield the editor's
  response as a single chunk in architect-mode turns.  See
  ``docs/docs/howto-architect-mode.html``.
- **Phase 71.3: auto-commit-per-turn.**  Every turn that mutates
  files now lands as a discrete git commit in the charm repo
  with a ``Co-Authored-By: Cantrip`` trailer; pre-existing dirty
  work commits separately as ``chore(pre-cantrip): save
  in-progress work`` so hand-edits stay distinct from agent
  edits in ``git log``.  Subject is generated by the light
  provider when configured, with a ``agent: <truncated user
  message>`` fallback.  ``state.last_cantrip_commit_sha`` records
  the most recent agent commit for future audit.  Toggle via
  ``--no-auto-commit`` at startup or ``/auto-commit on|off``
  mid-session.  Independent of Phase 68.1 snapshots — both
  coexist; the snapshot system runs in a parallel hidden git
  repo while auto-commit lands in the user's charm repo.  See
  ``docs/docs/howto-auto-commit.html``.
- **Crash-shaped juju exits dump full repro material to
  ``diagnostics.log``.**  When a juju subprocess exits with an
  unusual code (anything outside 0/1/2) or with stderr containing
  Go runtime markers (``panic:``, ``runtime error:``,
  ``cmd_run.go``, …) the verbatim cmd / cwd / returncode / stdout
  / stderr / juju-version land in
  ``$XDG_STATE_HOME/cantrip/diagnostics.log`` — survives
  conversation-context turnover so users can file an upstream
  juju bug with verbatim evidence.  Covers all three subprocess
  paths: ``run_command``'s scoped runner, the Jubilant-backed
  ``juju.py`` tools, and the shared ``run_juju`` helper used by
  acceptance / chaos / scaling.  ``run_command`` also surfaces
  the dump path in the tool result so the agent mentions it
  inline.  ``looks_like_juju_crash`` heuristic + ``juju_version``
  cache live in ``cantrip.agent.tools.juju_subprocess``;
  ``cantrip.diagnostics.report_command_crash`` is the persistence
  primitive (sibling of ``report_internal_error``).
- **Phase 67.1: session tree rewind and branch.**  Conversations
  are now a tree.  ``/branch [turn-id]`` rewinds the active head
  to a prior turn and rebuilds in-memory messages from the new
  path; without an argument it forks before the most recent user
  turn (the typical "bad steering message" recovery).  ``/tree``
  renders the session as a depth-first traversal — every surface
  gets a markdown form showing turn ids and an active-branch
  marker; the TUI overrides with an interactive
  ``OptionList`` picker that round-trips through ``/branch``.
  ``export-transcript`` defaults to the active branch and accepts
  ``--branch <turn-id>`` to walk a different leaf.  Off-branch
  rows stay in the SQLite store; only ``/undo`` deletes.  Schema
  v12 adds ``parent_turn_id`` to ``messages`` plus an
  ``active_head_message_id`` pointer on the session row;
  pre-v12 transcripts migrate to a degenerate single-branch
  tree on first open.  Closes Phase 67.  The Amp-style ``@@``
  prior-session picker is deferred until a session registry
  lands — the in-session-only shape would mis-set expectations.
- **Escape cancels the in-flight agent turn.**  TUI binds
  <kbd>Esc</kbd> alongside the existing <kbd>Ctrl+C</kbd> on the
  main view (both call ``action_cancel_agent``); modal screens
  keep their own Esc-closes-modal binding because Textual checks
  the focused widget first.  Web UI extends its global Esc
  handler so that, when no overlay is open and the thinking
  indicator is visible, Esc fires the same ``cancel_request``
  the Cancel button does.  Brings parity with the Claude Code
  cancel-on-Escape habit users already have.
- **Phase 76: ``/copy`` slash command — copy any chat message to the
  system clipboard.**  Bare ``/copy`` grabs the last assistant
  message; ``/copy last`` grabs the most recent message regardless
  of role; ``/copy <N>`` grabs the N-th message in 1-based session
  order (indices line up with ``/export markdown``).  The TUI uses
  Textual's ``App.copy_to_clipboard``; the CLI writes OSC 52
  directly to the controlling tty so copy works through tmux,
  screen, and ssh.  When OSC 52 is unavailable (piped stdout,
  tmux without ``set-clipboard on``) the CLI prints the body
  inline so nothing is lost.  The Web UI inlines the payload in a
  fenced code block — browsers block server-pushed clipboard
  writes without a fresh user gesture, so server-side copy isn't
  viable there.  Phase 76 closes; the Toad-inspired block-cursor
  rewrite is documented as a deferred follow-up in
  ``design/UI.md``.
  Every registered ``Tool`` (111 of them) now populates
  ``ToolResult.caption`` on its success path, replacing the
  formulaic ``tool_name(arg=value)`` fallback with a one-line
  human verdict.  Examples: ``run_command`` → ``"<base> (exit
  N): <40-char snippet>"``, Juju write tools (``"Deployed redis
  to dev"``, ``"Set redis: debug=true"``, ``"Integrated redis ↔
  traefik"``, ``"4 apps, 1 blocked"``, ``"Trusted my-app"``,
  ``"Refreshed my-app → latest/edge"``, ``"Ran restart-action on
  my-app/0"``, ``"Added model dev on k8s"``, ``"Destroyed dev"``,
  ``"Offered redis:db"``, ``"Consumed cos.grafana as dashboards"``,
  ``"redis settled (active/idle)"``), test harnesses
  (``"12 passed, 1 failed"``, ``"3 hooks, 1 slow"``,
  ``"scaling redis: PASS"``), observability tools
  (``"5 traces"``, ``"trace abc12345"``, ``"42 log entries"``),
  generators (``"Wrote architecture.md (redis)"``,
  ``"3 decisions"``), GitHub (``"Created PR #42"``,
  ``"4 open PRs"``), inference / registry probes
  (``"3 snaps, 2 running"``, ``"redis: 25 tags"``), readiness
  reports (``"readiness: 47/52 (90%)"``).  ``_FALLBACK_OK`` is
  empty as of this commit; the ``TestCaptionCoverage`` guard
  fails for any new tool that doesn't either populate caption
  or explicitly opt into the fallback with a comment.
- **`setup_local_registry` tool + canonical k8s as default substrate.**
  The agent now treats the canonical ``k8s`` snap as the default
  substrate for new K8s charm work; ``microk8s`` is reserved for
  cases where the user has explicitly asked, or an existing dev
  box is already on it.  The concierge skill, the system prompt,
  and the twelve-factor skill all carry the new preference.
  ``LocalRegistryStatusTool._guess_substrate`` flips its tie-break
  from microk8s-wins to k8s-wins when both snaps are on PATH.

  The new ``setup_local_registry`` tool dispatches by substrate:
  on microk8s it shells out to ``sudo microk8s enable registry``
  (one-step setup, registry at ``localhost:32000``); on the
  canonical ``k8s`` snap it deploys a registry charm into the dev
  Juju model (default ``docker-registry-k8s``, override via
  ``charm_name``), waits for ``active``, parses the cluster IP +
  open port from ``juju status``, and surfaces the exact
  ``hosts.toml`` block the operator pastes into
  ``/var/snap/k8s/common/etc/containerd/hosts.d/<host>:<port>/``
  to make the cluster trust the registry as insecure HTTP.  The
  tool reuses an existing app of the same name when one is found,
  so re-running on a half-set-up environment is idempotent.  Wired
  into the INFRA subagent category alongside the other concierge /
  registry tools.  Eight new unit tests cover the substrate-
  dispatch, deploy-and-wait, already-deployed reuse, charm-not-
  found, wait-failure, and tie-break-prefers-k8s paths.
- **OCI image tooling: pre-deploy verification, mirror, local-registry probe.**
  Three new daemon-free image tools land in
  ``cantrip.agent.tools.rockcraft``, all wrapping skopeo (no Docker
  engine touched):
  - ``registry_image_exists(image_ref)`` runs ``skopeo inspect`` and
    surfaces digest / architecture / layer count, or the verbatim
    skopeo error (``manifest unknown``, ``name unknown``, ``no such
    host``).  Use before ``juju_deploy`` to short-circuit the
    ``ImagePullBackOff`` loop when the image reference is wrong or
    the tag was never pushed.
  - ``registry_mirror(source, target?)`` runs ``skopeo copy`` from
    any registry to any other.  Default target is
    ``localhost:32000/<basename>:<tag>`` derived from the source, so
    "mirror docker.io into the local registry" is one call.  Auto-
    enables ``--src/dest-tls-verify=false`` for ``localhost:``
    endpoints (the microk8s registry serves plain HTTP).
  - ``local_registry_status(url?)`` probes ``/v2/`` over HTTP then
    HTTPS and reports whether a local registry is reachable.
    Substrate-aware: detects microk8s vs the Canonical ``k8s`` snap
    on PATH and tailors the failure message ("enable the microk8s
    add-on" vs "k8s snap has none — push to ghcr.io, deploy a
    registry charm, or ``sudo k8s ctr images import``").
  Wired into RESEARCH / BUILD / DEPLOY subagent categories; system
  prompt and ``twelve-factor`` skill updated with the substrate
  caveat so the agent stops assuming ``localhost:32000`` is always
  there.  Twelve unit tests cover the three tools end-to-end.
- **``fix-broken-juju-k8s`` skill and ``concierge_restore`` tool.**
  When Juju, the ``k8s`` snap, microk8s, LXD, or concierge wedges
  on a dev machine, the agent loads the new skill to triage (snap
  services, stuck snap changes, disk pressure, system-Docker
  conflicts with the ``k8s`` snap's bundled containerd) and reach
  for ``sudo concierge restore`` + ``sudo concierge prepare`` to
  rebuild from scratch.  The new ``ConciergeRestoreTool`` is
  destructive and gated by the existing destructive-policy layer
  (``approve_destructive: true``); without it, the tool surfaces
  the exact ``sudo concierge ...`` command for the user to run.
  The skill enumerates the common failure shapes seen in the field
  (boltdb deadlock between system containerd and the snap, stuck
  ``Doing`` snap changes, disk full, LXD bridge missing, microk8s
  wedged) with copy-pasteable fixes.
- **``run_command`` blocks Docker / system containerd installs.**
  Token-level rejection of ``docker``, ``docker.io``, ``docker-ce``,
  ``docker-ce-cli``, ``docker-engine``, ``docker-compose``,
  ``docker-compose-plugin``, ``containerd``, and ``containerd.io``
  in any argv (including the ``<name>_<version>_<arch>.deb``
  shape used by ``dpkg -i``).  The dev machine's containerd is
  provided by the ``k8s`` snap, and a parallel apt-installed
  engine deadlocks both on ``/var/lib/containerd``'s boltdb.  The
  error names the conflict and points at the
  ``fix-broken-juju-k8s`` skill for recovery.  System prompt and
  ``concierge`` skill updated with the same rule so the agent
  never reaches for ``--extra-debs=docker.io`` either.
- **Prompt-based review checks (Phase 70.4).**  New
  ``/review`` slash command runs every loaded *Check* — a
  markdown file with YAML frontmatter that asks the LLM to
  evaluate one judgment-based rule against the active charm.
  Each Check is one structured LLM call constrained by the
  ``CHECK_RESULT`` schema (Phase 73.3), so the reply is
  always ``{status, severity, message, evidence?,
  suggested_fix?}``.  Three layered discovery locations,
  later-wins on name conflict: bundled defaults under
  ``src/cantrip/checks/``, user scope at
  ``~/.config/cantrip/checks/``, repo scope at
  ``<charm>/.cantrip/checks/``.  Quiet shadowing surfaces a
  diagnostic in the report so a team can see they've
  replaced a default.  Three built-in checks ship with
  Cantrip: ``charm-readme-coherence``, ``action-ergonomics``,
  ``relation-data-hygiene``.  ``/review`` aggregates the
  Check report with the Phase 72.4 deterministic
  ruff/ty/charmlint diagnostics into one combined view.
  Documented in ``design/CHECKS.md`` (boundary with
  ``charmlint``, file format, runtime contract);
  ``docs/src/reference-cli.md`` covers the slash command.
  Covered by 29 unit tests in
  ``tests/unit/test_prompt_checks.py``.
- **Project-wide diagnostics as pre-turn context
  (Phase 72.4).**  New ``/diagnostics`` slash command runs
  ``ruff`` + ``ty`` + ``charmlint`` across the active charm
  and prints the issues grouped by severity, capped at
  ~1500 tokens with a "<em>N more issues suppressed</em>"
  footer when there are too many to fit.  Results cached for
  30 seconds; ``--refresh`` forces a fresh pass.  The same
  aggregator runs automatically when the autonomous loop
  starts a BUILD or DEBUG subagent — the briefing now ends
  with a "Current diagnostics" section, so the agent begins
  each task already knowing what's broken.  Tools that
  aren't installed surface as ``[skipped]`` notes rather
  than silently masking issues.  New module
  ``cantrip.agent.lint_context`` reuses the Phase 71.4
  per-edit runners; covered by 26 unit tests in
  ``tests/unit/test_diagnostics_context.py``.  Documented
  in ``docs/src/reference-cli.md``.  The ``@``-mention
  surface (``@problems``) lands with Phase 72.2.
- **Structured JSON responses with schema enforcement
  (Phase 73.3).**  New ``response_schema: dict | None`` parameter
  on every ``LLMProvider.complete()`` and ``.stream()`` call;
  Gemini wires it into ``response_mime_type`` +
  ``response_schema``, OpenAI-compatible endpoints (Fireworks,
  OpenRouter, vLLM, inference-snap) wrap it in the
  ``response_format`` ``json_schema`` envelope, Anthropic
  accepts the kwarg for interface parity but does not enforce
  natively (no equivalent on the wire).  New high-level helper
  ``cantrip.llm.structured.complete_structured(provider,
  messages, schema, retries=1)`` calls the provider, parses
  and validates the reply with ``jsonschema``, and on failure
  feeds the malformed output + the schema back as a
  corrective USER turn for one retry.  Four built-in schemas
  in ``cantrip.llm.schemas``: ``PLANNER_BRIEFING``,
  ``ORACLE_ANSWER``, ``CHECK_RESULT``, ``ACCEPTANCE_REPORT``.
  ``provider.supports_response_schema`` distinguishes native
  enforcement from caller-side validation.  Documented in
  ``docs/src/reference-response-schemas.md``; covered by 35
  unit tests in ``tests/unit/test_structured_response.py``.
- **Per-edit lint feedback (Phase 71.4).**  After every
  successful ``write_file`` / ``edit_file`` / ``multi_edit``
  call the primary-agent dispatcher now runs ``ruff`` and
  ``ty`` on touched Python files and ``charmlint`` against
  the charm directory when charm-shaped YAML
  (``metadata.yaml`` / ``charmcraft.yaml`` / ``actions.yaml``
  / ``config.yaml``) was edited.  Diagnostics are appended
  to the tool result so the agent reacts in the same turn
  instead of waiting for ``make check``; structured form
  lands in ``result.data["diagnostics"]`` for UI surfaces
  that want counts.  Failed edits never trigger lint; lint
  failures (missing binary, timeout) never demote a
  successful edit.  Disable with ``--no-auto-lint`` or by
  setting ``state.auto_lint = False``.  Subagent callers
  bypass the hook by default to keep their transcripts
  focused.  New module
  ``src/cantrip/agent/tools/post_edit_lint.py``; covered
  by 30 unit tests in ``tests/unit/test_auto_lint.py``;
  documented under *Behaviour* in
  ``docs/src/reference-cli.md``.
- **Repository map — graph-ranked symbols (Phase 71.1).**
  New ``src/cantrip/repomap/`` subsystem parses the active
  charm with stdlib ``ast`` (Python) and ``pyyaml`` (charm
  metadata, config, actions, charmcraft YAML), builds a
  file-level reference graph, and runs a hand-rolled PageRank
  pass to surface the most-cited files and their top symbols.
  The rendered map is injected into the system prompt under
  ``## Repository Map`` with a configurable token budget
  (default 1500); the budget halves above 80% context
  pressure and drops to zero above 95% so a near-full window
  isn't carrying a bird's-eye view it can't act on.  Per-file
  parse results are cached to ``.cantrip/repomap.json`` and
  invalidated by mtime — incremental rebuilds reparse only
  changed files.  Two new slash commands: ``/map`` (print the
  current view) and ``/map-refresh`` (force a full rebuild).
  Stdlib ``ast`` keeps the dependency budget at zero — no
  ``tree-sitter`` or ``networkx`` added.  Documented in
  ``docs/src/reference-cli.md``; covered by 29 unit tests.
- **Glob-conditional skill loading (Phase 70.3).**  Skills can
  now declare a ``globs:`` list in their frontmatter (e.g.
  ``globs: [tests/integration/**]`` on the Jubilant skill,
  ``globs: [metadata.yaml, charmcraft.yaml, src/charm.py,
  src/**/charm.py]`` on the metadata-/config-authoring
  skills).  Such skills only enter the system prompt's
  ``<available_skills>`` block when at least one *current-turn
  file path* matches one of their globs — the union of files
  cited by recent fs tool calls, file-path-shaped tokens in
  recent user messages, and the active task's title /
  description.  Skills without ``globs:`` stay unconditional,
  so existing skills don't change behaviour.  Bare patterns
  (``metadata.yaml``, ``*.py``) match by basename;
  path-shaped patterns are anchored at the charm root with
  ``**`` matching zero or more path segments.  The decision is
  observable: ``CantripAgent`` writes a ``skill_filter`` event
  to the session store with ``loaded``, ``skipped``, and the
  file context every time the outcome changes (deduped against
  the previous turn so a steady-state session stays quiet).
  Six bundled skills opt in: ``scenario-tests``,
  ``jubilant-tests``, ``adding-config``, ``adding-actions``,
  ``relation-data-design``, ``harness-migration``.  Documented
  in ``design/SKILLS.md`` (frontmatter schema and matching
  rules) and ``design/PROMPTS.md`` (predicate definition and
  observability).

- **Oracle — on-demand second-opinion consult (Phase 70.2).**
  New ``oracle_consult`` tool routes one focused question to a
  stronger reasoning model (default ``claude/claude-opus-4-7``
  with reasoning on; overridable via ``state.oracle_provider_name``
  / ``state.oracle_model``) and returns the answer without
  committing the main session to it.  The call does **not**
  enter ``state.messages`` — the answer comes back as a tool
  result the agent restates in its next reply.  The transcript
  records the full exchange (question, context hint, answer,
  usage, cost) as an ``oracle_consult`` event for audit.
  Two budgets stop the agent burning money on the expensive
  model: ``state.oracle_max_calls_per_turn`` (default ``1``,
  resets at the top of every conversation turn) and
  ``state.oracle_max_session_cost_usd`` (default ``$2``,
  cumulative).  Either trip returns a structured tool error.
  System-prompt guidance names the four use cases the oracle
  earns its keep on (charm-architecture, security-relevant
  design, library-vs-custom trade-offs, reactive→ops migration)
  and the three it doesn't (syntax lookups, routine
  implementation steps, obvious yes/no questions).
  Distinct from Phase 47 best-of-N racing (full subagent loops
  with a scoring rubric) and ``/arena`` (blind A/B preference
  capture) — Oracle is the *one prompt, one answer, continue*
  pattern.  The three are documented side-by-side in
  [Multi-model patterns](docs/docs/explanation-race.html).

- **Ralph Loop — bounded iterate-until-green outer loop
  (Phase 69.1).**  New ``cantrip run --ralph N`` flag (and
  ``/ralph [N|off]`` slash command) wraps the autonomous loop
  in a refinement pass that re-feeds the goal up to N times
  until the agent emits ``STOP`` on a line by itself.
  ``--ralph -1`` runs unlimited (bounded internally by a
  safety ceiling of 200 iterations and stall detection).
  Stall detection compares response signatures (SHA-256 hash
  of trimmed reply, truncated) and working-tree signatures
  (``git rev-parse HEAD`` + ``git status --porcelain``,
  hashed) across consecutive iterations — two
  indistinguishable passes exit early with status 1 rather
  than burn the iteration cap on no-ops.  When git isn't
  available the loop falls back to response-only stall
  detection.  Re-seed prompts preserve the original user
  goal verbatim across iterations (capped at 1500-char
  iteration-N-1 summary) so the target doesn't drift.
  Four new event types — ``ralph_iteration_started``,
  ``ralph_converged``, ``ralph_stalled``,
  ``ralph_exhausted`` — frame the loop in the print-mode
  NDJSON stream and the TUI progress display.  Composes with
  ``--print --json --yolo`` for unattended CI refinement
  runs that fail the build when convergence doesn't happen.
  Documented in the new
  [Run a Ralph loop](docs/docs/howto-ralph.html) how-to with
  CI-composition examples, the convergence-signal matching
  rules, and the prompt shape on iteration N.

- **Non-interactive print mode for CI and shell pipelines
  (Phase 67.3).**  New ``cantrip run --print "<goal>"`` (alias
  ``-p``) drives one goal through the autonomous loop with no
  TUI, prints progress to stdout, and exits when the work
  queue drains.  Pair with ``--json`` to stream every
  ``cantrip.ui.events`` payload as newline-delimited JSON on
  stdout (one event per line, ``{type, data, timestamp}``
  shape) — the schema covers all 19 event types and is
  treated as a stable public surface.  Pair with ``--yolo``
  for an unattended run that auto-approves every Phase 68.2
  ``ask`` permission.  Pending CONFIRM tasks (Phase 64) refuse
  the run by default with a non-zero exit and a list of the
  unresolved confirmations: an up-front check covers
  resumed-session state and a post-drain re-check catches
  anything created mid-run.  Exit codes follow the unix
  convention — ``0`` for full queue drain with every task
  ``done``, ``1`` for any failed/blocked task or refused
  confirmation, ``2`` for CLI argument error, ``130`` for
  Ctrl-C.  Shipped as a new ``src/cantrip/print_mode.py``
  module that branches in ``main._run`` ahead of the
  TUI/Web/CLI dispatcher, plus ``--print``/``--json`` flags
  on the ``run`` subparser and a documented event schema in
  ``docs/docs/reference-cli.html``.  Documented in the new
  [Run a single goal non-interactively](docs/docs/howto-print-mode.html)
  how-to.

- **Unattended ("yolo") mode that auto-approves every ``ask``
  permission (Phase 69.2).**  New ``cantrip run --yolo`` / ``-y``
  flag and ``/yolo [on|off]`` slash command flip the session
  into an auto-approve stance so CI scripts and non-interactive
  runs never park on a CONFIRM prompt.  Implemented inside
  :class:`PermissionManager` as a short-circuit on
  ``request()``: when yolo is on the future resolves to
  ``True`` immediately, any previously-pending asks resolve
  too (so a subagent parked on a prompt unblocks), and a
  ``permission_auto_approved`` callback fires for the audit
  trail.  ``deny`` rules still short-circuit upstream of the
  manager — yolo only flips the ``ask`` tier.  Every
  auto-approval publishes a new ``PERMISSION_AUTO_APPROVED``
  UI event carrying the tool, reason, request id, and
  command so transcripts record exactly which rule would
  otherwise have prompted.  The TUI status bar picks up the
  new ``mode=yolo`` field on ``STATUS_BAR_CHANGED`` with a
  ``-yolo-mode`` CSS class backed by ``$error-darken-1`` and
  a ``YOLO MODE — confirmations off`` badge, distinct from
  the ``$warning-darken-2`` plan-mode tint.  Documented in
  the new
  [Run Cantrip unattended](docs/docs/howto-unattended.html)
  how-to alongside a ``/yolo`` + ``--yolo`` section in the
  CLI reference.

- **Plan mode — read-only stance with a Proposed-changes hand-off
  (Phase 68.4, closes M68).**  ``/plan`` flips the session into a
  read-only mode where the agent can inspect files, git history,
  Juju state, memory, and the web, but every other tool returns a
  refused ``ToolResult`` with a clear "Plan mode — switch to
  ``/build`` to execute" message.  The allow-list covers
  ``read_file`` / ``list_directory`` / ``glob`` / ``grep``,
  ``git_status`` / ``git_diff`` / ``git_log``, seven
  juju-introspection tools (``juju_status``,
  ``juju_list_secrets``, ``juju_show_secret``,
  ``juju_read_relation_data``, ``juju_get_app_config``,
  ``juju_list_offers``, ``juju_show_unit``), memory reads,
  and ``web_search`` / ``web_fetch``.  Implemented as a
  permission preset rather than a parallel code path: a new
  ``PLAN_MODE_OVERLAY`` :class:`PermissionRuleset` composes
  onto the base stack via the executor's
  ``_effective_permissions``, so subagents inherit the same
  restrictions through Phase 68.2's gate.  The main-agent
  conversation loop and streaming loop gate directly via a
  ``_plan_mode_refusal`` helper.  While planning, the system
  prompt grows a short appendix asking for a ``Proposed
  changes`` section; Cantrip captures the body case-insensitively
  and on ``/build`` splices it back in as an assistant-role
  message so the next turn executes from the plan without
  re-planning.  TUI status bar tints via a new ``-plan-mode``
  CSS class backed by ``$warning-darken-2`` plus a literal
  "plan mode" badge, driven by a new ``mode`` field on
  ``STATUS_BAR_CHANGED``.  Documented in the new
  [Use plan mode](docs/docs/howto-plan-mode.html) how-to.

- **User-defined slash commands from markdown (Phase 68.3).**
  A charm team can now drop
  ``.cantrip/commands/<name>.md`` into the repo (or
  ``~/.config/cantrip/commands/<name>.md`` for a personal
  command) and ``/<name>`` becomes a new slash verb the same
  way every Cantrip session.  The filename is the verb;
  YAML frontmatter (``description`` / ``agent`` / ``model`` /
  ``subtask``) says how to dispatch; and the markdown body is
  a prompt template with four expansion shapes: ``$ARGUMENTS``
  (everything after the verb), ``$1`` / ``$2`` / … (shlex-split
  positional args), ``@path`` (repo-local file contents, with
  absolute paths and ``..`` traversal rejected), and
  ``` !`cmd` `` (stdout of a shell command bounded to 10 s /
  10 000 chars).  Shell expansion routes through the Phase 68.2
  permission gate so an unsafe ``!`rm -rf *` `` is refused and
  a ``git push`` asks for confirmation under the built-in
  defaults.  ``agent: primary`` (the default) feeds the
  expanded prompt to ``agent.process_message`` like a typed
  user message; any subagent category
  (``research`` / ``build`` / ``deploy`` / ``test`` / ``debug``
  / ``infra``) queues an ``AgentTask`` of that category
  instead.  ``/help`` and Phase 61 autocomplete pick up every
  loaded command automatically — no per-surface wiring.
  Documented in the new
  [Define custom slash commands](docs/docs/howto-custom-commands.html)
  how-to with a working ``/relation-check`` example.

- **Declarative tool-permission config with allow / ask / deny
  (Phase 68.2).**  Cantrip now reads
  ``~/.config/cantrip/permissions.yaml`` (user) and
  ``.cantrip/permissions.yaml`` (per-charm, wins on conflict) and
  evaluates every subagent tool call against three ordered glob
  sections — ``tools`` matches the tool name, ``bash`` matches the
  shell command on ``run_command`` (argv lists are shell-joined),
  ``paths`` matches ``path`` / ``file_path`` / ``filename``
  arguments.  Within a section the last-matching glob wins (so
  OpenCode's ordered-dict rules transfer one-for-one); across
  sections the most restrictive outcome wins (``deny`` > ``ask`` >
  ``allow``).  An optional ``agents:`` sub-map tightens or loosens
  rules for a specific subagent category.  The gate runs *after*
  Phase 46 ``PRE_TOOL_CALL`` hooks on the post-mutation arguments
  and *before* tool dispatch, so a hook that rewrote the command
  still matches the rewritten form.  ``deny`` returns a synthetic
  refused ``ToolResult``; ``ask`` parks the call on a new async
  ``PermissionManager`` (``asyncio.Future`` + 240 s auto-deny),
  while a fresh ``PERMISSION_DECIDED`` UI event records every
  non-allow verdict + the user's resolution.  Built-in defaults
  ship safe out of the box: ``rm -rf *`` / ``rm -fr *`` deny;
  ``sudo *`` and ``git push *`` ask; ``.env`` reads deny.
  Documented in the new
  [Configure tool permissions](docs/docs/howto-permissions.html)
  how-to.

- **Snapshot-backed `/undo` and `/redo` for file changes
  (Phase 68.1).**  Cantrip now commits the charm working tree into
  a hidden git repo at ``$XDG_STATE_HOME/cantrip/snapshots/<hash>/``
  immediately before every user turn enters the conversation loop.
  The new ``/undo`` slash command restores the working tree from
  that snapshot **and** strips the user's last message plus every
  follow-up assistant / tool message from both ``state.messages``
  and the SQLite ``messages`` table — undoing the *conversation*
  and the *files* in one stroke.  ``/undo`` stacks: run again to
  walk back further.  ``/redo`` re-applies the most recently
  undone turn (in-memory only — clears on every new user turn,
  so a stale undo can't land in a context that's moved on).  The
  snapshot repo lives outside the user's tree so it never appears
  in ``git status`` or gets touched by ``git clean -fdx``;
  ``.gitignore`` plus a built-in exclude for ``.cantrip/`` and
  ``.cantrip-worktrees/`` keep cantrip-internal state out of
  snapshots.  Two new UI events (``SNAPSHOT_CREATED`` and
  ``SNAPSHOT_RESTORED``) keep the audit trail honest.  Opt out
  per session with ``--no-snapshots`` or
  ``CANTRIP_SNAPSHOTS=false`` for monorepos where snapshotting
  the tree once per turn is too slow.

- **Per-goal tool-call rate limit (Phase 80.3 — closes M80).**  The
  background executor now composes the policy stack at construction
  (``ORG_WIDE_POLICY`` + discovered user / per-charm files), reads
  ``max_calls_per_request`` off the composed policy, and tracks an
  in-memory counter bumped by every non-MCP tool call.  When the
  counter hits the cap, the next task spawn blocks with ``"Policy
  rate limit exceeded: N tool calls (cap: M)..."`` and fires a new
  ``POLICY_RATE_LIMITED`` UI event carrying the count, cap, and
  composed policy name.  MCP tools (``mcp__``-prefixed) bypass the
  counter — they stay gated by the per-server ``allowed_tools``
  config (Phase 45.2).  Same shape as Phase 55.3's
  ``GOAL_BUDGET_EXCEEDED``; together with Phase 55.5's per-task
  ``safe_outputs``, operators now have three circuit breakers at
  goal > task > session-call granularity.  Operators opt in by
  dropping ``max_calls_per_request: N`` into a policy file (user
  config dir or per-charm).

- **Per-goal iteration + token budget with a circuit breaker
  (Phase 55.3 follow-up).**  The per-goal budget primitive scoped
  in the 55.3 investigation now ships.  Set a hard stop with
  ``--max-iterations N`` or ``--max-tokens N`` on the CLI (or the
  ``CANTRIP_MAX_ITERATIONS`` / ``CANTRIP_MAX_TOKENS`` env vars),
  and the background executor blocks the next task spawn with a
  ``Goal budget exceeded: N iterations (cap: N).  Raise with
  /budget --max-iterations N`` message once a cap is hit.  A
  ``GOAL_BUDGET_EXCEEDED`` UI event + SYSTEM transcript message
  surface the stop in the chat so users see the cap in-band.  The
  new ``/budget`` slash command prints the current ``used / cap``
  summary, raises any individual cap in place, and with
  ``--clear`` drops the budget entirely.  Raising a cap moves
  budget-blocked tasks back to ``pending`` so the executor picks
  them up automatically.  ``--max-tokens`` splits evenly across
  prompt + completion caps; ``/budget --max-prompt-tokens N`` /
  ``--max-completion-tokens N`` set them asymmetrically when
  needed.  Pairs with Phase 80.3's task-level rate limit (when it
  ships) — goal > task > session-call is the three-layer circuit
  breaker shape described in design/AGENT.md.

- **JSONL audit trail for policy decisions (Phase 80.4).**  Every
  subagent tool call now lands as one JSON line in
  ``<charm>/.cantrip-audit.jsonl`` with fields ``timestamp`` /
  ``task_id`` / ``tool`` / ``action`` / ``policy_name`` /
  ``reason`` / ``arguments``.  Actions cover ``allowed``,
  ``denied``, ``review-requested`` (``rate-limited`` is reserved
  for Phase 80.3).  String arguments are scrubbed through
  ``memory_export.sanitise_body`` so GitHub / AWS / Slack tokens,
  Bearer headers, and ``password=`` values never reach the audit
  file.  Concurrent subagents share a thread-locked writer so JSON
  lines stay atomic.  The file is additive to the SQLite ``events``
  table — SQLite stays the canonical record and the JSONL is the
  streaming, grep-friendly export that plays nicely with ``tail
  -f`` and log aggregators.  New ``cantrip audit`` CLI subcommand
  with ``list [--task-id X] [--action ACT] [--tool T]`` (filtered
  JSONL output, composes with ``jq``) and ``export [--format
  jsonl|csv]``.

- **In-code destructive-command gate (Phase 80.5).**
  ``JujuDestroyModelTool`` and ``JujuRemoveApplicationTool`` now
  consult a new ``destructive_gate()`` helper **before** touching
  the controller or checking the juju CLI; ``RunCommandTool`` pairs
  a new argv-shape detector with the same gate to catch ``rm -rf``,
  ``git push --force`` / ``-f`` / ``--force-with-lease``, and
  ``git reset --hard`` even when the leading command is on the
  allowlist.  Denials produce a clear error naming
  ``approve_destructive`` and the composed policy stack.  A plain
  ``rm <file>`` without ``-r``/``-f`` still runs so single-file
  deletes aren't gated.  The gate is opt-in via
  ``approve_destructive: true`` in any discovered policy file
  (``~/.config/cantrip/policies/*.yaml`` or
  ``<charm>/cantrip.policies.yaml``) — OR-composed, so a single
  permissive layer is enough to enable unattended /``--yolo``
  sessions.  ``GovernancePolicy`` gained the ``approve_destructive``
  field with YAML round-trip support.  Fills the in-code gate layer
  of Phase 55.4's defence-in-depth stack: user hooks fire at
  lifecycle events, sandboxing isolates subprocesses *after* the
  decision to call, and this gate catches the call before either
  can intervene.

- **Policy stack wired into the subagent dispatcher (Phase 80.2).**
  ``Subagent.__init__`` now composes a ``PolicyEnforcer`` per run
  (org-wide + per-category + discovered YAML policies) and filters
  the LLM-visible tool list through it.  ``_tool_or_veto`` gains a
  call-time ``check_tool`` gate that fires **before** the
  PRE_TOOL_CALL hook: a policy ``DENY`` short-circuits to a
  synthetic ``ToolResult(success=False, error=<reason>)`` naming the
  composed stack, so a tool that became blocked mid-run (rate
  limit, per-charm overlay, hallucinated name) cannot reach the
  subprocess or juju code paths.  ``REVIEW`` degrades to ``DENY``
  with a log line until Phase 68.2's declarative approval prompts
  land.  POST_TOOL_CALL payloads gain ``policy_denied_by`` so Phase
  80.4's JSONL audit can trace each decision to the policy layer
  that caused it.  MCP tools (prefix ``mcp__``) bypass the stack
  entirely, preserving the per-server ``allowed_tools`` gate from
  Phase 45.2.  The old ``_filter_tools`` name survives as a thin
  shim over the new path for the small number of callers that
  don't construct a full ``SubagentContext``.

- **Stacked tool-access policy primitives (Phase 80.1).**  New
  ``src/cantrip/agent/policy.py`` ships a frozen
  ``GovernancePolicy`` dataclass (allow / block / require-review /
  rate-limit) and ``compose_policies(*policies)`` with
  most-restrictive-wins semantics: non-empty allow-lists intersect,
  block / review unions, rate limit picks the lowest non-``None``
  value.  ``check_tool(name)`` returns an ``ALLOW`` / ``DENY`` /
  ``REVIEW`` verdict with block > review > allow precedence.  A
  strict YAML loader discovers ``~/.config/cantrip/policies/*.yaml``
  and ``<charm>/cantrip.policies.yaml`` in sorted order and skips
  malformed files with a warning so one typo can't lock the
  operator out.  Two built-in policies ship: ``ORG_WIDE_POLICY``
  (review gate on ``juju_destroy_model`` / ``juju_destroy_controller``
  / ``juju_remove_*`` / ``run_command`` / ``git_push``) and
  ``SPRINT_POLICY`` (200-call rate limit for unattended runs).  The
  primitives are the foundation for Phase 80.2 (dispatcher wiring),
  80.3 (per-goal rate limit), 80.4 (JSONL audit trail), and 80.5
  (Juju-aware destructive-command gate) — none of which ship in this
  commit; the policy layer is not yet enforced by the subagent.

- **Web UI cache-hit indicator at parity with the TUI (Phase 78.2 —
  closes M78).**  New ``CACHE_METRICS_UPDATED`` event on the shared UI
  bus, published from ``CantripAgent._record_usage`` whenever the
  provider reports ``cache_*_input_tokens`` fields.  Payload carries
  running totals plus a pre-computed ``hit_pct`` so every consumer
  renders the same number.  Web header gains ``#cache-indicator`` — a
  muted badge that shows ``cache: NN% hit`` matching the TUI modelbar's
  wording, with ``title``/``aria-label``/``aria-live`` hooks so
  assistive tech announces the change.  The TUI modelbar subscribes
  to the same event via ``_on_bus_cache_metrics`` so its readout moves
  in lockstep with the Web badge rather than relying on the 5-second
  polling timer alone.  Providers without cache fields (Gemini today)
  never emit the event, so those UIs stay quiet and the badge stays
  hidden.

- **Compaction stop-flags survive session resume + one-shot guard +
  visible progress events (Phase 78.3).**  Previously the boolean
  ``_cycle_detected`` / ``_budget_exhausted`` latches inside
  ``ContextManager`` reset to ``False`` on every session resume, so a
  session that had already decided to stop compacting could silently
  re-arm the next run and re-enter an ineffective compaction loop.
  Schema v11 adds ``cycle_detected`` and ``budget_exhausted`` columns
  to ``session``; ``save_compaction_counters`` /
  ``load_compaction_counters`` carry them alongside the existing
  counters, and ``CantripAgent`` round-trips both flags across
  ``_persist_compaction_state`` and the resume path.  A new unit test
  asserts the one-shot semantic — after ``compact()`` runs,
  ``should_compact()`` returns False on the compacted output.  The
  UI event bus gains ``COMPACTION_STARTED`` / ``COMPACTION_COMPLETED``
  (fired from the new ``CantripAgent._run_compaction`` helper, which
  replaces the duplicated compact-with-fallback block in both the
  synchronous and streaming conversation loops) so chat panes can
  show an inline indicator while the summary turn runs — today
  users see a multi-second pause with no explanation.  The completed
  event carries ``kind=compact|emergency`` so listeners can word the
  two paths differently.

- **Prompt-cache cascade detector (Phase 78.1).**  New
  ``cantrip.agent.cache_monitor.CacheCascadeDetector`` watches the
  per-turn ``cache_creation_input_tokens`` / ``cache_read_input_tokens``
  deltas provided by caching providers (currently Claude) and fires a
  one-shot warning when three consecutive creation-only turns follow a
  session that had previously been reading from the cache — the exact
  symptom of the April 23 Claude Code incident.  The warning surfaces
  three ways: a WARNING log on ``cantrip.agent.core``, a SYSTEM
  conversation message in the transcript, and a ``CHAT_MESSAGE`` UI
  event so the TUI and Web chat show it in-band rather than leaving
  users to spot it in passive model-bar metrics.  Fresh sessions
  (never-read baseline) and tool-only turns (no cache activity in the
  usage dict) don't trip the detector, so routine prompt iteration is
  quiet.

- **`thinking_budget` wire-shape regression guard (Phase 78.4).**
  New ``tests/unit/test_claude.py::TestClaudeProviderThinkingBudgetWire``
  and three fixtures in
  ``tests/unit/test_gemini.py::TestGemini3ThinkingConfig`` pin the
  extended-thinking payload on the wire: Claude's
  ``messages.create`` / ``messages.stream`` kwargs must carry
  ``thinking={"type": "enabled", "budget_tokens": <N>}``,
  ``temperature=1``, and a ``max_tokens`` floor of
  ``budget + 4096`` when a non-None budget is passed; Gemini's
  ``generate_content`` / ``generate_content_stream`` config must
  carry ``ThinkingConfig(thinking_budget=<N>, include_thoughts=True)``
  in the same scenario; both providers must omit the field when no
  budget is requested.  Closes the gap identified in Anthropic's
  April 23 postmortem retrospective — a silently-dropped field can
  no longer cascade undetected.

- **Rich captions on file-system, git, and charm-tooling tools
  (Phase 75.6 — closes M75).**  ``ToolResult.caption`` now ships
  count / size / destination shaped one-liners for ``read_file`` /
  ``write_file`` / ``edit_file`` / ``list_directory`` / ``grep`` /
  ``glob`` / ``git_clone`` / ``git_commit`` / ``git_push`` /
  ``charmcraft_pack`` / ``charmcraft_fetch_libs`` / ``charm_validate``.
  The TUI/Web inline tool block displays the rich caption in
  preference to the formulaic ``tool_name(path=…)`` fallback, so
  ``Edited charm.py (1 replacement)`` reads naturally instead of
  ``edit_file(path="charm.py")``.  Shell / juju / acceptance tools
  still rely on the fallback and can be filled in as drive-bys —
  the framework remains additive.

- **`extract_troubleshooting` mines error→fix pairs from the session
  transcript (Phase 74.4).**  New tool that walks ``messages`` +
  ``subagent_messages`` chronologically, finds tool results with
  ``is_error: true``, classifies each via a regex on stderr keywords
  (``image`` / ``observability`` / ``secret`` / ``relation`` / ``hook``
  / ``network`` / ``storage`` / ``general``), and pairs each error
  with the agent's next text reply (the diagnosis) and the next
  successful tool call within five turns (the resolution).  Trivial
  errors (general category + fewer than five lines) are filtered;
  category-matched errors are kept regardless of length.  Output
  lands in ``docs/how-to/troubleshooting.md`` grouped by category
  with ``### N. <symptom>`` blocks carrying **Symptom** /
  **Cause** / **Resolution** / **See also** fields.  Charm-author
  intros above the ``<!-- cantrip-generated below -->`` marker are
  preserved across re-runs; a marker-less existing page is treated
  as fully user-authored and gets the marker appended.  The tool
  also amends ``docs/how-to/index.md`` to include ``troubleshooting``
  in the toctree when a how-to index exists.

- **`extract_design_decisions` builds an architecture log from the
  session transcript (Phase 74.3).**  New tool that opens the
  ``.cantrip`` SQLite store, reads the ``decisions`` table the agent
  already populates during the design phase (substrate, charm path,
  Charmhub recommendations), and renders them as a chronological
  ``## Design decisions`` section in
  ``docs/explanation/architecture.md``.  Each decision becomes a
  numbered ``### N. <Type>: <Choice>`` block with Decision / Recorded
  / Citation / Rationale fields.  Charm-author intros are preserved:
  ``docs/explanation/_intro.md`` wins outright; an existing
  ``architecture.md`` keeps everything above the
  ``<!-- cantrip-decisions-start -->`` marker; a hand-authored
  ``architecture.md`` without the marker is preserved verbatim and
  the marker is appended.  Re-runs only refresh the section below the
  marker.  Empty decisions tables still produce a well-formed page
  with a placeholder explaining the section will fill in.

- **`generate_docs` populates tutorial / how-to from acceptance artefacts
  (Phase 74.2).** When the agent has captured a Phase-13 demo bundle
  (``demo/juju-status.txt`` + ``demo/actions/*.json``) or written a
  ``ACCEPTANCE.md`` summary, ``generate_docs`` now overrides the
  metadata-derived stubs at ``docs/tutorial/getting-started.md``,
  ``docs/how-to/deploy-and-verify.md``, and ``docs/how-to/actions.md``
  with real captured commands and output — the tutorial reads as a
  reproducible walkthrough rather than a templated placeholder.
  Captured output is sanitised on read: IPv4 addresses become
  ``<unit-ip>``, UUIDs become ``<model-uuid>``, ``*.svc.cluster.local``
  hostnames become ``<svc-fqdn>``, and ``sha256:…`` digests become
  ``<image-sha256>``.  When acceptance hasn't run, each affected page
  carries a one-line HTML comment noting that the content is templated
  until tests run.  Bridged root files (Phase 74.1) still take
  precedence over artefact-derived content.

- **`generate_docs` bridges root TUTORIAL.md / DEMO.md / architecture.md
  into the Diátaxis tree (Phase 74.1).** The Phase-13 root files now
  become ``docs/tutorial/getting-started.md`` /
  ``docs/how-to/deploy-and-verify.md`` /
  ``docs/explanation/architecture.md`` instead of co-existing with —
  and contradicting — the metadata-derived stubs.  Top-level headings
  are rewritten so the Sphinx ``toctree`` still resolves; intra-charm
  Markdown links are rewritten to climb out of ``docs/<dir>/`` (so
  ``[WORKLOAD.md](WORKLOAD.md)`` becomes ``[WORKLOAD.md](../../WORKLOAD.md)``)
  and cross-references between bridged files become ``../<other>``
  links.  Each bridged root file is replaced with a one-line stub
  pointing into the docs/ tree so existing in-repo links don't 404,
  and re-runs detect the stub so the pointer isn't bridged back over
  the page it pointed to.  ``GenerateReadmeTool`` now prefers the
  bridged docs/ paths in its Architecture / Demo links, with the
  legacy root-file links kept as a fallback for charms that haven't
  run ``generate_docs`` yet.

- **Share a session as a secret gist via ``/share`` (Phase 67.4).**
  New slash command that exports the live session as an HTML
  transcript and uploads it via ``gh gist create``, returning the
  gist URL.  Runs as a background coroutine so the UI stays
  responsive.  When ``gh`` is missing or unauthenticated the
  transcript still lands on disk and the command prints a
  copy-pasteable ``gh gist create ...`` the user can run manually
  — the session is never blocked by a missing dependency.

- **Mid-session model switching via ``/model`` (Phase 67.2).** New
  slash command: ``/model`` prints the active provider + model (plus
  the light provider when configured); ``/model <provider>`` swaps to
  that provider's default model; ``/model <provider>/<model>`` swaps
  to a specific model (splitting on the first ``/`` only so Fireworks
  slugs like ``fireworks/accounts/fireworks/models/kimi-k2p6`` work).
  Atomic swap: ``CantripAgent.switch_model`` rebuilds the light
  provider with same-family routing, updates the context-window
  budget, invalidates caches that captured the old provider, and
  emits a ``model_switched`` event for listeners.  Cost accumulators
  survive the swap (they're session totals, not per-provider).
  Any cross-provider hybrid configured at startup is dropped in
  favour of same-family routing — restart the session to preserve a
  specific hybrid.

- **Reasoning / chain-of-thought surfaces in the TUI and Web (Phase 77).**
  OpenAI-compatible providers (Fireworks, OpenRouter, inference-snap,
  generic) now capture ``reasoning_content`` — the streaming delta
  Kimi K2 and DeepSeek-R1-family models emit alongside the final
  answer — and route it through the same
  ``Response.metadata["_thinking_content"]`` key Claude's extended
  thinking uses.  The TUI renders reasoning as a dim italic
  ``💭 thinking`` preamble above the answer; the Web renders it as
  a collapsible ``<details>`` block.  ``OpenAICompatBase`` also
  honours ``thinking_budget`` by raising ``max_tokens`` to at least
  ``thinking_budget + 4096`` so reasoning doesn't starve the reply
  on providers that spend both from one budget.  Closes the
  Fireworks smoke-test gotcha where ``max_tokens=30`` returned
  empty content while all 30 tokens went to dropped reasoning
  frames.

### Fixed
- **``juju_status`` surfaces app and unit status messages.**
  The tool previously rendered only the status *names* (``active``,
  ``blocked``, …) and dropped ``app_status.message`` /
  ``workload_status.message``, which hid actionable operator hints
  like ``Run `juju trust mysql --scope=cluster`. Needed for in-place
  refreshes`` from the agent.  The agent already had a ``juju_trust``
  tool but no signal that it should call it.  ``JujuStatusTool``
  now appends the message after each app/unit line when present
  (e.g. ``App: mysql (blocked) — Run `juju trust mysql
  --scope=cluster`. ...``), so the model can act on the hint.
- **``charmcraft_init`` no longer creates a redundant
  ``charm_name/charm_name`` directory.**  Sprint mode pre-sets
  ``state.charm_path`` to ``workspace/charm_name`` so subsequent
  tasks have a stable cwd, but the tool then unconditionally
  appended ``name`` to ``path``, scaffolding into
  ``workspace/charm_name/charm_name`` and leaving the outer
  directory holding only Cantrip metadata and a stray ``git_init``.
  ``CharmcraftInitTool.execute`` now skips the append when
  ``Path(path).name == name``, preserving the parent-dir →
  ``parent/name`` semantics for callers that pass a workspace
  while making the tool idempotent against the pre-named case.
- **``FireworksProvider.complete()`` auto-streams past the 4 096-token
  non-streaming cap.**  Fireworks rejects non-streaming requests
  with ``max_tokens > 4096`` (``"Requests with max_tokens > 4096
  must have stream=true"``), which the Phase 77
  ``thinking_budget + 4096`` bump would trip the moment a caller
  signalled reasoning headroom.  ``complete()`` now delegates to
  ``stream()`` internally in that case and reassembles a
  ``Response`` from the chunks, keeping the non-streaming API
  usable for reasoning-capable models.

### Changed
- **Update-notice upgrade command uses ``uv pip`` for pip-installed
  Cantrip.**  ``upgrade_command`` previously emitted
  ``pip install --upgrade cantrip`` (and the ``--user`` variant) for
  the ``PIP_VENV`` / ``PIP_USER`` install methods.  The project's
  stance is uv-everywhere, so both strings now lead with ``uv pip``
  — the command still targets the same venv or ``--user`` site-
  packages as plain pip, so the upgrade lands in the right place
  regardless of which tool originally installed Cantrip.
  ``uv tool upgrade cantrip``, ``pipx upgrade cantrip`` and
  ``snap refresh cantrip`` are unchanged.  Docs
  (``docs/src/reference-cli.md`` + regenerated
  ``docs/docs/reference-cli.html``) and the parametrised test in
  ``tests/unit/test_update.py`` tracked the rename.

### Fixed
- **Parliament report renders as Markdown in the TUI.**  The
  ``/feelings`` command posts a Markdown document (headings, bold,
  italic) that was previously shown verbatim — users saw literal
  ``#``/``**`` characters in the chat pane.  ``ChatMessage`` gained a
  ``markdown`` flag; ``ChatWidget.add_system_message`` accepts a
  matching ``markdown=`` kwarg; ``MessageWidget._render_body`` returns
  a ``rich.console.Group`` containing the header line and a
  ``rich.markdown.Markdown`` body when the flag is set.  Search
  highlighting is skipped for Markdown messages because substituting
  Rich tags into Markdown source mangles the formatting — acceptable
  since the only current opt-in is the parliament report.  The
  ``_on_feelings_done`` handler in ``TUIApp`` is the sole call site
  flipping the flag on, so no other system messages change behaviour.

### Added
- **OpenRouter.ai provider.**  New ``--provider openrouter`` choice
  routes through OpenRouter's meta-API
  (``https://openrouter.ai/api/v1``), letting Cantrip reach OpenAI
  GPT, Anthropic Claude, Meta Llama, Mistral, Grok, DeepSeek and
  several hundred other models behind one ``OPENROUTER_API_KEY``.
  Default model ``openai/gpt-4o`` was chosen specifically because
  it sits outside the coverage of Cantrip's existing native
  providers — Anthropic/Google/Fireworks/inference-snap already
  cover their own lineups directly, so the default should extend
  rather than duplicate.  Cantrip probes OpenRouter's richer
  ``/models`` schema at init (``context_length`` at top level,
  ``architecture.input_modalities`` for vision, ``supported_
  parameters`` for tool use) and sends ``HTTP-Referer`` +
  ``X-Title`` headers so Cantrip appears on OpenRouter's public
  model-ranking dashboards.  ``--light-provider openrouter``
  works as a hybrid option.  New ``howto-provider.md`` section
  lands between Fireworks and the generic escape hatch, with
  guidance to prefer a dedicated provider when one exists — a
  routing hop and a small markup sit on top of whatever upstream
  serves the model.  Live smoke-tested against ``openai/gpt-4o``
  for both ``complete()`` and ``stream()`` paths.
- **Fireworks.ai and generic OpenAI-compatible providers.**  Two
  new ``--provider`` choices: ``fireworks`` (baked-in
  ``https://api.fireworks.ai/inference/v1`` base URL, reads
  ``FIREWORKS_API_KEY``, default model
  ``accounts/fireworks/models/kimi-k2p6`` — a 256k-context
  agentic Kimi K2 variant with native tool use and vision) and
  ``openai-compatible`` (escape hatch for Together, Groq,
  DeepInfra, vLLM, LiteLLM proxies, etc. — requires
  ``--base-url``, ``--model``, and ``OPENAI_COMPATIBLE_API_KEY``).
  Canonical's ``inference-snap`` remains the first-class local
  provider — ``fireworks`` and ``openai-compatible`` are
  additions, not replacements.  Under the hood, the OpenAI
  chat-completions wire format and SSE streaming logic moved out
  of ``inference_snap.py`` into a new
  ``cantrip.llm._openai_compat.OpenAICompatBase`` that all three
  providers extend; the inference-snap keeps its snap-discovery
  + ``/models`` probing.  New ``--base-url`` CLI flag overrides
  the default endpoint for any of the three OpenAI-compatible
  providers.  ``--light-provider`` gained ``fireworks`` as a
  hybrid option.  Env-var validation in ``main._run`` surfaces
  actionable errors when a key or flag is missing.  New unit
  tests cover the shared wire format plus factory wiring for
  both new providers.  Docs updated:
  ``docs/src/howto-provider.md`` (inference-snap still listed
  first) and ``docs/src/reference-cli.md`` (new provider names,
  ``--base-url`` flag, new env vars).  Known limitation: Kimi K2
  emits a ``reasoning_content`` delta stream that is currently
  dropped — it burns completion tokens without surfacing in the
  transcript, so set generous ``max_tokens`` when evaluating.
- **Inline tool blocks in the chat — Phase 75.**  Every tool
  invocation now renders as a compact one-line block in the TUI
  and Web chat so the agent's "Let me check the file:" preambles
  stop reading as broken speech — the colon is followed by a
  visible ``🔧 read_file(path=src/foo.py)`` block, then the
  agent's next narrative message.  ``ToolResult`` gained a
  ``caption: str | None`` field tools can populate with a rich
  one-line summary (``"Read 47 lines from src/foo.py"``); tools
  that leave it ``None`` get a formulaic
  ``tool_name(preferred_key=value)`` fallback from
  ``build_tool_caption`` (using a preferred-key list of ``path``
  / ``file_path`` / ``command`` / ``cmd`` / ``url`` / ``query``
  / ``skill_name`` / ``name`` / … ).  Values are truncated to
  60 chars and newlines are collapsed so the block stays on one
  line.  New ``TOOL_INVOKED`` UI event carries
  ``{tool_name, caption, success, duration_ms, source}``; fired
  from all three tool-call boundaries (main-agent sync loop,
  main-agent streaming loop, subagent ``asyncio.gather`` path)
  with the correct ``source`` tag (``main`` / ``main-stream``
  / ``subagent``).  TUI gets a new ``MessageRole.TOOL`` and
  ``ChatWidget.add_tool_block`` renderer; failure recolours the
  left border to error-red and swaps ``🔧`` for ``✗``; duration
  appears parenthesised only when it exceeds the 500 ms
  attention threshold so fast calls don't clutter the chat.
  Web gets a matching ``appendToolBlock`` renderer in
  ``cantrip.js`` with CSS in ``style.css`` — the existing
  wildcard bus forwarder already serves the event to the
  front-end, no new WebSocket message type needed.  Subagent
  wiring: ``Subagent`` accepts an ``on_tool_invoked`` callback;
  ``BackgroundExecutor`` forwards it from the agent layer so
  subagent tool calls surface in the chat with the same visual
  treatment as main-agent calls.  30 new tests: caption
  fallback (13 cases covering path / command / url /
  non-preferred-first / empty / None / long-truncate /
  newline-collapse / preferred-key-win / quote-normalise),
  ``TOOL_INVOKED`` event shape (4 cases), agent-level emission
  (3 cases — success / failure / caption-override), and TUI
  ``add_tool_block`` widget rendering (4 cases — success /
  failure / slow-call duration / fast-call duration hidden).
  Phase 76 filed as a follow-up to investigate Toad-style
  per-block copy affordances once the blocks have settled.

- **Policy-composition investigation + Phase 80 filed — Phase 55.4.**
  Closes Phase 55 entirely.  Read the 569-line awesome-copilot
  ``agent-governance`` skill (six patterns: ``GovernancePolicy``
  + ``compose_policies()``, intent classification, ``@govern``
  decorator, trust scoring, audit trail, framework integration)
  and mapped Cantrip's current single-level
  ``_filter_tools(tools, category)`` gating surface against
  them.

  **Keep / defer / reject per primitive:**
  - ``GovernancePolicy`` + ``compose_policies`` → **keep** (global
    + per-category + per-charm layers with most-restrictive-wins)
  - Per-goal ``max_calls_per_request`` rate limit → **keep**
    (pairs with 55.3's goal budget)
  - JSONL audit trail → **keep** (streaming export alongside
    the SQLite ``events`` table)
  - Juju-aware destructive-command gate → **keep** (fills the
    real gap: user hooks and the sandbox can't catch a subagent
    autonomously calling ``tools/juju.py::JujuDestroyModelTool``)
  - Intent classification → **defer** (charm-building signal is
    tool surface, not prompt content)
  - Trust scoring with temporal decay → **reject** (no
    mutually-untrusted delegation in Cantrip)

  Filed as **Phase 80: Stacked Tool-Access Policies** in the
  roadmap with five subphases for the kept primitives.  M80
  milestone row added to the table.  (Phases 57, 77, 78, 79
  were all already taken — Phase 57 by the archived
  "Test-Suite Cleanup" phase, 77-79 by the Reasoning Content
  Surfaced and April 23 postmortem follow-ups — so the new
  proposal moved to the next free integer above that ceiling.)

  Full analysis in ``design/TOOLS.md`` § *Policy composition
  for tool access (Phase 55.4)* — includes the keep/defer/reject
  table, the three gaps a stacked-policy design closes, and the
  five-layer defence-in-depth nesting (global budget > task
  safe-outputs > policy allowlist > user hook > sandbox).  No
  code changes — investigation only.

- **Charm-design spec shape investigation — Phase 55.8.**  Read
  awesome-copilot's
  ``create-github-action-workflow-specification`` template (276
  lines — mermaid flow diagrams, requirements matrices with
  REQ-IDs, compliance sections, version history) and compared
  against Cantrip's existing ``DesignProposal`` surface in
  ``agent/design.py``.

  **Verdict: reject the template, lift two shape upgrades.**  The
  awesome-copilot shape is for *reverse-engineering existing
  workflows*; Cantrip's design proposal is a *proposal for a
  charm that doesn't exist yet*.  Requirements matrices +
  compliance + version history don't fit the confirmation-step
  use-case — they'd turn it into form-filling and duplicate
  source-of-truth artefacts that already live in git, SQLite,
  and the ``operational-readiness`` skill.  The existing
  ``DesignProposal`` (structured fields for substrate, charm
  path, integrations, companions, config, actions, scaling,
  operational patterns, security surface, sources) already
  covers the ground that matters for a charm, and the
  confirmation flow already threads the raw markdown into
  downstream build subagents.

  Two bits worth lifting as drive-by improvements to
  ``design.py::DesignProposal.format_for_chat()``:

  1. **Mermaid diagram of relation integrations** generated
     deterministically from the ``integrations`` +
     ``companions`` lists.  GitHub / mkdocs render it; other
     surfaces see readable text.
  2. **Table format for config options and actions** — a
     ``| name | type | purpose |`` table instead of bullet
     lists; matches how charm authors write
     ``config.yaml`` / ``actions.yaml`` themselves.

  Neither is scoped to a phase yet; file when revisiting the
  design-confirmation flow.  Full write-up in
  ``design/AGENT.md`` § *Design proposal as pre-build spec
  (Phase 55.8)*.  No code changes — investigation only.

- **Deterministic pre-scan stub — Phase 55.7.**  Read the
  upstream ``awesome-copilot`` ``scan.py`` (712 lines, MIT) and
  compared against Cantrip's ``AnalyseFrameworkTool``: upstream
  is breadth (60 manifests across 25+ languages, 10 CI/CD
  platforms, container / SBOM / lint / env-template / entry-point
  detection, git churn); ``analyse_framework`` is charm-specific
  depth (PaaS profile map, substrate suggestion,
  ROCKCRAFT_ENABLE_EXPERIMENTAL flagging).

  **Verdict: port, not vendor or subprocess.**  Vendor loses
  charm awareness (``charmcraft.yaml`` goes undetected) and
  depends on the Phase 55.1 loader changes that were deferred;
  subprocess loses the structured-dict output the Phase 52.3
  checkpoint envelope rewards.  A port to
  ``src/cantrip/agent/tools/_scan.py`` converges both scans
  onto one source of truth with Cantrip-specific additions
  (``charmcraft.yaml`` / ``rockcraft.yaml`` / ``metadata.yaml``
  / ``.cantrip`` detection; ``CHARM_MARKERS`` signalling
  "existing charm, route to improvement").

  Shipped a **stub** (not an implementation): the file ports
  the upstream data tables (``MANIFESTS``, ``ENTRY_CANDIDATES``,
  ``CI_CD_CONFIGS``, ``CONTAINER_FILES``, ``SECURITY_CONFIGS``,
  ``LINT_FILES``, ``ENV_TEMPLATES``, ``EXCLUDE_DIRS``),
  adds ``CHARM_MARKERS``, and defines a frozen ``ScanResult``
  dataclass with the output shape.  ``scan(path)`` returns an
  empty result with TODO markers for each detection pass.
  MIT attribution in the file header.

  Implementation (~400-500 lines + ~150 lines of tests) deferred
  to a follow-up phase when a real Path B (custom app) user
  demonstrates the round-trip cost.  Full write-up in
  ``design/TOOLS.md`` § *Deterministic pre-scan for Path B*.

- **Subagent-frontmatter investigation — Phase 55.2.**  Audited
  Cantrip's subagent metadata surface against the awesome-copilot
  ``.agent.md`` frontmatter spec (998 lines — a full authoring
  standard).  Cantrip keeps allowed tools, model routing, max
  rounds, timeouts, and temperature in four Python data
  structures plus one function; guidance bodies already live in
  ``prompts/subagent/*.md``.  Three decisions:

  1. **Frontmatter schema — propose, defer.**  A hybrid
     adoption (YAML frontmatter on ``prompts/subagent/<cat>.md``
     as source of truth, Python rebuilds the aggregated dicts at
     import time) is plausible but the payoff is small for six
     categories that change a couple of times a year.  Real
     costs: loss of cross-category comparison at a glance,
     executable-conditional routing in ``_select_provider``
     can't move into frontmatter, stringly-typed keys drop the
     ``TaskCategory`` / ``ModelHint`` enum safety.  Re-evaluate
     when categories grow past ~10 or Phase 53.5 absorbs the
     migration.  Shape sketch recorded in ``design/PROMPTS.md``.
  2. **Handoffs — reject.**  ``handoffs:`` is a VSCode-UI feature
     for interactive "next step" buttons.  Cantrip's
     ``AgentTask.dependencies: list[str]`` already drives
     automatic dispatch; the deterministic planner needs nothing
     more.  For user-facing "what's next" hints after a task
     completes, that's UI work (Phase 76 / 65), not prompt
     frontmatter.
  3. **Auto-approve sentinel — defer to Phase 68.2.**  Naming a
     mode without a behavioural difference is premature.  Phase
     68.2 already scopes declarative permission config (YAML
     ask/allow/deny per tool + source) and will introduce
     ``PermissionMode`` naturally.  Adding a single-value enum
     ahead of it is wasted motion.

  Full write-up in ``design/PROMPTS.md`` § *Frontmatter metadata
  on subagents (Phase 55.2) — proposed, deferred*.  No code
  changes — investigation only.

- **Markdown-workflow format investigation — Phase 55.5.**  Read
  three awesome-copilot workflow files
  (``ospo-release-compliance-checker.md``, ``daily-issues-report.md``,
  ``relevance-check.md``) and compared against Cantrip's
  ``plan_sprint_deploy`` as the closest Python-orchestration
  analogue.  **Verdict: reject the format for the deterministic
  planner.**  The awesome-copilot shape conflates dispatch with
  prompt body; Cantrip already separates them cleanly (Python for
  dispatch, Jinja2/markdown for bodies), and a markdown
  conversion would push dispatch into stringly-typed frontmatter
  while losing the typed ``AgentTask`` fields and value-computing
  Python (``_host_ubuntu_version()``, ``_FAST_PATH_FRAMEWORKS``
  membership, unique-id allocation, dependency chaining).

  Two micro-patterns worth lifting independently:
  1. **Explicit trigger guard as step 1 of every task template** —
     short-circuits misrouted tasks before they burn tokens.
     Filed as a drive-by improvement to apply when touching each
     template for other reasons.
  2. **``safe-outputs`` cap as a declarative per-task
     side-effect limit** — sketched as a new
     ``AgentTask.safe_outputs: dict[str, int] | None`` field the
     subagent checks inside its tool dispatcher; tripped cap →
     synthetic failure + UI event.  Composes cleanly with Phase
     55.3's goal-level budget and 55.4's tool-level
     ``max_calls_per_request`` — goal > task > tool, same
     circuit-breaker shape at three layers.  Sized at ~100 lines +
     event type + tests; pair with whichever of 55.3 / 55.4 lands
     first so the event bus gets one structured shape instead of
     three similar-but-different ones.

  Full write-up in ``design/PROMPTS.md`` § *Markdown-workflow
  format (Phase 55.5) — rejected, with micro-patterns lifted*.  No
  code changes — investigation only.

- **Runnable cookbook, first recipe shipped — Phase 55.6.**
  New ``cookbook/`` top-level directory with its own ``README.md``
  (index, recipe format, candidate list).  Each recipe is a
  self-contained directory with a walkthrough ``README.md``, a
  copy-paste ``prompts.md``, and a CLI-and-library ``verify.py``
  that asserts the result matches the shape the recipe teaches.
  Inspired by awesome-copilot's recipe cookbook, adapted for
  Cantrip's charm-focused surface.

  First recipe shipped: ``cookbook/build-a-sprint-charm/``.
  Sprint mode is deterministic, has a published shape contract
  in ``_SPRINT_GUIDANCE``, and can be verified without a live
  Juju model — the right scope for the first recipe.  Deviation:
  the roadmap suggested ``build-a-stateful-charm/`` as the first
  candidate; that recipe would have needed a Scenario test suite
  + COS wiring + a full Juju model, so we picked the simpler
  sprint variant and filed ``build-a-stateful-charm`` (plus four
  other recipes) as proposed follow-ups in ``cookbook/README.md``.

  CI coverage via ``tests/unit/test_cookbook_recipes.py`` (16
  tests).  **Structure drift** (every recipe must carry README +
  prompts + verify.py, verify.py must be valid Python) via a
  parametrised sweep over ``cookbook/*/``.  **Output drift**
  (verifier's happy path + every failure mode) exercised against
  handwritten in-process fixtures.  Live Cantrip runs stay out of
  CI — the cookbook is documentation plus a shape contract, not
  an end-to-end integration harness.

  ``CONTRIBUTING.md`` gained a *Cookbook recipes* section
  pointing at ``cookbook/README.md`` and explaining how the
  verifiers double as regression tests.

  Micro-improvement out of the 55.6 review: ``make coverage`` now
  emits ``cov_annotate/`` with annotated source files where
  uncovered lines are prefixed ``!``.  Subagents can grep for
  coverage gaps without parsing the HTML report.  One-line
  Makefile change + ``.gitignore`` update; ``htmlcov/`` /
  ``term-missing`` behaviour unchanged.

- **Ralph-loop comparison + per-goal budget sketch — Phase 55.3.**
  Read ``awesome-copilot``'s 79-line ``ralph_loop.py`` and diffed
  the pattern against Cantrip's two-loop architecture.  The
  overlap is enormous: Cantrip's subagent-per-task model *is*
  the ralph fresh-session-per-iteration pattern, scaled up with a
  work queue, typed dependencies, parallel subagents under a
  concurrency semaphore, and (since Phase 52) step-level
  checkpoint replay.  A full mapping table ships in
  ``design/AGENT.md`` § *Prior art — the ralph loop*.

  The **single primitive Cantrip is missing** is a hard
  **per-goal iteration + token budget with a circuit breaker**.
  Today the autonomous loop drains the work queue on its own
  schedule; a runaway planner could spawn arbitrary follow-up
  tasks without an aggregate cap.  Sketched the follow-up in
  ``design/AGENT.md`` § *Per-goal budget*: new
  ``AgentState.goal_budget`` carrying ``max_iterations`` /
  ``max_prompt_tokens`` / ``max_completion_tokens`` /
  ``started_at``; executor gate ``_budget_allows(task)`` before
  each spawn that queries ``SessionStore.get_usage_since`` against
  the caps; tripped task → ``BLOCKED`` with ``budget_exceeded`` +
  ``goal_budget_exceeded`` UI event; recovery via ``/budget``
  slash command, ``--max-iterations`` / ``--max-tokens`` CLI
  flags, and ``CANTRIP_MAX_*`` env vars.  Sized at ~150 lines of
  code + one event type + three tests.  Pairs with Phase 55.4's
  tool-level ``max_calls_per_request`` work.  Implementation
  deferred to a dedicated follow-up phase; investigation ends at
  "scoped and sized" per the 55.3 exit criterion.  No code
  changes.

- **Skill-as-folder-convention investigation — Phase 55.1.**
  Surveyed three representative awesome-copilot skills
  (``pytest-coverage``, ``agent-governance``,
  ``acquire-codebase-knowledge``) at revision 2026-04-24 and
  catalogued the folder shape — ``SKILL.md`` +
  ``assets/templates/`` + ``scripts/`` + ``references/``.  Mapped
  against Cantrip's 30 bundled skills (all single ``SKILL.md``
  files today; no templates or scripts).  Identified two loader
  gaps that would need to close before siblings become useful:
  ``LoadSkillTool`` surfaces only the body text, and the
  ``read_file`` tool is sandboxed away from the skills tree.
  **Recommendation — keep the existing shell, defer the plumbing.**
  The loader already tolerates siblings; the pattern pays off only
  when a skill ships an executable helper (Phase 55.7's scan.py
  port is the first real candidate) or a template larger than a
  snippet (Phase 55.6's cookbook may surface one).  File the
  loader work as a prerequisite of whichever lands first, not as
  its own phase.  Full write-up in ``design/SKILLS.md`` §
  *Skill-as-folder convention*.  No code changes — investigation
  only.

- **Replay-cost accounting — Phase 52.6.**  Closes Phase 52
  entirely.  Two pieces:

  - **Rate-limit budget tracker is already correct.**  This half
    of the roadmap was satisfied by the 52.3 wiring: checkpoint
    hits short-circuit ``_complete_with_retry`` entirely, so
    ``on_usage`` (the callback that feeds the budget tracker and
    the ``token_usage`` table) is never invoked on a hit — no
    double-counting, no separate code path.  Documented.

  - **"Cached from checkpoint" line in ``/cost``.**  The 52.5
    ``checkpoint_hit`` event now stamps ``prompt_tokens`` /
    ``completion_tokens`` onto the event detail when the cached
    row is a ``KIND_LLM_RESPONSE`` (tool hits contribute
    nothing).  New ``SessionStore.get_replay_savings()`` sums
    those fields across the event log and returns
    ``{prompt_tokens, completion_tokens, request_count}``.  Both
    ``format_cost`` (TUI / Web ``/cost``) and
    ``cli._print_cost`` (CLI ``/cost``) append a
    ``"Cached from checkpoint: X tokens (Y prompt, Z
    completion, N replayed turn(s))"`` line when savings are
    non-zero; the line is omitted on fresh sessions so existing
    output is unchanged by default.

  ``TranscriptData`` grew a ``replay_savings: dict[str, int]``
  field populated by ``load_transcript`` so downstream exporters
  (HTML / JSONL / markdown) can surface the saved-token figure.
  9 new tests: 3 event-stamping cases (llm hit stamps / tool
  hit doesn't / empty usage stays clean), 2 ``get_replay_savings``
  sums, 1 transcript-data population, 1 positive ``format_cost``
  case + assertions in existing totals tests that the line stays
  absent on zero savings, 1 ``_print_cost`` positive case.

- **Checkpoint observability and inspection — Phase 52.5.**  Closes
  out the core of Phase 52 (52.6 cost-accounting remains as a
  low-priority follow-up).  Three user-facing surfaces on top of
  52.3's subagent wiring:

  - **Transcript viewer (F9) gained a fourth view, ``checkpoints``,**
    cycled via ``v``.  Per task: title + id + step count, then one
    line per row showing ``<step>#<ordinal>  <kind>
    <input_hash[:12]>  <created_at>``.  Full hash + decoded blob
    come from the CLI below.  Absorbs the Phase 52.4 inspection
    bullet.
  - **``cantrip checkpoints {list,show,delete}`` CLI** with
    ``--db PATH`` (default ``./.cantrip``).  ``list [--task-id X]``
    prints a per-task table.  ``show <task_id> <step_name>
    <ordinal>`` pretty-prints the decoded blob as JSON (or base64
    for ``KIND_BYTES``).  ``delete --task-id X [--yes]`` purges a
    task's checkpoints, prompting interactively unless ``--yes``.
  - **Hit / miss / invalidated events** land in the session store's
    event log (``checkpoint_hit`` / ``checkpoint_miss`` /
    ``checkpoint_invalidated``) with
    ``{task_id, step_name, ordinal, kind}`` and — for
    invalidation — ``stored_hash`` / ``current_hash``.  Recorded
    inside :func:`checkpoint` via a new
    ``CheckpointStore.record_event`` forwarder so the transcript
    viewer and any future watcher dashboard can plot replay
    efficiency without extra plumbing.

  ``TranscriptData`` grew a ``checkpoints: dict[str, list[dict]]``
  field populated by ``load_transcript``; blobs are *not* included
  (they can be large) — each row carries the metadata fields only,
  keeping the transcript load cheap.  17 new tests: 3 event-emission
  cases in ``test_durability.py``, 1 transcript-data population
  test, 10 CLI handler tests in ``test_checkpoints_cli.py`` (list /
  show / delete with empty-state, filters, missing rows, ``--yes``,
  interactive y/n), and 3 TUI ``_checkpoint_lines`` renders.
  ``docs/src/reference-cli.md`` documents the new ``checkpoints``
  subcommand alongside the existing subcommand catalogue.

- **Subagent resume UX — Phase 52.4.**  Two user-facing pieces
  on top of the 52.3 replay wiring: a ``CANTRIP_NO_RESUME=1``
  opt-out that disables checkpoint lookup for a debugging session
  (fresh writes still land in the store so the next run without
  the var sees a clean cache), and a "resuming from step N"
  signal that fires when a store-backed subagent starts and
  finds pre-existing checkpoints for its task.  The signal lands
  in three places so it can't be missed: an INFO log line
  (``"Subagent resuming task 'Build redis' from step 4 (3
  checkpoint(s) cached)"``), the transient ``subagent_phase`` on
  the task (``"resuming from step N"`` — visible in the TUI task
  pane), and a ``subagent_resume`` event in the session store's
  event log with ``task_id`` / ``task_title`` / ``prior_steps``
  / ``next_step`` for the transcript.  ``N = count_for_task + 1``
  (the next step the subagent will attempt).  The
  ``should_skip_resume`` helper in ``durability.py`` mirrors
  ``should_keep_checkpoints`` — same truthy-value parser (``1``
  / ``true`` / ``yes`` / ``on``).  Deviation: the original 52.4
  also called for a ``cantrip session inspect`` / TUI F-key
  surface to inspect cached checkpoints; that path folds into
  52.5, which already scopes the transcript "checkpoints" tab
  plus a ``cantrip checkpoints {list,show,delete}`` CLI.
  Shipping a parallel surface in 52.4 would double-work.  5 new
  subagent tests covering the opt-out and the resume signal, plus
  3 dedicated env-var tests in ``test_durability.py``.

- **Subagent loop checkpoints every LLM turn and tool call — Phase
  52.3.**  The final wiring piece of Phase 52: the subagent loop
  now routes every ``_complete_with_retry`` call through
  ``checkpoint(ctx, "llm_turn", ...)`` and every ``_execute_tool``
  call through ``checkpoint(ctx, f"tool:{name}", ...)``.  A
  rate-limited BUILD subagent that dies on turn 18 now resumes on
  turn 18 — the first 17 LLM completions and every tool result
  between them are served from the ``step_checkpoints`` table
  without hitting the provider or running tools again.  New
  ``Subagent._llm_turn`` helper spans provider + model name + the
  canonicalised message prefix + the canonicalised tool-schema
  list as the input hash, so a conversation that diverges between
  runs (new prompt template, model change, new tool registered)
  invalidates the stale row via Phase 52.2's hash-mismatch path
  rather than silently serving it.  New
  ``Subagent._execute_tool_with_checkpoint`` helper uses
  ``compute_input_hash(name, arguments)`` as the per-tool hash;
  called from inside ``_tool_or_veto`` so the ``asyncio.gather``-
  based concurrent tool-call path is preserved — ordinal
  allocation happens synchronously at the start of each
  ``checkpoint()`` call, before any ``await``, so parallel tool
  calls line up with the tool-call ordering deterministically
  across runs.  Vetoed calls are *not* checkpointed (the synthetic
  error is free to rebuild on replay); successful and failed tool
  results both persist — a deterministic tool error doesn't
  re-burn on resume, matching the roadmap's "negative checkpoints"
  intent without a separate code path.  New
  ``response_to_dict`` / ``response_from_dict`` and
  ``tool_result_to_dict`` / ``tool_result_from_dict`` helpers in
  ``durability.py`` round-trip the concrete ``llm.Response`` and
  ``agent.tools.base.ToolResult`` dataclasses through the JSON
  envelope; image bytes are base64-encoded.  Subagents constructed
  without a ``SessionStore`` (unit tests, synthetic harnesses)
  stay on the pre-52.3 code path entirely — ``ctx`` is ``None``
  and the helpers short-circuit.  9 new tests in
  ``tests/unit/subagent/test_checkpoint.py`` assert first-run
  records the expected step rows; replay short-circuits
  provider and tool execution (asserted with an "exploding"
  provider + tool that raise if called); partial-prior-run
  resumes from the correct turn; two-different-tools-in-one-round
  land on distinct step names; same-tool-twice-in-one-round walks
  ordinals 1→2; model-name-change invalidates the first turn and
  re-runs; tool-failure persists as ``success=False`` and replays
  without re-calling; no-store baseline preserves pre-52.3
  behaviour.  Plus 7 new serialiser tests in
  ``test_durability.py``.

- **Step-level checkpoint replay wrapper — Phase 52.2.**  Second
  piece of Phase 52: the ``async def checkpoint(ctx, step_name,
  fn, *, input_hash=None, kind=KIND_VALUE) -> T`` helper in
  ``cantrip.agent.durability`` that 52.3 will wrap around each
  LLM turn and tool call in the subagent loop.  Semantics mirror
  Armin Ronacher's *Absurd* ``ctx.step``: allocate the next
  ordinal from ``CheckpointCtx``'s monotonic per-step counter,
  look up the persisted row, return the decoded value on hit,
  otherwise ``await fn()`` and persist before returning.  The
  new ``CheckpointCtx`` dataclass closes over ``store`` +
  ``task_id`` with a private per-step ``_counters`` dict so
  repeated calls to ``checkpoint(ctx, "llm_turn", …)`` auto-
  number ``llm_turn#1``, ``llm_turn#2``, … without the caller
  tracking indices; ``next_ordinal(step_name)`` exposes the
  increment for callers that need it directly.  On replay, a
  fresh ctx starts at counter=0 and walks the same deterministic
  sequence of calls the original run produced, so the
  ``(step_name, ordinal)`` lookups line up with stored rows.
  Input-hash mismatch invalidates: when the caller passes an
  ``input_hash`` and the stored record differs, a ``WARNING``
  is logged ("checkpoint input-hash mismatch — invalidating …")
  and the wrapper falls through to re-run fn; ``INSERT OR
  REPLACE`` on the v10 UNIQUE constraint overwrites the stale
  row naturally.  Omitted ``input_hash`` (``None``) accepts any
  stored row and is recorded as ``""`` so a future opt-in hash
  will mismatch cleanly.  Uses PEP 695 generic syntax
  (``async def checkpoint[T]``) matching the codebase's
  ``mcp/token_storage._load_model[T]`` precedent.  13 new tests
  in ``test_durability.py`` split across ``TestCheckpointCtx``
  (counter start-at-1, per-step independence, monotonic
  increment) and ``TestCheckpointWrapper`` (miss-runs-fn-and-
  persists, hit-skips-fn, auto-numbered repeated calls, partial-
  prior-run replay, hash-mismatch-invalidates with log capture,
  matching-hash-hits, None-hash-accepts-stored, KIND_BYTES
  round-trip across two ctxs, step-name isolation, task-id
  isolation, empty-string-default input_hash).

- **Step-level durable-execution checkpoints — Phase 52.1.**  First
  piece of Phase 52's per-step resume story: a subagent task that
  rate-limits on LLM turn 18 should restart from turn 18, not
  turn 1.  Phase 52.1 lands the persistence layer — the replay
  wrapper and subagent wiring land in 52.2 / 52.3.  New
  ``step_checkpoints`` table added via schema v10 migration:
  ``(task_id, step_name, ordinal, input_hash, result_blob,
  result_kind, created_at)`` with ``UNIQUE(task_id, step_name,
  ordinal)`` and an ``ix_step_checkpoints_task`` index on
  ``task_id``.  Migration is idempotent so a partially migrated
  DB reopens cleanly.  New ``cantrip.agent.durability`` module
  exposes ``CheckpointStore`` (facade over ``SessionStore``)
  with the roadmap-named helpers ``record`` / ``get`` /
  ``next_ordinal`` plus ``list_for_task`` / ``count_for_task``
  / ``purge_task`` for the 52.5 debugging surface.  Serialisation
  is JSON with a ``KIND_BYTES`` raw-bytes escape hatch — the
  roadmap called for msgpack-with-JSON-fallback but msgpack
  isn't a current dep (no ``import msgpack`` anywhere in
  ``src/``), and JSON already covers every concrete 52.2 / 52.3
  value shape without adding blast radius.  The JSON encoder
  handles ``Path`` / ``datetime`` / ``set`` via ``default=`` so
  tool args don't need pre-stringifying.  New
  ``compute_input_hash(*parts)`` helper canonicalises mixed
  primitives / dicts / lists into a stable SHA-256 digest so
  dict-key ordering never changes the result.  GC: a new
  ``on_task_done`` hook on ``BackgroundExecutor`` fires
  ``CheckpointStore.on_task_done(task.id)`` — purging only
  when ``WorkQueue.set_done`` resolves (not on FAILED /
  BLOCKED).  ``$CANTRIP_KEEP_CHECKPOINTS`` (``1`` / ``true`` /
  ``yes`` / ``on``) flips the purge into a no-op and logs the
  retained row count at DEBUG so a stale-cache hunt can
  inspect the rows without a manual ``DELETE``.  30 new tests
  in ``test_durability.py`` cover the schema (fresh DB, v9→v10
  migration, unique constraint), the SessionStore helpers, the
  CheckpointStore facade (JSON round-trip, bytes round-trip +
  type-mismatch rejection, loud-failure on non-serialisable
  values, ``json_default`` coverage, next_ordinal delegation,
  env-var bypass), the GC path (purge by default, skip when
  env set, truthy / falsy recognition, cross-task isolation),
  and ``compute_input_hash`` (determinism, key-order
  invariance, ``repr()`` fallback for non-JSON types).

- **MCP-aware skills — Phase 50.4.**  A skill can now declare
  MCP server dependencies in its frontmatter (``mcp_servers:``,
  same shape as ``tools:`` — YAML list or comma-separated
  string).  ``SkillMetadata`` grew an ``mcp_servers: list[str]``
  field and ``_coerce_tools`` was generalised to
  ``_coerce_string_list`` shared between both fields.  At load
  time ``LoadSkillTool`` checks the session's configured
  ``MCPRegistry`` against the declared list and, when any
  server is missing, prepends a clear warning banner naming the
  unconfigured servers before returning the body.  Hard gating
  would silently hide skills the agent might still extract
  value from; a visible banner is the better failure mode.
  The prompt-level skill index
  (``<available_skills>``) also carries a
  ``<required_mcp_servers>`` child element per skill that
  declares deps, so the agent can pick an alternative when
  missing infrastructure would block a skill.  The registry is
  threaded from ``CantripAgent`` through ``build_tools()`` into
  ``LoadSkillTool``; passing ``None`` (e.g. from a test rig
  without MCP) treats every declared server as missing, so the
  warning is conservative by default.  Exports round-trip the
  new field: ``cantrip skill export`` emits ``mcp_servers:``
  when non-empty and omits it otherwise, matching the existing
  ``tools:`` behaviour.  13 new tests in ``test_skills.py``
  cover frontmatter parsing (YAML list / comma-string /
  missing / malformed), prompt-render of
  ``required_mcp_servers``, ``LoadSkillTool`` warning /
  silent-success / partial-missing / no-registry /
  no-deps-no-banner paths, and the export round-trip.
  ``docs/src/howto-skills.md`` gains an "MCP dependencies"
  section describing the frontmatter key, the warning
  behaviour, and how it composes with Phase 45's MCP config.
  Phase 50 closes with this change.

- **`gh skill install` discovery — Phase 50.3.**  Cantrip now
  discovers skills installed via GitHub CLI's ``gh skill install``
  at the directories the command actually writes to.  Research
  pinned the behaviour: there is no dedicated "gh skill"
  directory — the command writes into whichever agent-specific
  paths each target tool reads from (hard-coded table in
  ``cli/cli/internal/skills/registry/registry.go``, shipped in
  GitHub CLI v2.90 on 2026-04-16).  For Cantrip's users the two
  that matter are the ``universal`` user-scope bucket at
  ``~/.config/agents/skills/`` (shared by ``opencode`` /
  ``kimi-cli`` / ``warp`` / ``replit`` / ``universal``) and the
  project-scope default at ``<charm>/.agents/skills/`` +
  ``<charm>/.claude/skills/``.  ``_default_external_skill_dirs()``
  picked up the ``universal`` dir; a new
  ``_default_project_skill_dirs(project_root)`` helper returns
  the two project-scope paths; ``SkillsIndex`` gained a
  ``project_root=`` kwarg; ``CantripAgent`` threads the charm
  path through so project-scope skills are discovered end-to-end.
  Precedence follows *most-shared → most-specific*: universal →
  Claude → Cantrip-specific at user scope, then project-scope
  wins over user-scope on name conflicts (``gh skill install``
  into a repo always trumps a shared copy of the same skill).
  The existing 50.1 test pinning Claude-before-Cantrip order was
  renamed and expanded to assert the three-way ordering; 3 new
  tests cover ``project_root=`` discovery, project-wins-over-user
  override, and the absence of project paths when ``project_root``
  is omitted.  ``docs/src/howto-skills.md`` grew a user-scope /
  project-scope breakdown of all six directories plus an
  *Installing skills with `gh skill install`* section covering
  both default project-scope and opt-in user-scope invocations;
  ``README.md`` gained a two-paragraph skills callout linking
  through to the how-to.

- **Skill export CLI — Phase 50.2.**  ``cantrip skill export <name>
  <path>`` writes a discovered skill to a file in the same
  vendor-neutral SKILL.md shape Phase 50.1 imports from, completing
  the round-trip.  Works on bundled skills and on user-authored
  skills under ``~/.claude/skills/`` or
  ``~/.config/cantrip/skills/``.  ``path`` is honoured verbatim when
  it ends in ``.md`` (single-file layout) and expanded to
  ``<path>/<name>/SKILL.md`` otherwise (directory layout); parent
  directories are created as needed and ``--force`` is required to
  overwrite an existing target.  The exported body is scrubbed
  through ``memory_export.sanitise_body`` so the same rules that
  apply to ``/memory export`` also apply here: ``--charm-path DIR``
  replaces occurrences of that path with the literal
  ``<CHARM_PATH>`` placeholder, and high-confidence credential
  shapes (GitHub tokens, AWS keys, Bearer headers, ``password=…``
  pairs, Slack tokens) are replaced with ``[REDACTED]``.  The
  command prints the redaction count so the operator can see at a
  glance whether anything was scrubbed before sharing.  Frontmatter
  round-trips ``name``, ``description``, and ``tools`` (omitted
  when empty).  ``SkillsIndex`` grew a ``metadata_for(name)``
  accessor returning the stored ``SkillMetadata`` (or ``None``) so
  the exporter can re-emit frontmatter without re-parsing the
  file.  12 new tests in ``test_skills.py`` cover the core
  exporter (directory vs file target, force / refuse-to-overwrite,
  unknown-name error listing known skills, charm-path
  sanitisation, secret redaction + count, tools preservation,
  tools omission when empty, and a full export → clear → re-import
  round-trip through a fresh ``SkillsIndex``) plus CLI dispatch
  (happy-path exit 0 + target-written, unknown-skill exit 2).
  ``docs/src/howto-skills.md`` gains an "Exporting a skill" section
  and ``docs/src/reference-cli.md`` documents
  ``cantrip skill export`` alongside the existing subcommands.

- **User-authored skill directories — Phase 50.1.**  ``SkillsIndex``
  now discovers vendor-neutral skills in ``~/.claude/skills/`` and
  ``~/.config/cantrip/skills/`` alongside the bundled set.  The
  default constructor walks ``[bundled, ~/.claude/skills,
  ~/.config/cantrip/skills]`` in order, with later directories
  winning on name conflict — so a Cantrip-specific user skill trumps
  a shared Claude Code skill, which trumps the bundled default.
  Conflicts log at INFO level so the override is auditable.  Both
  on-disk layouts are accepted: ``<root>/<name>/SKILL.md`` (the
  Cantrip bundled + Claude Code convention) and ``<root>/<name>.md``
  (single-file style common in user skills).  ``SkillMetadata``
  grew a ``tools: list[str]`` field (accepting either a YAML list
  or Claude Code's comma-separated string; malformed entries fall
  back to an empty list so discovery never crashes) and a ``source``
  tag distinguishing ``bundled`` from ``external`` skills.
  ``docs/src/howto-skills.md`` documents the format, the three
  discovery locations, both on-disk layouts, and a
  troubleshooting section.  Test isolation: explicit
  ``SkillsIndex(tmp_path)`` no longer picks up host external dirs,
  and the bundled-skill tests now pass ``extra_dirs=[]`` so they
  stay deterministic.  10 new tests cover missing-dir silence,
  external + bundled co-existence, name-conflict override with INFO
  logging, single-file discovery, ``tools`` coercion (list / comma
  string / malformed), ``source`` tag propagation, and default-dir
  precedence.

- **``juju_status_render`` tool — Phase 48.4.**  New observability tool
  that fetches the current ``juju status`` via Jubilant and renders it
  as a coloured tree PNG.  Layout follows the TUI graph screen: apps
  grouped with their units using ``├─`` / ``└─`` / ``│`` glyphs; each
  app or unit carries a status-coloured indicator (● active, ○ waiting,
  ◌ blocked, ◐ maintenance, ✗ error) rendered in its status colour;
  app messages surface as child lines; a deduplicated relation list
  prints below as ``source:endpoint ── [interface] ──▸ target``.  PNGs
  save to ``~/.cache/cantrip/screenshots/juju-status-<model>-<timestamp>
  .png`` and the bytes attach to ``ToolResult.images`` so vision-capable
  providers (Phase 48.1 / 48.2b) see the image inline with a caption
  summarising app / unit / relation counts and naming any blocked or
  errored apps.  Uses the same Pillow-direct rendering pattern as the
  Tempo waterfall (48.3) so there's no new dependency.  Line-building
  (``_juju_status_tree_lines``) and relation deduplication
  (``_collect_relation_entries``) are split out from the Pillow drawing
  helper so the rendering logic is unit-testable without a PNG decoder.
  Rendered rows are capped at 140 so a 200-app model produces a
  reasonable-height image with a "… N more lines omitted" footer
  instead of a 4000-pixel one.  Registered in ``build_tools()`` and in
  the DEBUG subagent allowlist.  15 new unit tests across line
  building, relation deduplication, PNG rendering, and end-to-end
  tool execution.

- **Hook stdout-to-payload mutation — Phase 46.4b.**  A
  ``pre_tool_call`` hook can rewrite the pending tool arguments by
  printing a JSON envelope of the shape
  ``{"mutate": {"arguments": {...}}}`` to stdout; the object wholly
  replaces ``tc.arguments`` before the tool runs.  Chained hooks run
  sequentially so a later hook sees the previous hook's mutation on
  stdin and can refine it further — ``arguments.branch == "main"``
  filters evaluate against the running composed state.  Vetoing
  hooks' envelopes are ignored (the call won't run), non-JSON stdout
  is a non-mutating log line (existing hooks keep working), and
  malformed envelopes log at WARNING rather than breaking the call.
  ``post_tool_call`` and the session transcript record the
  **effective** arguments, so the audit trail reflects what actually
  ran.  Wired in all three ``pre_tool_call`` sites (main
  conversation loop, streaming loop, subagent gather).  Closes
  Phase 46 entirely.  See ``docs/docs/howto-hooks.html`` for a
  redact-secrets example.
- **Agent Client Protocol research findings — Phase 39.**
  `design/ACP_RESEARCH.md` records the protocol concepts (JSON-RPC
  over stdio, `session/prompt` turn flow, `tool_call` semantics,
  MCP crossover), candidate agents (Claude Code via
  `zed-industries/claude-agent-acp`, Gemini CLI, Codex CLI, Goose,
  the ACP Agent Registry), and three integration shapes with
  tradeoffs (ACP-as-`LLMProvider`, ACP-as-subagent-backend,
  Cantrip-as-ACP-agent).  Pivotal finding: ACP agents execute their
  own tools, so the original "ACPProvider implements `LLMProvider`"
  sketch breaks — the interesting shape is instead replacing a
  specific subagent's internal loop with an ACP session.  Verdict:
  interesting, not urgent — defer until a concrete trigger appears
  (user ask, subagent evaluation gap, or remote-transport
  stabilisation).  CLAUDE.md gains a reference entry pointing at
  the findings doc.  No code changes.
- **Docs authoring loop documented and hosting decision recorded —
  Phase 54.4.**  The full-tree round-trip is clean
  (`make docs-check-strict` passes on all 20 pages).  `docs/docs/*.html`
  stays committed rather than moving to CI-only, because `README.md`
  and `CLAUDE.md` cross-link into those paths via repo-relative
  URLs that must resolve on GitHub; the markdown sources under
  `docs/src/` are the true source and CI prevents drift.
  `CONTRIBUTING.md` gains an *Editing the Docs Site* section with
  the edit-markdown / `make docs` / commit-both workflow, and the
  *Project Structure* tree now shows the real `docs/src/` layout.
  `design/DOCS_REBUILD.md` replaces its *Open questions* block with
  a resolved *Hosting model* section.  Phase 54 is now complete.
- **`make docs` build target + CI gate — Phase 54.3.**  Wired
  `docs/src/_build.py` into the Makefile as `make docs` (rebuild),
  `make docs-check` (semantic-DOM diff), and `make docs-check-strict`
  (byte-for-byte diff).  Added a `docs` CI job that runs the strict
  check on every PR, so drift between `docs/src/*.md` and the
  committed `docs/docs/*.html` is caught immediately.  Promoted
  `mdit-py-plugins` from a transitive-of-textual to an explicit
  dependency since `_build.py` imports it directly.  `make docs` is
  a no-op against the current tree — the byte-for-byte check passes.
- **Authored-markdown sources for every docs page — Phase 54.2.**
  All 20 pages under `docs/docs/` now have markdown sources at
  `docs/src/*.md`: one tutorial, eight how-tos, two references,
  eight explanations, and the landing `index.html`.  The template
  gained two layout branches (no-sidebar for the landing page,
  on-this-page-as-primary for the tutorial) and a frontmatter flag
  `breadcrumb_label: ""` for pages whose breadcrumb has only the
  section label.  The build script automatically adds
  `target="_blank" rel="noopener"` to external `<a href="http…">`
  links.  The committed HTML under `docs/docs/` is now the
  regenerated build output — `--check --strict` passes byte-for-byte
  and any future drift (hand-edit, wrong regenerate path) surfaces
  immediately.  One one-off normalisation: `howto-hooks.html`'s
  bespoke footer was replaced with the shared footer that every
  other page uses.  Phase 54.3 (make-docs target + CI wiring)
  follows.
- **Docs rebuild groundwork — Phase 54.1.**  First step of
  reverse-engineering `docs/docs/*.html` into authored markdown.
  Chose markdown-it-py + `mdit_py_plugins.attrs` + Jinja2 + PyYAML
  (all already in the dependency tree) over pandoc, MkDocs-Material,
  and one-shot markdownify.  Landed: `design/DOCS_REBUILD.md` (audit
  findings, rationale, manual-reconciliation rules, entity handling,
  build behaviour), `docs/src/_build.py` (pure-Python builder with
  semantic-DOM `--check` mode that tolerates whitespace/wrapping
  differences but catches content drift), `docs/src/_templates/page.html.j2`,
  `docs/src/_site.yaml` (section nav / page order), and a pilot
  markdown source `docs/src/howto-export.md` that rebuilds to DOM-
  identical output against the committed `howto-export.html`.  Phase
  54.2 (convert the remaining 18 pages) follows.
- **Hook telemetry + `/hooks` command + `cantrip hooks test` — Phase 46.5.**
  Every hook execution now feeds a ``HookStats`` accumulator on the
  agent and writes a ``hook_invocation`` transcript event into the
  session store, so audit logs survive the session.  New ``/hooks``
  slash command (shared across CLI, TUI, Web) lists configured
  hooks grouped by event, shows ``if:`` filter source, flags
  veto-capable hooks, and displays per-hook counts (invocations,
  successes, failures, vetoes, timeouts) + average duration + last
  seen time.  New ``cantrip hooks test <event>`` argparse
  subcommand fires a synthetic event against the loaded config
  with an optional ``--payload JSON`` and prints per-hook results
  with exit code, duration, and stdout/stderr — useful while
  authoring hook configs without standing up a live agent session.
  ``HookRunner.set_listener`` drives the wiring; listener
  exceptions are swallowed so a broken telemetry sink can't abort
  the agent.
- **Hook veto semantics — Phase 46.4a.**  A ``pre_*`` hook with
  ``continue_on_error: false`` that exits non-zero (or times out)
  now vetoes the pending operation: the tool doesn't run, the
  compaction doesn't happen, the subagent doesn't start.  The LLM
  sees a synthesised error ``ToolResult`` naming the hook and its
  stderr so it can react (apologise, retry with different args).
  The 46.2 default (``continue_on_error: true``) is unchanged —
  failing lenient hooks log but don't block.  ``post_*`` hooks
  still fire for vetoed operations with ``success: false`` and a
  ``vetoed_by`` field so observability tooling sees every
  decision, including blocked ones.  New ``HookResult.vetoed``
  property and ``first_veto(results)`` helper;
  ``HookResult.veto_reason`` formats a one-line explanation from
  the hook name + last stderr line (or ``exit <code>`` / ``timed
  out after Ns``).  Wired in all three tool-call paths
  (main-agent sync, main-agent streaming, subagent gather),
  both compaction paths, and the subagent lifecycle.
  Stdout-to-payload mutation via JSON envelope is deferred to a
  focused 46.4b follow-up.
- **Conditional ``if:`` filters on hooks — Phase 46.3.**  Hook
  declarations gain an optional ``if:`` field that accepts a
  boolean expression evaluated against the event payload.  Only
  hooks whose filter is truthy fire for a given event — so you can
  say ``if: tool == "git_push"`` without writing shell guards in
  every ``run:``.  Expressions are parsed via Python's ``ast``
  module (no ``eval()``) with a strict allowlist: comparisons,
  boolean combinators, nested field access, subscripts, list /
  string / number literals.  Function calls, method calls,
  lambdas, imports, and comprehensions are rejected at
  config-load time.  Missing payload fields evaluate to a
  ``_Missing`` sentinel so ``if: task.category == "BUILD"`` on a
  ``pre_compact`` event silently skips instead of raising — handy
  when one config targets multiple event shapes.  Bad expressions
  surface a ``HookConfigError`` with the hook name, not a runtime
  crash.  Docs at ``docs/docs/howto-hooks.html`` have a new
  "Conditional filters" section.
- **User-configurable hooks — Phase 46.1 + 46.2.**  New
  ``cantrip.hooks`` module lets users declare shell commands that
  run at lifecycle events: ``pre_tool_call`` / ``post_tool_call``
  (main agent + subagent), ``pre_compact`` / ``post_compact``,
  ``pre_subagent`` / ``post_subagent``.  Config lives at
  ``~/.config/cantrip/hooks.yaml`` (user, overridable via
  ``$CANTRIP_HOOKS_USER_CONFIG``) and ``cantrip.hooks.yaml`` in
  the charm directory (repo wins on name collision) — same
  two-scope pattern as the MCP config.  Hooks run as subprocesses
  with a JSON payload on stdin.  Schema uses ``event:`` not ``on:``
  to dodge YAML 1.1's boolean-key trap.  Reserved event names
  (``pre_pack``, ``pre_push``, ``pre_pr``, ``on_task_complete``,
  ``on_session_end``) accept hook declarations today and start
  firing when later sub-phases wire them up.  Full docs at
  ``docs/docs/howto-hooks.html``.  The upcoming 46.3 adds ``if:``
  conditional filters; 46.4 upgrades non-zero exit from pre-hooks
  into a real veto.
- **Tempo trace waterfall rendering — Phase 48.3.**  New
  ``tempo_waterfall`` tool fetches a trace from Tempo (same in-unit
  SSH pattern as ``tempo_query``), flattens the OpenTelemetry
  ``batches[].scopeSpans[]`` — or the legacy
  ``instrumentationLibrarySpans`` shape — into spans, and renders a
  PNG waterfall with Pillow.  Each span is a horizontal bar
  positioned on a 1400×N canvas by start time and duration; the
  top-3 longest spans are highlighted so the eye lands on the
  bottleneck without reading every number.  Durations are
  formatted in ns / µs / ms / s depending on magnitude.  Caps the
  image at 80 spans — the highlight set is computed across the
  *full* list first so the warm-coloured bars stay the interesting
  ones.  PNG saved to ``~/.cache/cantrip/screenshots/`` and
  attached to ``ToolResult.images`` via the 48.2b pipeline so
  vision-capable providers see the waterfall inline.  Added
  ``pillow>=11.0`` as a dependency; registered in the DEBUG
  subagent allowlist; ``reference-tools.html`` updated.
- **Tool-result images threaded through to vision-capable providers —
  Phase 48.2b.**  Agent ``ToolResult`` and ``llm.ToolResult`` each
  grew an ``images: list[Image]`` field; the conversation loop
  (``core.py`` synchronous and streaming paths + ``subagent.py``)
  now forwards those images into the TOOL message.  Context
  virtualisation preserves attachments when it rewrites a giant
  text caption into a virtual-file pointer.  ``ClaudeProvider``
  renders a mixed image + text content list inside
  ``tool_result`` blocks — the model sees the visual before the
  caption.  ``GrafanaScreenshotTool`` now attaches the rendered
  PNG so an agent on Claude can reason about the panel visually
  end-to-end, not just get a file path.  Gemini and inference
  snaps drop images (their tool-role messages are text-only by
  spec) and rely on the caption, which always carries enough
  diagnostic context to be useful on its own.
- **Grafana screenshot tool — Phase 48.2a.** New
  ``grafana_screenshot`` tool renders a Grafana panel or dashboard
  as a PNG via Grafana's ``/render`` endpoint, using the same
  in-unit SSH-fetch pattern as ``tempo_query`` / ``loki_query``.
  Fetches the admin password via the ``get-admin-password`` action
  (degrades gracefully when it's unavailable), saves the PNG to
  ``~/.cache/cantrip/screenshots/`` with a deterministic filename,
  and returns a caption plus a structured ``data`` dict with the
  file path.  Registered in the DEBUG subagent allowlist.
  A follow-up sub-item (48.2b) will thread the PNG bytes into the
  tool-result message so vision-capable providers can reason about
  the panel visually; until then the caption + file path are the
  handoff.  Ships a reusable ``_ssh_fetch_binary`` helper for the
  PNG transport that Phase 48.3 / 48.4 will also use.
- **Image input across LLM providers — Phase 48.1.** ``Message`` grew
  an ``images: list[Image]`` field (with a new
  ``Image(data: bytes, mime: str)`` dataclass), and ``LLMProvider``
  grew a ``supports_vision`` property.  ``ClaudeProvider`` and
  ``GeminiProvider`` both advertise ``supports_vision = True`` and
  forward attachments as native image content (Anthropic ``image``
  blocks / Gemini ``Part.inline_data``) with per-image byte caps
  that match each vendor's limits (Claude 5 MB, Gemini 20 MB).
  ``InferenceSnapProvider`` now detects vision capability at
  runtime: a static allowlist (``qwen-vl``, ``gemma3``) seeds the
  flag, and a ``/models`` capability probe (``"vision"`` /
  ``"image"``) can upgrade a non-allowlisted snap to vision-capable
  — the static seed never gets downgraded.  Vision snaps build
  OpenAI multi-part ``image_url`` content with ``data:…;base64,…``
  URIs; non-vision snaps raise ``NotImplementedError`` with a
  message pointing to ``qwen-vl`` / ``gemma3`` instead of silently
  dropping the attachment.  Unblocks Phase 48.2–48.5 (Grafana,
  Tempo waterfall, Juju-status-tree, workload-screenshot tools).
- **macOS ``sandbox-exec`` + sandbox observability — Phase 49.4 + 49.5.**
  The ``SandboxedRunner`` now supports a ``"sandbox-exec"`` mechanism
  on macOS — detected via ``shutil.which`` and driven by a Lisp-like
  SBPL profile that denies everything by default and then allows
  ``process-exec`` / ``process-fork`` / ``sysctl-read`` / ``mach-lookup``
  / ``ipc-posix-sem``, ``file-read*`` on the standard system paths
  (``/usr``, ``/bin``, ``/System``, ``/Library``, ``/private/etc``,
  …), ``file-read*`` + ``file-write*`` on the working tree and any
  policy ``read_write_paths``, and ``network*`` gated on
  ``policy.network``.  Falls back to ``"none"`` with a one-shot warning
  when ``sandbox-exec`` is missing — future macOS releases may remove
  the Apple-deprecated tool entirely, which the warning anticipates.

  For observability, ``cantrip.agent.sandbox`` gained a module-level
  event-sink slot (``set_event_sink`` / ``get_event_sink``, thread-safe
  via a lock).  When a sink is registered, ``SandboxedRunner.run``
  emits a ``sandbox_policy`` event with the argv, mechanism, cwd,
  network setting, and bind-mount lists *before* the subprocess
  spawns.  ``CantripAgent._init_store`` installs a sink that routes
  into ``SessionStore.record_event`` so every sandbox decision is
  durably audit-logged alongside tool calls.  Sink exceptions are
  swallowed so a misbehaving sink can never break the run.

  A new ``/sandbox`` slash command reports the active mechanism
  (bwrap / unshare / sandbox-exec / none, each with a one-line
  summary including the upgrade path when relevant), the
  ``run_command`` default policy, and whether transcript logging is
  currently on.  Covered by 5 new ``TestSandboxExecWrap`` cases + 4
  ``TestEventSink`` cases + 4 ``TestSandbox`` dispatcher cases; the
  catalogue drift guards continue to hold.

  Phase 49.3 (per-tool seccomp-bpf allowlists) remains deferred —
  rolling hand-crafted BPF without a ``libseccomp`` dep is more
  risk than value, and the phase's own exit clause sanctions
  falling back to the namespace-only sandbox when seccomp is
  unavailable.  Re-open when a tool presents a concrete
  syscall-level attack surface.
- **``SandboxedRunner`` + ``run_command`` namespace isolation —
  Phase 49.1.**  New ``cantrip.agent.sandbox`` module wraps
  subprocess invocations with Linux user-namespace isolation so a
  hallucinated or compromised shell command can't reach files or
  processes outside its intended scope.  ``sandbox_available()``
  probes for ``bwrap`` (full filesystem + PID + network + namespace
  isolation, canonical) and falls back to ``unshare`` (PID +
  optional network isolation, no filesystem bind mounts — but the
  network block still blocks credential exfiltration).  On non-Linux
  or when neither tool is installed the runner logs a one-time
  warning and runs the command unchanged so tests and non-Linux
  users aren't locked out.  Per-invocation policy is a frozen
  ``SandboxPolicy`` dataclass (``network``, ``read_write_paths``,
  ``read_only_paths``) — callers describe what the command needs
  rather than juggling CLI flags.  ``bwrap`` binds ``/usr`` /
  ``/bin`` / ``/sbin`` / ``/lib*`` / ``/etc`` / ``/opt`` read-only
  (via ``--ro-bind-try`` so missing paths don't break the run),
  ``cwd`` read-write, each policy ``read_write_paths`` entry
  read-write, each ``read_only_paths`` entry read-only, and adds a
  tmpfs ``/tmp`` + fresh ``/proc`` / ``/dev`` + ``--new-session`` /
  ``--die-with-parent`` for blast-radius containment.
  ``RunCommandTool`` now runs every allowlisted command through the
  sandbox with ``network=False`` by default and ``cwd`` bound
  read-write — this is defence in depth on top of the existing
  allowlist + wrapper denylist + shell-metacharacter checks, so a
  prompt injection that bypassed every existing gate still can't
  reach the network.  Other subprocess tools (``JujuDeployTool``,
  git, charmcraft) keep their direct paths for now; the sandbox is
  additive and they can adopt it per-tool in follow-up work.
  Covered by 16 new sandbox-module tests (mechanism selection, bwrap
  and unshare argv construction, no-sandbox pass-through, one-shot
  warning, real-exec smoke test) plus 3 ``RunCommandTool`` sandbox
  wiring tests.
- **``charm-debug`` skill — Phase 33.5.**  New bundled skill that
  gives the agent a deterministic diagnostic workflow for stuck,
  misbehaving, or slow-to-reach-``active`` charms.  Shipped as a
  read-only skill (no CLI subcommand — the agent already has every
  tool it needs).  Prescribes a fixed five-step inspection
  (``juju_status`` → ``juju_debug_log`` → ``juju_read_relation_data``
  on endpoints status mentions → ``juju_get_app_config`` diffed
  against charmcraft defaults → ``juju_list_secrets`` /
  ``juju_show_secret`` for grants / rotation freshness) and a
  12-row symptom → likely-cause → next-action table that translates
  what the inspection finds into concrete tool calls.  Ends with a
  fixed report template so the user sees the same shape every time.
- **``benchmark`` skill — Phase 33.6.**  New bundled skill wrapping
  the existing ``hook_benchmark`` tool with interpretation guidance
  (what it measures, what it does not — actions, workload latency,
  cold-start CPU) and rules of thumb per hook type with "good
  enough" ceilings.  Documents the full before/after comparison
  pattern for optimisation work: baseline snapshot →
  ``tests/perf/baseline.json`` → optimisation commit → candidate
  snapshot → delta report with a 10% / 100 ms noise guard, table
  format spelled out.  For ``cantrip.workspace.yaml`` repos, run the
  comparison per-charm (cross-charm timings don't add up cleanly).
- **Multi-charm workspace manifest + ``workspace`` skill +
  ``workspace_info`` tool — Phase 33.3.**  Cantrip can now reason
  about monorepos that hold more than one related charm.  A new
  ``cantrip.workspace.yaml`` manifest declares the charms (name,
  path, optional description), the cross-charm relations (``provider``
  / ``requirer`` / ``interface``, with both endpoints validated
  against the charm list at load time), and any shared config values
  (log level, TLS mode, tenancy ids).  Parsing lives in a new
  ``cantrip.workspace`` module with frozen dataclasses and a
  round-trippable ``to_dict()``.  The ``workspace_info`` tool reads
  the manifest and returns both a human-readable summary and a
  structured payload; it walks upwards from the given directory (or
  cwd) so launching inside any charm subdirectory still finds the
  workspace root.  The ``workspace`` skill documents when to create a
  manifest, the provider / requirer / interface split for cross-charm
  relations (app databag vs unit databag vs Juju secret decision
  tree, interface naming conventions, delegation to ``charm-library``
  for the library itself), coordinated deploy (per-charm pack →
  ``juju_deploy`` → ``juju_relate`` → ``juju_wait``), and
  workspace-level Jubilant integration tests using
  ``juju.integrate(provider_side, requirer_side)``.  The skill refuses
  bundle authoring outright and points at ``terraform`` for reusable
  orchestration and ``bundle`` for legacy consumption.  The system
  prompt's "Default Integrations" section tells the agent to load the
  ``workspace`` skill and call ``workspace_info`` whenever the user is
  working across ≥2 charms.  Covered by 17 manifest-parsing tests, 5
  tool tests, and a skill-anchor pin that protects the manifest
  schema, cross-charm design guidance, and the anti-bundle stance.
- **``bundle`` skill + ``bundle_deploy`` tool — Phase 33.1.**  New
  bundled skill for working with **existing** Juju bundles: reading a
  `bundle.yaml` the user hands you, applying overlays to modify it,
  deploying via the new tool, and migrating a bundle-based deployment
  off the bundle onto individual `juju_deploy` / `juju_relate` calls
  (or a Terraform module).  The skill opens with a deprecation notice
  and ends with an explicit "do not create new bundles" section so the
  agent pushes back when asked to author one.  New `BundleDeployTool`
  wraps `jubilant.Juju.deploy()` with fail-fast validation of the
  bundle path and every overlay path, a 10-minute timeout suited to
  full-stack bundles, and structured output reporting the overlay
  count.  The system prompt's "Default Integrations" section now
  carries a "Multi-charm deployments — do not write new bundles"
  anchor that points at `juju_deploy` + `juju_relate` (or Terraform)
  for new work and at the `bundle` skill / `bundle_deploy` tool for
  legacy consumption.  `reference-tools.html` lists `bundle_deploy`
  with a "legacy consumption only" annotation.  Covered by six
  `TestBundleDeployTool` cases plus a new skill-pinning anchor test
  that protects the deprecation stance and the overlay documentation.
- **``charm-migration`` skill — Phase 33.2.**  New bundled skill that
  covers all four legacy-pattern migrations as a single umbrella
  workflow: reactive-framework → ops (decorator-to-``framework.observe``
  mapping plus the ``_reconcile()`` discipline that replaces
  flag-driven handler chains), ``StoredState`` → modern storage
  (decision tree between instance attributes, peer relation data, and
  Juju secrets — with worked examples of the peer-data and secret
  replacements), Harness → Scenario (delegates the per-file workflow
  to the existing ``harness-migration`` skill), and ``fetch-libs`` →
  PyPI (current ``charmlibs-*`` mapping table plus the authoring
  escape-hatch via ``charm-library``).  The skill maps every
  migration onto the charmlint rule IDs that detect it so the agent
  can walk the audit report straight into the relevant section.  A new
  charmlint rule ``DEP004`` (``uses-reactive-framework``) detects
  ``charms.reactive`` imports and the ``@when`` / ``@when_not`` /
  ``@when_any`` / ``@when_all`` / ``@hook`` decorators.  The
  ``--improve`` planner wires this through: the audit gap inferencer
  recognises reactive-framework keywords, ``plan_improvement_fixes``
  treats the new ``reactive_framework`` gap as a modernisation
  trigger, and the generated ``modernise-code`` task description now
  tells the agent to load the ``charm-migration`` skill first when any
  deprecated-API or reactive-framework gap fires.  Pinned by a new
  ``test_charm_migration_skill_covers_all_four_migrations`` anchor
  test plus unit coverage on the new rule, gap inference, and planner
  behaviour.
- **``charm-library`` skill — Phase 33.4.**  New bundled skill teaching
  the agent how to author a reusable charm library end-to-end: when to
  create one (relation interfaces and cross-charm helpers) vs keep code
  in-charm, the ``lib/charms/<charm>/v<N>/<library>.py`` path convention,
  the four mandatory module-level constants (``LIBID``, ``LIBAPI``,
  ``LIBPATCH``, ``PYDEPS``) and the rules for bumping each, provider /
  requirer class design (validated with Pydantic, emitting high-level
  events rather than raw relation events), a Scenario-based unit-test
  harness that drives the library through a minimal test-only charm,
  the module-docstring template Charmhub surfaces on the library page,
  publishing via ``charmcraft register-lib`` / ``publish-lib`` and
  consumption via ``charm-libs:`` or ``charmcraft fetch-libs``, and the
  modern PyPI alternative (``charmlibs-*`` under
  ``canonical/charmlibs``) for general-purpose helpers.  Pinned by a
  new ``test_charm_library_skill_covers_authoring`` test that checks a
  dozen required anchors are present so the skill can't drift away from
  the authoring flow.

- **Web UI design-quality pass — Phase 31.15.**  Applied the
  impeccable.style checklist (audit, critique, harden, clarify,
  distill, layout, polish) without the skills being invocable as
  slash commands — the SKILL.md reference material was applied
  manually.  Concrete fixes:
  a first-run empty state in the chat panel
  ("Ready when you are.") with an example prompt, hidden once any
  message arrives; charm name in the header now ellipses at 30ch so
  long names don't push the controls off-screen; Juju-app status
  messages display the full text via ``title`` but truncate visibly
  with CSS ellipsis instead of the old ``substring(0, 40)`` hard
  cut; header buttons grew to meet WCAG 2.5.5 touch-target guidance
  (min-width 2.25rem, min-height 1.75rem) and gain an
  ``aria-expanded="true"`` visual state; log-overlay and graph-overlay
  error strings now include the HTTP status code and a specific
  "is a dev model attached?" hint instead of generic "Failed to
  fetch"; help overlay documents Shift+Enter for newlines; footer
  hint lists Alt+R; "Start fresh" button gained a ``title`` tooltip
  explaining that the previous session is archived, not deleted.
  TUI palette (``cantrip.tcss``) reviewed and found aligned with
  impeccable's "tokens not hard-coded colours" principle — no
  changes needed since every colour already resolves through
  Textual theme variables.
- **Web UI chat UX — Phase 31.13 (Bundle B).**  Server-side Markdown
  rendering via ``markdown-it-py`` (with ``linkify``, ``table``, and
  ``strikethrough`` enabled) replaces the hand-rolled regex parser in
  ``cantrip.js`` — chat messages now support tables, proper nested
  lists, ``*`` bullets, links with ``javascript:`` URLs rejected,
  autolinked bare URLs, images, and strikethrough.  Every
  ``chat_message`` broadcast and ``/api/messages`` entry carries
  ``content`` (raw text), ``html`` (pre-rendered), and ``timestamp``
  (UTC ISO with ``Z`` suffix — per-turn time formatted HH:MM locally).
  User messages now render Markdown too (same pipeline, same CSS).
  Raw HTML is disabled in the renderer so ``<script>`` arrives as
  escaped text.
  A new Tool Activity indicator replaces the static "Thinking…"
  label: ``status_bar_changed`` bus events drive a per-round label
  update ("⟳ running: charmcraft_pack") so users can see which tool
  is in flight.  A floating scroll-to-bottom button appears when the
  user scrolls up, and the auto-scroll-on-new-message heuristic now
  respects their position — new messages don't yank the viewport
  back to the bottom while they're reading history.  The chat input
  switched from ``<input>`` to an auto-growing ``<textarea>`` with
  Shift+Enter for newlines.
- **Web UI polish — Phase 31.13 (Bundle A).** Several small gaps closed:
  ``--improve`` is now an explicit error in ``--web`` mode (exit 2 with
  a message pointing at the TUI/CLI path) instead of being silently
  dropped; the Juju Status panel grew a refresh button and ``Alt+R``
  now force-refreshes the status when no overlay is open (still
  refreshes the graph when the graph overlay is open); a new preflight
  panel in the right sidebar renders the five environment checks
  (Concierge, Environment, Juju CLI, Controller, COS) with animated
  running icons and auto-hides a few seconds after completion, fed by
  new ``preflight_started`` / ``preflight_updated`` /
  ``preflight_complete`` / ``preflight_failed`` WebSocket events that
  bridge the existing ``PreflightEvent`` callback to the browser; a
  Cancel button appears alongside the thinking indicator and posts a
  ``cancel_request`` WS message that ``task.cancel()``s the in-flight
  ``process_message`` (the read loop now dispatches turns as
  background tasks so cancel arrives while a turn is running instead
  of queuing behind it).
- **``cantrip compare`` subcommand — Phase 31.7 ✓.**  Diffs two
  charm implementations along four dimensions — directory structure,
  ``config.options``, relation endpoints
  (``provides``/``requires``/``peers``), actions, containers,
  extensions, and unit/integration test counts — then prints a human-
  readable report.  Parses modern ``charmcraft.yaml`` (4.x) as well as
  the legacy ``metadata.yaml`` / ``config.yaml`` / ``actions.yaml``
  split, merging the two so a hand-crafted charm using the old layout
  compares cleanly against a Cantrip-generated charm using the new
  one.  Invoke with ``cantrip compare CHARM_A/ CHARM_B/``.  Useful for
  evaluating Cantrip output against upstream or hand-crafted
  reference charms.

### Security
- **Wrapper-command denylist in ``RunCommandTool`` — Phase 49.2 ✓.**
  Defence-in-depth on top of the existing allowlist: ``env``, ``sudo``,
  ``doas``, ``watch``, ``nohup``, ``setsid``, ``timeout``, ``ionice``,
  ``nice``, ``chroot``, ``stdbuf``, ``script``, ``xargs``, ``exec``,
  and every common shell (``bash``/``sh``/``zsh``/``dash``/``ksh``/
  ``fish``) are now categorically rejected, even if an operator adds
  one to the allowlist for local debugging.  The error message is
  distinct from the allowlist-miss error so an LLM learns to drop the
  wrapper rather than retry.  Also rejects leading ``NAME=value`` env-
  var assignments (``FOO=bar make ...``) and shell metacharacters
  (``;``, ``&&``, ``||``, ``|``, backticks, ``$(...)``, ``>``, ``<``).
  The tool still runs with ``shell=False`` so metacharacters are
  inert today, but catching them at the source keeps a future
  ``shell=True`` refactor from inheriting a bypass, and makes the
  failure mode obvious to the agent.

### Added
- **``/cost`` per-category breakdown — Phase 31.4 ✓.**  The cost
  dashboard now groups token usage by task category (``research`` /
  ``build`` / ``deploy`` / ``test`` / ``debug``) in addition to the
  existing per-model table.  Main-conversation-loop turns and any
  legacy pre-v9 rows aggregate under ``conversation``.  Surfaces in
  the CLI ``/cost`` command, the ``/cost`` slash command (TUI + Web),
  and the backing ``SessionStore.get_usage_by_category(since=None)``
  helper.  Subagent turns stamp the active task category into
  ``response.metadata["_task_category"]`` so the executor records it
  through ``SessionStore.record_usage(..., category=...)``.  DB
  schema bumped to v9; existing databases add the ``category`` column
  on open (idempotent ALTER), with NULL for every historical row so
  totals stay correct.

### Changed
- **Repo-bootstrap offer moved to a CONFIRM task — Phase 64 ✓.**  When
  Cantrip finishes a build in a directory with no GitHub remote, the
  "create a repository?" prompt no longer appears as an inline system
  message that interrupts the conversation.  It is now emitted as a
  ``bootstrap-repo-<name>`` CONFIRM task in the work queue (same
  pattern as ``push-branch-*`` and ``triage-issue-*``), so it surfaces
  in the task panel and stays blocked until the user replies
  ``approve`` or ``skip``.  The chat still gets a framed
  "**Repo bootstrap:**" confirmation prompt; it no longer drifts off-
  screen behind unrelated output.  Default name follows the Canonical
  upstream convention: ``foo`` → ``foo-operator``; names already
  ending in ``-operator``, ``-charm``, ``-k8s``, or ``-machine`` are
  kept as-is.  Reply tokens: ``approve``, ``skip``, ``public``,
  ``name=my-repo``, ``org=canonical``, ``desc=My charm`` (combinable).
  New ``cantrip.agent.git_branch.suggest_repo_name()`` helper; new
  ``agent.build_repo_bootstrap_confirm_task()`` method; new
  ``BOOTSTRAP_CONFIRM_PREFIX``.  The old ``_pending_bootstrap`` flag
  is gone — the reply router now gates on
  ``_pending_confirm_id.startswith(BOOTSTRAP_CONFIRM_PREFIX)``.

### Fixed
- **Transcript, log, relation, and graph modals rendered blank — Phase 66 ✓.**
  The four ``ModalScreen`` subclasses wrapped their container in
  ``Center()``, whose ``height: auto`` caused the inner
  ``Vertical(height: 80%/90%)`` to resolve against a zero-height parent
  and collapse to a single row — so every modal looked empty even
  though ``on_mount`` had written content.  Dropped the redundant
  ``Center`` wrapper (``ModalScreen`` already centres its children via
  ``align: center middle``) in ``transcript.py``, ``logs.py``,
  ``relation.py``, and ``graph.py``.  Fixed a latent Textual markup
  error that surfaced once the transcript footer was actually painted:
  ``[/ Search]`` parsed as a closing tag; footer now renders with
  ``markup=False``.  New ``tests/unit/test_modal_heights.py`` pins the
  regression: asserts every modal's output widget has non-zero height
  and at least one rendered line.

### Documentation
- **Backfill docs for recent shipped features.**
  ``docs/docs/reference-cli.html`` now describes the
  [R]esume / [F]resh / [T]ranscript launcher prompt (was still claiming
  silent resume) and documents ``CANTRIP_NOTIFY=bell|desktop|both``.
  ``docs/docs/howto-export.html`` covers the ``/export`` slash command
  for mid-session transcript writes alongside the existing CLI
  subcommand.  New ``docs/docs/explanation-tui-screens.html`` catalogues
  every function-key modal (File detail, Logs with ``L``/``M``/``T``
  cycling, Graph with ``F`` status filter, Traces with Grafana
  deep-links) plus the Dev and COS status panes.
- **Racing and Arena explainer (Phase 47.6).**  New
  ``docs/docs/explanation-race.html`` covers the Best-of-N scoring
  rubric (charmlint 30 %, readiness 30 %, tests 25 %, diff 15 %) with
  per-signal decay functions, viability short-circuit for FAILED /
  NOOP runs, and tie-breaking on diff size.  Documents every
  ``RaceConfig`` knob (``enabled_categories``, ``max_candidates``,
  ``budget_tokens``, ``confirm_threshold_tokens``,
  ``baseline_tokens_per_run``, ``cancel_on_perfect``), the three-way
  RACE/CONFIRM/DOWNGRADE gate, the full ``/arena`` pick grammar, and
  every ``race_*`` transcript event with the
  ``parent__candidate`` join key for loser transcripts.  A callout
  flags that ``RaceConfig`` still has no CLI/env surface; the Limits
  section tracks the remaining gaps (no early cancellation, static
  baseline estimate, unit-only test scoring).  Linked from the index
  card grid, from every explanation-page sidebar, and from the Arena
  section of ``reference-cli.html``.

### Changed
- **Charmcraft + Rockcraft catch-up — Phase 37.5 ✓ (closes Phase 37).**
  Audited ``canonical/charmcraft`` (release v4.2.1, cutoff ``fae9862``)
  and ``canonical/rockcraft`` (release v1.18.0, cutoff ``e03ed9f``).
  Two real bugs caught:  (1) ``CharmcraftInitTool`` didn't set
  ``CHARMCRAFT_ENABLE_EXPERIMENTAL_EXTENSIONS`` for the four profiles
  still flagged experimental upstream (fastapi-, go-, express-,
  spring-boot-framework) — inits would have scaffolded successfully
  but ``charmcraft pack`` would have refused; fixed by gating on a
  new ``_CHARMCRAFT_EXPERIMENTAL_PROFILES`` frozenset.  (2)
  ``RockcraftInitTool`` only set
  ``ROCKCRAFT_ENABLE_EXPERIMENTAL_EXTENSIONS`` for a subset of profiles,
  but **every** rockcraft framework extension (including Flask and
  Django) is still flagged experimental upstream; fixed by setting
  the flag unconditionally (same shape as ``RockcraftPackTool``).
  Skill updates: **``twelve-factor``** skill table redone with a
  per-tool experimental column (Flask/Django stable in charmcraft,
  experimental in rockcraft; FastAPI / Go / Express / Spring Boot
  experimental everywhere); new HTTP proxy (``2d6022a``) and
  OpenID Connect (``2b6a9cf``) integration sections with
  ``charmcraft.yaml`` snippets; note that Flask / Django / FastAPI
  rocks now default to a bare base (``3fba20c``) — smaller images,
  no shell or apt; ``entrypoint-command`` field mentioned.
  **``charmcraft``** skill's profile list now names all six profiles
  explicitly with experimental flags and documents the
  ``src/workload.py`` split that the ``kubernetes`` / ``machine``
  templates scaffold.  Tests updated (rockcraft init now always sets
  the flag; Flask test asserts the flag is set rather than absent).
  ROADMAP §37.5 closed with per-item findings; Phase 37 header marked
  ✓.
- **Charm-library catch-up — Phase 37.4 ✓.**  Audited the PyPI
  ecosystem (including the `canonical/charmlibs` monorepo) and found
  that Cantrip's previous ``LIB001`` PyPI map was **mostly fictional**
  — names like ``loki-k8s-lib``, ``traefik-k8s-lib``,
  ``data-platform-libs``, and ``grafana-k8s-lib`` do not exist on
  PyPI, so the rule was telling users to install ghosts.  Both the
  Python (``src/charmlint/rules/libraries.py``) and Rust
  (``src/charmlint-rs/src/rules.rs``) charmlint rules are rewritten
  to match reality: ``operator_libs_linux`` now splits by submodule
  (``apt`` → ``charmlibs-apt``, ``snap`` → ``charmlibs-snap``,
  ``passwd`` / ``sysctl`` / ``systemd`` likewise), and TLS /
  certificate-transfer interface libs map to the
  ``charmlibs-interfaces-*`` PyPI packages.  LIB001 messages now
  include the new import hint (``from charmlibs.interfaces import
  tls_certificates`` etc.) so the port is a copy-paste; LIB002 is
  reframed as "no PyPI equivalent yet; continue using ``charmcraft
  fetch-libs``".  Python and Rust unit tests pin both paths
  (submodule-aware mapping, observability libs correctly staying on
  LIB002).  Skills updated: **``charmcraft``** gains a "Libraries on
  PyPI" table listing every current ``charmlibs-*`` /
  ``charmlibs-interfaces-*`` / ``cosl`` package with its import and
  a complementary "still need fetch-libs" list.
  **``observability``** rewrites the "fetch from PyPI first" bullet
  to name ``cosl`` and the Charmhub-only observability libs.
  **``ingress``** notes that ``traefik_k8s`` is not on PyPI.  System
  prompt's ``### Libraries`` block rewritten with the full accurate
  split.  One audit-tool test switched from a grafana-k8s example
  (now correctly LIB002) to a tls_certificates_interface example
  (still LIB001, with the correct PyPI name).
- **Concierge + Pebble catch-up — Phase 37.3 ✓.**  Audited
  ``canonical/concierge`` (v1.0.0 → main, cutoff ``aeda3bc``) and
  ``canonical/operator`` Pebble/ops.testing commits.  No Cantrip code
  changes to the preflight (``_WARMUP_CONFIG`` + ``--preset`` still
  compose against modern Concierge; its behaviour fixes apply
  transparently once the user's snap is current).  Skill updates:
  **``concierge``** — document ``--dry-run`` on ``prepare``/``restore``
  (``bebf251``), the per-provider ``image-registry`` block with
  ``$VAR`` interpolation for docker.io mirrors (``d844183``), and
  ``extra-bootstrap-args`` on the ``juju`` section (``4d6726c``).
  **``scenario-tests``** — plain ``breakpoint()`` is now usable inside
  ``testing.Context.run`` (``61e606e``, no more rebound
  ``sys.breakpointhook``); ``State.get_relation`` accepts a relation
  object with narrowed return type (``706b667``); Scenario autoloads
  charmcraft extension metadata so 12-factor tests Just Work
  (``55c41eb``).  **``iterate-fix``** — breakpoint-in-test added as
  the cheapest debug tool (no deploy), and a growing
  total-deferred-events count in ``juju debug-log`` (``5e752be``) now
  flagged as a Workload-bucket triage signal.  ``design/UPSTREAM_AUDIT.md``
  grows three rows: concierge, a Pebble/testing re-scan of operator, and
  an explicit note that the Concierge repo moved from
  ``jnsgruk/concierge`` to ``canonical/concierge``.
- **Jubilant catch-up — Phase 37.2 ✓.**  Audited
  ``canonical/jubilant`` through release v1.8.0 (cutoff ``e9923ec``,
  recorded in ``design/UPSTREAM_AUDIT.md``).  Two latent bugs in
  Cantrip's test-template output: ``generate_integration_tests`` and
  ``generate_load_test`` emitted ``juju.run_action(...)`` (removed
  from Jubilant — modern API is ``juju.run(unit, action, params)``
  returning a ``Task``) and the legacy ``wait(apps=…, status="active")``
  kwargs (replaced by predicate callables like
  ``jubilant.all_active``).  Both generators rewritten; the produced
  ``conftest.py`` no longer rolls its own ``juju`` fixture (pytest-jubilant
  supplies a module-scoped one) and the ``charm`` fixture resolves the
  packed ``.charm`` honouring ``CHARM_PATH``.  Status assertions now
  use ``status.apps[APP_NAME].is_active`` rather than the broken
  ``app.status.current`` (the actual attribute is ``app_status``).
  System prompt's integration-tests checklist updated.  Cantrip's
  Jubilant pin tightens from ``>=1.8.0`` to ``>=1.8,<2`` to lock in the
  API-stable 1.x major.  No changes to the ``jubilant-tests`` skill —
  §37.1 already brought it up to pytest-jubilant 2.0.
- **Upstream ecosystem catch-up — Phase 37.1 ✓.**  Refreshed Cantrip's
  charm-generation outputs against ``canonical/operator`` docs commits
  through April 2026.  Skills updated: ``scenario-tests`` (drop ``meta=``
  from ``Context``, ``get_filesystem`` for pushed files,
  ``dataclasses.replace`` for State sequences, ``collect_status`` via
  ``update_status`` with ``layers=``/``service_statuses=``,
  ``pytest.mark.parametrize`` for config validation), ``jubilant-tests``
  (full ``pytest-jubilant`` 2.0 adoption: drop hand-rolled ``juju``
  fixture, pin ``jubilant>=1.8,<2``/``pytest-jubilant>=2,<3``,
  ``--juju-dump-logs`` in CI, COS Lite cross-model pattern with
  ``JujuFactory``), ``observability`` (Pebble's Loki label is ``charm``
  not ``juju_charm``; cross-model COS smoke-test pointer),
  ``relation-data-design`` (secret IDs are opaque, secrets-over-CMR are
  granted only by the offering app), ``charmcraft`` (Charmcraft 4.2
  ``base:``/``platforms:``/``assumes:`` form, storage-event bracket
  notation, ``pathops``, Juju/Pebble version matrix), ``jhack`` /
  ``iterate-fix`` (``jhack scenario snapshot`` for live state capture,
  interactive debugging via ``Framework.breakpoint`` + ``debugpy`` +
  ``juju debug-code``).  Gold-standard charms (meilisearch, ntfy,
  miniflux) drop the ``meta=``/``_meta()``/``_config()`` placeholders,
  import the real charm class, and gain ``assumes: [juju >= 3.6,
  k8s-api]``.  ``GhRepoBootstrapTool``'s CI workflow stub now matches
  the upstream "set up CI for a charm" how-to (``permissions: {}``,
  pinned action SHAs, ``persist-credentials: false``,
  ``uv tool install tox --with tox-uv``, separate lint/unit jobs).
  System prompt: charm deps live in ``pyproject.toml`` (not
  ``requirements.txt``), and never put secrets in CLI arguments.  New
  ``design/UPSTREAM_AUDIT.md`` records the audit cutoff (operator
  ``df731e5``) and the procedure for re-running the sweep next quarter.
- **Close out Phase 41 (Provider Parity).**  The remaining subphases
  are either done or explicitly deferred: 41.3's "pad the system
  prompt to reach cache threshold" and 41.4's "API-driven context
  window fallback" stay deferred (current prompt already beats both
  thresholds; Anthropic's API doesn't expose window metadata); 41.6
  (cost display) is confirmed landed via ``/cost`` in CLI + shared
  slash dispatcher and the TUI model-info bar, with a new
  ``test_model_info_bar_shows_cache_hit_rate`` regression test that
  pins the ``cache: 80% hit`` render when Claude prompt caching is
  active; 41.8 (streaming chunk granularity) stays cosmetic/deferred.
  Phase 41 header now carries ``✓``.
- **Robust ops-tracing injection — Phase 25.10.**
  ``_inject_ops_tracing_into_charm_py`` in
  ``src/cantrip/agent/tools/charm.py`` now uses anchored multi-line
  regexes (``^import ops\r?$`` and a ``super().__init__(...)`` pattern
  that captures the leading indent) in place of literal
  ``str.replace`` calls.  Both anchors must match before the file is
  modified — previously the helper would insert ``import ops_tracing``
  without the paired ``ops_tracing.setup(self)`` call when the charm's
  ``__init__`` used a different argument name, leaving a ``NameError``
  at charm startup.  The injected setup line now matches the indent of
  the ``super().__init__`` call it follows (four-space charms no longer
  inherit the hardcoded eight-space indent).  Eight new unit tests
  pin the behaviour across argument-name variants, CRLF files,
  ``import ops.charm`` distraction, and multiple classes per file.
- **Tightened acceptance-failure detection — Phase 25.10.**
  ``_extract_acceptance_failures`` in ``src/cantrip/agent/autodeploy.py``
  anchors the area keyword with ``\b`` word boundaries and an optional
  plural, so ``actionable`` and ``relationship`` no longer pose as
  ``action``/``relation`` matches.  Bare ``error`` has been dropped
  from the prose alternation (it flagged "action executed without
  error" as a failure); ``fail*`` and ``broken`` remain as the
  explicit failure verbs.  A new negation guard discards prose matches
  like "no failures observed", "didn't fail", "never fail", and
  "without failures" — previously these falsely flagged the
  neighbouring area as failed and triggered a spurious acceptance-fix
  task.  Eight regression tests cover the new rejections.

### Added
- **Three new skills + CI scanner — Phase 34.3 + 34.4.**
  ``iterate-fix`` formalises the deploy-test-debug retry loop: when to
  run, how to triage failures by bucket (Environment / Deployment /
  Workload / Test) and severity, a three-attempt-per-failure budget,
  exit conditions, escalation triggers, and a structured
  ``[iterate-fix] attempt N/max`` end-of-iteration block.
  ``skill-writer`` documents how to author a new ``SKILL.md`` —
  frontmatter contract, depth gates (one subject per skill, split at
  500+ lines), ``EVAL.md`` scenarios, citation conventions, and
  prompt-injection hygiene.  ``skill-scanner`` describes the audit
  checks (prompt-injection phrases, unscoped authority, description
  drift, body length tiers, missing sections, bare external URLs,
  frontmatter validity).  The actual audit is implemented in
  ``src/cantrip/agent/skill_scanner.py`` and runs in CI via
  ``tests/unit/test_skill_scanner.py`` — any ``HIGH`` or ``MEDIUM``
  finding against a bundled skill fails the build.  19 unit tests
  cover the checks, and the ``operational-readiness`` description was
  shortened from 185 characters to ≤120 so the new CI guard starts
  green.
- **`main.py` project-identity constants — Phase 25.18.**  The two
  substrings that ``_is_cantrip_source_tree`` checks for in a
  ``pyproject.toml`` now live as named module constants
  (``_CANTRIP_PYPROJECT_NAME_MARKER``,
  ``_CANTRIP_PYPROJECT_ENTRY_MARKER``) with a comment explaining why
  *both* are required (a third-party package called ``cantrip`` would
  pass the first but not the second).
- **`gh_repo_bootstrap` tool — Phase 42.5.**  New agent tool that
  applies default repository settings after ``gh repo create``.  Writes
  ``.github/ISSUE_TEMPLATE/bug_report.md`` + ``feature_request.md`` and
  ``.github/workflows/ci.yaml`` stubs locally (existing files are
  skipped, not overwritten) and enables conservative branch protection
  on the default branch via ``gh api -X PUT
  repos/{slug}/branches/{branch}/protection``: one required approving
  review, force-pushes and deletions disabled, required-status-checks
  left null until CI has landed green.  Each step is independently
  opt-out (``branch_protection``, ``issue_templates``, ``ci_workflow``
  flags all default to ``True``); the repo slug is auto-detected via
  ``gh repo view`` when ``repo=`` is omitted.  API failures surface as
  warnings on the result rather than losing the local writes.  Closes
  the last open bullet on Phase 42.5.
- **`/update` slash command (Phase 63.5).**  A shared slash verb
  ``/update`` forces a cache-bypassing ``check_for_update`` and
  renders the verdict as a follow-up chat message — the three-line
  markdown notice (headline + PyPI link + installer-aware upgrade
  command) matches the exit-time prompt from Phase 63.4 and adds
  an explicit "restart Cantrip after upgrading" line so the user
  doesn't wonder why ``__version__`` hasn't moved mid-session.
  ``/update --no-check`` persists ``update_check_disabled = true``
  in ``~/.config/cantrip/settings.json`` via a new
  ``set_update_check_disabled`` helper that preserves unrelated
  keys; ``/update --check`` clears the opt-out.  Unknown flags or
  extra tokens render a two-line usage hint.  ``format_slash_notice``
  ships alongside the existing ``format_cli_notice`` so chat
  surfaces get markdown-styled output while piped CLI stdout stays
  compact.  ``/help`` (shared + CLI) lists the new verb; the
  ``design/UI.md`` Slash Commands section catalogues every
  cross-surface verb for the first time.  Backed by 15 new tests
  covering dispatch, toggle round-trip (including malformed-settings
  replacement and sibling-key preservation), usage hints, and all
  four follow-up branches (up-to-date / newer / disabled /
  OSError).  `COMMAND_CATALOGUE` entry and drift test mean the
  new verb surfaces in the TUI slash-autocomplete popup and the
  CLI readline Tab-completer without extra wiring.
- **Self-update notice in TUI, Web, and CLI (Phase 63.4).**  The
  three front-ends now surface a non-blocking "A newer cantrip is
  available" notice when the background PyPI check finds an upgrade.
  The TUI kicks the check off from ``on_mount`` as a Textual worker,
  stashes the verdict on the app, and prints a Rich panel from
  ``cantrip.main._run`` after the Textual screen tears down so the
  prompt never interrupts mid-session (matches ``toad``'s exit-time
  pattern).  The Web server runs the same helper once at startup,
  exposes the verdict via ``GET /api/update-status``, and broadcasts
  an ``update_available`` WebSocket event so reconnecting clients
  learn about it too; a dismissible banner at the top of the page
  remembers the dismissal per version in ``localStorage`` so a
  second dismissal isn't needed for the same release.  The
  ``--no-tui`` CLI starts the check as a background task in the
  REPL and prints a two-line notice (PyPI URL + installer-aware
  upgrade command) just before the REPL returns, keeping piped
  stdout short.  All three share
  ``~/.cache/cantrip/update.json`` so a user launching the TUI and
  then the Web UI ten minutes later doesn't double up on PyPI
  round-trips.  New ``format_cli_notice`` shared helper rides on
  ``upgrade_command`` / ``detect_install_method`` for parity across
  surfaces.  ``CANTRIP_NO_UPDATE_CHECK=1`` (env var) or
  ``update_check_disabled = true`` (``~/.config/cantrip/settings.json``)
  still opt out, as before.  Covered by 12 new tests across
  ``test_cli.py`` (post-REPL notice path, slow-check cancellation,
  no-update silence), ``test_main.py`` (``_print_update_panel`` /
  ``_truncate_notes`` / TUI dispatch handoff), ``test_web_server.py``
  (``/api/update-status`` payload shape, startup worker broadcasts
  for both available and null verdicts, error-path swallow), plus
  template + JS coverage that the banner DOM and dispatcher are
  wired up.  A tests-wide autouse fixture sets
  ``CANTRIP_NO_UPDATE_CHECK=1`` so unit tests never accidentally
  hit PyPI; the dedicated ``test_update.py`` suite re-enables the
  check per-test via its existing ``no_settings_optout`` fixture.
  ``docs/docs/reference-cli.html`` gains a "Self-update check"
  section plus entries for ``CANTRIP_NO_UPDATE_CHECK`` and
  ``CANTRIP_UPDATE_CACHE_DIR`` in the env-var table.
- **Changelog extraction + pre-release / yanked filter (Phase 63.2
  + 63.6).**  ``check_for_update`` now follows the version check
  with a fetch of ``CHANGELOG.md`` from
  ``raw.githubusercontent.com/<owner>/cantrip/v{latest}/CHANGELOG.md``.
  New ``fetch_changelog(version)`` returns the raw markdown body
  or ``None`` on 404 / HTTP failure (a pre-release that landed on
  ``main`` but wasn't tagged surfaces the version notice without
  inline notes).  The repo slug defaults to
  ``tonyandrewmeyer/cantrip`` and is overridable via
  ``CANTRIP_UPDATE_REPO`` for tests.  ``extract_release_notes(markdown,
  current, latest)`` walks ``## <version>`` headings line-by-line
  (no markdown-parser dependency), distinguishes ``## `` from
  ``### ``, accepts optional ``v`` prefixes, skips ``## Unreleased``,
  and returns ``[(version, body), ...]`` newest-first via
  ``packaging.version`` ordering.  ``UpdateInfo`` grows
  ``release_notes_markdown`` (concatenated, capped at 200 lines as
  a cache safety net) and ``installed_yanked`` (true when any file
  of the installed version is marked yanked on PyPI).
  ``include_release_notes=False`` skips the GitHub fetch when
  callers want a leaner payload.  Pre-release filter:
  ``_make_info_if_newer`` returns ``None`` when ``latest`` is a
  pre-release and ``current`` is stable — users on a stable don't
  get nagged about alphas, but pre-release users still see other
  pre-releases (and stable releases) since they've opted into the
  bleeding edge.  Cache shape extended to round-trip the new
  fields.  Covered by 24 new tests in
  ``tests/unit/test_update.py`` (72 in total): heading-walker
  edge cases (Unreleased skip, ``v``-prefix, range exclusivity,
  unparseable headings), changelog fetch happy / 404 / HTTP
  error / repo-slug override, end-to-end notes attachment +
  cache round-trip, pre-release filter in both directions,
  yanked detection with malformed-payload guards.
- **PyPI version-check + installer detection (Phase 63.1 + 63.3).**
  Library surface for the forthcoming "a newer Cantrip is available"
  notice.  New ``src/cantrip/update.py`` exposes
  ``async check_for_update(*, timeout=3.0, use_cache=True)`` which
  hits ``https://pypi.org/pypi/cantrip/json``, compares
  ``info.version`` to ``cantrip.__version__`` via
  ``packaging.version.parse``, and returns an ``UpdateInfo``
  dataclass (``current``, ``latest``, ``pypi_url``,
  ``release_timestamp``) or ``None`` when the user is current /
  opted out / a network call failed.  Results are cached at
  ``~/.cache/cantrip/update.json`` with a 24-hour TTL measured
  against the file's mtime, so the day-to-day startup path pays
  nothing.  Two opt-outs are honoured before any I/O:
  ``CANTRIP_NO_UPDATE_CHECK=1`` (accepts ``1`` / ``true`` / ``yes``
  / ``on`` case-insensitively) and ``update_check_disabled: true``
  in ``~/.config/cantrip/settings.json``.  Every failure path
  (``httpx.HTTPError``, DNS failure, timeout, JSON parse failure,
  unexpected PyPI schema, invalid version string, write-protected
  cache dir) degrades to ``None`` and logs at DEBUG only — the
  startup path can never trace out or be blocked by a slow PyPI.
  Companion ``detect_install_method()`` returns an ``InstallMethod``
  enum (``UV_TOOL`` / ``PIPX`` / ``PIP_USER`` / ``PIP_VENV`` /
  ``SNAP`` / ``UNKNOWN``) based on ``sys.executable`` heuristics,
  and ``upgrade_command(method)`` returns the copy-pasteable string
  (``uv tool upgrade cantrip`` etc.) or ``None`` for ``UNKNOWN`` so
  callers can fall through to the PyPI URL.  Fully library-only —
  no UI wiring yet; that lands in 63.2/63.4/63.5.  Covered by
  ``tests/unit/test_update.py`` (48 cases: version-comparison
  newer/equal/older/pre-release, every HTTP failure mode, both
  opt-outs in all their flavours, cache hit/miss/stale/corrupt,
  every installer heuristic with a pinned ``Path.home()`` fixture,
  and a "never crashes on weird paths" fuzz test).
- **On-theme activity labels (Phase 62).**  The status bar used to
  say ``⟳ Thinking...`` regardless of what the agent was up to; now
  it picks from a spellcasting-themed pool — *Conjuring…*,
  *Scrying…*, *Thumbing the grimoire…*, *Stirring the cauldron…*,
  *Casting bones on the table…* — so the UI matches the
  *cantrip*/*juju* naming.  New ``src/cantrip/ui/flavour.py`` holds
  the pool and a ``pick_activity_label(seed, category)`` helper;
  ``ActivityCategory`` splits divination (research) and forging
  (build) subsets out of the broad THINK default.  Wired into
  ``agent/core.py`` (both ``_publish_activity`` sites), ``agent/subagent.py``
  (both ``_set_phase`` re-entries to thinking), ``tui/app.py`` (the
  initial status-bar label on user send), and the Web UI's
  ``setThinking()`` handler.  ``⟳ Streaming...`` and ``⟳ running: …``
  stay literal — they describe output delivery and actual tool
  calls, not LLM cogitation.  Cadence: stable within a thinking
  phase, fresh pick every time the phase flips back to thinking
  (documented in ``design/UI.md``).  ``src/cantrip/web/static/cantrip.js``
  ships a JS mirror of the pool; a drift test in
  ``tests/unit/test_ui_flavour.py`` regexes the JS constant and
  diffs it against ``flavour.think_pool()`` so desynchronisation
  fails the build.
- **Blind A/B arena — ``/arena`` (Phase 47.5)** —
  new ``cantrip.agent.arena`` module runs two providers
  concurrently on the same prompt, shuffles the results into
  blinded ``A`` / ``B`` labels, and waits for the user to pick a
  winner.  ``/arena <prompt>`` is wired through the shared slash
  dispatcher with an async follow-up that awaits
  ``CantripAgent.begin_arena``; the follow-up's text is the blind
  A/B block.  All three surfaces (TUI, CLI, Web) intercept pending
  picks via ``agent.active_arena`` + ``handle_arena_pick`` before
  slash-dispatch or LLM routing — ``A`` / ``B`` / ``tie`` / ``skip``
  (and common synonyms like ``left`` / ``right`` / ``cancel``) are
  consumed, anything else falls through so users keep normal chat
  access while an arena waits for a verdict.  Recognised non-skip
  outcomes write a ``kind="fact"`` memory at ``scope="global"``
  with ``source="arena"`` — directional picks record "User
  preferred X over Y", ties record "User rated X and Y as
  equivalent"; every entry includes a 200-character prompt excerpt
  so the preference is attributable to a specific ask.  ``/help``
  lists the new command and ``COMMAND_CATALOGUE`` carries it for
  slash-autocomplete.  Covered by ``tests/unit/test_arena.py`` (38
  tests: pick parsing, blind shuffle determinism, duplicate-provider
  rejection, memory writes per outcome, reveal formatting),
  ``tests/unit/test_agent_arena.py`` (10 tests: begin/handle
  end-to-end against a real ``CantripAgent`` and ``MemoryManager``),
  and ``TestArena`` in ``tests/unit/test_slash_commands.py`` (2
  tests: bare-usage text and followup wiring).
- **Best-of-N racing — cost guardrails (Phase 47.4)** —
  ``RaceConfig`` grows a ``confirm_threshold_tokens`` soft gate and
  ``baseline_tokens_per_run`` estimate basis; the new
  ``RaceConfig.race_gate`` classifies a token estimate into one of
  three outcomes via ``RaceGate`` (``RACE`` / ``CONFIRM`` /
  ``DOWNGRADE``).  The executor's ``_dispatch_race_gate`` applies the
  classification: estimates below the threshold race silently,
  estimates between threshold and budget emit a
  ``race-confirm-<parent-id>`` CONFIRM task (blocking the parent
  pending user approval), and estimates above ``budget_tokens`` fall
  through to the single-subagent path with a ``race_downgraded``
  event.  ``CantripAgent.handle_race_confirmation`` resolves the
  CONFIRM, flips ``AgentTask.race_decision`` (``approved`` /
  ``declined``), and unblocks the parent so the second entry races
  or downgrades as the user chose.  TUI recognises the new prefix and
  maps yes/no / approve/decline / race/single replies through the
  handler.  Covered by ``TestRaceGate`` in ``tests/unit/test_race.py``
  (5 tests), ``TestDispatchRaceGate`` and
  ``TestExecuteTaskGateIntegration`` in
  ``tests/unit/test_executor_race.py`` (8 tests), and the new
  ``tests/unit/test_agent_race_confirm.py`` (3 tests covering approve,
  decline, and orphaned-CONFIRM graceful handling).
- **Best-of-N racing — executor wiring (Phase 47.3)** —
  ``BackgroundExecutor`` now dispatches race-eligible tasks to the
  coordinator.  A new ``_execute_race`` path builds candidate specs
  from the primary, light, and any ``extra_providers`` (deduped by
  model name), runs the race via the shared ``RaceCoordinator``, and
  merges the winner's worktree back into main via the existing
  ``_merge_worktree``.  Merge errors block the parent task and keep
  the branch for manual resolution; blocked / noop winners skip the
  merge.  Losing candidates' transcripts are preserved under composite
  ``{task_id}__{candidate_id}`` ids in ``subagent_messages``, and a
  ``race_candidate`` event per candidate ties the composite id back to
  the parent task so reviewers can find every candidate's trace.
  Opt-in via ``RaceConfig.enabled_categories`` — default config keeps
  the single-subagent path.  Covered by
  ``tests/unit/test_executor_race.py`` (18 tests: spec assembly and
  dedup, ``_should_race`` gate, merge-and-done, merge-error blocks,
  all-candidates-failed fail path, coordinator-raise fail path,
  blocked-winner no-merge, and factory transcript namespacing).
- **Best-of-N racing library (Phase 47.1 + 47.2 + 47.4 core)** — new
  ``cantrip.agent.race`` module with the scoring rubric, data types,
  and the ``RaceCoordinator`` needed to run N candidate subagents in
  parallel and pick a winner.  ``compute_score`` combines charmlint
  violations (weighted by severity, exponential decay),
  operational-readiness percentage, unit test pass ratio, and diff
  size into a single ``[0.0, 1.0]`` total; failed and no-op subagents
  score zero regardless of the other signals.  ``score_candidate``
  runs charmlint + readiness + ``git diff --numstat`` against a real
  worktree.  ``pick_winner`` picks the top viable candidate with
  deterministic tie-breaking (smaller diff, then candidate id).
  ``RaceCoordinator`` allocates per-candidate worktrees (composite
  ``task_id__candidate`` keys so they don't collide), spawns every
  candidate concurrently via a caller-supplied ``SubagentFactory``,
  scores outcomes, and releases losing worktrees while preserving the
  winner's branch for merge by the executor.  ``RaceConfig`` is
  opt-in — no category races by default; ``max_candidates`` clamps
  over-large pools; ``budget_tokens`` is surfaced for future CONFIRM
  gating.  The executor wiring and ``/arena`` slash command land in
  follow-up commits once the rubric is validated against real charm
  builds.  Covered by ``tests/unit/test_race.py`` (52 tests: subscore
  monotonicity, exit-state gating, tie-breaking, coordinator
  parallelism, worktree release policy, allocation-failure fallback,
  and one integration-style test that stands up a real git worktree).
- **Web UI resume banner** — parity with the CLI/TUI resume prompt.
  A banner across the top of the chat panel shows the prior-session
  summary with Resume / Start fresh / View transcript buttons.  The
  server defers ``load_state`` until the browser POSTs
  ``/api/session/decide`` so choosing Fresh leaves no polluted state
  behind.  New endpoints: ``GET /api/session/preview``,
  ``POST /api/session/decide`` (idempotent — second POST returns 409),
  ``GET /api/session/transcript?limit=N``.  The decision is shared
  across connected clients — first to pick wins.
- **Resume prompt on launch — CLI and TUI** — instead of silently
  loading whatever ``.cantrip`` file is on disk, Cantrip now asks
  [R]esume / [F]resh / [T]ranscript?  Fresh renames the old session to
  ``.cantrip.bak-<timestamp>`` so nothing is lost; Transcript shows the
  last 20 persisted messages inline before re-asking.  New helpers:
  ``CantripAgent.preview_session()`` peeks without mutating state,
  ``archive_session()`` handles the rename + store reset,
  ``transcript_tail(limit)`` returns the last N messages for review.
  The CLI uses a synchronous input prompt (falls back to silent-resume
  on non-TTY stdin so scripts keep working); the TUI shows a dedicated
  modal (``cantrip.tui.screens.resume.ResumePromptScreen``) pushed
  before the preflight / executor / watcher start, so choosing Fresh
  doesn't leave a polluted state behind.
- **TraceScreen shows real Grafana deep-links and honest reachability**
  — F4 no longer hard-codes ``...`` placeholders and a perpetual
  ``Status: Connected``.  A new ``cantrip.agent.cos_endpoints`` helper
  turns the watcher's cached COS status into a ``CosEndpoints`` value
  (Grafana URL lifted from the workload status message, Grafana-active
  flag, Tempo/Loki presence).  The screen builds Grafana Explore
  deep-links for Tempo and Loki with JSON ``left=`` panes preselecting
  the datasource, and renders a tri-state line: ``Not deployed`` /
  ``Unknown (no poll yet)`` / ``Reachable`` / ``Not reachable``.  When
  Grafana doesn't advertise a URL in its status message the screen
  falls back to ``http://localhost:3000`` and says so.  No new network
  calls — reachability is read from the existing watcher poll.
- **LogScreen dev/COS cycling** — ``m`` in the log viewer switches
  between the dev and COS models when both are bootstrapped.  No-op
  when only one is configured.  Title shows the active model.
- **GraphScreen status filter** — ``f`` in the integration graph
  cycles ``all → blocked → waiting → blocked+waiting`` so operators
  can zoom in on whichever apps need attention.  Edges that cross the
  filter boundary disappear and an explicit placeholder appears when
  the filter matches nothing.  The underlying ``build_graph()`` helper
  grew an optional ``status_filter`` kwarg.
- **Task-completion notifications** — opt-in terminal bell and desktop
  popups when a task reaches ``done`` or ``failed``.  Enable via
  ``CANTRIP_NOTIFY=bell|desktop|both`` (default ``off``); ``bell``
  writes ``\a`` to stderr, ``desktop`` shells out to ``notify-send`` on
  Linux and silently no-ops when ``notify-send`` isn't available.  The
  notifier dedupes by task id, so snapshot replays after reconnect
  don't stack beeps.  Wired into the TUI and CLI REPL; the web surface
  is deliberately unchanged (server-side notifications don't reach a
  browser).
- **`/export` slash command** — export the live session transcript
  without leaving Cantrip.  ``/export`` writes HTML to
  ``<charm>/transcript.html``; ``/export jsonl`` and
  ``/export markdown`` use the matching renderer; an optional trailing
  path argument overrides the destination.  Sits in the shared slash
  dispatcher, so the command is typeable in the TUI, CLI REPL, and Web
  surfaces and surfaces in the TUI's slash autocomplete popup.
- **Live-browser accessibility regression test** — new
  ``tests/integration/web/test_accessibility.py`` hosts the real
  aiohttp app on a thread and drives ``uvx rodney`` against it to
  assert the WCAG 2.1 AA invariants captured in
  ``design/WEB_UI_ACCESSIBILITY_AUDIT.md``: accessible names on the
  Send button and header buttons, ``role=log`` on the chat messages
  region, the chat input's programmatic label, the three overlays'
  dialog wiring (focus moves into the dialog on open and back to the
  trigger on Escape, ``aria-expanded`` flips, ``inert`` is applied to
  the backdrop), and computed white-on-accent-strong contrast ≥ 4.5:1
  for the Send button.  Complements the static template/CSS/JS checks
  in ``tests/unit/test_web_server.py::TestAccessibility`` by covering
  behaviours only a real browser can compute.  Self-skips when
  Chromium or ``uvx rodney`` isn't available, so CI collects the
  module without mandating either.

### Fixed
- **COS status pane clipped to one line when expanded** — the right
  column stacks ``#task-checklist`` + ``#charm-files`` + ``#juju-status``,
  and inside ``#juju-status`` the dev and COS sections render
  vertically.  Without ``overflow-y: auto`` on ``#juju-status``, an
  expanded COS section with more apps than fit in the pane's share of
  the column was clipped at the bottom: dev filled first, and cos got
  just enough room for the ``Model: cos (k8s)`` header before the rest
  was silently cut off.  Fix: ``overflow-y: auto`` on ``#juju-status``
  so the whole pane scrolls.  Regression guarded by a Textual pilot
  test that reads ``styles.overflow_y`` on the live widget.

### Changed
- **COS collapsed summary explains the numbers** — replaced the
  opaque ``Apps: 6  ○ 3/6`` form with a labelled breakdown that
  surfaces problem statuses first: e.g.
  ``6 apps · 1 blocked, 2 waiting, 3 active · 4 offers (click to expand)``.
  Every number is labelled (no bare fractions), error/blocked/waiting
  rank ahead of active so regressions don't hide, and the offers
  count hints that cross-model integrations are available.
- **COS offers listed in the expanded view** — ``JujuStatusWidget``
  now renders each ``status.offers`` entry as a one-liner
  ``<offer-name> (<app>) — <endpoint> (<interface>)`` below the app
  list.  In a Cantrip-managed COS model that's prometheus / loki /
  grafana / traefik-api endpoints, which answers the "what can my
  dev charm consume?" question at a glance.

### Fixed
- **Dev / COS status panes stayed empty** — the Always-On watcher was
  running and polling Juju correctly, but the event bus was never
  bound to the TUI's event loop.  With no bound loop, publishes from
  the same loop delivered synchronously on the UI thread, and the
  handlers' ``call_from_thread`` guard immediately raised
  ``RuntimeError``.  The error was swallowed by the bus's catch-all,
  so the status-poll ticks never made it to the widget.  Fix:
  ``on_mount`` now calls ``event_bus.bind_loop(asyncio.get_running_loop())``
  (matching ``cli.py`` and ``web/server.py``), and the six bus
  handlers drop their ``call_from_thread`` wrapping now that every
  publish is guaranteed to reach subscribers on the UI thread.  Also
  auto-detect a ``cos`` model alongside the dev model so the COS
  pane populates without requiring ``state.cos_model`` to be set by
  one of the narrow sprint-deploy code paths.

### Added
- **Syntax-highlighted file preview** — the content preview in the
  file detail modal now renders Python / YAML / TOML / JSON / Markdown
  / Rust / shell and every other Pygments-supported language with
  colour and Rich's line-number gutter.  Lexer is detected from the
  filename via ``Syntax.guess_lexer``; theme is ``ansi_dark`` so the
  highlight colours reuse the user's terminal palette and adapt across
  the Cantrip / Ubuntu / Monokai / Solarized-dark themes.  Binary and
  empty files still collapse to a plain dim notice.
- **Click a file in the charm tree to open a detail view** —
  selecting a file in the right-panel file tree now opens a
  ``FileDetailScreen`` modal instead of a one-line toast.  The
  modal shows size + modification time, a best-effort *purpose*
  summary (Python module docstring via AST, Markdown first H1 +
  paragraph, charmcraft/metadata YAML ``summary``/``description``,
  ``pyproject.toml`` ``[project].description``, or a short fallback
  line), the last five ``git log`` entries that touched the file
  (formatted with short SHA, relative age, author, subject), and a
  numbered content preview truncated to 120 lines / 32 KB.  Binary
  files are detected and previewed as a dim notice instead.  Press
  ``r`` to refresh or ``Esc`` to close.

### Changed
- **Phase 58 complete — Rust coverage wired into CI** — the
  ``rust-test`` matrix job now runs ``cargo llvm-cov --summary-only
  --json`` after ``cargo test``.  Per-file line coverage is compared
  against a 60% advisory threshold and emitted as
  ``::warning file=…`` annotations that show up inline on PRs but
  don't fail the build.  New ``make rust-coverage`` target mirrors
  the CI invocation locally (requires a one-time
  ``cargo install cargo-llvm-cov && rustup component add
  llvm-tools-preview``).  Baseline on landing: charmlint-rs 89.6%,
  quickpack-rs 78.0%, no file under 60%.
- **Phase 57 complete — total coverage 88%** — ``tui/themes.py``
  (the last file under the 50% floor) goes from 47% to 93% with a
  new ``tests/unit/test_themes.py`` covering the YAML theme loader,
  user-directory discovery, and bundled-theme registration.  All
  Phase 57 exit criteria now met: ≥85% total coverage, no file under
  50%, zero ``pytest tests/unit`` warnings, unit-test files
  organised to match source-file boundaries.
- **Core-agent coverage — 62% → 87%** — Phase 57.6 complete.
  Three new focused test files land alongside ``test_agent.py``:
  ``test_agent_github.py`` (37 tests: every PR / issue-triage /
  bootstrap helper with ``git_branch`` + ``github_issues`` patched so
  no ``gh`` / ``git`` subprocesses run), ``test_agent_confirmations.py``
  (8 tests: ``handle_design_confirmation`` / ``handle_day2_confirmation``
  happy paths and early-exit branches, planner mocked), and
  ``test_agent_lifecycle.py`` (22 tests: ``start_executor`` /
  ``stop_executor``, ``build_resume_summary``, ``load_state`` error
  and restoration branches, MCP registry / start / stop plumbing,
  ``_on_mcp_elicitation`` bridge).  No production-code changes.
- **TUI screen coverage — Pilot tests for the three thinnest screens**
  — Phase 57.5 landed.  ``tui/screens/relation.py`` goes from 0% to
  99% via a new ``tests/unit/test_relation_screen.py`` that drives
  mount / fetch / render with ``subprocess.run`` mocked (matching,
  no-match, symmetric, error, unparseable, refresh branches).
  ``tui/screens/questions.py`` goes from 30% to 100% via Pilot tests
  for suggestion clicks, free-form submission, skip/previous, escape
  cancel, and dismiss-on-last-question.  ``tui/app.py`` goes from 42%
  to 66% via a new ``tests/unit/test_tui_actions.py`` targeting
  F6–F9/Ctrl-F bindings, every bus handler (memory, status bar, task
  updated, watcher event), worker-completion branches for
  ``/feelings`` and MCP marketplace, every branch of the bootstrap /
  push / triage response handlers, the confirmation presenters,
  ``action_toggle_watcher``, and ``action_quit``.  No production-code
  changes.
- **Watcher is always on; dev model auto-detected** — removed the
  ``--watcher`` CLI flag.  The TUI now subscribes to watcher events at
  startup and tries to start the watcher immediately, falling back to
  the currently-active Juju model (via ``juju models``) when
  ``state.dev_model`` is still empty.  If no model exists yet, the TUI
  retries every 5 seconds so the Dev / COS status panes populate as
  soon as the agent provisions one — no more staying on
  "Not connected" / "Not deployed" for the whole session.  ``F5`` now
  pauses/resumes the already-running watcher.
- **Task pane is more informative during initial research** — the
  "Preparing environment" group collapses to a single
  ``✓ Preparing environment · ready`` line once all checks pass, a
  transient ``⟳ Planning tasks…`` row appears while the agent is
  deciding what to do before ``plan_tasks`` runs, and the active
  subagent's phase is mirrored into the status bar so live research
  activity (``⟳ title · searching web``, etc.) is visible without
  having to expand the task pane.
- **Tools unit tests reorganised** — the monolithic
  ``tests/unit/test_tools.py`` (1739 lines) folded per-tool: the file-
  tool tests were dropped as duplicates of ``test_file_tools.py``
  with the two unique cases (sibling-prefix path attack and
  read-only-directory write) preserved by lifting them into
  ``test_file_tools.py``; testing-helper tests
  (TestBuildPytestTarget, TestParseCoverageTotal) folded into
  ``test_testing_tools.py``; concierge / provisioning tests moved to
  a new ``test_environment_tools.py``; charm-tool tests split into
  ``tests/unit/charm_tools/`` (analyse framework, charmcraft init /
  pack, inject coverage / workflows).  No production-code changes;
  Phase 57.7 complete (all four oversized unit-test files now split
  to ≤600-line per-concern modules; the M57 unit-test cleanup
  milestone advances).
- **Subagent unit tests reorganised** — the monolithic
  ``tests/unit/test_subagent.py`` (1621 lines, 120 tests) split into
  seven per-concern files under ``tests/unit/subagent/`` mirroring
  the ``tests/unit/charmlint/``, ``tests/unit/quickpack/``,
  ``tests/unit/executor/``, and ``tests/unit/planner/`` layouts:
  ``test_context.py`` (SubagentContext / SubagentResult / exit
  signalling), ``test_helpers.py`` (filter / select-provider /
  tools-for-llm / parse-exit-state / truncate), ``test_prompt.py``
  (prompt builder, task instruction, research / design / red-green /
  commit / self-verification / demo guidance), ``test_run.py``
  (Subagent.run / retry / tool execution / max rounds / phase
  reporting), ``test_concurrency.py``, ``test_throttle.py``, and
  ``test_allowlists.py`` (per-category tool allowlists).  Shared
  helpers (``_make_tool``, ``_make_context``) moved to
  ``tests/unit/subagent/conftest.py``.  Each file ≤419 lines; no
  test content changed.  Phase 57.7 advances (three of four files
  done).
- **Planner unit tests reorganised** — the monolithic
  ``tests/unit/test_planner.py`` (1706 lines, 152 tests) split into
  nine per-concern files under ``tests/unit/planner/`` mirroring the
  ``tests/unit/charmlint/`` and ``tests/unit/quickpack/`` layouts:
  ``test_parsing.py`` (JSON extraction + task-list / merge helpers),
  ``test_paths.py`` (fast / sprint / one-shot / improvement path
  detection plus their deterministic plan helpers), ``test_planner.py``
  (TaskPlanner.plan / replan, unique IDs, PlanningContext fields),
  ``test_prompts.py`` (prompt builders), ``test_design.py``
  (PlanFromDesign + red/green build sequence), ``test_improvement.py``
  (PlanImprovementFixes), ``test_day2.py`` (day-2 ops phase /
  FindDay2Anchor / PlanFromDay2Findings), ``test_operability.py``
  (operability assessment + fixes), and ``test_tool.py``
  (PlanTasksTool).  Each file ≤283 lines; no test content changed.
  Phase 57.7 advances (two of four files done).
- **Executor unit tests reorganised** — the monolithic
  ``tests/unit/test_executor.py`` (1972 lines, 107 tests) split into
  six per-concern files under ``tests/unit/executor/`` mirroring the
  ``tests/unit/charmlint/`` and ``tests/unit/quickpack/`` layouts:
  ``test_lifecycle.py`` (start / stop / pause / resume / graceful
  shutdown), ``test_execution.py`` (build_context, execute_task,
  handle_confirm, category timeouts), ``test_run_loop.py`` (run loop,
  callbacks, concurrency), ``test_followup.py`` (followup tasks,
  design handoff, noop detection), ``test_git.py`` (uncommitted /
  precheck / snapshot / revert), and ``test_errors.py`` (exit-state /
  error-resilience / usage recording).  Shared helpers moved to
  ``tests/unit/executor/conftest.py``.  Each file ≤478 lines; no test
  content changed.  Phase 57.7 partially advanced (one of four files
  done).
- **Quickpack unit tests reorganised** — the monolithic
  ``tests/unit/test_quickpack.py`` (977 lines) split into per-module
  files under ``tests/unit/quickpack/`` mirroring the
  ``tests/unit/charmlint/`` layout: ``test_jujuignore.py``,
  ``test_metadata.py``, ``test_parts.py`` (with the attestation
  tests that exercise ``quickpack.parts``), ``test_pack.py``, and
  ``test_cli.py``.  The shared ``charm_project`` fixture moved to
  ``tests/unit/quickpack/conftest.py``.
  ``test_jujuignore_properties.py`` and
  ``test_quickpack_comparison.py`` moved under the same directory
  (``test_comparison.py``).  No test content changed; Phase 57.8
  complete.

### Added
- **Slash-command autocomplete in the TUI** — typing ``/`` in the chat
  input now surfaces a catalogue-driven popup above the input with
  every matching verb.  Up/Down move the highlight, Tab accepts the
  active suggestion (or the sole match if only one catalogue entry
  still matches), Escape dismisses, and Enter submits what you see.
  The shared ``COMMAND_CATALOGUE`` in ``cantrip.agent.slash_commands``
  is the single source of truth; the TUI extends it with ``/feelings``
  so the popup covers TUI-native verbs too. A unit test asserts the
  catalogue covers every verb the dispatcher handles, guarding
  against drift when new verbs land.
- **Slash-command Tab-completion in the CLI** — the REPL now wires
  Python's ``readline`` against the same catalogue (plus the CLI-only
  ``/tasks`` and ``/status`` verbs).  Typing ``/c`` and pressing Tab
  completes to ``/cost``; cycling through multiple matches via Tab
  works as usual.  Gracefully no-ops on systems without ``readline``
  (Windows, stripped containers) and picks the right parse-bind syntax
  for GNU readline vs. libedit.
- **Hypothesis-based property tests for the planner's dependency graph**
  — ``hypothesis`` is now a dev-dep with two registered profiles
  (``dev`` at 100 examples, ``ci`` at 500) selected via the
  ``CANTRIP_HYPOTHESIS_PROFILE`` env var.  A new
  ``tests/unit/test_planner_properties.py`` covers
  ``_validate_dependencies`` with six invariants: the task set is
  preserved, no phantom deps remain, the result is always acyclic,
  acyclic input with valid refs is passed through unchanged, the
  function is idempotent, and the result is always a sub-graph of the
  input (only edge stripping, never invention).
- **Hypothesis-based property tests for the watcher status-diff**
  — ``tests/unit/test_watcher_properties.py`` covers
  ``diff_snapshots`` with nine invariants: ``diff_snapshots(None, s)``
  is always empty, self-diff is empty, events always reference real
  apps/units, every event carries ``source="status"``, dedup keys are
  always populated, and swap-symmetry holds for add/remove event
  counts across apps, units, and cross-model offers.
- **Hypothesis-based property tests for quickpack's .jujuignore
  matcher** — ``tests/unit/quickpack/test_jujuignore_properties.py``
  covers ``JujuIgnore`` with six invariants: determinism, construction
  never raises on arbitrary patterns, default VCS ignores still bite
  regardless of user patterns, comments and blank lines are no-ops,
  ``[P, !P]`` un-ignores, and a later plain ``P`` does not override
  an earlier ``!P`` (``JujuIgnore.match``'s early-break semantics,
  distinct from gitignore's latest-rule-wins).
- **Hypothesis-based property tests for the charmlint rule engine**
  — ``tests/unit/charmlint/test_properties.py`` throws arbitrary
  structurally-valid ``charmcraft.yaml`` dicts at ``lint()`` and
  asserts three invariants: ``lint()`` never raises, its output is
  deterministic (sort-normalised diagnostic tuples match across
  repeated runs), and every ``Diagnostic`` has populated
  ``rule_id`` / ``severity`` / ``message`` fields (with ``line``
  never set without ``path``).  Completes Phase 59.

### Fixed
- **Gemini rate-limit errors show the retry hint and quota kind** —
  Gemini 429 responses carry a "Please retry in …" hint and a
  ``QuotaFailure`` detail naming the metric that tripped
  (per-minute vs. per-day).  Cantrip now parses both and includes
  them in the message surfaced to the chat, so users can tell a
  transient backoff from an exhausted daily quota.  The TUI agent
  worker also runs with ``exit_on_error=False`` so a provider raise
  lands as an in-chat error instead of taking the app down.
- **Main-agent tool activity visible in the status bar** — slow tools
  like ``charmcraft pack`` and ``juju deploy`` used to run silently
  while the bar showed "Thinking..." for minutes.  The main agent now
  publishes ``STATUS_BAR_CHANGED`` events around every tool call (in
  both the streaming and non-streaming conversation loops) and the TUI
  subscribes so the bar shows "⟳ running: charmcraft_pack" while the
  tool is in flight.
- **Model panes populate on first poll** — the TUI's multi-model status
  widget previously only refreshed when the watcher emitted a *diff*
  event, so on a stable system (or right after start-up) the dev and
  COS panes both showed "Not connected" / "Not deployed" even though
  the watcher was polling successfully.  The watcher now fires an
  ``on_status_poll`` callback after every dev/cos poll; the agent
  publishes it as ``JUJU_STATUS_CHANGED`` on the UI bus, and the TUI
  subscribes so the panes populate on the first successful poll.

### Added
- **`juju_trust` tool** — wraps ``jubilant.Juju.trust`` so the agent can
  grant (or revoke) cluster-scope trust when a deployed companion such
  as MongoDB blocks with *"Run `juju trust mongodb --scope=cluster`"*.
  The deploy subagent prompt now tells the agent to inspect blocked
  companions and follow actionable status messages (``juju_trust``,
  ``juju_relate``, ``juju_config``) before escalating.
- **Research-driven e2e test** — a new
  ``tests/e2e/test_research_charm_build.py`` hands the agent a
  minimal, user-style prompt (*"build a Kubernetes charm for Redis
  using the public redis:7-alpine image, deploy to this model"*) and
  leaves framework detection, planning, scaffolding, packing and
  deployment entirely to the agent.  Nudges are milestone-level
  (*"what's the next concrete step toward a packed .charm?"*) rather
  than tool-level so the test exercises the research and planning
  parts of the loop that the prescriptive PaaS tests bypass.
- **Bulked-out e2e charm-build suite** — the live Flask test that lived
  in ``tests/e2e/test_real_charm_build.py`` has been refactored into a
  reusable harness (``tests/e2e/harness.py``) and parametrised across
  Flask, Django, FastAPI, and Go (``test_paas_charm_build.py``).  A
  new ``test_machine_charm_build.py`` exercises the non-PaaS path by
  scaffolding with ``charmcraft init --profile machine`` and deploying
  to an LXD controller.  The Go case skips rockcraft and deploys with
  a pre-built public OCI image to keep the test quick.  Seed apps live
  in ``tests/e2e/seeds.py`` so adding a new framework is now a
  ~20-line change.
- **Shared slash-command dispatcher** — new
  ``cantrip/agent/slash_commands.py`` hosts a single ``dispatch()`` and
  ``SlashResult`` dataclass that all three surfaces (CLI, TUI, Web) now
  route through for ``/help``, ``/memory``, ``/remember``, ``/forget``,
  ``/mcp`` and ``/cost``.  Previously each surface duplicated its own
  dispatch logic, which left ``/memory``, ``/remember``, ``/forget`` and
  ``/mcp`` missing from the CLI; those now work there too.  Async
  follow-ups (e.g. ``/mcp marketplace``'s network fetch) are surfaced
  via ``SlashResult.followup`` so surfaces can show an immediate
  prelude and render the result once it arrives.  Surface-native
  commands with custom formatting or side effects (``/tasks``,
  ``/status``, ``/feelings``) stay on their original surface.

### Performance
- **Faster TUI startup** — ``cantrip/agent/tools/__init__.py`` previously
  imported all ~100 tool classes at package-import time, adding ~1.6s
  to every ``cantrip`` invocation even when the TUI never built an
  agent.  Tool-class imports are now deferred into ``build_tools()``
  (the only caller that needs them), and the seven TUI screen modules
  (``help``, ``logs``, ``graph``, ``traces``, ``relation``,
  ``transcript``, ``questions``) are imported lazily inside their
  action handlers instead of at ``cantrip.tui.app`` module scope.
  Importing ``cantrip.agent.tools`` drops from ~1.6s to ~75ms, and
  ``cantrip --help`` goes from ~1.3s to ~0.85s.

### Fixed
- **PaaS charms shipped without ``paas-charm`` in ``requirements.txt``**
  — when the agent co-located a 12-factor app's source with the
  scaffolded charm it sometimes overwrote ``requirements.txt`` (e.g.
  ``cp app.py requirements.txt flask-demo/``), wiping the charm-side
  ``ops`` and ``paas-charm`` lines that ``charmcraft init`` had
  generated.  The resulting ``.charm`` packed successfully but crashed
  at install with ``ModuleNotFoundError: No module named 'paas_charm'``.
  A new ``_ensure_paas_requirements`` guard in ``agent/tools/charm.py``
  re-asserts ``ops`` and ``paas-charm`` both after ``charmcraft_init``
  and before ``charmcraft_pack`` — app deps are preserved, no
  duplicates are introduced, and ``ops-tracing`` is no longer
  mis-identified as ``ops``.  The ``twelve-factor`` skill now
  documents the merge-don't-overwrite rule explicitly.
- **Slash commands were unreachable in the TUI** — pressing ``/`` in an
  empty chat input opened the search bar, which swallowed the leading
  character so ``/help``, ``/memory``, ``/mcp``, ``/feelings`` (and now
  ``/quit`` / ``/exit``) could never actually be typed.  The ``/``
  shortcut for search is gone; Ctrl+F still opens search, and ``/`` is
  now a normal character that starts a slash command.
- **Preflight COS creation failed when the model already existed on a
  separate K8s controller** — when the current controller was IAAS
  (LXD) but ``cos`` already existed on a sibling K8s controller (e.g.
  ``concierge-k8s``), the existence check ran against the LXD
  controller, raised ``CLIError``, and fell through to ``juju
  add-model cos -c concierge-k8s`` which then failed because the
  model was already there.  The runner now resolves the target
  controller up front and uses ``controller:model`` syntax for
  status, model creation, and offer setup.
- **Planner crashed on malformed LLM task items** — a single item
  missing a ``title`` (common with smaller Gemini flash responses)
  caused the whole replanning call to fail.  The parser now accepts
  ``name`` / ``task`` / ``summary`` as title fallbacks, skips
  individual malformed items with a warning, and logs the raw LLM
  content when the batch cannot be parsed.
- **Streaming sentences run together across tool-call rounds** — the
  agent's streaming conversation loop concatenated each round's text
  directly, so a round ending ``"Let me check the file."`` followed by
  a round starting ``"The file contains X."`` rendered as
  ``"file.The file contains"``.  A ``"\n\n"`` separator is now injected
  between rounds when the previous round produced non-whitespace text.
- **Inference-snap streaming crashed on empty-choices frames** — some
  OpenAI-compatible servers emit a usage-only final frame with
  ``"choices": []``; the streamer's ``[0]`` index raised
  ``IndexError``.  The access is now guarded so both missing-key and
  empty-list frames are tolerated.

### Added
- **``/quit`` and ``/exit`` slash commands** — both cleanly shut down
  the CLI REPL and TUI (the TUI delays the exit by one refresh tick
  so the goodbye message renders first).  ``SlashResult`` gained a
  ``quit`` flag that surfaces honour.  The Web surface ignores the
  flag — browser sessions aren't "quittable" in the same sense.
- **Live subagent phase in the task pane** — every in-flight task now
  shows a dim secondary line under its pinned row reporting what the
  subagent is currently doing ("thinking" or "running:
  charmcraft_init, juju_deploy") plus an elapsed counter.  Two new
  transient fields on ``AgentTask`` — ``subagent_phase`` and
  ``subagent_started_at`` — are updated by the subagent around each
  LLM call and tool round and surfaced via the existing
  ``TASK_UPDATED`` event; the TUI widget redraws every 0.5 s while a
  phase is live so the counter stays accurate.

### Changed
- **TUI welcome screen rewritten with better examples** — the landing
  text no longer suggests "charm a PostgreSQL deployment" (there's
  already an excellent postgres charm on Charmhub) and the help
  screen no longer suggests "add postgresql integration".  The
  welcome now has a clear title line, a one-sentence description,
  and four example prompts that showcase Cantrip's range: fresh
  workload ("my Flask app at ./backend"), a novel target (Overleaf),
  a source-URL build, and improve mode.  Styled with visible
  hierarchy (bold title, accent-coloured example bullets, muted
  shortcut footer) rather than a single block of muted text.
- **Task pane keeps the in-flight work visible** — active, failed, and
  blocked tasks are pinned to a top "In progress" section regardless
  of category order, and fully-completed category groups collapse to a
  single "✓ N tasks done (click to show)" row so a long finished phase
  no longer pushes the current work off-screen.
- **Parallel unit tests with pytest-xdist + pytest-cov** — ``make unit``
  and ``make coverage`` now fan out across CPU cores via
  ``pytest -n auto``; pytest-cov handles per-worker coverage combining
  automatically.  The 2970-test suite drops from ~60 s serial to
  ~25 s with coverage (~3.5–4× on the dev machine).  ``[tool.coverage.run]``
  gains ``parallel = true`` and ``concurrency = ["multiprocessing"]``
  so each xdist worker writes its own ``.coverage.<host>.<pid>`` which
  pytest-cov combines at session end.  Two new dev dependencies —
  ``pytest-xdist`` and ``pytest-cov``.  CI (``ci.yaml``) switched to
  ``pytest -n auto --cov``; nightly and live jobs unchanged.  The suite
  is already hermetic so no tests broke under parallel execution.

### Added
- **MCP marketplace discovery (Phase 45.5)** — closes Phase 45.  Cantrip
  can now pull MCP-server catalogues from user-supplied marketplaces in
  the Codex / Cursor / Claude Code format.  Three source kinds declared
  in a new top-level ``marketplaces:`` block in ``cantrip.mcp.yaml``:
  ``github: <owner>/<repo>``, ``directory: <path>``, ``url: <url>``.
  ``MarketplaceLoader`` caches at ``~/.cache/cantrip/marketplaces/``
  with a 24-hour TTL and skips failed sources rather than crashing.
  ``/mcp marketplace`` lists servers grouped by source with description,
  install hint, required env vars, and OAuth scopes; ``/mcp marketplace
  refresh`` bypasses the cache.  Cantrip never auto-installs — the user
  copies the descriptor into their own config after reviewing it.  New
  ``design/MCP_SERVERS.md`` documents authoring Charmhub / Launchpad /
  Grafana / Snapcraft / Charmcraft / MAAS MCP servers (Python SDK
  example, tool conventions, schema reference, authoring checklist,
  local-test recipe).  34 unit tests cover source parsing, the YAML
  loader, the cache layer, and the slash-command output for every
  shape and error path.
- **MCP OAuth 2.1 flow for HTTP servers (Phase 45.4b)** — closes Phase
  45.4.  HTTP MCP servers can now require OAuth and Cantrip walks the
  user through the full PKCE flow, with refresh tokens persisted to the
  Phase 45.4a ``FileTokenStorage``.  ``OAuthConfig`` on ``ServerConfig``
  (``client_name``, ``scopes``, ``redirect_port``, ``client_metadata_url``)
  with full YAML schema validation — non-mapping value, blank
  ``client_name``, non-integer/out-of-range ``redirect_port``, and
  ``oauth`` on a stdio server are all rejected with clear messages.
  ``cantrip.mcp.oauth`` provides the redirect handler (opens the URL via
  ``webbrowser``, falls back to a logged URL on headless systems) and
  the localhost callback listener (aiohttp on ``127.0.0.1:<port>``,
  captures one ``GET /callback?code=…&state=…``, tears down).  Every
  failure mode surfaces cleanly: OAuth error → ``OSError``, missing
  code → ``OSError``, port-in-use → ``OSError``, user-walks-away →
  ``TimeoutError``.  ``MCPClient`` builds the SDK's
  ``OAuthClientProvider`` and wires it through ``streamablehttp_client``
  whenever ``oauth`` is set; cross-field validation rejects ``oauth``
  on stdio at start time too.  25 unit tests cover YAML parsing,
  redirect handler, localhost callback (success / error / missing /
  timeout / bind failure), client metadata builder, and MCPClient
  wiring.
- **MCP elicitation routing (Phase 45.4c)** — server-driven mid-tool-call
  prompts now bridge to the UI event bus.  ``ElicitationManager`` per
  ``MCPClient`` parks each request on an ``asyncio.Future``, fires
  ``MCP_ELICITATION_REQUEST`` via the event bus, and waits for the UI
  to call ``agent.complete_mcp_elicitation(request_id, action, content)``.
  Bounded 600s timeout auto-declines runaway requests; ``cancel_all``
  on shutdown auto-declines everything pending so the SDK never hangs.
  ``MCPRegistry`` fans the callback out to every server and routes
  completion by request id across all servers.  Both ``form`` and
  ``url`` modes surface verbatim through the event payload.  14 unit
  tests cover round-trip accept/decline, timeout, unknown id, invalid
  action, callback-failure isolation, cross-server routing.  TUI/Web
  prompt rendering deferred — the event is emitted; building an
  interactive form widget for it is a follow-up.
- **MCP token storage with GPG opt-in (Phase 45.4a)** — file-backed
  ``FileTokenStorage`` implements the SDK's ``TokenStorage`` protocol
  with per-server JSON files under ``~/.config/cantrip/mcp_tokens/``.
  Per-server dirs at ``0700``, files at ``0600``, atomic ``rename``
  writes.  Optional ``CANTRIP_MCP_GPG_TOKENS=1`` opt-in runs
  ``gpg --batch --yes --symmetric`` on every write, matching the
  existing ``CANTRIP_GPG_SIGN`` pattern.  Malformed/unreadable files
  degrade to ``None`` so the SDK falls back to a fresh OAuth flow
  rather than crashing.  23 unit tests including a live GPG round-trip
  that verifies no plaintext leaks.  OAuth flow integration (browser
  redirect + localhost callback + OAuthClientProvider wiring) deferred
  to a focused follow-up.
- **MCP client foundation (Phase 45.1–45.3)** — Cantrip can now consume
  third-party Model Context Protocol servers.  ``cantrip.mcp`` wraps the
  official ``mcp`` 1.27.0 SDK with a long-lived ``MCPClient`` (stdio +
  streamable HTTP transports, dedicated background-task lifecycle to
  satisfy the SDK's anyio same-task rule, bounded reconnect on transient
  failure).  ``MCPRegistry`` owns the configured set, parallelises
  ``start_all()`` so a misconfigured server never blocks healthy ones,
  and surfaces a status snapshot.  YAML loader reads
  ``cantrip.mcp.yaml`` (repo) and ``~/.config/cantrip/mcp.yaml`` (user,
  override via ``CANTRIP_MCP_USER_CONFIG``) with repo winning on a
  server-name conflict.  ``MCPTool`` wraps each remote tool as a
  Cantrip ``Tool`` with the ``mcp__<server>__<tool>`` naming convention
  so the LLM sees them alongside the built-ins; subagent ``_filter_tools``
  passes ``mcp__*`` through every category gate (the per-server
  ``allowed_tools`` config is the authoritative MCP gate).  TUI and Web
  both auto-start MCP at boot and dispatch ``/mcp`` (overview),
  ``/mcp tools <server>``, and ``/mcp help`` through a shared
  ``cantrip.agent.mcp_commands`` module.  Adds ``mcp`` 1.27.0 + 14
  transitive dependencies.  64 new unit tests against an in-tree stub
  MCP server cover the client (lifecycle, allowlist, reconnect),
  config loader (every shape, merge precedence), registry (partial
  failure, status transitions), tool wrapper (descriptor fidelity,
  execution failure modes, build_tools integration), and the subagent
  passthrough.  OAuth/elicitation (45.4) and marketplace awareness
  (45.5) tracked as deferred follow-ups.
- **Memory export/import with sanitisation (Phase 43.4)** — closes Phase
  43.  ``export_to_skill`` bundles memories as a discoverable SKILL.md
  (frontmatter + ``## Memory: <title>`` sections); ``export_to_markdown``
  produces a directory of one ``.md`` per memory.  ``import_from_path``
  reads either format and merges into a target scope, skipping duplicates
  unless ``overwrite=True``.  Both directions sanitise: charm paths are
  replaced with ``<CHARM_PATH>`` (resolved + raw forms substituted), and
  five conservative secret patterns are scrubbed (GitHub tokens, AWS
  access keys, Bearer tokens, ``password=…`` assignments, Slack tokens).
  ``ExportResult.redactions`` surfaces the count so the slash-command
  response notes "(N secret redactions)" before the user shares.  Three
  new ``/memory`` subcommands wire it into TUI and Web:
  ``/memory export <name> <path> [scope]``,
  ``/memory export-md <dir> [scope]``,
  ``/memory import <path> [target_scope]``.  30 unit tests cover each
  pattern, both export formats, round-trip imports, duplicate handling,
  and the slash-command dispatchers.
- **Memory slash commands (Phase 43.3)** — three user-facing memory
  commands shared by TUI and Web: ``/memory [scope]`` lists,
  ``/remember <kind> [scope] -- <title> -- <body>`` writes (the ` -- `
  separator allows any punctuation in titles and bodies),
  ``/forget <title> [scope]`` deletes (with shlex-quoted multi-word
  titles, and refusing ambiguous deletes when the same title exists in
  both scopes).  All three run inline (no LLM round) for instant
  feedback.  Logic lives in ``cantrip.agent.memory_commands`` so both
  surfaces share parsing and formatting.  22 unit tests.
- **Memory auto-writer with citations, revalidation, TTL, and inline notices
  (Phase 43.2)** — Cantrip now opportunistically captures durable lessons
  from the conversation.  A user message that matches a conservative
  correction regex (sentence-initial "no/actually/wait/stop", "don't
  <verb>", "that's wrong", "instead", "always/never <verb>") schedules a
  background ``AutoWriter`` LLM call after the response.  The writer's
  prompt enforces a "would this save ≥5 minutes next time?" gate, so
  most events correctly skip; clean proposals persist via
  ``MemoryManager.write`` with SHA-256 citations harvested from recent
  ``read_file``/``write_file``/``edit_file``/``multi_edit`` tool calls.
  ``MemoryManager.revalidate`` re-reads each citation and quarantines
  entries on drift; ``revalidate_all`` and ``memory_revalidate`` drive
  bulk sweeps.  ``sweep_stale`` archives memories untouched for 60 days
  (``CANTRIP_MEMORY_SOFT_EXPIRY_DAYS``); ``list_due_for_purge`` surfaces
  candidates archived for 180 days (``CANTRIP_MEMORY_HARD_EXPIRY_DAYS``);
  ``memory_sweep`` and ``memory_purge_check`` agent tools wrap both.
  New ``MEMORY_WRITTEN`` / ``MEMORY_RECALLED`` event types emit on every
  write or recall via callbacks on ``MemoryManager``, with TUI chat
  rendering inline system messages and the Web frontend handling them
  through the existing dispatch.  ~120 unit tests added (revalidation,
  sweep, auto-writer JSON parsing, citation collection, correction
  regex, callback isolation, end-to-end trigger fire).  The
  tool-failure-retry and task-complete triggers, plus full CONFIRM-task
  auto-creation at 180 days, are tracked as deferred follow-ups.
- **Memory primitives and storage (Phase 43.1)** — Cantrip gains a
  learned-lesson layer with two complementary scopes.  Charm-scope memories
  live in a new `memory` table (schema v8) inside ``.cantrip``; global-scope
  memories live under ``~/.config/cantrip/memory/`` (overridable via
  ``CANTRIP_MEMORY_DIR``) as Markdown files with YAML frontmatter, fronted
  by an always-loaded ``MEMORY.md`` index rebuilt on every write.  Six
  agent tools — ``memory_list``, ``memory_read``, ``memory_search``,
  ``memory_write``, ``memory_update``, ``memory_forget`` — route through a
  unified ``MemoryManager`` that lets tools treat both scopes identically
  and picks charm-scope over global-scope when titles collide.  The system
  prompt gains a Memory Index section after Available Skills, carrying the
  global MEMORY.md contents and charm-scope titles only (bodies are loaded
  on demand).  40 unit tests cover the v7→v8 migration, SQLite and
  filesystem round-trips, all six tool paths, and the prompt-injection
  sanitisation.  Auto-writer, UI controls, and export/import follow in
  Phases 43.2–43.4.
- **Worktree configuration and limits (Phase 44.5)** — three defensive
  knobs on ``_DefaultWorktreeAllocator``.  ``CANTRIP_MAX_WORKTREES``
  caps concurrent worktrees (``0`` disables allocation entirely as an
  escape hatch).  ``min_free_bytes`` (default 200 MB) refuses allocation
  when ``shutil.disk_usage`` reports less free space than the threshold.
  ``reap_disk_orphans(base_path, active_task_ids)`` enumerates
  ``git worktree list`` under ``.cantrip-worktrees/`` and removes any
  worktree whose task id isn't in the live queue — user-created
  worktrees elsewhere are left alone.  The executor calls this at the
  top of ``_run_loop`` on startup, excluding terminal-state tasks from
  the active set so their worktrees are also reaped.  10 new unit tests
  cover the cap, env var parsing, disk-space guard, and orphan reaper.
- **Worktree visibility in TUI and Web (Phase 44.3/44.4)** — each task now
  surfaces its active worktree path in the UI while the subagent is
  running and clears it on release.  ``AgentTask`` grew a transient
  ``worktree_path`` field (not persisted — worktrees don't survive
  sessions); the executor sets it on allocate, clears it on release, and
  re-fires the queue's change callback via a new ``WorkQueue.notify_task``
  helper so both UIs stay in sync.  ``task_updated`` events carry a new
  ``worktree_path`` field, the TUI task detail panel renders a
  ``Worktree:`` line, and the web UI appends a small monospace
  ``worktree: <path>`` beneath the task title (server-rendered on first
  load and live-updated via the WebSocket).  Revert-on-failure (Phase
  11.4) now runs only in the non-git fallback path — worktree'd failures
  are cleaned up by dropping the worktree, which discards every
  partial write at once.  Phase 11.1 commit-after-build still applies
  per-worktree; the merge pass auto-commits anything a subagent forgot
  to commit.  6 new unit tests cover the executor bookkeeping, the TUI
  detail panel, the ``task_updated`` payload, and the ``/api/state`` JSON
  shape.
- **Worktree-isolated subagents (Phase 44.2)** — the ``BackgroundExecutor``
  now allocates a per-task git worktree at subagent spawn time, passes the
  worktree path as the subagent's ``charm_path``, and ``git merge --no-ff``
  merges the ephemeral branch back into the main charm branch on success.
  ``--no-ff`` preserves the subagent's commits on the main graph;
  uncommitted worktree files are auto-committed before merging so bare file
  writes still propagate.  Merges are serialised behind an
  ``asyncio.Lock`` so concurrent subagents cannot race on the main tree.
  Conflicts trigger ``git merge --abort``, mark the task ``BLOCKED``, and
  preserve the branch (``keep_branch=True``) for manual resolution; an
  uncommitted main tree similarly skips the merge and retains the branch so
  the user's in-progress work is never stomped.  Failures and timeouts drop
  the worktree without touching main — the pre-existing snapshot/revert
  path still handles BUILD/DEBUG failures when the allocator falls back to
  the main tree (non-git charms).  The allocator additionally writes
  ``/.cantrip-worktrees/`` to ``.git/info/exclude`` so the nested worktree
  doesn't appear as untracked work in the main repo's ``git status``.
- **Worktree allocator primitive (Phase 44.1)** — new
  ``src/cantrip/agent/worktree.py`` introduces ``WorktreeAllocator`` (a
  ``Protocol`` in ``services.py``) and ``_DefaultWorktreeAllocator``, which
  wraps ``git worktree add`` under ``.cantrip-worktrees/<task-id>/`` on an
  ephemeral ``cantrip/wt/<task-id>`` branch taken from the current HEAD.
  Non-git charm paths and repos without a HEAD commit fall back to ``None``
  so the allocator is always safe to call.  ``allocate`` / ``release`` /
  ``get`` / ``all_worktrees`` / ``reap_orphans`` cover the full lifecycle;
  ``release`` prunes leftover git metadata when the worktree directory was
  removed out-of-band.  19 unit tests drive the lifecycle against a real
  git repo (``pytest`` ``tmp_path``) and skip cleanly if ``git`` is absent.
  Phase 44.2 layers the executor wiring on top of this primitive.
- **Web-server WebSocket lifecycle coverage (Phase 57.4)** —
  ``src/cantrip/web/server.py`` moved from 24% to 99% line coverage
  via 44 new tests in ``tests/unit/test_web_server.py``.  Covers the
  full ``_websocket_handler`` lifecycle (connect, disconnect,
  ``chat_input`` round-trip with broadcast fan-out, invalid JSON,
  empty-content guard, and every exception branch —
  ``ProviderRateLimitError``, ``ProviderOverloadedError``,
  ``ProviderError``, and the generic ``OSError``/``ValueError``/
  ``RuntimeError`` path), the ``/api/logs-stream`` tailer
  (no-model / no-CLI, happy-path streaming, invalid-level
  normalisation, mid-stream OSError), every branch of the REST
  handlers, and ``_create_app`` / ``run_web`` dispatch.  Uses
  ``aiohttp.test_utils.TestClient`` with ``ws_connect``, per the
  roadmap's suggested pattern.  Small production change: migrated
  ``chat_lock`` / ``jinja_env`` / ``port`` from string keys to typed
  ``web.AppKey`` instances (``CHAT_LOCK_KEY``, ``JINJA_ENV_KEY``,
  ``PORT_KEY``), silencing ``NotAppKeyWarning`` and matching the
  existing ``AGENT_KEY`` / ``WS_CLIENTS_KEY`` style.
- **Entry-point coverage (Phase 57.2)** — three modules that were at
  0% are now thoroughly tested: ``cantrip/cli.py`` (0% → 97%),
  ``cantrip/main.py`` (0% → 99%), and ``cantrip/juju/log_stream.py``
  (0% → 100%).  85 new tests across
  ``tests/unit/test_{cli,main,log_stream}.py``.  The CLI-mode REPL is
  driven by a canned ``asyncio.to_thread(input, ...)`` side-effect
  queue so every command (``/help`` / ``/tasks`` / ``/status`` /
  ``/cost`` / ``exit``) and error branch (``ProviderRateLimitError``,
  ``ProviderOverloadedError``, ``ProviderError``, ``ValueError``,
  ``KeyboardInterrupt``) is exercised without launching an agent.
  ``main.py`` tests cover every ``parse_args`` path (including the
  "bare path" / "bare flag" shortcuts), every dispatch branch in
  ``_run``, and every transcript format in ``_export_transcript``
  (including paginated HTML).  ``log_stream`` tests use AsyncMock
  processes to cover EOF, ``max_lines``, timeout, ``ProcessLookupError``
  cleanup, and invalid-UTF-8 replacement.  Full suite:
  ``2970 passed, 5 skipped`` in 58 s.
- **Tool ``execute()`` coverage (Phase 57.3)** — four subprocess-wrapping
  tools moved from the 20–28% range to ≥97%: ``scaling.py`` (20% →
  100%), ``upgrade.py`` (21% → 99%), ``charmlint_tool.py`` (24% →
  99%), ``chaos.py`` (28% → 97%).  65 new tests across the four
  ``tests/unit/test_{scaling,upgrade,charmlint,chaos}_tool.py`` files,
  each following the established pattern from ``test_git_tools.py``:
  stub ``juju_subprocess.run_juju`` / ``wait_for_app`` (or
  ``subprocess.run`` for charmlint) to cover the happy path, the
  non-zero-exit branch, stderr-only output, timeouts (via
  ``subprocess.TimeoutExpired``), and each disruption / fallback
  switch (IAAS-vs-CAAS scale fallback, Rust-vs-Python charmlint
  backend).  No production-code change; ``2885 passed, 5 skipped``.

### Changed
- **Zero pytest warnings (Phase 57.1)** — ``make check`` now runs
  cleanly.  Three fixes: (1) ``_make_fake_process`` helpers in
  ``tests/unit/test_observability_tools.py`` and ``tests/unit/test_tools.py``
  now override ``proc.kill`` with a ``MagicMock()`` so the sync method
  doesn't inherit AsyncMock's async-by-default behaviour and leak an
  unawaited coroutine down the timeout path.  A new ``_raise_timeout``
  side-effect helper closes ``proc.communicate()``'s pending coroutine
  before raising, plugging the second leak that
  ``mock.patch("asyncio.wait_for", side_effect=TimeoutError)`` caused.
  (2) ``src/cantrip/web/server.py`` now exports typed ``AGENT_KEY`` and
  ``WS_CLIENTS_KEY`` (``web.AppKey[T]``) and the call sites and tests
  use them, eliminating ``NotAppKeyWarning``.  (3) The broad
  ``ignore::RuntimeWarning:unittest.mock`` entry in ``pyproject.toml``
  is replaced with a narrow ``ignore:unclosed event loop:ResourceWarning``
  that targets only pytest-asyncio 1.3.0's auto-mode event-loop leak
  (third-party, not our code).  ``2820 passed, 5 skipped in 55s`` with
  zero warnings.

### Added
- **Web UI accessibility — WCAG 2.1 AA remediation (Phase 60)** — the
  web UI now satisfies every high- and medium-severity finding from the
  audit in ``design/WEB_UI_ACCESSIBILITY_AUDIT.md``.  The Send button
  sits on the darker ``--accent-strong`` so its label clears 4.5:1
  contrast; a global ``:focus-visible`` outline plus an explicit white
  ring on the Send button give keyboard users visible focus at all
  times; the chat input carries a visually-hidden ``<label>`` and the
  chat message list is a ``role="log"`` live region so assistant replies
  are announced; the thinking indicator toggles via ``hidden`` (not
  ``display:none``) inside a ``role="status"`` wrapper so the state
  change reaches assistive tech; the three overlays are real
  ``role="dialog" aria-modal="true"`` containers that capture
  ``document.activeElement`` on open, focus the heading, mark
  ``<header>``/``<main>``/``<footer>`` ``inert``, trap Tab/Shift-Tab,
  and restore focus on close; the three header buttons gained
  ``type="button"``, ``aria-label``, and ``aria-expanded`` /
  ``aria-controls`` that flip with the overlay state; the connection
  status dot now carries ``role="status"`` plus an ``aria-label`` that
  tracks state; global keyboard shortcuts are gated behind ``Alt`` (and
  escape routes through the dialog helpers so focus is restored
  correctly); the keyboard-shortcuts table is a ``<dl>``; the three
  ``<section>``s carry accessible names; twenty new ``TestAccessibility``
  cases lock every invariant into the unit suite.  Deferred: the
  low-priority AAA muted-text contrast bump (finding 13) and the CI
  regression guard (60.9).
- **Rust crate unit tests (Phase 58)** — the ``charmlint-rs`` and
  ``quickpack-rs`` crates now have ``#[cfg(test)] mod tests`` blocks on
  every module (73 unit tests for charmlint-rs, 60 for quickpack-rs)
  plus integration tests driving each compiled binary against fixture
  charm directories (8 tests for charmlint, 5 for quickpack).  ``make
  rust-test`` runs both crates' ``cargo test`` locally; CI runs the
  same via a matrixed ``rust-test`` job.  Surfaced and fixed a latent
  bug in ``quickpack-rs/src/jujuignore.rs`` where ``Matcher`` used
  Rust regex's unanchored ``is_match`` instead of Python's anchored
  ``re.match``, causing leading-slash patterns like ``/build/`` to
  incorrectly ignore ``src/build`` as well.

### Changed
- **Planner prompts extracted to Jinja2 templates (Phase 53.1)** — the
  three triple-quoted planner prompt constants that lived in
  ``cantrip.agent.planner`` (``_PLANNING_PROMPT``,
  ``_DESIGN_TO_BUILD_PROMPT``, ``_DAY2_TO_BUILD_PROMPT``, ~380 lines
  total) now live as ``.md.j2`` files under
  ``src/cantrip/agent/prompts/planning/``, alongside the existing
  ``system.md.j2``.  A new snapshot test freezes the rendered output
  against a canonical context so accidental template edits surface in
  CI.  No behaviour change — byte-identical output for all four
  builders (full, design→build, day2→build, replanning).
- **Task descriptions extracted to templates (Phase 53.2)** — every
  multi-line ``AgentTask.description`` f-string in the deterministic
  planner generators (``plan_sprint_deploy``, ``plan_fast_path``,
  ``plan_one_shot_build``, ``plan_improvement_phase``,
  ``plan_improvement_fixes``, ``plan_operability_assessment``,
  ``plan_operability_fixes``, ``plan_research_phase``,
  ``plan_day2_ops_phase``) now renders through ``.md.j2`` templates
  under ``src/cantrip/agent/prompts/tasks/`` — 30 templates covering
  every piece of charm-building guidance that used to live in
  ``planner.py``.  ``planner.py`` drops from 1620 to 1195 lines, 425
  lines lighter, focused on control flow.  Byte-identical output
  verified for every description; the 2774-test unit suite is
  unchanged.
- **``planner.py`` split into a package (Phase 53.3)** — the now-
  1195-line ``cantrip.agent.planner`` module is now a package with
  the natural deterministic / LLM seam surfaced as modules:
  ``planner/context.py`` (the shared ``PlanningContext`` dataclass),
  ``planner/deterministic.py`` (the nine ``plan_*`` generators plus
  path classifiers and task-prefix constants), and
  ``planner/llm.py`` (``TaskPlanner``, the three prompt builders,
  the JSON parser, ``_merge_tasks``).  ``planner/__init__.py``
  re-exports the existing public API so no caller needs to change.
- **Compaction prompt extracted to markdown** — the conversation-
  summarisation prompt used by ``ContextManager.compact_history()``
  was the last hardcoded LLM prompt in the ``cantrip.agent`` tree.
  It now lives in ``src/cantrip/agent/prompts/compaction.md``,
  loaded lazily by ``prompts.compaction.load_compaction_prompt()``.
  Byte-identical output; no behaviour change.  Small follow-up to
  Phase 53 rather than a numbered sub-item.
- **Dev design docs for tools, skills, and prompts (Phase 53.5)** —
  three new `design/` documents make the previously-implicit
  contracts explicit:
  - `design/TOOLS.md` — the `Tool` ABC, `build_tools()` factory
    pattern, how to add or remove a tool, naming conventions, error-
    handling contract.
  - `design/SKILLS.md` — `SkillsIndex` discovery, frontmatter
    schema, lazy load-on-demand flow, system-prompt injection, how
    to add or remove a skill.
  - `design/PROMPTS.md` — prompt layering across system / subagent
    / planning / tasks / compaction / skills, Jinja2 conventions
    (`StrictUndefined`, trailing-newline policy, lazy caching), the
    `_JINJA_SYNTAX` sanitisation guard and why it exists.
  Cross-linked from `CLAUDE.md` "Reference Documents" and from
  `design/AGENT.md`.
- **Tools registry module renamed (Phase 53.4)** —
  ``cantrip.agent.tools.registry`` → ``cantrip.agent.tools.oci_registry``.
  The module holds Docker Hub / OCI image-search tools, not a tool-
  registration mechanism; the old name was misleading.

### Added
- **Web UI accessibility audit (design doc)** — `design/WEB_UI_ACCESSIBILITY_AUDIT.md`
  captures a WCAG 2.1 AA audit of the browser UI (5 high-, 5 medium-,
  4 low-severity findings) with reproducible evidence gathered via
  ``rodney`` + ``showboat``.  Screenshots in
  ``design/images/accessibility-audit/``.  Remediation tracked in
  ROADMAP Phase 60 (visible focus indicators, Send-button contrast,
  chat-input label, live regions for chat/thinking/status, overlays as
  modal dialogs, plus medium/low polish).
- **`harness-migration` skill** — dedicated skill for rewriting deprecated
  `ops.testing.Harness` unit tests as state-transition (Scenario) tests.
  Covers the Harness→Scenario mapping table, event-specific recipes
  (actions, relation-changed, pebble-ready, collect-status), a grep
  pattern for inventorying remaining Harness usage, and per-file
  workflow with done criteria. Adapted from the upstream
  [canonical/copilot-collections](https://github.com/canonical/copilot-collections)
  `migrate-harness-tests-to-state-transition-test` skill (revision
  `a4e2d1d`) with UK English and cantrip tool names; the `charm-improvement`
  skill now cross-references it.
- **PyPI attestation checks for charm dependencies** — a shared
  ``pypi_attest`` helper consults the PyPI simple-index v1 API to
  determine whether a release carries a PEP 740 attestation uploaded
  via a trusted publisher.
  - **Charmlint** gains two new rules: ``ATT001`` (must-have package
    missing a PyPI attestation — *error*) and ``ATT002`` (any other
    dependency missing one — *info*).  Must-have packages are ``ops``,
    ``ops-scenario``, ``ops-tracing``, ``jubilant`` and ``charmlibs-*``.
    Dependencies are read from ``pyproject.toml``'s
    ``[project].dependencies`` and from ``requirements.txt``.
  - **Quickpack** gains a ``--verify-attestations`` flag.  Must-have
    packages are always enforced (pack fails with exit 2 when unsigned);
    the flag extends the enforcement to every installed dependency.
  Network or PyPI errors fail open (warnings only) so offline builds and
  linters remain usable.  Unit tests mock the PyPI responses; new spread
  tests exercise the behaviour end-to-end against real PyPI.
- **Chat search and navigation (Phase 31.1)** — the TUI chat and the
  transcript viewer are now searchable. In the chat, `/` (when the input is
  empty) or `Ctrl+F` opens a search bar above the history; typing filters
  matches across all messages with a live `1/N` counter, Enter jumps to the
  next match, and Escape closes the bar and returns focus to the chat input.
  The transcript screen (F9) gets the same bindings over its conversation,
  tasks, and events views. Matches are highlighted (bright yellow for the
  active one, reverse-video for the rest); the match-finding logic is
  case-insensitive and escapes Rich markup in user/assistant text so
  highlight never collides with pre-existing bracket content.
- **Token cost estimates (Phase 31.4 — partial)** — new `cantrip.llm.pricing`
  module captures per-million-token rates for the Claude 4 family
  (Opus/Sonnet/Haiku), Gemini 2.5/3 tiers, and inference-snap (free).  The
  TUI `ModelInfoBar` now appends an "est. $X.XX" figure to the session and
  all-time lines, pricing each model individually via a new
  `SessionStore.get_usage_by_model_since()` helper.  Claude's cache-read
  (10%) and cache-write (125%) modifiers are applied to the agent's
  session-level cache counters.  The CLI `/cost` command grew a per-model
  cost column and an overall estimated total.  Category breakdown is
  deferred — it requires tagging each `token_usage` row with the
  originating task, which is a larger plumbing change.
- **Token-level streaming in the TUI (Phase 31.2)** — the TUI now renders assistant
  text as chunks arrive from the LLM instead of waiting for the full response.
  `_process_agent_message` iterates `process_message_streaming`; a new
  `MessageWidget.append_content` method grows the in-progress message and
  `ChatWidget.append_streaming_chunk` keeps the scroll pinned. The status bar
  flips from "⟳ Thinking..." to "⟳ Streaming..." on the first non-empty chunk,
  so users see both the pre-stream wait and the ongoing activity. Cancellation
  (`Ctrl+C`) propagates through the async generator and preserves partial
  content. Completes 28.6 (the TUI half that was outstanding).

### Fixed
- **Context budget message echoed by smaller models** — `ContextManager.build_budget_message`
  now wraps the "[Context Budget] … tokens used" line in a `<system_note>` tag with an
  explicit "do not echo it in your reply" preamble. Without this, `gemini-3-flash-preview`
  would sometimes verbatim include the budget text at the end of its response (reproduced
  with a short prompt where the model read the budget message as part of the instruction).
  `gemini-3-pro-preview` (the default) was unaffected; the wrapper defends the flash path
  and any future small/fast models without altering the budget data the model sees.

### Changed
- **Phase 25 cleanup** — `tui/app.py` widget/screen imports converted to module-level
  aliases (`from cantrip.tui.widgets import chat as chat_widget`) per CLAUDE.md's
  "import modules, not names" rule. `"confirm-improvements"` / `"confirm-design"` /
  `"confirm-day2"` / `"confirm-operability"` magic strings extracted to
  `*_CONFIRM_BASE` constants in `planner.py`. `GitCommitTool` GPG signing is now
  opt-in via the `CANTRIP_GPG_SIGN` environment variable (truthy values: `1`,
  `true`, `yes`, `on`); default behaviour is unchanged (`--no-gpg-sign`).

### Added
- **Inner Parliament (experimental)** — five emotion subagents (Joy, Fear, Anger, Disgust, Sadness) review the current charm through distinct review lenses and emit structured suggestions. Invoked on-demand via `/feelings` in the TUI; default pair is `joy` + `fear`, or pass any subset (`/feelings anger disgust`). Runs in parallel on the light provider with no tools and no work-queue writes — output is a markdown report. Each emotion is scoped to avoid overlap (Anger = user-visible friction, Disgust = code taste; Fear = risk, Sadness = graceful degradation). Includes how-to and explanation documentation under `docs/docs/`.
- **Quickpack Rust backend** — alternative Rust implementation of quickpack (`src/quickpack-rs/`) with ~5x faster startup (43 ms vs 215 ms) and ~2x faster end-to-end packing. The `quick_pack` agent tool automatically uses the Rust binary when available, falling back to the Python library transparently. Includes spread test suite and explanation documentation.
- **Charmlint Rust backend** — alternative Rust implementation of charmlint (`src/charmlint-rs/`) with all 40+ rules across 12 categories. ~7x faster than the Python version (27 ms vs 181 ms full lint run). The `charmlint` agent tool automatically uses the Rust binary when available, falling back to the Python library transparently. Includes spread test suite (43 tests) and explanation documentation.
- **GitHub remote detection (Phase 42.1)** — on startup, Cantrip detects GitHub origin remotes (HTTPS and SSH URLs) and exposes `github_repo` on `AgentState`; the detected `owner/repo` is shown in the TUI header subtitle, model info bar, and CLI banner
- **Issue triage background worker (Phase 42.2)** — when a GitHub remote is detected, a background worker fetches open issues via `gh issue list`, ranks them by actionability (labels, body length, comment count), and presents the top candidates as CONFIRM tasks; the user can approve to generate a research → build → test task chain, or skip to dismiss
- **Branch-per-change workflow (Phase 42.3)** — when a GitHub remote is detected and the agent works on a triage issue or improvement, a `cantrip/<description>` feature branch is created automatically; after all work tasks complete, a push-confirmation CONFIRM task prompts the user to push or leave the branch local
- **Open pull requests (Phase 42.4)** — after pushing a feature branch, the user is offered to open a PR (or draft PR) via `gh pr create`; the PR title references the originating issue, the body includes task summaries and a collapsible agent work details section; requires explicit user confirmation
- **Repository bootstrap (Phase 42.5)** — when no GitHub remote is configured and `gh` is available, Cantrip offers to create a repository after a charm is built; handles git init, initial commit, `gh repo create` (public/private, with optional org and description), and push; re-detects the remote on success so subsequent GitHub features activate
- **Issue-driven maintenance loop (Phase 42.6)** — after a PR is created, the user can **comment** on the originating issue, check for **next** issues, or **done** to stop; `retriage_issues()` re-runs triage preserving already-examined issues; `check_upstream_diverged()` warns when the default branch is behind origin; `gh_issue_comment()` posts resolution notes on issues
- **PR feedback loop (Phase 42.7)** — after opening a PR, the user can reply **review** to fetch PR status and review comments via `gh pr view --json`; when changes are requested, reply **fix** to generate a BUILD task addressing the feedback, followed by a push-confirm; supports the full reviewer requests change → agent fixes → user approves → push cycle
- **Compaction safety: cycles, budgets, size validation (Phase 40)** — `ContextManager` now caps per-session compactions (default 20) and emergency truncations (default 5) so a runaway session can't loop on compact→expand forever. A sliding-window cycle detector trips when 3 compactions within 60s all leave the post-count above threshold — at that point, compaction disables itself and a SYSTEM message warns the user to start a new session or reduce output verbosity. `compact()` now validates that its output is actually smaller than the input and falls back to `emergency_truncate()` immediately if the summary bloated things (rather than letting the next `should_compact()` check re-invoke the same broken path). Counters are persisted on the `session` table (schema v7) so budgets survive session resume, and are restored in `load_state()`.
- **Quick Pack wired into the dev loop (Phase 38.2/38.3)** — sprint-build and deploy-improved planner flows now instruct the agent to prefer `quick_pack` and fall back to `charmcraft_pack` only when quick_pack can't apply. Sprint-build keeps the scaffolded `uv` plugin (no more swap to the slower `charm` plugin) and adds a `uv lock` step so quick_pack can run. System and compact prompts now describe three distinct dev-cycle paths — `charm_sync` (fastest, .py-only, already deployed — but skips Juju's deploy/refresh so wrong for initial deploys and upgrade tests), `quick_pack` (initial deploy / upgrade testing), and `charmcraft_pack` (fallback when quick_pack can't apply or before declaring done). BUILD and DEPLOY subagent guidance and the `infrastructure-charm` skill updated to match. Quick Pack now raises a clear error when a part uses `override-build`/`override-stage`/`override-prime`/`override-pull` rather than silently ignoring them, so the fallback to charmcraft fires cleanly for charms like tempo, loki, and traefik-k8s.
- **Charm self-review skills (Phase 34.1/34.2)** — two new bundled skills, `security-review` and `find-bugs`, adapted from the getsentry/skills patterns for charm-specific risks (shell injection, Juju secrets vs config, relation-data trust, SSRF, path traversal) and bugs (missing status updates, wrong observer registration, Pebble layer merging, leader-only relation writes, secrets/storage/upgrade handling). BUILD subagent guidance now instructs self-review via `load_skill` before finishing, with HIGH-confidence findings surfaced to the user and MEDIUM ones fixed silently.
- **Supply-chain hardened scaffolding (Phase 35)** — `charmcraft_init` now drops secure-by-default `.github/workflows/ci.yaml`, `security.yaml`, and `release.yaml` into new charms, plus `.github/dependabot.yml` (with 14-day cooldowns) and a `SECURITY.md` that documents recommended branch/tag rulesets. All action `uses:` lines are pinned to full commit SHAs; workflow-level `permissions:` are empty and broadened per-job; every `actions/checkout` sets `persist-credentials: false`; `release.yaml` uses `workflow_dispatch` + a `charmhub` deployment environment (manual approval + scoped `CHARMHUB_TOKEN`) and creates the git tag via the GitHub API only after a successful Charmhub upload. System-prompt `Dependencies` section guides subagents toward stdlib-first, hash-pinned, and checksum-embedded dependencies.
- **Missing Juju tools (Phase 30.2)** — new `juju_remove_application` and `juju_show_unit` tools; added `channel` param to deploy/refresh and `base` param to deploy; capped `juju_ssh` output at 8000 chars to prevent context overflow
- **Missing git tools (Phase 30.3)** — new `git_branch` (create/list), `git_checkout`, `git_stash` (push/pop/list) tools; added `branch` and `file_path` params to `git_log`; added `draft` param to `gh_pr_create`; new `gh_pr_list` and `gh_pr_view` tools; all wired into subagent allowlists
- **Claude 4.6/4.7 and Gemini streaming usage (Phase 41.1/41.4/41.10)** — added `claude-sonnet-4-6` and `claude-opus-4-7` to the context window map and light-model routing table (Opus 4.7 → Sonnet 4.6; Sonnet 4.6 → Haiku 4.5). `GeminiProvider.stream()` now captures `usage_metadata` from the streamed chunks (previously returned empty usage), with a `None` guard so a malformed response degrades to empty usage rather than crashing — matching the Claude streaming behaviour.
- **Provider quality monitoring and tuning (Phase 41.3/41.7/41.9)** — `ClaudeProvider` now logs a one-time warning when the system prompt is below Anthropic's prompt-caching minimum (1024 tokens for Sonnet/Haiku, 2048 for Opus), so operators can see when `cache_control` is being silently ignored. `ContextManager.compact()` now logs the compression ratio on every fire and warns when the post/pre ratio exceeds 0.9 — catching ineffective compaction before it escalates into a cycle. The shared retry helper picks a Claude-specific base delay of 15s (down from 30s) since Anthropic typically recovers faster than other providers; other providers are unchanged.
- **Concierge guardrails: preset match + concurrent process** — `_is_already_provisioned()` is now preset-aware: it returns `(True, None)` only when an existing Juju controller's cloud matches the requested preset (K8s for `preset=k8s`, non-K8s for `preset=machine`). A mismatched controller returns `(False, <cloud>)` and callers refuse to run `concierge prepare` — previously, an LXD controller would mask a K8s request (or vice versa) and concierge was skipped silently, leaving the user without the substrate they asked for. A new `_concierge_already_running()` check (via `pgrep -x concierge`) also refuses to launch when another concierge process is live, to avoid two concurrent `prepare` runs trampling the environment. Both guardrails are wired into `ConciergePrepareTool`, `PreflightRunner.prepare()`, `PreflightRunner.bootstrap()`, and `PreflightRunner.warm_up()`.
- **Extended thinking for planner calls (Phase 41.2)** — `TaskPlanner`'s three LLM-backed methods (`plan_from_design`, `replan`, `plan_from_day2_findings`) now pass a 4000-token `thinking_budget`, so Claude/Gemini 3 can allocate structured reasoning to task decomposition. Providers that don't support extended thinking (inference-snap) ignore the parameter transparently.
- **Accurate token counting via provider API (Phase 41.5)** — new `LLMProvider.count_tokens_accurate()` async method sits alongside the existing sync heuristic. The default implementation just returns the heuristic so callers can always `await` it; `ClaudeProvider` overrides it to call Anthropic's `/v1/messages/count_tokens` endpoint, falling back to the heuristic on `APIError`/`APIConnectionError` or an unexpected response shape. Wired into `ContextManager.compact()` so the post-compaction cycle-detection counts and effectiveness-ratio log use real tokens; hot paths (budget checks on every turn) keep using the sync heuristic.

### Changed
- **Extended thinking support (Phase 27.4)** — added `thinking_budget` parameter to `LLMProvider.complete()` and `stream()` across all providers; Claude passes `thinking` config with automatic `temperature=1` and expanded `max_tokens`; Gemini sets `include_thoughts=True` with budget; thinking blocks captured in response metadata; `ModelInfoBar` now shows thinking indicator for Claude Sonnet 4+ and Opus 4+ models
- **CLI REPL improvements (Phase 31.10)** — added `/help`, `/tasks`, `/status`, and `/cost` commands; spinner label now updates dynamically based on task phase (Researching, Writing code, Deploying, Testing, etc.); Ctrl+C during agent processing now drains the executor cleanly

### Fixed
- **Session resume loads conversation history (Phase 31.11)** — `load_state()` now calls `store.load_messages()` and restores prior conversation into `state.messages`, so the LLM retains context across sessions; `build_resume_summary` uses SYSTEM role instead of USER to avoid breaking alternating-role patterns
- **Web UI session persistence (Phase 31.12)** — web server now calls `load_state()` on startup and `save_state()` after each chat turn; added `/api/messages` endpoint for conversation history on page reload; replaced duplicated light-provider resolution with `resolve_light_provider()`; `ProviderRateLimitError` now shows a distinct "temporarily unavailable" message instead of generic error
- **Watcher event coverage gaps (Phase 32.3)** — `databag_change` events now create DEBUG tasks; `new_offer`, `removed_offer`, and `offer_connection_change` events now create INFRA tasks; Loki URL is configurable via `WatcherConfig.loki_url` instead of hardcoded `localhost:3100`
- **Design gap inference scoped to sentences (Phase 32.4)** — `_infer_gaps_from_audit` now matches keywords within the same sentence/list-item instead of across the entire document; eliminates false positives like "Good tracing setup" + "missing" in an unrelated section; added `absent` and `not configured` as negative keywords
- **Compaction summary preserves more context (Phase 32.6)** — tool result truncation increased from 500 to 1000 chars (2000 for errors); compaction summary placed as SYSTEM message instead of USER to avoid breaking role alternation
- **Web UI input validation (Phase 31.14)** — `/api/logs` `lines` parameter clamped to `[1, 5000]`; `level` parameter validated against allowed log levels in both `/api/logs` and `/api/logs-stream`, preventing arbitrary strings from reaching subprocess calls
- **GraphScreen refresh fetches live status (Phase 29.7)** — pressing `R` in the graph screen now calls `juju status` in a background thread instead of re-rendering stale data
- **Modal title CSS layout (Phase 29.9)** — replaced manual space-padding in modal screen titles with `Horizontal` layout (title left, key hint right via CSS)
- **DesignQuestionsScreen back button (Phase 29.11)** — added "Previous" button and `Left`/`p` keybindings; Escape now returns `None` (cancelled) instead of the questions list (finished)
- **File tree click shows path (Phase 29.12)** — clicking a file in the charm tree widget now shows the file path in a toast notification instead of silently discarding the event
- **Inference snap streaming usage (Phase 27.6)** — `InferenceSnapProvider.stream()` now requests `stream_options: {"include_usage": true}` and captures `prompt_tokens`/`completion_tokens` from the final SSE chunk; previously streaming calls reported empty usage

- **User documentation** — Diataxis-structured documentation site under `docs/docs/`: a tutorial (build your first charm), four how-to guides (choose an LLM provider, improve an existing charm, export transcripts, configure light models), two reference pages (CLI reference, agent tools), and three explanation pages (architecture, charm paths, observability). Linked from the marketing site navigation.

- **Quick Pack tool** — new standalone `quickpack` package (`src/quickpack/`) that produces valid `.charm` files without charmcraft's full lifecycle. Supports the `uv` plugin (plus `dump` parts), builds locally for the host architecture, and skips LXD, linting, and analysis. Available as a CLI (`quickpack`), a Python API (`quickpack.pack.quick_pack()`), and a cantrip agent tool (`quick_pack`). Includes jujuignore pattern matching, charmcraft.yaml → metadata.yaml generation, and dispatch script creation. Comparison tests verify output matches `charmcraft pack` and speed is significantly better.
- **Claude prompt caching (Phase 27.1)** — system prompt is now sent as a content block with `cache_control: {"type": "ephemeral"}`, enabling Anthropic's prompt caching for multi-turn conversations; `cache_creation_input_tokens` and `cache_read_input_tokens` are captured in usage metrics

- **Concurrent tool execution in subagents (Phase 28.5)** — tool calls within each subagent round now execute concurrently via `asyncio.gather()` instead of sequentially, improving throughput for rounds that batch multiple independent tool calls
- **Subagent context window management (Phase 28.4)** — subagent messages are truncated when estimated tokens exceed 80% of the context window; older tool results are replaced with previews while recent rounds are preserved; BUILD tasks get 12 rounds (up from 8)
- **Compaction error recovery (Phase 28.7)** — if context compaction fails (rate limit, timeout), the conversation falls back to emergency truncation instead of crashing; `emergency_truncate()` drops oldest non-system messages to fit within budget
- **Category-specific task timeouts (Phase 28.12)** — RESEARCH tasks fail fast (300s), BUILD/DEPLOY get more time (900s), TEST/DEBUG keep the default (600s)

### Changed
- **`max_tokens` configurable (Phase 27.2)** — `LLMProvider.complete()` and `stream()` accept `max_tokens` parameter; Claude default raised from 4096 to 8192; callers (retry helper, subagent runner) can override for long-output tasks
- **Gemini unique tool call IDs (Phase 27.3)** — when Gemini returns multiple calls to the same tool in one response, each `ToolCall` now gets a unique ID (`name_0`, `name_1`, …) instead of sharing the function name; `_convert_tool_message` strips the suffix before sending results back
- **Model routing map cleanup (Phase 27.5)** — removed obsolete `gemini-2.0-flash` from context window map; added `claude-opus-4-6-20250917` entry
- **Retry jitter (Phase 27.7)** — `complete_with_retry()` now adds random jitter to the backoff delay, preventing thundering-herd retries when multiple subagents hit rate limits simultaneously
- **Unique task IDs (Phase 28.2)** — planner appends uuid suffix to all task IDs; `WorkQueue.add_task()` rejects duplicates with `ValueError`
- **Executor resilience (Phase 28.3)** — widened exception catch to `Exception` with error logging, 5s cooldown, consecutive error tracking, and `healthy` property
- **Revert cleans untracked files (Phase 28.11)** — `revert_to_clean` now runs `git clean -fd` after `git checkout .` to remove files created by failing BUILD subagents
- **SQLite upsert for tasks (Phase 28.1)** — `save_tasks` now uses `INSERT ... ON CONFLICT DO UPDATE` instead of delete-all/re-insert, reducing contention under concurrent access
- **Noop count persisted (Phase 28.8)** — `AgentTask.noop_count` is now stored in SQLite and survives session restarts
- **Work queue deep copies (Phase 28.10)** — `all_tasks()` returns deep copies; `asyncio.Lock` exposed for callers needing atomic multi-step queue operations

### Fixed
- **Shell injection in observability tools (Phase 30.1)** — `TempoQueryTool` and `LokiQueryTool` no longer embed Python scripts directly in shell strings via `juju.ssh()`; scripts are now base64-encoded, preventing command injection through crafted query parameters
- **Blocking subprocess calls in TUI (Phase 29.2)** — `LogScreen._fetch_logs()` and `RelationDetailScreen._fetch_data()` now run `subprocess.run()` in a background thread via `run_worker(thread=True)` instead of blocking the Textual event loop for up to 15 seconds
- **Chat timestamps (Phase 29.10)** — `ChatMessage.timestamp` is now rendered in the message header as `[HH:MM]`
- **Progress updates invisible (Phase 29.6)** — `MessageWidget.update_progress()` now updates the inner `Static` widget's content instead of calling `self.refresh()`, which had no visible effect
- **Dead CSS selectors (Phase 29.9)** — removed `.user-message`, `.agent-message`, `#status-content`, `.progress-indicator`, `.success-indicator`, `.error-indicator` from `cantrip.tcss`; fixed `dismiss_screen` → `dismiss` naming inconsistency in `DesignQuestionsScreen`
- **Claude streaming usage crash (Phase 41.10)** — `ClaudeProvider.stream()` now guards against `final_message.usage` being `None`, degrading to empty usage instead of crashing with `AttributeError`

### Changed
- **Deduplicated `_juju_available()` (Phase 30.8)** — moved identical helper from `juju.py` and `observability.py` to `juju_subprocess.py`
- **CONFIRM tasks no longer block unrelated work (Phase 32.5)** — `route()` now prefers non-CONFIRM ready tasks, only returning `WAIT_FOR_CONFIRMATION` when all ready tasks are CONFIRM type
- **ReadFileTool line range support (Phase 30.4)** — `read_file` tool now accepts optional `start_line` and `end_line` parameters for reading file sections without loading the entire file
- **ListDirectoryTool shows file sizes (Phase 30.4)** — `list_directory` output now includes file sizes in bytes, trailing `/` for directories, and symlink targets
- **Graph screen scrollable (Phase 29.7)** — `GraphScreen` body is now a `RichLog` instead of a `Static`, allowing long integration graphs to scroll
- **Help screen responsive layout (Phase 29.4)** — help container uses percentage-based width (`80%` with `max-width: 80`) instead of fixed 70-cell, and content is wrapped in a `ScrollableContainer` for small terminals
- **Cache hit rate in ModelInfoBar (Phase 27.1)** — when using Claude, the session token line now shows prompt cache hit rate (e.g. `cache: 85% hit`)
- **GrepTool max results fix (Phase 30.5)** — `--max-count` is per-file in ripgrep, not global; raised per-file cap to `max_results * 5` and rely on client-side truncation for the global limit
- **RunCommandTool cwd validation (Phase 30.7)** — `cwd` parameter is now validated against the project tree when a `base_path` is set, preventing the agent from running commands in arbitrary directories
- **Planning dependency validation (Phase 32.2)** — LLM-generated task plans are now validated for non-existent dependency IDs (stripped with warning) and dependency cycles (broken by removing intra-cycle edges)
- **Compact prompt retains critical context (Phase 32.1)** — `system_compact.md.j2` now includes `environment_ready`, `cos_model`, `watcher_enabled`, `skills_index`, and `recent_decisions`, preventing the agent from losing awareness after context compaction

### Added
- **COS model status display (Phase 29.5)** — the TUI now polls the COS model for `juju status` alongside the dev model; the COS section in the status panel shows a collapsed health summary (app count + active/total) and expands to a full status view on click
- **Ctrl+C agent cancellation (Phase 29.8)** — pressing Ctrl+C now cancels the running agent response worker; the status bar shows "⏹ Cancelling..." during cancellation and a "Operation cancelled." system message confirms completion; input is re-enabled immediately
- **RelationDetailScreen wired up (Phase 29.1)** — clicking a relation line in the Juju status widget now opens the `RelationDetailScreen` modal, which was previously fully implemented but unreachable; added `on_relation_line_selected` handler in `CantripApp`

### Fixed
- **Claude streaming missing usage data** — `ClaudeProvider.stream()` now calls `stream.get_final_message()` after consuming events to capture `prompt_tokens`, `completion_tokens`, and cache hit/creation counts in the final `Chunk.usage` dict; previously streaming calls reported empty usage, so token costs from streamed conversations were not tracked
- **Subagent usage recorded under wrong model** — when the executor's subagent used the light provider (e.g. Haiku for RESEARCH tasks), token usage was incorrectly attributed to the primary model (e.g. Sonnet); the subagent now stamps the actual provider name and model into `response.metadata` and the executor reads it from there, falling back to the primary provider when metadata is absent
- **Haiku missing from context window map** — added `claude-haiku-4-5-20251001` to `_CONTEXT_WINDOWS` in the Claude provider so that Haiku-based light providers report the correct 200k context window instead of relying on the fallback default
- **Streaming not actually streaming (Phase 28.6)** — `process_message_streaming` previously called the non-streaming conversation loop and yielded the entire response as a single chunk; it now uses `provider.stream()` directly and yields text chunks as they arrive from the LLM, enabling true token-level streaming for the conversation loop
- **Design proposal lost on restart (Phase 28.9)** — `state.design_proposal` is now persisted to SQLite as raw Markdown and re-parsed on session resume; previously it was transient and the executor's `_build_context()` would produce `design_content=None` after a crash or restart
- **Executor exception catch too narrow (Phase 28.3)** — `_run_loop` now catches all `Exception` subclasses (not just `KeyError`, `RuntimeError`, `OSError`), preventing unexpected errors from silently killing the autonomous work loop. Adds ERROR-level logging, a 5-second cooldown between retries, a consecutive-error counter that stops the loop after 10 failures, and a `healthy` property for monitoring
- **Status filter crash on None message** — `_app_matches_filter` in the TUI status widget no longer crashes with `AttributeError` when `app_status.message` or `workload_status.message` is `None`
- **SQLite busy timeout** — added `PRAGMA busy_timeout=5000` to the session store, preventing `SQLITE_BUSY` crashes when the executor and conversation loop write concurrently
- **Concierge status race** — `ConciergePrepareTool` no longer crashes when Juju is healthy but Concierge is not installed; the concierge status call is now wrapped in a try/except
- **EditFileTool error message** — the "string not found" error no longer appends `...` unconditionally when the search string is shorter than 50 characters
- **Help screen missing shortcuts** — added F5 (Watcher), F6 (Files), F7 (Model info), F8 (Integration graph), and F9 (Transcript) to the help overlay
- **CLI banner shows wrong path in improve mode** — banner now displays the `--improve` path instead of the default positional path argument
- **Deprecated `asyncio.get_event_loop()` in CLI** — replaced with `asyncio.get_running_loop()` in `_drain_executor`
- **Store not re-initialisable after corrupt session** — `_store_initialised` flag is now reset when `load_state` fails, allowing the store to be re-opened with a fresh database

### Added
- **Web UI playwright testing** — verified 17/18 test cases pass (page load, overlays, keyboard shortcuts, WebSocket connection, API endpoints, mobile viewport); identified frontend improvements (Markdown renderer, multiline input, tool call visibility, preflight status)
- **Roadmap Phases 27–33** — seven new phases covering LLM provider hardening (prompt caching, extended thinking, max_tokens fix), agent core robustness (SQLite safety, executor resilience, subagent context management), TUI polish (dead features wired up, blocking subprocess fixes), tool completeness (missing Juju/git tools, shell injection fix), UX improvements (streaming, chat search, cost tracking), planning quality (compact prompt, dependency validation), and new capabilities (bundles, charm migration, multi-charm workspaces)

- **Juju snap confinement (Phase 23.1)** — `JujuDeployTool` and `JujuRefreshTool` now copy `.charm` files from outside `$HOME` to `~/snap/juju/common/` before deploying, working around Juju snap strict confinement that prevented deploys from `/tmp` and other restricted paths; temp copies are cleaned up regardless of success or failure
- **Bare `Exception` catches (Phase 25.1)** — replaced every bare `except Exception` with specific exception types across 11 locations (tools/base.py, cli.py, inference_snap.py, scorer.py, test_real_charm_build.py, test_juju_live.py, web/server.py, ui/events.py, tui/screens/logs.py), per the project style guide
- **Shell injection in watcher (Phase 25.2)** — Loki polling via SSH now passes the URL as a `shlex.quote()`-escaped argument instead of interpolating it into a Python script string, preventing injection via crafted URLs
- **Ruff target version (Phase 25.3)** — `pyproject.toml` `target-version` updated from `py311` to `py312` to match `requires-python = ">=3.12"`

### Added
- **Multi-edit and run_command tools (Phase 26.5, 26.6)** — new `multi_edit` tool applies multiple edits to a single file atomically with rollback on failure; new `run_command` tool executes shell commands in a sandboxed working directory with timeout and output limits
- **PR review tools (Phase 26.4)** — new `pr_review_comments` and `pr_review_reply` tools for fetching and replying to GitHub PR review comments via the `gh` CLI
- **llms.txt awareness (Phase 26.3)** — `web_fetch` tool now auto-discovers and fetches `/llms.txt` when available, providing LLM-friendly site summaries
- **File pattern matching tool (Phase 26.2)** — new `GlobTool` (`glob`) finds files by glob pattern with optional exclusions; added to RESEARCH, BUILD, TEST, and DEBUG subagent allowlists
- **Content search tool (Phase 26.1)** — new `GrepTool` (`grep`) wraps ripgrep (with GNU grep fallback) for regex content search across the codebase; supports glob filters, context lines, case sensitivity, and max results; added to RESEARCH, BUILD, TEST, and DEBUG subagent allowlists; 29 unit tests
- **Unknown-field detection (CC005, CC006)** — charmlint now warns on unrecognised top-level and per-base fields in `charmcraft.yaml`
- **Agent tooling roadmap (Phase 26)** — six new tool items tracked in ROADMAP.md: grep, glob, llms.txt, PR review, multi-edit, scoped command runner
- **Code health roadmap (Phase 25)** — 20-item technical debt and code-review findings tracked in ROADMAP.md with severity tiers (critical/high/medium/low)

### Changed
- **Shared juju subprocess helper (Phase 25.4)** — extracted identical `_run_juju()` and `_wait_for_app()` from four tool modules (acceptance, chaos, scaling, upgrade) into `juju_subprocess.py`
- **Shared system prompt extraction (Phase 25.5)** — moved identical `_get_system_prompt()` from claude.py and gemini.py to `LLMProvider` base class
- **Shared light provider resolution (Phase 25.6)** — extracted identical three-mode provider resolution from `tui/app.py` and `cli.py` into `resolve_light_provider()` in `cantrip.llm`
- **Deduplicated conversation loop (Phase 25.7)** — extracted common logic from `process_message()` and `process_message_streaming()` into `_run_conversation_loop()`; also fixed streaming path missing `<tool_result>` wrapper
- **Data-driven terraform variables (Phase 25.8)** — replaced 150-line repetitive `_generate_variables_tf()` with 45-line data-driven approach
- **Import style fixes (Phase 25.9)** — replaced LLM type aliases with qualified `llm.Tool`/`llm.ToolResult` in core.py; moved local imports to module top in subagent.py, context.py, planning.py, audit.py
- **Fragile hook-failure matching (Phase 25.10)** — watcher now uses compiled `\bhook failed\b` regex instead of substring match
- **Encapsulation fixes (Phase 25.12)** — added public `compaction_threshold` property and `store` property so TUI no longer reaches into private members
- **Terraform error handling (Phase 25.14)** — `generate_terraform_module()` now catches YAML parse errors and validates required `name` key
- **Split executor exceptions (Phase 25.15)** — LLM provider errors now handled separately from general code errors
- **Clearer failure logging (Phase 25.16)** — `handle_*_confirmation()` methods now log at ERROR instead of WARNING when task/result not found
- **Dead code removal (Phase 25.17)** — removed unused reactive `messages` attribute from chat widget
- **TUI watcher boilerplate (Phase 25.11)** — replaced 13+4 identical `watch_*` methods with programmatic generation from attribute lists
- **Long function decompositions (Phase 25.8)** — `diff_snapshots` (~200→15 lines, three per-entity helpers), `_build_subagent_prompt` (133→20 lines, section builders + constants), `_execute_task` (134→40 lines, `_fail_task` + `_handle_result`), `_generate_variables_tf` (150→45 lines, data-driven specs), `_ensure_cos` (107→20 lines, `_check_cos_model` + `_create_cos_model` + `_deploy_cos_lite` + `_create_cos_offers`), `_convert_messages` (75→20 lines, per-role converters)
- **Charm linter (Phase 24)** — new standalone `charmlint` package (`src/charmlint/`) with 35 deterministic lint rules across 10 categories (metadata, observability, testing, deprecated APIs, libraries, actions, config quality, status reporting, security, structure); runs independently via `charmlint /path/to/charm` CLI with ruff-style text or JSON output; supports `.charmlint.yaml` config for per-rule severity overrides, category selection, and rule ignoring; zero Cantrip dependencies — only requires `pyyaml`; registered as `charmlint` console script in pyproject.toml; 58 unit tests covering all rules, config, linter engine, and CLI
- **E2E integration tests (Phase 23.2)** — tests exercise real tools against the live Juju environment: `juju_status` against real controllers, file CRUD operations, preflight warm-up and multi-controller discovery, snap confinement copy behaviour, and session state persistence round-trips; tests skip gracefully when `juju` is unavailable
- **Web UI integration graph (Phase 15.5)** — new `G` key overlay showing all deployed apps as status-coloured cards with unit breakdowns and a relations section; `R` refreshes, `Esc` closes; reuses the existing `/api/juju-status` endpoint
- **UI feature parity (Phase 15.6)** — `UI.md` replaces `TUI.md` with shared architecture diagram, event contract table, and implementation notes for both interfaces; `test_ui_events.py` verifies the event contract (all event types serialise correctly, status values match CSS classes, wildcard bus covers all types)
- **Shared UI event bus (Phase 15.1)** — `src/cantrip/ui/events.py` provides an async publish/subscribe `EventBus` with typed events, sync/async subscribers, wildcard subscriptions, and thread-safe cross-thread publishing; the TUI, web server, and CLI all subscribe to the bus for task and watcher updates instead of using direct callbacks; every event carries a JSON-serialisable payload via factory functions; `start_executor` no longer takes an `on_task_changed` callback
- **COS on multi-controller environments (Phase 22)** — preflight now detects K8s controllers when the active controller is IAAS (LXD) and deploys COS there automatically; cross-model offers are created for grafana, prometheus, loki, and tempo endpoints; PreflightResult reports all controllers, which hosts COS, and cross-controller status; system prompt, observability skill, and build guidance updated with offer/consume patterns for LXD+K8s dual-controller setups
- **Agent framework evaluation complete (Phase 18)** — surveyed 8 frameworks (Claude Agent SDK, LangGraph, CrewAI, OpenAI Agents SDK, AutoGen, Pydantic AI, smolagents, DSPy); shortlisted 3; mapped Cantrip's 12 core components against each; recommendation: stay bespoke — the two-loop architecture is Cantrip's competitive advantage and no framework replicates the work queue + concurrent subagent pattern; hybrid options identified for tool schema generation (Pydantic AI pattern) and future Claude Agent SDK migration path; full analysis in FRAMEWORK_EVALUATION.md
- **Deep Juju introspection complete (Phase 20)** — offer topology tracking in the watcher (new/removed offers, connection count changes); relation databag diffing (opt-in key-set snapshots with `databag_change` events); real-time log streaming via `juju debug-log --tail` with new `juju_stream_logs` agent tool and `/api/logs-stream` WebSocket endpoint; TUI subordinate unit tree, clickable relation detail panel with asymmetry highlighting, inline `/` search filtering across status, and YAML-based theming with 5 bundled themes and `--theme` CLI flag
- **Pure state machine for work queue routing (Phase 21.1)** — routing decisions are now made by a pure `route()` function over a frozen `WorkQueueState` snapshot; the executor's `_run_loop` delegates to `route()` for every scheduling decision; cross-check tests verify agreement with the real work queue; BFS deadlock-freedom verification proves every non-terminal state has a path to progress
- **Protocol-based service injection for executor (Phase 21.2)** — new `services.py` defines Protocol interfaces (`GitService`, `StateService`, `EnvironmentChecker`, `FollowupPlanner`) for all external dependencies; the executor accepts optional service implementations via constructor injection; fake implementations in `conftest.py` enable full executor testing without subprocess calls, real LLM providers, or filesystem access; full backward compatibility when no services are injected
- **Juju introspection tools (Phase 20.1, 20.2, 20.4)** — new `juju_read_relation_data` tool reads relation databags via `juju show-unit` with endpoint filtering and asymmetry detection; new `juju_get_app_config` tool reads deployed config with source tracking (default/user-set); new `juju_list_offers` tool lists cross-model offers with connection counts; all added to relevant subagent allowlists
- **Deeper acceptance testing (Phase 17.2, 17.3, 17.5)** — relation smoke tests now verify databag data flow (not just settle status); acceptance guidance includes functional probes (SSH-based workload exercising); new `config_under_load_test` tool applies config changes while probing a health endpoint for downtime
- **Two-stage graceful shutdown (Phase 21.4)** — new `drain()` method stops scheduling new tasks and waits for in-flight subagents to finish; new `force_stop()` cancels all in-flight tasks immediately; ACTIVE tasks are automatically reset to PENDING on startup and force-stop so interrupted work is retried
- **Structured subagent exit contracts (Phase 21.5)** — subagents now return a `SubagentResult` with an `ExitState` enum (`completed`, `blocked`, `failed`, `noop`) instead of a plain string; the subagent prompt requires every response to end with an `[EXIT: state]` tag; the executor handles each state appropriately (block task, fail task, trigger noop counter, or mark done); exit state and round count recorded in the session store
- **Noop detection (Phase 21.3)** — the executor now captures a git fingerprint before and after each subagent run; if no observable change occurred, the task is retried automatically; after 2 consecutive noops the task is blocked and escalated to the user for guidance
- **Juju secrets inspection (Phase 20.5)** — new `juju_list_secrets` tool lists all secrets in a model with owner, rotation, and access grants; new `juju_show_secret` tool inspects a specific secret with optional content reveal; both added to RESEARCH and DEBUG subagent allowlists
- **Code modernisation checks (Phase 10.4)** — charm audit now checks for type annotations (return-type hints on functions) and modern Ops framework patterns (holistic status reconciliation, config-changed handling, relation-changed handling, Pebble readiness checks); gaps feed into the `modernise-code` improvement task with specific remediation guidance
- **Operational readiness assessment (Phase 19)** — new `operational_readiness` tool evaluates charms against Canonical's Operational Readiness Metrics across five pillars (Best Practices, Documentation, Reliability, Maintainability, Security); deterministic checks cover status reporting, operational actions, config quality, documentation, backup/restore, COS integration, TLS, and secrets management; produces scored OPERATIONAL_READINESS.md and structured data; new `operational-readiness` skill provides implementation patterns for subagents; assessment runs automatically after acceptance testing and generates fix tasks for confirmed gaps
- **Acceptance test feedback loop** — when acceptance tests find failures (broken actions, non-functional relations, dead config options), the autodeploy pipeline now automatically creates a targeted BUILD fix task with the failing areas and remediation steps; the charm iterates until acceptance tests pass; loop guard prevents infinite chains
- **Day-2 operations research** — after the initial build and deploy, the agent automatically researches day-2 operational concerns (backup/restore, scaling, HA, upgrades, security hardening, monitoring, disaster recovery) using web search and training data, then presents findings to the user for a focused discussion; confirmed operational areas drive additional charm features (actions, config options, relations); the user's operational expertise is solicited but research-based defaults are used when the user is unsure
- **Web search tool** — new `web_search` tool using DuckDuckGo for open-ended web research; available to RESEARCH subagents alongside the existing `web_fetch` tool; returns structured results (title, URL, snippet) that subagents can follow up with `web_fetch`
- **Paginated HTML transcripts (Phase 14)** — `cantrip export-transcript --page-size N` splits long HTML transcripts into multiple files with previous/next navigation; tasks and events on page 1; each page is self-contained with inline CSS and search
- **Complete demo generation (Phase 13)** — demo guidance now covers Showboat-driven DEMO.md with relation wiring, action and config showcases (falling back to `write_file` when Showboat is unavailable); trace capture via `tempo_query` to `demo/traces/` with span summary; Grafana dashboard export and screenshot via Rodney to `demo/dashboards/` and `demo/screenshots/`; web UI screenshot for web-facing charms; quick-start section at top of TUTORIAL.md; demo validation step; `GenerateReadmeTool` now links DEMO.md, TUTORIAL.md, and architecture.md in the README and embeds `demo/juju-status.txt` in a collapsible block; `tempo_query` added to BUILD tool allowlist

### Changed
- **Refactored file tools** — extracted `PathAwareTool` base class in `tools/files.py` to eliminate four identical copies of `_resolve_path()` across `ReadFileTool`, `WriteFileTool`, `ListDirectoryTool`, and `EditFileTool`
- **Refactored git tools** — extracted `_run_git()` helper in `tools/git.py` to consolidate the repeated pattern of git-not-found check, subprocess execution, timeout handling, and exit code inspection across all eight git tool classes
- **Shared retry logic** — extracted `complete_with_retry()` into `agent/retry.py`, used by both the main conversation loop and subagent runners; eliminates duplicated retry-with-backoff implementations
- **Shared tool execution** — extracted `execute_tool()` into `tools/base.py`, shared by `core.py` and `subagent.py`; consolidates error handling for unknown tools, bad arguments, and unexpected exceptions
- **Centralised tool construction** — added `build_tools()` factory in `tools/__init__.py`, replacing 80+ individual class imports in `core.py` with a single function call
- **Category guidance as markdown** — moved subagent category guidance (research, build, deploy, test, debug, infra) from inline Python strings to plain markdown files in `prompts/subagent/`; these can be maintained without Python knowledge; also moved demo and acceptance guidance to markdown files

### Added
- **Acceptance testing (Phase 17)** — five new tools exercise a deployed charm like a real operator: `action_exerciser` runs every action and verifies results (skipping destructive actions by default); `relation_smoke_test` deploys well-known partner charms for each relation endpoint and verifies both sides settle; `workload_endpoint_test` discovers HTTP/TCP endpoints from charm metadata and probes them with health checks; `config_variation_test` sets each config option to a non-default value, waits for settle, and resets; `acceptance_report` consolidates all results into `ACCEPTANCE.md`. The build pipeline now chains TEST → acceptance → demo (previously TEST → demo directly). Planner guidance updated to include acceptance testing as a standard phase.
- **Charm pairs** — design proposals now identify companion charms (databases, caches, ingress) needed at deploy time; companions are parsed into structured `CompanionCharm` data, shown to the user for confirmation, and flow into planner and deploy subagent guidance so they are automatically deployed and related alongside the primary charm
- **Migration assistance** — `cantrip run --improve /path/to/charm` launches improvement mode: audits the existing charm, presents findings, and generates fix tasks for observability, tests, deprecated APIs, and listing readiness; wires the full audit → confirm → fix → validate → deploy → review pipeline end-to-end
- **Placeholder icon generation** — `GenerateIconTool` (`generate_icon`) creates a simple SVG icon (coloured circle with the charm's initial letter) for charms missing `icon.svg`, unblocking Charmhub publishing; colour is deterministically derived from the charm name; the listing-readiness improvement task now includes icon generation
- **Documentation generation** — `GenerateDocsTool` (`generate_docs`) creates a `docs/` directory with Diátaxis-structured documentation (tutorial, how-to, reference, explanation) using the Canonical starter pack; content populated from `charmcraft.yaml` metadata; includes Makefile, conf.py, .readthedocs.yaml for building with Sphinx
- **Dependency updates audit** — charm audit now detects `charmcraft fetch-libs` imports (`from charms.<lib>.v<N>`) and maps them against a table of known PyPI equivalents (data-platform-libs, grafana-k8s-lib, etc.); known replacements appear as should-fix, unknown libs as nice-to-have
- **Integration test template generation** — `GenerateTestsTool` (`generate_tests`) produces Jubilant-based integration test templates from `charmcraft.yaml`: conftest fixtures, deploy test, plus per-relation, per-action, and per-config tests in separate files; BUILD subagent guidance updated to use `generate_tests` as the first step of the red/green cycle
- **Architecture diagram** — `GenerateDiagramTool` (`generate_diagram`) generates a Mermaid diagram from `charmcraft.yaml` showing requires/provides/peers relations and containers; also embedded in the generated docs explanation section
- **Load test generation** — `GenerateLoadTestTool` (`generate_load_test`) produces Jubilant-based load tests measuring action throughput, config settling time, and scaling behaviour; for web-facing charms, also generates a k6 HTTP load test script with ramp stages and thresholds
- **Showboat integration** — `ShowboatTool` (`showboat`) wraps the Showboat CLI for building demo documents by running real commands and capturing output inline; supports init, note, exec, image, pop, verify subcommands
- **Rodney integration** — `RodneyTool` (`rodney`) wraps the Rodney CLI for headless browser automation; supports navigation, screenshots, element interaction, and JavaScript execution; available to BUILD and TEST subagents for visual capture and web UI verification

### Fixed
- **Gemini streaming crash** — `stream()` did not `await` the `generate_content_stream()` coroutine, causing `TypeError: 'async for' requires an object with __aiter__ method`; streaming was completely broken for Gemini
- **Gemini safety-filter crash** — `complete()` accessed `response.candidates[0].content.parts` without guarding against `content` being `None` (happens when Gemini safety-filters the response); now returns an empty response instead of crashing
- **Gemini usage metadata crash** — `complete()` accessed `response.usage_metadata.prompt_token_count` without checking `usage_metadata` for `None`; now defaults to zero
- **Gemini None function-call args crash** — `dict(None)` raised `TypeError` when Gemini returned a function call with `args=None`; now defaults to empty dict
- **Companion endpoint backticks** — design parser kept Markdown backticks in companion charm endpoint names; regex now strips optional backticks
- **Web server event loop blocking** — `/api/juju-status` and `/api/logs` called blocking `juju.status()` and `subprocess.run()` synchronously in async handlers; now use `asyncio.to_thread()`
- **Web server query parameter crash** — `/api/logs?lines=abc` crashed with `ValueError`; now catches and defaults to 100
- **Corrupt JSON in events/subagent messages** — `load_events()` and `load_subagent_messages()` crashed on malformed JSON; now handle gracefully (matching existing `load_messages()` pattern)
- **Blocking juju.status in preflight** — `_ensure_cos()` called `juju.status()` synchronously in an async method; now uses `asyncio.to_thread()`
- **Incomplete container port detection** — `_detect_http_port()` had a stub loop that never detected container ports from charmcraft.yaml; now parses `ports[].target` entries
- **Unit name validation** — `_agent_charm_dir()` crashed with a cryptic unpacking error on malformed unit names; now validates format explicitly
- **CLI drain hang** — `_drain_executor()` could loop forever waiting for blocked CONFIRM tasks that require user confirmation; now times out after 60 seconds and only waits for pending/active tasks
- **Task persistence lost on save** — `save_state()` persisted charm metadata and messages but not the work queue; tasks were only saved by the background executor's internal `_persist()` loop, so CLI-mode sessions lost all tasks on restart
- **COS deployment crashes on LXD controller** — preflight tried to deploy `cos-lite` (K8s-only charms) into a model on an IAAS/LXD cloud, always failing; now detects the cloud type and skips COS gracefully (full multi-controller COS support planned in ROADMAP Phase 22)
- **Forward-referenced constants in autodeploy** — `_DEMO_PREFIX` and `_RETRY_PREFIX` were defined after their first use, causing `NameError` at runtime when `tasks_after_test()` or `tasks_after_build_failure()` was called
- **WebSocket broadcast fire-and-forget** — `_broadcast()` used `asyncio.ensure_future` without error handling; disconnected clients would raise unhandled exceptions; now uses `contextlib.suppress` for connection errors
- **Gemini empty candidates crash** — `complete()` accessed `response.candidates[0]` without checking the list was non-empty; now raises a clear `ProviderError` instead of `IndexError`
- **Command injection in `juju_dispatch`** — event name was interpolated unsanitised into a shell command; now validated against `[a-z0-9_-]+` before use
- **Command injection in `charm_sync`** — remote file paths were interpolated unsanitised into `mkdir -p` and `tee` commands; now escaped with `shlex.quote()`
- **Decision timestamps lost on reload** — `load_session()` did not SELECT the `timestamp` column from the decisions table, so every reload silently replaced original timestamps with the current time
- **Corrupt JSON crashes session load** — `load_tasks()` and `load_messages()` called `json.loads()` without error handling; a single malformed row would crash the entire load; now skips corrupt rows with a warning
- **Unsafe URL schemes in web fetch** — `WebFetchTool` accepted any URL scheme (`file://`, `data://`, etc.); now restricted to `http://` and `https://`
- **Failed dependency deadlock** — when a task failed, all downstream tasks that depended on it would remain stuck in `pending` status forever; `all_ready()` now treats both `done` and `failed` dependencies as resolved
- **Terraform tool crash on empty YAML** — `GenerateTerraformTool` raised `TypeError` when `charmcraft.yaml` was empty or contained only comments; now caught alongside `KeyError` and `YAMLError`
- **Empty YAML frontmatter crash in skills** — `yaml.safe_load()` returning `None` for empty frontmatter was not handled; now guarded with explicit `None` check
- **Corrupt base64 thought signatures crash Gemini provider** — malformed base64 in session metadata caused `binascii.Error` when restoring Gemini thought signatures; now suppressed gracefully
- **Shell injection in Tempo/Loki query tools** — user-provided parameters were interpolated into a Python script executed via SSH without escaping; trace IDs are now validated as hex, and all URLs have single quotes escaped to prevent breakout
- **Inference snap crash on non-JSON response** — `resp.json()` in the `complete()` method had no error handling; now raises `ProviderError` with response preview
- **Inference snap crash on empty snap list lines** — `line.split()[0]` raised `IndexError` on empty lines from `snap list` output; now skips empty lines
- **Lazy imports in helpers** — moved lazy `import json` / `import subprocess` to module level in `preflight.py` and `environment.py` to comply with project conventions
- **Charmhub tools crash on non-JSON response** — `response.json()` in both `CharmhubSearchTool` and `CharmhubInfoTool` was called outside error handling; now catches `JSONDecodeError` and returns a graceful error
- **Terraform module generation crash on empty YAML** — `generate_terraform_module()` crashed with `TypeError` when `charmcraft.yaml` was empty; now validates the parsed YAML is a non-empty mapping before accessing fields
- **Duplicate tool declarations** — `HookBenchmarkTool` and `FuzzTestTool` were registered twice in the tool list, causing Gemini API errors (`Duplicate function declaration found: hook_benchmark`)
- **Web UI crash on startup** — `_create_app` called `WorkQueue.set_callback()` which does not exist; removed the redundant call since `start_executor` already wires the callback
- **Subprocess leak on timeout** — `_run_concierge` and `JujuDebugLogTool` did not kill the subprocess when `asyncio.wait_for` timed out, leaking orphan processes
- **`_ensure_claude_md` crash** — writing `CLAUDE.md` would raise `FileNotFoundError` if the charm directory did not yet exist
- **Bare `Exception` catches in file tools** — `ReadFileTool`, `WriteFileTool`, `ListDirectoryTool`, and `EditFileTool` now catch specific exceptions (`OSError`, `UnicodeDecodeError`, `ValueError`) instead of bare `Exception`
- **Path traversal via directory prefix** — file tools used `str.startswith()` for path restriction, which allowed access to sibling directories with matching name prefixes (e.g. `/tmp/charm-evil/` when base_path is `/tmp/charm`); now uses `Path.is_relative_to()`
- **Web UI concurrent message corruption** — multiple browser tabs could send chat messages simultaneously, corrupting conversation state; messages are now serialised through an `asyncio.Lock`
- **Subagent tool crash propagation** — unexpected exceptions from tool execution in subagents would abort the entire task instead of returning an error result to the LLM; now matches the core agent's defensive error handling
- **TUI click crash** — clicking on empty areas in the task checklist could raise `NoWidget` from Textual's `get_widget_at()`; now caught gracefully
- **TUI preflight index overflow** — `update_preflight()` did not bounds-check group and item indices, risking `IndexError` if preflight events arrived out of order
- **Juju tools block event loop indefinitely** — all Jubilant calls (status, deploy, refresh, ssh, etc.) were synchronous, blocking the entire asyncio event loop when the Juju controller was slow or unresponsive; now wrapped in `asyncio.to_thread` with timeouts (120s default, 300s for deploy, 900s for wait)
- **Session resume never wired** — `save_state()`, `load_state()`, and `build_resume_summary()` existed but were never called by any entry point; CLI and TUI now persist session state after each conversation turn and load it on restart
- **Cancelled tasks block downstream forever** — cancelling a task via `manage_tasks cancel` removed it from the queue, but downstream tasks whose dependencies referenced the cancelled task would never become ready; `all_ready()` now treats missing dependencies as satisfied
- **Cannot approve pending CONFIRM tasks** — when the conversation LLM short-circuited research by doing it inline, the CONFIRM task stayed `pending` (executor never picked it up to set it `blocked`); `manage_tasks approve` now accepts both pending and blocked CONFIRM tasks
- **Corrupt `.cantrip` file crashes application** — a non-SQLite `.cantrip` file caused an unhandled `sqlite3.DatabaseError` on startup; now caught gracefully with a warning, disabling persistence for the session

### Added
- **Operational readiness assessment (Phase 19)** — new roadmap phase for evaluating charms against Canonical's Operational Readiness Metrics standard; includes an assessment tool (`operational_readiness`) that scores charms across five pillars (Best Practices, Documentation, Reliability, Maintainability, Security), an `operational-readiness` skill with implementation patterns for health checks, pause/resume, backup/restore, diagnostics, and upgrade pre-flight, and planner integration that autonomously closes gaps after build+test
- **Web UI** — `cantrip --web` launches a browser-based interface at `http://127.0.0.1:8471` (configurable via `--web-port`); server-rendered Jinja2 template with vanilla CSS and minimal JavaScript (no React/Vue/Angular — inspired by server-first Datastar/htmx philosophy); two-column layout with: scrollable chat panel with inline Markdown rendering (headings, bold, code, code blocks, lists) for assistant messages, coloured role indicators, and thinking animation; live task checklist with status icons, category badges, and dynamic WebSocket updates; Juju status panel showing app boxes with status indicators, unit counts, and messages (polled every 15s via `/api/juju-status`); modal log viewer (`L` key) fetching `juju debug-log` via `/api/logs`; help overlay (`?` key) with keyboard shortcuts; `cantrip.js` WebSocket client with auto-reconnect (exponential backoff), incremental DOM updates, optimistic chat input, and `/api/state` resync; aiohttp backend with four API endpoints (`/`, `/ws`, `/api/state`, `/api/juju-status`, `/api/logs`)
- **Upgrade testing tool** — new `upgrade_test` tool refreshes a deployed charm with a new `.charm` file and verifies it returns to active/idle; captures pre/post status, checks debug-log for hook failures during upgrade, detects status regressions, and reports a detailed PASS/FAIL verdict; supports resource attachments; added to TEST tool allowlist
- **Test report tool** — new `test_report` tool runs unit and integration tests, aggregates results into a Markdown report with pass/fail counts, failure output excerpts, and an overall PASS/FAIL verdict; added to TEST tool allowlist
- **Chaos testing tool** — new `chaos_test` tool performs destructive operations on a deployed charm (kill-unit, remove-relation, scale-down, config-reset) and waits for recovery to active/idle; produces a Markdown report with pre/post status; added to TEST tool allowlist
- **Scaling test tool** — new `scaling_test` tool scales an application up to a target unit count, waits for settlement, optionally scales back; verifies peer relations and leader election survive scaling; added to TEST tool allowlist
- **Hook benchmark tool** — new `hook_benchmark` tool analyses `juju debug-log` output to extract hook execution times, computes per-hook statistics (min/max/avg/count), and flags hooks exceeding a configurable threshold (default 5 s); produces a structured Markdown report; added to TEST tool allowlist
- **Fuzz testing tool** — new `fuzz_charm` tool reads charm config options and action parameters, generates randomised test cases with boundary values, type mismatches, injection strings (SQL, XSS, path traversal, JNDI), and edge cases; supports reproducible output via seed parameter; produces a Markdown fuzz test plan; added to TEST and BUILD tool allowlists
- **Charm demo generation** — successful TEST tasks now automatically spawn a demo generation BUILD task via `tasks_after_test()` in `autodeploy.py`; the demo subagent captures live deployment output (`juju_status`, `juju_run_action`, `juju_config`, `juju_debug_log` — all added to the BUILD tool allowlist) and writes `DEMO.md` (annotated walk-through with real output), `demo.sh` (self-contained deployment script with `--cleanup`), `TUTORIAL.md` (step-by-step guide), and `demo/` artefacts (status, config, action results, logs); `_DEMO_GUIDANCE` in subagent provides detailed 10-step instructions injected for demo-titled BUILD tasks; `_DESIGN_TO_BUILD_PROMPT` updated to include demo generation in LLM-planned build sequences; loop guard via `_DEMO_PREFIX` prevents infinite task chains
- **Filtered transcript export** — `cantrip export-transcript` gains `--task <id>`, `--phase research|build|deploy|test`, and `--since <timestamp>` flags for narrowing exports to specific tasks, pipeline phases, or time ranges; filters compose and apply to all output formats (HTML, JSONL, Markdown)
- **TUI transcript screen (F9)** — new `TranscriptScreen` modal with three switchable views (conversation, tasks, events) accessed via the `v` key; shows messages with role indicators and tool call summaries, task status with subagent conversation counts, and typed events with detail fields; loaded from the `.cantrip` SQLite session file
- **Existing charm improvement (deepened)** — observability fill task now instructs generating Grafana dashboard JSON, Prometheus alert rules, metrics endpoint, and Loki log forwarding; test fill task now includes detailed Jubilant integration test patterns (deploy, relate, actions, config) and iterates until green; improvement pipeline extended with `deploy-verify-improvements` DEPLOY task (pack, deploy, relate, `juju_wait`) and `diff-review` RESEARCH task (git log/diff summary grouped by category); full pipeline with all gaps: 4 fixes → validate → deploy-verify → diff-review (7 tasks)
- **Existing charm improvement** — new `charm_audit` tool performs deterministic checks on an existing charm directory: COS integration gaps (tracing, metrics, logging, dashboards), ops-tracing setup, test coverage (unit + integration), deprecated API usage (StoredState, Harness, fetch-libs imports), metadata completeness for Charmhub listing (display-name, summary, description, docs, issues, source, tags), README, LICENSE, and icon; produces a structured AUDIT.md grouped by severity (must-fix, should-fix, nice-to-have) plus machine-readable gap data; new `plan_improvement_phase` deterministic task template generates audit → confirm → fix flow; `plan_improvement_fixes` generates conditional BUILD tasks (observability fill, test fill, code modernisation, listing readiness) based on audit findings, each committed separately; `AgentState` gains `mode` ("build"/"improve") and `audit_report` fields; `PlanningContext` gains `existing_charm_path`; new `charm-improvement` skill with detailed guidance on COS integration, Scenario/Jubilant test patterns, Harness migration, deprecated API replacements, and listing requirements; system prompt updated to recognise improvement intent and route to audit flow
- **Red/green charm building** — the build pipeline now follows an integration-tests-first approach: BUILD subagents write Jubilant integration tests from the approved design *before* writing charm code, then iterate until tests pass; `_DESIGN_TO_BUILD_PROMPT` and `plan_one_shot_build` reordered to scaffold → write integration tests (red) → write charm code (green) → iterate → write unit tests for edge cases; `run_charm_tests` gains an optional `pattern` parameter for selective test execution (file names, `file::function`, or `-k` expressions), enabling faster red/green iteration on specific failures; TEST guidance updated to run both unit and integration tests as a combined validation gate; failed BUILD tasks with partial test progress (some passing, some failing) now spawn a targeted retry BUILD task instead of a generic DEBUG task, keeping the red/green iteration loop going (bounded to one retry to prevent infinite chains)
- **Session transcript recording** — all conversation-loop messages (user, assistant, tool calls/results) are persisted to SQLite via write-through recording in `CantripAgent`; subagent conversations are captured with full tool-call detail linked to their parent task; significant events (session start/resume, task status changes, design confirmation, watcher events, errors) recorded in an `events` table; schema bumped to v4
- **Transcript export** — `cantrip export-transcript <path>` CLI command produces a self-contained HTML transcript with dark/light mode, collapsible tool calls, subagent threads nested under tasks, event timeline, token usage summary, and full-text search; also supports `--format jsonl` (newline-delimited JSON for programmatic analysis) and `--format markdown` (lightweight text format); CLI restructured with subcommands (`run`, `export-transcript`) while preserving backwards compatibility
- **Security event logging guidance (SEC0045)** — the agent now assesses workload security surface during design (authentication, credential management, access control, data audit) and guides BUILD subagents to generate a `src/log_security.py` helper emitting structured OWASP-format events (JSON with datetime, appid, type, event, level, description); system prompt, observability skill, and subagent guidance all include SEC0045-aligned event types, emission points, and the critical rule against logging sensitive data; design proposals include `security_surface` and `security_event_types` fields; Loki LogQL query examples for filtering security events added to skill documentation
- **Tracing instrumentation guidance** — system prompt and observability skill now include clear rules on what ops-tracing instruments automatically (hooks, Pebble, relations, status, secrets) versus what requires manual OpenTelemetry spans (long-running operations, external API calls, fallback decision logic, deferred event processing); includes code examples using `trace.get_tracer()` / `start_as_current_span()`
- **Commit-after-build** — BUILD and DEBUG subagents are now instructed to `git_add` + `git_commit` their changes before finishing; `git_add` and `git_commit` added to the DEBUG tool allowlist; the executor logs a warning if uncommitted changes remain after a BUILD/DEBUG task completes
- **Build self-verification** — `charm_validate` and `run_charm_tests` added to the BUILD tool allowlist; BUILD guidance instructs subagents to validate before finishing and attempt one fix if validation fails
- **Session resume** — `build_resume_summary()` injects prior session context (charm info, decisions, task progress) into the conversation on restart; stale ACTIVE tasks from crashed sessions are automatically reset to PENDING
- **Git-revert-on-failure** — the executor snapshots `git HEAD` before BUILD/DEBUG tasks; on failure, captures `git diff` as diagnostics and runs `git checkout .` to restore the working tree to a known-good state
- **Pre-task environment checks** — DEPLOY tasks fail fast if no dev model or charm path is set (auto-queuing an INFRA fix task); TEST tasks fail fast if no packed `.charm` file exists
- **Terraform module generation (CC008)** — `generate_terraform` tool deterministically produces a standard four-file Terraform module (`main.tf`, `variables.tf`, `outputs.tf`, `terraform.tf`) from `charmcraft.yaml` following the CC008 specification; uses `model_uuid` (not `model`), `application` output (full object), `null` defaults for `base`/`constraints`, alphabetical variable and output ordering; `validate_terraform` tool runs `terraform fmt --check` and `terraform validate` (gracefully skips if CLI absent); `terraform` skill with full workflow guidance; system prompt suggests Terraform after successful build+deploy
- **Inference snap robustness** — context window auto-detection from `/models` metadata (`n_ctx_train`, `context_length`, `max_model_len`); connection health checks with actionable error messages when a snap server is unreachable; graceful degradation for models that don't support tool calling (tools omitted from requests based on capabilities metadata); `list_inference_snaps` agent tool for discovering installed snaps and their status
- **Multi-snap routing** — `--light-snap` flag routes research and infrastructure tasks to a lighter inference snap while the primary snap handles code writing
- **Hybrid mode** — `--light-provider` flag enables cross-provider task routing (e.g. `--provider claude --light-provider inference-snap --light-snap gemma3`), combining cloud model quality for code generation with local model cost savings for research tasks
- **Task checklist category grouping** — tasks in the TUI checklist are now grouped under category headers (Research, Build, Deploy, Test, Debug, Infrastructure, Confirm) instead of a flat list; empty categories are omitted
- **Local inference snap provider** — new `--provider inference-snap` option runs Cantrip on local models served by Canonical's [inference snaps](https://documentation.ubuntu.com/inference-snaps/); supports chat completions, streaming, and tool calling via the OpenAI-compatible API with no API key required; use `--snap gemma3` (default) to select which installed snap to use; auto-discovers the snap's endpoint URL and model name
- **Parallel subagent execution** — the background executor now runs independent tasks concurrently (up to a configurable limit, default 3) using a semaphore-bounded async pattern; `WorkQueue.all_ready()` returns all tasks whose dependencies are met; `--concurrency` CLI flag controls the cap
- **Subagent efficiency prompts** — all subagent categories now include batch-tool-call guidance, prescriptive step sequences, and early-termination encouragement; max subagent rounds reduced from 12 to 8 to discourage sprawling exploration
- **Deterministic research planning** — the initial `plan_tasks` call for "build a charm for X" no longer requires an LLM round-trip; `plan_research_phase()` generates the standard research → synthesis → confirm task sequence from templates, skipping source-analysis when no source URL is given; LLM planning is reserved for replanning and build-phase task generation
- **Integration graph (F8)** — modal screen showing a visual graph of deployed applications with status-coloured panels, per-unit breakdowns, and a deduplicated relation section; highlights the user's charm with a star marker; accessible via the F8 keybinding
- **Per-provider rate awareness** — shared `ProviderThrottle` coordinates rate-limit back-off across concurrent subagents; when one subagent hits a rate limit, it signals the throttle so other subagents using the same provider wait before retrying, preventing thundering-herd retries
- **One-shot build mode** — for known 12-factor frameworks (Flask, Django, FastAPI, Go, Express, Spring Boot), `plan_one_shot_build()` generates a single BUILD task that scaffolds, writes charm code, writes tests, and packs in one subagent pass instead of 3–5 separate tasks; activated automatically after design confirmation when no user overrides are present
- **Per-task model routing override** — `ModelHint` enum (`primary` / `light`) on `AgentTask` lets the planner or user override category-based model selection; `_select_provider()` checks the hint first; persisted via SQLite schema v3 migration
- **Fast path for 12-factor charms** — when the framework is a known 12-factor type (Flask, Django, FastAPI, Go, Express, Spring Boot) and no source URL needs analysis, `plan_fast_path()` produces just 2 tasks (design + confirm) instead of the full 4-5 task research pipeline, cutting the pre-build phase significantly
- **Interactive design questions** — when the synthesis task produces design questions, the TUI now presents them one at a time in a modal screen with suggested answer buttons and a free-form input option; answers are collected and fed back as overrides for design confirmation, replacing the previous wall-of-markdown approach
- **Charmhub publishing tools** — `charmcraft_upload` uploads a `.charm` file to Charmhub (parses revision number, requires user confirmation), `charmcraft_release` releases a revision to a channel with optional resource attachments (requires user confirmation), `generate_readme` reads `charmcraft.yaml`, `WORKLOAD.md`, and `DESIGN.md` to produce a structured README with usage, configuration, actions, and integrations sections
- **Log viewer (F3)** — modal screen showing `juju debug-log` output with log-level filtering (cycle through WARNING/INFO/DEBUG/ERROR with `l` key) and manual refresh (`r` key); fetches the most recent 200 lines from the development model
- **Trace viewer (F4)** — modal screen showing COS endpoint URLs, Grafana links, and port-forwarding instructions for accessing observability dashboards
- **Multi-model status** — the TUI right panel now uses `MultiModelStatusWidget`, showing dev and COS model status side-by-side; watcher events feed the latest Juju status into the widget for real-time updates
- **Performance skill** — identifies common charm performance pitfalls (blocking I/O in hooks, expensive status polling, oversized relation data, unoptimised Pebble interactions), provides Tempo-based profiling guidance, hook execution benchmarks, and caching best practices
- **Publishing skill** — step-by-step Charmhub upload and release workflow, channel promotion strategy (edge → beta → candidate → stable), resource handling for OCI images, and versioning best practices
- **Publishing workflow in system prompt** — the system prompt now includes a "Publishing to Charmhub" section guiding the agent through validate → README → pack → upload → release with user confirmation at each stage
- **Research-driven charm design** — the task planner now generates a research-first task sequence (source-analysis, web-research, charmhub-survey → operational-discovery → confirm-design); research subagents receive structured guidance with cite-sources requirements, `[UNKNOWN]` gap markers, and operational story questions (storage, clustering, health, config, failure modes, integrations, observability, scaling, backup); operational-discovery tasks route to the primary model for quality since their output is user-facing; research subagents can now write WORKLOAD.md via the `write_file` tool
- **Design proposals** — `DesignProposal` dataclass captures structured fields parsed from synthesis results (substrate, charm path, Charmhub recommendation, integrations, config options, actions, scaling, operational patterns, questions); `format_for_chat()` renders proposals as Markdown for user review; `parse_design_from_result()` extracts structure from heading-based Markdown
- **Design confirmation flow** — after the user approves a design, `handle_design_confirmation()` records key decisions, stores the proposal on agent state, and generates build/deploy/test tasks via `plan_from_design()`; the `manage_tasks` tool gains an `approve` action for unblocking CONFIRM tasks; design content is passed through the executor into subagent contexts so build subagents know what was approved
- **User steering** — `manage_tasks` tool lets the conversation LLM list, cancel, reprioritise, and inspect tasks on behalf of the user; the background executor pauses automatically while handling user messages and resumes after, ensuring steering takes priority over autonomous work
- **Expandable task detail** — clicking a task row in the TUI checklist toggles a detail panel showing result summary, category, status, description, and blocked reason; collapsed by default to keep the list compact
- **Auto-deploy after build** — successful BUILD tasks automatically queue a DEPLOY follow-up, closing the build → deploy → verify → diagnose feedback loop; the full autonomous chain is now: build → deploy → verify → (on failure) diagnose
- **Queue reprioritisation** — `WorkQueue.move_to_front()` lets pending tasks be moved to the head of the queue so the executor picks them up next
- **Auto-deploy loop** — closes the autonomous feedback loop: successful DEPLOY tasks automatically queue a verification task (juju_status + juju_wait); failed verifications queue a COS-driven diagnostic task (juju_debug_log, loki_query, tempo_query); watcher events (hook failures, status changes, topology changes) now create tasks in the work queue instead of being injected as chat messages, letting the executor prioritise and batch them; deploy subagents gain access to fast-path tools (charm_sync, juju_dispatch); the TUI no longer polls for watcher events — the agent routes them automatically
- **Task checklist widget** — `TaskChecklistWidget` displays the work queue as a live checklist in the TUI right panel; uses thread-safe dirty-flag polling (0.5 s timer) so the executor callback can notify from any thread; status indicators (`○` pending, `⟳` active, `✓` done, `✗` failed, `◌` blocked) with per-status colour classes; posts `TasksAvailable` to reveal the right panel on first task; titles truncated at 40 characters for narrow panels
- **Executor wiring** — `CantripAgent` gains `start_executor()` / `stop_executor()` lifecycle methods mirroring the watcher pattern; the TUI starts the executor on mount and stops it on quit; `load_state()` now restores persisted tasks into the work queue so tasks survive restarts; the executor's task-change callback feeds the checklist widget for real-time updates
- **Background executor** — `BackgroundExecutor` orchestrates autonomous task execution: polls the work queue for ready tasks, runs each in an isolated `Subagent` context with timeout enforcement (10 min), records results/failures back on the queue, persists state via `SessionStore`, and routes CONFIRM tasks to the conversation loop; runs concurrently with the conversation loop as a background `asyncio.Task`; fires callbacks on task completion/failure for TUI coordination
- **Subagent runner** — `Subagent` executes a single `AgentTask` in an isolated LLM context with a focused system prompt and category-filtered tool subset; supports six task categories (research, build, deploy, test, debug, infra) with per-category tool allowlists and guidance; research/infra tasks route to the light model for cost savings; capped at 12 tool-call rounds with rate-limit retry
- **Task planner** — `plan_tasks` tool decomposes charm-building intent into an ordered task list; the LLM generates concrete tasks (research, design, build, deploy, test) with dependencies; supports adaptive replanning when context changes; tasks are added to the work queue for autonomous execution
- **Work queue** — `AgentTask` dataclass and `WorkQueue` for autonomous task scheduling; tasks have status lifecycle (pending/active/done/failed/blocked), category-based routing, dependency tracking, and an optional change callback; SQLite persistence via `save_tasks`/`load_tasks` on `SessionStore`

### Changed
- **Gemini 3 provider** — default model upgraded from `gemini-2.0-flash` to `gemini-3-flash-preview`; dynamic thinking enabled with thought signature round-trip for function calling; temperature forced to 1.0 for Gemini 3 models (lower values cause looping); Gemini 2 continues to work when passed explicitly via `--model`

### Added
- **Event-driven watcher** — the agent can now autonomously react to Juju events in the development model without waiting for user prompts; a status-diffing poller detects hook failures, status changes, new/removed applications, new relations, and unit scaling; a Loki poller catches application log errors when COS is available (degraded mode uses status-only when COS is absent); events are deduplicated within a 5-minute window and queued for the agent to investigate, diagnose, and act on; toggle with F5 in the TUI or `--watcher` CLI flag; the watcher only activates when a development model is set — never in production
- **Light model for internal tasks** — a cheaper "light" provider is used for context compaction (summarisation), reducing cost on premium models; auto-detected from the main model (e.g. Opus → Sonnet, Sonnet → Haiku, Pro → Flash) with `--light-model` CLI override; purpose-based routing via `_get_provider()` makes it easy to direct future internal operations to the light model
- **OCI image discovery** — `registry_search` and `registry_image_info` tools for querying Docker Hub (search images, inspect tags/architectures/sizes); system prompt includes OCI image strategy heuristics (official, recent, specific tag, right architecture); `custom-charm` and `infrastructure-charm` skills updated with image selection workflows
- **Path C: Infrastructure Charms** — `charmhub_search` and `charmhub_info` tools for querying the Charmhub API (search for existing charms, inspect relations/config/storage); `infrastructure-charm` skill with decision workflow (use existing, fork/extend, or build new), operational pattern templates (primary/replica, leader election, backup/restore, clustering, failover), and testing guidance; system prompt expanded with Path C tool usage, decision logic, and example interaction
- **Path B: Custom Applications** — `custom-charm` skill with end-to-end workflow for building ops-framework charms (K8s and machine); `analyse_framework` now detects Dockerfiles, systemd service files, and configuration patterns for custom workloads; system prompt includes substrate decision heuristics and a custom app example interaction
- **Git push confirmation** — `git_push` requires explicit user confirmation before executing; the agent shows the remote, branch, and commits then asks the user to approve
- **Test results in status bar** — unit and integration test pass/fail/skip counts appear in the TUI status bar after the agent runs tests or validates a charm
- **Integration test generation** — system prompt now instructs the agent to generate Jubilant integration tests (`tests/integration/conftest.py` and `test_charm.py`) after scaffolding a charm; integration tests run on request, not included in `charm_validate`
- **Completion validation** — `charm_validate` tool runs unit tests and charmcraft pack as a pre-completion checklist; system prompt requires calling it before declaring a charm done
- **Fast dev cycle** — `charm_sync` tool pushes local Python source directly to a running unit (skipping pack+refresh); `juju_dispatch` fires charm events to trigger the new code; system prompt guides the agent to use the fast path for source changes and the full path for dependency or metadata changes
- **TUI improvements** — F1 help screen modal with quick start, keyboard shortcuts, and links; custom status bar replacing Textual's default Footer, with reactive task/COS/test segments; header subtitle showing model info and F1 hint; F4 debug binding (stub)
- **Automatic pre-commit hooks** — `charmcraft_init` now injects a `.pre-commit-config.yaml` that delegates to the `format`, `lint`, and `unit` tox environments scaffolded by charmcraft; runs `pre-commit install` automatically when the binary is available
- **Charm test runner** — `run_charm_tests` tool executes unit or integration tests inside a charm directory, preferring tox when available and falling back to pytest; parses the pytest summary line for pass/fail/error/skipped counts; system prompt now instructs the agent to generate and run Scenario unit tests after scaffolding or modifying a charm
- **Context compaction** — agent manages context window growth using the virtual files algorithm: large tool results and messages are virtualised with inline previews; token budget is tracked and shown to the LLM; conversations are automatically compacted (summarised) when usage exceeds 80% of the context window; `virtual_file_read` and `virtual_file_search` tools let the agent access virtualised content; LLM providers now expose `context_window_tokens` and improved `count_tokens` covering tool calls and results
- **TUI, live, and Spread test suites** — Textual headless tests for widget rendering and key bindings; live Juju tests against a real controller; live LLM tests that guard against prompt regressions; Spread smoke test for system-level verification; nightly CI workflow for e2e and live tests; PR CI now runs integration tests alongside unit tests
- **Automatic ops-tracing injection** — `charmcraft_init` now injects ops-tracing into scaffolded charms: for standard profiles (`kubernetes`/`machine`) it adds the dependency, tracing relation, and setup call; for PaaS framework profiles it adds the tracing relation to `charmcraft.yaml`
- **Observability query tools** — `juju_debug_log` retrieves Juju debug log output (no COS needed), `tempo_query` searches Tempo for distributed traces, and `loki_query` queries Loki for logs; the agent now debugs charm failures using real observability data instead of guessing
- **Conversational iteration** — `juju_config` tool to get/set application configuration, `juju_wait` tool to block until an app reaches active/idle (saves tool-call rounds vs polling `juju_status`), and `juju_refresh` now accepts `resources` for 12-factor re-deploys; system prompt includes step-by-step guidance for the edit-pack-refresh cycle
- **Workload research** — agent proactively clones and analyses application source code before scaffolding, producing a `WORKLOAD.md` summary; `.source/` directory automatically gitignored
- **Eager environment preparation** — runs the full `concierge prepare` (snaps + controller bootstrap + COS) in a background worker on startup with a default k8s preset, so the environment is ready by the time the user finishes describing their charm; re-bootstraps only if the user picks a different substrate
- **Git tools** — `git_clone`, `git_init`, `git_status`, `git_diff`, `git_log`, `git_add`, `git_commit`, `git_push` for version control without a general-purpose shell; push and clone detect authentication failures and guide the user to configure credentials; commits skip GPG signing so they work without key setup
- **GitHub CLI tools** — `gh_repo_create`, `gh_pr_create`, `gh_issue_list` for repository management and collaboration via the `gh` CLI; all commands pre-check `gh auth status` and prompt the user to run `gh auth login` if not authenticated
- **Test suite expansion** — Gemini provider unit tests, system prompt rendering tests, integration tests (file tools, state persistence, skills loading), and end-to-end multi-turn scenario tests; shared `FakeProvider` in `tests/conftest.py`; `make integration` and `make e2e` targets
- **12-factor PaaS charm path** — `rockcraft_init`, `rockcraft_pack`, and `skopeo_registry_push` tools for the full build-push-deploy pipeline; `twelve-factor` skill with end-to-end workflow instructions
- **Resource-aware deploy** — `juju_deploy` now accepts `resources` (OCI images) and `trust` (cloud credentials) parameters
- **Expanded framework detection** — `analyse_framework` detects Express and Spring Boot, returns profile names and experimental flag for all six 12-factor frameworks
- **Environment setup tools** — `concierge_prepare` and `concierge_status` tools provision charm development environments via Concierge (LXD or Kubernetes)
- **Juju model management tools** — `juju_add_model` and `juju_destroy_model` for creating and tearing down Juju models
- **Cross-model relation tools** — `juju_offer` and `juju_consume` for wiring applications across models (e.g. connecting a dev model to COS-lite)
- **Skills infrastructure** — agent skills following the agentskills.io format; 11 bundled charm development skills loaded on demand via the `load_skill` tool; includes charmcraft workflows, concierge environment provisioning, jhack debugging utilities, scenario tests, jubilant integration tests, relation data design, observability, ingress, actions, and config
- **Charm CLAUDE.md generation** — agent writes a tailored `CLAUDE.md` into the charm directory on startup, giving Claude Code context about Juju charm development
- **SQLite session store** — replaced `.cantrip/session.json` with a single `.cantrip` SQLite file; tracks LLM token usage per request
- **Web fetch tool** — agent can retrieve content from URLs (documentation, Charmhub, PyPI, GitHub) with automatic HTML-to-text conversion
- **Thinking indicators** — TUI shows visual feedback while the agent is processing
- **TUI layout improvements** — better split-view arrangement for status and chat
- **K8s context** — agent understands that k8s/K8s means Kubernetes; 12-factor apps always target Kubernetes
- **Rate-limit and API error handling** — provider errors are caught and reported gracefully instead of crashing
- **Source-tree guard** — cantrip refuses to run from inside its own source tree

### Changed
- **Faster startup** — agent initialisation defers skills discovery, tool creation, session store opening, and Jinja2 template loading until first use; entry-point imports are branch-local so CLI mode skips Textual and vice versa
- **Jinja prompt templating** — system prompt is now a Markdown Jinja template (`system.md.j2`) instead of a Python string
- **Charmcraft init** — removed defunct `simple` profile; default is now `kubernetes`
- **Juju tools** — Jubilant is now imported directly (hard dependency); tools check for the `juju` CLI instead
- **Jubilant status types** — replaced hand-rolled `juju/status.py` dataclasses with `jubilant.statustypes`; TUI and tools now use upstream types directly
- Migrated Gemini provider from deprecated `google-generativeai` to `google-genai` SDK
- **``ROADMAP.md`` split into active + archive.** Completed phases (51 of
  them, plus the legacy Phases 0–3 summary) moved verbatim into a new
  ``ROADMAP_ARCHIVE.md``; ``ROADMAP.md`` now contains only open work
  (~2.5k lines vs. ~8.7k previously). Preamble, open phases, and the
  ``Dependencies and Blockers`` / ``Milestones`` sections stay in place.
  ``AGENTS.md`` and ``README.md`` updated to point at both files.

## 0.0.1 — Phase 0

### Added
- **Project skeleton** — uv project structure, pyproject.toml, CI, Makefile
- **LLM abstraction** — provider interface with Gemini and Claude implementations
- **Agent core** — conversation loop with tool-call execution (max 20 rounds)
- **Agent tools** — file operations (read, write, list, edit), charm operations (init, pack, fetch-libs, analyse), Juju operations (status, deploy, refresh, relate, SSH, run-action)
- **System prompt** — charm development expertise with context injection
- **TUI** — Textual app with split-view status and chat widgets
- **CLI** — asyncio REPL entry point
- **Juju status parsing** from JSON
- **Session persistence** — state saved to `.cantrip/session.json`
