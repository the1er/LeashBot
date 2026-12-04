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
import re
import sqlite3
import time
from dataclasses import dataclass
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from cards import (DEFAULT_THEME, THEME_LOOKUP, THEMES, CardAnimal, HistoryRow, Person, PointsCardData, ProfileData,
                   clean_text, render_collection, render_give, render_history, render_podium, render_points_card,
                   render_profile, render_rank, render_sprite, voice_text)

load_dotenv()

TOKEN = (os.getenv("DISCORD_TOKEN") or "").strip().strip('"').strip("'").strip()
if TOKEN.startswith("DISCORD_TOKEN="):  # pasted the whole line as the value
    TOKEN = TOKEN.split("=", 1)[1].strip().strip('"').strip("'")
DB_PATH = os.getenv("DB_PATH", "dogbot.db")  # old name kept on purpose: renaming it would start an empty database
MIN_SPAWN_SECONDS = int(os.getenv("MIN_SPAWN_SECONDS", "120"))
MAX_SPAWN_SECONDS = int(os.getenv("MAX_SPAWN_SECONDS", "600"))
DEV_GUILD_ID = os.getenv("DEV_GUILD_ID")  # optional: makes slash commands appear instantly in one server
# optional: extra bot owners (comma-separated user IDs). The owner of the bot in the Developer Portal always counts.
OWNER_IDS = {int(x) for x in os.getenv("OWNER_IDS", "").replace(" ", "").split(",") if x.isdigit()}
STARTED_AT = time.time()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("leashbot")


# --------------------------------------------------------------------------- #
# Rarity tiers (the design in the "Catch Collection" sheet)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Tier:
    label: str
    weight: int   # spawn chance out of 1000 for the whole tier
    points: int   # catch score (the /leaderboard "Catches" board)
    color: int    # card border and embed colour
    icon: str     # shown next to the tier name in text
    xp: int       # level XP for catching one


TIERS = [
    Tier("Common",    500, 1,    0x8B8F9A, "⚪", 10),
    Tier("Uncommon",  250, 3,    0x3ED06E, "🟢", 20),
    Tier("Rare",      130, 10,   0x4AA3FF, "🔵", 35),
    Tier("Epic",       70, 25,   0xB16BFF, "🟣", 60),
    Tier("Legendary",  40, 75,   0xFFC83D, "🟡", 100),
    Tier("Mythic",      9, 250,  0xFF4C4B, "🔴", 175),
    Tier("Secret",      1, 1000, 0xF06582, "🌈", 300),
]
TOTAL_WEIGHT = sum(t.weight for t in TIERS)
TIER_INDEX = {t.label: i for i, t in enumerate(TIERS)}
HYPE_TIER = TIER_INDEX["Legendary"]  # Legendary and rarer get a special spawn announcement
SECRET_TIER = TIER_INDEX["Secret"]   # names are hidden in the Dex until someone catches one


@dataclass(frozen=True)
class Rarity:
    """One catchable animal (named Rarity for historical reasons: it used to be "a rarity of a species")."""
    species: str     # "dog" or "cat": decides the catch word
    name: str        # shown everywhere, and stored in the database: never rename once people caught it
    emoji: str       # used in text (embeds can't show the sprite inline)
    tier_index: int  # position in TIERS
    sprite: str      # file name in assets/sprites/ (without .png)
    label: str = ""  # small text under the name on cards; defaults to the species ("DOG", "CAT")
    weight: float = 0.0  # this animal's spawn chance out of 1000 (filled in below)

    @property
    def tier(self) -> Tier:
        return TIERS[self.tier_index]

    @property
    def points(self) -> int:
        return self.tier.points

    @property
    def color(self) -> int:
        return self.tier.color

    @property
    def card_label(self) -> str:
        return self.label or SPECIES[self.species].name.upper()


@dataclass(frozen=True)
class Species:
    key: str          # stored in the database, never change it once players have catches
    name: str         # "Dog"
    plural: str       # "dogs"
    emoji: str
    catch_word: str   # what players type to catch it
    rarities: tuple[Rarity, ...] = ()


# --------------------------------------------------------------------------- #
# Animals - add one by adding a line here and its 24x24 sprite in assets/sprites/
# (see docs/HOW-IT-WORKS.md)
# --------------------------------------------------------------------------- #
SPECIES_INFO = [
    Species("dog", "Dog", "dogs", "🐶", os.getenv("CATCH_WORD", "woof").lower()),
    Species("cat", "Cat", "cats", "🐱", os.getenv("CAT_CATCH_WORD", "meow").lower()),
]

ANIMALS_RAW = [
    # name               species tier         emoji  sprite              label
    ("Labrador",         "dog", "Common",    "🦮", "labrador"),
    ("Beagle",           "dog", "Common",    "🐕", "beagle"),
    ("Pug",              "dog", "Common",    "🐶", "pug"),
    ("Tabby",            "cat", "Common",    "🐈", "tabby"),
    ("Black Cat",        "cat", "Common",    "🐈‍⬛", "black_cat"),
    ("Ginger Cat",       "cat", "Common",    "🐱", "ginger_cat"),
    ("Husky",            "dog", "Uncommon",  "❄️", "husky"),
    ("Corgi",            "dog", "Uncommon",  "👑", "corgi"),
    ("Siamese",          "cat", "Uncommon",  "🌙", "siamese"),
    ("Persian",          "cat", "Uncommon",  "☁️", "persian"),
    ("Samoyed",          "dog", "Rare",      "🤍", "samoyed"),
    ("Shiba Inu",        "dog", "Rare",      "🍂", "shiba_inu"),
    ("Maine Coon",       "cat", "Rare",      "🌲", "maine_coon"),
    ("Sphynx",           "cat", "Rare",      "🏺", "sphynx"),
    ("Tibetan Mastiff",  "dog", "Epic",      "🏔️", "tibetan_mastiff"),
    ("Snow Leopard",     "cat", "Epic",      "🐆", "snow_leopard"),
    ("Grey Wolf",        "dog", "Legendary", "🐺", "grey_wolf"),
    ("Lion",             "cat", "Legendary", "🦁", "lion"),
    ("Cerberus Pup",     "dog", "Mythic",    "🔥", "cerberus_pup"),
    ("Nine-Tailed Cat",  "cat", "Mythic",    "🌸", "nine_tailed_cat"),
    ("Russel",           "dog", "Secret",    "⭐", "russel", "DEV DOG"),
    ("Cosmic Cat",       "cat", "Secret",    "🌌", "cosmic_cat"),
]


def _build_animals():
    animals = [Rarity(raw[1], raw[0], raw[3], TIER_INDEX[raw[2]], raw[4], raw[5] if len(raw) > 5 else "") for raw in ANIMALS_RAW]
    per_tier = {i: sum(1 for a in animals if a.tier_index == i) for i in range(len(TIERS))}
    animals = [Rarity(a.species, a.name, a.emoji, a.tier_index, a.sprite, a.label, a.tier.weight / per_tier[a.tier_index])
               for a in animals]
    species = [Species(s.key, s.name, s.plural, s.emoji, s.catch_word, tuple(a for a in animals if a.species == s.key))
               for s in SPECIES_INFO]
    return animals, species


ANIMALS, SPECIES_LIST = _build_animals()
SPECIES = {s.key: s for s in SPECIES_LIST}
RARITY_LOOKUP = {(a.species, a.name): a for a in ANIMALS}
ANIMAL_BY_NAME = {a.name.lower(): a for a in ANIMALS}
DEX_TOTAL = len(ANIMALS)

# Before the sprites, dogs had 9 made-up rarities. Old catches are renamed to the closest new animal on startup.
LEGACY_DOGS = {
    "Mutt": "Pug", "Puppy": "Beagle", "Good Boy": "Labrador", "Fluffy": "Samoyed", "Husky": "Husky",
    "Sparkle Shiba": "Shiba Inu", "Royal Corgi": "Corgi", "Rainbow Doggo": "Grey Wolf", "Cosmic Hound": "Cerberus Pup",
}


def roll_animal(tier_index: int | None = None, species_key: str | None = None) -> Rarity:
    """Picks the tier by its chance first, then one animal from that tier (all equally likely)."""
    if tier_index is None:
        tier_index = random.choices(range(len(TIERS)), weights=[t.weight for t in TIERS], k=1)[0]
    options = [a for a in ANIMALS if a.tier_index == tier_index and (species_key is None or a.species == species_key)]
    return random.choice(options or [a for a in ANIMALS if a.tier_index == tier_index])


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
    manager_role_id: int | None = None   # Points Managers: add/remove points, run the shop, bonus and seasons
    log_channel_id: int | None = None    # admin actions and shop purchases are posted here
    recap_channel_id: int | None = None  # the weekly recap (Mondays) and season results go here
    recap_week: str | None = None        # the last week a recap was posted, e.g. "2026-W49"
    bonus_multiplier: int = 1            # 2 or 3 during a bonus event
    bonus_until: float = 0.0             # when the bonus event ends (unix time)
    monthly_seasons: bool = False        # end the season automatically on the 1st of every month
    season: int = 1                      # the current season number
    season_started: float = 0.0

    def bonus_active(self) -> int:
        """The multiplier right now (1 when there's no bonus event)."""
        return self.bonus_multiplier if self.bonus_multiplier > 1 and self.bonus_until > time.time() else 1

    def fmt(self, amount: int) -> str:
        return f"**{amount}** {self.emoji} {self.name}"


RECEIVED_KINDS = "('give', 'react', 'admin', 'bonus')"   # points_log kinds that count as "received"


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
            CREATE TABLE IF NOT EXISTS shop_items (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id    INTEGER NOT NULL,
                name        TEXT    NOT NULL,
                price       INTEGER NOT NULL,
                description TEXT,
                emoji       TEXT,
                role_id     INTEGER,             -- buying it gives this role (optional)
                stock       INTEGER,             -- NULL = unlimited
                active      INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS shop_purchases (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                user_id    INTEGER NOT NULL,
                item_id    INTEGER NOT NULL,
                item_name  TEXT    NOT NULL,
                price      INTEGER NOT NULL,
                created_at REAL    NOT NULL
            );
            CREATE TABLE IF NOT EXISTS points_seasons (   -- the top 3 of every finished season
                guild_id INTEGER NOT NULL,
                season   INTEGER NOT NULL,
                place    INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                points   INTEGER NOT NULL,
                ended_at REAL    NOT NULL,
                PRIMARY KEY (guild_id, season, place)
            );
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
        self._add_columns("points_config", {
            "manager_role_id": "INTEGER", "log_channel_id": "INTEGER", "recap_channel_id": "INTEGER",
            "recap_week": "TEXT", "bonus_multiplier": "INTEGER", "bonus_until": "REAL",
            "monthly_seasons": "INTEGER", "season": "INTEGER", "season_started": "REAL",
        })
        self._migrate_legacy_dogs()

    def _add_columns(self, table: str, columns: dict[str, str]):
        """Adds columns that older databases don't have yet (CREATE TABLE IF NOT EXISTS skips existing tables)."""
        have = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns.items():
            if name not in have:
                self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
        self.conn.commit()

    def _migrate_legacy_dogs(self):
        """Renames catches of the old made-up dog rarities (Mutt, Cosmic Hound, ...) to the new sprite animals.
        Counts are added together if someone already has the new one. Safe to run on every start."""
        old_names = [name for name in LEGACY_DOGS if LEGACY_DOGS[name] != name]
        rows = self.conn.execute(
            f"SELECT guild_id, user_id, rarity, count FROM catches WHERE species = 'dog' "
            f"AND rarity IN ({','.join('?' * len(old_names))})", old_names
        ).fetchall()
        if rows:
            log.info("Renaming %d old dog catches to the new animals", len(rows))
        for r in rows:
            self.conn.execute(
                "INSERT INTO catches (guild_id, user_id, species, rarity, count) VALUES (?, ?, 'dog', ?, ?) "
                "ON CONFLICT(guild_id, user_id, species, rarity) DO UPDATE SET count = count + excluded.count",
                (r["guild_id"], r["user_id"], LEGACY_DOGS[r["rarity"]], r["count"]),
            )
            self.conn.execute(
                "DELETE FROM catches WHERE guild_id = ? AND user_id = ? AND species = 'dog' AND rarity = ?",
                (r["guild_id"], r["user_id"], r["rarity"]),
            )
        for old in old_names:  # favorites on profiles
            self.conn.execute("UPDATE profiles SET fav_rarity = ? WHERE fav_species = 'dog' AND fav_rarity = ?",
                              (LEGACY_DOGS[old], old))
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

    def caught_names(self, guild_id: int) -> set[str]:
        """Every animal anyone in this server has caught at least once."""
        return {r["rarity"] for r in self.conn.execute("SELECT DISTINCT rarity FROM catches WHERE guild_id = ?", (guild_id,))}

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
                    setattr(cfg, field, bool(row[field]) if field in ("reactions_on", "monthly_seasons") else row[field])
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

    def points_leaderboard(self, guild_id: int, since: float | None = None, limit: int = 10) -> list[tuple[int, int]]:
        """(user_id, points). Without `since`: current balances. With it: points received since then."""
        if since is None:
            rows = self.conn.execute(
                "SELECT user_id, points AS total FROM points_balances WHERE guild_id = ? AND points > 0 "
                "ORDER BY points DESC LIMIT ?", (guild_id, limit)
            )
        else:
            rows = self.conn.execute(
                f"SELECT to_id AS user_id, SUM(amount) AS total FROM points_log WHERE guild_id = ? AND created_at >= ? "
                f"AND kind IN {RECEIVED_KINDS} GROUP BY to_id HAVING total > 0 ORDER BY total DESC LIMIT ?", (guild_id, since, limit)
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

    def points_received_since(self, guild_id: int, user_id: int, since: float) -> int:
        row = self.conn.execute(
            f"SELECT COALESCE(SUM(amount), 0) AS t FROM points_log WHERE guild_id = ? AND to_id = ? "
            f"AND created_at >= ? AND kind IN {RECEIVED_KINDS}", (guild_id, user_id, since)).fetchone()
        return row["t"]

    def points_all_time(self, guild_id: int, user_id: int) -> tuple[int, int]:
        """(everything ever received, everything spent in the shop). Season resets don't change these."""
        row = self.conn.execute(
            f"SELECT COALESCE(SUM(CASE WHEN kind IN {RECEIVED_KINDS} AND amount > 0 THEN amount END), 0) AS earned, "
            f"COALESCE(-SUM(CASE WHEN kind = 'shop' THEN amount END), 0) AS spent "
            f"FROM points_log WHERE guild_id = ? AND to_id = ?", (guild_id, user_id)).fetchone()
        return row["earned"], row["spent"]

    def points_daily(self, guild_id: int, user_id: int, days: int = 30) -> list[int]:
        """Points received per day (UTC), oldest first, today last."""
        start = utc_today() - timedelta(days=days - 1)
        since = datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp()
        out = [0] * days
        for r in self.conn.execute(
                f"SELECT created_at, amount FROM points_log WHERE guild_id = ? AND to_id = ? AND created_at >= ? "
                f"AND kind IN {RECEIVED_KINDS} AND amount > 0", (guild_id, user_id, since)):
            i = (datetime.fromtimestamp(r["created_at"], timezone.utc).date() - start).days
            if 0 <= i < days:
                out[i] += r["amount"]
        return out

    def points_givers(self, guild_id: int, since: float, limit: int = 3) -> list[tuple[int, int]]:
        """Who gave the most (with /points give or reactions) since then."""
        rows = self.conn.execute(
            "SELECT from_id, SUM(amount) AS total FROM points_log WHERE guild_id = ? AND created_at >= ? "
            "AND kind IN ('give', 'react') GROUP BY from_id ORDER BY total DESC LIMIT ?", (guild_id, since, limit))
        return [(r["from_id"], r["total"]) for r in rows]

    def points_week_summary(self, guild_id: int, since: float) -> dict:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total, COUNT(DISTINCT from_id) AS givers, COUNT(DISTINCT to_id) AS receivers "
            "FROM points_log WHERE guild_id = ? AND created_at >= ? AND kind IN ('give', 'react', 'bonus')",
            (guild_id, since)).fetchone()
        best = self.conn.execute(
            "SELECT from_id, to_id, amount, reason FROM points_log WHERE guild_id = ? AND created_at >= ? "
            "AND kind = 'give' AND reason IS NOT NULL ORDER BY amount DESC, created_at DESC LIMIT 1",
            (guild_id, since)).fetchone()
        return {"total": row["total"], "givers": row["givers"], "receivers": row["receivers"], "highlight": best}

    def all_points_configs(self) -> list[int]:
        return [r["guild_id"] for r in self.conn.execute("SELECT guild_id FROM points_config")]

    # shop
    def shop_items(self, guild_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM shop_items WHERE guild_id = ? AND active = 1 ORDER BY price, name", (guild_id,)).fetchall()

    def shop_item(self, guild_id: int, item_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM shop_items WHERE guild_id = ? AND id = ? AND active = 1", (guild_id, item_id)).fetchone()

    def add_shop_item(self, guild_id: int, name: str, price: int, description: str | None, emoji: str | None,
                      role_id: int | None, stock: int | None) -> int:
        cur = self.conn.execute(
            "INSERT INTO shop_items (guild_id, name, price, description, emoji, role_id, stock) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (guild_id, name, price, description, emoji, role_id, stock))
        self.conn.commit()
        return cur.lastrowid

    def remove_shop_item(self, guild_id: int, item_id: int):
        # kept in the table (marked inactive) so old purchases still make sense
        self.conn.execute("UPDATE shop_items SET active = 0 WHERE guild_id = ? AND id = ?", (guild_id, item_id))
        self.conn.commit()

    def buy(self, guild_id: int, user_id: int, item: sqlite3.Row) -> int:
        """Takes the points, lowers the stock and saves the purchase. Returns the new balance."""
        _, balance = self.change_points(guild_id, user_id, user_id, -item["price"], "shop", item["name"])
        if item["stock"] is not None:
            self.conn.execute("UPDATE shop_items SET stock = stock - 1 WHERE id = ?", (item["id"],))
        self.conn.execute(
            "INSERT INTO shop_purchases (guild_id, user_id, item_id, item_name, price, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, item["id"], item["name"], item["price"], time.time()))
        self.conn.commit()
        return balance

    def purchases(self, guild_id: int, limit: int = 15) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM shop_purchases WHERE guild_id = ? ORDER BY created_at DESC LIMIT ?", (guild_id, limit)).fetchall()

    # seasons
    def end_season(self, guild_id: int) -> tuple[int, list[tuple[int, int]]]:
        """Saves the top 3, sets every balance back to 0 and starts the next season.
        Returns (the season that ended, its top 3 as (user_id, points))."""
        cfg = self.points_config(guild_id)
        top = self.points_leaderboard(guild_id, limit=3)
        now = time.time()
        for place, (uid, pts) in enumerate(top, start=1):
            self.conn.execute(
                "INSERT OR REPLACE INTO points_seasons (guild_id, season, place, user_id, points, ended_at) "
                "VALUES (?, ?, ?, ?, ?, ?)", (guild_id, cfg.season, place, uid, pts, now))
        self.conn.execute("UPDATE points_balances SET points = 0 WHERE guild_id = ?", (guild_id,))
        self.conn.commit()
        self.set_points_config(guild_id, season=cfg.season + 1, season_started=now)
        return cfg.season, top

    def season_badges(self, guild_id: int, user_id: int) -> list[tuple[int, int]]:
        rows = self.conn.execute(
            "SELECT season, place FROM points_seasons WHERE guild_id = ? AND user_id = ? ORDER BY season DESC",
            (guild_id, user_id))
        return [(r["season"], r["place"]) for r in rows]

    def season_results(self, guild_id: int, limit: int = 5) -> list[tuple[int, list[tuple[int, int]]]]:
        """The last few finished seasons: (season, [(user_id, points), ...top 3])."""
        out: dict[int, list] = {}
        for r in self.conn.execute(
                "SELECT season, place, user_id, points FROM points_seasons WHERE guild_id = ? ORDER BY season DESC, place",
                (guild_id,)):
            out.setdefault(r["season"], []).append((r["user_id"], r["points"]))
        return list(out.items())[:limit]

    # owner tools
    def reset_user(self, guild_id: int, user_id: int, what: str):
        tables = {
            "points": ["points_balances"],
            "levels": ["levels"],
            "catches": ["catches", "player_stats"],
        }
        chosen = sum(tables.values(), []) if what == "everything" else tables[what]
        for table in chosen:
            self.conn.execute(f"DELETE FROM {table} WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        if what in ("points", "everything"):
            self.conn.execute("DELETE FROM points_log WHERE guild_id = ? AND (to_id = ? OR from_id = ?)", (guild_id, user_id, user_id))
        self.conn.commit()

    def global_stats(self) -> dict:
        one = lambda q: self.conn.execute(q).fetchone()[0] or 0
        return {
            "catches": one("SELECT SUM(count) FROM catches"),
            "points": one(f"SELECT SUM(amount) FROM points_log WHERE kind IN ('give', 'react')"),
            "players": one("SELECT COUNT(*) FROM levels"),
            "messages": one("SELECT SUM(messages) FROM activity"),
            "spawn_servers": one("SELECT COUNT(*) FROM guild_config"),
        }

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
# Card images for animals (drawn in cards.py)
# --------------------------------------------------------------------------- #
def card_animal(a: Rarity, count: int = 1, locked: bool = False) -> CardAnimal:
    return CardAnimal(a.name, a.card_label, a.tier.label, a.sprite, count, locked)


@lru_cache(maxsize=32)
def spawn_card_png(name: str) -> bytes:
    """The small sprite picture on a spawn. It never changes, so each one is only drawn once."""
    return render_sprite(ANIMAL_BY_NAME[name.lower()].sprite)


def tier_groups(cards_for: dict[str, CardAnimal]) -> list[tuple[str, str, list[CardAnimal]]]:
    groups = []
    for i, t in enumerate(TIERS):
        chance = f"{t.weight / TOTAL_WEIGHT:.1%}".replace(".0%", "%")
        groups.append((t.label, f"{chance} spawn", [cards_for[a.name] for a in ANIMALS if a.tier_index == i]))
    return groups


def collection_png(member: discord.Member, caught: dict[tuple[str, str], int], accent: int) -> bytes:
    cards_for = {a.name: card_animal(a, caught.get((a.species, a.name), 0), not caught.get((a.species, a.name)))
                 for a in ANIMALS}
    found = sum(1 for a in ANIMALS if caught.get((a.species, a.name)))
    total = sum(caught.values())
    score = sum(RARITY_LOOKUP[k].points * n for k, n in caught.items() if k in RARITY_LOOKUP)
    subtitle = f"{found} / {DEX_TOTAL} found  ·  {total:,} animal{'' if total == 1 else 's'}  ·  {score:,} score"
    return render_collection(f"{clean_text(member.display_name) or member.name}'s Collection", subtitle,
                             tier_groups(cards_for), found / DEX_TOTAL, accent)


def dex_png(found_names: set[str]) -> bytes:
    """Every animal; Secret ones stay ??? until someone in the server has caught one."""
    cards_for = {a.name: card_animal(a, 0, a.tier_index == SECRET_TIER and a.name not in found_names) for a in ANIMALS}
    words = "  ·  ".join(f"{s.plural}: type {s.catch_word}" for s in SPECIES_LIST)
    return render_collection("Dex", f"{DEX_TOTAL} animals  ·  {words}", tier_groups(cards_for), None)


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
        self.last_chat_xp: dict[tuple[int, int], float] = {}  # (guild, user) -> last time chat gave XP
        self.voice_since: dict[tuple[int, int], float] = {}   # (guild, user) -> when we last counted their voice time

    async def setup_hook(self):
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
        self.points_loop.start()

    async def close(self):
        self.save_voice_time()
        await super().close()

    def schedule_next(self, channel_id: int, soon: bool = False):
        delay = random.randint(10, 30) if soon else random.randint(MIN_SPAWN_SECONDS, MAX_SPAWN_SECONDS)
        self.next_spawn[channel_id] = time.time() + delay

    async def spawn_animal(self, channel: discord.TextChannel, rarity: Rarity | None = None):
        rarity = rarity or roll_animal()
        species = SPECIES[rarity.species]
        tier = rarity.tier
        hype = f"🚨 **{tier.label.upper()} ALERT!** 🚨\n" if rarity.tier_index >= HYPE_TIER else ""
        embed = discord.Embed(
            title=f"A wild {rarity.name} appeared!",
            description=f"{hype}Quick, type **`{species.catch_word}`** to catch it!",
            color=rarity.color,
        )
        embed.set_author(name=f"{species.emoji} Wild {species.name}  ·  {tier.icon} {tier.label}")
        embed.set_footer(text=f"{tier.label} animals spawn {tier.weight / TOTAL_WEIGHT:.1%} of the time  ·  "
                              f"worth {rarity.points} score and {tier.xp} XP")
        embed.set_thumbnail(url="attachment://spawn.png")  # small, in the corner
        png = await asyncio.to_thread(spawn_card_png, rarity.name)
        msg = await channel.send(embed=embed, file=discord.File(io.BytesIO(png), filename="spawn.png"))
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
            title=f"{rarity.name} caught!",
            description=f"{user.mention} caught it in **{seconds:.2f}s**" + ("  ·  🆕 **New to their Dex!**" if is_new else ""),
            color=rarity.color,
        )
        caught.set_author(name=f"{SPECIES[rarity.species].emoji} {SPECIES[rarity.species].name}  ·  {tier.icon} {tier.label}")
        caught.add_field(name="Score", value=f"+{rarity.points}")
        caught.add_field(name="XP", value=f"+{tier.xp}")
        caught.add_field(name="Dex", value=f"{found}/{DEX_TOTAL}")
        caught.set_footer(text=f"{user.display_name} now has {owned}× {rarity.name}", icon_url=user.display_avatar.url)
        caught.set_thumbnail(url="attachment://spawn.png")  # the sprite stays attached to the message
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
        multiplier, _, _ = await give_points(guild, payload.member, target, 1, "react", "reaction")
        await self.grant_xp(guild, target.id, multiplier * XP_PER_POINT, guild.get_channel(payload.channel_id))

    # ----- points: bonus events ending, the weekly recap, monthly seasons ----- #
    @tasks.loop(minutes=10)
    async def points_loop(self):
        now = datetime.now(timezone.utc)
        week = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
        for gid in self.db.all_points_configs():
            guild = self.get_guild(gid)
            if guild is None:
                continue
            cfg = self.db.points_config(gid)
            try:
                if cfg.bonus_multiplier > 1 and 0 < cfg.bonus_until <= now.timestamp():
                    self.db.set_points_config(gid, bonus_multiplier=1, bonus_until=0)
                    await log_event(guild, "🔥 The bonus event is over.", 0xFF9F43)
                if cfg.recap_channel_id and now.weekday() == 0 and cfg.recap_week != week:
                    self.db.set_points_config(gid, recap_week=week)  # first, so a failure doesn't post it again and again
                    channel = guild.get_channel(cfg.recap_channel_id)
                    if channel:
                        await channel.send(**await build_recap(guild), allowed_mentions=discord.AllowedMentions.none())
                if cfg.monthly_seasons and cfg.season_started:
                    started = datetime.fromtimestamp(cfg.season_started, timezone.utc)
                    if (started.year, started.month) != (now.year, now.month):
                        await finish_season(guild, None, None)
            except Exception:
                log.exception("Points loop failed for %s", guild.name)

    @points_loop.before_loop
    async def before_points_loop(self):
        await self.wait_until_ready()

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
@app_commands.describe(animal="Optional: pick the animal", tier="Optional: pick a tier (a random animal from it)")
@app_commands.choices(
    animal=[app_commands.Choice(name=f"{a.name} ({a.tier.label})", value=a.name) for a in ANIMALS],
    tier=[app_commands.Choice(name=t.label, value=i) for i, t in enumerate(TIERS)],
)
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def forcespawn_cmd(
    interaction: discord.Interaction,
    animal: app_commands.Choice[str] | None = None,
    tier: app_commands.Choice[int] | None = None,
):
    if interaction.channel_id in bot.active:
        await interaction.response.send_message("There's already an animal here waiting to be caught!", ephemeral=True)
        return
    chosen = ANIMAL_BY_NAME[animal.value.lower()] if animal else roll_animal(tier.value if tier else None)
    await interaction.response.send_message(f"Spawning a {chosen.name}...", ephemeral=True)
    await bot.spawn_animal(interaction.channel, chosen)


# ----- layout helpers ----- #
MEDALS = ["🥇", "🥈", "🥉"]


def progress_bar(fraction: float, length: int = 10) -> str:
    filled = round(max(0.0, min(1.0, fraction)) * length)
    return "▰" * filled + "▱" * (length - filled)


def rank_prefix(i: int) -> str:
    return MEDALS[i] if i < 3 else f"`#{i + 1:>2}`"


async def require_admin(interaction: discord.Interaction) -> bool:
    """Discord can only hide whole command groups, so admin-only subcommands check here. The bot owner always may."""
    if interaction.user.guild_permissions.manage_guild or await is_bot_owner(interaction.user):
        return True
    await interaction.response.send_message("Only admins (Manage Server) can do that.", ephemeral=True)
    return False


def roles_text(roles: list[discord.Role]) -> str:
    return f"\n🎖️ New role: {', '.join(r.mention for r in roles)}!" if roles else ""


@bot.tree.command(name="collection", description="See the animals you (or someone else) caught")
@app_commands.guild_only()
async def collection_cmd(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    await interaction.response.defer()
    caught = bot.db.collection(interaction.guild_id, user.id)
    png = await asyncio.to_thread(collection_png, user, caught, bot.db.profile(interaction.guild_id, user.id).color)
    await interaction.followup.send(file=discord.File(io.BytesIO(png), filename="collection.png"))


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
        await points_leaderboard.callback(interaction, None)  # the podium picture from /points leaderboard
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


@bot.tree.command(name="dex", description="Every animal you can catch, by rarity")
@app_commands.guild_only()
async def dex_cmd(interaction: discord.Interaction):
    await interaction.response.defer()
    found = bot.db.caught_names(interaction.guild_id)
    png = await asyncio.to_thread(dex_png, found)
    await interaction.followup.send(file=discord.File(io.BytesIO(png), filename="dex.png"))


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
        favorite=(fav.name, fav.tier.label, fav.color, fav.sprite) if fav else None,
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


# ----- the profile hub: one message with buttons to switch between cards ----- #
COLOR_EMOJI = {
    "Leash Orange": "🟧", "Sky Blue": "🟦", "Mint": "🟩", "Rose": "🌸", "Lavender": "🟪",
    "Gold": "🟨", "Crimson": "🟥", "Lime": "🍏", "Teal": "🌊", "Snow": "⬜",
}
HUB_TABS = [("profile", "Profile", "🪪"), ("rank", "Rank card", "🏷️"), ("collection", "Collection", "🐾")]


async def hub_file(guild: discord.Guild, member: discord.Member, tab: str) -> discord.File:
    if tab == "collection":
        caught = bot.db.collection(guild.id, member.id)
        png = await asyncio.to_thread(collection_png, member, caught, bot.db.profile(guild.id, member.id).color)
        return discord.File(io.BytesIO(png), filename="collection.png")
    return await build_profile_card(guild, member, small=(tab == "rank"))


class HubView(discord.ui.View):
    """Buttons under a /profile message. Only the person who opened it can press them."""

    def __init__(self, opener: discord.Member, target: discord.Member, tab: str = "profile"):
        super().__init__(timeout=600)
        self.opener, self.target, self.tab = opener, target, tab
        self.message: discord.Message | None = None
        self.build()

    def build(self):
        self.clear_items()
        for key, label, emoji in HUB_TABS:
            button = discord.ui.Button(label=label, emoji=emoji, row=0,
                                       style=discord.ButtonStyle.primary if key == self.tab else discord.ButtonStyle.secondary)
            button.callback = self.make_switch(key)
            self.add_item(button)
        if self.target.id == self.opener.id:
            button = discord.ui.Button(label="Customize", emoji="🎨", style=discord.ButtonStyle.success, row=0)
            button.callback = self.open_customize
            self.add_item(button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.opener.id:
            return True
        await interaction.response.send_message("This isn't your menu. Open your own with `/profile`! 🐾", ephemeral=True)
        return False

    def make_switch(self, tab: str):
        async def switch(interaction: discord.Interaction):
            self.tab = tab
            self.build()
            await interaction.response.defer()  # drawing can take a second
            file = await hub_file(interaction.guild, self.target, tab)
            await interaction.edit_original_response(attachments=[file], view=self)
        return switch

    async def open_customize(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        panel = CustomizeView(interaction.user, hub=self)
        await interaction.followup.send(**await panel.render(interaction.guild), ephemeral=True)

    async def refresh(self, guild: discord.Guild):
        """Redraw the hub's picture (after a change in Customize)."""
        if self.message and self.tab in ("profile", "rank"):
            try:
                await self.message.edit(attachments=[await hub_file(guild, self.target, self.tab)], view=self)
            except discord.HTTPException:
                pass

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=None)  # buttons disappear after 10 minutes of no use
            except discord.HTTPException:
                pass


@bot.tree.command(name="profile", description="Your profile hub: profile card, rank card, collection and customizing")
@app_commands.guild_only()
async def profile_cmd(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    if user.bot:
        await interaction.response.send_message("Bots don't have profiles. 🤖", ephemeral=True)
        return
    await interaction.response.defer()
    view = HubView(interaction.user, user)
    try:
        file = await hub_file(interaction.guild, user, "profile")
    except Exception:
        log.exception("Drawing the profile card failed")
        await interaction.followup.send("Something went wrong drawing that profile card. 😿")
        return
    view.message = await interaction.followup.send(file=file, view=view, wait=True)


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


# ----- customizing: drop-down menus, only visible to the person themselves ----- #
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


class BioModal(discord.ui.Modal, title="Edit your bio"):
    bio = discord.ui.TextInput(label="Bio (leave empty to remove it)", style=discord.TextStyle.paragraph,
                               max_length=BIO_MAX, required=False)

    def __init__(self, panel: "CustomizeView", current: str):
        super().__init__()
        self.panel = panel
        self.bio.default = current

    async def on_submit(self, interaction: discord.Interaction):
        bot.db.set_profile(interaction.guild_id, interaction.user.id, bio=" ".join(str(self.bio.value).split()))
        await self.panel.update(interaction, "✅ Bio saved!")


class HexModal(discord.ui.Modal, title="Custom colour"):
    hex_code = discord.ui.TextInput(label="Hex colour code", placeholder="#FF9F43", min_length=6, max_length=7)

    def __init__(self, panel: "CustomizeView"):
        super().__init__()
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction):
        value = parse_color(str(self.hex_code.value))
        if value is None:
            await self.panel.update(interaction, f"❌ `{self.hex_code.value}` isn't a colour code. Use 6 characters like `#FF9F43`.")
            return
        bot.db.set_profile(interaction.guild_id, interaction.user.id, color=value)
        await self.panel.update(interaction, "✅ Colour saved!")


class CustomizeView(discord.ui.View):
    """The customize panel: a preview of your card with drop-downs for theme, colour and favorite."""

    def __init__(self, user: discord.Member, hub: HubView | None = None):
        super().__init__(timeout=600)
        self.user, self.hub = user, hub

    def build(self, guild_id: int):
        self.clear_items()
        prof = bot.db.profile(guild_id, self.user.id)
        level = level_info(bot.db.xp(guild_id, self.user.id))[0]

        themes = discord.ui.Select(placeholder="🖼️ Background theme", row=0, options=[
            discord.SelectOption(
                label=t.name, value=t.key, default=t.key == prof.theme,
                emoji="🎨" if level >= t.unlock_level else "🔒",
                description="Unlocked" if level >= t.unlock_level else f"Unlocks at level {t.unlock_level} (you're {level})",
            ) for t in THEMES
        ])
        themes.callback = self.pick_theme
        self.add_item(themes)

        named = next((n for n, v in NAMED_COLORS.items() if v == prof.color), None)
        colors = discord.ui.Select(placeholder="🎨 Accent colour", row=1, options=[
            discord.SelectOption(label=n, value=n, emoji=COLOR_EMOJI.get(n), default=n == named) for n in NAMED_COLORS
        ] + [discord.SelectOption(label="Custom colour…", value="custom", emoji="✏️",
                                  description=f"Your own hex code (now #{prof.color:06X})" if not named else "Type a hex code like #FF9F43",
                                  default=named is None)])
        colors.callback = self.pick_color
        self.add_item(colors)

        caught = bot.db.collection(guild_id, self.user.id)
        animals = sorted((RARITY_LOOKUP[k] for k in caught if k in RARITY_LOOKUP), key=lambda a: (-a.tier_index, a.name))[:24]
        if animals:
            options = [discord.SelectOption(label="No favorite", value="none", emoji="➖", default=prof.favorite is None)]
            options += [discord.SelectOption(
                label=a.name, value=a.name, emoji=a.emoji, default=prof.favorite is not None and prof.favorite.name == a.name,
                description=f"{a.tier.label} {SPECIES[a.species].name.lower()}  ·  you have {caught[(a.species, a.name)]}",
            ) for a in animals]
            fav = discord.ui.Select(placeholder="⭐ Favorite animal", row=2, options=options)
            fav.callback = self.pick_favorite
        else:
            fav = discord.ui.Select(placeholder="⭐ Favorite animal: catch one first!", row=2, disabled=True,
                                    options=[discord.SelectOption(label="Nothing caught yet", value="none")])
        self.add_item(fav)

        bio = discord.ui.Button(label="Edit bio", emoji="✏️", style=discord.ButtonStyle.secondary, row=3)
        bio.callback = self.edit_bio
        self.add_item(bio)
        done = discord.ui.Button(label="Done", emoji="✅", style=discord.ButtonStyle.success, row=3)
        done.callback = self.done
        self.add_item(done)

    async def render(self, guild: discord.Guild, note: str = "") -> dict:
        """Everything for sending or editing the panel message."""
        self.build(guild.id)
        card = await build_profile_card(guild, self.user)
        text = "**🎨 Customize your profile**\nPick from the menus below. The preview updates straight away (only you can see this)."
        if note:
            text += f"\n\n{note}"
        return {"content": text, "file": card, "view": self}

    async def update(self, interaction: discord.Interaction, note: str = ""):
        await interaction.response.defer()
        parts = await self.render(interaction.guild, note)
        await interaction.edit_original_response(content=parts["content"], attachments=[parts["file"]], view=self)
        if self.hub:
            await self.hub.refresh(interaction.guild)

    async def pick_theme(self, interaction: discord.Interaction):
        key = interaction.data["values"][0]
        theme = THEME_LOOKUP[key]
        level = level_info(bot.db.xp(interaction.guild_id, interaction.user.id))[0]
        if level < theme.unlock_level:
            await self.update(interaction, f"🔒 **{theme.name}** unlocks at level {theme.unlock_level}. You're level {level}, keep going!")
            return
        bot.db.set_profile(interaction.guild_id, interaction.user.id, theme=key)
        await self.update(interaction, f"✅ Theme set to **{theme.name}**!")

    async def pick_color(self, interaction: discord.Interaction):
        choice = interaction.data["values"][0]
        if choice == "custom":
            await interaction.response.send_modal(HexModal(self))
            return
        bot.db.set_profile(interaction.guild_id, interaction.user.id, color=NAMED_COLORS[choice])
        await self.update(interaction, f"✅ Colour set to **{choice}**!")

    async def pick_favorite(self, interaction: discord.Interaction):
        choice = interaction.data["values"][0]
        if choice == "none":
            bot.db.set_profile(interaction.guild_id, interaction.user.id, fav_species=None, fav_rarity=None)
            await self.update(interaction, "✅ Favorite removed.")
            return
        animal = ANIMAL_BY_NAME.get(choice.lower())
        if animal is None or bot.db.catch_count(interaction.guild_id, interaction.user.id, animal) == 0:
            await self.update(interaction, "❌ You can only pick an animal you've caught.")
            return
        bot.db.set_profile(interaction.guild_id, interaction.user.id, fav_species=animal.species, fav_rarity=animal.name)
        await self.update(interaction, f"✅ **{animal.name}** is now your favorite!")

    async def edit_bio(self, interaction: discord.Interaction):
        await interaction.response.send_modal(BioModal(self, bot.db.profile(interaction.guild_id, interaction.user.id).bio))

    async def done(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(content="✅ All saved! Show it off with `/profile`.", view=None)


@bot.tree.command(name="customize", description="Change your profile card with menus: theme, colour, favorite and bio")
@app_commands.guild_only()
async def customize_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True, thinking=True)
    panel = CustomizeView(interaction.user)
    await interaction.followup.send(**await panel.render(interaction.guild), ephemeral=True)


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
    embed.add_field(name="🪪 Profile", value="`/profile` your hub: cards, collection, customize\n`/rank` small card\n`/customize` menus for theme, colour, favorite, bio\n`/levels rewards list` what levels unlock\n`/serverstats` server activity", inline=True)
    embed.add_field(name="⭐ Points", value="`/points give` thank someone\n`/points balance` your points card\n`/points leaderboard`\n"
                                           "`/points history`\n`/shop` spend points\n`/points season info`", inline=True)
    embed.add_field(name="🛠️ Admins", value="`/setup` `/stop` `/forcespawn`\n`/points config` `/points rewards`\n"
                                           "`/levels settings` `/levels rewards` `/levels set`", inline=False)
    embed.add_field(name="🧑‍💼 Admins & Points Managers", value="`/points add` `/points remove`\n`/shop-manage add|remove|purchases`\n"
                                                             "`/points bonus start|stop` `/points season end` `/points recap`", inline=False)
    if bot.user:
        embed.set_thumbnail(url=bot.user.display_avatar.url)
    await interaction.response.send_message(embed=embed, ephemeral=True)


# --------------------------------------------------------------------------- #
# /points commands (a general points system: give points for anything)
# --------------------------------------------------------------------------- #
points_group = app_commands.Group(name="points", description="Give each other points", guild_only=True)
config_group = app_commands.Group(name="config", description="Points settings (admins)", parent=points_group)
rewards_group = app_commands.Group(name="rewards", description="Roles people get at a number of points", parent=points_group)
bonus_group = app_commands.Group(name="bonus", description="Bonus events: everyone gets 2x or 3x points for a while", parent=points_group)
season_group = app_commands.Group(name="season", description="Seasons: points reset, winners get a badge", parent=points_group)


# ----- helpers: who may do what, avatars, the log channel ----- #
async def is_bot_owner(user: discord.abc.User) -> bool:
    """The bot's owner in the Developer Portal (or a team member), or anyone in OWNER_IDS."""
    if user.id in OWNER_IDS:
        return True
    try:
        return await bot.is_owner(user)
    except Exception:
        return False


async def require_manager(interaction: discord.Interaction) -> bool:
    """Admins (Manage Server), the Points Manager role, or the bot owner."""
    user = interaction.user
    cfg = bot.db.points_config(interaction.guild_id)
    if user.guild_permissions.manage_guild or (cfg.manager_role_id and any(r.id == cfg.manager_role_id for r in user.roles)) \
            or await is_bot_owner(user):
        return True
    who = f"admins and the <@&{cfg.manager_role_id}> role" if cfg.manager_role_id else "admins (Manage Server)"
    await interaction.response.send_message(f"Only {who} can do that.", ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())
    return False


_avatar_cache: dict[str, bytes] = {}


async def avatar_of(user: discord.abc.User | None) -> bytes | None:
    if user is None:
        return None
    asset = user.display_avatar.replace(size=128, static_format="png")
    key = str(asset.url)
    if key not in _avatar_cache:
        try:
            _avatar_cache[key] = await asset.read()
        except Exception:
            return None
        if len(_avatar_cache) > 300:  # keep memory small
            _avatar_cache.pop(next(iter(_avatar_cache)))
    return _avatar_cache[key]


async def find_user(guild: discord.Guild, user_id: int) -> discord.abc.User | None:
    user = guild.get_member(user_id) or bot.get_user(user_id)
    if user is None:
        try:
            user = await bot.fetch_user(user_id)
        except discord.HTTPException:
            return None
    return user


async def person(guild: discord.Guild, user_id: int, value: str = "") -> Person:
    user = await find_user(guild, user_id)
    name = user.display_name if user else "Someone who left"
    return Person(name, await avatar_of(user), value)


async def log_event(guild: discord.Guild, text: str, color: int = 0x607D8B, actor: discord.abc.User | None = None):
    """Posts to the server's points log channel, if it has one."""
    cfg = bot.db.points_config(guild.id)
    channel = guild.get_channel(cfg.log_channel_id) if cfg.log_channel_id else None
    if channel is None:
        return
    embed = discord.Embed(description=text, color=color, timestamp=datetime.now(timezone.utc))
    if actor:
        embed.set_author(name=actor.display_name, icon_url=actor.display_avatar.url)
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        log.warning("Can't post in the log channel of %s", guild.name)


def ago(timestamp: float) -> str:
    seconds = max(0, time.time() - timestamp)
    for size, unit in ((86400 * 7, "w"), (86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{int(seconds // size)}{unit} ago"
    return "just now"


def png_file(png: bytes, name: str) -> discord.File:
    return discord.File(io.BytesIO(png), filename=name)


async def give_points(guild: discord.Guild, giver: discord.Member, target: discord.Member, amount: int,
                      kind: str, reason: str | None) -> tuple[int, int, list[discord.Role]]:
    """Gives points (with the bonus event, if one is on). Returns (bonus multiplier, new balance, new roles)."""
    cfg = bot.db.points_config(guild.id)
    multiplier = cfg.bonus_active()
    _, balance = bot.db.change_points(guild.id, giver.id, target.id, amount, kind, reason)
    if multiplier > 1:  # the extra is saved separately, so it doesn't count against the giver's daily limit
        _, balance = bot.db.change_points(guild.id, giver.id, target.id, amount * (multiplier - 1), "bonus", reason)
    new_roles = await bot.update_reward_roles(guild, target.id, balance)
    return multiplier, balance, new_roles


# ----- /points give ----- #
@points_group.command(name="give", description="Give someone points")
@app_commands.describe(user="Who gets the points", amount="How many (default 1)", reason="Why? (optional)")
async def points_give(interaction: discord.Interaction, user: discord.Member,
                      amount: app_commands.Range[int, 1, 1000] = 1, reason: app_commands.Range[str, 1, 200] | None = None):
    problem = bot.check_give(interaction.guild_id, interaction.user, user, amount)
    if problem:
        await interaction.response.send_message(problem, ephemeral=True)
        return
    await interaction.response.defer()
    cfg = bot.db.points_config(interaction.guild_id)
    multiplier, balance, new_roles = await give_points(interaction.guild, interaction.user, user, amount, "give", reason)
    total = amount * multiplier

    lines = [f"**{interaction.user.display_name}** gave **{total} {cfg.emoji} {cfg.name}** to {user.mention}"
             + (f"  ·  🔥 {multiplier}x bonus!" if multiplier > 1 else "")]
    if reason:
        lines.append(f"> {reason}")
    if new_roles:
        lines.append(roles_text(new_roles).strip())
    embed = discord.Embed(description="\n".join(lines), color=0xFFC83D if total >= 5 or multiplier > 1 else 0x5865F2)
    giver_p, receiver_p = await asyncio.gather(person(interaction.guild, interaction.user.id), person(interaction.guild, user.id))
    png = await asyncio.to_thread(render_give, giver_p, receiver_p, amount, cfg.name, multiplier, total >= 5 or multiplier > 1)
    embed.set_image(url="attachment://give.png")
    embed.set_footer(text=f"{user.display_name} now has {balance:,} {cfg.name}  ·  "
                          f"you can give {bot.points_left_today(interaction.guild_id, interaction.user.id)} more today")
    await interaction.followup.send(content=user.mention, embed=embed, file=png_file(png, "give.png"),
                                    allowed_mentions=discord.AllowedMentions(users=[user]))
    await bot.grant_xp(interaction.guild, user.id, total * XP_PER_POINT, interaction.channel)


# ----- /points balance: the points card ----- #
async def build_points_card(guild: discord.Guild, member: discord.Member) -> discord.File:
    gid, uid = guild.id, member.id
    cfg = bot.db.points_config(gid)
    prof = bot.db.profile(gid, uid)
    balance = bot.db.points_balance(gid, uid)
    week = time.time() - 7 * 86400
    earned, spent = bot.db.points_all_time(gid, uid)
    next_reward = next(((rid, t) for rid, t in bot.db.reward_roles(gid) if t > balance), None)
    role = guild.get_role(next_reward[0]) if next_reward else None
    data = PointsCardData(
        display_name=member.display_name, username=member.name, avatar=await avatar_of(member),
        accent=prof.color, theme=prof.theme, balance=balance, points_name=cfg.name,
        rank=bot.db.points_rank(gid, uid),
        received_week=bot.db.points_received_since(gid, uid, week),
        given_week=bot.db.points_given_since(gid, uid, week),
        all_time=earned, spent=spent, daily=bot.db.points_daily(gid, uid, 30),
        days_labels=(short_date(utc_today() - timedelta(days=29)), "Today"),
        next_reward=(role.name if role else "a role", next_reward[1]) if next_reward else None,
        badges=bot.db.season_badges(gid, uid), bonus=cfg.bonus_active(),
    )
    return png_file(await asyncio.to_thread(render_points_card, data), "points.png")


@points_group.command(name="balance", description="Your points card: balance, rank, rewards and badges")
async def points_balance(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    if user.bot:
        await interaction.response.send_message("Bots don't have points. 🤖", ephemeral=True)
        return
    await interaction.response.defer()
    cfg = bot.db.points_config(interaction.guild_id)
    text = None
    if user == interaction.user:
        text = f"You can still give **{bot.points_left_today(interaction.guild_id, user.id)}** {cfg.emoji} {cfg.name} today."
    await interaction.followup.send(content=text, file=await build_points_card(interaction.guild, user))


# ----- /points leaderboard: the podium ----- #
async def podium_file(guild: discord.Guild, rows: list[tuple[int, int]], title: str, subtitle: str,
                      me: str | None, unit: str) -> discord.File:
    people = await asyncio.gather(*(person(guild, uid, f"{pts:,} {unit}") for uid, pts in rows[:10]))
    png = await asyncio.to_thread(render_podium, title, subtitle, list(people), me)
    return png_file(png, "leaderboard.png")


@points_group.command(name="leaderboard", description="Who has the most points")
@app_commands.describe(period="All time (current balances), or points received in the last 7 or 30 days")
@app_commands.choices(period=[
    app_commands.Choice(name="This season (balances)", value=0),
    app_commands.Choice(name="Last 7 days", value=7),
    app_commands.Choice(name="Last 30 days", value=30),
])
async def points_leaderboard(interaction: discord.Interaction, period: app_commands.Choice[int] | None = None):
    days = period.value if period else 0
    gid = interaction.guild_id
    cfg = bot.db.points_config(gid)
    board = bot.db.points_leaderboard(gid, time.time() - days * 86400 if days else None, limit=1000)
    if not board:
        await interaction.response.send_message(f"Nobody has any {cfg.name} yet! Use `/points give` to start.")
        return
    await interaction.response.defer()
    mine = next(((i, pts) for i, (uid, pts) in enumerate(board) if uid == interaction.user.id), None)
    me = f"You: #{mine[0] + 1}  ·  {mine[1]:,} {cfg.name}" if mine else f"You're not on this board yet"
    if mine and mine[0] < 10:
        me = None  # already on the picture
    subtitle = (f"Last {days} days" if days else f"Season {cfg.season}") + f"  ·  {interaction.guild.name}"
    await interaction.followup.send(file=await podium_file(interaction.guild, board, f"Top {cfg.name}", subtitle, me, cfg.name))


# ----- /points history: the timeline ----- #
@points_group.command(name="history", description="The last 10 points given or received")
async def points_history(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    gid = interaction.guild_id
    cfg = bot.db.points_config(gid)
    rows = [r for r in bot.db.points_history(gid, user.id, limit=20)
            if not (r["kind"] == "bonus" and r["to_id"] != user.id)][:10]  # a giver's bonus isn't their change
    if not rows:
        await interaction.response.send_message(f"No {cfg.name} history for {user.display_name} yet.", ephemeral=True)
        return
    await interaction.response.defer()
    entries = []
    for r in rows:
        received = r["to_id"] == user.id
        other_id = r["from_id"] if received else r["to_id"]
        other = await person(interaction.guild, other_id)
        amount, reason = r["amount"], r["reason"] or ""
        if r["kind"] == "shop":
            kind, text, other, reason = "shop", f"bought {r['reason']}", await person(interaction.guild, user.id), ""
        elif r["kind"] == "admin":
            kind, text = "admin", f"{'added' if amount > 0 else 'removed'} by {other.name}"
        elif r["kind"] == "bonus":
            kind, text, reason = "bonus", f"bonus event, from {other.name}", ""
        elif received:
            kind, text = "in", f"from {other.name}" + (" (reaction)" if r["kind"] == "react" else "")
        else:
            kind, text, amount = "out", f"to {other.name}" + (" (reaction)" if r["kind"] == "react" else ""), -amount
        if r["kind"] == "react":
            reason = ""
        entries.append(HistoryRow(kind, other, amount, text, reason, ago(r["created_at"])))
    title = f"{user.display_name}'s {cfg.name} history"
    subtitle = f"Balance: {bot.db.points_balance(gid, user.id):,} {cfg.name}  ·  last {len(entries)} changes"
    png = await asyncio.to_thread(render_history, title, subtitle, entries, bot.db.profile(gid, user.id).color)
    await interaction.followup.send(file=png_file(png, "history.png"))


# ----- managers: add / remove ----- #
@points_group.command(name="add", description="Add points to someone (admins and Points Managers)")
async def points_add(interaction: discord.Interaction, user: discord.Member,
                     amount: app_commands.Range[int, 1, 1_000_000], reason: str | None = None):
    if not await require_manager(interaction):
        return
    cfg = bot.db.points_config(interaction.guild_id)
    _, balance = bot.db.change_points(interaction.guild_id, interaction.user.id, user.id, amount, "admin", reason)
    new_roles = await bot.update_reward_roles(interaction.guild, user.id, balance)
    await interaction.response.send_message(
        f"Added {cfg.fmt(amount)} to {user.mention}. They now have {cfg.fmt(balance)}." + roles_text(new_roles),
        allowed_mentions=discord.AllowedMentions.none(),
    )
    await log_event(interaction.guild, f"➕ Added **{amount:,}** {cfg.name} to {user.mention} (now {balance:,})"
                    + (f"\n> {reason}" if reason else ""), 0x3ED06E, interaction.user)


@points_group.command(name="remove", description="Take points away from someone (admins and Points Managers)")
async def points_remove(interaction: discord.Interaction, user: discord.Member,
                        amount: app_commands.Range[int, 1, 1_000_000], reason: str | None = None):
    if not await require_manager(interaction):
        return
    cfg = bot.db.points_config(interaction.guild_id)
    changed, balance = bot.db.change_points(interaction.guild_id, interaction.user.id, user.id, -amount, "admin", reason)
    await interaction.response.send_message(
        f"Removed {cfg.fmt(-changed)} from {user.mention}. They now have {cfg.fmt(balance)}.",
        allowed_mentions=discord.AllowedMentions.none(),
    )
    await log_event(interaction.guild, f"➖ Removed **{-changed:,}** {cfg.name} from {user.mention} (now {balance:,})"
                    + (f"\n> {reason}" if reason else ""), 0xFF6B6B, interaction.user)


# ----- settings ----- #
def channel_text(channel_id: int | None) -> str:
    return f"<#{channel_id}>" if channel_id else "Off"


@config_group.command(name="show", description="See the current points settings")
async def config_show(interaction: discord.Interaction):
    cfg = bot.db.points_config(interaction.guild_id)
    embed = discord.Embed(title="⚙️ Points settings", color=0x607D8B)
    embed.add_field(name="Name", value=f"{cfg.emoji} {cfg.name}")
    embed.add_field(name="Daily giving limit", value=str(cfg.daily_limit))
    embed.add_field(name="Cooldown per person", value=f"{cfg.cooldown_sec // 60} min")
    embed.add_field(name="Who can give", value=f"<@&{cfg.giver_role_id}> and admins" if cfg.giver_role_id else "Everyone")
    embed.add_field(name="Give by reacting", value=f"On (react with {cfg.emoji})" if cfg.reactions_on else "Off")
    embed.add_field(name="Points Managers", value=f"<@&{cfg.manager_role_id}>" if cfg.manager_role_id else "Only admins")
    embed.add_field(name="Log channel", value=channel_text(cfg.log_channel_id))
    embed.add_field(name="Weekly recap", value=channel_text(cfg.recap_channel_id))
    embed.add_field(name="Seasons", value=f"Season {cfg.season}" + (", ends every month" if cfg.monthly_seasons else ", ended by hand"))
    bonus = cfg.bonus_active()
    embed.add_field(name="Bonus event", value=f"🔥 {bonus}x until <t:{int(cfg.bonus_until)}:f>" if bonus > 1 else "None")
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
    manager_role="Points Managers: may add/remove points and run the shop, bonus events and seasons",
    log_channel="Where admin actions and shop purchases are posted",
    recap_channel="Where the weekly recap (Mondays) and season results are posted",
    monthly_seasons="End the season automatically on the 1st of every month",
    turn_off="Remove one of these settings",
)
@app_commands.choices(turn_off=[
    app_commands.Choice(name="Points Manager role", value="manager_role_id"),
    app_commands.Choice(name="Log channel", value="log_channel_id"),
    app_commands.Choice(name="Weekly recap", value="recap_channel_id"),
    app_commands.Choice(name="Giver role (everyone can give)", value="giver_role_id"),
])
async def config_set(
    interaction: discord.Interaction,
    name: app_commands.Range[str, 1, 32] | None = None,
    emoji: app_commands.Range[str, 1, 64] | None = None,
    daily_limit: app_commands.Range[int, 1, 1000] | None = None,
    cooldown_minutes: app_commands.Range[int, 0, 10080] | None = None,
    giver_role: discord.Role | None = None,
    everyone_can_give: bool | None = None,
    reactions: bool | None = None,
    manager_role: discord.Role | None = None,
    log_channel: discord.TextChannel | None = None,
    recap_channel: discord.TextChannel | None = None,
    monthly_seasons: bool | None = None,
    turn_off: app_commands.Choice[str] | None = None,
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
    if manager_role is not None:
        changes["manager_role_id"] = manager_role.id
    if log_channel is not None:
        changes["log_channel_id"] = log_channel.id
    if recap_channel is not None:
        changes["recap_channel_id"] = recap_channel.id
    if monthly_seasons is not None:
        changes["monthly_seasons"] = int(monthly_seasons)
        if monthly_seasons and not bot.db.points_config(interaction.guild_id).season_started:
            changes["season_started"] = time.time()
    if turn_off is not None:
        changes[turn_off.value] = None
    if not changes:
        await interaction.response.send_message("Nothing to change: fill in at least one option.", ephemeral=True)
        return
    bot.db.set_points_config(interaction.guild_id, **changes)
    await interaction.response.send_message("✅ Saved! See everything with `/points config show`.", ephemeral=True)
    nice = ", ".join(k.replace("_id", "").replace("_", " ") for k in changes if k != "season_started")
    await log_event(interaction.guild, f"⚙️ Changed points settings: {nice}", actor=interaction.user)


# ----- reward roles ----- #
def role_problem(guild: discord.Guild, role: discord.Role) -> str | None:
    me = guild.me
    if not me.guild_permissions.manage_roles or role >= me.top_role or role.managed:
        return (f"I can't hand out {role.mention}. I need the **Manage Roles** permission, and my own role must be "
                "**above** it in Server Settings → Roles.")
    return None


@rewards_group.command(name="add", description="Give a role automatically at a number of points (admins)")
async def rewards_add(interaction: discord.Interaction, role: discord.Role, points: app_commands.Range[int, 1, 1_000_000]):
    if not await require_admin(interaction):
        return
    problem = role_problem(interaction.guild, role)
    if problem:
        await interaction.response.send_message(problem, ephemeral=True)
        return
    bot.db.set_reward_role(interaction.guild_id, role.id, points)
    cfg = bot.db.points_config(interaction.guild_id)
    await interaction.response.send_message(f"🎖️ People now get {role.mention} at {cfg.fmt(points)}.", ephemeral=True)
    await log_event(interaction.guild, f"🎖️ Reward role {role.mention} at {points:,} {cfg.name}", actor=interaction.user)


@rewards_group.command(name="remove", description="Stop giving a role for points (admins)")
async def rewards_remove(interaction: discord.Interaction, role: discord.Role):
    if not await require_admin(interaction):
        return
    removed = bot.db.remove_reward_role(interaction.guild_id, role.id)
    msg = f"{role.mention} is no longer a reward. (People who have it keep it.)" if removed else f"{role.mention} wasn't a reward role."
    await interaction.response.send_message(msg, ephemeral=True)
    if removed:
        await log_event(interaction.guild, f"🎖️ {role.mention} is no longer a reward role", actor=interaction.user)


@rewards_group.command(name="list", description="See which roles you can earn with points")
async def rewards_list(interaction: discord.Interaction):
    cfg = bot.db.points_config(interaction.guild_id)
    rewards = bot.db.reward_roles(interaction.guild_id)
    if not rewards:
        await interaction.response.send_message("There are no reward roles yet.", ephemeral=True)
        return
    balance = bot.db.points_balance(interaction.guild_id, interaction.user.id)
    lines = [f"{'✅' if balance >= t else '🔒'} <@&{rid}> — {cfg.fmt(t)}" for rid, t in rewards]
    embed = discord.Embed(title="🎖️ Reward roles", description="\n".join(lines), color=0xFFC83D)
    embed.set_footer(text=f"You have {balance:,} {cfg.name}")
    await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


# ----- bonus events ----- #
@bonus_group.command(name="start", description="Start a bonus event: every point given counts 2x or 3x (managers)")
@app_commands.describe(multiplier="How much extra", hours="How long it lasts (1 to 168 hours)")
@app_commands.choices(multiplier=[app_commands.Choice(name="2x points", value=2), app_commands.Choice(name="3x points", value=3)])
async def bonus_start(interaction: discord.Interaction, multiplier: app_commands.Choice[int],
                      hours: app_commands.Range[int, 1, 168] = 24):
    if not await require_manager(interaction):
        return
    until = time.time() + hours * 3600
    bot.db.set_points_config(interaction.guild_id, bonus_multiplier=multiplier.value, bonus_until=until)
    cfg = bot.db.points_config(interaction.guild_id)
    embed = discord.Embed(
        title=f"🔥 {multiplier.value}x {cfg.name} event!",
        description=f"Every {cfg.emoji} given counts **{multiplier.value} times** until <t:{int(until)}:f> (<t:{int(until)}:R>).\n"
                    f"Thank someone with `/points give` or react with {cfg.emoji}!",
        color=0xFF9F43)
    await interaction.response.send_message(embed=embed)
    await log_event(interaction.guild, f"🔥 Started a {multiplier.value}x bonus for {hours}h", 0xFF9F43, interaction.user)


@bonus_group.command(name="stop", description="End the bonus event now (managers)")
async def bonus_stop(interaction: discord.Interaction):
    if not await require_manager(interaction):
        return
    if bot.db.points_config(interaction.guild_id).bonus_active() == 1:
        await interaction.response.send_message("There's no bonus event running.", ephemeral=True)
        return
    bot.db.set_points_config(interaction.guild_id, bonus_multiplier=1, bonus_until=0)
    await interaction.response.send_message("The bonus event has ended. Points count normally again.")
    await log_event(interaction.guild, "🔥 Stopped the bonus event", 0xFF9F43, interaction.user)


# ----- seasons ----- #
async def season_announcement(guild: discord.Guild, season: int, top: list[tuple[int, int]]) -> dict:
    cfg = bot.db.points_config(guild.id)
    medals = "\n".join(f"{MEDALS[i]} <@{uid}>  ·  {pts:,} {cfg.name}" for i, (uid, pts) in enumerate(top)) or "Nobody had points."
    embed = discord.Embed(
        title=f"🏆 Season {season} is over!",
        description=f"{medals}\n\nThe winners get a **Season {season}** badge on their points card. "
                    f"Everyone starts **Season {season + 1}** at 0. Good luck!",
        color=0xFFC83D)
    if not top:
        return {"embed": embed}
    embed.set_image(url="attachment://leaderboard.png")
    file = await podium_file(guild, top, f"Season {season} winners", guild.name, None, cfg.name)
    return {"embed": embed, "file": file}


async def finish_season(guild: discord.Guild, channel: discord.abc.Messageable | None, actor: discord.abc.User | None):
    season, top = bot.db.end_season(guild.id)
    cfg = bot.db.points_config(guild.id)
    targets = []
    if channel is not None:
        targets.append(channel)
    recap = guild.get_channel(cfg.recap_channel_id) if cfg.recap_channel_id else None
    if recap and recap not in targets:
        targets.append(recap)
    for target in targets:
        try:
            await target.send(**await season_announcement(guild, season, top), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass
    await log_event(guild, f"🏆 Season {season} ended; season {season + 1} started", 0xFFC83D, actor)


class ConfirmView(discord.ui.View):
    """Yes / cancel buttons for something that can't be undone."""

    def __init__(self, user_id: int, on_yes, yes_label: str):
        super().__init__(timeout=120)
        self.user_id, self.on_yes = user_id, on_yes
        self.yes.label = yes_label

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    @discord.ui.button(label="Yes", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="⏳ Working on it…", view=None)
        await self.on_yes(interaction)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Cancelled, nothing changed.", view=None)


@season_group.command(name="info", description="The current season and past winners")
async def season_info(interaction: discord.Interaction):
    cfg = bot.db.points_config(interaction.guild_id)
    lines = [f"We're in **Season {cfg.season}**" + (f", started <t:{int(cfg.season_started)}:D>." if cfg.season_started else ".")]
    lines.append("It ends automatically on the 1st of the month." if cfg.monthly_seasons else "An admin ends it with `/points season end`.")
    embed = discord.Embed(title="🏆 Seasons", description="\n".join(lines), color=0xFFC83D)
    for season, top in bot.db.season_results(interaction.guild_id):
        embed.add_field(name=f"Season {season}", value="\n".join(
            f"{MEDALS[i]} <@{uid}>  ·  {pts:,}" for i, (uid, pts) in enumerate(top)), inline=True)
    await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


@season_group.command(name="end", description="End the season: save the top 3, reset everyone's points to 0 (managers)")
async def season_end(interaction: discord.Interaction):
    if not await require_manager(interaction):
        return
    cfg = bot.db.points_config(interaction.guild_id)

    async def yes(i: discord.Interaction):
        await finish_season(i.guild, i.channel, i.user)
        await i.edit_original_response(content=f"✅ Season {cfg.season} ended.")
    await interaction.response.send_message(
        f"End **Season {cfg.season}**? The top 3 get a badge, and **everyone's {cfg.name} balance goes back to 0**. "
        f"All-time totals stay. This can't be undone.",
        view=ConfirmView(interaction.user.id, yes, f"End season {cfg.season}"), ephemeral=True)


# ----- weekly recap ----- #
async def build_recap(guild: discord.Guild) -> dict:
    cfg = bot.db.points_config(guild.id)
    since = time.time() - 7 * 86400
    summary = bot.db.points_week_summary(guild.id, since)
    start = utc_today() - timedelta(days=7)
    embed = discord.Embed(title=f"📅 Weekly {cfg.name} recap", color=0xFFC83D)
    if not summary["total"]:
        embed.description = f"A quiet week: nobody gave any {cfg.name}. Thank someone with `/points give`! {cfg.emoji}"
        return {"embed": embed}
    embed.description = (f"**{summary['total']:,}** {cfg.emoji} {cfg.name} given by **{summary['givers']}** "
                         f"{'person' if summary['givers'] == 1 else 'people'} to **{summary['receivers']}**.")
    givers = bot.db.points_givers(guild.id, since)
    if givers:
        embed.add_field(name="💝 Most generous", value="\n".join(
            f"{MEDALS[i]} <@{uid}>  ·  gave {n:,}" for i, (uid, n) in enumerate(givers)), inline=True)
    best = summary["highlight"]
    if best:
        embed.add_field(name="⭐ Highlight", value=f"<@{best['from_id']}> → <@{best['to_id']}> (+{best['amount']})\n> {best['reason']}",
                        inline=True)
    board = bot.db.points_leaderboard(guild.id, since)
    embed.set_image(url="attachment://leaderboard.png")
    file = await podium_file(guild, board, f"This week's top {cfg.name}", f"{short_date(start)} to {short_date(utc_today())}",
                             None, cfg.name)
    return {"embed": embed, "file": file}


@points_group.command(name="recap", description="Post the weekly recap here right now (managers)")
async def points_recap(interaction: discord.Interaction):
    if not await require_manager(interaction):
        return
    await interaction.response.defer()
    await interaction.followup.send(**await build_recap(interaction.guild), allowed_mentions=discord.AllowedMentions.none())


bot.tree.add_command(points_group)


# --------------------------------------------------------------------------- #
# /shop: spend points
# --------------------------------------------------------------------------- #
def item_line(item, cfg: PointsConfig) -> str:
    parts = [item["description"] or ""]
    if item["role_id"]:
        parts.append(f"🎖️ Gives <@&{item['role_id']}>")
    if item["stock"] is not None:
        parts.append("❌ Sold out" if item["stock"] <= 0 else f"📦 {item['stock']} left")
    return "\n".join(x for x in parts if x) or "​"


class ShopView(discord.ui.View):
    """The shop: a menu to pick an item, then a Buy button. Only visible to the person who opened it."""

    def __init__(self, member: discord.Member):
        super().__init__(timeout=300)
        self.member = member
        self.item_id: int | None = None

    def page(self) -> discord.Embed:
        gid = self.member.guild.id
        cfg = bot.db.points_config(gid)
        balance = bot.db.points_balance(gid, self.member.id)
        items = bot.db.shop_items(gid)
        self.clear_items()
        if self.item_id is not None:
            item = bot.db.shop_item(gid, self.item_id)
            if item is None:
                self.item_id = None
                return self.page()
            embed = discord.Embed(title=f"{item['emoji'] or '🛍️'} {item['name']}", description=item_line(item, cfg), color=0xB16BFF)
            embed.add_field(name="Price", value=cfg.fmt(item["price"]))
            embed.add_field(name="You have", value=cfg.fmt(balance))
            problem = self.problem(item, balance, cfg)
            if problem:
                embed.add_field(name="​", value=f"⚠️ {problem}", inline=False)
            buy = discord.ui.Button(label=f"Buy for {item['price']:,}", emoji="🛒", style=discord.ButtonStyle.success,
                                    disabled=problem is not None)
            buy.callback = self.buy
            back = discord.ui.Button(label="Back", style=discord.ButtonStyle.secondary)
            back.callback = self.back
            self.add_item(buy)
            self.add_item(back)
            return embed
        embed = discord.Embed(title=f"🛍️ {self.member.guild.name} shop",
                              description=f"You have {cfg.fmt(balance)}. Pick something from the menu below.", color=0xB16BFF)
        if not items:
            embed.description = "The shop is empty. Admins and Points Managers can add things with `/shop-manage add`."
            return embed
        for item in items[:25]:
            embed.add_field(name=f"{item['emoji'] or '🛍️'} {item['name']}  ·  {item['price']:,} {cfg.emoji}",
                            value=item_line(item, cfg), inline=False)
        menu = discord.ui.Select(placeholder="🛒 Pick an item", options=[
            discord.SelectOption(label=item["name"][:100], value=str(item["id"]), emoji=item["emoji"] or "🛍️",
                                 description=f"{item['price']:,} {cfg.name}" + ("  ·  sold out" if item["stock"] is not None and item["stock"] <= 0 else ""))
            for item in items[:25]
        ])
        menu.callback = self.pick
        self.add_item(menu)
        return embed

    def problem(self, item, balance: int, cfg: PointsConfig) -> str | None:
        if item["stock"] is not None and item["stock"] <= 0:
            return "Sold out."
        if item["role_id"] and any(r.id == item["role_id"] for r in self.member.roles):
            return "You already have this role."
        if balance < item["price"]:
            return f"You need {item['price'] - balance:,} more {cfg.name}."
        return None

    async def pick(self, interaction: discord.Interaction):
        self.item_id = int(interaction.data["values"][0])
        await interaction.response.edit_message(embed=self.page(), view=self)

    async def back(self, interaction: discord.Interaction):
        self.item_id = None
        await interaction.response.edit_message(embed=self.page(), view=self)

    async def buy(self, interaction: discord.Interaction):
        guild = interaction.guild
        cfg = bot.db.points_config(guild.id)
        item = bot.db.shop_item(guild.id, self.item_id)
        balance = bot.db.points_balance(guild.id, self.member.id)
        problem = "This item is gone." if item is None else self.problem(item, balance, cfg)
        if problem:
            await interaction.response.edit_message(content=f"⚠️ {problem}", embed=self.page(), view=self)
            return
        role = guild.get_role(item["role_id"]) if item["role_id"] else None
        if item["role_id"] and (role is None or role_problem(guild, role)):
            await interaction.response.edit_message(
                content="⚠️ I can't give that role right now, so nothing was bought. Tell an admin.", embed=self.page(), view=self)
            return
        balance = bot.db.buy(guild.id, self.member.id, item)
        if role:
            try:
                await self.member.add_roles(role, reason=f"Bought in the shop for {item['price']} {cfg.name}")
            except discord.HTTPException:
                bot.db.change_points(guild.id, self.member.id, self.member.id, item["price"], "admin", f"refund: {item['name']}")
                await interaction.response.edit_message(content="⚠️ I couldn't give the role, so you got your points back.",
                                                        embed=self.page(), view=self)
                return
        self.item_id = None
        await interaction.response.edit_message(
            content=f"✅ You bought **{item['name']}**! You have {cfg.fmt(balance)} left.", embed=self.page(), view=self)
        try:
            await interaction.channel.send(
                f"🛍️ {self.member.mention} bought **{item['emoji'] or ''} {item['name']}** for {cfg.fmt(item['price'])}!",
                allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass
        await log_event(guild, f"🛍️ {self.member.mention} bought **{item['name']}** for {item['price']:,} {cfg.name}"
                        + ("" if role else "\n(No role attached: hand this out yourself.)"), 0xB16BFF, self.member)


@bot.tree.command(name="shop", description="Spend your points on roles and rewards")
@app_commands.guild_only()
async def shop_cmd(interaction: discord.Interaction):
    view = ShopView(interaction.user)
    await interaction.response.send_message(embed=view.page(), view=view, ephemeral=True)


shop_manage = app_commands.Group(name="shop-manage", description="Set up the shop (admins and Points Managers)", guild_only=True)


def is_emoji(text: str) -> bool:
    """A normal emoji (like 💎) or a server emoji (<:name:123>)."""
    if re.fullmatch(r"<a?:\w{2,32}:\d{15,25}>", text):
        return True
    return 0 < len(text) <= 12 and all(ord(c) >= 0x2000 for c in text)


@shop_manage.command(name="add", description="Put something in the shop")
@app_commands.describe(name="What it's called", price="How many points it costs", description="Optional explanation",
                       emoji="Optional emoji", role="Optional: buying it gives this role",
                       stock="Optional: how many can be bought (empty = unlimited)")
async def shop_add(interaction: discord.Interaction, name: app_commands.Range[str, 1, 60], price: app_commands.Range[int, 1, 1_000_000],
                   description: app_commands.Range[str, 1, 200] | None = None, emoji: app_commands.Range[str, 1, 64] | None = None,
                   role: discord.Role | None = None, stock: app_commands.Range[int, 1, 10000] | None = None):
    if not await require_manager(interaction):
        return
    if role:
        problem = role_problem(interaction.guild, role)
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
    if emoji and not is_emoji(emoji.strip()):  # a menu only accepts a real emoji; anything else would break /shop
        await interaction.response.send_message(f"`{emoji}` isn't an emoji. Use one like 💎, or a server emoji.", ephemeral=True)
        return
    bot.db.add_shop_item(interaction.guild_id, name.strip(), price, description, emoji.strip() if emoji else None,
                         role.id if role else None, stock)
    cfg = bot.db.points_config(interaction.guild_id)
    await interaction.response.send_message(f"✅ **{name}** is in the shop for {cfg.fmt(price)}. See it with `/shop`.", ephemeral=True)
    await log_event(interaction.guild, f"🛍️ Added **{name}** to the shop for {price:,} {cfg.name}", 0xB16BFF, interaction.user)


async def shop_item_autocomplete(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    items = bot.db.shop_items(interaction.guild_id)
    return [app_commands.Choice(name=f"{i['name']} ({i['price']:,})"[:100], value=str(i["id"]))
            for i in items if current.lower() in i["name"].lower()][:25]


@shop_manage.command(name="remove", description="Take something out of the shop")
@app_commands.autocomplete(item=shop_item_autocomplete)
async def shop_remove(interaction: discord.Interaction, item: str):
    if not await require_manager(interaction):
        return
    found = bot.db.shop_item(interaction.guild_id, int(item)) if item.isdigit() else None
    if not found:
        await interaction.response.send_message("I can't find that item. Pick one from the list.", ephemeral=True)
        return
    bot.db.remove_shop_item(interaction.guild_id, found["id"])
    await interaction.response.send_message(f"🗑️ **{found['name']}** is out of the shop.", ephemeral=True)
    await log_event(interaction.guild, f"🗑️ Removed **{found['name']}** from the shop", 0xB16BFF, interaction.user)


@shop_manage.command(name="purchases", description="The last 15 things people bought")
async def shop_purchases(interaction: discord.Interaction):
    if not await require_manager(interaction):
        return
    rows = bot.db.purchases(interaction.guild_id)
    if not rows:
        await interaction.response.send_message("Nobody bought anything yet.", ephemeral=True)
        return
    lines = [f"<t:{int(r['created_at'])}:R>  <@{r['user_id']}> bought **{r['item_name']}** ({r['price']:,})" for r in rows]
    await interaction.response.send_message(embed=discord.Embed(title="🧾 Recent purchases", description="\n".join(lines),
                                                                color=0xB16BFF), ephemeral=True)


bot.tree.add_command(shop_manage)


# --------------------------------------------------------------------------- #
# /owner: only for the bot's owner
# --------------------------------------------------------------------------- #
owner_group = app_commands.Group(name="owner", description="Bot owner tools", guild_only=True,
                                 default_permissions=discord.Permissions(administrator=True))


async def require_owner(interaction: discord.Interaction) -> bool:
    if await is_bot_owner(interaction.user):
        return True
    await interaction.response.send_message("Only the bot's owner can use this.", ephemeral=True)
    return False


@owner_group.command(name="stats", description="How the bot is doing everywhere")
async def owner_stats(interaction: discord.Interaction):
    if not await require_owner(interaction):
        return
    stats = bot.db.global_stats()
    uptime = int(time.time() - STARTED_AT)
    size = os.path.getsize(DB_PATH) / 1024 if os.path.exists(DB_PATH) else 0
    embed = discord.Embed(title="🛠️ Leashbot status", color=0x607D8B)
    embed.add_field(name="Servers", value=f"{len(bot.guilds)} ({stats['spawn_servers']} with spawning)")
    embed.add_field(name="Members", value=f"{sum(g.member_count or 0 for g in bot.guilds):,}")
    embed.add_field(name="Uptime", value=f"{uptime // 86400}d {uptime % 86400 // 3600}h {uptime % 3600 // 60}m")
    embed.add_field(name="Ping", value=f"{bot.latency * 1000:.0f} ms")
    embed.add_field(name="Database", value=f"{size:,.0f} KB")
    version = os.getenv("RAILWAY_GIT_COMMIT_SHA", "")[:7] or "local"
    embed.add_field(name="Version", value=f"`{version}` ({os.getenv('RAILWAY_ENVIRONMENT_NAME', 'not on Railway')})")
    embed.add_field(name="All time", value=f"{stats['catches']:,} catches · {stats['points']:,} points given · "
                                           f"{stats['players']:,} players · {stats['messages']:,} messages", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@owner_group.command(name="servers", description="Every server the bot is in")
async def owner_servers(interaction: discord.Interaction):
    if not await require_owner(interaction):
        return
    spawning = {gid for gid, _ in bot.db.all_channels()}
    lines = [f"**{g.name}** · {g.member_count or 0:,} members{' · 🐾' if g.id in spawning else ''} · `{g.id}`"
             for g in sorted(bot.guilds, key=lambda g: -(g.member_count or 0))[:40]]
    embed = discord.Embed(title=f"🌍 {len(bot.guilds)} servers", description="\n".join(lines) or "None", color=0x607D8B)
    embed.set_footer(text="🐾 = animals spawn there")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@owner_group.command(name="reset", description="Wipe someone's data in this server")
@app_commands.choices(what=[
    app_commands.Choice(name="Points (balance and history)", value="points"),
    app_commands.Choice(name="Levels (XP)", value="levels"),
    app_commands.Choice(name="Catches", value="catches"),
    app_commands.Choice(name="Everything", value="everything"),
])
async def owner_reset(interaction: discord.Interaction, user: discord.Member, what: app_commands.Choice[str]):
    if not await require_owner(interaction):
        return

    async def yes(i: discord.Interaction):
        bot.db.reset_user(i.guild_id, user.id, what.value)
        await i.edit_original_response(content=f"✅ Reset {what.name.lower()} for {user.mention}.")
        await log_event(i.guild, f"🧹 Bot owner reset **{what.name.lower()}** for {user.mention}", 0xFF6B6B, i.user)
    await interaction.response.send_message(
        f"Reset **{what.name.lower()}** for {user.mention} in this server? This can't be undone.",
        view=ConfirmView(interaction.user.id, yes, "Reset"), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@owner_group.command(name="sync", description="Send the slash commands to Discord again")
async def owner_sync(interaction: discord.Interaction):
    if not await require_owner(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    if DEV_GUILD_ID:
        guild = discord.Object(id=int(DEV_GUILD_ID))
        bot.tree.copy_global_to(guild=guild)
        synced = await bot.tree.sync(guild=guild)
    else:
        synced = await bot.tree.sync()
    await interaction.followup.send(f"✅ Synced {len(synced)} commands.", ephemeral=True)


bot.tree.add_command(owner_group)


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN is missing. Copy .env.example to .env and paste your bot token in it.")
    bot.run(TOKEN, log_handler=None)
