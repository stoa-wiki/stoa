from unittest.mock import MagicMock

import pytest

from stoa.db import session_scope


def _factory_returning(session):
    def factory():
        return session
    return factory


def test_session_scope_commits_on_success():
    session = MagicMock()
    with session_scope(_factory_returning(session)) as s:
        assert s is session
    session.commit.assert_called_once()
    session.rollback.assert_not_called()
    session.close.assert_called_once()


def test_session_scope_rolls_back_on_exception():
    session = MagicMock()
    with pytest.raises(ValueError):
        with session_scope(_factory_returning(session)) as s:
            assert s is session
            raise ValueError("boom")
    session.commit.assert_not_called()
    session.rollback.assert_called_once()
    session.close.assert_called_once()
