from uuid import uuid4

from sqlalchemy import Boolean
from sqlalchemy import Column
from sqlalchemy import ForeignKey
from sqlalchemy import inspect
from sqlalchemy import Integer
from sqlalchemy import String
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import DeclarativeBase

engine = create_async_engine(
    "sqlite+aiosqlite:///textchat.db",
    echo=False,
)
Session = async_sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class AppSetting(Base):
    """One global preference shared by every saved IRC profile."""

    __tablename__ = "app_settings"

    key = Column(String, primary_key=True)
    value = Column(String, nullable=False)


class Channels(Base):
    __tablename__ = "channels"

    id = Column(Integer, primary_key=True, autoincrement=True)
    channel_name = Column(String, unique=True)
    display_name = Column(String, nullable=True)
    server_id = Column(Integer, ForeignKey("server.id"), nullable=True, index=True)

    def __init__(self, channel_name, server_id=None):
        self.channel_name = (
            f"{server_id}:{channel_name.casefold()}"
            if server_id is not None
            else channel_name
        )
        self.display_name = channel_name
        self.server_id = server_id


class ServerInfo(Base):
    __tablename__ = "server"
    id = Column(Integer, primary_key=True, autoincrement=True)
    profile_name = Column(String, nullable=True)
    # Retained as a unique internal key for databases created by earlier
    # releases. Use ``connection_address`` for the actual IRC endpoint.
    server_address = Column(String, unique=True)
    connection_address = Column(String, nullable=True)
    port = Column(Integer, unique=False)
    nickname = Column(String, unique=False)
    password = Column(String, unique=False)
    sasl_login = Column(Boolean, unique=False)
    znc_username = Column(String, nullable=True)
    znc_network = Column(String, nullable=True)
    use_tls = Column(Boolean, default=False)
    verify_tls = Column(Boolean, default=True, nullable=False)
    is_active = Column(Boolean, default=False, nullable=False)

    def __init__(
        self,
        profile_name,
        server_address,
        port,
        nickname,
        password,
        sasl_login,
        znc_username=None,
        znc_network=None,
        use_tls=False,
        is_active=False,
        verify_tls=True,
    ):
        self.profile_name = profile_name
        self.server_address = f"profile-{uuid4().hex}"
        self.connection_address = server_address
        self.port = port
        self.nickname = nickname
        self.password = password
        self.sasl_login = sasl_login
        self.znc_username = znc_username
        self.znc_network = znc_network
        self.use_tls = use_tls
        self.verify_tls = bool(verify_tls)
        self.is_active = is_active


def _format_sqlite_default(column) -> str | None:
    """Return a SQLite DEFAULT literal for *column*, if one can be expressed."""
    if column.server_default is not None and hasattr(column.server_default, "arg"):
        return str(column.server_default.arg)

    if column.default is None or not column.default.is_scalar:
        return None

    value = column.default.arg
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        escaped = value.replace("'", "''")
        return f"'{escaped}'"
    if value is None:
        return "NULL"
    return None


def _build_add_column_sql(sync_conn, table_name: str, column) -> str:
    """Build a SQLite-safe ``ALTER TABLE ... ADD COLUMN`` statement."""
    preparer = sync_conn.dialect.identifier_preparer
    col_type = column.type.compile(dialect=sync_conn.dialect)
    parts = [
        f"ALTER TABLE {preparer.quote(table_name)} "
        f"ADD COLUMN {preparer.quote(column.name)} {col_type}"
    ]
    default_sql = _format_sqlite_default(column)
    if not column.nullable and default_sql is not None and default_sql != "NULL":
        parts.append("NOT NULL")
    if default_sql is not None:
        parts.append(f"DEFAULT {default_sql}")
    return " ".join(parts)


def _sync_orm_schema(sync_conn, model_metadata) -> bool:
    """Create missing tables, columns, and indexes; return whether schema changed."""
    inspector = inspect(sync_conn)
    existing_tables = set(inspector.get_table_names())
    model_metadata.create_all(sync_conn)
    created_tables = {
        table.name for table in model_metadata.sorted_tables
    } - existing_tables

    schema_changed = bool(created_tables)
    preparer = sync_conn.dialect.identifier_preparer

    for table in model_metadata.sorted_tables:
        if table.name in created_tables:
            continue

        existing_columns = {col["name"] for col in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in existing_columns:
                continue

            sync_conn.exec_driver_sql(
                _build_add_column_sql(sync_conn, table.name, column)
            )
            if column.unique:
                index_name = preparer.quote(f"uq_{table.name}_{column.name}")
                sync_conn.exec_driver_sql(
                    f"CREATE UNIQUE INDEX IF NOT EXISTS {index_name} "
                    f"ON {preparer.quote(table.name)} ({preparer.quote(column.name)})"
                )
            schema_changed = True

        existing_indexes = {idx["name"] for idx in inspector.get_indexes(table.name)}
        for index in table.indexes:
            if index.name not in existing_indexes:
                index.create(sync_conn)
                schema_changed = True

    return schema_changed


def _migrate_legacy_profiles_and_channels(sync_conn) -> None:
    """Backfill legacy server and channel columns added before versioned migrations."""
    sync_conn.exec_driver_sql(
        "UPDATE server SET profile_name = server_address "
        "WHERE profile_name IS NULL OR profile_name = ''"
    )
    sync_conn.exec_driver_sql(
        "UPDATE server SET connection_address = server_address "
        "WHERE connection_address IS NULL OR connection_address = ''"
    )
    sync_conn.exec_driver_sql(
        """
        UPDATE server
        SET is_active = 1
        WHERE id = (SELECT MAX(id) FROM server)
          AND NOT EXISTS (SELECT 1 FROM server WHERE is_active = 1)
        """
    )
    sync_conn.exec_driver_sql(
        """
        UPDATE channels
        SET server_id = (
            SELECT id FROM server
            WHERE is_active = 1
            ORDER BY id DESC
            LIMIT 1
        )
        WHERE server_id IS NULL
        """
    )
    sync_conn.exec_driver_sql(
        """
        UPDATE channels
        SET display_name = channel_name,
            channel_name =
                CAST(COALESCE(server_id, 0) AS TEXT) || ':' ||
                LOWER(channel_name)
        WHERE display_name IS NULL
        """
    )


_DATA_MIGRATIONS = (
    ("1_legacy_profiles_and_channels", _migrate_legacy_profiles_and_channels),
)


def _apply_data_migrations(sync_conn, migrations) -> bool:
    """Run any unapplied data migrations and record them in app_settings."""
    applied_rows = sync_conn.exec_driver_sql(
        "SELECT key FROM app_settings WHERE key LIKE 'db_migration:%'"
    )
    applied = {row[0] for row in applied_rows}
    ran_any = False

    for migration_id, migration_fn in migrations:
        setting_key = f"db_migration:{migration_id}"
        if setting_key in applied:
            continue
        migration_fn(sync_conn)
        sync_conn.exec_driver_sql(
            "INSERT INTO app_settings (key, value) VALUES (?, 'applied')",
            (setting_key,),
        )
        ran_any = True

    return ran_any


def _upgrade_schema(
    sync_conn,
    model_metadata=None,
    migrations=_DATA_MIGRATIONS,
) -> int:
    """Sync ORM tables/columns/indexes, run migrations, and bump user_version."""
    target_metadata = Base.metadata if model_metadata is None else model_metadata
    current_version = sync_conn.exec_driver_sql("PRAGMA user_version").scalar() or 0

    schema_changed = _sync_orm_schema(sync_conn, target_metadata)
    migrations_ran = _apply_data_migrations(sync_conn, migrations)

    if schema_changed or migrations_ran or current_version == 0:
        new_version = current_version + 1
        sync_conn.exec_driver_sql(f"PRAGMA user_version = {int(new_version)}")
        return new_version

    return current_version


async def create_table(target_engine=None):
    """Ensure the SQLite schema is created and upgraded to the latest version."""
    active_engine = engine if target_engine is None else target_engine
    async with active_engine.begin() as conn:
        await conn.run_sync(_upgrade_schema)
