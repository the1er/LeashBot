"""
Leashbot - a Discord bot where wild animals spawn in a channel and players race to catch them.

Every animal type (dog, cat, ...) is a "species" in the SPECIES list below, with its own
catch word ("woof" for dogs). Type the catch word when an animal appears to catch it.
"""

import logging
import os
import random
import sqlite3
import time
from dataclasses import dataclass

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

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
    points: int   # leaderboard score
    color: int    # embed colour


TIERS = [
    Tier("Common",     450, 1,    0x9E9E9E),
    Tier("Uncommon",   250, 2,    0x8BC34A),
    Tier("Rare",       150, 5,    0x4CAF50),
    Tier("Super Rare",  80, 10,   0x03A9F4),
    Tier("Epic",        40, 25,   0x3F51B5),
    Tier("Mythic",      18, 50,   0x9C27B0),
    Tier("Legendary",    8, 100,  0xFFC107),
    Tier("Rainbow",      3, 250,  0xFF4081),
    Tier("Cosmic",       1, 1000, 0x1A237E),
]
TOTAL_WEIGHT = sum(t.weight for t in TIERS)


@dataclass(frozen=True)
class Rarity:
    species: str  # key of the species this rarity belongs to, e.g. "dog"
    name: str
    emoji: str
    weight: int
    points: int
    color: int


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
        Rarity(key, rname, remoji, tier.weight, tier.points, tier.color)
        for (rname, remoji), tier in zip(rarity_names, TIERS)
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

    async def close(self):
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
        embed = discord.Embed(
            title=f"{rarity.emoji} A wild {rarity.name} appeared!",
            description=f"Type **`{species.catch_word}`** to catch it!",
            color=rarity.color,
        )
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

    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        spawn = self.active.get(message.channel.id)
        if spawn and message.content.strip().lower() == SPECIES[spawn.rarity.species].catch_word:
            # remove it before any await, so only the first person wins
            self.active.pop(message.channel.id, None)
            seconds = time.time() - spawn.spawned_at
            self.db.add_catch(message.guild.id, message.author.id, spawn.rarity, seconds)
            self.schedule_next(message.channel.id)

            caught = discord.Embed(
                title=f"{spawn.rarity.emoji} {spawn.rarity.name} caught!",
                description=f"Caught by {message.author.mention} in **{seconds:.2f}s**",
                color=spawn.rarity.color,
            )
            if spawn.message.embeds and spawn.message.embeds[0].image:
                caught.set_thumbnail(url=spawn.message.embeds[0].image.url)
            try:
                await spawn.message.edit(embed=caught)
            except discord.HTTPException:
                pass
            await message.reply(
                f"🎉 You caught a **{spawn.rarity.name}** {spawn.rarity.emoji} "
                f"(+{spawn.rarity.points} pts) in {seconds:.2f}s!",
                mention_author=False,
            )
        await self.process_commands(message)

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
        start_of_day = time.time() // 86400 * 86400  # midnight UTC
        left = cfg.daily_limit - self.db.points_given_since(guild_id, giver.id, start_of_day)
        if amount > left:
            return f"You can only give {cfg.fmt(max(left, 0))} more today (the limit is {cfg.daily_limit} a day)."
        last = self.db.last_points_give(guild_id, giver.id, target.id)
        if last and time.time() - last < cfg.cooldown_sec:
            return f"You gave {target.display_name} {cfg.name} recently. Try again <t:{int(last + cfg.cooldown_sec)}:R>."
        return None

    async def update_reward_roles(self, guild: discord.Guild, user_id: int, balance: int) -> list[discord.Role]:
        """Gives every reward role whose threshold the balance has reached. Returns the roles that were new.
        Roles are never taken away automatically, so a role an admin gave by hand stays."""
        wanted = [guild.get_role(rid) for rid, threshold in self.db.reward_roles(guild.id) if balance >= threshold]
        wanted = [r for r in wanted if r]
        if not wanted:
            return []
        try:
            member = guild.get_member(user_id) or await guild.fetch_member(user_id)
        except discord.HTTPException:
            return []
        new = [r for r in wanted if r not in member.roles]
        if new:
            try:
                await member.add_roles(*new, reason=f"Reached a points reward ({balance})")
            except discord.Forbidden:
                log.warning("Missing Manage Roles (or the role is above mine) in %s", guild.name)
                return []
        return new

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


@bot.tree.command(name="collection", description="See the animals you (or someone else) caught")
@app_commands.guild_only()
async def collection_cmd(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    caught = bot.db.collection(interaction.guild_id, user.id)
    if not caught:
        await interaction.response.send_message(f"{user.display_name}'s collection is empty. 🦴", ephemeral=user == interaction.user)
        return
    embed = discord.Embed(title=f"🏠 {user.display_name}'s Collection", color=0xFFB74D)
    points, total = 0, 0
    for s in SPECIES_LIST:
        lines = []
        for r in s.rarities:
            count = caught.get((s.key, r.name), 0)
            if count:
                lines.append(f"{r.emoji} **{r.name}** × {count}")
                points += r.points * count
                total += count
        if lines:
            embed.add_field(name=f"{s.emoji} {s.name}s", value="\n".join(lines), inline=False)
    fastest = bot.db.fastest(interaction.guild_id, user.id)
    embed.set_footer(text=f"{total} animals • {points} points" + (f" • fastest catch {fastest:.2f}s" if fastest else ""))
    embed.set_thumbnail(url=user.display_avatar.url)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="leaderboard", description="Top catchers in this server")
@app_commands.guild_only()
async def leaderboard_cmd(interaction: discord.Interaction):
    board = bot.db.leaderboard(interaction.guild_id)[:10]
    if not board:
        await interaction.response.send_message("Nobody has caught anything yet! 🐾")
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = [
        f"{medals[i] if i < 3 else f'`#{i + 1}`'} <@{uid}> — **{pts}** pts ({n} animals)"
        for i, (uid, pts, n) in enumerate(board)
    ]
    embed = discord.Embed(title="🏆 Top Catchers", description="\n".join(lines), color=0xFFD700)
    await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="dex", description="Every animal and rarity, with spawn chances")
async def dex_cmd(interaction: discord.Interaction):
    embed = discord.Embed(title="📖 Dex", color=0x795548)
    for s in SPECIES_LIST:
        lines = [
            f"{r.emoji} **{r.name}** — {r.weight / TOTAL_WEIGHT:.1%} • {r.points} pts"
            for r in s.rarities
        ]
        embed.add_field(name=f"{s.emoji} {s.name}s (type `{s.catch_word}`)", value="\n".join(lines), inline=False)
    await interaction.response.send_message(embed=embed)


# --------------------------------------------------------------------------- #
# /points commands (a general points system: give points for anything)
# --------------------------------------------------------------------------- #
points_group = app_commands.Group(name="points", description="Give each other points", guild_only=True)
config_group = app_commands.Group(name="config", description="Points settings (admins)", parent=points_group)
rewards_group = app_commands.Group(name="rewards", description="Roles people get at a number of points", parent=points_group)


async def require_admin(interaction: discord.Interaction) -> bool:
    """Discord can only hide whole command groups, so admin-only subcommands check here."""
    if interaction.user.guild_permissions.manage_guild:
        return True
    await interaction.response.send_message("Only admins (Manage Server) can do that.", ephemeral=True)
    return False


def roles_text(roles: list[discord.Role]) -> str:
    return f"\n🎖️ New role: {', '.join(r.mention for r in roles)}!" if roles else ""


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
    text = f"{cfg.emoji} {interaction.user.mention} gave {user.mention} {cfg.fmt(amount)}"
    text += f": *{reason}*" if reason else "!"
    text += f"\nThey now have {cfg.fmt(balance)}." + roles_text(new_roles)
    await interaction.response.send_message(text, allowed_mentions=discord.AllowedMentions(users=[user]))


@points_group.command(name="balance", description="See how many points you (or someone else) have")
async def points_balance(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    cfg = bot.db.points_config(interaction.guild_id)
    balance = bot.db.points_balance(interaction.guild_id, user.id)
    start_of_day = time.time() // 86400 * 86400
    embed = discord.Embed(title=f"{cfg.emoji} {user.display_name}", description=f"Has {cfg.fmt(balance)}", color=0xFFC107)
    embed.set_thumbnail(url=user.display_avatar.url)
    if user == interaction.user:
        left = max(0, cfg.daily_limit - bot.db.points_given_since(interaction.guild_id, user.id, start_of_day))
        embed.set_footer(text=f"You can still give {left} {cfg.name} today")
    await interaction.response.send_message(embed=embed)


@points_group.command(name="leaderboard", description="Who has the most points")
@app_commands.describe(period="All time (current balances), or points received in the last 7 or 30 days")
@app_commands.choices(period=[
    app_commands.Choice(name="All time", value=0),
    app_commands.Choice(name="Last 7 days", value=7),
    app_commands.Choice(name="Last 30 days", value=30),
])
async def points_leaderboard(interaction: discord.Interaction, period: app_commands.Choice[int] | None = None):
    days = period.value if period else 0
    cfg = bot.db.points_config(interaction.guild_id)
    board = bot.db.points_leaderboard(interaction.guild_id, time.time() - days * 86400 if days else None)
    if not board:
        await interaction.response.send_message(f"Nobody has any {cfg.name} yet! Use `/points give` to start.")
        return
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"{medals[i] if i < 3 else f'`#{i + 1}`'} <@{uid}> — {cfg.fmt(pts)}" for i, (uid, pts) in enumerate(board)]
    title = f"{cfg.emoji} Top {cfg.name}" + (f" (last {days} days)" if days else "")
    embed = discord.Embed(title=title, description="\n".join(lines), color=0xFFC107)
    await interaction.response.send_message(embed=embed, allowed_mentions=discord.AllowedMentions.none())


@points_group.command(name="history", description="The last 10 points given or received")
async def points_history(interaction: discord.Interaction, user: discord.Member | None = None):
    user = user or interaction.user
    cfg = bot.db.points_config(interaction.guild_id)
    rows = bot.db.points_history(interaction.guild_id, user.id)
    if not rows:
        await interaction.response.send_message(f"No {cfg.name} history for {user.display_name} yet.", ephemeral=True)
        return
    how = {"give": "", "react": " (reaction)", "admin": " (admin)"}
    lines = []
    for r in rows:
        sign = "+" if r["amount"] > 0 else ""
        line = f"<t:{int(r['created_at'])}:R> <@{r['from_id']}> → <@{r['to_id']}>: **{sign}{r['amount']}**{how.get(r['kind'], '')}"
        if r["reason"] and r["kind"] != "react":
            line += f" — *{r['reason']}*"
        lines.append(line)
    embed = discord.Embed(title=f"📜 {user.display_name}'s {cfg.name} history", description="\n".join(lines), color=0x607D8B)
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
