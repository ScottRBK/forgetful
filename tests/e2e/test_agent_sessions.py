import pytest

from tests.session_cases import SessionCases

pytestmark = [pytest.mark.e2e, pytest.mark.asyncio(loop_scope="session")]
SETTINGS_OVERRIDE = {"SESSIONS_ENABLED": True}


@pytest.fixture
def session_app(postgres_app):
    return postgres_app


class TestPostgresSessions(SessionCases):
    pass
