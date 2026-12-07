"""A tiny in-process NNTP server for the tests.

Only binds to 127.0.0.1; no real provider or internet access is needed.
"""
import socket
import threading
import time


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
            key = field.lower()
            lines = [f"{n} {articles[n].get(key, '')}" for n in sorted(articles) if start <= n <= end]
            return "225 headers follow", lines
        if command == "ARTICLE":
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
            return "220 article follows", header_lines + body_lines
        return "500 command not recognised", None

    return handler


class FakeNNTPServer(threading.Thread):
    def __init__(self, handler):
        super().__init__(daemon=True)
        self.handler = handler
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen()
        self.port = self._socket.getsockname()[1]
        self._running = True

    def run(self):
        while self._running:
            try:
                connection, _ = self._socket.accept()
            except OSError:
                return
            self._serve(connection)

    def _serve(self, connection):
        stream = connection.makefile("rwb")
        try:
            stream.write(b"200 fake server ready\r\n")
            stream.flush()
            while True:
                line = stream.readline()
                if not line:
                    break
                command = line.decode().strip()
                if command.upper() == "QUIT":
                    stream.write(b"205 goodbye\r\n")
                    stream.flush()
                    break
                name, _, arg = command.partition(" ")
                reply, lines = self.handler(name.upper(), arg)
                stream.write(reply.encode() + b"\r\n")
                if lines is not None:
                    for extra in lines:
                        payload = extra if isinstance(extra, bytes) else extra.encode()
                        if payload.startswith(b"."):
                            payload = b"." + payload
                        stream.write(payload + b"\r\n")
                    stream.write(b".\r\n")
                stream.flush()
        finally:
            connection.close()

    def stop(self):
        self._running = False
        try:
            self._socket.close()
        except OSError:
            pass

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc_info):
        self.stop()
