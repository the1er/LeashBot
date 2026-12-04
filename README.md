# 🐾 Leashbot

Wild animals show up in a channel of your Discord server. The first person to type the catch word (`woof` for a dog, `meow` for a cat) catches it. There are 22 pixel-art animals in 7 rarity tiers, from Common (50%) to Secret (0.1%).

*Leashbot used to be called Dog Bot.*

📚 **Docs:** [How it works](docs/HOW-IT-WORKS.md) · [Hosting & troubleshooting](docs/HOSTING.md) · [Changelog](CHANGELOG.md)

## Commands
| Command | What it does |
|---|---|
| `/setup [channel]` | Makes animals start spawning in a channel (admins only) |
| `/stop` | Stops spawning in this server (admins only) |
| `/forcespawn [animal] [tier]` | Spawns an animal right away (admins only, useful for testing) |
| `/collection [user]` | An image of the animals you or someone else caught, and your Dex progress |
| `/leaderboard [board]` | Top 10 by catches, levels, points, messages or voice time |
| `/dex` | An image of every animal by tier, with spawn chances |
| `/help` | Shows every command |

### Profiles and levels
Everyone earns XP in the server by chatting, catching animals and receiving points, and levels up. The bot also counts messages and voice time (never message text). `/profile` opens your **hub**: the big card, with buttons to switch to the rank card or your collection, and to customize your card with drop-down menus.

![Example profile card](docs/profile-example.png)

![Example rank card](docs/rank-example.png)

![The Dex](docs/dex-example.png)

| Command | What it does |
|---|---|
| `/profile [user]` | The hub: big profile card (level, XP bar, bio, favorite animal, stats, activity) with buttons for the rank card, collection and Customize |
| `/rank [user]` | The small card: level, rank and XP bar |
| `/serverstats` | How active the server is: messages, voice time, active members, top chatters |
| `/customize` | Menus to change your background theme, accent colour, favorite animal and bio |
| `/levels rewards list` | Shows which roles and themes you unlock at which level |
| `/levels settings` | Chat XP on/off, where level-up messages go (admins only) |
| `/levels rewards add` / `remove` | Gives a role automatically at a level (admins only) |
| `/levels set` | Sets someone's level (admins only) |

### Points
Members can also give each other points for anything: helping out, winning a game, a good meme. Each server chooses what the points are called, and can spend them in a shop.

![Example points card](docs/points-example.png)

![Example points leaderboard](docs/podium-example.png)

| Command | What it does |
|---|---|
| `/points give @user [amount] [reason]` | Gives someone points (or react to their message with ⭐) |
| `/points balance [user]` | The points card: balance, rank, badges, next reward, last 30 days |
| `/points leaderboard [period]` | A podium with the top 3 and places 4–10: this season, or the last 7 / 30 days |
| `/points history [user]` | A timeline of the last 10 changes |
| `/shop` | Spend points on roles and rewards |
| `/points season info` | The current season and past winners |
| `/points rewards list` | Roles you get automatically at a number of points |

**Admins and Points Managers** (a role admins choose):

| Command | What it does |
|---|---|
| `/points add` / `/points remove` | Adjusts someone's points |
| `/shop-manage add` / `remove` / `purchases` | Fills the shop and shows what people bought |
| `/points bonus start` / `stop` | A 2x or 3x points event for a few hours |
| `/points season end` | Saves the top 3 (they get a badge) and resets everyone to 0 |
| `/points recap` | Posts the weekly recap right now |

**Admins only:** `/points config show` / `set` (name, emoji, limits, who can give, reactions, manager role, log channel, weekly recap, monthly seasons) and `/points rewards add` / `remove`.

**Bot owner only:** `/owner stats`, `/owner servers`, `/owner reset`, `/owner sync`.

### Animals
| Tier | Chance | Animals |
|---|---|---|
| ⚪ Common | 50% | Labrador, Beagle, Pug, Tabby, Black Cat, Ginger Cat |
| 🟢 Uncommon | 25% | Husky, Corgi, Siamese, Persian |
| 🔵 Rare | 13% | Samoyed, Shiba Inu, Maine Coon, Sphynx |
| 🟣 Epic | 7% | Tibetan Mastiff, Snow Leopard |
| 🟡 Legendary | 4% | Grey Wolf, Lion |
| 🔴 Mythic | 0.9% | Cerberus Pup, Nine-Tailed Cat |
| 🌈 Secret | 0.1% | ??? |

To add an animal, see [How it works](docs/HOW-IT-WORKS.md).

---

## 1. Create the bot on Discord
1. Go to https://discord.com/developers/applications and click **New Application**.
2. Open the **Bot** tab, click **Reset Token**, and copy the token. Keep it secret.
3. On the same tab, turn on **Message Content Intent**. The bot needs it to read `woof`.
4. Go to **OAuth2 → URL Generator**:
   - Scopes: `bot` and `applications.commands`
   - Bot permissions: `Send Messages`, `Embed Links`, `Read Message History`, `View Channels`, and `Manage Roles` (only needed for points reward roles)
5. Open the generated URL and invite the bot to your server.

## 2. Run it on your computer
```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then put your token in .env
python bot.py
```
To make slash commands show up instantly while you test, set `DEV_GUILD_ID` in `.env` to your server's ID. To copy the ID, turn on Developer Mode in Discord, then right-click the server and choose Copy Server ID. Without it, global commands can take up to an hour to appear the first time.

In Discord, run `/setup`, then `/forcespawn`, and type `woof`.

## 3. Host it 24/7
The bot keeps its data in a SQLite file (`dogbot.db`). Whatever host you pick needs **persistent storage**. Otherwise everyone's collections get wiped on every redeploy.

| Option | Cost | Notes |
|---|---|---|
| **Oracle Cloud Free Tier** VPS | Free | Always-free VM. Setup takes a bit more effort, but it's the best free choice. |
| **Railway** / **Fly.io** | ~$5/mo | Push to GitHub and it deploys. Uses the included `Dockerfile`. Attach a volume at `/data`. **This is what we use.** See [docs/HOSTING.md](docs/HOSTING.md). |
| **Discord bot hosts** (PebbleHost, Sparked, etc.) | ~$1–3/mo | Upload the files, set the start command to `python bot.py`. |
| Raspberry Pi / old PC at home | Free | Runs fine as long as it stays on. |

**On a VPS (Ubuntu)**, with Docker:
```bash
docker build -t leashbot .
docker run -d --name leashbot --restart unless-stopped --env-file .env -v leashbot-data:/data leashbot
```

## Ideas for next features
- Catch cooldowns, or a "wrong word" penalty
- Achievements (catch your first Secret, catch an animal in under 1 second…)
- Trading or gifting animals between players
- Treats or a shop that spends points to raise rare spawn odds
- More species (birds, foxes…) with their own catch word
- Points: a shop to spend them on, small points for being active in chat, and a weekly "top of the week" announcement
