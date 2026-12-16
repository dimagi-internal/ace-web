import pytest
from django.core.cache import cache

from apps.opps.decisions_buffer import clear_edits, get_edits, remove_edit, set_edit


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def test_empty_buffer():
    assert get_edits("ws-1", "opp-1", "run-1") == {}


def test_set_and_get():
    set_edit("ws-1", "opp-1", "run-1", row_id="d-001", new_answer="No",
             editor_email="alice@dimagi.com", editor_name="Alice")
    edits = get_edits("ws-1", "opp-1", "run-1")
    assert "d-001" in edits
    assert edits["d-001"]["new_answer"] == "No"
    assert edits["d-001"]["editor_email"] == "alice@dimagi.com"


def test_set_overwrites():
    set_edit("ws-1", "opp-1", "run-1", row_id="d-001", new_answer="Yes",
             editor_email="alice@dimagi.com", editor_name="Alice")
    set_edit("ws-1", "opp-1", "run-1", row_id="d-001", new_answer="No",
             editor_email="bob@dimagi.com", editor_name="Bob")
    edits = get_edits("ws-1", "opp-1", "run-1")
    assert edits["d-001"]["new_answer"] == "No"
    assert edits["d-001"]["editor_email"] == "bob@dimagi.com"


def test_remove_edit():
    set_edit("ws-1", "opp-1", "run-1", row_id="d-001", new_answer="No",
             editor_email="a@b.com", editor_name="A")
    remove_edit("ws-1", "opp-1", "run-1", row_id="d-001")
    assert get_edits("ws-1", "opp-1", "run-1") == {}


def test_remove_nonexistent_is_noop():
    remove_edit("ws-1", "opp-1", "run-1", row_id="d-999")
    assert get_edits("ws-1", "opp-1", "run-1") == {}


def test_clear_edits():
    set_edit("ws-1", "opp-1", "run-1", row_id="d-001", new_answer="A",
             editor_email="a@b.com", editor_name="A")
    set_edit("ws-1", "opp-1", "run-1", row_id="d-002", new_answer="B",
             editor_email="a@b.com", editor_name="A")
    clear_edits("ws-1", "opp-1", "run-1")
    assert get_edits("ws-1", "opp-1", "run-1") == {}


def test_set_persists_override_reasoning():
    set_edit("ws-1", "opp-1", "run-1", row_id="d-001", new_answer="No",
             editor_email="alice@dimagi.com", editor_name="Alice",
             override_reasoning="LLO confirmed in standup")
    edits = get_edits("ws-1", "opp-1", "run-1")
    assert edits["d-001"]["override_reasoning"] == "LLO confirmed in standup"


def test_set_default_override_reasoning_is_empty_string():
    """Backwards compat: callers that don't pass override_reasoning get
    an empty string in the buffer entry, not a missing key."""
    set_edit("ws-1", "opp-1", "run-1", row_id="d-001", new_answer="No",
             editor_email="alice@dimagi.com", editor_name="Alice")
    edits = get_edits("ws-1", "opp-1", "run-1")
    assert edits["d-001"]["override_reasoning"] == ""


def test_different_runs_isolated():
    set_edit("ws-1", "opp-1", "run-1", row_id="d-001", new_answer="A",
             editor_email="a@b.com", editor_name="A")
    set_edit("ws-1", "opp-1", "run-2", row_id="d-001", new_answer="B",
             editor_email="a@b.com", editor_name="A")
    assert get_edits("ws-1", "opp-1", "run-1")["d-001"]["new_answer"] == "A"
    assert get_edits("ws-1", "opp-1", "run-2")["d-001"]["new_answer"] == "B"


def test_different_workspaces_isolated():
    """Same opp slug + run in two workspaces must be two buffers: a commit in
    one workspace treats its buffer as authoritative."""
    set_edit("ws-1", "opp-1", "run-1", row_id="d-001", new_answer="A",
             editor_email="a@b.com", editor_name="A")
    assert get_edits("ws-2", "opp-1", "run-1") == {}
    set_edit("ws-2", "opp-1", "run-1", row_id="d-001", new_answer="B",
             editor_email="b@b.com", editor_name="B")
    clear_edits("ws-2", "opp-1", "run-1")
    assert get_edits("ws-1", "opp-1", "run-1")["d-001"]["new_answer"] == "A"


def test_colon_in_a_segment_cannot_collide_keys():
    set_edit("a:b", "c", "run-1", row_id="d-001", new_answer="A",
             editor_email="a@b.com", editor_name="A")
    assert get_edits("a", "b:c", "run-1") == {}


def test_unscoped_key_is_refused():
    with pytest.raises(ValueError):
        get_edits("", "opp-1", "run-1")
