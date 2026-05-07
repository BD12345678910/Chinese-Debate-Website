"""Tests for the per-character authorship diff."""
from app import authorship


def test_init_runs_empty():
    assert authorship.init_runs("", "alice@example.com") == []


def test_init_runs_full():
    assert authorship.init_runs("hello", "alice@x") == [("alice@x", 5)]


def test_update_disabled_passthrough():
    # None means tracking is off — must remain None.
    assert authorship.update(None, "old", "new", "alice@x") is None


def test_update_pure_append():
    runs = [("alice@x", 5)]
    out = authorship.update(runs, "hello", "hello world", "bob@x")
    assert out == [("alice@x", 5), ("bob@x", 6)]


def test_update_pure_prepend():
    runs = [("alice@x", 5)]
    out = authorship.update(runs, "world", "hello world", "bob@x")
    assert out == [("bob@x", 6), ("alice@x", 5)]


def test_update_middle_insert():
    runs = [("alice@x", 6)]  # "abcdef"
    out = authorship.update(runs, "abcdef", "abcXYdef", "bob@x")
    assert out == [("alice@x", 3), ("bob@x", 2), ("alice@x", 3)]


def test_update_middle_delete():
    # delete "cd" from "abcdef"; alice's run shrinks to 4 chars total
    runs = [("alice@x", 6)]
    out = authorship.update(runs, "abcdef", "abef", "bob@x")
    assert out == [("alice@x", 4)]


def test_update_replace_keeps_outer_attribution():
    # alice wrote "abcdef"; bob replaces "cd" with "XY"
    runs = [("alice@x", 6)]
    out = authorship.update(runs, "abcdef", "abXYef", "bob@x")
    assert out == [("alice@x", 2), ("bob@x", 2), ("alice@x", 2)]


def test_update_coalesces_same_author():
    # Bob deletes the alice middle so two of his neighbouring runs collapse.
    runs = [("bob@x", 2), ("alice@x", 2), ("bob@x", 2)]  # "BBaaBB" → "BBBB"
    out = authorship.update(runs, "BBaaBB", "BBBB", "bob@x")
    assert out == [("bob@x", 4)]


def test_update_full_replacement():
    runs = [("alice@x", 5)]
    out = authorship.update(runs, "hello", "完全不同", "bob@x")
    assert out == [("bob@x", 4)]


def test_update_keeps_empty_when_unchanged():
    runs = [("alice@x", 5)]
    out = authorship.update(runs, "hello", "hello", "bob@x")
    assert out == [("alice@x", 5)]


def test_resync_when_runs_drift():
    # Simulate legacy data: runs disagree with old_content length.
    runs = [("alice@x", 3)]  # claims 3 chars but content is "hello"
    out = authorship.update(runs, "hello", "hello world", "bob@x")
    # We can't reconstruct the truth, but we should never crash and the total
    # length must equal the new content length.
    assert sum(n for _, n in out) == len("hello world")


def test_dumps_roundtrip():
    runs = [("alice@x", 3), ("bob@x", 4)]
    blob = authorship.dumps(runs)
    assert authorship.loads(blob) == runs


def test_loads_invalid_returns_none():
    assert authorship.loads(None) is None
    assert authorship.loads("not json") is None
    assert authorship.loads("[1, 2, 3]") is None  # wrong shape


def test_to_wire_shape():
    assert authorship.to_wire([("alice@x", 2)]) == [{"a": "alice@x", "n": 2}]
    assert authorship.to_wire(None) is None
