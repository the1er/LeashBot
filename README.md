# 🐾 Leashbot

Wild animals show up in a channel of your Discord server. The first person to type the animal's catch word (`woof` for a dog) catches it. Rarer animals are worth more points.

*Leashbot used to be called Dog Bot.*

📚 **Docs:** [How it works](docs/HOW-IT-WORKS.md) · [Hosting & troubleshooting](docs/HOSTING.md) · [Changelog](CHANGELOG.md)

## Commands
| Command | What it does |
|---|---|
| `/setup [channel]` | Makes dogs start spawning in a channel (admins only) |
| `/stop` | Stops spawning in this server (admins only) |
| `/forcespawn [species] [tier]` | Spawns an animal right away (admins only, useful for testing) |
| `/collection [user]` | Shows the animals you or someone else caught, and your Dex progress |
| `/leaderboard [board]` | Top 10 by catches, levels, points, messages or voice time |
| `/dex` | Lists every animal and rarity with its spawn chance |
| `/help` | Shows every command |

### Profiles and levels
Everyone earns XP in the server by chatting, catching animals and receiving points, and levels up. The bot also counts messages and voice time (never message text). `/profile` shows it all on a big card; `/rank` is the small version.

![Example profile card](docs/profile-example.png)

![Example rank card](docs/rank-example.png)

| Command | What it does |
|---|---|
| `/profile [user]` | The big profile card: level, XP bar, bio, favorite animal, stats and activity (messages, voice time, streak, 30-day chart) |
| `/rank [user]` | The small card: level, rank and XP bar |
| `/serverstats` | How active the server is: messages, voice time, active members, top chatters |
| `/customize` | Changes your bio, accent colour, background theme and favorite animal |
| `/levels rewards list` | Shows which roles and themes you unlock at which level |
| `/levels settings` | Chat XP on/off, where level-up messages go (admins only) |
| `/levels rewards add` / `remove` | Gives a role automatically at a level (admins only) |
| `/levels set` | Sets someone's level (admins only) |

### Points
Members can also give each other points for anything: helping out, winning a game, a good meme. Each server chooses what the points are called.

| Command | What it does |
|---|---|
| `/points give @user [amount] [reason]` | Gives someone points (or react to their message with ⭐) |
| `/points balance [user]` | Shows how many points someone has |
| `/points leaderboard [period]` | Top 10, all time or the last 7 / 30 days |
| `/points history [user]` | The last 10 points given or received |
| `/points rewards list` | Roles you get automatically at a number of points |
| `/points add` / `/points remove` | Adjusts someone's points (admins only) |
| `/points config show` / `set` | Name, emoji, daily limit, cooldown, who can give, reactions (admins only) |
| `/points rewards add` / `remove` | Sets up reward roles (admins only) |

More animals than dogs are on the way: each animal is a "species" with its own catch word. See [How it works](docs/HOW-IT-WORKS.md) for how to add one.

Rarities, from most to least common: Mutt, Puppy, Good Boy, Fluffy, Husky, Sparkle Shiba, Royal Corgi, Rainbow Doggo, Cosmic Hound (0.1% chance). Each spawn shows a random real dog photo from the free [dog.ceo](https://dog.ceo/dog-api/) API.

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
- Achievements (catch your first Cosmic Hound, catch a dog in under 1 second…)
- Trading or gifting dogs between players
- Treats or a shop that spends points to raise rare spawn odds
- Dog names and breeds pulled from the photo
- Points: a shop to spend them on, small points for being active in chat, and a weekly "top of the week" announcement
