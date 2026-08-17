"""Rank/capability-based role checks (scale-ready shape).

`role_satisfies(have, need)` compares two roles by RANK, not string-equality, so a new role
(e.g. "comment") slots in with ONE map entry and every existing `>= need` check keeps working
unchanged. Behavior for today's read/write/owner cases is byte-identical to the old
`role != "write"` compare (owner arrives here as "write" — see grant_role)."""
from stoa.auth.roles import ROLE_RANK, role_satisfies


def test_write_satisfies_read():
    # A writer can do anything a reader can (higher rank).
    assert role_satisfies("write", "read") is True


def test_write_satisfies_write():
    assert role_satisfies("write", "write") is True


def test_read_does_not_satisfy_write():
    # A reader cannot satisfy a write requirement — the exact 403 case.
    assert role_satisfies("read", "write") is False


def test_read_satisfies_read():
    assert role_satisfies("read", "read") is True


def test_owner_is_implicit_write():
    # grant_role returns "write" for the owner, so the rank check treats owner==write today.
    assert role_satisfies("write", "read") is True
    assert role_satisfies("write", "write") is True


def test_unknown_have_satisfies_nothing():
    # An unrecognized role we HAVE ranks below read (-1) -> cannot satisfy any real need.
    assert role_satisfies("bogus", "read") is False


def test_unknown_need_is_unsatisfiable():
    # An unrecognized role we NEED ranks impossibly high (999) -> nothing satisfies it (fail-closed).
    assert role_satisfies("write", "bogus") is False


def test_new_role_slots_in_with_one_map_entry():
    # The whole point of the rank shape: a future role is added by ONE entry in ROLE_RANK, no rewrite.
    ROLE_RANK["comment"] = 0  # same rank as read (local mutation; module state is fine for the assert)
    try:
        assert role_satisfies("comment", "read") is True   # comment can read
        assert role_satisfies("write", "comment") is True  # writer outranks comment
        assert role_satisfies("comment", "write") is False # comment cannot write
    finally:
        del ROLE_RANK["comment"]  # don't leak into other tests
