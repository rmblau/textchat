# Changelog

All notable changes in the working tree since commit `1d100cd` (`bump release version`) on `develop`.

## Unreleased

### Features

- **IRCv3 & ZNC Support** (`src/textchat/irc/capabilities.py`, `src/textchat/client.py`, `src/textchat/irc/channels.py`)
  - Added multiline `CAP LS 302` negotiation (`multi-prefix`, `server-time`, `znc.in/server-time-iso`, `echo-message`, `away-notify`, `account-notify`) and SASL `PLAIN` authentication.
  - Added `server-time` / `znc.in/server-time-iso` event timestamp parsing, `echo-message` live-echo deduplication (`15s` window), and `AWAY` / `ACCOUNT` notification tracking.
- **Topic Editing Modal & Privilege Gating** (`src/textchat/screens/topic.py`, `src/textchat/screens/irc.py`, `src/textchat/irc/channels.py`, `src/textchat/ui/tabs_and_sidebar.py`, `src/textchat/utils/irc_message.py`)
  - Added `TopicScreen` modal dialog to view, update, or clear channel topics.
  - Added an `Edit topic` button (`#edit-topic-button`) in the topic row, visible only on channel tabs where the local user holds topic privileges (`+o`/`+O`, `+q`/`+a`) tracked via channel user modes and roster prefixes.
- **Server Status Tab, Numeric Replies & Slash Commands** (`src/textchat/irc/status_replies.py`, `src/textchat/commands/dispatcher.py`, `src/textchat/irc/commands.py`, `src/textchat/irc/whois.py`, `src/textchat/ui/tabs_and_sidebar.py`)
  - Added a dedicated `Status` (`server-status`) tab for MOTD, server info/error numerics, server/channel notices, channel modes (`324`), ban lists (`367`/`368`), and automatic `nicknameinuse` recovery.
  - Added `/join <channel> [key]`, `/part [channel]`, `/topic [channel] [text]`, `/notice <target> <message>`, `/away [reason]`, `/back`, `/list [pattern]`, `/channels [pattern]`, `/mode [target] [modes]`, `/ban [channel] <nick|mask>`, `/unban [channel] <nick|mask>`, `/banlist [channel]`, `/query <nickname> [message]`, `/names [channel]`, `/whowas <nickname>`, `/ctcp <target> <command> [args]`, `/ignore [mask]`, `/unignore <mask>`, `/raw <line>` / `/quote <line>`, `/clear`, `/help [command]`, `/reconnect`, and `/disconnect [reason]`.
  - Added CTCP auto-replies for incoming `VERSION`, `PING`, and `TIME` queries (without duplicating `ACTION`) plus `CTCP` reply logging in `Status`.
  - Added persistent global ignore filtering (`AppSetting` key `ignore_list`) across `PRIVMSG`, `NOTICE`, `ACTION`, `INVITE`, and `CTCP` events, supporting nicknames, wildcards, and `nick!user@host` masks.
  - Added UTF-8 512-byte IRC line splitting (`split_irc_message`) for outgoing messages, `/me` actions, and `/msg`, plus word-boundary highlight detection (`mentions_nickname`).
- **Keyboard Tab Navigation & Smart Completion** (`src/textchat/ircchat.py`, `src/textchat/ui/tabs_and_sidebar.py`)
  - Added tab cycling (`Ctrl+Tab`/`Ctrl+Shift+Tab`, `Ctrl+PageDown`/`Ctrl+PageUp`, `Alt+Left`/`Alt+Right`), direct tab switching (`Alt+1`–`Alt+9`), and unread/highlight jumping (`Alt+U`, prioritizing highlights and PMs).
  - Extended `Tab` completion in `ChatInput` to complete `/commands` and `#channels` alongside channel nicknames.
- **Interactive Channel Browser, Clickable `#channel` Links & WHOIS User Actions** (`src/textchat/screens/channel_list.py`, `src/textchat/screens/whois.py`, `src/textchat/utils/irc_formatting.py`, `src/textchat/widgets/chatmessage.py`, `src/textchat/ircchat.py`)
  - Added `ChannelListScreen` (`/channels [pattern]`): a lazy-loaded, paginated (`PAGE_SIZE = 100` with `Load more`), filterable modal table populated via `LIST` without flooding the `Status` tab (`_list_browser_active`), using `ELIST=U` (`LIST >5`) when supported and throttled (`0.25s`) progress batches to prevent server SendQ/ping disconnects.
  - Made `#channel` references in chat messages clickable to switch to or join the channel (excluding URL `#fragment` links).
  - Enhanced `WhoisScreen` with `Ignore`/`Unignore`, `Escape` dismissal, and channel operator moderation actions (`Op`, `Voice`, `Kick`, `Ban`).
- **In-Channel Search & Input History** (`src/textchat/ui/search.py`, `src/textchat/widgets/input.py`, `src/textchat/screens/irc.py`, `src/textchat/ircchat.py`)
  - Added an inline channel search bar (`Ctrl+F` to open, `Escape` to close, `Prev`/`Next` navigation, match counter, and match highlighting).
  - Added submitted message/command history (`Up`/`Down`, `MAX_HISTORY = 200`) to `ChatInput` with draft preservation.
- **Configurable Scrollback Cap** (`src/textchat/db/db.py`, `src/textchat/screens/settings.py`, `src/textchat/ircchat.py`)
  - Added per-tab message scrollback pruning (`DEFAULT_SCROLLBACK_LIMIT = 1000`, configurable in Settings between `50` and `50000`) and synchronized search highlights when older messages are pruned.
- **Chat Log Folder Picker** (`src/textchat/screens/directory_picker.py`, `src/textchat/screens/settings.py`)
  - Added a `Browse…` button (`#browse-log-dir`) beside the log directory field opening `DirectoryPickerScreen` (`FolderTree` directory browser with `Up`/`Home` navigation and path input).
- **Role-Based User List Sorting Option** (`src/textchat/utils/irc_message.py`, `src/textchat/db/db.py`, `src/textchat/screens/settings.py`, `src/textchat/ui/tabs_and_sidebar.py`, `src/textchat/ircchat.py`)
  - Added an Appearance setting (`#sort_users_by_role`, disabled by default) to group users by status prefix rank (`~`, `&`, `@`, `!`, `%`, `+`) ahead of regular users, applied live to `UserTree` and persisted in `AppSetting`.
- **Delete Saved Server Profiles** (`src/textchat/db/db.py`, `src/textchat/screens/settings.py`, `src/textchat/ui/connection.py`)
  - Added a `Delete` button (`#delete-server`) in Settings to remove a saved server profile and its channels, promote another profile if needed, and tear down the active connection if that profile was connected.

- **Notifications & Keyword Highlights** (`src/textchat/notifications.py`, `src/textchat/utils/irc_message.py`, `src/textchat/db/db.py`, `src/textchat/screens/settings.py`, `src/textchat/ircchat.py`, `src/textchat/ui/tabs_and_sidebar.py`)
  - Added Settings controls (persisted in `AppSetting`) to toggle desktop notifications, enable a terminal bell fallback (`bell()`), and configure custom comma-separated highlight keywords matched via `mentions_highlight`.
  - Broadened desktop notifications in `src/textchat/notifications.py` with Linux `notify-send` support alongside macOS `DesktopNotifier`, and wired macOS notification clicks (`on_clicked`) to jump directly to the notifying channel or private-message tab inside TextChat.
- **Chat Behavior, Noise Filtering, Read Marker & Log Backfill** (`src/textchat/irc/channels.py`, `src/textchat/client.py`, `src/textchat/utils/irc_formatting.py`, `src/textchat/ui/tabs_and_sidebar.py`, `src/textchat/commands/dispatcher.py`, `src/textchat/db/db.py`, `src/textchat/screens/settings.py`, `src/textchat/irc.tcss`)
  - Added Settings options to hide routine `JOIN`/`PART`/`QUIT`/`NICK` messages without disrupting roster tracking, choose timestamp formats (`%H:%M`, `%H:%M:%S`, `%I:%M %p`), and backfill up to `500` recent `ChatLogger` lines when opening a channel tab.
  - Added a transient `─── New messages ───` read-marker divider (`.unread-marker`) inserted before the first unread line in background tabs and cleared when switching away, sending, or running `/clear`.
- **Enhanced Spell Check & Personal Dictionary** (`src/textchat/utils/spellcheck.py`, `src/textchat/widgets/input.py`, `src/textchat/db/db.py`, `src/textchat/screens/settings.py`, `src/textchat/ircchat.py`)
  - Added native macOS `NSSpellChecker` suggestion lookup (`guessesForWordRange_...`) alongside LRU-cached single-pass `PythonSpellChecker` lookups, curly apostrophe normalization, hyphenated compound word checking, and possessive handling.
  - Expanded `should_skip_spellcheck` to bypass bare domains, emails, slash paths, `snake_case`, `camelCase`, numeric tokens, ALL-CAPS acronyms, and common IRC terms.
  - Updated `F2` in `ChatInput` to target the word at or immediately before the cursor cleanly without clearing underlines, and added `F3` (`action_ignore_word`) plus Settings `#spellcheck_dictionary` persisted in `AppSetting` (`spellcheck_dictionary`).
- **Keyboard Shortcuts & Slash Commands Guides** (`src/textchat/screens/shortcuts.py`, `src/textchat/screens/settings.py`, `src/textchat/irc.tcss`)
  - Added `KeyboardShortcutsScreen` and `SlashCommandsScreen` (sharing `ReferenceTableScreen`), accessible from `Keyboard shortcuts` (`#view-shortcuts`) and `Slash commands` (`#view-commands`) buttons at the top of Settings.
  - Listed every global, tab, search, chat input, spell check, and modal shortcut alongside every slash command, usage syntax, and description derived from `COMMAND_HELP`.

### Fixes & Stability

- **TLS CA Fallback & Verification Toggle** (`src/textchat/client.py`, `src/textchat/db/base.py`, `src/textchat/db/db.py`, `src/textchat/screens/settings.py`, `src/textchat/ui/connection.py`)
  - Added automatic CA bundle fallback in `_create_tls_context` (`certifi` if installed, plus standard macOS/Linux system root bundles such as `/private/etc/ssl/cert.pem`) when Python's default SSL store has 0 CAs (fixing `CERTIFICATE_VERIFY_FAILED` on `python.org` macOS builds without `Install Certificates.command`).
  - Added a per-profile `Verify TLS certificate` option (`ServerInfo.verify_tls`, default `True`) in Settings for self-signed servers and surfaced actionable `SSLCertVerificationError` disconnect messages.
- **Keepalive & Reconnect UX** (`src/textchat/client.py`, `src/textchat/ui/connection.py`, `src/textchat/screens/irc.py`, `src/textchat/irc.tcss`)
  - Added IRC `PING`/`PONG` keepalive detection (`PING_INTERVAL_SECONDS = 30.0`, `PING_TIMEOUT_SECONDS = 15.0`, `CONNECT_TIMEOUT_SECONDS = 15.0`), clean socket teardown (`_force_close_socket`), and unexpected-disconnect notifications (`_notify_connection_lost`).
  - Added an inline `Reconnect` button (`#reconnect-button`) and `.disconnected` input styling while preserving open tabs across disconnects and reconnects.
- **Settings/Draft Isolation & Status Prefix Handling** (`src/textchat/widgets/input.py`, `src/textchat/utils/irc_message.py`)
  - Centralized status-prefix stripping via `strip_status_prefixes` and ensured Settings screen inputs do not overwrite chat drafts or submit chat messages.

### Architecture & Refactoring

- Split `src/textchat/client.py` into focused IRC mixins under `src/textchat/irc/` (`capabilities.py`, `channels.py`, `commands.py`, `models.py`, `status_replies.py`, `whois.py`).
- Split `src/textchat/ircchat.py` into focused UI/command mixins and helpers (`src/textchat/commands/dispatcher.py`, `src/textchat/ui/connection.py`, `src/textchat/ui/search.py`, `src/textchat/ui/tabs_and_sidebar.py`, `src/textchat/utils/irc_formatting.py`, `src/textchat/utils/irc_message.py`).
- Updated `src/textchat/irc.tcss` with styles for `#input-bar`, `#reconnect-button`, `#search-bar`, `#topic-row`, `#edit-topic-button`, `#topic-dialog`, `#logging-directory-row`, `#dir-picker-dialog`, `#channel-list-dialog`, `#shortcuts-dialog`, `#commands-dialog`, and `#whois-mod-actions`.

### Tooling & Tests

- Added an `install` target in `Makefile`.
- Updated `tests/test_logging.py` and added 17 new test modules (`tests/test_delete_server.py`, `tests/test_input_history_and_search.py`, `tests/test_ircv3.py`, `tests/test_keyboard_shortcuts.py`, `tests/test_messages_and_modes.py`, `tests/test_phase1_commands_and_ignore.py`, `tests/test_phase2_navigation_and_modals.py`, `tests/test_phase3_notifications_and_history.py`, `tests/test_reconnect.py`, `tests/test_scrollback_cap.py`, `tests/test_server_status_and_replies.py`, `tests/test_settings_drafts.py`, `tests/test_slash_commands.py`, `tests/test_spellcheck.py`, `tests/test_tls_verification.py`, `tests/test_topic_editing.py`, `tests/test_user_list_sorting.py`).
