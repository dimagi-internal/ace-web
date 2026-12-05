"""Tests for pure parsing functions — frontmatter and artifact manifest."""

from pathlib import Path

from django.conf import settings

from apps.system.parsers import parse_artifact_manifest, parse_frontmatter, parse_mcp_tools

# The REAL ACE plugin (CI clones it to ../ace, the settings default). Read at
# import time on purpose: apps/opps/tests/conftest.py repoints
# settings.ACE_PLUGIN_PATH at a stub plugin for the rest of the session once any
# opps test runs, so reading it inside the test would parse the stub.
_REAL_PLUGIN = Path(settings.ACE_PLUGIN_PATH)

# ---------------------------------------------------------------------------
# parse_frontmatter
# ---------------------------------------------------------------------------


class TestParseFrontmatter:
    def test_basic_frontmatter(self):
        text = "---\nname: My Skill\ndescription: Does things\n---\nBody text here."
        meta, body = parse_frontmatter(text)
        assert meta == {"name": "My Skill", "description": "Does things"}
        assert body == "Body text here."

    def test_no_frontmatter(self):
        text = "Just a regular markdown file.\nWith two lines."
        meta, body = parse_frontmatter(text)
        assert meta == {}
        assert body == text

    def test_empty_string(self):
        meta, body = parse_frontmatter("")
        assert meta == {}
        assert body == ""

    def test_agent_frontmatter_with_model_field(self):
        text = (
            "---\nname: CodeReviewer\nmodel: claude-sonnet-4-20250514\n"
            "role: reviewer\n---\n\nAgent body."
        )
        meta, body = parse_frontmatter(text)
        assert meta["name"] == "CodeReviewer"
        assert meta["model"] == "claude-sonnet-4-20250514"
        assert meta["role"] == "reviewer"
        assert body == "\nAgent body."

    def test_frontmatter_with_list_values(self):
        text = "---\nname: Skill\ntags:\n  - alpha\n  - beta\n---\nContent."
        meta, body = parse_frontmatter(text)
        assert meta["tags"] == ["alpha", "beta"]
        assert body == "Content."

    def test_only_frontmatter_no_body(self):
        text = "---\nname: Lonely\n---\n"
        meta, body = parse_frontmatter(text)
        assert meta == {"name": "Lonely"}
        assert body == ""

    def test_triple_dashes_in_body_not_confused(self):
        """A `---` inside the body (after the closing delimiter) should not
        trigger a second parse."""
        text = "---\ntitle: Doc\n---\nSome text\n---\nMore text"
        meta, body = parse_frontmatter(text)
        assert meta == {"title": "Doc"}
        assert "---" in body  # the body's own dashes are preserved


# ---------------------------------------------------------------------------
# parse_artifact_manifest
# ---------------------------------------------------------------------------

SAMPLE_TS = """\
import { ArtifactManifest } from './types';

export const ARTIFACT_MANIFEST = [
  {
    skillSlug: 'idea-to-pdd',
    producedBy: 'idea-to-pdd',
    consumedBy: ['pdd-to-learn-app', 'pdd-to-deliver-app'],
    phase: 'setup',
    artifactType: 'pdd',
    label: 'Intervention Design Doc',
  },
  {
    skillSlug: 'pdd-to-learn-app',
    producedBy: 'pdd-to-learn-app',
    consumedBy: ['app-deploy'],
    phase: 'build',
    artifactType: 'learn-app',
    label: 'Learn App',
  },
] as const;
"""


class TestParseArtifactManifest:
    def test_parse_two_entry_sample(self):
        entries = parse_artifact_manifest(SAMPLE_TS)
        assert len(entries) == 2

        first = entries[0]
        assert first["skill_slug"] == "idea-to-pdd"
        assert first["produced_by"] == "idea-to-pdd"
        assert first["consumed_by"] == ["pdd-to-learn-app", "pdd-to-deliver-app"]
        assert first["artifact_type"] == "pdd"
        assert first["label"] == "Intervention Design Doc"

        second = entries[1]
        assert second["skill_slug"] == "pdd-to-learn-app"
        assert second["produced_by"] == "pdd-to-learn-app"
        assert second["consumed_by"] == ["app-deploy"]
        assert second["artifact_type"] == "learn-app"

    def test_phase_normalization(self):
        entries = parse_artifact_manifest(SAMPLE_TS)
        assert entries[0]["phase"] == "connect-setup"  # setup → connect-setup
        assert entries[1]["phase"] == "app-building"    # build → app-building

    def test_all_phase_mappings(self):
        """Verify each short phase name normalizes correctly."""
        template = (
            "export const ARTIFACT_MANIFEST = [\n"
            "  {{ skillSlug: 'a', phase: '{phase}', producedBy: 'a',"
            " consumedBy: [], artifactType: 'x', label: 'X' }},\n"
            "] as const;\n"
        )
        mappings = {
            "build": "app-building",
            "setup": "connect-setup",
            "operate": "llo-management",
            "closeout": "closeout",
        }
        for short, expected in mappings.items():
            entries = parse_artifact_manifest(template.format(phase=short))
            assert entries[0]["phase"] == expected, f"{short} should map to {expected}"

    def test_a_description_that_looks_like_code_is_left_alone(self):
        """Plugin 0.13.1610: a description quoting a YAML shape —
        ``{schema_version: 1, phase: …}`` — had its "keys" quoted by the
        bare-key rewrite, which put a ``"`` inside the string and emptied the
        whole manifest on labs."""
        ts = (
            "export const ARTIFACT_MANIFEST = [\n"
            "  {\n"
            "    path: '3-commcare/previews/<slug>/_previews.yaml',\n"
            "    producedBy: 'app-screenshot-capture',\n"
            "    consumedBy: [],\n"
            "    description:\n"
            '      "Index: `{schema_version: 1, phase: commcare-setup, items[{file_id, '
            "name, caption?}]}` — the app's frames.\",\n"
            "  },\n"
            "  { path: 'b.md', producedBy: 'b', consumedBy: ['c'] },\n"
            "] as const;\n"
        )
        entries = parse_artifact_manifest(ts)
        assert [e["path"] for e in entries] == [
            "3-commcare/previews/<slug>/_previews.yaml",
            "b.md",
        ]
        assert entries[0]["description"].startswith(
            "Index: `{schema_version: 1, phase: commcare-setup, items[{file_id, name,"
        )

    def test_a_double_slash_inside_a_string_is_not_a_comment(self):
        ts = (
            "export const ARTIFACT_MANIFEST = [\n"
            "  // a real comment: { broken: '\n"
            "  { path: 'a.md', producedBy: 'a', consumedBy: [],"
            " description: 'See https://labs.connect.dimagi.com/x' }, /* and { this */\n"
            "] as const;\n"
        )
        [entry] = parse_artifact_manifest(ts)
        assert entry["description"] == "See https://labs.connect.dimagi.com/x"

    def test_empty_manifest(self):
        ts = "export const ARTIFACT_MANIFEST = [] as const;"
        assert parse_artifact_manifest(ts) == []

    def test_bad_input_returns_empty(self):
        assert parse_artifact_manifest("not typescript at all") == []
        assert parse_artifact_manifest("") == []

    def test_single_quotes_handled(self):
        """The parser must handle single-quoted TS strings."""
        ts = (
            "export const ARTIFACT_MANIFEST = [\n"
            "  { skillSlug: 'test', producedBy: 'test', consumedBy: [],"
            " phase: 'closeout', artifactType: 'report', label: 'Report' },\n"
            "] as const;\n"
        )
        entries = parse_artifact_manifest(ts)
        assert len(entries) == 1
        assert entries[0]["skill_slug"] == "test"
        assert entries[0]["phase"] == "closeout"

    def test_comments_stripped(self):
        ts = (
            "export const ARTIFACT_MANIFEST = [\n"
            "  // This is a comment\n"
            "  { skillSlug: 'a', producedBy: 'a', consumedBy: [],"
            " phase: 'build', artifactType: 'x', label: 'X' },\n"
            "] as const;\n"
        )
        entries = parse_artifact_manifest(ts)
        assert len(entries) == 1
        assert entries[0]["skill_slug"] == "a"

    def test_colon_inside_string_value(self):
        """Keys inside string values must not be confused with object keys."""
        sample = """
        export const ARTIFACT_MANIFEST: readonly ArtifactEntry[] = [
          {
            path: 'x.md',
            producedBy: 'skill-a',
            consumedBy: [],
            phase: 'build',
            required: true,
            description: 'Thing with colon: in the middle',
          },
        ] as const;
        """
        result = parse_artifact_manifest(sample)
        assert len(result) == 1
        assert result[0]["description"] == "Thing with colon: in the middle"

    def test_single_quoted_string_with_internal_double_quotes(self):
        """Regression: a single-quoted description using `"`-as-English-quotes
        used to terminate the JSON string mid-flight after the parser's
        global single→double quote swap, dropping the entire array silently."""
        ts = """
            export const ARTIFACT_MANIFEST = [
              {
                path: '8-closeout/closeout_summary.md',
                producedBy: 'closeout',
                consumedBy: [],
                phase: 'closeout',
                required: true,
                description: 'Canonical "what shipped" doc for the opp.',
              },
            ] as const;
        """
        result = parse_artifact_manifest(ts)
        assert len(result) == 1
        assert result[0]["path"] == "8-closeout/closeout_summary.md"
        assert result[0]["produced_by"] == "closeout"
        assert '"what shipped"' in result[0]["description"]

    def test_concatenated_string_description(self):
        """A description split with ``+`` across lines is valid TS and must
        parse as one string. ace 4cde3a2 (2026-12-01) added the first one and
        the whole real manifest parsed as [] (ace-web#941's CI)."""
        ts = '''
export const ARTIFACT_MANIFEST: readonly ArtifactEntry[] = [
  {
    path: '1-design/local-context.md',
    producedBy: 'idea-to-pdd',
    consumedBy: [],
    phase: 'design',
    required: false,
    description:
      "Local-context questions put to the partner — availability of the " +
      'supplies, who\\'s on the ground, ' +
      "and timing.",
  },
  {
    path: 'run_state.yaml',
    producedBy: 'ace-orchestrator',
    consumedBy: [],
    phase: 'design',
    required: true,
    description: 'Run state.',
  },
] as const;
'''
        result = parse_artifact_manifest(ts)
        assert len(result) == 2
        assert result[0]["description"] == (
            "Local-context questions put to the partner — availability of the "
            "supplies, who's on the ground, and timing."
        )
        assert result[1]["path"] == "run_state.yaml"

    def test_double_quoted_description_with_apostrophe(self):
        """Regression (ace-web#732): a DOUBLE-quoted TS description containing
        an apostrophe must not corrupt the entries that follow it.

        Manifest authors switch to double quotes exactly when the text has an
        apostrophe. A parser that only pairs single quotes doesn't consume that
        literal, so the apostrophe opens a bogus string that runs on to the
        next `'` further down — swallowing the real `"` delimiters in between.
        One such entry took the real 155-entry manifest to ZERO parsed entries.

        Hermetic on purpose: the real-manifest test below skips wherever the
        plugin checkout is absent, which is every CI runner, which is why this
        shipped unnoticed.
        """
        ts = '''
export const ARTIFACT_MANIFEST: readonly ArtifactEntry[] = [
  {
    path: "3-commcare/recipes/journey-learn.yaml",
    producedBy: 'app-test-cases',
    consumedBy: ['app-screenshot-capture'],
    phase: 'commcare',
    required: true,
    description: "Learn-app smoke recipe. Phase 6's pre-flight hard-halts without it.",
  },
  {
    path: 'run_state.yaml',
    producedBy: 'ace-orchestrator',
    consumedBy: ['ace-orchestrator'],
    phase: 'design',
    required: true,
    description: 'Canonical run state.',
  },
] as const;
'''
        result = parse_artifact_manifest(ts)
        # The entry AFTER the apostrophe one is what regressed.
        assert len(result) == 2
        assert result[0]["path"] == "3-commcare/recipes/journey-learn.yaml"
        assert "Phase 6's pre-flight" in result[0]["description"]
        assert result[1]["path"] == "run_state.yaml"

    def test_mixed_quote_styles_in_one_array(self):
        """Both directions in the same array: a single-quoted value carrying
        double-quotes, and a double-quoted value carrying an apostrophe."""
        ts = '''
export const ARTIFACT_MANIFEST: readonly ArtifactEntry[] = [
  {
    path: 'a.md',
    producedBy: 'skill-a',
    consumedBy: [],
    phase: 'design',
    required: true,
    description: 'The "what shipped" doc.',
  },
  {
    path: "b.md",
    producedBy: "skill-b",
    consumedBy: [],
    phase: 'design',
    required: false,
    description: "Skill B's output.",
  },
  {
    path: 'c.md',
    producedBy: 'skill-c',
    consumedBy: [],
    phase: 'design',
    required: true,
    description: 'Plain.',
  },
] as const;
'''
        result = parse_artifact_manifest(ts)
        assert [e["path"] for e in result] == ["a.md", "b.md", "c.md"]
        assert '"what shipped"' in result[0]["description"]
        assert "Skill B's output." == result[1]["description"]

    def test_escaped_apostrophe_in_single_quoted_value(self):
        """A TS-escaped apostrophe inside a single-quoted literal resolves to a
        bare apostrophe, not to a quote character."""
        ts = '''
export const ARTIFACT_MANIFEST: readonly ArtifactEntry[] = [
  {
    path: 'a.md',
    producedBy: 'skill-a',
    consumedBy: [],
    phase: 'design',
    required: true,
    description: 'Phase 6\\'s pre-flight.',
  },
] as const;
'''
        result = parse_artifact_manifest(ts)
        assert len(result) == 1
        assert result[0]["description"] == "Phase 6's pre-flight."

    def test_real_ace_plugin_manifest_parses(self):
        """Regression: the real artifact-manifest.ts from the ACE plugin must parse."""
        import os
        real_path = str(_REAL_PLUGIN / "lib" / "artifact-manifest.ts")
        if not os.path.exists(real_path):
            import pytest
            pytest.skip("ACE plugin not available in this environment")
        text = open(real_path).read()
        result = parse_artifact_manifest(text)
        # Should parse many entries (90+ in current manifest)
        assert len(result) > 20
        run_state = next(
            (e for e in result if e["path"] == "run_state.yaml"),
            None,
        )
        assert run_state is not None
        # Internal-quote regression: the closeout entry's description embeds
        # double-quote characters used as English quotation marks. The naive
        # 0.12 parser silently dropped the entire array on this; current
        # parser handles it via _ts_string_to_json.
        closeout = next(
            (
                e for e in result
                if e.get("path", "").endswith("closeout/closeout_summary.md")
            ),
            None,
        )
        assert closeout is not None


# ---------------------------------------------------------------------------
# parse_mcp_tools
# ---------------------------------------------------------------------------


class TestParseMcpTools:
    def test_three_arg_shape_uses_preceding_comment(self):
        """server.tool(name, schema, handler) falls back to the // comment above."""
        src = """
const server = new McpServer({ name: 'demo' });

// Look up an opportunity by id
server.tool('get_opp',
  { organization_slug: z.string(), opportunity_id: z.string() },
  async (args) => runAtom(args)
);
""".strip()
        tools = parse_mcp_tools(src)
        assert len(tools) == 1
        assert tools[0]["name"] == "get_opp"
        assert tools[0]["description"] == "Look up an opportunity by id"
        assert tools[0]["params"] == ["organization_slug", "opportunity_id"]

    def test_four_arg_shape_uses_inline_description(self):
        """server.tool(name, description, schema, handler) — gdrive shape."""
        src = """
server.tool(
  'sheets_read',
  'Read a range of cells from a Google Spreadsheet. Returns rows as arrays.',
  {
    spreadsheetId: z.string().describe('The spreadsheet ID'),
    range: z.string().describe('A1 notation range, e.g. "Sheet1!A1:D10"'),
  },
  async ({ spreadsheetId, range }) => result(null),
);
""".strip()
        tools = parse_mcp_tools(src)
        assert len(tools) == 1
        assert tools[0]["name"] == "sheets_read"
        assert "Read a range of cells" in tools[0]["description"]
        assert tools[0]["params"] == ["spreadsheetId", "range"]

    def test_section_divider_comment_filtered(self):
        """`── Programs ──` style headers describe a group, not the tool."""
        src = """
// ── Programs ──────────────────────────────────────────────────────

server.tool('connect_list_programs',
  { organization_slug: z.string() },
  async (args) => null
);
""".strip()
        tools = parse_mcp_tools(src)
        assert tools[0]["description"] is None

    def test_nested_zod_object_does_not_leak_inner_keys(self):
        """A z.object({...}) param shouldn't surface its inner fields as top-level keys."""
        src = """
server.tool('connect_set_verification_flags',
  {
    organization_slug: z.string(),
    flags: z.object({ duplicate: z.boolean(), gps: z.boolean() }),
  },
  async (args) => null
);
""".strip()
        tools = parse_mcp_tools(src)
        assert tools[0]["params"] == ["organization_slug", "flags"]

    def test_concatenated_description_strings(self):
        """`'foo' + 'bar'` style descriptions are concatenated."""
        src = """
server.tool(
  'big_tool',
  'first part ' + 'second part',
  { x: z.string() },
  async (args) => null
);
""".strip()
        tools = parse_mcp_tools(src)
        assert tools[0]["description"] == "first part second part"

    def test_multiple_tools_with_line_numbers(self):
        src = """
server.tool('one', { a: z.string() }, async () => null);

server.tool('two', { b: z.string() }, async () => null);
""".strip()
        tools = parse_mcp_tools(src)
        assert [t["name"] for t in tools] == ["one", "two"]
        assert tools[0]["line"] < tools[1]["line"]

    def test_real_mcp_servers_parse(self):
        """Regression: the four real MCP server files must parse without errors."""
        mcp_dir = _REAL_PLUGIN / "mcp"
        if not mcp_dir.is_dir():
            import pytest
            pytest.skip("ACE plugin not available in this environment")
        # Each known server should yield at least a handful of tools.
        expected_min = {
            "connect-server.ts": 20,
            "google-drive-server.ts": 15,
            "mobile-server.ts": 10,
            "ocs-server.ts": 20,
        }
        for fname, minimum in expected_min.items():
            f = mcp_dir / fname
            if not f.is_file():
                continue
            tools = parse_mcp_tools(f.read_text())
            assert len(tools) >= minimum, f"{fname}: only got {len(tools)} tools"
            # Every tool has a snake_case name and at least an empty params list
            for t in tools:
                assert "_" in t["name"]
                assert isinstance(t["params"], list)


class TestParseQaDecisions:
    SAMPLE = """# Per-skill QA decisions

| Skill | Status | Notes |
|---|---|---|
| `idea-to-pdd` | **has QA** | [`idea-to-pdd-qa`](./x.md) (PR #149). 6 static checks. |
| `pdd-to-learn-app` | **inline QA** | Inline checks in the Process. A second sentence here. |
| `connect-opp-setup` | **NO QA** | Connect MCP atoms validate at boundary. Producer surfaces. |
| `llo-launch` | **has eval, NO QA** | Process skill. |
| `app-release-qa` | **IS the QA skill** | Structural QA on the CCZ. |
| `ocs-chatbot-qa` (runtime) | **has QA** | Runtime-exercise QA. |
| not a row |
"""

    def test_statuses_follow_the_registry(self):
        from apps.system.parsers import parse_qa_decisions

        d = parse_qa_decisions(self.SAMPLE)
        assert {k: v["status"] for k, v in d.items()} == {
            "idea-to-pdd": "standalone",
            "pdd-to-learn-app": "inline",
            "connect-opp-setup": "none",
            "llo-launch": "none",
            "app-release-qa": "is_qa",
            "ocs-chatbot-qa": "standalone",
        }

    def test_reasons_are_plain_text(self):
        from apps.system.parsers import parse_qa_decisions

        d = parse_qa_decisions(self.SAMPLE)
        assert d["idea-to-pdd"]["reason"] == "idea-to-pdd-qa (PR #149). 6 static checks."
        assert d["connect-opp-setup"]["label"] == "NO QA"
