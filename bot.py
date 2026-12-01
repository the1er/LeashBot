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


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN is missing. Copy .env.example to .env and paste your bot token in it.")
    bot.run(TOKEN, log_handler=None)
