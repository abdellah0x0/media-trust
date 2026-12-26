from app.core.security import create_access_token, hash_password, verify_password


def test_password_is_hashed_and_verifiable():
    hashed = hash_password("correct-horse-battery")
    assert hashed != "correct-horse-battery"
    assert verify_password("correct-horse-battery", hashed)
    assert not verify_password("wrong-password", hashed)


def test_access_token_contains_subject(monkeypatch):
    import jwt

    from app.core.config import settings

    monkeypatch.setattr(settings, "jwt_secret_key", "unit-test-secret-key-with-at-least-32-chars")
    token = create_access_token("user-123")
    claims = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    assert claims["sub"] == "user-123"
