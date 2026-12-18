"""An in-memory fake DriveClient for tests.

Serves a dict-shaped virtual file tree so sync / parser / view tests can run
without touching Google. The tree is keyed by (synthetic) folder id; files
and folders each get a synthetic id of the form `fake-<counter>` assigned at
tree build time.

Usage:

    tree = {
        "ACE": {
            "malaria-pilot": {
                "opp.yaml": "slug: malaria-pilot\\n...",
                "runs": {
                    "r1": {
                        "run.yaml": "...",
                    }
                }
            }
        }
    }
    client = FakeDriveClient.from_tree(tree)
    files = client.list_files(client.folder_id("ACE/malaria-pilot"))
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import count

from apps.opps.drive_client import ChangesPage, DriveClient, DriveFile, FileContent


@dataclass
class _Node:
    id: str
    name: str
    parent_id: str | None
    mime_type: str               # "application/vnd.google-apps.folder" for folders
    body: str | None = None      # text body (None for folders + binary files)
    binary_body: bytes | None = None  # binary body (set via upload_binary)
    modified_time: str | None = None
    children: dict[str, _Node] = field(default_factory=dict)  # name -> node
    app_properties: dict[str, str] = field(default_factory=dict)
    created_time: str | None = None   # served by list_files_with_app_property


class FakeDriveClient(DriveClient):
    """In-memory DriveClient for tests. Supports the methods the sync layer uses."""

    FOLDER_MIME = "application/vnd.google-apps.folder"

    def __init__(self):
        self._root = _Node(id="fake-root", name="", parent_id=None, mime_type=self.FOLDER_MIME)
        self._nodes_by_id: dict[str, _Node] = {"fake-root": self._root}
        self._counter = count(1)
        # Append-only log of (sequence, file_id) pairs. Each mutating
        # operation calls _record_mutation to add an entry. list_changes
        # consumes the log, returning ids whose sequence >= the input
        # token (treated as a decimal sequence number).
        self._mutation_log: list[tuple[int, str]] = []
        self._seq = count(1)
        # (file_id, export_mime) -> body, for get_content(export_as=...).
        self._export_bodies: dict[tuple[str, str], str] = {}
        # file_id -> anyone-with-link?, for link_shared. Absent = unknown.
        self._link_shared: dict[str, bool] = {}
        self._link_unreadable: set[str] = set()
        # file_id -> role of its anyone-with-link permission (anyone_roles).
        self._anyone_role: dict[str, str] = {}
        # Every batch link_shared was asked for, so a test can assert the
        # reader batches rather than fanning out one call per link.
        self.link_shared_calls: list[list[str]] = []
        # file_id -> hyperlink urls of a Google Doc (retarget_doc_ids). A
        # Doc's visible text is its ``body``; its links live here, because a
        # link hidden behind link text never shows in a text export.
        self._doc_links: dict[str, list[str]] = {}

    @classmethod
    def from_tree(cls, tree: dict) -> FakeDriveClient:
        client = cls()
        client._load(client._root, tree)
        return client

    def _load(self, parent: _Node, tree: dict):
        for name, value in tree.items():
            nid = f"fake-{next(self._counter)}"
            if isinstance(value, dict):
                node = _Node(
                    id=nid, name=name, parent_id=parent.id, mime_type=self.FOLDER_MIME
                )
                parent.children[name] = node
                self._nodes_by_id[nid] = node
                self._load(node, value)
            else:
                mime = self._guess_mime(name)
                node = _Node(
                    id=nid, name=name, parent_id=parent.id, mime_type=mime, body=str(value)
                )
                parent.children[name] = node
                self._nodes_by_id[nid] = node

    @staticmethod
    def _guess_mime(name: str) -> str:
        if name.endswith(".yaml") or name.endswith(".yml"):
            return "application/x-yaml"
        if name.endswith(".md"):
            return "text/markdown"
        if name.endswith(".jsonl") or name.endswith(".json"):
            return "application/json"
        return "text/plain"

    def folder_id(self, path: str) -> str:
        """Test helper: resolve a slash-separated path to a folder id."""
        node = self._root
        for part in path.strip("/").split("/"):
            node = node.children[part]
        return node.id

    def file_id(self, path: str) -> str:
        """Test helper: resolve a slash-separated path to a file id."""
        node = self._root
        for part in path.strip("/").split("/"):
            node = node.children[part]
        return node.id

    def set_modified_time(self, path: str, iso_timestamp: str) -> None:
        """Set modified_time on a file-by-path, for test ordering setups."""
        node = self._nodes_by_id[self.folder_id(path)]
        node.modified_time = iso_timestamp

    def _record_mutation(self, file_id: str) -> None:
        self._mutation_log.append((next(self._seq), file_id))

    # --- DriveClient interface ---

    def list_files(
        self, folder_id: str, recursive: bool = False, page_size: int = 100
    ) -> list[DriveFile]:
        node = self._nodes_by_id[folder_id]
        results: list[DriveFile] = []
        self._list(node, "", recursive, results)
        return results

    def _list(self, node: _Node, prefix: str, recursive: bool, results: list):
        for name, child in node.children.items():
            child_path = f"{prefix}/{name}" if prefix else name
            if child.mime_type == self.FOLDER_MIME:
                if recursive:
                    self._list(child, child_path, True, results)
                else:
                    results.append(DriveFile(
                        id=child.id, name=name, mime_type=child.mime_type,
                        web_view_link=f"https://fake/{child.id}", path=child_path,
                        modified_time=child.modified_time,
                    ))
            else:
                if child.binary_body is not None:
                    size = len(child.binary_body)
                elif child.body is not None:
                    size = len(child.body.encode("utf-8"))
                else:
                    size = 0
                results.append(DriveFile(
                    id=child.id, name=name, mime_type=child.mime_type,
                    web_view_link=f"https://fake/{child.id}", path=child_path,
                    modified_time=child.modified_time,
                    size_bytes=size,
                ))

    def get_file(self, file_id: str) -> DriveFile:
        node = self._nodes_by_id[file_id]
        return DriveFile(
            id=node.id, name=node.name, mime_type=node.mime_type,
            web_view_link=f"https://fake/{node.id}", path=node.name,
            modified_time=node.modified_time,
        )

    def get_content(
        self, file_id: str, mime_type: str, *, export_as: str | None = None
    ) -> FileContent:
        node = self._nodes_by_id[file_id]
        if node.body is None:
            raise ValueError(f"{node.name} is a folder, not a file")
        # Mirror Drive: a Google-native doc read with an explicit export MIME
        # can come back in a different serialization. Tests that care register
        # the alternate body via `set_export_body`.
        alt = self._export_bodies.get((file_id, export_as)) if export_as else None
        return FileContent(
            content=alt if alt is not None else node.body,
            content_type=export_as or node.mime_type,
        )

    def set_export_body(self, file_id: str, export_as: str, body: str) -> None:
        """Register what `get_content(..., export_as=...)` returns for a file."""
        self._export_bodies[(file_id, export_as)] = body

    # --- Google Doc hyperlinks (retarget_doc_ids) ---

    def set_doc_links(self, file_id: str, urls: list[str]) -> None:
        """Test helper: give a Google Doc these hyperlinks."""
        self._doc_links[file_id] = list(urls)

    def doc_links(self, file_id: str) -> list[str]:
        """Test helper: a Google Doc's hyperlinks."""
        return list(self._doc_links.get(file_id, []))

    def retarget_doc_ids(self, file_id: str, ids: dict[str, str]) -> int:
        """Rewrite whole source ids in a Doc's links and visible text, as the
        Docs API requests built by ``apps.opps.doc_ids`` do: one per link
        retargeted, one per visible occurrence. Never touches the media type."""
        from apps.opps.doc_ids import id_pattern

        node = self._nodes_by_id[file_id]
        pattern = id_pattern(ids)
        if pattern is None:
            return 0
        n = 0
        links = []
        for url in self._doc_links.get(file_id, []):
            new, k = pattern.subn(lambda m: ids[m.group(1)], url)
            links.append(new)
            n += 1 if k else 0
        if file_id in self._doc_links:
            self._doc_links[file_id] = links
        if node.body:
            node.body, k = pattern.subn(lambda m: ids[m.group(1)], node.body)
            n += k
        if n:
            self._record_mutation(file_id)
        return n

    # --- Link sharing (ACLs) ---
    #
    # Deliberately DEFAULT-UNKNOWN: a file nothing has said anything about
    # is absent from `link_shared`'s result, exactly as a real Drive read
    # that failed would be. A fake that defaulted to "shared" would let a
    # test assert `public` against a fixture that never declared it —
    # which is the assertion-instead-of-measurement bug this whole
    # mechanism exists to remove, reintroduced in the test harness.

    def set_link_shared(self, file_id: str, shared: bool) -> None:
        """Declare whether anyone-with-the-link can open this file."""
        self._link_shared[file_id] = bool(shared)

    def set_link_unreadable(self, file_id: str) -> None:
        """Make the ACL read FAIL for this file, as a real Drive error
        does — the id is then omitted from `link_shared`'s result."""
        self._link_shared.pop(file_id, None)
        self._link_unreadable.add(file_id)

    def anyone_roles(self, file_ids: list[str]) -> dict[str, str | None]:
        return {
            fid: self._anyone_role.get(fid)
            for fid in file_ids
            if fid in self._nodes_by_id and fid not in self._link_unreadable
        }

    def set_anyone_role(self, file_id: str, role: str) -> None:
        self._anyone_role[file_id] = role
        self._link_shared[file_id] = True

    def link_shared(self, file_ids: list[str]) -> dict[str, bool]:
        self.link_shared_calls.append(list(file_ids))
        return {
            fid: self._link_shared[fid]
            for fid in file_ids
            if fid in self._link_shared and fid not in self._link_unreadable
        }

    # --- Write surface ---

    def create_folder(self, parent_id: str, name: str) -> str:
        parent = self._nodes_by_id[parent_id]
        if parent.mime_type != self.FOLDER_MIME:
            raise ValueError(f"{parent.name} is not a folder")
        nid = f"fake-{next(self._counter)}"
        node = _Node(
            id=nid, name=name, parent_id=parent.id, mime_type=self.FOLDER_MIME
        )
        parent.children[name] = node
        self._nodes_by_id[nid] = node
        self._record_mutation(nid)
        return nid

    def upload_file(
        self, parent_id: str, name: str, content: str, mime_type: str
    ) -> str:
        parent = self._nodes_by_id[parent_id]
        if parent.mime_type != self.FOLDER_MIME:
            raise ValueError(f"{parent.name} is not a folder")
        nid = f"fake-{next(self._counter)}"
        node = _Node(
            id=nid, name=name, parent_id=parent.id, mime_type=mime_type, body=content
        )
        parent.children[name] = node
        self._nodes_by_id[nid] = node
        self._record_mutation(nid)
        return nid

    GOOGLE_DOC_MIME = "application/vnd.google-apps.document"

    def create_doc_from_markdown(
        self, parent_id: str, name: str, markdown: str,
        app_properties: dict[str, str] | None = None,
    ) -> str:
        """A Google Doc whose ``body`` is the markdown it was created from."""
        nid = self.upload_file(parent_id, name, markdown, self.GOOGLE_DOC_MIME)
        self._nodes_by_id[nid].app_properties = dict(app_properties or {})
        return nid

    def create_text_file(
        self, parent_id: str, name: str, content: str, mime_type: str,
        app_properties: dict[str, str] | None = None,
    ) -> str:
        nid = self.upload_file(parent_id, name, content, mime_type)
        self._nodes_by_id[nid].app_properties = dict(app_properties or {})
        return nid

    def app_properties(self, file_id: str) -> dict[str, str]:
        """Test helper: the appProperties a file was created with."""
        return dict(self._nodes_by_id[file_id].app_properties)

    def list_files_with_app_property(
        self, folder_id: str, key: str, value: str,
    ) -> list[DriveFile]:
        out = []
        for f in self.list_files(folder_id):
            node = self._nodes_by_id[f.id]
            if node.app_properties.get(key) == value:
                f.created_time = node.created_time or node.modified_time
                out.append(f)
        return out

    def update_file(self, file_id: str, content: str, mime_type: str) -> None:
        node = self._nodes_by_id[file_id]
        if node.mime_type == self.FOLDER_MIME:
            raise ValueError(f"{node.name} is a folder, not a file")
        node.body = content
        node.binary_body = None
        node.mime_type = mime_type
        self._record_mutation(file_id)

    def upload_binary(
        self, parent_id: str, name: str, content: bytes, mime_type: str
    ) -> str:
        parent = self._nodes_by_id[parent_id]
        if parent.mime_type != self.FOLDER_MIME:
            raise ValueError(f"{parent.name} is not a folder")
        nid = f"fake-{next(self._counter)}"
        node = _Node(
            id=nid, name=name, parent_id=parent.id, mime_type=mime_type,
            binary_body=content,
        )
        parent.children[name] = node
        self._nodes_by_id[nid] = node
        self._record_mutation(nid)
        return nid

    def update_binary(self, file_id: str, content: bytes, mime_type: str) -> None:
        node = self._nodes_by_id[file_id]
        if node.mime_type == self.FOLDER_MIME:
            raise ValueError(f"{node.name} is a folder, not a file")
        node.binary_body = content
        node.body = None
        node.mime_type = mime_type
        self._record_mutation(file_id)

    def get_binary(self, file_id: str) -> bytes:
        node = self._nodes_by_id[file_id]
        if node.mime_type == self.FOLDER_MIME:
            raise ValueError(f"{node.name} is a folder, not a file")
        if node.binary_body is not None:
            return node.binary_body
        if node.body is not None:
            return node.body.encode("utf-8")
        raise ValueError(f"{node.name} has no content")

    def get_parents(self, file_id: str) -> list[str]:
        return [self._nodes_by_id[file_id].parent_id]

    def copy_file(
        self, file_id: str, new_parent_id: str, new_name: str | None = None,
        *, app_properties: dict[str, str] | None = None,
    ) -> str:
        src = self._nodes_by_id[file_id]
        if src.mime_type == self.FOLDER_MIME:
            raise ValueError(f"{src.name} is a folder; copy_file copies files only")
        parent = self._nodes_by_id[new_parent_id]
        if parent.mime_type != self.FOLDER_MIME:
            raise ValueError(f"{parent.name} is not a folder")
        nid = f"fake-{next(self._counter)}"
        name = new_name or src.name
        node = _Node(
            id=nid, name=name, parent_id=parent.id,
            mime_type=src.mime_type, body=src.body, binary_body=src.binary_body,
        )
        parent.children[name] = node
        self._nodes_by_id[nid] = node
        if app_properties:
            node.app_properties = dict(app_properties)
        if file_id in self._doc_links:
            self._doc_links[nid] = list(self._doc_links[file_id])
        self._record_mutation(nid)
        return nid

    def move_file(self, file_id: str, new_parent_id: str) -> None:
        node = self._nodes_by_id.get(file_id)
        if node is None:
            raise ValueError(f"Unknown file id: {file_id}")
        if node.mime_type == self.FOLDER_MIME:
            raise ValueError(f"{node.name} is a folder; move_file moves files only")
        new_parent = self._nodes_by_id.get(new_parent_id)
        if new_parent is None or new_parent.mime_type != self.FOLDER_MIME:
            raise ValueError(f"{new_parent_id} is not a folder")
        # Detach from old parent.
        if node.parent_id is not None:
            old_parent = self._nodes_by_id.get(node.parent_id)
            if old_parent is not None:
                old_parent.children.pop(node.name, None)
        # Attach to new parent.
        new_parent.children[node.name] = node
        node.parent_id = new_parent.id
        self._record_mutation(file_id)

    def trash_folder(self, folder_id: str) -> None:
        node = self._nodes_by_id.get(folder_id)
        if node is None or node.parent_id is None:
            return
        parent = self._nodes_by_id[node.parent_id]
        parent.children.pop(node.name, None)
        # Recursively drop descendants from the id index so get_file 404s.
        def _drop(n):
            self._record_mutation(n.id)
            for child in list(n.children.values()):
                _drop(child)
            self._nodes_by_id.pop(n.id, None)
        _drop(node)

    # --- Changes feed (for cache invalidation; matches DriveClient ABC) ---

    def get_changes_start_page_token(self) -> str:
        # Return a token that says "consider only mutations after this one".
        # We peek without advancing the counter so observers race-free.
        return str(self._peek_seq())

    def list_changes(self, page_token: str) -> ChangesPage:
        try:
            since = int(page_token)
        except ValueError:
            return ChangesPage(set(), str(self._peek_seq()), expired=False)
        changed: set[str] = set()
        max_seen = since
        for seq, fid in self._mutation_log:
            if seq >= since:
                changed.add(fid)
                # Like the real client: a change also names its parent folder.
                node = self._nodes_by_id.get(fid)
                if node is not None and node.parent_id:
                    changed.add(node.parent_id)
                max_seen = max(max_seen, seq)
        return ChangesPage(
            changed_file_ids=changed,
            next_page_token=str(max_seen + 1),
            expired=False,
        )

    def _peek_seq(self) -> int:
        # `count` doesn't expose its current value; use the log's max + 1
        # if any entries exist, else 1 (the first value the counter would emit).
        if not self._mutation_log:
            return 1
        return self._mutation_log[-1][0] + 1


# --- Realistic fixture builders ---

MALARIA_PILOT_IDD = """# Malaria Pilot IDD

Reduce malaria infant mortality in northern Mozambique via monthly
FLW-administered RDT screening and referral.
"""


def malaria_pilot_tree() -> dict:
    """Flat-layout fixture for malaria-pilot — the canonical shape that
    the ACE plugin (/ace:run) now writes and that ace-web reads.

    Contains a realistic spread of artifacts across the five flat
    subfolders mapped in ``_FLAT_SUBFOLDER_SKILLS`` so tests exercising
    the list view, workbench payload, and chat seed have data to hit.
    """
    return {
        "ACE": {
            "malaria-pilot": {
                "run_state.yaml": """current_phase: app-building
current_step: app-test
mode: review
started_at: 2026-04-01T10:00:00Z
created_by: decider.one@dimagi.com
display_name: Malaria Pilot — Northern Mozambique
""",
                "idea.md": "Seed idea for the malaria pilot.",
                "pdd.md": MALARIA_PILOT_IDD,
                "app-summaries": {
                    "learn-app-brief.md": "# Learn App Brief\n\n12 forms",
                    "deliver-app-brief.md": "# Deliver App\n\n4 workflows",
                },
                "test-results": {
                    "test-plan.md": "40 test cases",
                    "bug-list.md": "2 bugs found",
                },
                "training-materials": {
                    "facilitator-guide.md": "# Facilitator Guide\n\nOnboarding LLOs.",
                },
                "comms-log": {
                    "onboarding-email.md": "Welcome to the malaria pilot.",
                },
                "closeout": {
                    "cycle-grade.md": "# Cycle Grade\n\nOverall: B+",
                },
            }
        }
    }


# Back-compat alias — older tests referenced this name for the malaria
# fixture when the structured layout still existed. Flat-only now.
malaria_pilot_structured_tree = malaria_pilot_tree


def nutrition_legacy_flat_tree() -> dict:
    """Smaller flat-layout fixture for tests that want a second opp
    alongside malaria-pilot."""
    return {
        "ACE": {
            "nutrition-legacy": {
                "run_state.yaml": """current_phase: app-building
current_step: app-test
mode: review
started_at: 2026-03-20T09:00:00Z
""",
                "pdd.md": "# Nutrition IDD\n\nInfant nutrition monitoring in rural India.",
                "app-summaries": {
                    "learn-app-summary.md": "8 forms · 3 case types",
                    "deliver-app-summary.md": "3 service workflows",
                },
                "test-results": {
                    "test-plan.md": "40 test cases",
                    "bug-list.md": "2 bugs found",
                },
            }
        }
    }


def web_created_opp_tree() -> dict:
    """Flat-layout fixture that mimics what opp_creator.create_opp writes
    today (since 2026-04-20): idea.md at root, no runs/ subfolder."""
    return {
        "ACE": {
            "turmeric-smoketest-20260418-1114": {
                "idea.md": "# Turmeric Market Survey\n\nFLWs photograph turmeric vendors.",
            }
        }
    }


def turmeric_multi_run_tree() -> dict:
    """Multi-run-layout fixture for turmeric — the new ACE-plugin shape
    (2026-05-02+) where run_state.yaml, idea.md, verdicts/, and scorecards/
    all live under ``runs/<timestamp-run-id>/`` instead of at the opp root.
    Opp root carries ``opp.yaml`` (display_name, slug, created_by) and an
    optional ``inputs/`` folder for the canonical PDD.

    Two runs: ``20260502-1830`` (newest) is "ocs / ocs-agent-setup" with an
    idea-to-pdd verdict; ``20260502-1430`` is the older "closeout" run.
    """
    return {
        "ACE": {
            "turmeric": {
                "opp.yaml": (
                    "display_name: Turmeric Market Survey\n"
                    "slug: turmeric\n"
                    "created_at: 2026-05-02T14:30:00Z\n"
                    "created_by: ace@dimagi-ai.com\n"
                ),
                "inputs": {
                    "pdd.md": "# Turmeric PDD\n\nFLWs photograph turmeric vendors.",
                },
                "runs": {
                    "20260502-1830": {
                        "run_state.yaml": (
                            "current_phase: ocs\n"
                            "current_step: ocs-agent-setup\n"
                            "mode: review\n"
                            "started_at: 2026-05-02T18:30:00Z\n"
                            "initiated_by: ace@dimagi-ai.com\n"
                            "last_actor: ace@dimagi-ai.com\n"
                            "last_actor_at: 2026-05-02T18:42:00Z\n"
                            "gates:\n"
                            "  idea-to-pdd:\n"
                            "    decision: approved\n"
                            "    decided_by: ace@dimagi-ai.com\n"
                            "    decided_at: 2026-05-02T18:35:30Z\n"
                            "    note: ''\n"
                        ),
                        "idea.md": "Turmeric idea body.",
                        "verdicts": {
                            "idea-to-pdd-deep.yaml": (
                                "skill: idea-to-pdd\n"
                                "verdict: pass\n"
                                "overall_score: 87\n"
                                "evaluated_at: 2026-05-02T18:35:00Z\n"
                            ),
                            "opp-eval-deep.yaml": (
                                "skill: opp-eval\n"
                                "mode: deep\n"
                                "overall_score: 84\n"
                                "verdict: pass\n"
                                "evaluated_at: 2026-05-02T18:40:00Z\n"
                            ),
                        },
                    },
                    "20260502-1430": {
                        "run_state.yaml": (
                            "current_phase: closeout\n"
                            "current_step: cycle-grade\n"
                            "mode: review\n"
                            "started_at: 2026-05-02T14:30:00Z\n"
                            "last_actor: ace@dimagi-ai.com\n"
                            "last_actor_at: 2026-05-02T16:01:00Z\n"
                        ),
                        "idea.md": "Earlier turmeric idea.",
                    },
                },
            }
        }
    }


def opp_with_scorecard_tree() -> dict:
    """Flat-layout fixture with an opp-eval scorecard, verdict, and trend.

    Covers the umbrella-eval surfaces the plugin writes:
      - ``verdicts/opp-eval-deep.yaml``   — machine-readable
      - ``scorecards/2026-04-15-opp-eval-deep.md`` — human-readable
      - ``scorecards/trend.md``           — rolling trend

    Also includes a per-skill ``verdicts/ocs-chatbot-eval-deep.yaml`` so
    judge-verdict surfacing on step rows can be exercised alongside the
    run-level scorecard.
    """
    return {
        "ACE": {
            "cholera-smoketest": {
                "run_state.yaml": """current_phase: llo-management
current_step: llo-launch
mode: review
started_at: 2026-04-10T10:00:00Z
initiated_by: decider.one@dimagi.com
last_actor: ace@dimagi-ai.com
last_actor_at: 2026-04-15T15:30:00Z
gates:
  idea-to-pdd:
    decision: approved
    decided_by: decider.one@dimagi.com
    decided_at: 2026-04-10T11:00:00Z
    note: PDD passes EM stress test
""",
                "idea.md": "Cholera outbreak response pilot.",
                "pdd.md": "# Cholera Response PDD\n\nRapid detection and referral.",
                "verdicts": {
                    "opp-eval-deep.yaml": """skill: opp-eval
mode: deep
ran_at: 2026-04-15T14:00:00Z
overall_score: 82
verdict: pass
dimensions:
  design: {score: 88, strength: "clear EM", weakness: "thin appendix"}
  build: {score: 80, strength: "both apps built", weakness: "1 bug open"}
  content: {score: 85, strength: "good training", weakness: "FAQ sparse"}
  ocs: {score: 75, strength: "deep gate passed", weakness: "low tagging"}
summary: "Run is healthy; improvement path is OCS tagging and PDD appendix depth."
""",
                    "ocs-chatbot-eval-deep.yaml": """skill: ocs-chatbot-eval
mode: deep
ran_at: 2026-04-14T10:00:00Z
overall_score: 78
verdict: pass
dimensions:
  correctness: {score: 82}
  source_usage: {score: 74}
  tone: {score: 80}
  tagging: {score: 70}
""",
                },
                "gate-briefs": {
                    "idea-to-pdd.md": """# Gate brief: idea-to-pdd

- [x] EM specified with 3+ outcomes
- [ ] Stress-test appendix has >= 5 entries
- [x] Archetype mapped

## Concerns
- Appendix has only 3 entries — tighten before approval.
""",
                },
                "scorecards": {
                    "2026-04-15-opp-eval-deep.md": """# opp-eval deep — 2026-04-15

Overall: **82/100** (pass)

| Dimension | Score | Strength | Weakness |
|---|---|---|---|
| design | 88 | clear EM | thin appendix |
| build | 80 | both apps built | 1 bug open |
| content | 85 | good training | FAQ sparse |
| ocs | 75 | deep gate passed | low tagging |

## Recommendations
1. Deepen PDD stress-test appendix
2. Tune OCS tagging prompts
""",
                    "trend.md": """# opp-eval trend

| Date | Overall | design | build | content | ocs |
|---|---|---|---|---|---|
| 2026-04-10 | 74 | 80 | 72 | 78 | 66 |
| 2026-04-12 | 78 | 84 | 76 | 82 | 70 |
| 2026-04-15 | 82 | 88 | 80 | 85 | 75 |
""",
                },
            }
        }
    }


def compare_pair_tree() -> dict:
    """Two opps under a single ACE root, with different opp-eval scores
    and different pending-gate counts. Used by the compare endpoint tests.

    Layout:
      ACE/idea-v1/  — score 70/100, 2 pending gates  (the "before")
      ACE/idea-v2/  — score 82/100, 1 pending gate   (the "after")
    """
    return {
        "ACE": {
            "idea-v1": {
                "run_state.yaml": """current_phase: design-review
current_step: idea-to-pdd
mode: review
started_at: 2026-04-20T10:00:00Z
gates:
  idea-to-pdd:
    decision: pending
    decided_by: ""
    decided_at: 2026-04-20T11:00:00Z
    note: ""
  pdd-to-learn-app:
    decision: pending
    decided_by: ""
    decided_at: 2026-04-20T12:00:00Z
    note: ""
""",
                "idea.md": "Pilot idea v1 — first attempt.",
                "pdd.md": "# PDD v1\n\nFirst draft.",
                "verdicts": {
                    "opp-eval-deep.yaml": """skill: opp-eval
mode: deep
ran_at: 2026-04-20T14:00:00Z
overall_score: 70
verdict: fail
""",
                },
            },
            "idea-v2": {
                "run_state.yaml": """current_phase: design-review
current_step: idea-to-pdd
mode: review
started_at: 2026-04-25T10:00:00Z
gates:
  idea-to-pdd:
    decision: approved
    decided_by: decider.one@dimagi.com
    decided_at: 2026-04-25T11:00:00Z
    note: ""
  pdd-to-learn-app:
    decision: pending
    decided_by: ""
    decided_at: 2026-04-25T12:00:00Z
    note: ""
""",
                "idea.md": "Pilot idea v2 — sharpened EM, deeper appendix.",
                "pdd.md": "# PDD v2\n\nSecond pass.",
                "verdicts": {
                    "opp-eval-deep.yaml": """skill: opp-eval
mode: deep
ran_at: 2026-04-25T14:00:00Z
overall_score: 82
verdict: pass
""",
                },
            },
        }
    }
