import os
import unittest
from unittest import mock

import iam_db


class FakeRds:
    def __init__(self):
        self.calls = []

    def generate_db_auth_token(self, **kw):
        self.calls.append(kw)
        return "token-%d" % len(self.calls)


class FakeConn:
    closed = False

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True

    def rollback(self):
        pass

    class info:
        transaction_status = 0  # IDLE


ENV = {"DB_IAM_AUTH": "true", "DB_HOST": "h.example", "DB_NAME": "db", "DB_USER": "svc_app", "AWS_REGION": "us-east-1"}


class IamDbTest(unittest.TestCase):
    def test_enabled_flag(self):
        with mock.patch.dict(os.environ, {"DB_IAM_AUTH": "true"}, clear=True):
            self.assertTrue(iam_db.iam_auth_enabled())
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(iam_db.iam_auth_enabled())

    def test_settings_requires_vars(self):
        with mock.patch.dict(os.environ, {"DB_HOST": "h"}, clear=True):
            with self.assertRaises(ValueError):
                iam_db.iam_settings_from_env()

    def test_settings_default_port(self):
        with mock.patch.dict(os.environ, ENV, clear=True):
            self.assertEqual(iam_db.iam_settings_from_env()["port"], 5432)

    def test_new_connection_uses_fresh_token_and_ssl(self):
        rds = FakeRds()
        with mock.patch.dict(os.environ, ENV, clear=True), mock.patch("psycopg2.connect", side_effect=lambda **kw: FakeConn()) as c:
            pool = iam_db.create_pool(1, 3, token_client=rds)
            self.assertEqual(c.call_args.kwargs["sslmode"], "require")
            self.assertEqual(c.call_args.kwargs["password"], "token-1")
            self.assertEqual(c.call_args.kwargs["user"], "svc_app")
            self.assertEqual(rds.calls[0]["DBUsername"], "svc_app")

    def test_old_connection_is_recycled(self):
        rds = FakeRds()
        now = [0.0]
        made = []

        def connect(**kw):
            conn = FakeConn()
            made.append(conn)
            return conn

        with mock.patch("psycopg2.connect", side_effect=connect):
            settings = {"host": "h", "port": 5432, "dbname": "d", "user": "u", "region": "us-east-1"}
            pool = iam_db.IamConnectionPool(1, 3, settings, rds, max_age=600, clock=lambda: now[0])
            first = pool.getconn()
            pool.putconn(first)
            self.assertIs(pool.getconn(), first)  # ainda nova: reaproveita
            pool.putconn(first)
            now[0] = 601.0
            second = pool.getconn()
            self.assertIsNot(second, first)
            self.assertTrue(first.closed)
            self.assertGreaterEqual(len(rds.calls), 2)  # token novo para a conexão nova

    def test_without_iam_uses_dsn(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("iam_db.SimpleConnectionPool") as p:
            iam_db.create_pool(1, 5, database_url="postgres://x")
            p.assert_called_once_with(1, 5, dsn="postgres://x")


if __name__ == "__main__":
    unittest.main()
