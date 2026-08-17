"""Rank/capability-based brain-role comparison (scale-ready shape).

Brain access is APP-LAYER (a BrainGrant row says an identity has "read" or "write" on a brain);
the tenant WALL (isolation) is a separate concern that lives in RLS keyed on tenant_id — roles are
NOT put into RLS. Comparing roles by RANK instead of string-equality means a new role (e.g. a future
"comment") slots in with ONE entry in ROLE_RANK and every existing `>= need` check keeps working —
no rewrite. Behavior for today's read/write/owner cases is identical to the old `role != "write"`
compare (the owner arrives as "write" from grant_role, so owner satisfies both read and write)."""

# One map entry per role, ordered by capability. Owner is implicit-write (grant_role returns
# "write" for the owner), so it needs no entry here. A new role = one line.
ROLE_RANK = {"read": 0, "write": 1}


def role_satisfies(have: str, need: str) -> bool:
    """True iff a caller holding role `have` meets a requirement of at least role `need`.

    Fail-closed on the unknown: an unrecognized `have` ranks below every real role (-1) so it
    satisfies nothing; an unrecognized `need` ranks impossibly high (999) so nothing satisfies it."""
    return ROLE_RANK.get(have, -1) >= ROLE_RANK.get(need, 999)
