import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../backend")))

import auth

def test_password_strength_validation():
    # Valid passwords
    assert auth.validate_password_strength("StrongPass123!") is True
    assert auth.validate_password_strength("Cloud#Store2026") is True

    # Too short (< 8 chars)
    assert auth.validate_password_strength("Short1!") is False

    # Missing uppercase
    assert auth.validate_password_strength("lowercase123!") is False

    # Missing lowercase
    assert auth.validate_password_strength("UPPERCASE123!") is False

    # Missing digit
    assert auth.validate_password_strength("NoDigitsHere!") is False

    # Missing special character
    assert auth.validate_password_strength("NoSpecialChar123") is False

def test_password_hashing_and_verification():
    raw_password = "SecurePassword@2026"
    hashed = auth.get_password_hash(raw_password)

    assert hashed != raw_password
    assert auth.verify_password(raw_password, hashed) is True
    assert auth.verify_password("WrongPassword!", hashed) is False

def test_jwt_access_token_creation_and_decoding():
    user_payload = {"sub": "user-uuid-1234", "email": "test@cloudstore.dev"}
    token = auth.create_access_token(user_payload)

    decoded = auth.decode_access_token(token)
    assert decoded is not None
    assert decoded["sub"] == "user-uuid-1234"
    assert decoded["email"] == "test@cloudstore.dev"
    assert decoded["type"] == "access"

def test_name_sanitization():
    # Path traversal attack
    assert auth.sanitize_name("../../../etc/passwd") == "passwd"
    assert ".." not in auth.sanitize_name("..\\..\\windows\\system32")

    # Forbidden Windows/Linux filesystem characters
    sanitized = auth.sanitize_name("my<bad>file:name*?.txt")
    assert "<" not in sanitized
    assert ">" not in sanitized
    assert ":" not in sanitized
    assert "*" not in sanitized
    assert "?" not in sanitized

    # Empty or control characters
    assert auth.sanitize_name("\x00\x1f") == "unnamed"
    assert auth.sanitize_name("") == "unnamed"

def test_password_reset_token():
    email = "user@cloudstore.dev"
    token = auth.create_reset_token(email)

    decoded_email = auth.decode_reset_token(token)
    assert decoded_email == email

    # Regular access token must not be accepted as password reset token
    fake_token = auth.create_access_token({"sub": email})
    assert auth.decode_reset_token(fake_token) is None
