"""HTTP(S) access through the configured Usenet proxy."""
import unittest

from trawler import webproxy


class WebProxyTests(unittest.TestCase):
    def test_proxy_url_carries_credentials(self):
        url = webproxy.proxy_url({
            "host": "proxy.example", "port": 8080,
            "username": "user", "password": "secret",
        })
        self.assertEqual(url, "http://user:secret@proxy.example:8080")

    def test_direct_opener_without_a_proxy(self):
        opener = webproxy.opener_for({})
        self.assertTrue(hasattr(opener, "open"))

    def test_http_and_socks_proxies_build_openers(self):
        for proxy in (
            {"type": "http", "host": "proxy.example", "port": 8080},
            {"type": "socks5", "host": "127.0.0.1", "port": 9050},
        ):
            opener = webproxy.opener_for(proxy)
            self.assertTrue(hasattr(opener, "open"))


if __name__ == "__main__":
    unittest.main()
