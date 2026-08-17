"""alembic's env.py runs logging.config.fileConfig, which defaults to
disable_existing_loggers=True — silently killing every already-instantiated stoa.* logger when
migrations run in-process (e.g. migrate-on-boot). Guard that a pre-existing logger stays enabled."""
import logging
from logging.config import fileConfig
from pathlib import Path


def test_fileconfig_does_not_disable_existing_loggers():
    # A logger that exists BEFORE fileConfig runs (as stoa.* loggers do — env.py imports stoa at top).
    pre = logging.getLogger("stoa.pre_existing_probe")
    pre.setLevel(logging.INFO)
    ini = Path(__file__).resolve().parents[1] / "alembic.ini"

    # Reproduce env.py's call. With the default (disable_existing_loggers=True) this DISABLES `pre`.
    fileConfig(str(ini), disable_existing_loggers=False)

    assert pre.disabled is False, "fileConfig disabled a pre-existing logger — the logging footgun"


def test_env_py_actually_passes_the_flag():
    """Regression guard on env.py's REAL call (the behavioral test above pins stdlib behavior; this
    catches a revert of the fix itself). env.py runs migrations at import, so we assert on its source."""
    env_py = (Path(__file__).resolve().parents[1] / "migrations" / "env.py").read_text()
    assert "disable_existing_loggers=False" in env_py, \
        "env.py must call fileConfig(..., disable_existing_loggers=False)"
