"""The "slow database" the cache sits in front of: a product catalog in Postgres. Every
read waits `delay` seconds on purpose (`pg_sleep`), like a heavy query, and is counted,
so a test or the demo can show how many reads reach the database."""

import threading

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from rcluster import DATABASE

SCHEMA = """
create table if not exists products (
    id int primary key,
    name text not null,
    price_cents int not null check (price_cents >= 0)
)
"""


class Catalog:
    def __init__(self, dsn: str = DATABASE, delay: float = 0.05, size: int = 20):
        self.delay = delay
        options = {"autocommit": True, "row_factory": dict_row}
        self.pool = ConnectionPool(dsn, min_size=1, max_size=size, open=True, kwargs=options)
        self._reads = 0
        self._lock = threading.Lock()
        with self.pool.connection() as db:
            db.execute(SCHEMA)

    @property
    def reads(self) -> int:
        return self._reads

    def seed(self, count: int) -> None:
        """Products 1..count, the same on every run."""
        with self.pool.connection() as db:
            db.execute(
                "insert into products (id, name, price_cents)"
                " select n, 'product ' || n, 1000 + n from generate_series(1, %s) n"
                " on conflict (id) do update set name = excluded.name,"
                " price_cents = excluded.price_cents",
                (count,),
            )

    def get(self, product_id: int) -> dict | None:
        with self._lock:
            self._reads += 1
        with self.pool.connection() as db:
            return db.execute(
                "select id, name, price_cents from products, pg_sleep(%s) where id = %s",
                (self.delay, product_id),
            ).fetchone()

    def set_price(self, product_id: int, price_cents: int) -> None:
        with self.pool.connection() as db:
            db.execute("update products set price_cents = %s where id = %s",
                       (price_cents, product_id))  # fmt: skip

    def close(self) -> None:
        self.pool.close()
