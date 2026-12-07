import asyncio

import textchat.db.base as db_base
from sqlalchemy import Boolean
from sqlalchemy import Column
from sqlalchemy import Integer
from sqlalchemy import MetaData
from sqlalchemy import String
from sqlalchemy import Table
from sqlalchemy.ext.asyncio import create_async_engine


def test_fresh_database_sets_user_version_and_is_idempotent(tmp_path):
    db_path = tmp_path / "fresh.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", echo=False)

    async def scenario():
        await db_base.create_table(target_engine=engine)
        async with engine.connect() as conn:
            version_1 = (await conn.exec_driver_sql("PRAGMA user_version")).scalar()
        assert version_1 == 1

        # Second call should be a no-op and keep user_version at 1.
        await db_base.create_table(target_engine=engine)
        async with engine.connect() as conn:
            version_2 = (await conn.exec_driver_sql("PRAGMA user_version")).scalar()
        assert version_2 == 1
        await engine.dispose()

    asyncio.run(scenario())


def test_legacy_database_upgrades_columns_indexes_backfills_and_version(tmp_path):
    db_path = tmp_path / "legacy.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", echo=False)

    async def scenario():
        # Create an old pre-migration schema at user_version = 0.
        async with engine.begin() as conn:
            await conn.exec_driver_sql(
                """
                CREATE TABLE server (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    server_address VARCHAR UNIQUE,
                    port INTEGER,
                    nickname VARCHAR,
                    password VARCHAR,
                    sasl_login BOOLEAN
                )
                """
            )
            await conn.exec_driver_sql(
                """
                CREATE TABLE channels (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_name VARCHAR UNIQUE
                )
                """
            )
            await conn.exec_driver_sql(
                """
                INSERT INTO server (server_address, port, nickname, password, sasl_login)
                VALUES ('irc.libera.chat', 6697, 'alice', 'secret', 1)
                """
            )
            await conn.exec_driver_sql(
                "INSERT INTO channels (channel_name) VALUES ('#Python')"
            )

        await db_base.create_table(target_engine=engine)

        async with engine.connect() as conn:
            version = (await conn.exec_driver_sql("PRAGMA user_version")).scalar()
            assert version == 1

            server_cols = {
                row[1]
                for row in await conn.exec_driver_sql("PRAGMA table_info(server)")
            }
            assert {
                "profile_name",
                "connection_address",
                "znc_username",
                "znc_network",
                "use_tls",
                "is_active",
            }.issubset(server_cols)

            channel_cols = {
                row[1]
                for row in await conn.exec_driver_sql("PRAGMA table_info(channels)")
            }
            assert {"server_id", "display_name"}.issubset(channel_cols)

            channel_indexes = {
                row[1]
                for row in await conn.exec_driver_sql("PRAGMA index_list(channels)")
            }
            assert "ix_channels_server_id" in channel_indexes

            server_row = (
                await conn.exec_driver_sql(
                    "SELECT profile_name, connection_address, is_active FROM server"
                )
            ).one()
            assert server_row == ("irc.libera.chat", "irc.libera.chat", 1)

            channel_row = (
                await conn.exec_driver_sql(
                    "SELECT channel_name, display_name, server_id FROM channels"
                )
            ).one()
            assert channel_row == ("1:#python", "#Python", 1)

        # Running create_table again must not re-prefix channel_name or bump version.
        await db_base.create_table(target_engine=engine)
        async with engine.connect() as conn:
            version_after = (await conn.exec_driver_sql("PRAGMA user_version")).scalar()
            channel_row_after = (
                await conn.exec_driver_sql(
                    "SELECT channel_name, display_name FROM channels"
                )
            ).one()
            assert version_after == 1
            assert channel_row_after == ("1:#python", "#Python")

        await engine.dispose()

    asyncio.run(scenario())


def test_new_orm_columns_tables_and_migrations_auto_increment_version(tmp_path):
    db_path = tmp_path / "upgrade.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", echo=False)

    async def scenario():
        await db_base.create_table(target_engine=engine)

        # Simulate a future release adding columns, indexes, and a new table.
        upgraded_metadata = MetaData()
        Table(
            "app_settings",
            upgraded_metadata,
            Column("key", String, primary_key=True),
            Column("value", String, nullable=False),
        )
        Table(
            "channels",
            upgraded_metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("channel_name", String, unique=True),
            Column("display_name", String, nullable=True),
            Column("server_id", Integer, nullable=True, index=True),
            Column("topic", String, default="", nullable=False),
        )
        Table(
            "server",
            upgraded_metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("profile_name", String, nullable=True),
            Column("server_address", String, unique=True),
            Column("connection_address", String, nullable=True),
            Column("port", Integer),
            Column("nickname", String),
            Column("password", String),
            Column("sasl_login", Boolean),
            Column("znc_username", String, nullable=True),
            Column("znc_network", String, nullable=True),
            Column("use_tls", Boolean, default=False),
            Column("is_active", Boolean, default=False, nullable=False),
            Column("auto_connect", Boolean, default=True, nullable=False),
            Column("slug", String, unique=True, nullable=True),
            Column("priority", Integer, index=True, default=0),
        )
        Table(
            "chat_bookmarks",
            upgraded_metadata,
            Column("id", Integer, primary_key=True, autoincrement=True),
            Column("channel", String, nullable=False),
        )

        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: db_base._upgrade_schema(
                    sync_conn, model_metadata=upgraded_metadata
                )
            )

        async with engine.connect() as conn:
            version_2 = (await conn.exec_driver_sql("PRAGMA user_version")).scalar()
            assert version_2 == 2

            server_cols = {
                row[1]
                for row in await conn.exec_driver_sql("PRAGMA table_info(server)")
            }
            assert {"auto_connect", "slug", "priority"}.issubset(server_cols)

            channel_cols = {
                row[1]
                for row in await conn.exec_driver_sql("PRAGMA table_info(channels)")
            }
            assert "topic" in channel_cols

            tables = {
                row[0]
                for row in await conn.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            assert "chat_bookmarks" in tables

            server_indexes = {
                row[1]
                for row in await conn.exec_driver_sql("PRAGMA index_list(server)")
            }
            assert "uq_server_slug" in server_indexes
            assert "ix_server_priority" in server_indexes

        # Re-running with the same upgraded metadata should not bump user_version again.
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: db_base._upgrade_schema(
                    sync_conn, model_metadata=upgraded_metadata
                )
            )
        async with engine.connect() as conn:
            assert (await conn.exec_driver_sql("PRAGMA user_version")).scalar() == 2

        # Adding a new data migration increments user_version from 2 -> 3 and runs once.
        ran = []
        extra_migrations = db_base._DATA_MIGRATIONS + (
            ("2_test_migration", lambda sc: ran.append(True)),
        )
        async with engine.begin() as conn:
            await conn.run_sync(
                lambda sync_conn: db_base._upgrade_schema(
                    sync_conn,
                    model_metadata=upgraded_metadata,
                    migrations=extra_migrations,
                )
            )
        async with engine.connect() as conn:
            assert (await conn.exec_driver_sql("PRAGMA user_version")).scalar() == 3
        assert ran == [True]

        await engine.dispose()

    asyncio.run(scenario())
