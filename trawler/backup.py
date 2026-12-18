"""Encrypted settings export and import (portable between machines).

The file is a magic header, a random salt and a Fernet token. The key is
derived from the user's password with PBKDF2-HMAC-SHA256, so the export needs
only the ``cryptography`` package (an optional dependency).
"""
import copy
import json
import os
from pathlib import Path

MAGIC = b"TRAWLER-SETTINGS-1\n"
SALT_BYTES = 16
ITERATIONS = 480_000


def _fernet(password, salt):
    import base64

    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ITERATIONS
    )
    return Fernet(base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8"))))


def available():
    try:
        import cryptography  # noqa: F401
    except Exception:
        return False
    return True


def _with_keyring_passwords(config):
    """A copy of the settings with passwords pulled back from the keyring."""
    from . import secrets

    payload = copy.deepcopy(config)
    entries = [payload] + [
        entry for entry in payload.get("servers") or [] if isinstance(entry, dict)
    ]
    for entry in entries:
        if entry.get("password") or not entry.get("host"):
            continue
        entry["password"] = secrets.load_password(
            entry.get("host", ""), entry.get("port", 563), entry.get("username", "")
        )
    return payload


def export_settings(path, config, password):
    """Write the settings encrypted with ``password`` (raises ValueError/OSError)."""
    if not password:
        raise ValueError("Enter a password to protect the export.")
    salt = os.urandom(SALT_BYTES)
    payload = _with_keyring_passwords(config)
    token = _fernet(password, salt).encrypt(json.dumps(payload, indent=2).encode("utf-8"))
    target = Path(path)
    temp = target.with_name(target.name + ".tmp")
    try:
        temp.write_bytes(MAGIC + salt + token)
        os.replace(temp, target)  # never truncate an existing backup in place
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def import_settings(path, password):
    """Decrypt an export and return the config dict.

    Raises ValueError for a wrong password, a damaged file or a foreign file.
    """
    data = Path(path).read_bytes()
    if not data.startswith(MAGIC):
        raise ValueError("This is not a Trawler settings export.")
    salt = data[len(MAGIC):len(MAGIC) + SALT_BYTES]
    token = data[len(MAGIC) + SALT_BYTES:]
    try:
        plain = _fernet(password, salt).decrypt(token)
    except Exception:
        raise ValueError("Wrong password (or the file is damaged).") from None
    try:
        loaded = json.loads(plain)
    except ValueError:
        raise ValueError("The export does not contain valid settings.") from None
    if not isinstance(loaded, dict):
        raise ValueError("The export does not contain valid settings.")
    return loaded
