"""SQLite models: searches (country + city to watch), check runs, notifications."""
from __future__ import annotations

import json
from datetime import datetime

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine, \
    event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app import config

engine = create_engine(config.DB_URL, connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _fk_on(dbapi_conn, _):
    dbapi_conn.execute("PRAGMA foreign_keys=ON")


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def _fernet() -> Fernet:
    if not config.SECRET_KEY_FILE.exists():
        config.SECRET_KEY_FILE.write_bytes(Fernet.generate_key())
        config.SECRET_KEY_FILE.chmod(0o600)
    return Fernet(config.SECRET_KEY_FILE.read_bytes())


_F = _fernet()


def enc(value: str | None) -> str | None:
    return _F.encrypt(value.encode()).decode() if value else None


def dec(value: str | None) -> str | None:
    try:
        return _F.decrypt(value.encode()).decode() if value else None
    except InvalidToken:
        return None


class Base(DeclarativeBase):
    pass


def jload(s: str | None, default):
    try:
        return json.loads(s) if s else default
    except ValueError:
        return default


class Search(Base):
    __tablename__ = "searches"
    __table_args__ = (UniqueConstraint("country", "city"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    country: Mapped[str] = mapped_column(String(100))
    city: Mapped[str] = mapped_column(String(100))
    interval_s: Mapped[int] = mapped_column(Integer, default=config.DEFAULT_INTERVAL_S)
    status: Mapped[str] = mapped_column(String(20), default="stopped")       # running | stopped
    alert_every_check: Mapped[bool] = mapped_column(Boolean, default=False)  # else only new dates
    require_speaking: Mapped[bool] = mapped_column(Boolean, default=True)    # alert only if a Speaking slot exists
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    next_check_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_result: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_found_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    checks_count: Mapped[int] = mapped_column(Integer, default=0)
    ok_count: Mapped[int] = mapped_column(Integer, default=0)
    found_count: Mapped[int] = mapped_column(Integer, default=0)            # checks that found dates
    sessions_json: Mapped[str] = mapped_column(Text, default="[]")          # latest sessions seen
    seen_keys_json: Mapped[str] = mapped_column(Text, default="[]")         # to detect NEW dates
    dates_sig: Mapped[str | None] = mapped_column(Text, nullable=True)      # all sessions of the last check
    same_streak: Mapped[int] = mapped_column(Integer, default=0)            # checks in a row with the same dates


class CheckRun(Base):
    __tablename__ = "check_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    search_id: Mapped[int | None] = mapped_column(ForeignKey("searches.id", ondelete="SET NULL"), nullable=True)
    country: Mapped[str] = mapped_column(String(100))
    city: Mapped[str] = mapped_column(String(100))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="running")  # available|none|blocked|layout|not_found|error
    sessions_count: Mapped[int] = mapped_column(Integer, default=0)
    new_count: Mapped[int] = mapped_column(Integer, default=0)
    speaking_count: Mapped[int] = mapped_column(Integer, default=0)   # sessions that have a Speaking slot
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    search_id: Mapped[int | None] = mapped_column(ForeignKey("searches.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    kind: Mapped[str] = mapped_column(String(20), default="dates")  # dates | attention
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    sessions_json: Mapped[str] = mapped_column(Text, default="[]")
    new_keys_json: Mapped[str] = mapped_column(Text, default="[]")
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    sound_on: Mapped[bool] = mapped_column(Boolean, default=True)


class BookingProfile(Base):
    """Auto-book settings of one search: account, personal details (encrypted), wanted period."""
    __tablename__ = "booking_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    search_id: Mapped[int] = mapped_column(ForeignKey("searches.id", ondelete="CASCADE"), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)          # auto-book ON/OFF
    email: Mapped[str] = mapped_column(String(200), default="")
    password_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_enc: Mapped[str | None] = mapped_column(Text, nullable=True)   # JSON: personal details + extra answers
    date_from: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    date_to: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    accept_terms: Mapped[bool] = mapped_column(Boolean, default=False)     # bot may tick terms/declaration boxes
    accept_facial: Mapped[bool] = mapped_column(Boolean, default=False)    # tick the optional facial-verification consent
    pay_method: Mapped[str] = mapped_column(String(10), default="offline") # review page: offline|online|none (stop before)
    status: Mapped[str] = mapped_column(String(30), default="idle")        # idle|booking|booked|payment_pending|needs_action|failed
    last_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    login_ok_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)


class BookingAttempt(Base):
    __tablename__ = "booking_attempts"

    id: Mapped[int] = mapped_column(primary_key=True)
    search_id: Mapped[int | None] = mapped_column(ForeignKey("searches.id", ondelete="SET NULL"), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    # booked | payment_pending | needs_action | slot_gone | login_failed | uncertain | failed
    status: Mapped[str] = mapped_column(String(30), default="running")
    session_json: Mapped[str] = mapped_column(Text, default="{}")
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    steps_json: Mapped[str] = mapped_column(Text, default="[]")            # pages walked through
    debug_path: Mapped[str | None] = mapped_column(Text, nullable=True)


# Columns added after the first release: (table, column, SQL type + default)
_NEW_COLUMNS = [
    ("searches", "require_speaking", "BOOLEAN NOT NULL DEFAULT 1"),
    ("check_runs", "speaking_count", "INTEGER NOT NULL DEFAULT 0"),
    ("searches", "dates_sig", "TEXT"),
    ("searches", "same_streak", "INTEGER NOT NULL DEFAULT 0"),
    ("booking_profiles", "accept_facial", "BOOLEAN NOT NULL DEFAULT 0"),
    ("booking_profiles", "pay_method", "VARCHAR(10) NOT NULL DEFAULT 'offline'"),
]


def init_db() -> None:
    Base.metadata.create_all(engine)
    with engine.begin() as conn:  # tiny migration for databases created by an older version
        for table, col, ddl in _NEW_COLUMNS:
            cols = {r[1] for r in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
            if col not in cols:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
