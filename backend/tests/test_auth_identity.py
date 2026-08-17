from stoa.auth.identity import Identity, IMPLICIT_OWNER_SUBJECT, resolve_none


def test_none_mode_yields_fixed_implicit_owner():
    ident = resolve_none()
    assert isinstance(ident, Identity)
    assert ident.subject == IMPLICIT_OWNER_SUBJECT
    assert ident.is_owner is True
