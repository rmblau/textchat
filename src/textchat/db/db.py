import json

from sqlalchemy import delete
from sqlalchemy import select
from sqlalchemy import update

from ..utils.chatlog import default_log_directory
from .base import AppSetting
from .base import Channels
from .base import ServerInfo
from .base import Session


DEFAULT_SCROLLBACK_LIMIT = 1000
MIN_SCROLLBACK_LIMIT = 50
MAX_SCROLLBACK_LIMIT = 50000
DEFAULT_TIMESTAMP_FORMAT = "%H:%M"
VALID_TIMESTAMP_FORMATS = ("%H:%M", "%H:%M:%S", "%I:%M %p")
MAX_BACKFILL_LINES = 500


class ChannelOperations:
    async def get_sidebar_color(self):
        """Return the globally configured sidebar text color."""
        async with Session() as session:
            setting = await session.get(AppSetting, "sidebar_color")
        return setting.value if setting is not None else "green"

    async def save_sidebar_color(self, color):
        """Persist the sidebar text color shared by all server profiles."""
        async with Session() as session:
            setting = await session.get(AppSetting, "sidebar_color")
            if setting is None:
                session.add(AppSetting(key="sidebar_color", value=color))
            else:
                setting.value = color
            await session.commit()
        return color

    async def get_sort_users_by_role(self) -> bool:
        """Return whether the user list groups ops/voice ahead of regular users."""
        async with Session() as session:
            setting = await session.get(AppSetting, "sort_users_by_role")
        return setting is not None and setting.value == "true"

    async def save_sort_users_by_role(self, enabled: bool) -> bool:
        """Persist the user list role-sorting preference."""
        serialized = str(bool(enabled)).lower()
        async with Session() as session:
            setting = await session.get(AppSetting, "sort_users_by_role")
            if setting is None:
                session.add(AppSetting(key="sort_users_by_role", value=serialized))
            else:
                setting.value = serialized
            await session.commit()
        return bool(enabled)

    async def _get_string_list_setting(self, setting_key: str) -> list[str]:
        async with Session() as session:
            setting = await session.get(AppSetting, setting_key)
        if setting is None:
            return []
        try:
            loaded = json.loads(setting.value)
        except (TypeError, ValueError):
            return []
        if not isinstance(loaded, list):
            return []
        return [item for item in loaded if isinstance(item, str) and item.strip()]

    async def _save_string_list_setting(
        self, setting_key: str, items: list[str]
    ) -> list[str]:
        deduped: list[str] = []
        seen: set[str] = set()
        for item in items:
            cleaned = item.strip()
            if not cleaned:
                continue
            key = cleaned.casefold()
            if key not in seen:
                seen.add(key)
                deduped.append(cleaned)

        await self._save_app_settings({setting_key: json.dumps(deduped)})
        return deduped

    async def get_ignore_list(self) -> list[str]:
        """Return the globally ignored nicknames and hostmasks."""
        return await self._get_string_list_setting("ignore_list")

    async def save_ignore_list(self, masks: list[str]) -> list[str]:
        """Persist the deduplicated global ignore mask list."""
        return await self._save_string_list_setting("ignore_list", masks)

    async def get_spellcheck_dictionary(self) -> list[str]:
        """Return user-added personal dictionary words for spell check."""
        return await self._get_string_list_setting("spellcheck_dictionary")

    async def save_spellcheck_dictionary(self, words: list[str]) -> list[str]:
        """Persist user-added personal dictionary words for spell check."""
        return await self._save_string_list_setting("spellcheck_dictionary", words)

    async def get_spellcheck_settings(self):
        defaults = {
            "enabled": True,
            "delay_ms": 500,
            "suggestion_limit": 3,
        }
        async with Session() as session:
            result = await session.execute(
                select(AppSetting).where(
                    AppSetting.key.in_(
                        [
                            "spellcheck_enabled",
                            "spellcheck_delay_ms",
                            "spellcheck_suggestion_limit",
                        ]
                    )
                )
            )
        values = {setting.key: setting.value for setting in result.scalars()}
        try:
            defaults["enabled"] = values.get("spellcheck_enabled", "true") == "true"
            defaults["delay_ms"] = int(values.get("spellcheck_delay_ms", 500))
            defaults["suggestion_limit"] = int(
                values.get("spellcheck_suggestion_limit", 3)
            )
        except ValueError:
            pass
        return defaults

    async def save_spellcheck_settings(self, enabled, delay_ms, suggestion_limit):
        values = {
            "spellcheck_enabled": str(bool(enabled)).lower(),
            "spellcheck_delay_ms": str(delay_ms),
            "spellcheck_suggestion_limit": str(suggestion_limit),
        }
        async with Session() as session:
            for key, value in values.items():
                setting = await session.get(AppSetting, key)
                if setting is None:
                    session.add(AppSetting(key=key, value=value))
                else:
                    setting.value = value
            await session.commit()
        return {
            "enabled": bool(enabled),
            "delay_ms": delay_ms,
            "suggestion_limit": suggestion_limit,
        }

    async def get_logging_settings(self):
        """Return global chat logging preferences with safe defaults."""
        defaults = {
            "enabled": True,
            "directory": str(default_log_directory()),
        }
        async with Session() as session:
            result = await session.execute(
                select(AppSetting).where(
                    AppSetting.key.in_(["logging_enabled", "logging_directory"])
                )
            )
        values = {setting.key: setting.value for setting in result.scalars()}
        defaults["enabled"] = values.get("logging_enabled", "true") == "true"
        directory = values.get("logging_directory", "").strip()
        if directory:
            defaults["directory"] = directory
        return defaults

    async def save_logging_settings(self, enabled, directory):
        """Persist global chat logging preferences."""
        clean_directory = str(directory).strip() or str(default_log_directory())
        values = {
            "logging_enabled": str(bool(enabled)).lower(),
            "logging_directory": clean_directory,
        }
        async with Session() as session:
            for key, value in values.items():
                setting = await session.get(AppSetting, key)
                if setting is None:
                    session.add(AppSetting(key=key, value=value))
                else:
                    setting.value = value
            await session.commit()
        return {
            "enabled": bool(enabled),
            "directory": clean_directory,
        }

    async def get_scrollback_limit(self) -> int:
        """Return the configured per-tab scrollback limit with safe defaults."""
        async with Session() as session:
            setting = await session.get(AppSetting, "scrollback_limit")
        if setting is None:
            return DEFAULT_SCROLLBACK_LIMIT
        try:
            limit = int(setting.value)
        except ValueError:
            return DEFAULT_SCROLLBACK_LIMIT
        if MIN_SCROLLBACK_LIMIT <= limit <= MAX_SCROLLBACK_LIMIT:
            return limit
        return DEFAULT_SCROLLBACK_LIMIT

    async def save_scrollback_limit(self, limit: int) -> int:
        """Persist the per-tab scrollback message limit shared across profiles."""
        async with Session() as session:
            setting = await session.get(AppSetting, "scrollback_limit")
            if setting is None:
                session.add(AppSetting(key="scrollback_limit", value=str(limit)))
            else:
                setting.value = str(limit)
            await session.commit()
        return limit

    async def _get_app_settings(self, keys: list[str]) -> dict[str, str]:
        async with Session() as session:
            result = await session.execute(
                select(AppSetting).where(AppSetting.key.in_(keys))
            )
        return {setting.key: setting.value for setting in result.scalars()}

    async def _save_app_settings(self, values: dict[str, str]) -> None:
        async with Session() as session:
            for key, value in values.items():
                setting = await session.get(AppSetting, key)
                if setting is None:
                    session.add(AppSetting(key=key, value=value))
                else:
                    setting.value = value
            await session.commit()

    async def get_notification_settings(self) -> dict[str, object]:
        """Return notification, bell, and highlight-keyword preferences."""
        values = await self._get_app_settings(
            ["desktop_notifications", "bell_on_highlight", "highlight_words"]
        )
        words: list[str] = []
        raw_words = values.get("highlight_words")
        if raw_words:
            try:
                parsed = json.loads(raw_words)
            except (TypeError, ValueError):
                parsed = [item.strip() for item in raw_words.split(",")]
            if isinstance(parsed, list):
                words = [
                    item.strip()
                    for item in parsed
                    if isinstance(item, str) and item.strip()
                ]
        return {
            "desktop_enabled": values.get("desktop_notifications", "true") == "true",
            "bell_enabled": values.get("bell_on_highlight", "false") == "true",
            "highlight_words": words,
        }

    async def save_notification_settings(
        self,
        desktop_enabled: bool,
        bell_enabled: bool,
        highlight_words: list[str],
    ) -> dict[str, object]:
        """Persist notification, bell, and custom highlight-keyword preferences."""
        cleaned_words: list[str] = []
        seen: set[str] = set()
        for word in highlight_words:
            clean = word.strip()
            if clean and clean.casefold() not in seen:
                seen.add(clean.casefold())
                cleaned_words.append(clean)

        await self._save_app_settings(
            {
                "desktop_notifications": str(bool(desktop_enabled)).lower(),
                "bell_on_highlight": str(bool(bell_enabled)).lower(),
                "highlight_words": json.dumps(cleaned_words),
            }
        )
        return {
            "desktop_enabled": bool(desktop_enabled),
            "bell_enabled": bool(bell_enabled),
            "highlight_words": cleaned_words,
        }

    async def get_chat_behavior_settings(self) -> dict[str, object]:
        """Return noise-filtering, timestamp format, and log-backfill settings."""
        values = await self._get_app_settings(
            ["hide_join_part_quit", "timestamp_format", "log_backfill_lines"]
        )
        timestamp_format = values.get("timestamp_format", DEFAULT_TIMESTAMP_FORMAT)
        if timestamp_format not in VALID_TIMESTAMP_FORMATS:
            timestamp_format = DEFAULT_TIMESTAMP_FORMAT
        try:
            backfill = int(values.get("log_backfill_lines", "0"))
        except ValueError:
            backfill = 0
        backfill = max(0, min(MAX_BACKFILL_LINES, backfill))
        return {
            "hide_join_part_quit": values.get("hide_join_part_quit", "false") == "true",
            "timestamp_format": timestamp_format,
            "log_backfill_lines": backfill,
        }

    async def save_chat_behavior_settings(
        self,
        hide_join_part_quit: bool,
        timestamp_format: str,
        log_backfill_lines: int,
    ) -> dict[str, object]:
        """Persist noise-filtering, timestamp format, and log-backfill preferences."""
        fmt = (
            timestamp_format
            if timestamp_format in VALID_TIMESTAMP_FORMATS
            else DEFAULT_TIMESTAMP_FORMAT
        )
        backfill = max(0, min(MAX_BACKFILL_LINES, int(log_backfill_lines)))
        await self._save_app_settings(
            {
                "hide_join_part_quit": str(bool(hide_join_part_quit)).lower(),
                "timestamp_format": fmt,
                "log_backfill_lines": str(backfill),
            }
        )
        return {
            "hide_join_part_quit": bool(hide_join_part_quit),
            "timestamp_format": fmt,
            "log_backfill_lines": backfill,
        }

    async def get_channels(self, server_id=None):
        async with Session() as session:
            statement = select(Channels).order_by(Channels.id)
            if server_id is not None:
                statement = statement.where(Channels.server_id == server_id)
            channels = await session.execute(statement)
            channel_names = channels.scalars().all()
            return channel_names

    async def add_channel_to_list(self, channel, server_id=None):
        async with Session() as session:
            channel_name = Channels(channel_name=channel, server_id=server_id)
            session.add(channel_name)
            await session.commit()
        return channel_name

    async def replace_channels(self, server_id, channels):
        """Replace the locally configured channel list for one server profile."""
        normalized = []
        seen = set()
        for channel in channels:
            channel = channel.strip()
            if channel and channel.casefold() not in seen:
                normalized.append(channel)
                seen.add(channel.casefold())

        async with Session() as session:
            await session.execute(
                delete(Channels).where(Channels.server_id == server_id)
            )
            session.add_all(
                Channels(channel_name=channel, server_id=server_id)
                for channel in normalized
            )
            await session.commit()

    async def get_server_info(self, server_id=None):
        async with Session() as session:
            statement = select(ServerInfo)
            if server_id is not None:
                statement = statement.where(ServerInfo.id == server_id)
            else:
                statement = statement.where(ServerInfo.is_active.is_(True)).order_by(
                    ServerInfo.id.desc()
                )
            result = await session.execute(statement)
        return result.scalars().first()

    async def get_servers(self):
        async with Session() as session:
            result = await session.execute(select(ServerInfo).order_by(ServerInfo.id))
        return result.scalars().all()

    async def set_active_server(self, server_id):
        async with Session() as session:
            await session.execute(update(ServerInfo).values(is_active=False))
            await session.execute(
                update(ServerInfo)
                .where(ServerInfo.id == server_id)
                .values(is_active=True)
            )
            await session.commit()

    async def delete_channel(self, channel, server_id=None):
        async with Session() as session:
            statement = delete(Channels).where(Channels.display_name == channel)
            if server_id is not None:
                statement = statement.where(Channels.server_id == server_id)
            stmt = await session.execute(statement)
            await session.commit()
        return stmt

    async def delete_server(self, server_id: int) -> bool:
        """Delete one saved server profile and its saved channels."""
        async with Session() as session:
            server_info = await session.get(ServerInfo, server_id)
            if server_info is None:
                return False

            was_active = bool(server_info.is_active)
            await session.execute(
                delete(Channels).where(Channels.server_id == server_id)
            )
            await session.delete(server_info)
            if was_active:
                replacement = await session.scalar(
                    select(ServerInfo)
                    .where(ServerInfo.id != server_id)
                    .order_by(ServerInfo.id.desc())
                    .limit(1)
                )
                if replacement is not None:
                    replacement.is_active = True
            await session.commit()
        return True

    async def save_server(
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
        server_id=None,
        verify_tls=True,
    ):
        async with Session() as session:
            server_info = (
                await session.get(ServerInfo, server_id)
                if server_id is not None
                else None
            )
            if server_info is None:
                has_server = await session.scalar(select(ServerInfo.id).limit(1))
                server_info = ServerInfo(
                    profile_name,
                    server_address,
                    port,
                    nickname,
                    password,
                    sasl_login,
                    znc_username,
                    znc_network,
                    use_tls,
                    is_active=has_server is None,
                    verify_tls=verify_tls,
                )
                session.add(server_info)
            else:
                server_info.profile_name = profile_name
                server_info.connection_address = server_address
                server_info.port = port
                server_info.nickname = nickname
                server_info.password = password
                server_info.sasl_login = sasl_login
                server_info.znc_username = znc_username
                server_info.znc_network = znc_network
                server_info.use_tls = use_tls
                server_info.verify_tls = bool(verify_tls)

            await session.commit()
            return server_info

    async def get_username(self):
        async with Session() as session:
            username = await session.execute(select(ServerInfo.nickname))
            await session.commit()
        return username.scalars().first()

    async def get_password(self):
        async with Session() as session:
            password = await session.execute(select(ServerInfo.password))
            await session.commit()
        return password.scalars().first()

    async def get_port(self):
        async with Session() as session:
            port = await session.execute(select(ServerInfo.port))
            await session.commit()
        return port.scalars().first()

    async def get_server_address(self):
        async with Session() as session:
            server_address = await session.execute(select(ServerInfo.server_address))
            await session.commit()
            return server_address.scalars().first()

    async def get_sasl(self):
        async with Session() as session:
            sasl_login = await session.execute(select(ServerInfo.sasl_login))
            await session.commit()
        return sasl_login.scalars().first()
