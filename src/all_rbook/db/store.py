import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from all_rbook.domain.schemas import Account, AccountCreate, AccountUpdate, Platform


def _now() -> datetime:
    return datetime.now(UTC)


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class SQLiteStore:
    """Small synchronous SQLite repository for the local single-node service."""

    def __init__(self, database_path: Path):
        self.path = database_path.expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._lock, self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL,
                    name TEXT NOT NULL,
                    profile_url TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    login_state TEXT NOT NULL DEFAULT 'unknown',
                    browser_state TEXT NOT NULL DEFAULT 'stopped',
                    risk_state TEXT NOT NULL DEFAULT 'normal',
                    last_checked_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS operations (
                    id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    platform TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    idempotency_key TEXT,
                    error_code TEXT,
                    summary TEXT,
                    result_json TEXT
                );
                CREATE INDEX IF NOT EXISTS operations_account_started
                    ON operations(account_id, started_at DESC);
                CREATE UNIQUE INDEX IF NOT EXISTS operations_idempotency
                    ON operations(account_id, action, idempotency_key)
                    WHERE idempotency_key IS NOT NULL;
                CREATE TABLE IF NOT EXISTS action_windows (
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    action TEXT NOT NULL,
                    occurred_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS action_windows_lookup
                    ON action_windows(account_id, action, occurred_at);
                CREATE TABLE IF NOT EXISTS comment_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    platform TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    note_id TEXT NOT NULL,
                    comment_id TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS comment_history_lookup
                    ON comment_history(account_id, note_id, created_at DESC);
                """
            )
            operation_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(operations)")
            }
            if "result_json" not in operation_columns:
                connection.execute("ALTER TABLE operations ADD COLUMN result_json TEXT")

    @staticmethod
    def _account(row: sqlite3.Row) -> Account:
        return Account(
            id=UUID(row["id"]),
            platform=Platform(row["platform"]),
            name=row["name"],
            profile_url=row["profile_url"],
            enabled=bool(row["enabled"]),
            login_state=row["login_state"],
            browser_state=row["browser_state"],
            risk_state=row["risk_state"],
            last_checked_at=_dt(row["last_checked_at"]),
            created_at=_dt(row["created_at"]),
            updated_at=_dt(row["updated_at"]),
        )

    def create_account(self, payload: AccountCreate) -> Account:
        account_id = uuid4()
        now = _now().isoformat()
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO accounts(id,platform,name,profile_url,enabled,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    str(account_id),
                    payload.platform.value,
                    payload.name.strip(),
                    payload.profile_url,
                    int(payload.enabled),
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM accounts WHERE id=?", (str(account_id),)
            ).fetchone()
            return self._account(row)

    def list_accounts(self) -> list[Account]:
        with self._lock, self._connect() as connection:
            rows = connection.execute("SELECT * FROM accounts ORDER BY created_at DESC").fetchall()
            return [self._account(row) for row in rows]

    def get_account(self, account_id: UUID) -> Account | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM accounts WHERE id=?", (str(account_id),)
            ).fetchone()
            return self._account(row) if row else None

    def update_account(self, account_id: UUID, payload: AccountUpdate) -> Account | None:
        changes = payload.model_dump(exclude_unset=True)
        changes = {
            key: value
            for key, value in changes.items()
            if value is not None or key == "profile_url"
        }
        if not changes:
            return self.get_account(account_id)
        assignments: list[str] = []
        values: list[Any] = []
        for key, value in changes.items():
            if key == "name" and value is not None:
                value = value.strip()
            if key == "enabled" and value is not None:
                value = int(value)
            assignments.append(f"{key}=?")
            values.append(value)
        assignments.append("updated_at=?")
        values.append(_now().isoformat())
        values.append(str(account_id))
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                f"UPDATE accounts SET {', '.join(assignments)} WHERE id=?", values
            )
            if cursor.rowcount == 0:
                return None
            row = connection.execute(
                "SELECT * FROM accounts WHERE id=?", (str(account_id),)
            ).fetchone()
            return self._account(row)

    def delete_account(self, account_id: UUID) -> bool:
        with self._lock, self._connect() as connection:
            cursor = connection.execute("DELETE FROM accounts WHERE id=?", (str(account_id),))
            return cursor.rowcount > 0

    def set_account_state(
        self,
        account_id: UUID,
        *,
        login_state: str | None = None,
        browser_state: str | None = None,
        risk_state: str | None = None,
        checked: bool = False,
    ) -> Account | None:
        changes = {
            key: value
            for key, value in {
                "login_state": login_state,
                "browser_state": browser_state,
                "risk_state": risk_state,
            }.items()
            if value is not None
        }
        if checked:
            changes["last_checked_at"] = _now().isoformat()
        if not changes:
            return self.get_account(account_id)
        assignments = ", ".join(f"{key}=?" for key in changes)
        values = list(changes.values()) + [_now().isoformat(), str(account_id)]
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                f"UPDATE accounts SET {assignments}, updated_at=? WHERE id=?", values
            )
            if cursor.rowcount == 0:
                return None
            row = connection.execute(
                "SELECT * FROM accounts WHERE id=?", (str(account_id),)
            ).fetchone()
            return self._account(row)

    def record_operation(
        self,
        account: Account,
        action: str,
        status: str,
        *,
        started_at: datetime,
        finished_at: datetime | None = None,
        idempotency_key: str | None = None,
        error_code: str | None = None,
        summary: str | None = None,
    ) -> UUID:
        operation_id = uuid4()
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO operations(id,account_id,platform,action,status,"
                "started_at,finished_at,idempotency_key,error_code,summary) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    str(operation_id),
                    str(account.id),
                    account.platform.value,
                    action,
                    status,
                    started_at.isoformat(),
                    finished_at.isoformat() if finished_at else None,
                    idempotency_key,
                    error_code,
                    summary[:500] if summary else None,
                ),
            )
        return operation_id

    def begin_operation(
        self,
        account: Account,
        action: str,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[UUID, dict[str, Any] | None]:
        operation_id = uuid4()
        now = _now().isoformat()
        with self._lock, self._connect() as connection:
            try:
                connection.execute(
                    "INSERT INTO operations(id,account_id,platform,action,status,started_at,"
                    "idempotency_key) VALUES(?,?,?,?,?,?,?)",
                    (
                        str(operation_id),
                        str(account.id),
                        account.platform.value,
                        action,
                        "running",
                        now,
                        idempotency_key,
                    ),
                )
            except sqlite3.IntegrityError:
                if idempotency_key is None:
                    raise
                row = connection.execute(
                    "SELECT * FROM operations WHERE account_id=? AND action=? "
                    "AND idempotency_key=?",
                    (str(account.id), action, idempotency_key),
                ).fetchone()
                return UUID(row["id"]), dict(row) if row else None
        return operation_id, None

    def finish_operation(
        self,
        operation_id: UUID,
        *,
        status: str,
        error_code: str | None = None,
        summary: str | None = None,
        result: Any = None,
    ) -> None:
        result_json = (
            json.dumps(result, ensure_ascii=False, default=str) if result is not None else None
        )
        with self._lock, self._connect() as connection:
            connection.execute(
                "UPDATE operations SET status=?,finished_at=?,error_code=?,summary=?,result_json=? "
                "WHERE id=?",
                (
                    status,
                    _now().isoformat(),
                    error_code,
                    summary[:500] if summary else None,
                    result_json,
                    str(operation_id),
                ),
            )

    def find_idempotent_operation(
        self, account_id: UUID, action: str, idempotency_key: str
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM operations WHERE account_id=? AND action=? AND idempotency_key=? "
                "ORDER BY started_at DESC LIMIT 1",
                (str(account_id), action, idempotency_key),
            ).fetchone()
            return dict(row) if row else None

    def list_operations(
        self, account_id: UUID | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        query = "SELECT * FROM operations"
        params: list[Any] = []
        if account_id:
            query += " WHERE account_id=?"
            params.append(str(account_id))
        query += " ORDER BY started_at DESC LIMIT ?"
        params.append(limit)
        with self._lock, self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
            return [
                {
                    **{key: row[key] for key in row.keys() if key != "result_json"},
                    "id": UUID(row["id"]),
                    "account_id": UUID(row["account_id"]),
                    "started_at": _dt(row["started_at"]),
                    "finished_at": _dt(row["finished_at"]),
                }
                for row in rows
            ]

    def reserve_action(self, account_id: UUID, action: str, per_minute: int) -> bool:
        now = _now()
        cutoff = (now - timedelta(minutes=1)).isoformat()
        with self._lock, self._connect() as connection:
            connection.execute("DELETE FROM action_windows WHERE occurred_at < ?", (cutoff,))
            count = connection.execute(
                "SELECT COUNT(*) FROM action_windows WHERE account_id=? AND action=? "
                "AND occurred_at>=?",
                (str(account_id), action, cutoff),
            ).fetchone()[0]
            if count >= per_minute:
                return False
            connection.execute(
                "INSERT INTO action_windows(account_id,action,occurred_at) VALUES(?,?,?)",
                (str(account_id), action, now.isoformat()),
            )
            return True

    def add_comment_history(
        self, account: Account, action_type: str, note_id: str,
        comment_id: str, content: str
    ) -> dict[str, Any]:
        created_at = _now()
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                "INSERT INTO comment_history("
                "account_id,platform,action_type,note_id,comment_id,content,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    str(account.id), account.platform.value, action_type, note_id,
                    comment_id, content, created_at.isoformat(),
                ),
            )
            return {
                "id": cursor.lastrowid, "account_id": account.id,
                "platform": account.platform.value, "action_type": action_type,
                "note_id": note_id, "comment_id": comment_id,
                "content": content, "created_at": created_at,
            }

    def list_comment_history(
        self, account_id: UUID, note_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 500))
        query = "SELECT * FROM comment_history WHERE account_id=?"
        params: list[Any] = [str(account_id)]
        if note_id:
            query += " AND note_id=?"
            params.append(note_id)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._lock, self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
            return [
                {
                    **dict(row), "id": int(row["id"]), "account_id": UUID(row["account_id"]),
                    "created_at": _dt(row["created_at"]),
                }
                for row in rows
            ]

    def has_commented_on(self, account_id: UUID, note_id: str) -> bool:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM comment_history WHERE account_id=? AND note_id=? "
                "AND action_type='commented' LIMIT 1",
                (str(account_id), note_id),
            ).fetchone()
            return row is not None


__all__ = ["SQLiteStore"]
