"""Session settings must not bind parameters into SET (psycopg 3 sends $1; PostgreSQL rejects it)."""

import re

from integrations.databases.postgres.connector import PostgresConnector


class _Cursor:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, params=None):
        self.log.append((sql, params))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Connection:
    def __init__(self):
        self.log = []

    def cursor(self):
        return _Cursor(self.log)

    def commit(self):
        pass


def test_session_settings_use_set_config_with_bound_values():
    connection = _Connection()
    PostgresConnector(
        connection=connection, statement_timeout_ms=5000, application_name="dataobs_scanner"
    )._configure_session()
    parameterized_set = [sql for sql, params in connection.log if params and re.search(r"\bSET\s+\w+\s*=", sql, re.I)]
    assert not parameterized_set, parameterized_set
    settings = {params[0]: params[1] for sql, params in connection.log if "set_config" in sql}
    assert settings == {
        "statement_timeout": "5000",
        "idle_in_transaction_session_timeout": "10000",
        "application_name": "dataobs_scanner",
    }
    assert any("default_transaction_read_only = on" in sql for sql, _ in connection.log)
