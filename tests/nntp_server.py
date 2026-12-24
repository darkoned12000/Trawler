"""A tiny in-process NNTP server for the tests.

Only binds to 127.0.0.1; no real provider or internet access is needed.
"""
import socket
import threading
import time
import zlib


def yenc_encode(data, name="file.bin", size=None, part=0, total=0, begin=0, end=0,
                line_length=128, whole_crc=None):
    """Encode bytes as a yEnc article body (used by the codec/download tests)."""
    total_size = len(data) if size is None else size
    out = bytearray()
    if part:
        out += (
            f"=ybegin part={part} total={total} line={line_length} "
            f"size={total_size} name={name}\r\n"
        ).encode()
        out += f"=ypart begin={begin} end={end}\r\n".encode()
    else:
        out += f"=ybegin line={line_length} size={total_size} name={name}\r\n".encode()
    column = 0
    for byte in data:
        value = (byte + 42) & 0xFF
        if value in (0x00, 0x0A, 0x0D, 0x3D):
            out += b"=" + bytes([(value + 64) & 0xFF])
            column += 2
        else:
            out.append(value)
            column += 1
        if column >= line_length:
            out += b"\r\n"
            column = 0
    if column:
        out += b"\r\n"
    part_crc = zlib.crc32(data) & 0xFFFFFFFF
    if part:
        end_line = f"=yend size={len(data)} part={part} pcrc32={part_crc:08x}"
        if whole_crc is not None:
            end_line += f" crc32={whole_crc:08x}"
    else:
        end_line = f"=yend size={len(data)} crc32={part_crc:08x}"
    out += (end_line + "\r\n").encode()
    return bytes(out)


def uu_encode(data, name="file.bin"):
    """Encode bytes as a uuencoded article body (used by the codec tests)."""
    lines = [f"begin 644 {name}"]
    for offset in range(0, len(data), 45):
        chunk = data[offset:offset + 45]
        line = [chr(len(chunk) + 32)]
        for position in range(0, len(chunk), 3):
            group = chunk[position:position + 3].ljust(3, b"\0")
            values = (group[0] << 16) | (group[1] << 8) | group[2]
            line.extend(chr(32 + ((values >> shift) & 0x3F)) for shift in (18, 12, 6, 0))
        lines.append("".join(line))
    lines.extend(["`", "end"])
    return ("\n".join(lines) + "\n").encode()


def yenc_multipart(data, chunk=300, name="movie.bin"):
    """Return (articles, parts) for a multipart yEnc upload (download tests)."""
    articles = {}
    parts = []
    total_parts = (len(data) + chunk - 1) // chunk
    whole_crc = zlib.crc32(data) & 0xFFFFFFFF
    for number in range(1, total_parts + 1):
        begin = (number - 1) * chunk
        end = min(len(data), begin + chunk)
        piece = data[begin:end]
        message_id = f"<part{number}@test>"
        articles[number] = {
            "subject": f'"{name}" yEnc ({number}/{total_parts})',
            "from": "poster@example.com",
            "date": "Mon, 07 Dec 2026 10:00:00 +0000",
            "message-id": message_id,
            "references": "",
            "bytes": len(piece),
            "lines": 1,
            "body_bytes": yenc_encode(
                piece, name=name, size=len(data), part=number, total=total_parts,
                begin=begin + 1, end=end,
                whole_crc=whole_crc if number == total_parts else None,
            ),
        }
        parts.append({
            "message_id": message_id, "article": number,
            "number": number, "bytes": len(piece),
        })
    return articles, parts


def sample_articles(count=5):
    return {
        number: {
            "subject": f"Post number {number}",
            "from": f"poster{number}@example.com",
            "date": "Mon, 07 Dec 2026 10:00:00 +0000",
            "message-id": f"<msg{number}@example.com>",
            "references": "",
            "bytes": 1000 * number,
            "lines": 10 * number,
            "body": f"Body of post {number}.",
            "charset": "utf-8",
            "encoding": "8bit",
        }
        for number in range(1, count + 1)
    }


def over_line(number, article):
    return "\t".join(str(value) for value in (
        number, article["subject"], article["from"], article["date"],
        article["message-id"], article["references"], article["bytes"], article["lines"],
    ))


def parse_range(arg):
    start, _, end = arg.partition("-")
    return int(start), int(end or start)


def handler_for(articles, group="alt.test", support=("OVER",), low=1, high=None, delay=0.0):
    """Build a command handler for FakeNNTPServer.

    ``support`` decides which of OVER/XOVER/HDR the server understands, so
    tests can exercise the fallback chain.
    """
    high = max(articles) if high is None else high

    def handler(command, arg):
        if command == "POST":
            return "340 send article to be posted", None
        if command == "MODE":
            return "200 Posting allowed", None
        if command == "GROUP":
            if group is None:
                return "411 no such group", None
            return f"211 {len(articles)} {low} {high} {group}", None
        if command in ("OVER", "XOVER"):
            if command not in support:
                return "500 command not recognised", None
            if delay:
                time.sleep(delay)
            start, end = parse_range(arg)
            lines = [over_line(n, articles[n]) for n in sorted(articles) if start <= n <= end]
            return "224 overview follows", lines
        if command == "HDR":
            if "HDR" not in support:
                return "500 command not recognised", None
            field, _, rng = arg.partition(" ")
            start, end = parse_range(rng)
            key = field.lower().lstrip(":")
            lines = [f"{n} {articles[n].get(key, '')}" for n in sorted(articles) if start <= n <= end]
            return "225 headers follow", lines
        if command == "STAT":
            wanted = arg.strip()
            for article in articles.values():
                known = article["message-id"].strip()
                if wanted == known or wanted.strip("<>") == known.strip("<>"):
                    return f"223 0 {known}", None
            return "430 no such article", None
        if command in ("ARTICLE", "BODY"):
            if delay:
                time.sleep(delay)
            number = None
            wanted = arg.strip()
            for n, article in articles.items():
                known = article["message-id"].strip()
                if wanted == known or wanted.strip("<>") == known.strip("<>"):
                    number = n
                    break
            if number is None:
                return "430 no such article", None
            article = articles[number]
            header_lines = [
                f"Subject: {article['subject']}",
                f"From: {article['from']}",
                f"Date: {article['date']}",
                f"Message-ID: {article['message-id']}",
                f"Newsgroups: {group or 'alt.test'}",
                f"Content-Type: text/plain; charset={article.get('charset', 'utf-8')}",
                f"Content-Transfer-Encoding: {article.get('encoding', '8bit')}",
                "",
            ]
            if "body_bytes" in article:
                body_lines = article["body_bytes"].split(b"\n")
            else:
                body_lines = article.get("body", f"Body of post {number}.").split("\n")
            if command == "BODY":
                return "222 body follows", body_lines
            return "220 article follows", header_lines + body_lines
        return "500 command not recognised", None

    return handler


class FakeNNTPServer(threading.Thread):
    def __init__(self, handler, greetings=None, host="127.0.0.1", compress=None):
        super().__init__(daemon=True)
        self.handler = handler
        self.compress = compress  # None, "deflate"/"-zlib"/"-plain", "gzip"/"-zlib"/"-raw"
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        self._socket = socket.socket(family, socket.SOCK_STREAM)
        self._socket.bind((host, 0))
        self._socket.listen()
        self._socket.settimeout(0.2)
        self.port = self._socket.getsockname()[1]
        self._running = True
        self._greetings = list(greetings or [])
        self.posted = []
        self._lock = threading.Lock()
        self.commands = []

    def _next_greeting(self):
        with self._lock:
            if self._greetings:
                return self._greetings.pop(0)
        return b"200 fake server ready"

    def run(self):
        while self._running:
            try:
                connection, _ = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection):
        stream = connection.makefile("rwb")
        compressor = None   # RFC 8054 COMPRESS: the whole stream
        data_wbits = None   # XFEATURE GZIP: multi-line data blocks only

        def send(payload):
            if self.compress == "deflate-reset" and compressor is not None:
                # One complete zlib stream per response (some servers do this).
                payload = zlib.compress(payload)
            elif compressor is not None:
                payload = compressor.compress(payload) + compressor.flush(zlib.Z_SYNC_FLUSH)
            stream.write(payload)

        def send_block(payload):
            """A multi-line data block, compressed in XFEATURE GZIP mode."""
            if data_wbits is not None:
                block = zlib.compressobj(wbits=data_wbits)
                payload = block.compress(payload) + block.flush(zlib.Z_FINISH)
                stream.write(payload)
            else:
                send(payload)

        try:
            stream.write(self._next_greeting() + b"\r\n")
            stream.flush()
            while True:
                line = stream.readline()
                if not line:
                    break
                command = line.decode().strip()
                with self._lock:
                    self.commands.append(command)
                upper = command.upper()
                if upper == "QUIT":
                    send(b"205 goodbye\r\n")
                    stream.flush()
                    break
                if upper == "COMPRESS DEFLATE" and self.compress in (
                    "deflate", "deflate-zlib", "deflate-plain", "deflate-reset"
                ):
                    stream.write(b"206 compression active\r\n")
                    stream.flush()
                    if self.compress == "deflate-plain":
                        continue  # lie: keep sending plain text
                    # RFC 8054 uses raw RFC 1951 DEFLATE; "deflate-zlib" models
                    # the servers that wrap it in a zlib header instead.
                    compressor = zlib.compressobj(
                        wbits=-zlib.MAX_WBITS if self.compress == "deflate"
                        else zlib.MAX_WBITS
                    )
                    continue
                if upper == "XFEATURE COMPRESS GZIP" and self.compress in (
                    "gzip", "gzip-zlib", "gzip-raw"
                ):
                    stream.write(b"290 compression active\r\n")
                    stream.flush()
                    data_wbits = (
                        zlib.MAX_WBITS if self.compress == "gzip-zlib"
                        else -zlib.MAX_WBITS if self.compress == "gzip-raw"
                        else 16 + zlib.MAX_WBITS
                    )
                    continue
                if upper in ("COMPRESS DEFLATE", "XFEATURE COMPRESS GZIP"):
                    stream.write(b"500 command not recognised\r\n")
                    stream.flush()
                    continue
                name, _, arg = command.partition(" ")
                reply, lines = self.handler(name.upper(), arg)
                if lines is not None and data_wbits is not None:
                    reply += " (COMPRESS=GZIP)"
                send(reply.encode() + b"\r\n")
                if lines is not None:
                    payloads = []
                    for extra in lines:
                        payload = extra if isinstance(extra, bytes) else extra.encode()
                        if payload.startswith(b"."):
                            payload = b"." + payload
                        payloads.append(payload + b"\r\n")
                    send_block(b"".join(payloads))
                    send(b".\r\n")
                stream.flush()
                if name.upper() == "POST" and reply.startswith("340"):
                    article = []
                    while True:
                        line = stream.readline()
                        if not line or line.rstrip(b"\r\n") == b".":
                            break
                        if line.startswith(b".."):
                            line = line[1:]
                        article.append(line)
                    self.posted.append(b"".join(article))
                    send(b"240 article received\r\n")
                    stream.flush()
        finally:
            try:
                stream.close()
            finally:
                connection.close()

    def stop(self):
        self._running = False
        try:
            # Wake a thread blocked in accept() so it sees _running = False.
            with socket.create_connection(("127.0.0.1", self.port), timeout=0.5):
                pass
        except OSError:
            pass
        try:
            self._socket.close()
        except OSError:
            pass
        if self.is_alive():
            self.join(timeout=1)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc_info):
        self.stop()


class FakeProxy(threading.Thread):
    """Minimal HTTP CONNECT / SOCKS5 proxy that tunnels to a fixed target."""

    def __init__(self, kind, target_host, target_port):
        super().__init__(daemon=True)
        self.kind = kind
        self.target = (target_host, target_port)
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen()
        self._socket.settimeout(0.2)
        self.port = self._socket.getsockname()[1]
        self._running = True

    def run(self):
        while self._running:
            try:
                client, _ = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client):
        try:
            upstream = socket.create_connection(self.target)
        except OSError:
            client.close()
            return
        try:
            if self.kind == "http":
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = client.recv(4096)
                    if not chunk:
                        return
                    data += chunk
                if not data.startswith(b"CONNECT"):
                    client.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                    return
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            else:
                _version, count = client.recv(2)
                client.recv(count)
                client.sendall(b"\x05\x00")
                request = client.recv(4)
                atyp = request[3]
                if atyp == 1:
                    client.recv(4)
                elif atyp == 4:
                    client.recv(16)
                elif atyp == 3:
                    length = client.recv(1)[0]
                    client.recv(length)
                client.recv(2)
                client.sendall(
                    b"\x05\x00\x00\x01" + socket.inet_aton("127.0.0.1") + (0).to_bytes(2, "big")
                )
            self._relay(client, upstream)
        except OSError:
            pass
        finally:
            client.close()
            upstream.close()

    def _relay(self, left, right):
        threads = [
            threading.Thread(target=self._pipe, args=(left, right), daemon=True),
            threading.Thread(target=self._pipe, args=(right, left), daemon=True),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def _pipe(self, source, destination):
        try:
            while True:
                data = source.recv(65536)
                if not data:
                    break
                destination.sendall(data)
        except OSError:
            pass
        finally:
            try:
                destination.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def stop(self):
        self._running = False
        try:
            self._socket.close()
        except OSError:
            pass
        if self.is_alive():
            self.join(timeout=2)
