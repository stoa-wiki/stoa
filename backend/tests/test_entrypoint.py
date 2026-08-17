import pytest

from stoa.entrypoint import resolve_database_url


def test_explicit_url_wins_over_parts():
    env = {
        "STOA_DATABASE_URL": "postgresql+psycopg://u:p@h:5432/db",
        "STOA_DB_HOST": "ignored", "STOA_DB_NAME": "ignored",
        "STOA_DB_USER": "ignored", "STOA_DB_PASSWORD": "ignored",
    }
    assert resolve_database_url(env) == "postgresql+psycopg://u:p@h:5432/db"


def test_assembles_from_parts():
    env = {
        "STOA_DB_HOST": "stoa.cluster-x.us-west-2.rds.amazonaws.com",
        "STOA_DB_PORT": "5432", "STOA_DB_NAME": "stoa",
        "STOA_DB_USER": "stoa", "STOA_DB_PASSWORD": "secret",
    }
    assert resolve_database_url(env) == (
        "postgresql+psycopg://stoa:secret@"
        "stoa.cluster-x.us-west-2.rds.amazonaws.com:5432/stoa"
    )


def test_port_defaults_to_5432():
    env = {"STOA_DB_HOST": "h", "STOA_DB_NAME": "stoa",
           "STOA_DB_USER": "stoa", "STOA_DB_PASSWORD": "pw"}
    assert resolve_database_url(env).endswith("@h:5432/stoa")


def test_url_encodes_special_chars_in_password():
    env = {"STOA_DB_HOST": "h", "STOA_DB_PORT": "5432", "STOA_DB_NAME": "stoa",
           "STOA_DB_USER": "stoa", "STOA_DB_PASSWORD": "p@ss/w:rd"}
    # @ / : must be percent-encoded so the DSN parses correctly.
    assert "p%40ss%2Fw%3Ard" in resolve_database_url(env)


def test_no_url_and_no_parts_returns_none():
    # Nothing provided → let the app's config default apply (local dev).
    assert resolve_database_url({}) is None


def test_partial_parts_is_an_error():
    env = {"STOA_DB_HOST": "h"}  # missing name/user/password
    with pytest.raises(SystemExit) as exc:
        resolve_database_url(env)
    # Operator-facing message (lands in CloudWatch on a misconfigured deploy): readable
    # env-var names, no Python list repr leaking through.
    msg = str(exc.value)
    assert "STOA_DB_HOST" in msg and "STOA_DB_NAME" in msg
    assert "['" not in msg  # not the raw list repr


def test_empty_url_falls_through_to_parts():
    # An empty STOA_DATABASE_URL (set-but-blank) is treated as unset, so part assembly applies.
    env = {"STOA_DATABASE_URL": "", "STOA_DB_HOST": "h", "STOA_DB_NAME": "stoa",
           "STOA_DB_USER": "stoa", "STOA_DB_PASSWORD": "pw"}
    assert resolve_database_url(env) == "postgresql+psycopg://stoa:pw@h:5432/stoa"
