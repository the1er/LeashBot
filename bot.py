"""
Leashbot - a Discord bot where wild animals spawn in a channel and players race to catch them.

Every animal type (dog, cat, ...) is a "species" in the SPECIES list below, with its own
catch word ("woof" for dogs). Type the catch word when an animal appears to catch it.
"""

import asyncio
import io
import logging
import os
import random
import sqlite3
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from cards import DEFAULT_THEME, THEME_LOOKUP, THEMES, ProfileData, render_profile, render_rank, voice_text

load_dotenv()

TOKEN = (os.getenv("DISCORD_TOKEN") or "").strip().strip('"').strip("'").strip()
if TOKEN.startswith("DISCORD_TOKEN="):  # pasted the whole line as the value
    TOKEN = TOKEN.split("=", 1)[1].strip().strip('"').strip("'")
DB_PATH = os.getenv("DB_PATH", "dogbot.db")  # old name kept on purpose: renaming it would start an empty database
MIN_SPAWN_SECONDS = int(os.getenv("MIN_SPAWN_SECONDS", "120"))
MAX_SPAWN_SECONDS = int(os.getenv("MAX_SPAWN_SECONDS", "600"))
DEV_GUILD_ID = os.getenv("DEV_GUILD_ID")  # optional: makes slash commands appear instantly in one server

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("leashbot")


# --------------------------------------------------------------------------- #
# Rarity tiers (shared by every species)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Tier:
    label: str
    weight: int   # relative spawn chance (all weights add up to 1000)
    points: int   # catch score (the /leaderboard "Catches" board)
    color: int    # embed colour
    icon: str     # shown next to the tier name
    xp: int       # level XP for catching one


TIERS = [
    Tier("Common",     450, 1,    0x9E9E9E, "⚪", 10),
    Tier("Uncommon",   250, 2,    0x8BC34A, "🟢", 15),
    Tier("Rare",       150, 5,    0x4CAF50, "🔵", 25),
    Tier("Super Rare",  80, 10,   0x03A9F4, "💠", 35),
    Tier("Epic",        40, 25,   0x3F51B5, "🟣", 50),
    Tier("Mythic",      18, 50,   0x9C27B0, "🔮", 75),
    Tier("Legendary",    8, 100,  0xFFC107, "🌟", 100),
    Tier("Rainbow",      3, 250,  0xFF4081, "🌈", 150),
    Tier("Cosmic",       1, 1000, 0x1A237E, "🌌", 250),
]
TOTAL_WEIGHT = sum(t.weight for t in TIERS)
HYPE_TIER = 6  # Legendary and rarer get a special spawn announcement


@dataclass(frozen=True)
class Rarity:
    species: str  # key of the species this rarity belongs to, e.g. "dog"
    name: str
    emoji: str
    weight: int
    points: int
    color: int
    tier_index: int  # position in TIERS (0 = Common, 8 = Cosmic)

    @property
    def tier(self) -> Tier:
        return TIERS[self.tier_index]


@dataclass(frozen=True)
class Species:
    key: str          # stored in the database, never change it once players have catches
    name: str         # "Dog"
    plural: str       # "dogs"
    emoji: str
    catch_word: str   # what players type to catch it
    rarities: tuple[Rarity, ...]


def make_species(key, name, plural, emoji, catch_word, rarity_names):
    """rarity_names: 9 (name, emoji) pairs, from the Common tier to the Cosmic tier."""
    assert len(rarity_names) == len(TIERS), f"{key} needs exactly {len(TIERS)} rarities"
    rarities = tuple(
        Rarity(key, rname, remoji, tier.weight, tier.points, tier.color, i)
        for i, ((rname, remoji), tier) in enumerate(zip(rarity_names, TIERS))
    )
    return Species(key, name, plural, emoji, catch_word.lower(), rarities)


# --------------------------------------------------------------------------- #
# Species - add a new animal by adding an entry here (see docs/HOW-IT-WORKS.md)
# --------------------------------------------------------------------------- #
SPECIES_LIST = [
    make_species("dog", "Dog", "dogs", "🐶", os.getenv("CATCH_WORD", "woof"), [
        ("Mutt", "🐕"), ("Puppy", "🐶"), ("Good Boy", "🦮"), ("Fluffy", "🐩"), ("Husky", "🐺"),
        ("Sparkle Shiba", "✨"), ("Royal Corgi", "👑"), ("Rainbow Doggo", "🌈"), ("Cosmic Hound", "🌌"),
    ]),
]
SPECIES = {s.key: s for s in SPECIES_LIST}
RARITY_LOOKUP = {(r.species, r.name): r for s in SPECIES_LIST for r in s.rarities}
DEX_TOTAL = len(RARITY_LOOKUP)


def roll_species() -> Species:
    return random.choice(SPECIES_LIST)


def roll_rarity(species: Species) -> Rarity:
    return random.choices(species.rarities, weights=[r.weight for r in species.rarities], k=1)[0]


# --------------------------------------------------------------------------- #
# Points system: settings each server can change with /points config
# (these points are separate from the points you get for catching animals)
# --------------------------------------------------------------------------- #
@dataclass
class PointsConfig:
    name: str = "points"          # what the points are called, e.g. "karma", "coins", "rep"
    emoji: str = "⭐"             # shown next to amounts, and the reaction that gives a point
    daily_limit: int = 5          # how many points one person can give per day (UTC)
    cooldown_sec: int = 3600      # wait before giving to the same person again
    giver_role_id: int | None = None  # if set, only this role (and admins) can give points
    reactions_on: bool = True     # reacting with the emoji gives the message's author 1 point

    def fmt(self, amount: int) -> str:
        return f"**{amount}** {self.emoji} {self.name}"


# --------------------------------------------------------------------------- #
# Levels: everyone earns XP in a server and levels up
# --------------------------------------------------------------------------- #
CHAT_XP = (15, 25)        # random XP for a chat message...
CHAT_XP_COOLDOWN = 60     # ...at most once a minute per person, so spamming doesn't help
XP_PER_POINT = 10         # XP for every point someone gives you (/points give or a reaction)
# Catching gives the XP of the animal's tier (see TIERS: 10 for Common up to 250 for Cosmic)


def utc_today() -> date:
    """Activity is counted per day in UTC (the same day for everyone, wherever they live)."""
    return datetime.now(timezone.utc).date()


def short_date(d: date) -> str:
    return f"{d:%b} {d.day}"  # "Nov 5" (works on Windows too, unlike %-d)


def xp_to_next(level: int) -> int:
    """XP needed to go from `level` to `level + 1`. Level 1 takes 100 XP, level 10 takes 1,100, level 30 takes 6,100."""
    return 5 * level * level + 50 * level + 100


def total_xp_for(level: int) -> int:
    return sum(xp_to_next(n) for n in range(level))


def level_info(xp: int) -> tuple[int, int, int]:
    """Total XP -> (level, XP into this level, XP this level needs)."""
    level = 0
    while xp >= xp_to_next(level):
        xp -= xp_to_next(level)
        level += 1
    return level, xp, xp_to_next(level)


@dataclass
class LevelConfig:
    chat_xp: bool = True               # earn XP by chatting
    announce: str = "here"             # level-up messages: "here" (where it happened), "channel" or "off"
    announce_channel_id: int | None = None


# --------------------------------------------------------------------------- #
# Profiles: what people can customize with /customize
# --------------------------------------------------------------------------- #
DEFAULT_ACCENT = 0xFF9F43
NAMED_COLORS = {
    "Leash Orange": 0xFF9F43, "Sky Blue": 0x54A0FF, "Mint": 0x1DD1A1, "Rose": 0xFF6B9A,
    "Lavender": 0xA29BFE, "Gold": 0xFECA57, "Crimson": 0xEE5253, "Lime": 0xA3E635,
    "Teal": 0x14B8A6, "Snow": 0xF5F6FA,
}
BIO_MAX = 150


@dataclass
class Profile:
    bio: str = ""
    color: int = DEFAULT_ACCENT
    theme: str = DEFAULT_THEME
    fav_species: str | None = None
    fav_rarity: str | None = None

    @property
    def favorite(self) -> "Rarity | None":
        return RARITY_LOOKUP.get((self.fav_species, self.fav_rarity))


# --------------------------------------------------------------------------- #
# Database (SQLite)
# --------------------------------------------------------------------------- #
class Database:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self._migrate_add_species()
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS guild_config (
                guild_id   INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS catches (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                species  TEXT    NOT NULL,
                rarity   TEXT    NOT NULL,
                count    INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, species, rarity)
            );
            CREATE TABLE IF NOT EXISTS player_stats (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                fastest  REAL,
                PRIMARY KEY (guild_id, user_id)
            );

            -- points system (separate from catch points)
            CREATE TABLE IF NOT EXISTS points_config (
                guild_id      INTEGER PRIMARY KEY,
                name          TEXT,
                emoji         TEXT,
                daily_limit   INTEGER,
                cooldown_sec  INTEGER,
                giver_role_id INTEGER,
                reactions_on  INTEGER
            );
            CREATE TABLE IF NOT EXISTS points_balances (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                points   INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS points_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                from_id    INTEGER NOT NULL,
                to_id      INTEGER NOT NULL,
                amount     INTEGER NOT NULL,
                kind       TEXT    NOT NULL,   -- 'give', 'react' or 'admin'
                reason     TEXT,
                created_at REAL    NOT NULL
            );
            CREATE INDEX IF NOT EXISTS points_log_guild_time ON points_log (guild_id, created_at);
            CREATE TABLE IF NOT EXISTS points_reward_roles (
                guild_id  INTEGER NOT NULL,
                role_id   INTEGER NOT NULL,
                threshold INTEGER NOT NULL,
                PRIMARY KEY (guild_id, role_id)
            );

            -- levels and profiles
            CREATE TABLE IF NOT EXISTS levels (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                xp       INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS level_config (
                guild_id            INTEGER PRIMARY KEY,
                chat_xp             INTEGER,
                announce            TEXT,
                announce_channel_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS level_reward_roles (
                guild_id INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                level    INTEGER NOT NULL,
                PRIMARY KEY (guild_id, role_id)
            );
            -- activity: counts only (never message text), one row per person per day (UTC)
            CREATE TABLE IF NOT EXISTS activity (
                guild_id      INTEGER NOT NULL,
                user_id       INTEGER NOT NULL,
                day           TEXT    NOT NULL,   -- e.g. 2026-12-04
                messages      INTEGER NOT NULL DEFAULT 0,
                voice_seconds INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, day)
            );
            CREATE INDEX IF NOT EXISTS activity_guild_day ON activity (guild_id, day);
            CREATE TABLE IF NOT EXISTS profiles (
                guild_id    INTEGER NOT NULL,
                user_id     INTEGER NOT NULL,
                bio         TEXT,
                color       INTEGER,
                theme       TEXT,
                fav_species TEXT,
                fav_rarity  TEXT,
                PRIMARY KEY (guild_id, user_id)
            );
            """
        )
        self.conn.commit()

    def _migrate_add_species(self):
        """Old databases (dogs only) have no species column: rebuild the table and mark every catch as a dog."""
        cols = [r["name"] for r in self.conn.execute("PRAGMA table_info(catches)")]
        if not cols or "species" in cols:
            return
        log.info("Upgrading database: adding a species column to catches (existing catches become dogs)")
        self.conn.executescript(
            """
            BEGIN;
            ALTER TABLE catches RENAME TO catches_old;
            CREATE TABLE catches (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                species  TEXT    NOT NULL,
                rarity   TEXT    NOT NULL,
                count    INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, species, rarity)
            );
            INSERT INTO catches (guild_id, user_id, species, rarity, count)
                SELECT guild_id, user_id, 'dog', rarity, count FROM catches_old;
            DROP TABLE catches_old;
            COMMIT;
            """
        )

    # config
    def set_channel(self, guild_id: int, channel_id: int):
        self.conn.execute(
            "INSERT INTO guild_config (guild_id, channel_id) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id",
            (guild_id, channel_id),
        )
        self.conn.commit()

    def remove_channel(self, guild_id: int):
        self.conn.execute("DELETE FROM guild_config WHERE guild_id = ?", (guild_id,))
        self.conn.commit()

    def all_channels(self) -> list[tuple[int, int]]:
        return [(r["guild_id"], r["channel_id"]) for r in self.conn.execute("SELECT * FROM guild_config")]

    # catches
    def add_catch(self, guild_id: int, user_id: int, rarity: Rarity, seconds: float):
        self.conn.execute(
            "INSERT INTO catches (guild_id, user_id, species, rarity, count) VALUES (?, ?, ?, ?, 1) "
            "ON CONFLICT(guild_id, user_id, species, rarity) DO UPDATE SET count = count + 1",
            (guild_id, user_id, rarity.species, rarity.name),
        )
        self.conn.execute(
            "INSERT INTO player_stats (guild_id, user_id, fastest) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET fastest = MIN(COALESCE(fastest, excluded.fastest), excluded.fastest)",
            (guild_id, user_id, seconds),
        )
        self.conn.commit()

    def collection(self, guild_id: int, user_id: int) -> dict[tuple[str, str], int]:
        """Returns {(species, rarity): count} for one player."""
        rows = self.conn.execute(
            "SELECT species, rarity, count FROM catches WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )
        return {(r["species"], r["rarity"]): r["count"] for r in rows}

    def fastest(self, guild_id: int, user_id: int) -> float | None:
        row = self.conn.execute(
            "SELECT fastest FROM player_stats WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ).fetchone()
        return row["fastest"] if row else None

    def leaderboard(self, guild_id: int) -> list[tuple[int, int, int]]:
        """Returns (user_id, points, total_animals) sorted by points."""
        totals: dict[int, list[int]] = {}
        for r in self.conn.execute(
            "SELECT user_id, species, rarity, count FROM catches WHERE guild_id = ?", (guild_id,)
        ):
            rarity = RARITY_LOOKUP.get((r["species"], r["rarity"]))
            if not rarity:
                continue
            entry = totals.setdefault(r["user_id"], [0, 0])
            entry[0] += rarity.points * r["count"]
            entry[1] += r["count"]
        return sorted(((uid, p, n) for uid, (p, n) in totals.items()), key=lambda x: x[1], reverse=True)

    # points system
    def points_config(self, guild_id: int) -> "PointsConfig":
        row = self.conn.execute("SELECT * FROM points_config WHERE guild_id = ?", (guild_id,)).fetchone()
        cfg = PointsConfig()
        if row:
            for field in PointsConfig.__dataclass_fields__:
                if row[field] is not None:
                    setattr(cfg, field, bool(row[field]) if field == "reactions_on" else row[field])
        return cfg

    def set_points_config(self, guild_id: int, **changes):
        """Saves only the settings passed in, e.g. set_points_config(gid, name="karma")."""
        self.conn.execute("INSERT OR IGNORE INTO points_config (guild_id) VALUES (?)", (guild_id,))
        for field, value in changes.items():
            assert field in PointsConfig.__dataclass_fields__
            self.conn.execute(f"UPDATE points_config SET {field} = ? WHERE guild_id = ?", (value, guild_id))
        self.conn.commit()

    def points_balance(self, guild_id: int, user_id: int) -> int:
        row = self.conn.execute(
            "SELECT points FROM points_balances WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ).fetchone()
        return row["points"] if row else 0

    def change_points(self, guild_id: int, from_id: int, to_id: int, amount: int, kind: str, reason: str | None) -> tuple[int, int]:
        """Adds (or with a negative amount, removes) points. Balances never go below 0.
        Returns (amount actually changed, new balance)."""
        old = self.points_balance(guild_id, to_id)
        new = max(0, old + amount)
        changed = new - old
        self.conn.execute(
            "INSERT INTO points_balances (guild_id, user_id, points) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET points = excluded.points",
            (guild_id, to_id, new),
        )
        self.conn.execute(
            "INSERT INTO points_log (guild_id, from_id, to_id, amount, kind, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (guild_id, from_id, to_id, changed, kind, reason, time.time()),
        )
        self.conn.commit()
        return changed, new

    def points_given_since(self, guild_id: int, user_id: int, since: float) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total FROM points_log "
            "WHERE guild_id = ? AND from_id = ? AND kind IN ('give', 'react') AND created_at >= ?",
            (guild_id, user_id, since),
        ).fetchone()
        return row["total"]

    def last_points_give(self, guild_id: int, from_id: int, to_id: int) -> float | None:
        row = self.conn.execute(
            "SELECT MAX(created_at) AS t FROM points_log "
            "WHERE guild_id = ? AND from_id = ? AND to_id = ? AND kind IN ('give', 'react')",
            (guild_id, from_id, to_id),
        ).fetchone()
        return row["t"]

    def points_leaderboard(self, guild_id: int, since: float | None = None) -> list[tuple[int, int]]:
        """(user_id, points). Without `since`: current balances. With it: points received since then."""
        if since is None:
            rows = self.conn.execute(
                "SELECT user_id, points AS total FROM points_balances WHERE guild_id = ? AND points > 0 "
                "ORDER BY points DESC LIMIT 10", (guild_id,)
            )
        else:
            rows = self.conn.execute(
                "SELECT to_id AS user_id, SUM(amount) AS total FROM points_log WHERE guild_id = ? AND created_at >= ? "
                "GROUP BY to_id HAVING total > 0 ORDER BY total DESC LIMIT 10", (guild_id, since)
            )
        return [(r["user_id"], r["total"]) for r in rows]

    def points_history(self, guild_id: int, user_id: int, limit: int = 10) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM points_log WHERE guild_id = ? AND (from_id = ? OR to_id = ?) AND amount != 0 "
            "ORDER BY created_at DESC LIMIT ?", (guild_id, user_id, user_id, limit)
        ).fetchall()

    def set_reward_role(self, guild_id: int, role_id: int, threshold: int):
        self.conn.execute(
            "INSERT INTO points_reward_roles (guild_id, role_id, threshold) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, role_id) DO UPDATE SET threshold = excluded.threshold",
            (guild_id, role_id, threshold),
        )
        self.conn.commit()

    def remove_reward_role(self, guild_id: int, role_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM points_reward_roles WHERE guild_id = ? AND role_id = ?", (guild_id, role_id))
        self.conn.commit()
        return cur.rowcount > 0

    def reward_roles(self, guild_id: int) -> list[tuple[int, int]]:
        """(role_id, threshold), lowest threshold first."""
        rows = self.conn.execute(
            "SELECT role_id, threshold FROM points_reward_roles WHERE guild_id = ? ORDER BY threshold", (guild_id,)
        )
        return [(r["role_id"], r["threshold"]) for r in rows]

    def points_rank(self, guild_id: int, user_id: int) -> int | None:
        points = self.points_balance(guild_id, user_id)
        if points <= 0:
            return None
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM points_balances WHERE guild_id = ? AND points > ?", (guild_id, points)
        ).fetchone()
        return row["n"] + 1

    # catches: extra lookups for the nicer layouts
    def catch_count(self, guild_id: int, user_id: int, rarity: Rarity) -> int:
        row = self.conn.execute(
            "SELECT count FROM catches WHERE guild_id = ? AND user_id = ? AND species = ? AND rarity = ?",
            (guild_id, user_id, rarity.species, rarity.name),
        ).fetchone()
        return row["count"] if row else 0

    def catch_rank(self, guild_id: int, user_id: int) -> int | None:
        for i, (uid, _, _) in enumerate(self.leaderboard(guild_id)):
            if uid == user_id:
                return i + 1
        return None

    # levels
    def xp(self, guild_id: int, user_id: int) -> int:
        row = self.conn.execute("SELECT xp FROM levels WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
        return row["xp"] if row else 0

    def add_xp(self, guild_id: int, user_id: int, amount: int) -> tuple[int, int]:
        """Returns (old total XP, new total XP)."""
        old = self.xp(guild_id, user_id)
        new = max(0, old + amount)
        self.conn.execute(
            "INSERT INTO levels (guild_id, user_id, xp) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET xp = excluded.xp",
            (guild_id, user_id, new),
        )
        self.conn.commit()
        return old, new

    def level_rank(self, guild_id: int, user_id: int) -> int | None:
        xp = self.xp(guild_id, user_id)
        if xp <= 0:
            return None
        row = self.conn.execute("SELECT COUNT(*) AS n FROM levels WHERE guild_id = ? AND xp > ?", (guild_id, xp)).fetchone()
        return row["n"] + 1

    def level_leaderboard(self, guild_id: int) -> list[tuple[int, int]]:
        """(user_id, total XP), top 10."""
        rows = self.conn.execute(
            "SELECT user_id, xp FROM levels WHERE guild_id = ? AND xp > 0 ORDER BY xp DESC LIMIT 10", (guild_id,)
        )
        return [(r["user_id"], r["xp"]) for r in rows]

    def level_config(self, guild_id: int) -> LevelConfig:
        row = self.conn.execute("SELECT * FROM level_config WHERE guild_id = ?", (guild_id,)).fetchone()
        cfg = LevelConfig()
        if row:
            if row["chat_xp"] is not None:
                cfg.chat_xp = bool(row["chat_xp"])
            if row["announce"]:
                cfg.announce = row["announce"]
            cfg.announce_channel_id = row["announce_channel_id"]
        return cfg

    def set_level_config(self, guild_id: int, **changes):
        self.conn.execute("INSERT OR IGNORE INTO level_config (guild_id) VALUES (?)", (guild_id,))
        for field, value in changes.items():
            assert field in LevelConfig.__dataclass_fields__
            self.conn.execute(f"UPDATE level_config SET {field} = ? WHERE guild_id = ?", (value, guild_id))
        self.conn.commit()

    def set_level_reward(self, guild_id: int, role_id: int, level: int):
        self.conn.execute(
            "INSERT INTO level_reward_roles (guild_id, role_id, level) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, role_id) DO UPDATE SET level = excluded.level",
            (guild_id, role_id, level),
        )
        self.conn.commit()

    def remove_level_reward(self, guild_id: int, role_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM level_reward_roles WHERE guild_id = ? AND role_id = ?", (guild_id, role_id))
        self.conn.commit()
        return cur.rowcount > 0

    def level_rewards(self, guild_id: int) -> list[tuple[int, int]]:
        """(role_id, level), lowest level first."""
        rows = self.conn.execute(
            "SELECT role_id, level FROM level_reward_roles WHERE guild_id = ? ORDER BY level", (guild_id,)
        )
        return [(r["role_id"], r["level"]) for r in rows]

    # activity
    def add_activity(self, guild_id: int, user_id: int, messages: int = 0, voice_seconds: int = 0):
        self.conn.execute(
            "INSERT INTO activity (guild_id, user_id, day, messages, voice_seconds) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id, day) DO UPDATE SET "
            "messages = messages + excluded.messages, voice_seconds = voice_seconds + excluded.voice_seconds",
            (guild_id, user_id, utc_today().isoformat(), messages, voice_seconds),
        )
        self.conn.commit()

    def activity_totals(self, guild_id: int, user_id: int) -> tuple[int, int]:
        """All-time (messages, voice seconds)."""
        row = self.conn.execute(
            "SELECT COALESCE(SUM(messages), 0) AS m, COALESCE(SUM(voice_seconds), 0) AS v FROM activity "
            "WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ).fetchone()
        return row["m"], row["v"]

    def activity_daily(self, guild_id: int, user_id: int, days: int = 30) -> list[int]:
        """Messages per day for the last `days` days (oldest first, today last)."""
        start = utc_today() - timedelta(days=days - 1)
        rows = self.conn.execute(
            "SELECT day, messages FROM activity WHERE guild_id = ? AND user_id = ? AND day >= ?",
            (guild_id, user_id, start.isoformat()),
        )
        per_day = {r["day"]: r["messages"] for r in rows}
        return [per_day.get((start + timedelta(days=i)).isoformat(), 0) for i in range(days)]

    def activity_streak(self, guild_id: int, user_id: int) -> int:
        """Days in a row with at least one message or some voice time, ending today (or yesterday)."""
        rows = self.conn.execute(
            "SELECT day FROM activity WHERE guild_id = ? AND user_id = ? AND (messages > 0 OR voice_seconds > 0) "
            "ORDER BY day DESC LIMIT 400", (guild_id, user_id)
        )
        days = {r["day"] for r in rows}
        day = utc_today()
        if day.isoformat() not in days:
            day -= timedelta(days=1)  # today isn't over yet: a streak still counts if you were active yesterday
        streak = 0
        while day.isoformat() in days:
            streak += 1
            day -= timedelta(days=1)
        return streak

    def activity_leaderboard(self, guild_id: int, column: str, days: int) -> list[tuple[int, int]]:
        """(user_id, total) for 'messages' or 'voice_seconds' over the last `days` days, top 10."""
        assert column in ("messages", "voice_seconds")
        since = (utc_today() - timedelta(days=days - 1)).isoformat()
        rows = self.conn.execute(
            f"SELECT user_id, SUM({column}) AS total FROM activity WHERE guild_id = ? AND day >= ? "
            "GROUP BY user_id HAVING total > 0 ORDER BY total DESC LIMIT 10", (guild_id, since)
        )
        return [(r["user_id"], r["total"]) for r in rows]

    def activity_rank(self, guild_id: int, user_id: int, column: str, days: int) -> tuple[int | None, int]:
        """(rank or None, own total) on an activity board."""
        assert column in ("messages", "voice_seconds")
        since = (utc_today() - timedelta(days=days - 1)).isoformat()
        totals = self.conn.execute(
            f"SELECT user_id, SUM({column}) AS total FROM activity WHERE guild_id = ? AND day >= ? GROUP BY user_id",
            (guild_id, since),
        ).fetchall()
        mine = next((r["total"] for r in totals if r["user_id"] == user_id), 0)
        if not mine:
            return None, 0
        return sum(1 for r in totals if r["total"] > mine) + 1, mine

    def server_activity(self, guild_id: int, days: int) -> dict:
        since = (utc_today() - timedelta(days=days - 1)).isoformat()
        row = self.conn.execute(
            "SELECT COALESCE(SUM(messages), 0) AS m, COALESCE(SUM(voice_seconds), 0) AS v, "
            "COUNT(DISTINCT user_id) AS people FROM activity WHERE guild_id = ? AND day >= ?", (guild_id, since)
        ).fetchone()
        busiest = self.conn.execute(
            "SELECT day, SUM(messages) AS m FROM activity WHERE guild_id = ? AND day >= ? "
            "GROUP BY day ORDER BY m DESC LIMIT 1", (guild_id, since)
        ).fetchone()
        return {"messages": row["m"], "voice": row["v"], "people": row["people"],
                "busiest": (busiest["day"], busiest["m"]) if busiest and busiest["m"] else None}

    # profiles
    def profile(self, guild_id: int, user_id: int) -> Profile:
        row = self.conn.execute("SELECT * FROM profiles WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)).fetchone()
        prof = Profile()
        if row:
            for field in Profile.__dataclass_fields__:
                if row[field] is not None:
                    setattr(prof, field, row[field])
        return prof

    def set_profile(self, guild_id: int, user_id: int, **changes):
        self.conn.execute("INSERT OR IGNORE INTO profiles (guild_id, user_id) VALUES (?, ?)", (guild_id, user_id))
        for field, value in changes.items():
            assert field in Profile.__dataclass_fields__
            self.conn.execute(f"UPDATE profiles SET {field} = ? WHERE guild_id = ? AND user_id = ?", (value, guild_id, user_id))
        self.conn.commit()


# --------------------------------------------------------------------------- #
# Bot
# --------------------------------------------------------------------------- #
@dataclass
class ActiveSpawn:
    rarity: Rarity
    spawned_at: float
    message: discord.Message


class LeashBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True  # needed to read "woof" (enable it in the Developer Portal!)
        super().__init__(command_prefix="!", intents=intents)
        self.db = Database(DB_PATH)
        self.active: dict[int, ActiveSpawn] = {}   # channel_id -> spawn waiting to be caught
        self.next_spawn: dict[int, float] = {}     # channel_id -> unix time of next spawn
        self.http_session: aiohttp.ClientSession | None = None
        self.last_chat_xp: dict[tuple[int, int], float] = {}  # (guild, user) -> last time chat gave XP
        self.voice_since: dict[tuple[int, int], float] = {}   # (guild, user) -> when we last counted their voice time

    async def setup_hook(self):
        self.http_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5))
        if DEV_GUILD_ID:
            guild = discord.Object(id=int(DEV_GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("Synced commands to dev guild %s", DEV_GUILD_ID)
        else:
            await self.tree.sync()
            log.info("Synced global commands (can take a while to show up the first time)")
        self.spawn_loop.start()
        self.voice_loop.start()

    async def close(self):
        self.save_voice_time()
        if self.http_session:
            await self.http_session.close()
        await super().close()

    def schedule_next(self, channel_id: int, soon: bool = False):
        delay = random.randint(10, 30) if soon else random.randint(MIN_SPAWN_SECONDS, MAX_SPAWN_SECONDS)
        self.next_spawn[channel_id] = time.time() + delay

    async def random_image(self, species: Species) -> str | None:
        """Grabs a random real photo for a species. Returns None if there's no photo source or it fails."""
        if species.key != "dog":
            return None  # only dogs have a photo source so far
        try:
            async with self.http_session.get("https://dog.ceo/api/breeds/image/random") as resp:
                data = await resp.json()
                return data.get("message") if data.get("status") == "success" else None
        except Exception as e:  # network hiccups shouldn't stop spawns
            log.warning("Dog image fetch failed: %s", e)
            return None

    async def spawn_animal(self, channel: discord.TextChannel, rarity: Rarity | None = None):
        rarity = rarity or roll_rarity(roll_species())
        species = SPECIES[rarity.species]
        tier = rarity.tier
        hype = f"🚨 **{tier.label.upper()} ALERT!** 🚨\n" if rarity.tier_index >= HYPE_TIER else ""
        embed = discord.Embed(
            title=f"{rarity.emoji} A wild {rarity.name} appeared!",
            description=f"{hype}Quick, type **`{species.catch_word}`** to catch it!",
            color=rarity.color,
        )
        embed.set_author(name=f"{species.emoji} Wild {species.name}  ·  {tier.icon} {tier.label}")
        embed.set_footer(text=f"{rarity.weight / TOTAL_WEIGHT:.1%} chance  ·  worth {rarity.points} score and {tier.xp} XP")
        image = await self.random_image(species)
        if image:
            embed.set_image(url=image)
        msg = await channel.send(embed=embed)
        self.active[channel.id] = ActiveSpawn(rarity, time.time(), msg)
        log.info("Spawned %s in #%s (%s)", rarity.name, channel.name, channel.guild.name)

    @tasks.loop(seconds=15)
    async def spawn_loop(self):
        now = time.time()
        for _guild_id, channel_id in self.db.all_channels():
            if channel_id in self.active:
                continue  # previous animal not caught yet
            if channel_id not in self.next_spawn:
                self.schedule_next(channel_id)
                continue
            if now < self.next_spawn[channel_id]:
                continue
            channel = self.get_channel(channel_id)
            if not isinstance(channel, discord.TextChannel):
                continue
            try:
                await self.spawn_animal(channel)
            except discord.Forbidden:
                log.warning("No permission to send in channel %s", channel_id)
                self.schedule_next(channel_id)
            except Exception:
                log.exception("Spawn failed in channel %s", channel_id)
                self.schedule_next(channel_id)

    @spawn_loop.before_loop
    async def before_spawn_loop(self):
        await self.wait_until_ready()

    async def on_ready(self):
        log.info("Logged in as %s (in %d servers)", self.user, len(self.guilds))
        # people who were already in voice when the bot (re)started
        for guild in self.guilds:
            for channel in guild.voice_channels + guild.stage_channels:
                if channel == guild.afk_channel:
                    continue
                for member in channel.members:
                    if not member.bot:
                        self.voice_since.setdefault((guild.id, member.id), time.time())

    # ----- activity: voice time ----- #
    def save_voice_time(self, only: tuple[int, int] | None = None, stop: bool = False):
        """Adds the voice time since we last counted it. `stop` ends the session (they left voice)."""
        now = time.time()
        for key in [only] if only else list(self.voice_since):
            started = self.voice_since.get(key)
            if started is None:
                continue
            seconds = int(now - started)
            if seconds > 0:
                self.db.add_activity(key[0], key[1], voice_seconds=seconds)
            if stop:
                self.voice_since.pop(key, None)
            else:
                self.voice_since[key] = now

    @tasks.loop(minutes=5)
    async def voice_loop(self):
        """Saves voice time every 5 minutes, so a restart loses at most 5 minutes of it."""
        self.save_voice_time()

    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if member.bot:
            return
        key = (member.guild.id, member.id)
        afk = member.guild.afk_channel
        in_voice = after.channel is not None and after.channel != afk
        if in_voice and key not in self.voice_since:
            self.voice_since[key] = time.time()               # joined voice
        elif not in_voice and key in self.voice_since:
            self.save_voice_time(only=key, stop=True)          # left voice (or went AFK)

    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        self.db.add_activity(message.guild.id, message.author.id, messages=1)
        spawn = self.active.get(message.channel.id)
        if spawn and message.content.strip().lower() == SPECIES[spawn.rarity.species].catch_word:
            # remove it before any await, so only the first person wins
            self.active.pop(message.channel.id, None)
            await self.handle_catch(message, spawn)
        elif self.db.level_config(message.guild.id).chat_xp:
            last = self.last_chat_xp.get((message.guild.id, message.author.id), 0)
            if time.time() - last >= CHAT_XP_COOLDOWN:
                self.last_chat_xp[(message.guild.id, message.author.id)] = time.time()
                await self.grant_xp(message.guild, message.author.id, random.randint(*CHAT_XP), message.channel)
        await self.process_commands(message)

    async def handle_catch(self, message: discord.Message, spawn: ActiveSpawn):
        rarity, tier, user = spawn.rarity, spawn.rarity.tier, message.author
        seconds = time.time() - spawn.spawned_at
        is_new = self.db.catch_count(message.guild.id, user.id, rarity) == 0
        self.db.add_catch(message.guild.id, user.id, rarity, seconds)
        self.schedule_next(message.channel.id)
        owned = self.db.catch_count(message.guild.id, user.id, rarity)
        found = len(self.db.collection(message.guild.id, user.id))

        caught = discord.Embed(
            title=f"{rarity.emoji} {rarity.name} caught!",
            description=f"{user.mention} caught it in **{seconds:.2f}s**" + ("  ·  🆕 **New to their Dex!**" if is_new else ""),
            color=rarity.color,
        )
        caught.set_author(name=f"{SPECIES[rarity.species].emoji} {SPECIES[rarity.species].name}  ·  {tier.icon} {tier.label}")
        caught.add_field(name="Score", value=f"+{rarity.points}")
        caught.add_field(name="XP", value=f"+{tier.xp}")
        caught.add_field(name="Dex", value=f"{found}/{DEX_TOTAL}")
        caught.set_footer(text=f"{user.display_name} now has {owned}× {rarity.name}", icon_url=user.display_avatar.url)
        if spawn.message.embeds and spawn.message.embeds[0].image:
            caught.set_thumbnail(url=spawn.message.embeds[0].image.url)
        try:
            await spawn.message.edit(embed=caught)
        except discord.HTTPException:
            pass
        await message.reply(
            f"🎉 **{rarity.name}** {rarity.emoji} caught in **{seconds:.2f}s**  ·  +{rarity.points} score  ·  +{tier.xp} XP"
            + ("  ·  🆕 New!" if is_new else ""),
            mention_author=False,
        )
        await self.grant_xp(message.guild, user.id, tier.xp, message.channel)

    # ----- roles ----- #
    async def give_roles(self, guild: discord.Guild, user_id: int, role_ids: list[int], reason: str) -> list[discord.Role]:
        """Gives the roles the member doesn't have yet. Returns the ones that were new.
        Roles are never taken away automatically, so a role an admin gave by hand stays."""
        wanted = [r for r in (guild.get_role(rid) for rid in role_ids) if r]
        if not wanted:
            return []
        try:
            member = guild.get_member(user_id) or await guild.fetch_member(user_id)
        except discord.HTTPException:
            return []
        new = [r for r in wanted if r not in member.roles]
        if new:
            try:
                await member.add_roles(*new, reason=reason)
            except discord.Forbidden:
                log.warning("Missing Manage Roles (or the role is above mine) in %s", guild.name)
                return []
        return new

    async def update_reward_roles(self, guild: discord.Guild, user_id: int, balance: int) -> list[discord.Role]:
        """Points reward roles."""
        ids = [rid for rid, threshold in self.db.reward_roles(guild.id) if balance >= threshold]
        return await self.give_roles(guild, user_id, ids, f"Reached {balance} points")

    # ----- levels ----- #
    async def grant_xp(self, guild: discord.Guild, user_id: int, amount: int, channel: discord.abc.Messageable | None):
        """Adds XP; on a level-up, hands out level roles and posts the level-up card."""
        old, new = self.db.add_xp(guild.id, user_id, amount)
        old_level, new_level = level_info(old)[0], level_info(new)[0]
        if new_level <= old_level:
            return
        role_ids = [rid for rid, lvl in self.db.level_rewards(guild.id) if new_level >= lvl]
        new_roles = await self.give_roles(guild, user_id, role_ids, f"Reached level {new_level}")
        cfg = self.db.level_config(guild.id)
        if cfg.announce == "off":
            return
        if cfg.announce == "channel" and cfg.announce_channel_id:
            channel = guild.get_channel(cfg.announce_channel_id) or channel
        if channel is None:
            return
        member = guild.get_member(user_id)
        prof = self.db.profile(guild.id, user_id)
        unlocked = [t.name for t in THEMES if old_level < t.unlock_level <= new_level]
        lines = [f"<@{user_id}> reached **level {new_level}**! 🎉"]
        if unlocked:
            lines.append(f"🎨 New profile theme unlocked: **{', '.join(unlocked)}** (use `/customize`)")
        if new_roles:
            lines.append(f"🎖️ New role: {', '.join(r.mention for r in new_roles)}")
        embed = discord.Embed(title="⬆️ Level up!", description="\n".join(lines), color=prof.color)
        if member:
            embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text=f"Next level in {xp_to_next(new_level):,} XP  ·  /profile to see your card")
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    # ----- points system ----- #
    def check_give(self, guild_id: int, giver: discord.Member, target: discord.Member, amount: int) -> str | None:
        """Returns why `giver` can't give `amount` points to `target` right now, or None if they can."""
        cfg = self.db.points_config(guild_id)
        if target.id == giver.id:
            return f"You can't give {cfg.name} to yourself!"
        if target.bot:
            return f"Bots don't need {cfg.name}. 🤖"
        if cfg.giver_role_id and not giver.guild_permissions.manage_guild \
                and not any(r.id == cfg.giver_role_id for r in giver.roles):
            return f"Only members with the <@&{cfg.giver_role_id}> role can give {cfg.name}."
        left = self.points_left_today(guild_id, giver.id)
        if amount > left:
            return f"You can only give {cfg.fmt(max(left, 0))} more today (the limit is {cfg.daily_limit} a day)."
        last = self.db.last_points_give(guild_id, giver.id, target.id)
        if last and time.time() - last < cfg.cooldown_sec:
            return f"You gave {target.display_name} {cfg.name} recently. Try again <t:{int(last + cfg.cooldown_sec)}:R>."
        return None

    def points_left_today(self, guild_id: int, user_id: int) -> int:
        start_of_day = time.time() // 86400 * 86400  # midnight UTC
        cfg = self.db.points_config(guild_id)
        return max(0, cfg.daily_limit - self.db.points_given_since(guild_id, user_id, start_of_day))

    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent):
        """Reacting with the points emoji gives the message's author 1 point."""
        if not payload.guild_id or not payload.member or payload.member.bot or not payload.message_author_id:
            return
        cfg = self.db.points_config(payload.guild_id)
        if not cfg.reactions_on or str(payload.emoji) != cfg.emoji:
            return
        guild = self.get_guild(payload.guild_id)
        if not guild:
            return
        try:
            target = guild.get_member(payload.message_author_id) or await guild.fetch_member(payload.message_author_id)
        except discord.HTTPException:
            return  # the author left the server
        if self.check_give(guild.id, payload.member, target, 1):
            return  # silently ignore: reactions shouldn't spam the chat with errors
        _, balance = self.db.change_points(guild.id, payload.member.id, target.id, 1, "react", "reaction")
        await self.update_reward_roles(guild, target.id, balance)
        await self.grant_xp(guild, target.id, XP_PER_POINT, guild.get_channel(payload.channel_id))

bot = LeashBot()


# --------------------------------------------------------------------------- #
# Slash commands
# --------------------------------------------------------------------------- #
@bot.tree.command(name="setup", description="Make animals spawn in a channel")
@app_commands.describe(channel="The channel where animals should appear (defaults to this one)")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def setup_cmd(interaction: discord.Interaction, channel: discord.TextChannel | None = None):
    channel = channel or interaction.channel
    bot.db.set_channel(interaction.guild_id, channel.id)
    bot.schedule_next(channel.id, soon=True)
    await interaction.response.send_message(
        f"🐾 Animals will now roam in {channel.mention}! The first one shows up in a few seconds."
    )


@bot.tree.command(name="stop", description="Stop animals from spawning in this server")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def stop_cmd(interaction: discord.Interaction):
    for gid, cid in bot.db.all_channels():
        if gid == interaction.guild_id:
            bot.active.pop(cid, None)
            bot.next_spawn.pop(cid, None)
    bot.db.remove_channel(interaction.guild_id)
    await interaction.response.send_message("🛑 Animals will no longer spawn here.")


@bot.tree.command(name="forcespawn", description="Spawn an animal right now (admin)")
@app_commands.describe(species="Optional: pick the animal", tier="Optional: pick the rarity tier")
@app_commands.choices(
    species=[app_commands.Choice(name=f"{s.emoji} {s.name}", value=s.key) for s in SPECIES_LIST],
    tier=[app_commands.Choice(name=t.label, value=i) for i, t in enumerate(TIERS)],
)
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def forcespawn_cmd(
    interaction: discord.Interaction,
    species: app_commands.Choice[str] | None = None,
    tier: app_commands.Choice[int] | None = None,
):
    if interaction.channel_id in bot.active:
        await interaction.response.send_message("There's already an animal here waiting to be caught!", ephemeral=True)
        return
    chosen = SPECIES[species.value] if species else roll_species()
    rarity = chosen.rarities[tier.value] if tier else roll_rarity(chosen)
    await interaction.response.send_message(f"Spawning a {chosen.name.lower()}...", ephemeral=True)
    await bot.spawn_animal(interaction.channel, rarity)


# ----- layout helpers ----- #
MEDALS = ["🥇", "🥈", "🥉"]


def progress_bar(fraction: float, length: int = 10) -> str:
    filled = round(max(0.0, min(1.0, fraction)) * length)
    return "▰" * filled + "▱" * (length - filled)


def rank_prefix(i: int) -> str:
    return MEDALS[i] if i < 3 else f"`#{i + 1:>2}`"


async def require_admin(interaction: discord.Interaction) -> bool:
    """Discord can only hide whole command groups, so admin-only subcommands check here."""
    if interaction.user.guild_permissions.manage_guild:
        return True
    await interaction.response.send_message("Only admins (Manage Server) can do that.", ephemeral=True)
    return False


def roles_text(roles: list[discord.Role]) -> str:
    return f"\n🎖️ New role: {', '.join(r.mention for r in roles)}!" if roles else ""


@bot.tree.command(name="collection", description="See the animals you (or someone else) caught")
@app_commands.guild_only()
async def collection_cmd(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    caught = bot.db.collection(interaction.guild_id, user.id)
    prof = bot.db.profile(interaction.guild_id, user.id)
    if not caught:
        await interaction.response.send_message(
            f"{user.display_name}'s collection is empty. Catch an animal when one appears! 🐾",
            ephemeral=user == interaction.user)
        return
    total = sum(caught.values())
    score = sum(RARITY_LOOKUP[k].points * n for k, n in caught.items() if k in RARITY_LOOKUP)
    found = sum(1 for k in caught if k in RARITY_LOOKUP)
    fastest = bot.db.fastest(interaction.guild_id, user.id)
    rank = bot.db.catch_rank(interaction.guild_id, user.id)

    summary = [
        f"**{total:,}** animals  ·  **{score:,}** score" + (f"  ·  rank **#{rank}**" if rank else ""),
        f"📖 Dex **{found}/{DEX_TOTAL}**  {progress_bar(found / DEX_TOTAL)}",
    ]
    if fastest:
        summary.append(f"⚡ Fastest catch **{fastest:.2f}s**")
    embed = discord.Embed(title=f"🐾 {user.display_name}'s Collection", description="\n".join(summary), color=prof.color)
    embed.set_thumbnail(url=user.display_avatar.url)
    for s in SPECIES_LIST:
        lines, s_found = [], 0
        for r in s.rarities:
            count = caught.get((s.key, r.name), 0)
            if count:
                s_found += 1
                lines.append(f"{r.tier.icon} {r.emoji} **{r.name}**  ×{count}")
            else:
                lines.append(f"{r.tier.icon} 🔒 *??? ({r.tier.label})*")
        embed.add_field(name=f"{s.emoji} {s.name}s  ·  {s_found}/{len(s.rarities)} found", value="\n".join(lines), inline=False)
    if prof.favorite:
        embed.set_footer(text=f"Favorite: {prof.favorite.name} ({prof.favorite.tier.label})")
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="leaderboard", description="Top players in this server")
@app_commands.describe(board="What to rank by (default: catches)")
@app_commands.choices(board=[
    app_commands.Choice(name="🐾 Catches (catch score)", value="catches"),
    app_commands.Choice(name="⬆️ Levels (XP)", value="levels"),
    app_commands.Choice(name="⭐ Points", value="points"),
    app_commands.Choice(name="💬 Messages (last 7 days)", value="messages"),
    app_commands.Choice(name="🎙️ Voice time (last 7 days)", value="voice"),
])
@app_commands.guild_only()
async def leaderboard_cmd(interaction: discord.Interaction, board: app_commands.Choice[str] | None = None):
    kind = board.value if board else "catches"
    gid, me = interaction.guild_id, interaction.user.id
    if kind == "levels":
        rows = bot.db.level_leaderboard(gid)
        lines = []
        for i, (uid, xp) in enumerate(rows):
            lvl, into, need = level_info(xp)
            lines.append(f"{rank_prefix(i)} <@{uid}>  ·  **Level {lvl}**  ·  {xp:,} XP")
        title, color = "⬆️ Top Levels", 0x54A0FF
        my_rank, my_text = bot.db.level_rank(gid, me), f"level {level_info(bot.db.xp(gid, me))[0]}"
        empty = "Nobody has any XP yet. Chat, catch animals, or get points to level up!"
    elif kind == "points":
        await show_points_leaderboard(interaction, 0)
        return
    elif kind in ("messages", "voice"):
        column = "messages" if kind == "messages" else "voice_seconds"
        show = (lambda n: f"**{n:,}** message{'' if n == 1 else 's'}") if kind == "messages" else (lambda n: f"**{voice_text(n)}**")
        if kind == "voice":
            bot.save_voice_time()  # count the people in voice right now too
        rows = bot.db.activity_leaderboard(gid, column, 7)
        lines = [f"{rank_prefix(i)} <@{uid}>  ·  {show(n)}" for i, (uid, n) in enumerate(rows)]
        title = "💬 Most Active Chatters  ·  last 7 days" if kind == "messages" else "🎙️ Most Time in Voice  ·  last 7 days"
        color = 0x1DD1A1
        my_rank, mine = bot.db.activity_rank(gid, me, column, 7)
        my_text = show(mine).replace("**", "")
        empty = "No activity in the last 7 days yet." if kind == "messages" else "Nobody has been in voice in the last 7 days."
    else:
        rows = bot.db.leaderboard(gid)[:10]
        lines = [f"{rank_prefix(i)} <@{uid}>  ·  **{pts:,}** score  ·  {n} animal{'' if n == 1 else 's'}" for i, (uid, pts, n) in enumerate(rows)]
        title, color = "🏆 Top Catchers", 0xFFD700
        my_rank = bot.db.catch_rank(gid, me)
        my_text = f"{next((p for u, p, _ in bot.db.leaderboard(gid) if u == me), 0):,} score"
        empty = "Nobody has caught anything yet! 🐾"
    if not lines:
        await interaction.response.send_message(empty)
        return
    embed = discord.Embed(title=title, description="\n".join(lines), color=color)
    if interaction.guild.icon:
        embed.set_thumbnail(url=interaction.guild.icon.url)
    embed.set_footer(text=f"You: #{my_rank}  ·  {my_text}" if my_rank else "You're not on this board yet",
                     icon_url=interaction.user.display_avatar.url)
    await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="dex", description="Every animal and rarity, with spawn chances")
async def dex_cmd(interaction: discord.Interaction):
    embed = discord.Embed(
        title="📖 Dex",
        description="Every animal you can catch. Rarer tiers are worth more score and XP.",
        color=0x795548,
    )
    for s in SPECIES_LIST:
        lines = [
            f"{r.tier.icon} {r.emoji} **{r.name}**  ·  {r.weight / TOTAL_WEIGHT:.1%}  ·  {r.points} score  ·  {r.tier.xp} XP"
            for r in s.rarities
        ]
        embed.add_field(name=f"{s.emoji} {s.name}s  ·  type `{s.catch_word}`", value="\n".join(lines), inline=False)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="serverstats", description="How active this server is")
@app_commands.guild_only()
async def serverstats_cmd(interaction: discord.Interaction):
    gid = interaction.guild_id
    bot.save_voice_time()
    today, week, month = (bot.db.server_activity(gid, d) for d in (1, 7, 30))
    embed = discord.Embed(title=f"📊 {interaction.guild.name}", color=0x1DD1A1)
    if interaction.guild.icon:
        embed.set_thumbnail(url=interaction.guild.icon.url)
    for name, data in (("Today", today), ("Last 7 days", week), ("Last 30 days", month)):
        embed.add_field(name=name, value=f"💬 **{data['messages']:,}** messages\n🎙️ **{voice_text(data['voice'])}** voice\n"
                                         f"👥 **{data['people']}** active member{'' if data['people'] == 1 else 's'}")
    if month["busiest"]:
        day, count = month["busiest"]
        embed.add_field(name="🔥 Busiest day (last 30 days)", value=f"{short_date(date.fromisoformat(day))}: **{count:,}** messages", inline=False)
    chatters = bot.db.activity_leaderboard(gid, "messages", 7)[:3]
    if chatters:
        embed.add_field(name="💬 Top chatters this week",
                        value="\n".join(f"{MEDALS[i]} <@{uid}>  ·  {n:,}" for i, (uid, n) in enumerate(chatters)), inline=True)
    talkers = bot.db.activity_leaderboard(gid, "voice_seconds", 7)[:3]
    if talkers:
        embed.add_field(name="🎙️ Most in voice this week",
                        value="\n".join(f"{MEDALS[i]} <@{uid}>  ·  {voice_text(n)}" for i, (uid, n) in enumerate(talkers)), inline=True)
    embed.set_footer(text="Activity counts messages and voice time per day (UTC). Message text is never stored.")
    await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


# --------------------------------------------------------------------------- #
# /profile and /customize
# --------------------------------------------------------------------------- #
async def build_profile_card(guild: discord.Guild, member: discord.Member, small: bool = False) -> discord.File:
    """The big /profile card, or with small=True the compact /rank card."""
    gid, uid = guild.id, member.id
    prof = bot.db.profile(gid, uid)
    caught = bot.db.collection(gid, uid)
    level, into, need = level_info(bot.db.xp(gid, uid))
    points_cfg = bot.db.points_config(gid)
    fav = prof.favorite
    try:
        avatar = await member.display_avatar.replace(size=256, static_format="png").read()
    except Exception:
        avatar = None
    data = ProfileData(
        display_name=member.display_name, username=member.name, avatar=avatar,
        bio=prof.bio, accent=prof.color, theme=prof.theme,
        level=level, xp_into_level=into, xp_for_level=need, level_rank=bot.db.level_rank(gid, uid),
        animals=sum(caught.values()),
        catch_score=sum(RARITY_LOOKUP[k].points * n for k, n in caught.items() if k in RARITY_LOOKUP),
        points=bot.db.points_balance(gid, uid), points_name=points_cfg.name,
        fastest=bot.db.fastest(gid, uid),
        dex_found=sum(1 for k in caught if k in RARITY_LOOKUP), dex_total=DEX_TOTAL,
        favorite=(fav.name, fav.tier.label, fav.color) if fav else None,
    )
    messages, voice = bot.db.activity_totals(gid, uid)
    if (gid, uid) in bot.voice_since:  # in voice right now: count the minutes not saved yet
        voice += int(time.time() - bot.voice_since[(gid, uid)])
    data.messages, data.voice_seconds, data.streak = messages, voice, bot.db.activity_streak(gid, uid)
    data.daily = bot.db.activity_daily(gid, uid, 30)
    data.days_labels = (short_date(utc_today() - timedelta(days=29)), "Today")
    draw = render_rank if small else render_profile
    png = await asyncio.to_thread(draw, data)  # drawing takes a moment, don't block the bot
    return discord.File(io.BytesIO(png), filename="rank.png" if small else "profile.png")


@bot.tree.command(name="profile", description="Your (or someone's) full profile card, with activity")
@app_commands.guild_only()
async def profile_cmd(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    if user.bot:
        await interaction.response.send_message("Bots don't have profiles. 🤖", ephemeral=True)
        return
    await interaction.response.defer()
    try:
        card = await build_profile_card(interaction.guild, user)
    except Exception:
        log.exception("Drawing the profile card failed")
        await interaction.followup.send("Something went wrong drawing that profile card. 😿")
        return
    await interaction.followup.send(file=card)


@bot.tree.command(name="rank", description="A small card with your (or someone's) level and rank")
@app_commands.guild_only()
async def rank_cmd(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    if user.bot:
        await interaction.response.send_message("Bots don't have a rank. 🤖", ephemeral=True)
        return
    await interaction.response.defer()
    try:
        card = await build_profile_card(interaction.guild, user, small=True)
    except Exception:
        log.exception("Drawing the rank card failed")
        await interaction.followup.send("Something went wrong drawing that card. 😿")
        return
    await interaction.followup.send(file=card)


def parse_color(text: str) -> int | None:
    text = text.strip()
    for name, value in NAMED_COLORS.items():
        if text.lower() == name.lower():
            return value
    text = text.lstrip("#")
    if len(text) == 6:
        try:
            return int(text, 16)
        except ValueError:
            return None
    return None


async def color_autocomplete(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=name, value=name) for name in NAMED_COLORS
            if current.lower() in name.lower()][:25]


async def theme_autocomplete(interaction: discord.Interaction, current: str):
    level = level_info(bot.db.xp(interaction.guild_id, interaction.user.id))[0]
    out = []
    for t in THEMES:
        if current.lower() in t.name.lower():
            label = t.name if level >= t.unlock_level else f"🔒 {t.name} (level {t.unlock_level})"
            out.append(app_commands.Choice(name=label, value=t.key))
    return out[:25]


async def favorite_autocomplete(interaction: discord.Interaction, current: str):
    caught = bot.db.collection(interaction.guild_id, interaction.user.id)
    rarities = sorted((RARITY_LOOKUP[k] for k in caught if k in RARITY_LOOKUP), key=lambda r: -r.tier_index)
    return [
        app_commands.Choice(name=f"{r.name} ({SPECIES[r.species].name}, {r.tier.label})", value=f"{r.species}:{r.name}")
        for r in rarities if current.lower() in r.name.lower()
    ][:25]


@bot.tree.command(name="customize", description="Change your profile card: bio, colour, theme, favorite animal")
@app_commands.describe(
    bio=f"A short text about you (max {BIO_MAX} characters). Type - to remove it.",
    color="Accent colour: pick one, or type a hex code like #FF9F43",
    theme="Card background. More themes unlock as you level up.",
    favorite="An animal you caught, shown on your card",
)
@app_commands.autocomplete(color=color_autocomplete, theme=theme_autocomplete, favorite=favorite_autocomplete)
@app_commands.guild_only()
async def customize_cmd(
    interaction: discord.Interaction,
    bio: app_commands.Range[str, 1, BIO_MAX] | None = None,
    color: str | None = None,
    theme: str | None = None,
    favorite: str | None = None,
):
    gid, uid = interaction.guild_id, interaction.user.id
    changes, problems = {}, []
    if bio is not None:
        changes["bio"] = "" if bio.strip() == "-" else " ".join(bio.split())
    if color is not None:
        value = parse_color(color)
        if value is None:
            problems.append(f"I don't know the colour `{color}`. Pick one from the list or use a hex code like `#FF9F43`.")
        else:
            changes["color"] = value
    if theme is not None:
        t = THEME_LOOKUP.get(theme) or next((x for x in THEMES if x.name.lower() == theme.lower()), None)
        level = level_info(bot.db.xp(gid, uid))[0]
        if not t:
            problems.append(f"There's no theme called `{theme}`.")
        elif level < t.unlock_level:
            problems.append(f"🔒 **{t.name}** unlocks at level {t.unlock_level} (you're level {level}).")
        else:
            changes["theme"] = t.key
    if favorite is not None:
        species_key, _, rarity_name = favorite.partition(":")
        rarity = RARITY_LOOKUP.get((species_key, rarity_name))
        if not rarity or not bot.db.catch_count(gid, uid, rarity):
            problems.append("You can only pick an animal you've caught. Choose one from the list.")
        else:
            changes["fav_species"], changes["fav_rarity"] = rarity.species, rarity.name
    if not changes and not problems:
        await interaction.response.send_message(
            "Fill in at least one option: `bio`, `color`, `theme` or `favorite`.", ephemeral=True)
        return
    if changes:
        bot.db.set_profile(gid, uid, **changes)
    await interaction.response.defer(ephemeral=True)
    card = await build_profile_card(interaction.guild, interaction.user)
    text = "✅ Profile updated! Here's how it looks now (only you can see this):" if changes else ""
    if problems:
        text = (text + "\n" if text else "") + "\n".join(problems)
    await interaction.followup.send(text, file=card, ephemeral=True)


# --------------------------------------------------------------------------- #
# /levels (admin settings for leveling)
# --------------------------------------------------------------------------- #
levels_group = app_commands.Group(name="levels", description="Leveling settings and rewards", guild_only=True)
levels_rewards_group = app_commands.Group(name="rewards", description="Roles people get at a level", parent=levels_group)


@levels_group.command(name="settings", description="Change leveling settings (admins). Only fill in what you want to change.")
@app_commands.describe(
    chat_xp="Earn XP by chatting (15-25 XP, at most once a minute)",
    announce="Where level-up messages go",
    channel="The channel for level-up messages (when announce is 'a fixed channel')",
)
@app_commands.choices(announce=[
    app_commands.Choice(name="Where it happened", value="here"),
    app_commands.Choice(name="A fixed channel", value="channel"),
    app_commands.Choice(name="Off (no messages)", value="off"),
])
async def levels_settings(interaction: discord.Interaction, chat_xp: bool | None = None,
                          announce: app_commands.Choice[str] | None = None, channel: discord.TextChannel | None = None):
    if not await require_admin(interaction):
        return
    changes = {}
    if chat_xp is not None:
        changes["chat_xp"] = int(chat_xp)
    if announce is not None:
        changes["announce"] = announce.value
    if channel is not None:
        changes["announce_channel_id"] = channel.id
        changes.setdefault("announce", "channel")
    if changes:
        bot.db.set_level_config(interaction.guild_id, **changes)
    cfg = bot.db.level_config(interaction.guild_id)
    where = {"here": "where it happened", "off": "off"}.get(cfg.announce, f"<#{cfg.announce_channel_id}>")
    embed = discord.Embed(title="⚙️ Leveling settings", color=0x54A0FF)
    embed.add_field(name="XP from chatting", value="On" if cfg.chat_xp else "Off")
    embed.add_field(name="Level-up messages", value=where)
    rewards = bot.db.level_rewards(interaction.guild_id)
    embed.add_field(name="Level roles", value="\n".join(f"Level {lvl}: <@&{rid}>" for rid, lvl in rewards) or "None", inline=False)
    embed.set_footer(text="XP: chatting 15-25/min  ·  catching 10-250 by rarity  ·  10 per point received")
    await interaction.response.send_message(("✅ Saved!" if changes else ""), embed=embed, ephemeral=True)


@levels_group.command(name="set", description="Set someone's level (admins)")
async def levels_set(interaction: discord.Interaction, user: discord.Member, level: app_commands.Range[int, 0, 500]):
    if not await require_admin(interaction):
        return
    old = bot.db.xp(interaction.guild_id, user.id)
    bot.db.add_xp(interaction.guild_id, user.id, total_xp_for(level) - old)
    role_ids = [rid for rid, lvl in bot.db.level_rewards(interaction.guild_id) if level >= lvl]
    new_roles = await bot.give_roles(interaction.guild, user.id, role_ids, f"Level set to {level} by an admin")
    await interaction.response.send_message(f"{user.mention} is now **level {level}**." + roles_text(new_roles),
                                            allowed_mentions=discord.AllowedMentions.none())


@levels_rewards_group.command(name="add", description="Give a role automatically at a level (admins)")
async def level_rewards_add(interaction: discord.Interaction, role: discord.Role, level: app_commands.Range[int, 1, 500]):
    if not await require_admin(interaction):
        return
    me = interaction.guild.me
    if not me.guild_permissions.manage_roles or role >= me.top_role or role.managed:
        await interaction.response.send_message(
            f"I can't hand out {role.mention}. I need the **Manage Roles** permission, and my own role must be "
            "**above** it in Server Settings → Roles.", ephemeral=True)
        return
    bot.db.set_level_reward(interaction.guild_id, role.id, level)
    await interaction.response.send_message(f"🎖️ People now get {role.mention} at **level {level}**.", ephemeral=True)


@levels_rewards_group.command(name="remove", description="Stop giving a role for a level (admins)")
async def level_rewards_remove(interaction: discord.Interaction, role: discord.Role):
    if not await require_admin(interaction):
        return
    removed = bot.db.remove_level_reward(interaction.guild_id, role.id)
    msg = f"{role.mention} is no longer a level reward. (People who have it keep it.)" if removed else f"{role.mention} wasn't a level reward."
    await interaction.response.send_message(msg, ephemeral=True)


@levels_rewards_group.command(name="list", description="See which roles you get at which level")
async def level_rewards_list(interaction: discord.Interaction):
    rewards = bot.db.level_rewards(interaction.guild_id)
    themes = "\n".join(f"Level {t.unlock_level}: **{t.name}**" for t in THEMES if t.unlock_level > 0)
    embed = discord.Embed(title="🎖️ Level rewards", color=0x54A0FF)
    embed.add_field(name="Roles", value="\n".join(f"Level {lvl}: <@&{rid}>" for rid, lvl in rewards) or "None yet", inline=True)
    embed.add_field(name="Profile themes", value=themes, inline=True)
    await interaction.response.send_message(embed=embed)


bot.tree.add_command(levels_group)


# --------------------------------------------------------------------------- #
# /help
# --------------------------------------------------------------------------- #
@bot.tree.command(name="help", description="Everything Leashbot can do")
async def help_cmd(interaction: discord.Interaction):
    words = ", ".join(f"`{s.catch_word}` ({s.name.lower()})" for s in SPECIES_LIST)
    embed = discord.Embed(
        title="🐾 Leashbot",
        description=f"Wild animals appear in this server. Be the first to type the catch word: {words}.\n"
                    "Catching, chatting and getting points all give **XP** to level up.",
        color=DEFAULT_ACCENT,
    )
    embed.add_field(name="🐾 Catching", value="`/collection` your animals\n`/dex` every animal and its chance\n`/leaderboard` catches, levels, points, messages, voice", inline=True)
    embed.add_field(name="🪪 Profile", value="`/profile` full card + activity\n`/rank` small card\n`/customize` bio, colour, theme, favorite\n`/levels rewards list` what levels unlock\n`/serverstats` server activity", inline=True)
    embed.add_field(name="⭐ Points", value="`/points give` thank someone\n`/points balance`\n`/points leaderboard`\n`/points history`", inline=True)
    embed.add_field(name="🛠️ Admins", value="`/setup` `/stop` `/forcespawn`\n`/points config` `/points rewards` `/points add` `/points remove`\n"
                                           "`/levels settings` `/levels rewards` `/levels set`", inline=False)
    if bot.user:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    await interaction.response.send_message(embed=embed, ephemeral=True)


# --------------------------------------------------------------------------- #
# /points commands (a general points system: give points for anything)
# --------------------------------------------------------------------------- #
points_group = app_commands.Group(name="points", description="Give each other points", guild_only=True)
config_group = app_commands.Group(name="config", description="Points settings (admins)", parent=points_group)
rewards_group = app_commands.Group(name="rewards", description="Roles people get at a number of points", parent=points_group)



@points_group.command(name="give", description="Give someone points")
@app_commands.describe(user="Who gets the points", amount="How many (default 1)", reason="Why? (optional)")
async def points_give(interaction: discord.Interaction, user: discord.Member,
                      amount: app_commands.Range[int, 1, 1000] = 1, reason: app_commands.Range[str, 1, 200] | None = None):
    problem = bot.check_give(interaction.guild_id, interaction.user, user, amount)
    if problem:
        await interaction.response.send_message(problem, ephemeral=True)
        return
    cfg = bot.db.points_config(interaction.guild_id)
    _, balance = bot.db.change_points(interaction.guild_id, interaction.user.id, user.id, amount, "give", reason)
    new_roles = await bot.update_reward_roles(interaction.guild, user.id, balance)

    lines = [f"## {cfg.emoji} +{amount} {cfg.name}", f"for {user.mention}"]
    if reason:
        lines.append(f"> {reason}")
    if new_roles:
        lines.append(roles_text(new_roles).strip())
    embed = discord.Embed(description="\n".join(lines), color=0xFFC107)
    embed.set_author(name=f"{interaction.user.display_name} gave {cfg.name}", icon_url=interaction.user.display_avatar.url)
    embed.set_thumbnail(url=user.display_avatar.url)
    embed.set_footer(text=f"{user.display_name} now has {balance:,} {cfg.name}  ·  "
                          f"you can give {bot.points_left_today(interaction.guild_id, interaction.user.id)} more today")
    await interaction.response.send_message(content=user.mention, embed=embed,
                                            allowed_mentions=discord.AllowedMentions(users=[user]))
    await bot.grant_xp(interaction.guild, user.id, amount * XP_PER_POINT, interaction.channel)


@points_group.command(name="balance", description="See how many points you (or someone else) have")
async def points_balance(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    gid = interaction.guild_id
    cfg = bot.db.points_config(gid)
    balance = bot.db.points_balance(gid, user.id)
    rank = bot.db.points_rank(gid, user.id)
    lines = [f"## {cfg.emoji} {balance:,} {cfg.name}"]
    lines.append(f"Rank **#{rank}** in this server" if rank else "Not on the leaderboard yet")
    next_reward = next(((rid, t) for rid, t in bot.db.reward_roles(gid) if t > balance), None)
    if next_reward:
        rid, threshold = next_reward
        lines.append(f"\nNext reward: <@&{rid}> at **{threshold:,}**\n{progress_bar(balance / threshold)}  {threshold - balance:,} to go")
    embed = discord.Embed(description="\n".join(lines), color=bot.db.profile(gid, user.id).color)
    embed.set_author(name=user.display_name, icon_url=user.display_avatar.url)
    if user == interaction.user:
        embed.set_footer(text=f"You can still give {bot.points_left_today(gid, user.id)} {cfg.name} today")
    await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


async def show_points_leaderboard(interaction: discord.Interaction, days: int):
    gid = interaction.guild_id
    cfg = bot.db.points_config(gid)
    board = bot.db.points_leaderboard(gid, time.time() - days * 86400 if days else None)
    if not board:
        await interaction.response.send_message(f"Nobody has any {cfg.name} yet! Use `/points give` to start.")
        return
    lines = [f"{rank_prefix(i)} <@{uid}>  ·  **{pts:,}** {cfg.emoji}" for i, (uid, pts) in enumerate(board)]
    title = f"{cfg.emoji} Top {cfg.name}" + (f"  ·  last {days} days" if days else "")
    embed = discord.Embed(title=title, description="\n".join(lines), color=0xFFC107)
    if interaction.guild.icon:
        embed.set_thumbnail(url=interaction.guild.icon.url)
    rank = bot.db.points_rank(gid, interaction.user.id)
    mine = bot.db.points_balance(gid, interaction.user.id)
    embed.set_footer(text=f"You: #{rank} all time  ·  {mine:,} {cfg.name}" if rank else f"You have {mine:,} {cfg.name}",
                     icon_url=interaction.user.display_avatar.url)
    await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


@points_group.command(name="leaderboard", description="Who has the most points")
@app_commands.describe(period="All time (current balances), or points received in the last 7 or 30 days")
@app_commands.choices(period=[
    app_commands.Choice(name="All time", value=0),
    app_commands.Choice(name="Last 7 days", value=7),
    app_commands.Choice(name="Last 30 days", value=30),
])
async def points_leaderboard(interaction: discord.Interaction, period: app_commands.Choice[int] | None = None):
    await show_points_leaderboard(interaction, period.value if period else 0)


@points_group.command(name="history", description="The last 10 points given or received")
async def points_history(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    cfg = bot.db.points_config(interaction.guild_id)
    rows = bot.db.points_history(interaction.guild_id, user.id)
    if not rows:
        await interaction.response.send_message(f"No {cfg.name} history for {user.display_name} yet.", ephemeral=True)
        return
    how = {"give": "", "react": "  ·  reaction", "admin": "  ·  admin"}
    lines = []
    for r in rows:
        amount, received = r["amount"], r["to_id"] == user.id
        if r["kind"] == "admin":
            line = f"🛠️ **{amount:+}** by <@{r['from_id']}>"
        elif received:
            line = f"📥 **+{amount}** from <@{r['from_id']}>"
        else:
            line = f"📤 **{amount}** to <@{r['to_id']}>"
        line += f"{how.get(r['kind'], '')}  ·  <t:{int(r['created_at'])}:R>"
        if r["reason"] and r["kind"] != "react":
            line += f"\n> {r['reason']}"
        lines.append(line)
    embed = discord.Embed(description="\n".join(lines), color=0x607D8B)
    embed.set_author(name=f"{user.display_name}'s {cfg.name} history", icon_url=user.display_avatar.url)
    embed.set_footer(text=f"Balance: {bot.db.points_balance(interaction.guild_id, user.id):,} {cfg.name}  ·  last 10 changes")
    await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


@points_group.command(name="add", description="Add points to someone (admins)")
async def points_add(interaction: discord.Interaction, user: discord.Member,
                     amount: app_commands.Range[int, 1, 1_000_000], reason: str | None = None):
    if not await require_admin(interaction):
        return
    cfg = bot.db.points_config(interaction.guild_id)
    _, balance = bot.db.change_points(interaction.guild_id, interaction.user.id, user.id, amount, "admin", reason)
    new_roles = await bot.update_reward_roles(interaction.guild, user.id, balance)
    await interaction.response.send_message(
        f"Added {cfg.fmt(amount)} to {user.mention}. They now have {cfg.fmt(balance)}." + roles_text(new_roles),
        allowed_mentions=discord.AllowedMentions.none(),
    )


@points_group.command(name="remove", description="Take points away from someone (admins)")
async def points_remove(interaction: discord.Interaction, user: discord.Member,
                        amount: app_commands.Range[int, 1, 1_000_000], reason: str | None = None):
    if not await require_admin(interaction):
        return
    cfg = bot.db.points_config(interaction.guild_id)
    changed, balance = bot.db.change_points(interaction.guild_id, interaction.user.id, user.id, -amount, "admin", reason)
    await interaction.response.send_message(
        f"Removed {cfg.fmt(-changed)} from {user.mention}. They now have {cfg.fmt(balance)}.",
        allowed_mentions=discord.AllowedMentions.none(),
    )


@config_group.command(name="show", description="See the current points settings")
async def config_show(interaction: discord.Interaction):
    cfg = bot.db.points_config(interaction.guild_id)
    embed = discord.Embed(title="⚙️ Points settings", color=0x607D8B)
    embed.add_field(name="Name", value=f"{cfg.emoji} {cfg.name}")
    embed.add_field(name="Daily giving limit", value=str(cfg.daily_limit))
    embed.add_field(name="Cooldown per person", value=f"{cfg.cooldown_sec // 60} min")
    embed.add_field(name="Who can give", value=f"<@&{cfg.giver_role_id}> and admins" if cfg.giver_role_id else "Everyone")
    embed.add_field(name="Give by reacting", value=f"On (react with {cfg.emoji})" if cfg.reactions_on else "Off")
    rewards = bot.db.reward_roles(interaction.guild_id)
    embed.add_field(name="Reward roles", value="\n".join(f"<@&{rid}> at {t}" for rid, t in rewards) or "None", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@config_group.command(name="set", description="Change points settings (admins). Only fill in what you want to change.")
@app_commands.describe(
    name="What the points are called, e.g. karma, coins, rep",
    emoji="Shown next to amounts; reacting with it gives 1 point",
    daily_limit="How many points one person can give per day",
    cooldown_minutes="Minutes before you can give to the same person again",
    giver_role="Only this role (and admins) can give points",
    everyone_can_give="Set to True to let everyone give again (removes the giver role)",
    reactions="Whether reacting with the emoji gives points",
)
async def config_set(
    interaction: discord.Interaction,
    name: app_commands.Range[str, 1, 32] | None = None,
    emoji: app_commands.Range[str, 1, 64] | None = None,
    daily_limit: app_commands.Range[int, 1, 1000] | None = None,
    cooldown_minutes: app_commands.Range[int, 0, 10080] | None = None,
    giver_role: discord.Role | None = None,
    everyone_can_give: bool | None = None,
    reactions: bool | None = None,
):
    if not await require_admin(interaction):
        return
    changes = {}
    if name is not None:
        changes["name"] = name.strip()
    if emoji is not None:
        changes["emoji"] = emoji.strip()
    if daily_limit is not None:
        changes["daily_limit"] = daily_limit
    if cooldown_minutes is not None:
        changes["cooldown_sec"] = cooldown_minutes * 60
    if giver_role is not None:
        changes["giver_role_id"] = giver_role.id
    if everyone_can_give:
        changes["giver_role_id"] = None
    if reactions is not None:
        changes["reactions_on"] = int(reactions)
    if not changes:
        await interaction.response.send_message("Nothing to change: fill in at least one option.", ephemeral=True)
        return
    bot.db.set_points_config(interaction.guild_id, **changes)
    await interaction.response.send_message("✅ Saved! See everything with `/points config show`.", ephemeral=True)


@rewards_group.command(name="add", description="Give a role automatically at a number of points (admins)")
async def rewards_add(interaction: discord.Interaction, role: discord.Role, points: app_commands.Range[int, 1, 1_000_000]):
    if not await require_admin(interaction):
        return
    me = interaction.guild.me
    if not me.guild_permissions.manage_roles or role >= me.top_role or role.managed:
        await interaction.response.send_message(
            f"I can't hand out {role.mention}. I need the **Manage Roles** permission, and my own role must be "
            "**above** it in Server Settings → Roles.", ephemeral=True)
        return
    bot.db.set_reward_role(interaction.guild_id, role.id, points)
    cfg = bot.db.points_config(interaction.guild_id)
    await interaction.response.send_message(f"🎖️ People now get {role.mention} at {cfg.fmt(points)}.", ephemeral=True)


@rewards_group.command(name="remove", description="Stop giving a role for points (admins)")
async def rewards_remove(interaction: discord.Interaction, role: discord.Role):
    if not await require_admin(interaction):
        return
    removed = bot.db.remove_reward_role(interaction.guild_id, role.id)
    msg = f"{role.mention} is no longer a reward. (People who have it keep it.)" if removed else f"{role.mention} wasn't a reward role."
    await interaction.response.send_message(msg, ephemeral=True)


@rewards_group.command(name="list", description="See which roles you can earn with points")
async def rewards_list(interaction: discord.Interaction):
    cfg = bot.db.points_config(interaction.guild_id)
    rewards = bot.db.reward_roles(interaction.guild_id)
    if not rewards:
        await interaction.response.send_message("There are no reward roles yet.", ephemeral=True)
        return
    lines = [f"<@&{rid}> — {cfg.fmt(t)}" for rid, t in rewards]
    embed = discord.Embed(title="🎖️ Reward roles", description="\n".join(lines), color=0xFFC107)
    await interaction.response.send_message(embed=embed)


bot.tree.add_command(points_group)


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN is missing. Copy .env.example to .env and paste your bot token in it.")
    bot.run(TOKEN, log_handler=None)
