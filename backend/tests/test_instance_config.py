"""Hosting-edition flag + operator navigation links: the public /instance capability endpoint.

The SPA's LocationBadge reads the instance's hosting edition from here — an EXPLICIT operator/config
flag, NEVER auto-detected. These tests pin the contract: default is the honest "self-hosted" fallback,
the value is echoed verbatim from config, and the endpoint is public (no auth) + leaks no secrets.

The endpoint also surfaces `nav_links` — an OPTIONAL, operator-configured list of extra top-bar links
({label, href}), read-only like `hosting_edition`. Default EMPTY, so a self-hoster's top bar is
byte-identical (nothing rendered); an operator sets STOA_NAV_LINKS (JSON) to add links.
"""


def test_instance_config_defaults_self_hosted(api_client):
    r = api_client.get("/instance")
    assert r.status_code == 200
    body = r.json()
    # Read-only capability doc: hosting edition + (empty by default) nav links, no secrets.
    assert body == {"hosting_edition": "self-hosted", "nav_links": []}


def test_instance_config_reflects_local_edition(api_client, monkeypatch):
    from stoa.api import deps

    monkeypatch.setattr(deps._settings, "hosting_edition", "local", raising=False)
    r = api_client.get("/instance")
    assert r.status_code == 200
    assert r.json() == {"hosting_edition": "local", "nav_links": []}


def test_instance_config_reflects_managed_edition(api_client, monkeypatch):
    from stoa.api import deps

    monkeypatch.setattr(deps._settings, "hosting_edition", "managed", raising=False)
    r = api_client.get("/instance")
    assert r.status_code == 200
    assert r.json() == {"hosting_edition": "managed", "nav_links": []}


def test_instance_config_nav_links_default_empty(api_client):
    """Default (env unset) = an EMPTY nav-links list, so the top bar is byte-identical for a self-hoster."""
    r = api_client.get("/instance")
    assert r.status_code == 200
    assert r.json()["nav_links"] == []


def test_instance_config_surfaces_configured_nav_links(api_client, monkeypatch):
    """An operator-configured nav-links list is surfaced verbatim (label + href) — the config-driven,
    generic seam an outside composer uses to add top-bar links. The hrefs come from config, never code."""
    from stoa.api import deps
    from stoa.config import NavLink

    monkeypatch.setattr(
        deps._settings, "nav_links",
        [NavLink(label="Docs", href="https://docs.example/guide")], raising=False)
    r = api_client.get("/instance")
    assert r.status_code == 200
    assert r.json()["nav_links"] == [{"label": "Docs", "href": "https://docs.example/guide"}]
