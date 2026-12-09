import pytest

from tests.session_cases import SessionCases


@pytest.fixture
def session_app(sqlite_app):
    return sqlite_app


class TestSqliteSessions(SessionCases):
    pass
