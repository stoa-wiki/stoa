import stoa.auth.bootstrap as bootstrap


def test_provisioner_default_none():
    assert bootstrap._identity_provisioner is None


def test_set_and_clear_provisioner():
    sentinel = lambda session, ident: "ROW"
    bootstrap.set_identity_provisioner(sentinel)
    try:
        assert bootstrap._identity_provisioner is sentinel
    finally:
        bootstrap.set_identity_provisioner(None)
    assert bootstrap._identity_provisioner is None


def test_provision_identity_uses_default_when_none(monkeypatch):
    called = {}
    def fake_claim(session, ident, **kw):
        called["kw"] = kw
        return "DEFAULT_ROW"
    monkeypatch.setattr(bootstrap, "claim_or_load_identity", fake_claim)
    out = bootstrap.provision_identity(session="S", ident=object(), owner_eligible=True)
    assert out == "DEFAULT_ROW"
    assert called["kw"] == {"owner_eligible": True}


def test_provision_identity_uses_installed_provisioner():
    calls = {}
    def prov(session, ident):
        calls["args"] = (session, ident)
        return "PROVISIONED_ROW"
    bootstrap.set_identity_provisioner(prov)
    try:
        out = bootstrap.provision_identity(session="S", ident="I", owner_eligible=True)
    finally:
        bootstrap.set_identity_provisioner(None)
    assert out == "PROVISIONED_ROW"
    assert calls["args"] == ("S", "I")
