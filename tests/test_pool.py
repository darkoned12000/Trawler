"""The NNTP connection pool: limits, reuse, reconnect and keepalive."""
import threading
import time
import unittest

from trawler import nntp
from trawler.pool import ConnectionPool, is_too_many_connections
from tests.nntp_server import FakeNNTPServer, handler_for, sample_articles


class ConnectionPoolTests(unittest.TestCase):
    def config(self, server):
        return {
            "host": "127.0.0.1", "port": server.port, "ssl": False,
            "username": "", "password": "",
        }

    def pool(self, server, **kwargs):
        kwargs.setdefault("base_delay", 0)
        return ConnectionPool(self.config(server), **kwargs)

    def test_limit_is_enforced_and_connections_are_reused(self):
        with FakeNNTPServer(handler_for(sample_articles(3))) as server:
            pool = self.pool(server, limit=1)
            first = pool.acquire()
            pool.release(first)
            second = pool.acquire()
            self.assertIs(second, first)

            result = {}

            def worker():
                client = pool.acquire()
                result["id"] = id(client)
                pool.release(client)

            thread = threading.Thread(target=worker)
            thread.start()
            time.sleep(0.2)
            self.assertNotIn("id", result)  # blocked: the only connection is checked out
            pool.release(second)
            thread.join(5)
            self.assertIn("id", result)
            pool.close()

    def test_broken_connections_are_replaced(self):
        with FakeNNTPServer(handler_for(sample_articles(3))) as server:
            pool = self.pool(server, limit=1)
            broken = pool.acquire()
            pool.release(broken, broken=True)
            fresh = pool.acquire()
            self.assertIsNot(fresh, broken)
            pool.release(fresh)
            pool.close()

    def test_too_many_connections_lowers_the_limit_and_retries(self):
        with FakeNNTPServer(
            handler_for(sample_articles(3)),
            greetings=[b"502 Too many connections"],
        ) as server:
            pool = self.pool(server, limit=4, max_attempts=2)
            client = pool.acquire()
            self.assertEqual(pool.limit, 3)
            pool.release(client)
            pool.close()

    def test_idle_connections_are_probed_with_date(self):
        with FakeNNTPServer(handler_for(sample_articles(3))) as server:
            pool = self.pool(server, limit=1, idle_timeout=0)
            client = pool.acquire()
            pool.release(client)
            again = pool.acquire()
            self.assertIs(again, client)
            pool.release(again)
            pool.close()
        self.assertIn("DATE", server.commands)

    def test_closed_pool_refuses_new_work(self):
        with FakeNNTPServer(handler_for(sample_articles(3))) as server:
            pool = self.pool(server, limit=1)
            pool.close()
            with self.assertRaises(nntp.NNTPError):
                pool.acquire()

    def test_too_many_connections_detection(self):
        self.assertTrue(is_too_many_connections(nntp.NNTPError("502 Too many connections")))
        self.assertTrue(is_too_many_connections(nntp.NNTPError("maximum connections reached")))
        self.assertFalse(is_too_many_connections(nntp.NNTPError("Login failed")))


if __name__ == "__main__":
    unittest.main()
