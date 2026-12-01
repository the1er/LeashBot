"""Generates the pixel-art Leashbot logo. Edit the grid below and rerun:  py tools/make_logo.py"""
from PIL import Image, ImageDraw

# Left half of the dog (16 columns); it gets mirrored to make the right half.
HALF = [
    "................",
    "................",
    "................",
    "................",
    "..........KKKKKK",
    "........KKBBBBBB",
    "...KKKKKBBBBBBBB",
    "..KDDDDDKBBBBBBB",
    ".KDDDDDDKBBBBBBB",
    ".KDDDDDDKBBBBBBB",
    "KDDDDDDKBBBBBBBB",
    "KDDDDDDKBBBBBBBB",
    "KDDDDDDKBBEEBBBB",
    "KDDDDDDKBBEEBBBB",
    "KDDDDDKBBBEEBBBB",
    "KDDDDDKBBBBBBLWW",
    "KDDDDDKBBBBLWWNN",
    ".KDDDDKBBBBWWWNN",
    ".KDDDKBBBBWWWWWK",
    "..KDKBBBBBWWWKKK",
    "...KKBBBBBWWWKPP",
    "....KBBBBBLWWKPP",
    "....KBBBBBLLWKPp",
    ".....KBBBBBLLWKK",
    "......KBBBBBBBBB",
    "......KRRRRRRRRR",
    ".......KKKKKKKKY",
    "..............KY",
    "...............K",
    "................",
    "................",
    "................",
]
PALETTE = {
    "K": (43, 29, 20),     # outline
    "B": (196, 122, 58),   # fur
    "D": (122, 67, 25),    # ears
    "L": (238, 190, 128),  # light fur
    "W": (255, 243, 224),  # muzzle
    "E": (26, 26, 26),     # eyes
    "H": (255, 255, 255),  # eye shine
    "N": (26, 26, 26),     # nose
    "P": (255, 111, 145),  # tongue
    "p": (214, 74, 110),   # tongue line
    "R": (220, 50, 60),    # collar
    "Y": (255, 205, 60),   # tag
}
BG = (94, 200, 242)
PAD = 4
SCALE = 13  # 40 px grid * 13 = 520 px

grid = [row + row[::-1] for row in HALF]
grid = [list(r) for r in grid]
# eye shines: top-left of each eye
grid[12][10] = "H"
grid[12][20] = "H"

size = len(grid) + PAD * 2
img = Image.new("RGB", (size, size), BG)
px = img.load()
for y, row in enumerate(grid):
    for x, c in enumerate(row):
        if c in PALETTE:
            px[x + PAD, y + PAD] = PALETTE[c]
img = img.resize((size * SCALE, size * SCALE), Image.NEAREST)
img.save("assets/logo.png")
print("saved assets/logo.png", img.size)
