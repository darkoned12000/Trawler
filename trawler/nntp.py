"""Minimal NNTP client (nntplib was removed in Python 3.13)."""
import base64
import binascii
import quopri
import socket
import ssl
import zlib
from email import message_from_bytes

from . import bandwidth
from .records import HeaderRecord
from .utils import normalize_message_id, parse_header_date

# STAT commands in flight per batch: enough to hide the round trip without
# filling the socket buffers of a huge article set.
STAT_WINDOW = 500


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

def header_record(article, subject, author, date, message_id, references, size, lines) -> HeaderRecord:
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
            if len(response) > 65536:
                raise NNTPError("The HTTP proxy sent an oversized response.")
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
        if len(user) > 255 or len(secret) > 255:
            raise NNTPError("The SOCKS5 proxy username or password is too long (255 bytes).")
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
            if len(encoded) > 255:
                raise NNTPError("The server address is too long for the SOCKS5 proxy.")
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
    else:
        raise NNTPError(f"The SOCKS5 proxy returned an unknown address type ({address_type}).")


class NNTPClient:
    def __init__(self, host, port, use_ssl, timeout=30, on_bytes=None, proxy=None):
        self.stop_check = None  # optional callable: abort a long response early
        self.host = host
        self.port = port
        self.use_ssl = use_ssl
        self.timeout = timeout
        self.on_bytes = on_bytes
        self.proxy = proxy or {}
        self.sock = None
        self.rfile = None
        self.greeting = ""
        self._pending = b""
        self._decompressor = None
        self._compression_wbits = 0
        self._compression_actual_wbits = 0
        self._compression_head = b""
        self._multiline_gzip = False
        self._gzip_response = False
        self.compression = ""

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
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass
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
            if is_too_many_connections_text(text):
                raise TooManyConnections(
                    f"The server refused the connection: {text}"
                )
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

    def capabilities(self):
        """The first words of the server's advertised capabilities.

        Returns an empty set when the server does not implement CAPABILITIES.
        """
        try:
            code, _text = self.command("CAPABILITIES")
            if code != 101:
                return set()
            return {
                line.strip().split()[0].upper()
                for line in self._lines()
                if line.strip()
            }
        except NNTPError:
            return set()

    def posting_status(self):
        """(allowed, message) from MODE READER; allowed is None when unknown.

        A server that prohibits posting answers 201: some providers require
        the user to request posting access (usually by email or on the
        provider's account page) before it answers 200.
        """
        code, text = self.command("MODE READER")
        if code == 200:
            return True, text
        if code == 201:
            return False, text
        return None, text

    def enable_compression(self):
        """Turn on RFC 8054 DEFLATE or XFEATURE GZIP for this session."""
        if self._compression_wbits or self._multiline_gzip:
            return True
        advertised = self.capabilities()
        # Only skip a command when the server named the other one; a server
        # that advertises neither still gets both attempts.
        knows = bool(advertised & {"COMPRESS", "XFEATURE"})
        code = 0
        if not knows or "COMPRESS" in advertised:
            try:
                code, _text = self.command("COMPRESS DEFLATE")
            except NNTPError:
                code = 0
        if code == 206:
            self._activate_compression(zlib.MAX_WBITS)
            self.compression = "deflate"
            return True
        if not knows or "XFEATURE" in advertised:
            try:
                code, _text = self.command("XFEATURE COMPRESS GZIP")
            except NNTPError:
                code = 0
        if code == 290:
            # Legacy GZIP mode compresses only the data blocks of multi-line
            # responses; status lines stay plain text (see _gzip_lines).
            self._multiline_gzip = True
            self.compression = "gzip"
            return True
        return False

    def _activate_compression(self, wbits):
        self._compression_wbits = wbits
        # The advertised format is only a hint: servers have been seen sending
        # zlib-wrapped or raw data for GZIP, and vice versa. The first bytes
        # decide; see _decompress_chunk. Bytes read past the enabling reply are
        # already compressed.
        if self._pending:
            buffered, self._pending = self._pending, b""
            self._pending = self._decompress_chunk(buffered)

    @staticmethod
    def _compression_candidates(head):
        """wbits values to try, most likely first, from the first bytes."""
        if head[:2] == b"\x1f\x8b":  # gzip (RFC 1952) magic
            return (16 + zlib.MAX_WBITS, zlib.MAX_WBITS, -zlib.MAX_WBITS)
        # The full zlib (RFC 1950) header check: CM=8, CINFO<=7, no preset
        # dictionary and a CMF/FLG checksum of 31.
        if (
            (head[0] & 0x0F) == 8
            and (head[0] >> 4) <= 7
            and not (head[1] & 0x20)
            and ((head[0] << 8) + head[1]) % 31 == 0
        ):
            return (zlib.MAX_WBITS, -zlib.MAX_WBITS, 16 + zlib.MAX_WBITS)
        return (-zlib.MAX_WBITS, zlib.MAX_WBITS, 16 + zlib.MAX_WBITS)

    def _decompress_chunk(self, data):
        if self._decompressor is None:
            self._compression_head += data
            if len(self._compression_head) < 8:
                return b""  # wait until the formats can be told apart
            head, self._compression_head = self._compression_head, b""
            first_line = head.split(b"\n", 1)[0]
            if (
                head[:3].isdigit() and head[3:4] == b" " and first_line.isascii()
            ):
                # A plain NNTP status line ("211 ..."): the server accepted
                # COMPRESS but keeps sending uncompressed data.
                self._compression_wbits = 0
                return head
            for wbits in self._compression_candidates(head):
                try:
                    decompressor = zlib.decompressobj(wbits)
                    output = decompressor.decompress(head)
                except zlib.error:
                    continue
                self._decompressor = decompressor
                self._compression_actual_wbits = wbits
                return output
            # No wrapper matched either: assume it was never compressed.
            self._compression_wbits = 0
            return head
        output = bytearray()
        while data:
            try:
                output += self._decompressor.decompress(data)
            except zlib.error as exc:
                raise NNTPError(
                    f"Could not decode the server's compressed stream: {exc}"
                ) from None
            if not self._decompressor.eof:
                break
            # Some servers start a fresh compressed stream per response.
            data = self._decompressor.unused_data
            self._decompressor = zlib.decompressobj(self._compression_actual_wbits)
        return bytes(output)

    @property
    def compression_label(self):
        """Human-readable compression state for logs and error messages."""
        if self._multiline_gzip:
            return "gzip (multi-line responses)"
        if not self._compression_wbits:
            return "off"
        advertised = self.compression or "deflate"
        if self._decompressor is None:
            probe = self._compression_head[:8].hex() or "no data yet"
            return f"{advertised} (detecting, first bytes: {probe})"
        wbits = self._compression_actual_wbits
        if wbits > zlib.MAX_WBITS:
            actual = "gzip stream"
        elif wbits == zlib.MAX_WBITS:
            actual = "zlib-wrapped"
        else:
            actual = "raw deflate"
        return f"{advertised} ({actual})"

    def _read_more_raw(self):
        """More bytes from the server, exactly as sent."""
        size = 65536
        rate = bandwidth.limiter.rate
        if rate:
            # Small reads when throttled: with a shared token bucket, big
            # chunks make one connection sleep past the server's idle timeout.
            size = min(size, max(4096, rate // 4))
        data = self.rfile.read1(size)
        if data:
            # Account for actual wire bytes (compressed when compression is
            # on), once per socket chunk instead of once per decoded line.
            bandwidth.limiter.consume(len(data))
            bandwidth.meter.add(len(data))
            if self.on_bytes is not None:
                self.on_bytes(len(data))
        return data

    def _read_more(self):
        """More bytes from the server, decompressed when compression is on."""
        while True:
            data = self._read_more_raw()
            if not data:
                return b""
            if self._compression_wbits:
                data = self._decompress_chunk(data)
                if not data:
                    continue
            return data

    def _read_line(self, limit=65536):
        while True:
            index = self._pending.find(b"\n")
            if index >= 0:
                if index >= limit:
                    raise NNTPError("The server sent an oversized response line.")
                line, self._pending = self._pending[:index + 1], self._pending[index + 1:]
                return line
            data = self._read_more()
            if not data:
                return b""
            self._pending += data
            if len(self._pending) > limit:
                raise NNTPError("The server sent an oversized response line.")

    def _response(self):
        line = self._read_line()
        if not line:
            raise NNTPError("The server closed the connection unexpectedly.")
        text = line.decode("utf-8", "replace").rstrip("\r\n")
        try:
            code = int(text[:3])
        except ValueError:
            raise NNTPError(f"Unexpected reply from server: {text[:100]}") from None
        # XFEATURE servers mark compressed data blocks in the status line.
        self._gzip_response = self._multiline_gzip and "compress=gzip" in text.lower()
        return code, text

    def _lines(self):
        """Yield the lines of a multi-line response until the lone '.'."""
        for line in self._raw_lines():
            yield line.decode("utf-8", "replace")

    @staticmethod
    def _looks_compressed(head):
        """Whether buffered bytes start a gzip or zlib stream."""
        if head[:2] == b"\x1f\x8b":
            return True
        return (
            len(head) >= 2
            and (head[0] & 0x0F) == 8
            and (head[0] >> 4) <= 7
            and not (head[1] & 0x20)
            and ((head[0] << 8) + head[1]) % 31 == 0
        )

    def _raw_lines(self):
        """Yield raw byte lines of a multi-line response until the lone '.'.

        Reads in bulk and splits afterwards: a line-at-a-time loop costs a full
        core per gigabit before any decoding starts. Leftover bytes stay in
        self._pending for the next response.
        """
        if self._multiline_gzip and (
            self._gzip_response or self._looks_compressed(self._pending)
        ):
            yield from self._gzip_lines()
        else:
            yield from self._plain_lines()

    def _plain_lines(self):
        while True:
            if self.stop_check is not None and self.stop_check():
                raise NNTPError("Cancelled.")
            # Walk the buffer with an offset and copy the remainder once, so a
            # multi-megabyte block is not recopied for every single line.
            pending = self._pending
            offset = 0
            while True:
                index = pending.find(b"\n", offset)
                if index < 0:
                    break
                line = pending[offset:index].rstrip(b"\r")
                offset = index + 1
                if line == b".":
                    self._pending = pending[offset:]
                    return
                if line.startswith(b".."):
                    line = line[1:]
                yield line
            if offset:
                self._pending = pending[offset:]
            data = self._read_more()
            if not data:
                raise NNTPError("The connection dropped while waiting for the server's response.")
            self._pending += data
            if len(self._pending) > 8 * 1024 * 1024:
                raise NNTPError("The server sent an oversized line.")

    def _gzip_lines(self):
        """Yield the lines of a compressed multi-line response data block.

        XFEATURE COMPRESS GZIP compresses only the data block of a multi-line
        response: the status line and (without TERMINATOR) the final '.' are
        plain text, and every response carries its own complete stream.
        """
        raw = self._pending
        self._pending = b""
        text = b""
        inflate = None
        while True:
            if self.stop_check is not None and self.stop_check():
                raise NNTPError("Cancelled.")
            if inflate is None:
                if b"\n" in raw:
                    line, _, rest = raw.partition(b"\n")
                    if line.rstrip(b"\r") == b".":
                        # An empty response: no compressed block at all.
                        self._pending = rest
                        return
                if len(raw) < 8:
                    more = self._read_more_raw()
                    if not more:
                        return
                    raw += more
                    continue
                for wbits in self._compression_candidates(raw) + (15 + zlib.MAX_WBITS,):
                    try:
                        probe = zlib.decompressobj(wbits)
                        output = probe.decompress(raw)
                    except zlib.error:
                        continue
                    inflate, text = probe, output
                    raw = inflate.unused_data
                    break
                else:
                    # Not compressed after all: read it as plain text.
                    self._pending = raw
                    yield from self._plain_lines()
                    return
            while b"\n" in text:
                line, _, text = text.partition(b"\n")
                line = line.rstrip(b"\r")
                if line == b".":
                    self._drain_gzip(inflate, raw)
                    return
                if line.startswith(b".."):
                    line = line[1:]
                yield line
            if inflate.eof:
                # The plain terminator follows the compressed block.
                while b"\n" not in raw:
                    more = self._read_more_raw()
                    if not more:
                        self._pending = raw
                        return
                    raw += more
                line, _, raw = raw.partition(b"\n")
                if line.rstrip(b"\r") == b".":
                    self._pending = raw
                    return
                # Not a terminator: keep it for the next reply and stop here.
                self._pending = line + b"\n" + raw
                return
            if not raw:
                raw = self._read_more_raw()
                if not raw:
                    return
            try:
                text += inflate.decompress(raw)
            except zlib.error as exc:
                raise NNTPError(
                    f"Could not decode the compressed headers: {exc}"
                ) from None
            raw = inflate.unused_data

    def _drain_gzip(self, inflate, raw):
        """Finish a compressed block so the next response starts clean."""
        while not inflate.eof:
            if not raw:
                raw = self._read_more_raw()
                if not raw:
                    break
            try:
                inflate.decompress(raw)
            except zlib.error:
                break
            raw = inflate.unused_data
        self._pending = raw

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

    def fetch_overview_many(self, spans, mode=None):
        """Fetch several overview ranges, pipelining the commands when possible.

        ``mode`` is the command discovered by a previous call. Returns
        (mode, [rows per span]). HDR mode (and an unknown first command) is
        handled sequentially.
        """
        spans = list(spans)
        if not spans:
            return mode, []
        results = []
        if mode is None:
            mode, rows = self.fetch_overview(*spans[0], None)
            results.append(rows)
            spans = spans[1:]
        if mode == "hdr":
            for start, end in spans:
                mode, rows = self.fetch_overview(start, end, mode)
                results.append(rows)
            return mode, results
        command = "OVER" if mode == "over" else "XOVER"
        # Send every request first, then read the replies in order.
        self.sock.sendall(
            "".join(f"{command} {start}-{end}\r\n" for start, end in spans).encode()
        )
        for _start, _end in spans:
            code, text = self._response()
            if code == 224:
                results.append(self._read_overview())
            elif code == 420:  # no articles in that range
                results.append([])
            else:
                raise NNTPError(f"The server refused the header request: {text}")
        return mode, results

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

    def stat_many(self, message_ids):
        """STAT several articles, sending all requests before reading replies.

        Yields (message_id, found) in order. Pipelining avoids one network
        round-trip per part during availability checks.
        """
        ids = [normalize_message_id(message_id) for message_id in message_ids]
        for start in range(0, len(ids), STAT_WINDOW):
            chunk = ids[start:start + STAT_WINDOW]
            for message_id in chunk:
                command = f"STAT {message_id}"
                if any(char in command for char in ("\r", "\n", "\0")):
                    raise NNTPError("Refusing to send an invalid NNTP command.")
                self.sock.sendall(command.encode("utf-8") + b"\r\n")
            for message_id in chunk:
                code, text = self._response()
                if code == 223:
                    yield message_id, True
                elif code == 430:
                    yield message_id, False
                else:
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
        header_lines = []
        body = bytearray()
        in_body = False
        for line in self._raw_lines():
            if not in_body:
                if line == b"":
                    in_body = True
                    continue
                header_lines.append(line)
            else:
                if body:
                    body += b"\r\n"
                body += line
        headers = message_from_bytes(b"\r\n".join(header_lines) + b"\r\n\r\n")
        return headers, bytes(body)

    def body_raw(self, message_id):
        """Fetch only an article body (BODY); keeps wire line endings."""
        code, text = self.command(f"BODY {normalize_message_id(message_id)}")
        if code == 430:
            raise ArticleNotFound("The article is no longer available on the server.")
        if code != 222:
            raise NNTPError(f"The server refused the article request: {text}")
        body = bytearray()
        for line in self._raw_lines():
            if body:
                body += b"\r\n"
            body += line
        return bytes(body)

    def body_many(self, message_ids):
        """Pipelined BODY for several message-IDs: yields (id, body or None).

        Every command is sent before any reply is read, which hides the round
        trip on high-latency links. None marks an article the server no longer
        has; a refused request raises NNTPError.
        """
        originals = list(message_ids)
        ids = [normalize_message_id(message_id) for message_id in originals]
        if not ids:
            return
        self.sock.sendall(b"".join(f"BODY {message_id}\r\n".encode() for message_id in ids))
        for original, message_id in zip(originals, ids):
            code, text = self._response()
            if code == 430:
                yield original, None
                continue
            if code != 222:
                raise NNTPError(f"The server refused the article request: {text}")
            body = bytearray()
            for line in self._raw_lines():
                if body:
                    body += b"\r\n"
                body += line
            yield original, bytes(body)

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
