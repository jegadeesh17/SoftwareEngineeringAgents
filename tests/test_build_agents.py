import json
import re

import pytest

from engine import build_agents

QA_TOML = """
[roles.qa-tester]
description = "Runs tests"
claude_tools = ["Read", "Bash"]
antigravity_tools = ["view_file", "run_command"]
runs_for = "always"
slots = ["pipeline"]
delegate_when = "after each task"
produces = "test results"
"""

ORCH_TOML = """
[roles.orchestrator]
description = "Leads the team"
main_agent = true
antigravity_tools = ["view_file", "invoke_subagent"]
"""

ORCH_BODY = "# Lead\n\n<!-- TEAM_TABLE -->\n"

QA_BANNER = (
    "<!-- GENERATED from agents/qa-tester.md — edit the source and run "
    "python -m engine.build_agents -->\n\n"
)


ICON_STUB = b"\x89PNG\r\n\x1a\n\x00\xff stub icon\r\n"


def make_source(root, toml_text, prompts):
    src = root / "agents"
    src.mkdir()
    (src / "roles.toml").write_text(toml_text, encoding="utf-8")
    for name, body in prompts.items():
        (src / f"{name}.md").write_text(body, encoding="utf-8")
    # The plugin target ships copies of the team files, so every source tree needs them
    for source in [s for s, _ in build_agents.PLUGIN_TEAM_FILES] + [build_agents.PLUGIN_README_SOURCE]:
        (root / source).parent.mkdir(parents=True, exist_ok=True)
        (root / source).write_text(f"stub {source.name}\n", encoding="utf-8")
    # Not valid UTF-8, so the icon must be copied as bytes
    (root / build_agents.PLUGIN_ICON_SOURCE).write_bytes(ICON_STUB)
    return root


def test_claude_agent_has_frontmatter_and_verbatim_body(tmp_path):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n\nRun the tests.\n"})

    assert build_agents.main([], root=tmp_path) == 0

    text = (tmp_path / ".claude" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
    assert text == (
        "---\n"
        "name: qa-tester\n"
        'description: "QaTester: Runs tests Part of the /orchestrate engineering team: use only when the orchestrator delegates to it."\n'
        "tools: Read, Bash\n"
        "model: inherit\n"
        "---\n\n"
        + QA_BANNER
        + "# QA\n\nRun the tests.\n"
    )


def test_antigravity_agent_lists_tools_and_is_a_subagent(tmp_path):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n\nRun the tests.\n"})

    assert build_agents.main([], root=tmp_path) == 0

    text = (tmp_path / ".agents" / "agents" / "qa-tester" / "agent.md").read_text(encoding="utf-8")
    assert text == (
        "---\n"
        "name: qa-tester\n"
        'description: "QaTester: Runs tests Part of the /orchestrate engineering team: use only when the orchestrator delegates to it."\n'
        "tools:\n"
        "  - view_file\n"
        "  - run_command\n"
        "model: inherit\n"
        "mainAgent: false\n"
        "subagent: true\n"
        "---\n\n"
        + QA_BANNER
        + "# QA\n\nRun the tests.\n"
    )


def test_orchestrator_is_antigravity_main_agent_and_claude_slash_command(tmp_path):
    make_source(tmp_path, ORCH_TOML, {"orchestrator": ORCH_BODY})

    assert build_agents.main([], root=tmp_path) == 0

    agy = (tmp_path / ".agents" / "agents" / "orchestrator" / "agent.md").read_text(encoding="utf-8")
    assert "mainAgent: true\nsubagent: false\n" in agy
    assert "  - invoke_subagent\n" in agy
    command = (tmp_path / "templates" / "claude" / "orchestrate.md").read_text(encoding="utf-8")
    assert command == (
        "---\n"
        'description: "Orchestrator: Leads the team"\n'
        "---\n\n"
        "<!-- GENERATED from agents/orchestrator.md — edit the source and run "
        "python -m engine.build_agents -->\n\n"
        "# Lead\n\n"
        "| Agent | Id | Runs for | Slots | Delegate when | It produces |\n"
        "|---|---|---|---|---|---|\n"
    )
    assert not (tmp_path / ".claude" / "agents").exists()


def test_description_with_quotes_and_colons_is_escaped(tmp_path):
    toml_text = QA_TOML.replace('"Runs tests"', "'Checks \"edge\" cases: all of them'")
    make_source(tmp_path, toml_text, {"qa-tester": "# QA\n"})

    assert build_agents.main([], root=tmp_path) == 0

    text = (tmp_path / ".claude" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
    assert 'description: "QaTester: Checks \\"edge\\" cases: all of them Part of the /orchestrate engineering team: use only when the orchestrator delegates to it."\n' in text


def test_crlf_unicode_source_produces_lf_utf8_output(tmp_path):
    make_source(tmp_path, QA_TOML, {})
    (tmp_path / "agents" / "qa-tester.md").write_bytes("# QA\r\n\r\nFail fast — always.\r\n".encode("utf-8"))

    assert build_agents.main([], root=tmp_path) == 0

    data = (tmp_path / ".claude" / "agents" / "qa-tester.md").read_bytes()
    assert b"\r\n" not in data
    assert data.endswith("# QA\n\nFail fast — always.\n".encode("utf-8"))


@pytest.mark.parametrize(
    "toml_text, prompts, message",
    [
        (QA_TOML, {}, "without a prompt file: qa-tester"),
        (QA_TOML, {"qa-tester": "x", "extra": "y"}, "without a roles.toml entry: extra"),
        (QA_TOML.replace("claude_tools", "claude_tool"), {"qa-tester": "x"}, "unknown keys: claude_tool"),
        (QA_TOML.replace('claude_tools = ["Read", "Bash"]\n', ""), {"qa-tester": "x"}, "sub-agents need 'claude_tools'"),
        (QA_TOML.replace('description = "Runs tests"\n', ""), {"qa-tester": "x"}, "'description' is required"),
        (
            ORCH_TOML + ORCH_TOML.replace("orchestrator", "second-lead"),
            {"orchestrator": "x", "second-lead": "y"},
            "only one main agent allowed, found: orchestrator, second-lead",
        ),
        ("[roles.qa-tester\n", {"qa-tester": "x"}, "roles.toml"),
        (QA_TOML.replace('runs_for = "always"', 'runs_for = "mobile"'), {"qa-tester": "x"}, "'runs_for' must be one of"),
        (QA_TOML.replace('produces = "test results"\n', ""), {"qa-tester": "x"}, "sub-agents need 'produces'"),
        (QA_TOML.replace('slots = ["pipeline"]', 'slots = ["deploy-time"]'), {"qa-tester": "x"},
         "'slots' must be a non-empty list drawn from"),
        (QA_TOML.replace('slots = ["pipeline"]\n', ""), {"qa-tester": "x"}, "sub-agents need 'slots'"),
        (ORCH_TOML + 'slots = ["pipeline"]\n', {"orchestrator": ORCH_BODY}, "apply to sub-agents only"),
        (ORCH_TOML + 'runs_for = "ui"\n', {"orchestrator": ORCH_BODY}, "apply to sub-agents only"),
        (ORCH_TOML, {"orchestrator": "# Lead\n"}, "must contain <!-- TEAM_TABLE --> exactly once"),
        (QA_TOML, {"qa-tester": "<!-- INCLUDE nope -->"}, "include 'nope' not found in agents/shared/"),
    ],
)
def test_invalid_source_is_rejected_and_nothing_written(tmp_path, capsys, toml_text, prompts, message):
    make_source(tmp_path, toml_text, prompts)

    assert build_agents.main([], root=tmp_path) == 2

    assert message in capsys.readouterr().err
    assert not (tmp_path / ".claude").exists()
    assert not (tmp_path / ".agents").exists()


def test_missing_manifest_is_reported(tmp_path, capsys):
    (tmp_path / "agents").mkdir()

    assert build_agents.main([], root=tmp_path) == 2

    assert "agents/roles.toml not found" in capsys.readouterr().err


def test_check_fails_until_built_then_passes(tmp_path, capsys):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n"})

    assert build_agents.main(["--check"], root=tmp_path) == 1
    assert ".claude/agents/qa-tester.md" in capsys.readouterr().out

    assert build_agents.main([], root=tmp_path) == 0
    assert build_agents.main(["--check"], root=tmp_path) == 0


def test_check_detects_hand_edited_generated_file(tmp_path):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n"})
    build_agents.main([], root=tmp_path)
    generated = tmp_path / ".agents" / "agents" / "qa-tester" / "agent.md"
    with open(generated, "a", encoding="utf-8") as f:
        f.write("tweak\n")

    assert build_agents.main(["--check"], root=tmp_path) == 1


def test_check_accepts_crlf_checkout(tmp_path):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n"})
    build_agents.main([], root=tmp_path)
    generated = tmp_path / ".claude" / "agents" / "qa-tester.md"
    generated.write_bytes(generated.read_bytes().replace(b"\n", b"\r\n"))

    assert build_agents.main(["--check"], root=tmp_path) == 0


def test_build_removes_stale_generated_agents_but_keeps_hand_written(tmp_path):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n"})
    build_agents.main([], root=tmp_path)
    stale_text = (
        "---\nname: old-role\n---\n\n"
        "<!-- GENERATED from agents/old-role.md — edit the source and run python -m engine.build_agents -->\n\nold\n"
    )
    stale_claude = tmp_path / ".claude" / "agents" / "old-role.md"
    stale_claude.write_text(stale_text, encoding="utf-8")
    stale_agy = tmp_path / ".agents" / "agents" / "old-role" / "agent.md"
    stale_agy.parent.mkdir(parents=True)
    stale_agy.write_text(stale_text, encoding="utf-8")
    hand_written = tmp_path / ".claude" / "agents" / "my-helper.md"
    hand_written.write_text("---\nname: my-helper\n---\n\nhand written\n", encoding="utf-8")

    assert build_agents.main(["--check"], root=tmp_path) == 1
    assert build_agents.main([], root=tmp_path) == 0

    assert not stale_claude.exists()
    assert not stale_agy.parent.exists()
    assert hand_written.exists()
    assert build_agents.main(["--check"], root=tmp_path) == 0


def test_committed_generated_files_match_source(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # the default root must be the repo, not the current directory

    assert build_agents.main(["--check"]) == 0


def test_claude_model_sets_claude_frontmatter_but_antigravity_inherits(tmp_path):
    make_source(tmp_path, QA_TOML + 'claude_model = "sonnet"\n', {"qa-tester": "# QA\n"})

    assert build_agents.main([], root=tmp_path) == 0

    claude = (tmp_path / ".claude" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
    agy = (tmp_path / ".agents" / "agents" / "qa-tester" / "agent.md").read_text(encoding="utf-8")
    assert "\nmodel: sonnet\n" in claude
    assert "\nmodel: inherit\n" in agy


def test_claude_effort_follows_model_in_claude_frontmatter_only(tmp_path):
    make_source(tmp_path, QA_TOML + 'claude_model = "sonnet"\nclaude_effort = "medium"\n', {"qa-tester": "# QA\n"})

    assert build_agents.main([], root=tmp_path) == 0

    claude = (tmp_path / ".claude" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
    agy = (tmp_path / ".agents" / "agents" / "qa-tester" / "agent.md").read_text(encoding="utf-8")
    assert "\nmodel: sonnet\neffort: medium\n---\n" in claude
    assert "effort:" not in agy


def test_orchestrator_model_and_effort_go_into_the_command_frontmatter(tmp_path):
    make_source(tmp_path, ORCH_TOML + 'claude_model = "opus"\nclaude_effort = "high"\n', {"orchestrator": ORCH_BODY})

    assert build_agents.main([], root=tmp_path) == 0

    command = (tmp_path / "templates" / "claude" / "orchestrate.md").read_text(encoding="utf-8")
    agy = (tmp_path / ".agents" / "agents" / "orchestrator" / "agent.md").read_text(encoding="utf-8")
    assert "\nmodel: opus\neffort: high\n---\n" in command
    assert "\nmodel: inherit\n" in agy and "effort:" not in agy


def test_shared_fragment_is_inlined_where_included(tmp_path):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n\n<!-- INCLUDE rules -->\n"})
    (tmp_path / "agents" / "shared").mkdir()
    (tmp_path / "agents" / "shared" / "rules.md").write_text("## Rules\n\nBe kind.\n", encoding="utf-8")

    assert build_agents.main([], root=tmp_path) == 0

    for path in (tmp_path / ".claude" / "agents" / "qa-tester.md", tmp_path / ".agents" / "agents" / "qa-tester" / "agent.md"):
        text = path.read_text(encoding="utf-8")
        assert text.endswith("# QA\n\n## Rules\n\nBe kind.\n")
        assert "INCLUDE" not in text


def test_claude_skills_are_preloaded_in_claude_frontmatter_only(tmp_path):
    toml_text = QA_TOML + 'claude_skills = ["impeccable:impeccable", "frontend-design:frontend-design"]\n'
    make_source(tmp_path, toml_text, {"qa-tester": "# QA\n"})

    assert build_agents.main([], root=tmp_path) == 0

    claude = (tmp_path / ".claude" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
    agy = (tmp_path / ".agents" / "agents" / "qa-tester" / "agent.md").read_text(encoding="utf-8")
    assert "\nmodel: inherit\nskills: impeccable:impeccable, frontend-design:frontend-design\n---\n" in claude
    assert "skills:" not in agy


def test_team_roster_and_permissions():
    roles = {r.name: r for r in build_agents.load_roles(build_agents.REPO_ROOT / "agents")}

    assert set(roles) == {
        "orchestrator", "codebase-analyst", "product-analyst", "software-architect", "task-planner",
        "backend-developer", "frontend-developer", "qa-tester", "adversarial-reviewer", "ui-reviewer",
        "security-reviewer", "platform-engineer",
    }
    assert [n for n, r in roles.items() if r.main_agent] == ["orchestrator"]
    # The analyst has to run the project's tests to record a baseline
    assert "Bash" in roles["codebase-analyst"].claude_tools
    assert "run_command" in roles["codebase-analyst"].antigravity_tools
    # Without invoke_subagent the Antigravity orchestrator cannot delegate at all
    assert "invoke_subagent" in roles["orchestrator"].antigravity_tools
    # The reviewer must not be able to change the code it judges
    assert not {"Write", "Edit"} & set(roles["adversarial-reviewer"].claude_tools)
    assert not {"write_to_file", "replace_file_content"} & set(roles["adversarial-reviewer"].antigravity_tools)
    assert not {"Write", "Edit"} & set(roles["security-reviewer"].claude_tools)
    assert not {"write_to_file", "replace_file_content"} & set(roles["security-reviewer"].antigravity_tools)
    assert not {"Write", "Edit"} & set(roles["ui-reviewer"].claude_tools)
    assert not {"write_to_file", "replace_file_content"} & set(roles["ui-reviewer"].antigravity_tools)
    # The UI roles invoke installed skills such as impeccable
    assert "Skill" in roles["frontend-developer"].claude_tools
    assert "Skill" in roles["ui-reviewer"].claude_tools


def test_roles_that_work_on_existing_code_read_the_codebase_map():
    # docs/CODEBASE_MAP.md is the hand-off for existing projects: its writer, its readers and
    # the orchestrator that delegates to them must all name it, or the hand-off breaks silently
    roles = {r.name: r for r in build_agents.load_roles(build_agents.REPO_ROOT / "agents")}
    users = (
        "orchestrator", "codebase-analyst", "product-analyst", "software-architect",
        "task-planner", "backend-developer", "frontend-developer", "qa-tester", "adversarial-reviewer",
        "ui-reviewer",
    )

    for name in users:
        assert "docs/CODEBASE_MAP.md" in roles[name].body, name
    assert "codebase-analyst" in roles["orchestrator"].body
    assert "git switch -c" in roles["orchestrator"].body


def test_team_ships_the_standard_documentation_set():
    # README, CHANGELOG, docs index and dated, numbered ADRs are what makes a project readable on GitHub
    roles = {r.name: r for r in build_agents.load_roles(build_agents.REPO_ROOT / "agents")}

    assert "ADR-0001" in roles["software-architect"].body
    assert "Superseded by" in roles["software-architect"].body
    for text in ("CHANGELOG.md", "docs/README.md", "## Document templates", "doc-templates.md"):
        assert text in roles["orchestrator"].body, text
    # The templates load on demand, so they stay out of the orchestrator's always-loaded prompt
    templates = (build_agents.REPO_ROOT / "templates" / "doc-templates.md").read_text(encoding="utf-8")
    for text in ("`docs/README.md` (docs index)", "`docs/WALKTHROUGH.md`", "Root `README.md`", "`CHANGELOG.md` header"):
        assert text in templates, text


@pytest.mark.parametrize(
    "toml_text, prompt_name, message",
    [
        (QA_TOML.replace('["Read", "Bash"]', '"Read, Bash"'), "qa-tester",
         "role 'qa-tester': 'claude_tools' must be a non-empty list of strings"),
        (QA_TOML.replace('["view_file", "run_command"]', "[]"), "qa-tester",
         "role 'qa-tester': 'antigravity_tools' must be a non-empty list of strings"),
        (QA_TOML.replace('"Runs tests"', "42"), "qa-tester",
         "role 'qa-tester': 'description' must be a non-empty string"),
        (ORCH_TOML.replace("main_agent = true", 'main_agent = "true"'), "orchestrator",
         "role 'orchestrator': 'main_agent' must be true or false"),
        (QA_TOML.replace("[roles.qa-tester]", '[roles."QA Tester"]'), "QA Tester",
         "invalid role name 'QA Tester'"),
        (QA_TOML + 'claude_model = "gpt-4"\n', "qa-tester",
         "role 'qa-tester': 'claude_model' must be one of inherit, opus, sonnet, haiku"),
        (QA_TOML + 'claude_effort = "turbo"\n', "qa-tester",
         "role 'qa-tester': 'claude_effort' must be one of low, medium, high, xhigh, max"),
        (QA_TOML + 'claude_skills = []\n', "qa-tester",
         "role 'qa-tester': 'claude_skills' must be a non-empty list of strings"),
        (ORCH_TOML + 'claude_skills = ["x"]\n', "orchestrator",
         "role 'orchestrator': 'claude_skills' applies to sub-agents only"),
    ],
)
def test_wrongly_typed_fields_are_rejected(tmp_path, capsys, toml_text, prompt_name, message):
    make_source(tmp_path, toml_text, {prompt_name: "x"})

    assert build_agents.main([], root=tmp_path) == 2

    assert message in capsys.readouterr().err
    assert not (tmp_path / ".claude").exists()
    assert not (tmp_path / ".agents").exists()


def test_build_keeps_hand_written_agents_copied_from_generated_ones(tmp_path):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n"})
    build_agents.main([], root=tmp_path)
    claude_copy = tmp_path / ".claude" / "agents" / "my-strict-qa.md"
    claude_copy.write_text(
        (tmp_path / ".claude" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
        .replace("name: qa-tester", "name: my-strict-qa"),
        encoding="utf-8",
    )
    agy_copy = tmp_path / ".agents" / "agents" / "my-strict-qa" / "agent.md"
    agy_copy.parent.mkdir()
    agy_copy.write_text(
        (tmp_path / ".agents" / "agents" / "qa-tester" / "agent.md").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    assert build_agents.main(["--check"], root=tmp_path) == 0
    assert build_agents.main([], root=tmp_path) == 0

    assert claude_copy.exists()
    assert agy_copy.exists()


def test_sub_agent_descriptions_are_scoped_to_the_orchestrator(tmp_path):
    make_source(tmp_path, QA_TOML + ORCH_TOML, {"qa-tester": "# QA\n", "orchestrator": ORCH_BODY})

    assert build_agents.main([], root=tmp_path) == 0

    scoped = 'description: "QaTester: Runs tests Part of the /orchestrate engineering team: use only when the orchestrator delegates to it."\n'
    assert scoped in (tmp_path / ".claude" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
    assert scoped in (tmp_path / ".agents" / "agents" / "qa-tester" / "agent.md").read_text(encoding="utf-8")
    lead = (tmp_path / ".agents" / "agents" / "orchestrator" / "agent.md").read_text(encoding="utf-8")
    assert 'description: "Orchestrator: Leads the team"\n' in lead


def test_bom_in_manifest_and_prompt_is_ignored(tmp_path):
    make_source(tmp_path, QA_TOML, {})
    manifest = tmp_path / "agents" / "roles.toml"
    manifest.write_bytes(b"\xef\xbb\xbf" + manifest.read_bytes())
    (tmp_path / "agents" / "qa-tester.md").write_bytes(b"\xef\xbb\xbf# QA\n")

    assert build_agents.main([], root=tmp_path) == 0

    text = (tmp_path / ".claude" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
    assert text.endswith(QA_BANNER + "# QA\n")


def test_non_utf8_hand_written_agent_is_left_alone(tmp_path):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n"})
    build_agents.main([], root=tmp_path)
    legacy = tmp_path / ".claude" / "agents" / "café-helper.md"
    legacy.write_bytes("---\nname: cafe-helper\n---\n\nCafé notes\n".encode("cp1252"))

    assert build_agents.main(["--check"], root=tmp_path) == 0
    assert build_agents.main([], root=tmp_path) == 0

    assert legacy.exists()


def test_slash_command_is_removed_when_no_role_is_the_main_agent(tmp_path, capsys):
    make_source(tmp_path, QA_TOML + ORCH_TOML, {"qa-tester": "# QA\n", "orchestrator": ORCH_BODY})
    build_agents.main([], root=tmp_path)
    (tmp_path / "agents" / "roles.toml").write_text(QA_TOML, encoding="utf-8")
    (tmp_path / "agents" / "orchestrator.md").unlink()
    capsys.readouterr()

    assert build_agents.main(["--check"], root=tmp_path) == 1
    assert "templates/claude/orchestrate.md" in capsys.readouterr().out
    assert build_agents.main([], root=tmp_path) == 0

    assert not (tmp_path / "templates" / "claude" / "orchestrate.md").exists()
    assert not (tmp_path / ".agents" / "agents" / "orchestrator").exists()


def test_antigravity_roles_can_discover_files_like_their_claude_counterparts():
    roles = build_agents.load_roles(build_agents.REPO_ROOT / "agents")

    for role in roles:
        if role.main_agent or "Glob" in role.claude_tools:
            assert {"list_dir", "find_by_name"} <= set(role.antigravity_tools), role.name


def _real_roles():
    return {r.name: r for r in build_agents.load_roles(build_agents.REPO_ROOT / "agents")}


def test_display_name_is_pascal_case():
    assert build_agents.display_name("ui-reviewer") == "UiReviewer"
    assert build_agents.display_name("codebase-analyst") == "CodebaseAnalyst"
    assert build_agents.display_name("qa-tester") == "QaTester"


def test_team_table_lists_every_sub_agent():
    roles = _real_roles()
    outputs = build_agents.build_outputs(list(roles.values()))
    command = outputs[build_agents.CLAUDE_COMMAND_PATH]

    assert build_agents.TEAM_TABLE_MARKER not in command
    for name, role in roles.items():
        if not role.main_agent:
            assert f"| {build_agents.display_name(name)} | `{name}` | {role.runs_for} | {', '.join(role.slots)} |" in command, name


def test_review_loop_is_wired():
    roles = _real_roles()

    for text in ("docs/FEEDBACK.md", "UAT", "FROZEN", "`owner`", "ui-reviewer", "impeccable", "baseline"):
        assert text in roles["orchestrator"].body, text
    assert "Expensive to change" in roles["software-architect"].body
    assert "mock adapter" in roles["software-architect"].body
    assert '"owner"' in roles["task-planner"].body
    assert "impeccable" in roles["frontend-developer"].body
    assert "impeccable" in roles["ui-reviewer"].body


def test_existing_projects_can_be_transformed():
    roles = _real_roles()

    for name in ("orchestrator", "codebase-analyst", "product-analyst", "software-architect",
                 "task-planner", "qa-tester", "adversarial-reviewer", "backend-developer"):
        assert "Transformation" in roles[name].body, name
    for name in ("orchestrator", "product-analyst", "software-architect", "task-planner",
                 "frontend-developer", "ui-reviewer"):
        assert "Redesign" in roles[name].body, name
    assert "Migration path" in roles["software-architect"].body
    assert "characterization" in roles["task-planner"].body
    assert "needs_user_confirmation" in roles["task-planner"].body
    assert "UI inventory" in roles["codebase-analyst"].body


def test_every_sub_agent_declares_slots_and_gated_roles_use_their_project_fact():
    roles = _real_roles()

    for name, role in roles.items():
        if not role.main_agent:
            assert role.slots and set(role.slots) <= set(build_agents.SLOTS), name
    assert roles["security-reviewer"].runs_for == "sensitive-data"
    assert roles["platform-engineer"].runs_for == "deploy"
    assert set(roles["security-reviewer"].slots) == {"design-review", "milestone-review"}


def test_orchestrator_prompt_stays_within_its_line_budget():
    # The orchestrator is the one prompt every feature adds to; past this size it starts skipping steps
    roles = _real_roles()

    assert len(roles["orchestrator"].body.splitlines()) <= 345


def test_workflow_docs_stay_private_and_public_docs_rule_reaches_writers():
    # Workflow state is excluded locally by default, so a public repo shows code and human-facing docs only
    roles = _real_roles()
    body = roles["orchestrator"].body

    for text in (".git/info/exclude", "Workflow docs: private", "README credit"):
        assert text in body
    for name in ("orchestrator", "software-architect", "product-analyst", "backend-developer", "frontend-developer", "qa-tester", "platform-engineer"):
        assert "### Public documents" in roles[name].body


def test_agents_show_their_pascal_case_display_name():
    # `name:` must stay a kebab-case id, so the display name leads the description and the prompt title
    roles = _real_roles()
    outputs = build_agents.build_outputs(list(roles.values()))

    for name, role in roles.items():
        display = build_agents.display_name(name)
        agy = outputs[build_agents.ANTIGRAVITY_AGENTS_DIR / name / "agent.md"]
        assert f"name: {name}\n" in agy, name
        assert f'description: "{display}: ' in agy, name
        if not role.main_agent:
            assert role.body.startswith(f"# {display}\n"), name
            assert f'description: "{display}: ' in outputs[build_agents.CLAUDE_AGENTS_DIR / f"{name}.md"], name


def test_ui_roles_carry_the_craft_standard_and_preload_impeccable():
    # The standard is inlined so the UI roles work with no plugin installed; Impeccable is a preloaded extra
    roles = _real_roles()

    for name, role in roles.items():
        if name in ("frontend-developer", "ui-reviewer"):
            assert "## UI craft standard" in role.body, name
            assert "Refuse list" in role.body, name
            assert "git grep -n -I --untracked" in role.body, name
            assert "<!-- INCLUDE" not in role.body, name
            assert role.claude_skills == ["impeccable:impeccable"], name
        else:
            assert "## UI craft standard" not in role.body, name


def test_orchestrator_keeps_a_team_retro_outside_the_project():
    body = _real_roles()["orchestrator"].body

    for text in ("## Team retro", "~/.sea/retros/", "retro-template.md", "source.json",
                 ".sea/RETRO.md", "went-well", "user-correction",
                 "hand-off-gap", "milestones_accepted", "milestones_planned", "/judge-retros"):
        assert text in body, text
    assert "## Scores" not in body
    assert "never reconstructed later" not in body


def test_orchestrator_starts_a_retro_for_projects_begun_before_retros():
    body = _real_roles()["orchestrator"].body

    assert "if none is recorded" in body
    assert "`.sea/RETRO.md`, which is gitignored" in body


def test_every_sub_agent_carries_token_discipline():
    # Whole-document reads re-sent on every turn were most of the team's token use
    for name, role in _real_roles().items():
        if not role.main_agent:
            assert "## Token discipline" in role.body, name
            assert "never override verification" in role.body, name


def test_orchestrator_scales_effort_by_change_size():
    body = _real_roles()["orchestrator"].body

    for text in ("**Small:**", "**Medium:**", "**Large:**", "### Small-change path", "## Keep your context small",
                 "## Now", "every 5 tasks committed"):
        assert text in body, text


def test_quality_gates_survive_the_lean_workflow():
    # Efficiency changes must never remove a verification gate
    roles = _real_roles()
    body = roles["orchestrator"].body

    for text in ("Run the recorded `command` yourself", "**3 failed attempts**", "**2 rejected reviews**", "UAT",
                 "Do you approve this scope", "Cleanup check", "security-reviewer", "adversarial-reviewer",
                 "run the **full** test command", "tell the user and switch to Medium",
                 "never how carefully"):
        assert text in body, text
    assert "real adapters" in roles["qa-tester"].body
    assert "full test command" in roles["qa-tester"].body
    for name in ("backend-developer", "frontend-developer", "platform-engineer"):
        assert "## Tests" in roles[name].body, name
        assert "Never weaken or delete tests" in roles[name].body, name
        assert "### Record the run" in roles[name].body, name


def test_principal_architect_is_the_default_and_its_gates_are_wired():
    roles = _real_roles()

    for text in ("principal_architect", "client_delivery", "Phase 2.1b", "teach me", "### Learning notes", "gap ADR", "Socratic",
                 "Seam lock", "retry cap 0", "Seam failure detected between", "**3 failed attempts**",
                 "docs/viva-log.md", "User's Chosen Architecture"):
        assert text in roles["orchestrator"].body, text
    for text in ("critique", "deepen", "Provocations", "Explicit Trade-offs Accepted", "Recommended"):
        assert text in roles["software-architect"].body, text
    for text in ('"kind": "seam"', "locked_interfaces"):
        assert text in roles["task-planner"].body, text
    for name in ("backend-developer", "frontend-developer"):
        assert "Boundary guardrail" in roles[name].body, name
        assert '"failure_class": "seam"' in roles[name].body, name
    reviewer = roles["adversarial-reviewer"]
    for text in ("Entropy", "### Viva questions", "viva-grade", "Never name a file", "System behavior"):
        assert text in reviewer.body, text
    viva = reviewer.body.split("## Viva", 1)[1].split("## Return", 1)[0]
    assert "file:line" not in viva
    assert not {"Write", "Edit"} & set(reviewer.claude_tools)


def test_every_role_carries_candor_and_design_roles_the_glossary():
    roles = _real_roles()
    glossary_roles = {"orchestrator", "software-architect", "task-planner", "backend-developer",
                      "frontend-developer", "adversarial-reviewer"}

    for name, role in roles.items():
        assert "## Candor" in role.body, name
        assert ("## Architecture vocabulary" in role.body) == (name in glossary_roles), name
        assert "<!-- INCLUDE" not in role.body, name


def test_plugin_and_marketplace_are_generated(tmp_path):
    make_source(tmp_path, QA_TOML + ORCH_TOML, {"qa-tester": "# QA\n", "orchestrator": ORCH_BODY})

    assert build_agents.main([], root=tmp_path) == 0

    manifest = json.loads((tmp_path / "plugin" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    marketplace = json.loads((tmp_path / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "sea"
    assert manifest["displayName"] == "SEA: Software Engineering Agents"
    # Releases are deliberate: installs and the directory move only when the version is bumped
    assert manifest["version"] == build_agents.PLUGIN_VERSION
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"])
    assert marketplace["name"] == "sea"
    assert marketplace["plugins"] == [dict(marketplace["plugins"][0], name="sea", source="./plugin")]
    assert (tmp_path / "plugin" / "commands" / "orchestrate.md").exists()
    for name in ("retro-template.md", "doc-templates.md"):
        assert (tmp_path / "plugin" / "team" / name).exists(), name
    assert (tmp_path / "plugin" / "team" / "retro-template.md").read_text(encoding="utf-8") == "stub retro.md\n"
    # Anthropic's directory accepts scripts only from Verified organizations
    assert not list((tmp_path / "plugin").rglob("*.py"))
    assert (tmp_path / "plugin" / "README.md").read_text(encoding="utf-8") == "stub plugin-readme.md\n"
    assert (tmp_path / "plugin" / ".claude-plugin" / "icon.png").read_bytes() == ICON_STUB

    plugin_agent = (tmp_path / "plugin" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
    claude_agent = (tmp_path / ".claude" / "agents" / "qa-tester.md").read_text(encoding="utf-8")
    assert "Part of the /sea:orchestrate engineering team" in plugin_agent
    assert plugin_agent.replace("/sea:orchestrate", "/orchestrate") == claude_agent


def test_check_detects_stale_plugin_files(tmp_path):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n"})
    build_agents.main([], root=tmp_path)
    with open(tmp_path / "plugin" / "team" / "retro-template.md", "a", encoding="utf-8") as f:
        f.write("tweak\n")

    assert build_agents.main(["--check"], root=tmp_path) == 1
    build_agents.main([], root=tmp_path)
    (tmp_path / ".claude-plugin" / "marketplace.json").unlink()
    assert build_agents.main(["--check"], root=tmp_path) == 1
    build_agents.main([], root=tmp_path)
    (tmp_path / "plugin" / ".claude-plugin" / "icon.png").write_bytes(ICON_STUB + b"x")
    assert build_agents.main(["--check"], root=tmp_path) == 1
    build_agents.main([], root=tmp_path)
    assert build_agents.main(["--check"], root=tmp_path) == 0


def test_build_removes_plugin_agent_of_a_removed_role(tmp_path):
    make_source(tmp_path, QA_TOML + ORCH_TOML, {"qa-tester": "# QA\n", "orchestrator": ORCH_BODY})
    build_agents.main([], root=tmp_path)
    (tmp_path / "agents" / "roles.toml").write_text(ORCH_TOML, encoding="utf-8")
    (tmp_path / "agents" / "qa-tester.md").unlink()

    assert build_agents.main([], root=tmp_path) == 0

    assert not (tmp_path / "plugin" / "agents" / "qa-tester.md").exists()
    assert build_agents.main(["--check"], root=tmp_path) == 0


def test_missing_plugin_team_file_is_reported(tmp_path, capsys):
    make_source(tmp_path, QA_TOML, {"qa-tester": "# QA\n"})
    (tmp_path / "templates" / "retro.md").unlink()

    assert build_agents.main([], root=tmp_path) == 2

    assert "plugin file not found: templates/retro.md" in capsys.readouterr().err


def test_plugin_orchestrator_reads_team_files_from_the_plugin():
    roles = list(_real_roles().values())
    command = build_agents.build_plugin_outputs(roles, build_agents.REPO_ROOT)[build_agents.PLUGIN_COMMAND_PATH]

    # A plugin install has no clone and no ~/.sea/ copies of the team files
    for text in ("~/.sea/retro-template.md", "~/.sea/usage.py", "~/.sea/doc-templates.md",
                 "source.json", "install_global.py"):
        assert text not in command, text
    assert not build_agents.PLUGIN_ORCHESTRATE.search(command)
    assert command.count("${CLAUDE_PLUGIN_ROOT}/team/") >= 2
    assert "sea:backend-developer" in command
    assert "~/.sea/retros/" in command  # retros stay in the home folder so they survive plugin updates


def test_plugin_agents_do_not_preload_skills():
    # Anthropic's directory accepts the skills: frontmatter key only from Verified organizations
    roles = list(_real_roles().values())
    plugin = build_agents.build_plugin_outputs(roles, build_agents.REPO_ROOT)
    claude = build_agents.build_outputs(roles)
    with_skills = [r for r in roles if r.claude_skills and not r.main_agent]

    assert with_skills
    for role in with_skills:
        assert "\nskills: " in claude[build_agents.CLAUDE_AGENTS_DIR / f"{role.name}.md"], role.name
        assert "\nskills: " not in plugin[build_agents.PLUGIN_AGENTS_DIR / f"{role.name}.md"], role.name


def test_installer_outputs_hold_no_plugin_files():
    # The installer maps every build_outputs() path into the home folder
    outputs = build_agents.build_outputs(list(_real_roles().values()))

    for rel in outputs:
        assert rel.parts[0] not in ("plugin", ".claude-plugin"), rel
