"""Password hashing with scrypt from the standard library."""
import hashlib
import hmac
import secrets

MIN_LENGTH = 12


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f'scrypt${salt.hex()}${_derive(password, salt).hex()}'


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, expected = stored.split('$')
        return scheme == 'scrypt' and hmac.compare_digest(_derive(password, bytes.fromhex(salt)).hex(), expected)
    except ValueError:
        return False


# No look-alike characters (0/O, 1/l/I), so a password can be copied by hand.
ALPHABET = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789!@#$%*?'


def generate_password(length: int = 16) -> str:
    return ''.join(secrets.choice(ALPHABET) for _ in range(length))
