"""SQLite session snapshots and local calendar summaries."""

from contextlib import closing
import csv
from dataclasses import asdict, fields
from datetime import date, datetime, timedelta
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .attention import Totals

COLUMNS = tuple(field.name for field in fields(Totals))


class SessionLog:
    def __init__(self, path: Path):
        self.path = path
        with closing(self.connect()) as database, database:
            database.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, started TEXT NOT NULL,
                    local_day TEXT NOT NULL, updated TEXT NOT NULL,
                    finished INTEGER NOT NULL,
                    study REAL NOT NULL, focused REAL NOT NULL,
                    distracted REAL NOT NULL, away REAL NOT NULL,
                    uncertain REAL NOT NULL, distractions INTEGER NOT NULL,
                    phones INTEGER NOT NULL, focus_periods INTEGER NOT NULL,
                    longest_focus REAL NOT NULL
                )
            """)
            database.execute("CREATE INDEX IF NOT EXISTS sessions_day ON sessions(local_day)")

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=0.25)
        connection.row_factory = sqlite3.Row
        return connection

    def save(self, identifier: str, started: datetime, totals: Totals, finished: bool) -> None:
        values = (
            identifier, started.isoformat(timespec="seconds"), started.date().isoformat(),
            datetime.now().astimezone().isoformat(timespec="seconds"), int(finished), *asdict(totals).values()
        )
        placeholders = ", ".join("?" for _ in values)
        updated = ", ".join(f"{name}=excluded.{name}" for name in ("updated", "finished", *COLUMNS))
        with closing(self.connect()) as database, database:
            database.execute(f"INSERT INTO sessions VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updated}", values)

    def summary(self, start: date, end: date) -> tuple[int, Totals]:
        sums = ", ".join(f"COALESCE(SUM({name}), 0) AS {name}" for name in COLUMNS if name != "longest_focus")
        with closing(self.connect()) as database:
            row = database.execute(
                f"""SELECT COUNT(*) AS sessions, {sums}, COALESCE(MAX(longest_focus), 0) AS longest_focus
                    FROM sessions WHERE local_day BETWEEN ? AND ? AND study > 0""",
                (start.isoformat(), end.isoformat()),
            ).fetchone()
        return row["sessions"], Totals(**{key: row[key] for key in COLUMNS})

    def export(self, destination: Path) -> None:
        if destination.resolve() == self.path.resolve():
            raise OSError("Choose a CSV filename outside the session database path.")
        with closing(self.connect()) as database, NamedTemporaryFile(
            "w", dir=destination.parent, encoding="utf-8", newline="", delete=False
        ) as file:
            temporary = Path(file.name)
            try:
                cursor = database.execute("SELECT * FROM sessions WHERE study > 0 ORDER BY started")
                writer = csv.writer(file)
                writer.writerow([col[0] for col in cursor.description] + ["focus_percentage"])
                for row in cursor:
                    totals = Totals(**{key: row[key] for key in COLUMNS})
                    percentage = totals.focus_percentage
                    writer.writerow([*row, "" if percentage is None else round(percentage, 2)])
                file.close()
                temporary.replace(destination)
            finally:
                temporary.unlink(missing_ok=True)


def week_bounds(day: date) -> tuple[date, date]:
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)


def new_session() -> tuple[str, datetime]:
    return uuid4().hex, datetime.now().astimezone()
