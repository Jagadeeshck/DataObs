"""Steady order generator. Mode (normal | null_spike | malformed) is read from demo_control, set by the fault injectors."""

from __future__ import annotations

import random
import time

from common import control, env, log, pg, wait_for


def currency_column(conn) -> str:  # follows the upstream schema change injected by F02
    names = {r[0] for r in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name='orders'")}
    return "ccy" if "ccy" in names else "currency"


def main() -> None:
    conn = wait_for(pg, "postgres")
    rate = float(env("ORDERS_PER_SECOND", "2"))
    rng = random.Random(7)
    mode, col, last = "normal", "currency", 0.0
    while True:
        if time.monotonic() - last > 5:
            mode, col, last = control(conn, "generator_mode", "normal"), currency_column(conn), time.monotonic()
        customer = None if (mode == "null_spike" and rng.random() < 0.4) else f"cust-{rng.randint(1, 500)}"
        attrs = "not-json{" if (mode == "malformed" and rng.random() < 0.05) else '{"channel":"web"}'
        conn.execute(
            f"INSERT INTO orders (customer_id, amount, {col}, attrs) VALUES (%s,%s,%s,%s)",
            (customer, round(rng.uniform(5, 900), 2), rng.choice(["USD", "EUR", "GBP"]), attrs),
        )
        time.sleep(1.0 / rate)


if __name__ == "__main__":
    log("generator", "starting")
    main()
