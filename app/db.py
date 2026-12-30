import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

MIGRATIONS = sorted(Path(__file__).with_name("migrations").glob("*.sql"))


def database():
    return Path(os.getenv("FIN_DB", "data/ledger.sqlite3"))


@contextmanager
def session(write=False):
    path = database()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db


def migrate():
    with session(True) as db:
        current = db.execute("pragma user_version").fetchone()[0]
        if current > len(MIGRATIONS):
            raise ValueError("Нужна более новая версия приложения")
        for file in MIGRATIONS[current:]:
            for sql in file.read_text().split(";"):
                if sql.strip():
                    db.execute(sql)


def backup(source, target):
    # Никогда не заменяем существующую базу.
    source = Path(source).resolve(strict=True)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.touch(mode=0o600, exist_ok=False)
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(target)) as dst,
    ):
        src.backup(dst)
        if (
            dst.execute("pragma integrity_check").fetchall() != [("ok",)]
            or dst.execute("pragma foreign_key_check").fetchall()
            # Копию прежней версии обновит migrate() при первом запуске.
            or not 1 <= dst.execute("pragma user_version").fetchone()[0] <= len(MIGRATIONS)
        ):
            raise ValueError("Копия не прошла проверку")
        dst.execute("SELECT id FROM batches LIMIT 1")


if __name__ == "__main__":
    import sys

    backup(*sys.argv[1:])
    print("Копия создана и проверена")
