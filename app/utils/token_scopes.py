"""Forgetful permissions come from verified claims, in OAuth scope then scp order."""


def scope_claim_tokens(claims: dict) -> list[str]:
    for name in ("scope", "scp"):
        value = claims.get(name)
        if not value:
            continue
        items = [value] if isinstance(value, str) else value
        if not isinstance(items, (tuple, list)) or not all(isinstance(item, str) for item in items):
            return ["<invalid-scope-claim>"]
        tokens = [token for item in items for token in item.split()]
        if tokens:
            return tokens
    return []
