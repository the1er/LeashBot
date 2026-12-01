# How Dog Bot works

This page explains the code and the hosting setup. It's for anyone (including future you) who wants to understand or change the bot.

## The big picture

```
 Code changes  ──git push──▶  GitHub  ──auto-deploy──▶  Railway  ──online 24/7──▶  Discord
                              stores the code           runs the bot
```

| Piece | What it is | What it does for us |
|---|---|---|
| **Discord Developer Portal** | Where the bot's identity lives | Holds the bot's name, token, invite permissions and intents |
| **GitHub** (`the1er/Dogbot`) | Online storage for code, with full history | Every change is a *commit*, so we can see what changed and go back. Railway watches it for updates. |
| **Railway** | A computer in the cloud | Builds the bot from the `Dockerfile`, runs it 24/7, restarts it if it crashes, and redeploys on every push to `main` |
| **Railway Volume** (`/data`) | A disk attached to the Railway server | Keeps `dogbot.db`, so catches survive restarts and updates |

The **token is never on GitHub**. It lives in Railway's *Variables* and in your local `.env` file. `.gitignore` keeps it out of the repo.

## Files

| File | Purpose |
|---|---|
| `bot.py` | The whole bot (see below) |
| `requirements.txt` | Python libraries to install: `discord.py`, `python-dotenv` |
| `Dockerfile` | The recipe Railway uses: Python 3.13, install the libraries, run `bot.py` |
| `.env.example` | A template listing every setting. Copy it to `.env` for local use. |
| `.env` | **Your secrets** (not in Git). Only exists on your PC. |
| `.gitignore` | Keeps `.env`, the database and other junk out of Git |
| `README.md` | Quick start: commands, Discord setup, running it |
| `docs/` | These docs |
| `assets/logo.png` | The bot's pixel-art profile picture |
| `tools/make_logo.py` | Generates the logo from a pixel grid. Edit the grid or colours, then run `py -m pip install pillow` and `py tools/make_logo.py`. |
| `CHANGELOG.md` | What changed, and when |

## Inside `bot.py`

The file is split into sections, top to bottom:

1. **Settings.** These are read from environment variables (`.env` locally, *Variables* on Railway):
   | Variable | Default | Meaning |
   |---|---|---|
   | `DISCORD_TOKEN` | required | The bot's login. Quotes and spaces around it are ignored. |
   | `DEV_GUILD_ID` | empty | If set, slash commands sync instantly to this one server |
   | `MIN_SPAWN_SECONDS` / `MAX_SPAWN_SECONDS` | 120 / 600 | Random wait between spawns |
   | `CATCH_WORD` | `woof` | What players type to catch a dog |
   | `DB_PATH` | `dogbot.db` (`/data/dogbot.db` in Docker) | Where the database file lives |

2. **Rarities.** This is the `RARITIES` list. Each entry has a name, emoji, weight (relative chance), points and embed colour. Weights add up to 1000, so a weight of 450 means a 45% chance. To add or tweak a rarity, edit this list.

   | Rarity | Chance | Points |
   |---|---|---|
   | 🐕 Mutt | 45% | 1 |
   | 🐶 Puppy | 25% | 2 |
   | 🦮 Good Boy | 15% | 5 |
   | 🐩 Fluffy | 8% | 10 |
   | 🐺 Husky | 4% | 25 |
   | ✨ Sparkle Shiba | 1.8% | 50 |
   | 👑 Royal Corgi | 0.8% | 100 |
   | 🌈 Rainbow Doggo | 0.3% | 250 |
   | 🌌 Cosmic Hound | 0.1% | 1000 |

3. **Database** (`Database` class, SQLite). It has three tables:
   - `guild_config` stores which channel each server uses for spawns
   - `catches` stores how many of each rarity every player caught, per server
   - `player_stats` stores each player's fastest catch time

4. **The bot** (`DogBot` class):
   - **`spawn_loop`** runs every 15 seconds. For each configured channel with no dog waiting, it checks whether that channel's random timer has run out, then calls `spawn_dog`.
   - **`spawn_dog`** picks a rarity, grabs a random dog photo from the free [dog.ceo](https://dog.ceo/dog-api/) API, and posts the "A wild … appeared!" card.
   - **`on_message`** runs whenever someone types `woof` in a channel with a waiting dog. The dog is removed from the waiting list immediately, so only the first person wins. The catch is saved, the card changes to "caught by X in 3.21s", and the next spawn is scheduled.
   - Spawns waiting to be caught are kept **in memory only**. If the bot restarts, an uncaught dog just disappears.

5. **Slash commands**

   | Command | Who | What |
   |---|---|---|
   | `/setup [channel]` | Manage Server | Start spawning in a channel (the first dog arrives in 10–30s) |
   | `/stop` | Manage Server | Stop spawning in this server |
   | `/forcespawn [rarity]` | Manage Server | Spawn a dog right now |
   | `/kennel [user]` | Everyone | Your collection, points and fastest catch |
   | `/leaderboard` | Everyone | Top 10 by points |
   | `/dogdex` | Everyone | All rarities and their chances |

## Discord settings the bot needs
- **Installation:** Guild Install only
- **Scopes:** `bot` and `applications.commands`
- **Permissions** (`84992`): View Channels, Send Messages, Embed Links, Read Message History
- **Privileged intents:** **Message Content Intent ON**. Without it, the bot can't read `woof` and crashes at startup.
