from stoa.db import session_scope, RLS_GUC_NAME


def test_guc_name_is_namespaced_constant():
    # A dotted custom GUC name is required (Postgres rejects unprefixed names on RDS); a single
    # shared constant prevents a typo from silently disabling isolation later. The
    # key is the TENANT (the isolation account), not the human owner.
    assert RLS_GUC_NAME == "app.current_tenant"


def test_session_scope_is_callable():
    # session_scope wraps one transaction (the SET LOCAL seam for the managed edition). Behavior unchanged today.
    assert callable(session_scope)
