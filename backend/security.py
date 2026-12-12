import hashlib
import hmac
import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from dotenv import load_dotenv

load_dotenv()

ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY")
if not ENCRYPTION_KEY:
    raise RuntimeError(
        "ENCRYPTION_KEY is required; refusing to start without application encryption"
    )

# Key rotation: put the NEW key in ENCRYPTION_KEY and the old key(s), comma separated,
# in ENCRYPTION_KEYS_PREVIOUS. New data is encrypted with the first key; old data stays
# readable. scripts/rotate_encryption.py re-encrypts existing rows with the new key.
_previous_keys = [
    key.strip() for key in os.getenv("ENCRYPTION_KEYS_PREVIOUS", "").split(",") if key.strip()
]

try:
    _primary = Fernet(ENCRYPTION_KEY.encode("utf-8"))
    fernet = MultiFernet([_primary] + [Fernet(key.encode("utf-8")) for key in _previous_keys])
except Exception as error:
    raise RuntimeError("ENCRYPTION_KEY (or ENCRYPTION_KEYS_PREVIOUS) is invalid; expected Fernet keys") from error

_hash_key = hashlib.sha256(b"memoryai-content-hash:" + ENCRYPTION_KEY.encode("utf-8")).digest()


def encrypt_text(text: str, user_email: str = "") -> str:
    """Encrypt text before persistence; never silently fall back to plaintext."""
    if not text:
        return text
    try:
        return fernet.encrypt(text.encode("utf-8")).decode("utf-8")
    except Exception as error:
        raise RuntimeError("Failed to encrypt sensitive text") from error


def decrypt_text(text: str) -> str:
    """
    Decrypt text using the configured key(s).

    InvalidToken is retained as a compatibility path for legacy plaintext rows. New writes
    never use this path. Other failures are raised instead of being returned as plaintext.
    """
    if not text:
        return text
    try:
        return fernet.decrypt(text.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return text
    except Exception as error:
        raise RuntimeError("Failed to decrypt sensitive text") from error


def rotate_text(text: str) -> str:
    """Re-encrypt a stored value with the primary key (plaintext legacy rows get encrypted)."""
    if not text:
        return text
    try:
        return fernet.rotate(text.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return encrypt_text(text)


def content_hash(user_id: str, text: str) -> str:
    """Keyed hash for duplicate detection; reveals nothing about the text without the key."""
    normalized = " ".join((text or "").split())
    message = f"{user_id}\n{normalized}".encode("utf-8")
    return hmac.new(_hash_key, message, hashlib.sha256).hexdigest()
