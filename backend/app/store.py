"""Durable module records; a write transaction holds its snapshot through validation.

每个写入事务用 `BEGIN IMMEDIATE` 取得写锁，再从数据库读取参与模块的最新快照。
事务期间读取其他模块（例如签名通道接班要校验加密机状态）也走同一个连接，看到的
一定是已经提交的最新数据。退出时只回写真正变化的模块，其他模块不会被旧快照覆盖。
"""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class _Transaction:
    """一个写入事务内共享的连接与已读模块快照。"""

    __slots__ = ("db", "snapshot")

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.snapshot: dict[str, list[dict]] = {}


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module, *also):
        """写入事务。

        `module` 是本次动作主模块；`also` 列出同一事务里需要一起异步回写的模块，
        例如通道接班签认会同时写通道记录和待审班次清单。所有参与模块都在同一把
        写锁内读取，避免并发动作各自基于旧快照“进入已获确认的一轮”。
        """
        persist = (module, *[name for name in also if name != module])
        with self._transaction(persist) as records:
            yield
            db = self.active.get().db
            for name in persist:
                self._persist(db, name, records[name])

    @contextmanager
    def _transaction(self, modules):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = {name: self.read(db, name) for name in modules}
            active = _Transaction(db)
            active.snapshot.update(records)
            token = self.active.set(active)
            try:
                yield records
            except Exception:
                db.rollback()
                raise
            finally:
                self.active.reset(token)

    def _persist(self, db, module, records):
        current = self.read(db, module)
        if records != current:
            db.execute(
                "INSERT INTO modules(name, records) VALUES(?,?) "
                "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                (module, json.dumps(records, ensure_ascii=False)),
            )

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        """已登记的模块名：示例模块与运行中新增的模块（如待审班次）。"""
        with closing(self.connect()) as db:
            return sorted(
                row[0] for row in db.execute("SELECT name FROM modules ORDER BY name")
            )

    def rows(self, module):
        active = self.active.get()
        if active:
            records = active.snapshot.get(module)
            if records is None:
                records = self.read(active.db, module)
                active.snapshot[module] = records
            return records
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
