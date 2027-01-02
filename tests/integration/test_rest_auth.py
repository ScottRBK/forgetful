"""Integration tests for REST API authentication (get_user_from_request)

Tests the HTTP auth path using FastMCP's StaticTokenVerifier for realistic testing.
"""
from unittest.mock import AsyncMock

import pytest

from app.config.settings import settings
from app.middleware.auth import get_user_from_request


class MockRequest:
    """Mock Starlette Request for testing"""
    def __init__(self, headers: dict | None = None):
        self.headers = headers or {}


class MockFastMCP:
    """Mock FastMCP instance with configurable auth provider"""
    def __init__(self, user_service, auth_provider=None):
        self.user_service = user_service
        self.auth = auth_provider


class MockAccessToken:
    """Mock AccessToken returned by auth provider"""
    def __init__(self, claims: dict):
        self.claims = claims


# ============================================
# Auth Disabled Tests (mcp.auth = None)
# ============================================


@pytest.mark.asyncio
async def test_no_auth_returns_default_user(test_user_service):
    """When mcp.auth is None, returns default user."""
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=None)
    request = MockRequest()

    user = await get_user_from_request(request, mcp)

    assert user is not None
    assert user.external_id == settings.DEFAULT_USER_ID
    assert user.name == settings.DEFAULT_USER_NAME
    assert user.email == settings.DEFAULT_USER_EMAIL


@pytest.mark.asyncio
async def test_no_auth_idempotent(test_user_service):
    """Repeated calls with no auth return same user."""
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=None)
    request = MockRequest()

    user1 = await get_user_from_request(request, mcp)
    user2 = await get_user_from_request(request, mcp)

    assert user1.id == user2.id
    assert user1.external_id == user2.external_id


# ============================================
# Auth Enabled Tests (mcp.auth configured)
# ============================================


@pytest.mark.asyncio
async def test_missing_auth_header_raises(test_user_service):
    """Missing Authorization header raises ValueError."""
    # Create mock auth provider (presence means auth is enabled)
    mock_auth = AsyncMock()
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={})  # No Authorization header

    with pytest.raises(ValueError, match="Missing or invalid Authorization header"):
        await get_user_from_request(request, mcp)


@pytest.mark.asyncio
async def test_invalid_bearer_format_raises(test_user_service):
    """Authorization header without 'Bearer ' prefix raises ValueError."""
    mock_auth = AsyncMock()
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Basic abc123"})

    with pytest.raises(ValueError, match="Missing or invalid Authorization header"):
        await get_user_from_request(request, mcp)


@pytest.mark.asyncio
async def test_invalid_token_raises(test_user_service):
    """Invalid token (verify_token returns None) raises ValueError."""
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=None)
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Bearer invalid-token"})

    with pytest.raises(ValueError, match="Invalid or expired token"):
        await get_user_from_request(request, mcp)


@pytest.mark.asyncio
async def test_missing_sub_claim_raises(test_user_service):
    """Token without 'sub' claim raises ValueError."""
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "name": "Test User",
        "email": "test@example.com",
        # Missing 'sub'
    }))
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Bearer token-without-sub"})

    with pytest.raises(ValueError, match="Token missing 'sub' claim"):
        await get_user_from_request(request, mcp)


@pytest.mark.asyncio
async def test_valid_token_extracts_all_claims(test_user_service):
    """Valid token with all claims extracts user correctly."""
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "sub": "auth0|user-123",
        "name": "Test User",
        "email": "test@example.com",
    }))
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Bearer valid-token"})

    user = await get_user_from_request(request, mcp)

    assert user is not None
    assert user.external_id == "auth0|user-123"
    assert user.name == "Test User"
    assert user.email == "test@example.com"
    mock_auth.verify_token.assert_called_once_with("valid-token")


@pytest.mark.asyncio
async def test_minimal_claims_uses_fallbacks(test_user_service):
    """Token with only 'sub' uses fallback name and email."""
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "sub": "minimal-user-456",
        # No name, email
    }))
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Bearer minimal-token"})

    user = await get_user_from_request(request, mcp)

    assert user is not None
    assert user.external_id == "minimal-user-456"
    assert user.name == "User minimal-user-456"  # Fallback
    assert user.email == "minimal-user-456@oauth.local"  # Fallback


@pytest.mark.asyncio
async def test_preferred_username_fallback(test_user_service):
    """Token uses 'preferred_username' when 'name' missing."""
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "sub": "oidc-user-789",
        "preferred_username": "jdoe",
        "email": "jdoe@example.com",
        # No 'name'
    }))
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Bearer oidc-token"})

    user = await get_user_from_request(request, mcp)

    assert user.name == "jdoe"  # Falls back to preferred_username


@pytest.mark.asyncio
async def test_login_fallback_github_pattern(test_user_service):
    """Token uses 'login' claim for GitHub pattern."""
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "sub": "12345678",
        "login": "scottrbk",
        "email": "scott@example.com",
        # No 'name' or 'preferred_username'
    }))
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Bearer github-token"})

    user = await get_user_from_request(request, mcp)

    assert user.name == "scottrbk"  # Falls back to login


@pytest.mark.asyncio
async def test_auth_idempotent(test_user_service):
    """Repeated calls with same token return same user."""
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "sub": "repeat-user-999",
        "name": "Repeat User",
        "email": "repeat@example.com",
    }))
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Bearer same-token"})

    user1 = await get_user_from_request(request, mcp)
    user2 = await get_user_from_request(request, mcp)

    assert user1.id == user2.id
    assert user1.external_id == user2.external_id


@pytest.mark.asyncio
async def test_lowercase_bearer_accepted(test_user_service):
    """RFC 6750: Bearer scheme is case-insensitive."""
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "sub": "case-user-111",
        "name": "Case User",
        "email": "case@example.com",
    }))
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "bearer lowercase-token"})

    user = await get_user_from_request(request, mcp)

    assert user is not None
    assert user.external_id == "case-user-111"
    mock_auth.verify_token.assert_called_once_with("lowercase-token")


# ============================================
# Scope Enforcement Tests (Issue #308)
# ============================================


@pytest.mark.asyncio
async def test_read_token_allows_reads_and_denies_writes(test_user_service):
    """A read-scoped token can access read routes but is denied write routes."""
    from app.middleware.auth import TokenCache

    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "sub": "reader-1",
        "scope": "read",
    }))
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    mcp.token_cache = TokenCache()
    request = MockRequest(headers={"Authorization": "Bearer read-token"})

    user = await get_user_from_request(request, mcp, required_scope="read:memories")
    assert user.external_id == "reader-1"

    # Cross-resource read also allowed by bare 'read'.
    user2 = await get_user_from_request(request, mcp, required_scope="read")
    assert user2.external_id == "reader-1"

    # Cache hit must still deny writes.
    with pytest.raises(PermissionError, match="write:memories"):
        await get_user_from_request(request, mcp, required_scope="write:memories")

    with pytest.raises(PermissionError, match="write:sessions"):
        await get_user_from_request(
            request,
            mcp,
            required_scope="write:sessions",
            explicit_token_scope=True,
        )


@pytest.mark.asyncio
async def test_write_token_allows_non_session_writes_only(test_user_service):
    """Broad 'write' allows non-session writes, denies reads, and denies session writes."""
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "sub": "writer-1",
        "scope": "write",
    }))
    mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Bearer write-token"})

    user = await get_user_from_request(request, mcp, required_scope="write:memories")
    assert user.external_id == "writer-1"

    # 'write' does not imply 'read'.
    with pytest.raises(PermissionError, match="read:memories"):
        await get_user_from_request(request, mcp, required_scope="read:memories")

    # Session writes still require explicit 'write:sessions'.
    with pytest.raises(PermissionError, match="explicit write:sessions"):
        await get_user_from_request(
            request,
            mcp,
            required_scope="write:sessions",
            explicit_token_scope=True,
        )


@pytest.mark.asyncio
async def test_category_wildcard_and_invalid_token_scopes(test_user_service):
    """Category, wildcard, unrecognised, invalid, and absent scope claims behave as documented."""
    cases = [
        ("read:memories", "read:memories", False, True),
        ("read:memories", "write:memories", False, False),
        ("read:memories", "read:projects", False, False),
        ("read:memories", "read", False, False),
        ("write:memories", "write:memories", False, True),
        ("write:memories", "write:projects", False, False),
        ("*", "write:memories", False, True),
        ("*", "write:sessions", True, False),
        ("write:sessions", "write:sessions", True, True),
        ("openid", "read:memories", False, False),
        ("openid", "write:memories", False, False),
        ([123], "read:memories", False, False),
        (None, "write:memories", False, True),
        (None, "write:sessions", True, False),
    ]
    for scope_claim, required, explicit, should_allow in cases:
        claims = {"sub": f"user-{scope_claim}-{required}"}
        if scope_claim is not None:
            claims["scope"] = scope_claim
        mock_auth = AsyncMock()
        mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims=claims))
        mcp = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
        request = MockRequest(headers={"Authorization": "Bearer t"})

        if should_allow:
            user = await get_user_from_request(
                request,
                mcp,
                required_scope=required,
                explicit_token_scope=explicit,
            )
            assert user is not None
        else:
            with pytest.raises(PermissionError):
                await get_user_from_request(
                    request,
                    mcp,
                    required_scope=required,
                    explicit_token_scope=explicit,
                )


@pytest.mark.asyncio
async def test_instance_scope_ceiling_blocks_rest_requests(test_user_service, monkeypatch):
    """FORGETFUL_SCOPES ceiling applies whether auth is enabled or disabled."""
    monkeypatch.setattr(settings, "FORGETFUL_SCOPES", "read")

    # Auth disabled
    mcp_no_auth = MockFastMCP(user_service=test_user_service, auth_provider=None)
    assert await get_user_from_request(MockRequest(), mcp_no_auth, required_scope="read:memories")
    with pytest.raises(PermissionError, match="Instance requires write:memories"):
        await get_user_from_request(MockRequest(), mcp_no_auth, required_scope="write:memories")

    # Auth enabled with write token
    mock_auth = AsyncMock()
    mock_auth.verify_token = AsyncMock(return_value=MockAccessToken(claims={
        "sub": "writer-2",
        "scope": "write",
    }))
    mcp_auth = MockFastMCP(user_service=test_user_service, auth_provider=mock_auth)
    request = MockRequest(headers={"Authorization": "Bearer write-token"})
    with pytest.raises(PermissionError, match="Instance requires write:memories"):
        await get_user_from_request(request, mcp_auth, required_scope="write:memories")
