"""Optional system-keyring storage for server passwords.

Uses the ``keyring`` package when it is installed and a real backend is
available; the config file remains the fallback so nothing breaks without it.
"""
SERVICE = "trawler"


def _backend():
    """The keyring module when a working backend is available, else None."""
    try:
        import keyring
        from keyring.backends import fail
    except Exception:
        return None
    try:
        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
    except Exception:
        return None
    return keyring


def available():
    return _backend() is not None


def account_key(host, port, username):
    return f"{(host or '').strip().lower()}:{int(port or 563)}:{username or ''}"


def store_password(host, port, username, password):
    """Save a password in the keyring; returns True when it was stored."""
    backend = _backend()
    if backend is None or not password:
        return False
    try:
        backend.set_password(SERVICE, account_key(host, port, username), password)
        return True
    except Exception:
        return False


def load_password(host, port, username):
    backend = _backend()
    if backend is None:
        return ""
    try:
        return backend.get_password(SERVICE, account_key(host, port, username)) or ""
    except Exception:
        return ""


def forget_password(host, port, username):
    backend = _backend()
    if backend is None:
        return
    try:
        backend.delete_password(SERVICE, account_key(host, port, username))
    except Exception:
        pass
