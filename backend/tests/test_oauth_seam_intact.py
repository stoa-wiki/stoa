"""Seam-intact tests (the D6-revised obligation).

These guard the isolation SEAM that a future pooled-RLS deployment layer keys on, and guard
against this OSS build accidentally growing pooled-tenancy scope. The rule: every new tenant-scoped
table carries an `owner_id` so a later RLS policy can key on it with NO schema change, the OSS
single-owner model stays byte-identical, and NOTHING in this build introduces a tenancy_mode setting
or RLS DDL (that belongs to an optional deployment layer, not here).
"""


def test_new_oauth_tables_carry_owner_id_or_are_instance_scoped():
    """Seam-intact (deployment-layer readiness): tenant-scoped new tables MUST carry owner_id so a future
    RLS policy keys on it with no schema change. (OAuthAuthorizationCode + OAuthConsent are per-owner;
    OAuthClient carries owner_id too. AuthAuditLog uses actor_id, IdentityLogin identity_id — both are
    identity-scoped, which is the seam.) We assert owner_id not only EXISTS but is a FK into identities
    — so the guard bites if the column is ever repurposed to point elsewhere (the RLS-later key would
    then silently break)."""
    from stoa.models import OAuthClient, OAuthAuthorizationCode, OAuthConsent
    for model in (OAuthClient, OAuthAuthorizationCode, OAuthConsent):
        assert hasattr(model, "owner_id")
        col = model.__table__.c.owner_id
        assert any("identities" in str(fk.column.table) for fk in col.foreign_keys), (
            f"{model.__name__}.owner_id must be a FK into identities (the RLS-later seam key)")


def test_single_owner_login_unchanged(db_session):
    """The OSS single-owner model is byte-identical: first identity is the owner, second is not."""
    from stoa.auth.bootstrap import claim_or_load_identity
    from stoa.auth.identity import Identity
    first = claim_or_load_identity(db_session, Identity(subject="oidc|1", email="a@x.io", source="oidc")); db_session.flush()
    assert first.is_owner is True
    second = claim_or_load_identity(db_session, Identity(subject="oidc|2", email="b@x.io", source="oidc")); db_session.flush()
    assert second.is_owner is False


def test_no_tenancy_mode_setting_introduced():
    """This OSS build must NOT introduce a tenancy_mode setting or RLS — pooled tenancy belongs to an
    optional deployment layer. Guard against accidental scope creep."""
    from stoa.config import Settings
    assert not hasattr(Settings(), "tenancy_mode")


def test_no_rls_in_migrations():
    """No migration in this build enables RLS (that belongs to an optional deployment layer). Grep the migrations dir for RLS DDL."""
    import pathlib
    mig = pathlib.Path(__file__).resolve().parents[1] / "migrations" / "versions"
    hits = []
    for f in mig.glob("*.py"):
        t = f.read_text().upper()
        if "ROW LEVEL SECURITY" in t or "CREATE POLICY" in t:
            hits.append(f.name)
    assert hits == [], f"unexpected RLS DDL in {hits} — pooled RLS belongs to an optional deployment layer, not this build"
