"""Minimal NNTP client (nntplib was removed in Python 3.13)."""
import base64
import binascii
import quopri
import socket
import ssl
from email import message_from_bytes

from . import bandwidth
from .utils import normalize_message_id, parse_header_date

class NNTPError(Exception):
    """An error with a message that is safe to show to the user."""


class ArticleNotFound(NNTPError):
    """The server no longer has the requested article."""


class AuthenticationError(NNTPError):
    """The server rejected the username or password."""


class TooManyConnections(NNTPError):
    """The provider refused because the connection limit is reached."""


def is_too_many_connections_text(text):
    lowered = (text or "").lower()
    return any(
        phrase in lowered
        for phrase in ("too many connections", "connection limit", "maximum connections", "max connections")
    )


_SSL_CONTEXT = None


def _ssl_context():
    """One verified SSL context for the whole process (it is expensive to build)."""
    global _SSL_CONTEXT
    if _SSL_CONTEXT is None:
        _SSL_CONTEXT = ssl.create_default_context()
    return _SSL_CONTEXT

def header_record(article, subject, author, date, message_id, references, size, lines):
    """Normalise one overview/HDR result into a dict used by the database layer."""
    try:
        size = max(0, int(size))
    except (TypeError, ValueError):
        size = 0
    try:
        lines = max(0, int(lines))
    except (TypeError, ValueError):
        lines = 0
    return {
        "article": article,
        "subject": subject,
        "author": author,
        "date": date,
        "timestamp": parse_header_date(date),
        "message_id": message_id,
        "references": references,
        "bytes": size,
        "lines": lines,
    }

def parse_overview_line(line):
    """Parse one OVER/XOVER line (tab separated). Returns None for junk lines."""
    fields = line.split("\t")
    if len(fields) < 8:
        return None
    try:
        article = int(fields[0])
    except ValueError:
        return None
    return header_record(article, fields[1], fields[2], fields[3], fields[4], fields[5], fields[6], fields[7])

def dot_stuff(data):
    """Escape an article for NNTP: CRLF line endings, dot-stuffing, terminator."""
    data = bytes(data).replace(b"\r\n", b"\n").rstrip(b"\n").replace(b"\n", b"\r\n")
    stuffed = b"\r\n".join(
        (b"." + line) if line.startswith(b".") else line
        for line in data.split(b"\r\n")
    )
    return stuffed + b"\r\n.\r\n"


def _recv_exact(sock, count):
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise NNTPError("The proxy closed the connection unexpectedly.")
        data += chunk
    return data


def _proxy_tunnel(sock, proxy, host, port):
    """Open a CONNECT tunnel through an HTTP or SOCKS5 proxy."""
    kind = (proxy.get("type") or "").lower()
    username = proxy.get("username") or ""
    password = proxy.get("password") or ""
    if kind == "http":
        lines = [f"CONNECT {host}:{port} HTTP/1.1", f"Host: {host}:{port}"]
        if username:
            token = base64.b64encode(f"{username}:{password}".encode()).decode()
            lines.append(f"Proxy-Authorization: Basic {token}")
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        # Read exactly to the end of the headers: the NNTP greeting may arrive
        # in the same packet and must not be swallowed.
        response = b""
        while not response.endswith(b"\r\n\r\n"):
            chunk = sock.recv(1)
            if not chunk:
                break
            response += chunk
        status = response.split(b"\r\n", 1)[0].decode("utf-8", "replace")
        fields = status.split()
        if len(fields) < 2 or fields[1] != "200":
            raise NNTPError(f"The HTTP proxy refused the connection ({status}).")
        return
    if kind != "socks5":
        raise NNTPError("Unknown proxy type.")

    if username:
        sock.sendall(b"\x05\x02\x00\x02")
    else:
        sock.sendall(b"\x05\x01\x00")
    _version, method = _recv_exact(sock, 2)
    if method == 0x02:
        user = username.encode()
        secret = password.encode()
        sock.sendall(b"\x01" + bytes([len(user)]) + user + bytes([len(secret)]) + secret)
        _version, status = _recv_exact(sock, 2)
        if status != 0:
            raise NNTPError("The SOCKS5 proxy rejected the username or password.")
    elif method != 0x00:
        raise NNTPError("The SOCKS5 proxy does not accept the offered authentication.")

    try:
        address = b"\x01" + socket.inet_pton(socket.AF_INET, host)
    except OSError:
        try:
            address = b"\x04" + socket.inet_pton(socket.AF_INET6, host)
        except OSError:
            encoded = host.encode()
            address = b"\x03" + bytes([len(encoded)]) + encoded
    sock.sendall(b"\x05\x01\x00" + address + int(port).to_bytes(2, "big"))
    _version, status, _reserved, address_type = _recv_exact(sock, 4)
    if status != 0:
        raise NNTPError(f"The SOCKS5 proxy could not reach {host}:{port} (code {status}).")
    if address_type == 1:
        _recv_exact(sock, 4 + 2)
    elif address_type == 4:
        _recv_exact(sock, 16 + 2)
    elif address_type == 3:
        length = _recv_exact(sock, 1)[0]
        _recv_exact(sock, length + 2)


class NNTPClient:
    def __init__(self, host, port, use_ssl, timeout=30, on_bytes=None, proxy=None):
        self.host = host
        self.port = port
        self.use_ssl = use_ssl
        self.timeout = timeout
        self.on_bytes = on_bytes
        self.proxy = proxy or {}
        self.sock = None
        self.rfile = None
        self.greeting = ""

    # -- connection --------------------------------------------------------
    def connect(self):
        host, port = self.host, self.port
        proxy = self.proxy or {}
        proxy_kind = (proxy.get("type") or "").lower()
        if proxy_kind:
            connect_host = proxy.get("host") or host
            connect_port = int(proxy.get("port") or 0)
            target = f"the proxy {connect_host}:{connect_port}"
        else:
            connect_host, connect_port = host, port
            target = f"{host}:{port}"
        try:
            raw = socket.create_connection((connect_host, connect_port), timeout=self.timeout)
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except socket.gaierror:
            raise NNTPError(
                f"Could not find a server called '{connect_host}'. "
                "Check the spelling of the server address and your internet connection."
            ) from None
        except ConnectionRefusedError:
            raise NNTPError(
                f"{target} refused the connection. Check the port number "
                "(usually 563 or 443 for SSL, 119 for unencrypted)."
            ) from None
        except TimeoutError:
            raise NNTPError(
                f"Timed out connecting to {target}. A firewall may be blocking "
                "that port. Try another port from your provider (e.g. 443 or 5563 for SSL)."
            ) from None
        except OSError as e:
            raise NNTPError(f"Could not connect to {target}: {e.strerror or e}") from None

        if proxy_kind:
            try:
                _proxy_tunnel(raw, proxy, host, port)
            except NNTPError:
                raw.close()
                raise
            except OSError as exc:
                raw.close()
                raise NNTPError(f"The proxy connection failed: {exc}") from None

        if self.use_ssl:
            ctx = _ssl_context()
            try:
                self.sock = ctx.wrap_socket(raw, server_hostname=host)
            except ssl.SSLCertVerificationError as e:
                raw.close()
                raise NNTPError(
                    f"The server's SSL certificate could not be verified ({e.verify_message}). "
                    "Check that the server address matches your provider's and that your "
                    "system clock is correct."
                ) from None
            except (ssl.SSLError, OSError) as e:
                raw.close()
                if isinstance(e, TimeoutError):
                    raise NNTPError(
                        "Timed out during the SSL handshake. Check the port and whether "
                        "the server needs SSL."
                    ) from None
                raise NNTPError(
                    "SSL handshake failed. This usually means the port does not use SSL. "
                    "Use port 563 with 'Use SSL' checked, or port 119 with it unchecked."
                ) from None
        else:
            self.sock = raw

        self.sock.settimeout(self.timeout)
        self.rfile = self.sock.makefile("rb")
        try:
            code, text = self._response()
        except TimeoutError:
            self.quit()
            raise NNTPError(
                "Connected, but the server never sent a greeting. If you are using "
                "port 563, make sure 'Use SSL' is checked."
            ) from None
        if code not in (200, 201):
            self.quit()
            if is_too_many_connections_text(text):
                raise TooManyConnections(f"The server refused the connection: {text}")
            raise NNTPError(f"The server did not accept the connection: {text}")
        self.greeting = text

    def login(self, username, password):
        if not username:
            return
        code, text = self.command(f"AUTHINFO USER {username}")
        if code == 381:
            code, text = self.command(f"AUTHINFO PASS {password}")
        if code != 281:
            raise AuthenticationError(
                f"Login failed ({text}). Check your Usenet username and password - "
                "these can differ from your provider's website login."
            )

    def quit(self):
        try:
            self.sock.sendall(b"QUIT\r\n")
        except Exception:
            pass
        try:
            self.rfile.close()
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass

    # -- protocol helpers --------------------------------------------------
    def command(self, cmd):
        # Group names and message-IDs come from the server, but never let a
        # stray CR/LF (or NUL) inject a second command.
        if any(char in cmd for char in ("\r", "\n", "\0")):
            raise NNTPError("Refusing to send an invalid NNTP command.")
        self.sock.sendall(cmd.encode("utf-8") + b"\r\n")
        return self._response()

    def _response(self):
        line = self.rfile.readline(65536)
        if not line:
            raise NNTPError("The server closed the connection unexpectedly.")
        if not line.endswith(b"\n"):
            raise NNTPError("The server sent an incomplete response.")
        text = line.decode("utf-8", "replace").rstrip("\r\n")
        try:
            code = int(text[:3])
        except ValueError:
            raise NNTPError(f"Unexpected reply from server: {text[:100]}") from None
        return code, text

    def _lines(self):
        """Yield the lines of a multi-line response until the lone '.'."""
        for line in self._raw_lines():
            yield line.decode("utf-8", "replace")

    def _raw_lines(self):
        """Yield raw byte lines of a multi-line response until the lone '.'.

        Reads in bulk and splits afterwards: a line-at-a-time loop costs a full
        core per gigabit before any decoding starts.
        """
        pending = b""
        while True:
            data = self.rfile.read1(65536)
            if not data:
                raise NNTPError("The connection dropped while waiting for the server's response.")
            pending += data
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                line = line.rstrip(b"\r")
                if line == b".":
                    return
                if line.startswith(b".."):
                    line = line[1:]
                bandwidth.limiter.consume(len(line))
                bandwidth.meter.add(len(line))
                if self.on_bytes is not None:
                    self.on_bytes(len(line))
                yield line

    # -- group list --------------------------------------------------------
    def list_active(self):
        """Yield (name, article_count, flag, high, low) for every group on the server."""
        code, text = self.command("LIST ACTIVE")
        if code != 215:
            code, text = self.command("LIST")
            if code != 215:
                raise NNTPError(f"The server refused the group list request: {text}")
        for line in self._lines():
            parts = line.split()
            if len(parts) < 4:
                continue
            name, high, low, flag = parts[:4]
            try:
                high, low = int(high), int(low)
                count = max(0, high - low + 1)
            except ValueError:
                high = low = 0
                count = 0
            yield name, count, flag, high, low

    def list_descriptions(self):
        """Return {group: description}. Not all servers support this."""
        code, _ = self.command("LIST NEWSGROUPS")
        if code != 215:
            return {}
        result = {}
        for line in self._lines():
            if "\t" in line:
                name, desc = line.split("\t", 1)
            else:
                bits = line.split(None, 1)
                name, desc = bits[0], (bits[1] if len(bits) > 1 else "")
            result[name] = desc.strip()
        return result

    # -- headers -----------------------------------------------------------
    HDR_FIELDS = ("Subject", "From", "Date", "Message-ID", "References", "Bytes", "Lines")

    def group(self, name):
        """Select a group; returns (article_count, low, high)."""
        code, text = self.command(f"GROUP {name}")
        if code == 411:
            raise NNTPError(f"The server no longer carries the group '{name}'.")
        if code != 211:
            raise NNTPError(f"Could not open the group '{name}': {text}")
        parts = text.split()
        try:
            return int(parts[1]), int(parts[2]), int(parts[3])
        except (IndexError, ValueError):
            raise NNTPError(f"Unexpected reply when opening the group: {text}") from None

    def fetch_overview(self, start, end, mode=None):
        """Fetch header overviews for an article range.

        Tries OVER, then XOVER, then HDR. ``mode`` caches the command that
        worked so later chunks do not probe again. Returns (mode, rows).
        """
        if mode != "hdr":
            commands = [("over", "OVER"), ("xover", "XOVER")]
            if mode in ("over", "xover"):
                commands.sort(key=lambda pair: pair[0] != mode)
            for name, command in commands:
                code, text = self.command(f"{command} {start}-{end}")
                if code == 224:
                    return name, self._read_overview()
                if code == 420:  # no articles in that range
                    return name, []
                # Some servers answer 400 ("unrecognized command") for OVER
                # instead of the RFC's 500; keep trying the other commands.
                if code not in (400, 500, 501, 502):
                    raise NNTPError(f"The server refused the header request: {text}")
        return "hdr", self._fetch_hdr_range(start, end)

    def _read_overview(self):
        rows = []
        for line in self._lines():
            parsed = parse_overview_line(line)
            if parsed:
                rows.append(parsed)
        return rows

    def _fetch_hdr_range(self, start, end):
        collected = {}
        for field in self.HDR_FIELDS:
            field_name = { "Bytes": ":bytes", "Lines": ":lines" }.get(field, field)
            code, _ = self.command(f"HDR {field_name} {start}-{end}")
            if code != 225:
                raise NNTPError(
                    "This server does not support header retrieval (OVER, XOVER or HDR). "
                    "Try another port or ask your provider."
                )
            for line in self._lines():
                number, _, value = line.partition(" ")
                try:
                    number = int(number)
                except ValueError:
                    continue
                collected.setdefault(number, {})[field.lower()] = value
        rows = []
        for number in sorted(collected):
            values = collected[number]
            rows.append(header_record(
                number,
                values.get("subject", ""),
                values.get("from", ""),
                values.get("date", ""),
                values.get("message-id", ""),
                values.get("references", ""),
                values.get("bytes", ""),
                values.get("lines", ""),
            ))
        return rows

    def post(self, article):
        """Post one complete article (headers + body bytes)."""
        code, text = self.command("POST")
        if code != 340:
            raise NNTPError(f"The server refused the post: {text}")
        self.sock.sendall(dot_stuff(article))
        code, text = self._response()
        if code != 240:
            raise NNTPError(f"The post was rejected: {text}")
        return text

    # -- full articles -----------------------------------------------------
    def stat(self, message_id):
        """True when the server still has the article, False when it is gone."""
        code, text = self.command(f"STAT {normalize_message_id(message_id)}")
        if code == 223:
            return True
        if code == 430:
            return False
        raise NNTPError(f"The server refused the article check: {text}")

    def article_raw(self, message_id):
        """Fetch one article as (headers, raw body bytes).

        The body keeps its wire line endings so binary/yEnc payloads decode
        exactly; text callers can normalise afterwards.
        """
        code, text = self.command(f"ARTICLE {normalize_message_id(message_id)}")
        if code == 430:
            raise ArticleNotFound("The article is no longer available on the server.")
        if code != 220:
            raise NNTPError(f"The server refused the article request: {text}")
        raw = list(self._raw_lines())
        split = raw.index(b"") if b"" in raw else len(raw)
        headers = message_from_bytes(b"\r\n".join(raw[:split]) + b"\r\n\r\n")
        body = b"\r\n".join(raw[split + 1:])
        return headers, body

    def article(self, message_id):
        """Fetch one article. Returns (headers, decoded body text).

        This is for text previews: lines are normalised to LF.
        """
        headers, body = self.article_raw(message_id)

        encoding = (headers.get("Content-Transfer-Encoding") or "").strip().lower()
        if encoding == "quoted-printable":
            body = quopri.decodestring(body)
        elif encoding == "base64":
            try:
                body = base64.b64decode(body, validate=False)
            except (ValueError, binascii.Error):
                pass

        charset = headers.get_content_charset() or "utf-8"
        try:
            text = body.decode(charset, "replace")
        except LookupError:
            text = body.decode("utf-8", "replace")
        return headers, text.replace("\r\n", "\n")
