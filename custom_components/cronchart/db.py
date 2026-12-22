"""Rows and per-chart state in SQLite."""

import asyncio
import json
import sqlite3
from typing import Any, NamedTuple

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

FILE = "cronchart.db"
HOLD_TIMEOUT = 30
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS rows (chart TEXT, series TEXT, ts INTEGER,"
    " point TEXT, PRIMARY KEY (chart, series, ts)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS state (chart TEXT PRIMARY KEY, cursor TEXT,"
    " last_run INTEGER, variables TEXT)",
)


class State(NamedTuple):
    cursor: Any
    last_run: int | None
    variables: dict


def _connect(path: str) -> sqlite3.Connection:
    db = None
    try:
        db = sqlite3.connect(path, check_same_thread=False)
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise sqlite3.DatabaseError("integrity check failed")
        with db:
            for statement in SCHEMA:
                db.execute(statement)
    except sqlite3.Error as err:
        if db:
            db.close()
        raise HomeAssistantError(
            f"cannot use {path}: {err}. The file was left as it is; repair it "
            "or move it away, then restart Home Assistant"
        ) from err
    return db


class Database:
    """One connection; every call runs in the executor under one lock."""

    def __init__(self, hass: HomeAssistant, db: sqlite3.Connection) -> None:
        self._hass = hass
        self._db = db
        self.lock = asyncio.Lock()
        self._held = False

    async def async_hold(self) -> None:
        """Take the lock until release(), so that no write happens."""
        if not self._held:
            async with asyncio.timeout(HOLD_TIMEOUT):
                await self.lock.acquire()
            self._held = True

    def release(self) -> None:
        """Undo async_hold; does nothing if it failed or was never called."""
        if self._held:
            self._held = False
            self.lock.release()

    @classmethod
    async def async_open(cls, hass: HomeAssistant) -> "Database":
        path = hass.config.path(FILE)
        return cls(hass, await hass.async_add_executor_job(_connect, path))

    async def _run(self, func, *args):
        async def locked():
            async with self.lock:
                return await self._hass.async_add_executor_job(func, *args)

        # a cancelled caller must not free the lock while the thread still runs
        return await asyncio.shield(self._hass.async_create_task(locked()))

    def _query(self, sql: str, *args) -> list[tuple]:
        with self._db:
            return self._db.execute(sql, args).fetchall()

    async def async_state(self, chart_id: str) -> State | None:
        found = await self._run(
            self._query,
            "SELECT cursor, last_run, variables FROM state WHERE chart = ?",
            chart_id,
        )
        if not found:
            return None
        cursor, last_run, variables = found[0]
        return State(
            None if cursor is None else json.loads(cursor),
            last_run,
            json.loads(variables),
        )

    async def async_save(
        self,
        chart_id: str,
        series: dict[str, dict[int, str]],
        cursor: Any,
        last_run: int,
        variables: dict,
        oldest: int,
    ) -> None:
        """Store one tick, all or nothing. A cursor of None keeps the stored one.

        Calls run in the order they are made: check that the chart is unchanged
        right before calling, with no await in between, and a delete or cursor
        reset cannot be overtaken by an old tick.
        """

        def save() -> None:
            with self._db:
                self._db.executemany(
                    "INSERT OR REPLACE INTO rows VALUES (?, ?, ?, ?)",
                    (
                        (chart_id, name, ts, point)
                        for name, points in series.items()
                        for ts, point in points.items()
                    ),
                )
                self._db.execute(
                    "INSERT INTO state VALUES (?, ?, ?, ?) ON CONFLICT (chart) DO"
                    " UPDATE SET cursor = coalesce(excluded.cursor, cursor),"
                    " last_run = excluded.last_run, variables = excluded.variables",
                    (
                        chart_id,
                        None if cursor is None else json.dumps(cursor),
                        last_run,
                        json.dumps(variables),
                    ),
                )
                self._db.execute(
                    "DELETE FROM rows WHERE chart = ? AND ts < ?", (chart_id, oldest)
                )

        await self._run(save)

    async def async_rows(
        self, chart_id: str, series: str, start: int, end: int
    ) -> list[tuple[int, str]]:
        return await self._run(
            self._query,
            "SELECT ts, point FROM rows WHERE chart = ? AND series = ?"
            " AND ts BETWEEN ? AND ? ORDER BY ts",
            chart_id,
            series,
            start,
            end,
        )

    async def async_series(self, chart_id: str) -> list[str]:
        found = await self._run(
            self._query,
            "SELECT DISTINCT series FROM rows WHERE chart = ? ORDER BY series",
            chart_id,
        )
        return [name for (name,) in found]

    async def async_count(self, chart_id: str) -> int:
        found = await self._run(
            self._query, "SELECT count(*) FROM rows WHERE chart = ?", chart_id
        )
        return found[0][0]

    async def async_reset_cursor(self, chart_id: str) -> None:
        await self._run(
            self._query,
            "UPDATE state SET cursor = NULL, last_run = NULL WHERE chart = ?",
            chart_id,
        )

    async def async_delete(self, chart_id: str) -> None:
        def delete() -> None:
            with self._db:
                self._db.execute("DELETE FROM rows WHERE chart = ?", (chart_id,))
                self._db.execute("DELETE FROM state WHERE chart = ?", (chart_id,))

        await self._run(delete)

    async def async_close(self) -> None:
        await self._run(self._db.close)
