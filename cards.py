"""
Draws the /profile card as a PNG image (with Pillow).

Everything here is plain drawing code: it gets a ProfileData with all the numbers already worked out
and returns the image bytes. bot.py does the Discord and database parts.
"""

import io
import math
import random
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_DIR = Path(__file__).parent / "assets" / "fonts"
S = 2                      # draw at 2x size so edges and text look sharp
W, H = 1000, 400           # size of the top part of the card in "normal" pixels (the PNG is 2x)
BIG_H = 640                # the big /profile card: top part + activity section
RANK_H = 230               # the small /rank card


# --------------------------------------------------------------------------- #
# Themes: backgrounds people can pick with /profile edit. Higher levels unlock more.
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Theme:
    key: str               # saved in the database, don't change once people use it
    name: str
    unlock_level: int
    top: str               # gradient colours (hex)
    bottom: str
    pattern: str = ""      # "", "paws", "stars" or "dots"


THEMES = [
    Theme("midnight", "Midnight", 0,  "#1d1e3a", "#3b2c5e", "paws"),
    Theme("forest",   "Forest",   0,  "#0e3b2c", "#22744c", "paws"),
    Theme("ocean",    "Ocean",    5,  "#0a3a8c", "#1aa3c8", "dots"),
    Theme("sunset",   "Sunset",   10, "#e8505b", "#f9b16e", ""),
    Theme("candy",    "Candy",    15, "#f37fb0", "#9d8df1", "dots"),
    Theme("ember",    "Ember",    20, "#2a0d0d", "#b8321f", "dots"),
    Theme("aurora",   "Aurora",   30, "#04b49a", "#7d55c7", "stars"),
    Theme("cosmic",   "Cosmic",   50, "#0b0a24", "#33286b", "stars"),
]
THEME_LOOKUP = {t.key: t for t in THEMES}
DEFAULT_THEME = "midnight"


@dataclass
class ProfileData:
    display_name: str
    username: str
    avatar: bytes | None       # PNG/JPEG bytes of the avatar, or None
    bio: str
    accent: int                # 0xRRGGBB
    theme: str
    level: int
    xp_into_level: int
    xp_for_level: int
    level_rank: int | None
    animals: int
    catch_score: int
    points: int
    points_name: str
    fastest: float | None
    dex_found: int
    dex_total: int
    favorite: tuple[str, str, int, str] | None = None   # (animal name, tier label, tier colour, sprite file)
    # activity
    messages: int = 0              # all-time messages
    voice_seconds: int = 0         # all-time time in voice
    streak: int = 0                # days in a row with activity
    daily: list[int] | None = None  # messages per day, last 30 days, oldest first
    days_labels: tuple[str, str] = ("", "")  # labels under the first and last bar


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    """weight: Regular, Medium, Bold or ExtraBold. size in normal pixels."""
    key = (weight, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(str(FONT_DIR / f"Inter-{weight}.otf"), size * S)
    return _font_cache[key]


def rgb(value) -> tuple[int, int, int]:
    if isinstance(value, int):
        return (value >> 16) & 255, (value >> 8) & 255, value & 255
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def p(*values):
    """Scale normal-pixel coordinates to the 2x drawing size."""
    return tuple(v * S for v in values)


def clean_text(text: str) -> str:
    """The font has no emoji or Asian characters; drop them instead of drawing empty boxes."""
    return "".join(c for c in text if ord(c) < 0x2190).strip()


def fit(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: int) -> str:
    """Shortens text with … so it fits in max_width (normal pixels)."""
    if draw.textlength(text, font=fnt) <= max_width * S:
        return text
    while text and draw.textlength(text + "…", font=fnt) > max_width * S:
        text = text[:-1]
    return text.rstrip() + "…"


def wrap(draw, text: str, fnt, max_width: int, max_lines: int) -> list[str]:
    words, lines, line = text.split(), [], ""
    for word in words:
        test = f"{line} {word}".strip()
        if draw.textlength(test, font=fnt) <= max_width * S:
            line = test
        else:
            if line:
                lines.append(line)
            line = word
        if len(lines) == max_lines:
            break
    if line and len(lines) < max_lines:
        lines.append(line)
    if len(lines) == max_lines and " ".join(lines) != " ".join(words):
        lines[-1] = fit(draw, lines[-1] + " …", fnt, max_width)
    return lines


def short_number(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    if n >= 10_000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return f"{n:,}"


def gradient(theme: Theme, height: int = H) -> Image.Image:
    """Diagonal gradient from the theme's top colour to its bottom colour."""
    w, h = p(W, height)
    small = Image.new("RGB", (64, 26))
    top, bottom = rgb(theme.top), rgb(theme.bottom)
    for x in range(64):
        for y in range(26):
            t = min(1.0, (x / 63) * 0.45 + (y / 25) * 0.55)
            small.putpixel((x, y), tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    return small.resize((w, h), Image.BICUBIC).convert("RGBA")


def draw_pattern(img: Image.Image, theme: Theme, height: int = H):
    if not theme.pattern:
        return
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rnd = random.Random(theme.key)  # same pattern every time for the same theme
    if theme.pattern == "paws":
        for _ in range(int(14 * height / H)):
            x, y, r = rnd.randint(0, W), rnd.randint(0, height), rnd.randint(9, 16)
            angle = rnd.uniform(-0.6, 0.6)
            fill = (255, 255, 255, 14)
            d.ellipse(p(x - r, y - r * 0.8, x + r, y + r * 0.9), fill=fill)
            for i, (dx, dy) in enumerate([(-1.15, -1.2), (-0.4, -1.75), (0.4, -1.75), (1.15, -1.2)]):
                tx = x + (dx * math.cos(angle) - dy * math.sin(angle)) * r
                ty = y + (dx * math.sin(angle) + dy * math.cos(angle)) * r
                tr = r * 0.38
                d.ellipse(p(tx - tr, ty - tr, tx + tr, ty + tr), fill=fill)
    elif theme.pattern == "dots":
        for gx in range(0, W + 40, 40):
            for gy in range(0, height + 40, 40):
                d.ellipse(p(gx - 2, gy - 2, gx + 2, gy + 2), fill=(255, 255, 255, 18))
    elif theme.pattern == "stars":
        for _ in range(int(90 * height / H)):
            x, y = rnd.randint(0, W), rnd.randint(0, height)
            r = rnd.choice([1, 1, 1, 1.5, 2])
            d.ellipse(p(x - r, y - r, x + r, y + r), fill=(255, 255, 255, rnd.randint(60, 170)))
    img.alpha_composite(layer)


def circle_avatar(data: bytes | None, size: int, accent) -> Image.Image:
    size_px = size * S
    if data:
        try:
            av = Image.open(io.BytesIO(data)).convert("RGBA").resize((size_px, size_px), Image.LANCZOS)
        except Exception:
            av = None
    else:
        av = None
    if av is None:  # no avatar: a plain circle in the accent colour
        av = Image.new("RGBA", (size_px, size_px), rgb(accent) + (255,))
    mask = Image.new("L", (size_px * 2, size_px * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size_px * 2, size_px * 2), fill=255)
    av.putalpha(mask.resize((size_px, size_px), Image.LANCZOS))
    return av


def panel(d: ImageDraw.ImageDraw, box, radius=16, alpha=70):
    d.rounded_rectangle(p(*box), radius=radius * S, fill=(0, 0, 0, alpha))


WHITE = (255, 255, 255, 255)
SOFT = (255, 255, 255, 185)
FAINT = (255, 255, 255, 120)


def voice_text(seconds: int) -> str:
    hours, minutes = seconds // 3600, seconds % 3600 // 60
    return f"{hours:,}h {minutes}m" if hours else f"{minutes}m"


def finish(img: Image.Image) -> bytes:
    """Rounded corners on the whole card, then PNG bytes."""
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *img.size), radius=28 * S, fill=255)
    img.putalpha(mask)
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def draw_activity(d: ImageDraw.ImageDraw, data: ProfileData, accent, top: int):
    """The bottom part of the big card: activity numbers and a 30-day chart."""
    bottom = BIG_H - 24
    # left: three numbers stacked
    panel(d, (24, top, 236, bottom), radius=22, alpha=55)
    rows = [("MESSAGES", short_number(data.messages)), ("VOICE", voice_text(data.voice_seconds)),
            ("STREAK", f"{data.streak} day{'' if data.streak == 1 else 's'}")]
    row_h = (bottom - top - 24) / 3
    for i, (label, value) in enumerate(rows):
        y = top + 12 + i * row_h
        d.text(p(130, y + row_h * 0.32), label, font=font("Bold", 12), fill=FAINT, anchor="mm")
        d.text(p(130, y + row_h * 0.68), value, font=font("ExtraBold", 26), fill=WHITE, anchor="mm")

    # right: the chart
    x0, right = 268, 976
    panel(d, (x0 - 12, top, right, bottom), radius=22, alpha=55)
    daily = data.daily or [0] * 30
    d.text(p(x0 + 8, top + 18), "ACTIVITY  ·  MESSAGES PER DAY, LAST 30 DAYS", font=font("Bold", 12), fill=FAINT)
    peak = max(daily)
    d.text(p(right - 20, top + 18), f"busiest day: {peak:,}" if peak else "no messages yet",
           font=font("Bold", 12), fill=FAINT, anchor="ra")
    chart_top, chart_bottom = top + 50, bottom - 36
    chart_left, chart_right = x0 + 8, right - 20
    n = len(daily)
    slot = (chart_right - chart_left) / n
    bar_w = slot * 0.68
    d.line(p(chart_left, chart_bottom, chart_right, chart_bottom), fill=(255, 255, 255, 50), width=S)
    for i, value in enumerate(daily):
        bx = chart_left + i * slot + (slot - bar_w) / 2
        if value:
            height = max(4, (chart_bottom - chart_top) * value / peak)
            alpha = 255 if i == n - 1 else 200
            d.rounded_rectangle(p(bx, chart_bottom - height, bx + bar_w, chart_bottom),
                                radius=min(5, bar_w / 2) * S, fill=accent + (alpha,))
        else:
            d.rounded_rectangle(p(bx, chart_bottom - 3, bx + bar_w, chart_bottom), radius=1.5 * S, fill=(255, 255, 255, 40))
    first, last = data.days_labels
    d.text(p(chart_left, chart_bottom + 10), first, font=font("Medium", 13), fill=FAINT)
    d.text(p(chart_right, chart_bottom + 10), last, font=font("Medium", 13), fill=FAINT, anchor="ra")


# --------------------------------------------------------------------------- #
# The small card (/rank)
# --------------------------------------------------------------------------- #
def render_rank(data: ProfileData) -> bytes:
    theme = THEME_LOOKUP.get(data.theme, THEME_LOOKUP[DEFAULT_THEME])
    accent = rgb(data.accent)
    img = gradient(theme, RANK_H)
    draw_pattern(img, theme, RANK_H)
    ui = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ui)

    # avatar with accent ring
    d.ellipse(p(32, 32, 198, 198), fill=accent + (255,))
    d.ellipse(p(38, 38, 192, 192), fill=(20, 20, 30, 255))
    x0, right = 232, 964

    # level, big on the right
    d.text(p(right, 34), "LEVEL", font=font("Bold", 14), fill=FAINT, anchor="ra")
    f_big = font("ExtraBold", 56)
    d.text(p(right, 52), str(data.level), font=f_big, fill=accent + (255,), anchor="ra")
    level_w = d.textlength(str(data.level), font=f_big) / S
    rank_text = f"#{data.level_rank}" if data.level_rank else ""
    if rank_text:
        d.text(p(right - level_w - 28, 34), "RANK", font=font("Bold", 14), fill=FAINT, anchor="ra")
        d.text(p(right - level_w - 28, 52), rank_text, font=f_big, fill=WHITE, anchor="ra")
        level_w += d.textlength(rank_text, font=f_big) / S + 28

    name = clean_text(data.display_name) or clean_text(data.username) or "Player"
    name_w = right - x0 - level_w - 30
    d.text(p(x0, 42), fit(d, name, font("ExtraBold", 36), name_w), font=font("ExtraBold", 36), fill=WHITE)
    d.text(p(x0, 92), fit(d, f"@{clean_text(data.username)}", font("Medium", 18), name_w), font=font("Medium", 18), fill=SOFT)

    # info line + XP bar
    def plural(n, word):
        return f"{short_number(n)} {word}{'' if n == 1 else 's'}"
    info = f"{plural(data.messages, 'message')}  ·  {data.streak}-day streak  ·  {plural(data.animals, 'animal')}"
    d.text(p(x0, 136), fit(d, info, font("Medium", 16), 470), font=font("Medium", 16), fill=SOFT)
    d.text(p(right, 136), f"{data.xp_into_level:,} / {data.xp_for_level:,} XP", font=font("Medium", 16), fill=SOFT, anchor="ra")
    d.rounded_rectangle(p(x0, 164, right, 188), radius=12 * S, fill=(0, 0, 0, 90))
    frac = max(0.0, min(1.0, data.xp_into_level / max(1, data.xp_for_level)))
    if frac > 0:
        d.rounded_rectangle(p(x0, 164, x0 + max(24, (right - x0) * frac), 188), radius=12 * S, fill=accent + (255,))

    img.alpha_composite(ui)
    img.alpha_composite(circle_avatar(data.avatar, 150, data.accent), p(40, 40))
    return finish(img)


# --------------------------------------------------------------------------- #
# The big card (/profile)
# --------------------------------------------------------------------------- #
def render_profile(data: ProfileData) -> bytes:
    theme = THEME_LOOKUP.get(data.theme, THEME_LOOKUP[DEFAULT_THEME])
    accent = rgb(data.accent)
    img = gradient(theme, BIG_H)
    draw_pattern(img, theme, BIG_H)

    ui = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ui)

    # ----- left column: avatar, level badge, favourite animal ----- #
    panel(d, (24, 24, 236, 376), radius=22, alpha=55)
    d.ellipse(p(42, 38, 218, 214), fill=accent + (255,))                    # accent ring
    d.ellipse(p(48, 44, 212, 208), fill=(20, 20, 30, 255))
    lvl_text = f"LEVEL {data.level}"
    f_lvl = font("ExtraBold", 22)
    tw = d.textlength(lvl_text, font=f_lvl) / S
    d.rounded_rectangle(p(130 - tw / 2 - 18, 196, 130 + tw / 2 + 18, 234), radius=19 * S, fill=accent + (255,))
    text_col = (20, 20, 30, 255) if sum(accent) > 520 else WHITE            # dark text on light colours
    d.text(p(130, 215), lvl_text, font=f_lvl, fill=text_col, anchor="mm")

    d.text(p(130, 254), "FAVORITE", font=font("Bold", 12), fill=FAINT, anchor="mm")
    if data.favorite:
        name, tier, tier_color, sprite = data.favorite
        try:
            ui.alpha_composite(sprite_image(sprite, 2 * S), p(106, 262))   # 48x48 pixel-art sprite
        except FileNotFoundError:
            pass
        d.text(p(130, 324), fit(d, clean_text(name), font("Bold", 18), 190), font=font("Bold", 18), fill=WHITE, anchor="mm")
        f_tier = font("Bold", 11)
        tw = d.textlength(tier.upper(), font=f_tier) / S
        d.rounded_rectangle(p(130 - tw / 2 - 10, 340, 130 + tw / 2 + 10, 360), radius=10 * S, fill=rgb(tier_color) + (255,))
        d.text(p(130, 350), tier.upper(), font=f_tier, fill=WHITE, anchor="mm")
    else:
        d.text(p(130, 300), "Not picked yet", font=font("Medium", 17), fill=FAINT, anchor="mm")
        d.text(p(130, 326), "pick one in /profile", font=font("Medium", 14), fill=FAINT, anchor="mm")

    # ----- right side: name, info, bio ----- #
    x0, right = 268, 970
    name = clean_text(data.display_name) or clean_text(data.username) or "Player"
    d.text(p(x0, 34), fit(d, name, font("ExtraBold", 42), right - x0), font=font("ExtraBold", 42), fill=WHITE)
    info = f"@{clean_text(data.username)}"
    if data.level_rank:
        info += f"  ·  Rank #{data.level_rank}"
    info += f"  ·  Dex {data.dex_found}/{data.dex_total}"
    d.text(p(x0, 92), fit(d, info, font("Medium", 19), right - x0), font=font("Medium", 19), fill=SOFT)

    bio = clean_text(data.bio) or "No bio yet. Add one with Customize in /profile."
    for i, line in enumerate(wrap(d, bio, font("Regular", 19), right - x0, 2)):
        d.text(p(x0, 132 + i * 27), line, font=font("Regular", 19), fill=WHITE if data.bio else FAINT)

    # ----- XP bar ----- #
    bar_y = 216
    d.text(p(x0, bar_y), f"Level {data.level}", font=font("Bold", 17), fill=WHITE)
    xp_text = f"{data.xp_into_level:,} / {data.xp_for_level:,} XP"
    d.text(p(right, bar_y), xp_text, font=font("Medium", 17), fill=SOFT, anchor="ra")
    d.rounded_rectangle(p(x0, bar_y + 28, right, bar_y + 50), radius=11 * S, fill=(0, 0, 0, 90))
    frac = max(0.0, min(1.0, data.xp_into_level / max(1, data.xp_for_level)))
    if frac > 0:
        fill_right = x0 + max(22, (right - x0) * frac)
        d.rounded_rectangle(p(x0, bar_y + 28, fill_right, bar_y + 50), radius=11 * S, fill=accent + (255,))

    # ----- stat boxes ----- #
    stats = [
        ("ANIMALS", short_number(data.animals)),
        ("CATCH SCORE", short_number(data.catch_score)),
        (clean_text(data.points_name).upper()[:14] or "POINTS", short_number(data.points)),
        ("FASTEST", f"{data.fastest:.2f}s" if data.fastest else "—"),
    ]
    gap = 12
    box_w = (right - x0 - gap * (len(stats) - 1)) / len(stats)
    for i, (label, value) in enumerate(stats):
        bx = x0 + i * (box_w + gap)
        panel(d, (bx, 290, bx + box_w, 376), radius=14, alpha=75)
        d.text(p(bx + box_w / 2, 314), label, font=font("Bold", 12), fill=FAINT, anchor="mm")
        d.text(p(bx + box_w / 2, 348), fit(d, value, font("ExtraBold", 28), box_w - 16),
               font=font("ExtraBold", 28), fill=WHITE, anchor="mm")

    draw_activity(d, data, accent, top=392)
    img.alpha_composite(ui)
    img.alpha_composite(circle_avatar(data.avatar, 160, data.accent), p(50, 46))

    return finish(img)


# --------------------------------------------------------------------------- #
# Animal cards (spawns, /collection, /dex), styled like the "Catch Collection" sheet
# --------------------------------------------------------------------------- #
from functools import lru_cache  # noqa: E402

from PIL import ImageFilter  # noqa: E402

SPRITE_DIR = Path(__file__).parent / "assets" / "sprites"
PAGE_BG = "#15161b"
# tier label -> (border colour, card inside colour)
TIER_STYLE = {
    "Common":    ("#8b8f9a", "#21242b"),
    "Uncommon":  ("#3ed06e", "#1a2a20"),
    "Rare":      ("#4aa3ff", "#1c2534"),
    "Epic":      ("#b16bff", "#271f36"),
    "Legendary": ("#ffc83d", "#302919"),
    "Mythic":    ("#ff4c4b", "#331d20"),
    "Secret":    ("#f06582", "#211d2c"),
}
GLOW_TIERS = {"Legendary", "Mythic", "Secret"}
RAINBOW = ["#f06582", "#ffbf65", "#7ee081", "#6ec8ff", "#b16bff"]


@dataclass
class CardAnimal:
    name: str
    label: str          # "DOG", "CAT", "DEV DOG"
    tier: str           # tier label, e.g. "Rare"
    sprite: str         # file name in assets/sprites (without .png)
    count: int = 0      # how many the player has (0 = not caught)
    locked: bool = False  # draw as a dark silhouette with "???"


@lru_cache(maxsize=64)
def load_sprite(key: str) -> Image.Image:
    return Image.open(SPRITE_DIR / f"{key}.png").convert("RGBA")


def sprite_image(key: str, scale: int, locked: bool = False) -> Image.Image:
    """The 24x24 sprite blown up with sharp pixels. Locked = a dark silhouette."""
    sp = load_sprite(key)
    if locked:
        dark = Image.new("RGBA", sp.size, (58, 60, 72, 255))
        dark.putalpha(sp.getchannel("A"))
        sp = dark
    return sp.resize((sp.width * scale, sp.height * scale), Image.NEAREST)


def rainbow_strip(width: int, height: int) -> Image.Image:
    small = Image.new("RGBA", (len(RAINBOW), 1))
    for i, c in enumerate(RAINBOW):
        small.putpixel((i, 0), rgb(c) + (255,))
    return small.resize((width, height), Image.BILINEAR)


def draw_card(img: Image.Image, x: float, y: float, w: float, h: float, animal: CardAnimal,
              sprite_scale: int, name_size: int, label_size: int, radius: int = 14):
    """Draws one animal card onto img (which is at 2x size). x, y, w, h in normal pixels."""
    border, inside = TIER_STYLE.get(animal.tier, TIER_STYLE["Common"])
    box = p(x, y, x + w, y + h)
    border_w = 3 * S
    # glow behind special cards
    if animal.tier in GLOW_TIERS and not animal.locked:
        glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle(box, radius=radius * S, outline=rgb(border) + (230,), width=8 * S)
        glow = glow.filter(ImageFilter.GaussianBlur(9 * S))
        img.alpha_composite(glow)
        img.alpha_composite(glow)
    # border (a rainbow for Secret), then the inside
    if animal.tier == "Secret" and not animal.locked:
        mask = Image.new("L", img.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius * S, fill=255)
        strip = rainbow_strip(box[2] - box[0], box[3] - box[1])
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        layer.paste(strip, (box[0], box[1]))
        layer.putalpha(Image.composite(layer.getchannel("A"), Image.new("L", img.size, 0), mask))
        img.alpha_composite(layer)
    else:
        col = rgb(border) if not animal.locked else (70, 72, 82)
        ImageDraw.Draw(img).rounded_rectangle(box, radius=radius * S, fill=col + (255,))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((box[0] + border_w, box[1] + border_w, box[2] - border_w, box[3] - border_w),
                        radius=(radius - 3) * S, fill=rgb(inside if not animal.locked else "#1c1d22") + (255,))
    # sprite
    sp = sprite_image(animal.sprite, sprite_scale * S, animal.locked)
    sp_y = y + h * 0.42 - sp.height / S / 2
    img.alpha_composite(sp, (int((x + w / 2) * S - sp.width / 2), int(sp_y * S)))
    # name and label
    name = "???" if animal.locked else animal.name
    d.text(p(x + w / 2, y + h * 0.78), fit(d, name, font("Bold", name_size), w - 16),
           font=font("Bold", name_size), fill=WHITE if not animal.locked else FAINT, anchor="mm")
    label = animal.tier.upper() if animal.locked else animal.label
    d.text(p(x + w / 2, y + h * 0.78 + name_size * 0.95), label, font=font("Bold", label_size),
           fill=rgb(border) + (255,) if not animal.locked else FAINT, anchor="mm")
    # how many you have
    if animal.count > 1:
        txt = f"×{animal.count}"
        f_c = font("Bold", 12)
        tw = d.textlength(txt, font=f_c) / S
        d.rounded_rectangle(p(x + w - tw - 22, y + 9, x + w - 9, y + 29), radius=10 * S, fill=rgb(border) + (255,))
        d.text(p(x + w - 15.5 - tw / 2, y + 19), txt, font=f_c, fill=(20, 20, 26, 255), anchor="mm")


def render_sprite(key: str, scale: int = 8) -> bytes:
    """Just the sprite with sharp pixels on a see-through background (the small picture on a spawn)."""
    out = io.BytesIO()
    sprite_image(key, scale).save(out, format="PNG", optimize=True)
    return out.getvalue()


def finish_plain(img: Image.Image, radius: int = 24) -> bytes:
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *img.size), radius=radius * S, fill=255)
    img.putalpha(mask)
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_collection(title: str, subtitle: str, groups: list[tuple[str, str, list[CardAnimal]]],
                      progress: float | None, accent: int = 0xFF9F43) -> bytes:
    """A grid of cards grouped by tier, like the sheet. groups: (tier label, "50% spawn", animals)."""
    cols, cw, ch, gap, margin = 6, 150, 172, 16, 36
    width = margin * 2 + cols * cw + (cols - 1) * gap
    # pack tier groups into rows of up to 6 cards without splitting a group
    rows, row, used = [], [], 0
    for g in groups:
        if used + len(g[2]) > cols and row:
            rows.append(row); row, used = [], 0
        row.append(g); used += len(g[2])
    if row:
        rows.append(row)
    header_h, heading_h, row_gap = 112 if progress is not None else 92, 34, 26
    height = header_h + len(rows) * (heading_h + ch + row_gap) + margin - row_gap + 8
    img = Image.new("RGBA", p(width, height), rgb(PAGE_BG) + (255,))
    d = ImageDraw.Draw(img)
    d.text(p(margin, 28), title, font=font("ExtraBold", 34), fill=WHITE)
    d.text(p(margin, 72), subtitle, font=font("Medium", 17), fill=SOFT)
    if progress is not None:
        bx0, bx1, by = width - margin - 300, width - margin, 42
        d.rounded_rectangle(p(bx0, by, bx1, by + 14), radius=7 * S, fill=rgb("#2c2e36") + (255,))  # solid: drawing with alpha here wouldn't blend
        if progress > 0:
            d.rounded_rectangle(p(bx0, by, bx0 + max(14, 300 * progress), by + 14), radius=7 * S, fill=rgb(accent) + (255,))
        d.text(p(bx1, by - 8), f"{round(progress * 100)}% complete", font=font("Bold", 13), fill=SOFT, anchor="rb")
    y = header_h
    for r in rows:
        x = margin
        for tier, note, animals in r:
            border, _ = TIER_STYLE.get(tier, TIER_STYLE["Common"])
            d.text(p(x, y + 6), tier.upper(), font=font("ExtraBold", 16), fill=rgb(border) + (255,))
            tw = d.textlength(tier.upper(), font=font("ExtraBold", 16)) / S
            d.text(p(x + tw + 10, y + 9), note, font=font("Medium", 12), fill=FAINT)
            for a in animals:
                draw_card(img, x, y + heading_h, cw, ch, a, sprite_scale=4, name_size=15, label_size=10)
                d = ImageDraw.Draw(img)
                x += cw + gap
        y += heading_h + ch + row_gap
    return finish_plain(img, radius=24)


# =========================================================================== #
# Points images: balance card, podium leaderboard, give card, history timeline
# =========================================================================== #
GOLD, SILVER, BRONZE = "#FFC83D", "#C9D1DC", "#E0915A"
PLACE_COLORS = [GOLD, SILVER, BRONZE]
DARK_THEME = Theme("points", "Points", 0, "#1b1c2e", "#2c2245", "stars")


@dataclass
class PointsCardData:
    display_name: str
    username: str
    avatar: bytes | None
    accent: int
    theme: str
    balance: int
    points_name: str
    rank: int | None
    received_week: int
    given_week: int
    all_time: int
    spent: int
    daily: list[int]                       # points received per day, last 30 days, oldest first
    days_labels: tuple[str, str]
    next_reward: tuple[str, int] | None    # (role name, points needed in total)
    badges: list[tuple[int, int]]          # (season number, place 1-3)
    bonus: int = 1                         # active bonus multiplier


@dataclass
class Person:
    name: str
    avatar: bytes | None
    value: str = ""


def coin(d: ImageDraw.ImageDraw, x: float, y: float, size: float):
    """A gold coin with a star, standing in for the points emoji (the font can't draw emoji)."""
    d.ellipse(p(x, y, x + size, y + size), fill=rgb("#E5A50A") + (255,))
    inset = size * 0.09
    d.ellipse(p(x + inset, y + inset, x + size - inset, y + size - inset), fill=rgb(GOLD) + (255,))
    cx, cy, r_out, r_in = x + size / 2, y + size / 2, size * 0.30, size * 0.13
    star = []
    for i in range(10):
        r = r_out if i % 2 == 0 else r_in
        a = -math.pi / 2 + i * math.pi / 5
        star.append(((cx + r * math.cos(a)) * S, (cy + r * math.sin(a)) * S))
    d.polygon(star, fill=rgb("#FFF3C4") + (255,))


def pill(d: ImageDraw.ImageDraw, x: float, y: float, text: str, color, size: int = 14, align: str = "left") -> float:
    """A rounded label; returns its width. align="right" means x is the right edge."""
    f = font("ExtraBold", size)
    w = d.textlength(text, font=f) / S + size * 1.4
    h = size * 2
    if align == "right":
        x -= w
    d.rounded_rectangle(p(x, y, x + w, y + h), radius=h / 2 * S, fill=rgb(color) + (255,))
    d.text(p(x + w / 2, y + h / 2), text, font=f, fill=(25, 22, 35, 255), anchor="mm")
    return w


def place_text(place: int) -> str:
    return {1: "1ST", 2: "2ND", 3: "3RD"}.get(place, f"{place}TH")


def render_points_card(data: PointsCardData) -> bytes:
    height = 400
    theme = THEME_LOOKUP.get(data.theme, THEME_LOOKUP[DEFAULT_THEME])
    accent = rgb(data.accent)
    img = gradient(theme, height)
    draw_pattern(img, theme, height)
    ui = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ui)
    right = 964

    # avatar with accent ring
    d.ellipse(p(32, 32, 198, 198), fill=accent + (255,))
    d.ellipse(p(38, 38, 192, 192), fill=(20, 20, 30, 255))
    x0 = 232

    # rank, top right
    rank_w = 0
    if data.rank:
        f_rank = font("ExtraBold", 44)
        d.text(p(right, 30), "RANK", font=font("Bold", 14), fill=FAINT, anchor="ra")
        d.text(p(right, 48), f"#{data.rank}", font=f_rank, fill=WHITE, anchor="ra")
        rank_w = d.textlength(f"#{data.rank}", font=f_rank) / S + 30
    name = clean_text(data.display_name) or clean_text(data.username) or "Player"
    d.text(p(x0, 36), fit(d, name, font("ExtraBold", 34), right - x0 - rank_w), font=font("ExtraBold", 34), fill=WHITE)
    d.text(p(x0, 82), fit(d, f"@{clean_text(data.username)}", font("Medium", 17), right - x0 - rank_w),
           font=font("Medium", 17), fill=SOFT)

    # balance: coin + big number + name
    coin(d, x0, 118, 52)
    f_bal = font("ExtraBold", 50)
    bal = f"{data.balance:,}"
    d.text(p(x0 + 66, 144), bal, font=f_bal, fill=WHITE, anchor="lm")
    bal_w = d.textlength(bal, font=f_bal) / S
    d.text(p(x0 + 66 + bal_w + 12, 152), clean_text(data.points_name).upper(), font=font("Bold", 18), fill=SOFT, anchor="lm")

    # badges and bonus, right side of the balance row
    bx = right
    if data.bonus > 1:
        bx -= pill(d, bx, 130, f"{data.bonus}x BONUS", "#FF9F43", 14, "right") + 8
    for season, place in sorted(data.badges, reverse=True)[:4]:
        bx -= pill(d, bx, 130, f"S{season} {place_text(place)}", PLACE_COLORS[place - 1], 14, "right") + 8

    # next reward + bar
    if data.next_reward:
        role, need = data.next_reward
        left = max(0, need - data.balance)
        d.text(p(x0, 196), fit(d, f"Next reward: {clean_text(role) or 'a role'} at {need:,}", font("Medium", 16), 480),
               font=font("Medium", 16), fill=SOFT)
        d.text(p(right, 196), f"{left:,} to go", font=font("Medium", 16), fill=SOFT, anchor="ra")
        frac = max(0.0, min(1.0, data.balance / max(1, need)))
    else:
        d.text(p(x0, 196), f"All time earned: {data.all_time:,}" + (f"  ·  spent in the shop: {data.spent:,}" if data.spent else ""),
               font=font("Medium", 16), fill=SOFT)
        frac = 1.0 if data.balance else 0.0
    d.rounded_rectangle(p(x0, 222, right, 242), radius=10 * S, fill=(0, 0, 0, 90))
    if frac > 0:
        d.rounded_rectangle(p(x0, 222, x0 + max(20, (right - x0) * frac), 242), radius=10 * S, fill=accent + (255,))

    # bottom: three numbers and a 30-day chart
    top, bottom = 266, 376
    stats = [("RECEIVED  ·  7 DAYS", short_number(data.received_week)), ("GIVEN  ·  7 DAYS", short_number(data.given_week)),
             ("ALL TIME", short_number(data.all_time))]
    bw = 172
    for i, (label, value) in enumerate(stats):
        x = 24 + i * (bw + 14)
        panel(d, (x, top, x + bw, bottom), radius=18, alpha=55)
        d.text(p(x + bw / 2, top + 30), label, font=font("Bold", 12), fill=FAINT, anchor="mm")
        d.text(p(x + bw / 2, top + 70), value, font=font("ExtraBold", 32), fill=WHITE, anchor="mm")
    cx0 = 24 + 3 * (bw + 14)
    panel(d, (cx0, top, 976, bottom), radius=18, alpha=55)
    d.text(p(cx0 + 18, top + 14), "RECEIVED PER DAY", font=font("Bold", 12), fill=FAINT)
    daily = data.daily or [0] * 30
    peak = max(daily) or 1
    c_left, c_right, c_top, c_bottom = cx0 + 18, 958, top + 38, bottom - 30
    slot = (c_right - c_left) / len(daily)
    bar_w = slot * 0.66
    for i, v in enumerate(daily):
        bx_ = c_left + i * slot + (slot - bar_w) / 2
        if v:
            h = max(4, (c_bottom - c_top) * v / peak)
            d.rounded_rectangle(p(bx_, c_bottom - h, bx_ + bar_w, c_bottom), radius=min(4, bar_w / 2) * S,
                                fill=accent + (255 if i == len(daily) - 1 else 200,))
        else:
            d.rounded_rectangle(p(bx_, c_bottom - 3, bx_ + bar_w, c_bottom), radius=1.5 * S, fill=(255, 255, 255, 40))
    d.text(p(c_left, c_bottom + 6), data.days_labels[0], font=font("Medium", 12), fill=FAINT)
    d.text(p(c_right, c_bottom + 6), data.days_labels[1], font=font("Medium", 12), fill=FAINT, anchor="ra")

    img.alpha_composite(ui)
    img.alpha_composite(circle_avatar(data.avatar, 150, data.accent), p(40, 40))
    return finish(img)


def crown(d: ImageDraw.ImageDraw, cx: float, y: float, w: float):
    h = w * 0.62
    pts = [(cx - w / 2, y + h), (cx - w / 2, y + h * 0.25), (cx - w / 4, y + h * 0.6), (cx, y),
           (cx + w / 4, y + h * 0.6), (cx + w / 2, y + h * 0.25), (cx + w / 2, y + h)]
    d.polygon([(a * S, b * S) for a, b in pts], fill=rgb(GOLD) + (255,))
    for px in (cx - w / 2, cx, cx + w / 2):
        py = y + (h * 0.25 if px != cx else 0)
        d.ellipse(p(px - 4, py - 4, px + 4, py + 4), fill=rgb("#FFF3C4") + (255,))


def render_podium(title: str, subtitle: str, people: list[Person], me: str | None, accent: int = 0xFFC107) -> bytes:
    """Top 3 on a podium, places 4-10 in a list below, and your own place at the bottom."""
    width = 1000
    rows = people[3:10]
    podium_base = 480
    height = podium_base + 20 + len(rows) * 62 + (64 if me else 0) + 24
    img = gradient(DARK_THEME, height).resize(p(width, height))
    draw_pattern(img, DARK_THEME, height)
    ui = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ui)
    d.text(p(40, 32), fit(d, clean_text(title), font("ExtraBold", 36), 900), font=font("ExtraBold", 36), fill=WHITE)
    d.text(p(40, 82), fit(d, clean_text(subtitle), font("Medium", 18), 900), font=font("Medium", 18), fill=SOFT)

    # podium: 2nd left, 1st middle, 3rd right
    spots = [(0, 500, 300, 124), (1, 230, 340, 104), (2, 770, 370, 104)]  # (index, centre x, block top, avatar size)
    avatars = []
    for idx, cx, block_top, av in spots:
        color = rgb(PLACE_COLORS[idx])
        person = people[idx] if idx < len(people) else None
        bw = 220
        d.rounded_rectangle(p(cx - bw / 2, block_top, cx + bw / 2, podium_base), radius=16 * S,
                            fill=color + ((255,) if person else (60,)))
        d.text(p(cx, block_top + 44), str(idx + 1), font=font("ExtraBold", 52), fill=(25, 22, 35, 200 if person else 90), anchor="mm")
        if not person:
            continue
        d.text(p(cx, block_top - 48), fit(d, clean_text(person.name) or "Someone", font("Bold", 20), bw),
               font=font("Bold", 20), fill=WHITE, anchor="mm")
        d.text(p(cx, block_top - 22), person.value, font=font("ExtraBold", 18), fill=color + (255,), anchor="mm")
        av_top = block_top - 66 - av
        d.ellipse(p(cx - av / 2 - 5, av_top - 5, cx + av / 2 + 5, av_top + av + 5), fill=color + (255,))
        avatars.append((person.avatar, av, cx - av / 2, av_top))
        if idx == 0:
            crown(d, cx, av_top - 44, 56)

    # places 4-10
    y = podium_base + 20
    for i, person in enumerate(rows, start=4):
        panel(d, (24, y, width - 24, y + 52), radius=14, alpha=70)
        d.text(p(64, y + 26), f"#{i}", font=font("ExtraBold", 20), fill=SOFT, anchor="mm")
        avatars.append((person.avatar, 36, 98, y + 8))
        d.text(p(148, y + 26), fit(d, clean_text(person.name) or "Someone", font("Bold", 19), 560),
               font=font("Bold", 19), fill=WHITE, anchor="lm")
        d.text(p(width - 48, y + 26), person.value, font=font("ExtraBold", 19), fill=rgb(accent) + (255,), anchor="rm")
        y += 62
    if me:
        y += 2
        d.rounded_rectangle(p(24, y, width - 24, y + 52), radius=14 * S, outline=rgb(accent) + (255,), width=2 * S,
                            fill=(0, 0, 0, 70))
        d.text(p(width / 2, y + 26), fit(d, clean_text(me), font("Bold", 19), 900), font=font("Bold", 19), fill=WHITE, anchor="mm")

    img.alpha_composite(ui)
    for data, size, x, y_ in avatars:
        img.alpha_composite(circle_avatar(data, size, accent), p(int(x), int(y_)))
    return finish(img)


def render_give(giver: Person, receiver: Person, amount: int, points_name: str, bonus: int = 1, special: bool = False) -> bytes:
    """A compact card: giver -> +N -> receiver. Big gifts and bonus gifts get a gold frame."""
    width, height = 640, 190
    img = gradient(DARK_THEME, height).resize(p(width, height))
    draw_pattern(img, DARK_THEME, height)
    ui = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ui)
    av = 96
    spots = [(giver, 40), (receiver, width - 40 - av)]
    for person, x in spots:
        d.ellipse(p(x - 4, 26, x + av + 4, 26 + av + 8), fill=(255, 255, 255, 40))
        d.text(p(x + av / 2, 150), fit(d, clean_text(person.name) or "Someone", font("Bold", 17), 170),
               font=font("Bold", 17), fill=WHITE, anchor="mm")
    # arrow
    ax0, ax1, ay = 170, width - 170, 118
    d.line(p(ax0, ay, ax1 - 10, ay), fill=(255, 255, 255, 110), width=3 * S)
    d.polygon([p(ax1, ay), p(ax1 - 14, ay - 9), p(ax1 - 14, ay + 9)], fill=(255, 255, 255, 140))
    total = amount * bonus
    coin(d, width / 2 - 82, 44, 40)
    d.text(p(width / 2 - 34, 64), f"+{total:,}", font=font("ExtraBold", 44), fill=rgb(GOLD) + (255,), anchor="lm")
    label = clean_text(points_name).upper() + (f"  ·  {bonus}x BONUS" if bonus > 1 else "")
    d.text(p(width / 2, 146), label, font=font("Bold", 13), fill=SOFT, anchor="mm")
    if special:
        d.rounded_rectangle(p(3, 3, width - 3, height - 3), radius=26 * S, outline=rgb(GOLD) + (255,), width=5 * S)
        rnd = random.Random(total)
        for _ in range(10):
            x, y = rnd.randint(190, width - 190), rnd.randint(14, 176)
            r = rnd.choice([2, 3, 4])
            d.ellipse(p(x - r, y - r, x + r, y + r), fill=rgb(GOLD) + (rnd.randint(120, 230),))
    img.alpha_composite(ui)
    for person, x in spots:
        img.alpha_composite(circle_avatar(person.avatar, av, 0xFFC107), p(x, 30))
    return finish(img)


@dataclass
class HistoryRow:
    kind: str              # in, out, admin, bonus, shop
    other: Person          # the other person (or yourself for shop)
    amount: int
    text: str              # e.g. "from Bob"
    reason: str
    when: str              # e.g. "2h ago"


HISTORY_COLORS = {"in": "#3ED06E", "out": "#FF6B6B", "admin": "#4AA3FF", "bonus": "#FF9F43", "shop": "#B16BFF",
                  "season": "#C9D1DC"}


def render_history(title: str, subtitle: str, rows: list[HistoryRow], accent: int) -> bytes:
    width, row_h = 900, 78
    height = 118 + len(rows) * row_h + 20
    img = gradient(DARK_THEME, height).resize(p(width, height))
    ui = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ui)
    d.text(p(36, 30), fit(d, clean_text(title), font("ExtraBold", 30), 820), font=font("ExtraBold", 30), fill=WHITE)
    d.text(p(36, 74), clean_text(subtitle), font=font("Medium", 17), fill=SOFT)
    line_x = 56
    top = 118
    if rows:
        d.line(p(line_x, top + row_h / 2, line_x, top + (len(rows) - 0.5) * row_h), fill=(255, 255, 255, 50), width=3 * S)
    avatars = []
    for i, r in enumerate(rows):
        y = top + i * row_h
        color = rgb(HISTORY_COLORS.get(r.kind, "#8B8F9A"))
        d.ellipse(p(line_x - 9, y + row_h / 2 - 9, line_x + 9, y + row_h / 2 + 9), fill=color + (255,))
        panel(d, (84, y + 6, width - 24, y + row_h - 6), radius=14, alpha=60)
        avatars.append((r.other.avatar, 44, 100, y + row_h / 2 - 22))
        amount = f"{r.amount:+,}"
        d.text(p(160, y + (24 if r.reason else row_h / 2)), fit(d, clean_text(r.text), font("Bold", 19), 520),
               font=font("Bold", 19), fill=WHITE, anchor="lm")
        if r.reason:
            d.text(p(160, y + 50), fit(d, clean_text(r.reason) or "…", font("Medium", 15), 560),
                   font=font("Medium", 15), fill=SOFT, anchor="lm")
        d.text(p(width - 44, y + row_h / 2), r.when, font=font("Medium", 15), fill=FAINT, anchor="rm")
        d.text(p(width - 44 - 110, y + row_h / 2), amount, font=font("ExtraBold", 22), fill=color + (255,), anchor="rm")
    img.alpha_composite(ui)
    for data, size, x, y in avatars:
        img.alpha_composite(circle_avatar(data, size, accent), p(int(x), int(y)))
    return finish(img)
