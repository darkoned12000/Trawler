"""HTTP(S) access through the proxy configured for the Usenet server.

Indexer searches, RSS polls and NZB URL downloads would otherwise reveal the
user's address (and queries) to those services. They reuse the primary
server's proxy setting; with no proxy configured they go out directly.
"""
import functools
import http.client
import socket
import ssl
import urllib.parse
import urllib.request

from .nntp import _proxy_tunnel


class _TunnelHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, proxy=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._proxy = proxy or {}

    def connect(self):
        raw = socket.create_connection(
            (self._proxy.get("host") or self.host, int(self._proxy.get("port") or 0)),
            self.timeout,
        )
        try:
            _proxy_tunnel(raw, self._proxy, self.host, self.port)
        except Exception as exc:
            raw.close()
            raise OSError(f"the proxy could not reach {self.host}: {exc}") from None
        self.sock = raw


class _TunnelHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, proxy=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._proxy = proxy or {}

    def connect(self):
        raw = socket.create_connection(
            (self._proxy.get("host") or self.host, int(self._proxy.get("port") or 0)),
            self.timeout,
        )
        try:
            _proxy_tunnel(raw, self._proxy, self.host, self.port)
        except Exception as exc:
            raw.close()
            raise OSError(f"the proxy could not reach {self.host}: {exc}") from None
        context = getattr(self, "_context", None) or ssl.create_default_context()
        self.sock = context.wrap_socket(raw, server_hostname=self.host)


class _TunnelHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, proxy):
        super().__init__()
        self._proxy = proxy

    def http_open(self, request):
        return self.do_open(
            functools.partial(_TunnelHTTPConnection, proxy=self._proxy), request
        )


class _TunnelHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, proxy):
        super().__init__()
        self._proxy = proxy

    def https_open(self, request):
        return self.do_open(
            functools.partial(_TunnelHTTPSConnection, proxy=self._proxy), request,
            context=self._context,
        )


def proxy_url(proxy):
    """'http://user:pass@host:port' for an HTTP proxy entry."""
    host = proxy.get("host") or ""
    port = int(proxy.get("port") or 0)
    username = proxy.get("username") or ""
    password = proxy.get("password") or ""
    auth = ""
    if username:
        auth = (
            urllib.parse.quote(username, safe="")
            + ":" + urllib.parse.quote(password, safe="") + "@"
        )
    return f"http://{auth}{host}:{port}"


def opener_for(proxy=None):
    """A urllib opener that routes through ``proxy`` ({} means direct)."""
    proxy = dict(proxy or {})
    kind = (proxy.get("type") or "").lower()
    if kind == "http" and proxy.get("host"):
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({
                "http": proxy_url(proxy), "https": proxy_url(proxy),
            })
        )
    if kind == "socks5" and proxy.get("host"):
        return urllib.request.build_opener(
            _TunnelHTTPHandler(proxy), _TunnelHTTPSHandler(proxy)
        )
    return urllib.request.build_opener()
