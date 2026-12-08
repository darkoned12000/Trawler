"""Thread-safe pool of authenticated NNTP connections for one server."""
import socket
import threading
import time

from .nntp import NNTPClient, NNTPError


def is_too_many_connections(error):
    text = str(error).lower()
    return any(
        phrase in text
        for phrase in ("too many connections", "connection limit", "maximum connections", "max connections")
    )


class ConnectionPool:
    """Hands out at most ``limit`` authenticated connections and reuses them.

    Connections are idle-tracked: one that sat unused for longer than
    ``idle_timeout`` is probed with DATE before reuse (and replaced when dead).
    Failed connects are retried with exponential backoff; a provider that says
    "too many connections" lowers the limit for the rest of the session.
    """

    def __init__(self, cfg, limit=4, log=None, max_attempts=3, base_delay=0.5,
                 idle_timeout=300, on_bytes=None):
        self.cfg = cfg
        self.limit = max(1, int(limit))
        self._log = log or (lambda message: None)
        self._on_bytes = on_bytes
        self._max_attempts = max(1, int(max_attempts))
        self._base_delay = max(0.0, float(base_delay))
        self._idle_timeout = max(0.0, float(idle_timeout))
        self._condition = threading.Condition()
        self._idle = []           # [(client, last_used monotonic)]
        self._checked_out = set()
        self._count = 0           # open + connecting connections
        self._closed = False

    # -- public API --------------------------------------------------------
    def acquire(self):
        while True:
            candidate = None
            with self._condition:
                if self._closed:
                    raise NNTPError("The connection pool is closed.")
                if self._idle:
                    candidate = self._idle.pop()
                elif self._count < self.limit:
                    self._count += 1
                else:
                    self._condition.wait(timeout=5)
                    continue
            if candidate is not None:
                client, last_used = candidate
                if time.monotonic() - last_used <= self._idle_timeout or self._probe(client):
                    with self._condition:
                        self._checked_out.add(client)
                    return client
                self._log("An idle connection expired; reconnecting.")
                client.quit()
                with self._condition:
                    self._count -= 1
                    self._condition.notify_all()
                continue
            try:
                client = self._connect_with_retry()
            except Exception:
                with self._condition:
                    self._count -= 1
                    self._condition.notify_all()
                raise
            with self._condition:
                self._checked_out.add(client)
            return client

    def release(self, client, broken=False, error=None):
        """Return a connection. ``broken`` closes it instead of reusing it."""
        close = False
        with self._condition:
            self._checked_out.discard(client)
            if self._closed or broken:
                self._count -= 1
                close = True
            else:
                self._idle.append((client, time.monotonic()))
            if error is not None and is_too_many_connections(error):
                self.limit = max(1, self.limit - 1)
                self._log(f"Provider connection limit reached; pool lowered to {self.limit}.")
            self._condition.notify_all()
        if close:
            client.quit()

    def close(self):
        """Refuse new work and close idle connections; checked-out ones close on release."""
        with self._condition:
            self._closed = True
            idle = [client for client, _ in self._idle]
            self._idle.clear()
            self._count -= len(idle)
            self._condition.notify_all()
        for client in idle:
            client.quit()

    def abort(self):
        """Shut every connection down (used for cancel), then close the pool."""
        with self._condition:
            self._closed = True
            clients = [client for client, _ in self._idle] + list(self._checked_out)
            self._idle.clear()
            self._condition.notify_all()
        for client in clients:
            if client.sock:
                try:
                    client.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _probe(client):
        try:
            client.command("DATE")
            return True
        except (NNTPError, OSError):
            return False

    def _connect_with_retry(self):
        delay = self._base_delay
        attempts = 0
        while True:
            attempts += 1
            client = NNTPClient(
                self.cfg["host"], self.cfg["port"], self.cfg.get("ssl", True),
                on_bytes=self._on_bytes, proxy=self.cfg.get("proxy"),
            )
            try:
                client.connect()
                client.login(self.cfg.get("username", ""), self.cfg.get("password", ""))
                self._log(f"Connected to {self.cfg['host']}:{self.cfg['port']} (limit {self.limit}).")
                return client
            except NNTPError as exc:
                client.quit()
                if "login failed" in str(exc).lower():
                    raise
                if is_too_many_connections(exc):
                    with self._condition:
                        self.limit = max(1, self.limit - 1)
                    self._log(f"Provider connection limit reached; pool lowered to {self.limit}.")
                if attempts >= self._max_attempts:
                    raise
                self._log(f"Connection failed ({exc}); retrying in {delay:g}s.")
                time.sleep(delay)
                delay = min(max(delay * 2, 0.5), 8.0)
            except OSError as exc:
                client.quit()
                if attempts >= self._max_attempts:
                    raise NNTPError(f"Network error: {exc}") from None
                self._log(f"Connection failed ({exc}); retrying in {delay:g}s.")
                time.sleep(delay)
                delay = min(max(delay * 2, 0.5), 8.0)
