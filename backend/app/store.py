"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        # 默认库固定在 backend/runtime 下（app/ 的上一级），避免从其他工作目录
        # 启动 uvicorn 时在别处创建空库、看不到已办理的联动数据。
        default_db = Path(__file__).resolve().parent.parent / "runtime" / "workbench.sqlite3"
        self.path = Path(os.environ.get("WORKBENCH_DB", str(default_db)))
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
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "INSERT INTO modules (name, records) VALUES (?,?) "
                    "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                    (module, json.dumps(records, ensure_ascii=False)),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def mutate_rows(self, module: str, mutator) -> None:
        """跨模块联动写回：与当前写事务共用同一连接，保证联动结果落库。

        设备动作的联动回调若直接 ``rows(其他模块)`` 再修改，拿到的是新连接
        反序列化出的副本，修改不会写回（表现为工作台动作已办、校准列表仍待校准）。
        这里在存在活动事务时于同一事务内读取/修改/UPDATE 目标模块；
        无活动事务时自建 ``edit`` 事务。
        """
        active = self.active.get()
        if active is None:
            with self.edit(module):
                mutator(self.rows(module))
            return
        db, current, records = active
        if module == current:
            mutator(records)
            return
        rows = self.read(db, module)
        mutator(rows)
        db.execute(
            "INSERT INTO modules (name, records) VALUES (?,?) "
            "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
            (module, json.dumps(rows, ensure_ascii=False)),
        )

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
