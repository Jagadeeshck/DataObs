"""F09 helper: exhaust Postgres connections and hold an ACCESS EXCLUSIVE lock. Removing this container releases both."""

from __future__ import annotations

import time

import psycopg
from common import env, log, pg


def main() -> None:
    admin = pg()
    max_conn = int(admin.execute("SHOW max_connections").fetchone()[0])
    used = admin.execute("SELECT count(*) FROM pg_stat_activity").fetchone()[0]
    spare = int(env("PG_SPARE_CONNECTIONS", "3"))
    held: list[psycopg.Connection] = []
    locker = psycopg.connect(
        host=env("PGHOST", "postgres"),
        dbname=env("PGDATABASE", "orders"),
        user=env("PGUSER", "demo"),
        password=env("PGPASSWORD"),
        application_name="demo-fault",
    )
    locker.execute("BEGIN")
    locker.execute("LOCK TABLE orders_curated IN ACCESS EXCLUSIVE MODE")
    for _ in range(max(0, max_conn - used - spare - 1)):
        held.append(
            psycopg.connect(
                host=env("PGHOST", "postgres"),
                dbname=env("PGDATABASE", "orders"),
                user=env("PGUSER", "demo"),
                password=env("PGPASSWORD"),
                application_name="demo-fault",
            )
        )
    log("pgfault", f"holding {len(held) + 1} connections of {max_conn}; lock on orders_curated")
    time.sleep(float(env("HOLD_SECONDS", "900")))


if __name__ == "__main__":
    main()
