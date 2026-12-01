"""Pixel-art clip art for the site, drawn as inline SVG so it needs no image files."""

PAL = {
    "K": "#000000", "D": "#2a2a2a", "d": "#4a4a4a", "S": "#a8a8a8", "W": "#ffffff",
    "R": "#d40000", "Y": "#ffd800", "g": "#00c000", "G": "#00ff00", "B": "#1030c0",
    "H": "#23233a", "h": "#3b3b5c", "C": "#e8e8e8", "b": "#7a4a1e", "n": "#000080",
}

class Grid:
    def __init__(s, w, h): s.w, s.h, s.px = w, h, {}
    def set(s, x, y, c):
        if 0 <= x < s.w and 0 <= y < s.h: s.px[(x, y)] = c
    def rect(s, x0, y0, x1, y1, c):
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1): s.set(x, y, c)
    def box(s, x0, y0, x1, y1, fill, line="K"):
        s.rect(x0, y0, x1, y1, line)
        if fill: s.rect(x0 + 1, y0 + 1, x1 - 1, y1 - 1, fill)
    def disc(s, cx, cy, r, c, ry=None):
        ry = ry or r
        for y in range(cy - ry, cy + ry + 1):
            for x in range(cx - r, cx + r + 1):
                if ((x - cx) / (r + .5)) ** 2 + ((y - cy) / (ry + .5)) ** 2 <= 1: s.set(x, y, c)
    def line(s, x0, y0, x1, y1, c):
        n = max(abs(x1 - x0), abs(y1 - y0))
        for i in range(n + 1):
            s.set(round(x0 + (x1 - x0) * i / n), round(y0 + (y1 - y0) * i / n), c)
    def art(s, x, y, rows):
        for j, row in enumerate(rows):
            for i, ch in enumerate(row):
                if ch != ".": s.set(x + i, y + j, ch)
    def svg(s, scale, label, cls):
        runs = []
        for y in range(s.h):
            x = 0
            while x < s.w:
                c = s.px.get((x, y))
                if c is None: x += 1; continue
                x2 = x
                while s.px.get((x2 + 1, y)) == c: x2 += 1
                runs.append(f'<rect x="{x}" y="{y}" width="{x2 - x + 1}" height="1" fill="{PAL[c]}"/>')
                x = x2 + 1
        return (f'<svg class="{cls}" role="img" aria-label="{label}" viewBox="0 0 {s.w} {s.h}" '
                f'width="{s.w * scale}" height="{s.h * scale}" shape-rendering="crispEdges">'
                f'<title>{label}</title>' + "".join(runs) + "</svg>")

NOTE = ["..KK", "..KW", "..K.", "..K.", "KKK.", "KKK."]
NOTE2 = ["KKKKK", "K...K", "K...K", "K...K", "K...K", "KK.KK", "KK.KK"]

def radio():
    g = Grid(56, 34)
    ox = 8                                      # room on the left for music notes
    g.line(ox + 34, 9, ox + 41, 0, "S"); g.set(ox + 41, 0, "W")   # antenna
    g.box(ox + 33, 8, ox + 35, 9, "d")
    g.box(ox + 11, 3, ox + 28, 9, None)         # handle
    for (x, y) in list(g.px):                   # hollow the handle
        if ox + 12 <= x <= ox + 27 and 4 <= y <= 9: del g.px[(x, y)]
    g.box(ox + 0, 9, ox + 39, 32, "D")          # body
    g.rect(ox + 1, 10, ox + 38, 10, "d")        # top bevel
    g.box(ox + 13, 11, ox + 26, 15, "g")        # tuner display
    for x in range(ox + 15, ox + 26, 2): g.set(x, 14, "K")
    g.rect(ox + 19, 12, ox + 19, 14, "R")       # tuner needle
    for i, c in enumerate("RYGB"):              # buttons
        g.box(ox + 2 + i * 3, 11, ox + 4 + i * 3, 13, {"G": "g"}.get(c, c))
    g.box(ox + 28, 11, ox + 37, 13, "S")        # slider
    g.rect(ox + 31, 12, ox + 32, 12, "K")
    for cx in (ox + 7, ox + 32):                # speakers
        g.disc(cx, 23, 7, "S"); g.disc(cx, 23, 6, "K"); g.disc(cx, 23, 4, "d")
        g.disc(cx, 23, 2, "K"); g.set(cx, 23, "S"); g.set(cx - 3, 20, "W")
    g.box(ox + 15, 17, ox + 24, 29, "C")        # cassette door
    g.box(ox + 16, 19, ox + 23, 25, "W")
    g.rect(ox + 17, 20, ox + 22, 20, "R")
    g.disc(ox + 18, 23, 1, "K"); g.disc(ox + 21, 23, 1, "K")
    g.rect(ox + 16, 27, ox + 23, 27, "d")
    g.rect(ox + 1, 31, ox + 38, 31, "K"); g.rect(ox + 2, 33, ox + 6, 33, "K"); g.rect(ox + 33, 33, ox + 37, 33, "K")
    g.art(0, 12, NOTE); g.art(3, 24, NOTE)     # notes flying out
    g.art(51, 18, NOTE)
    return g.svg(4, "Clip art of a boombox radio with music notes", "clip clip-radio")

SKULL = [".WWWWW.", "WWWWWWW", "WKKWKKW", "WKKWKKW", "WWWKWWW", ".WWWWW.", ".W.W.W."]

def hacker():
    g = Grid(52, 46)
    g.disc(26, 15, 12, "H", ry=13)              # hood
    g.disc(26, 15, 13, "K", ry=14); g.disc(26, 15, 12, "H", ry=13)
    g.disc(21, 8, 3, "h")                       # hood highlight
    g.box(5, 25, 46, 45, "H")                   # shoulders
    g.rect(5, 25, 9, 27, "."); g.rect(42, 25, 46, 27, ".")
    for (x, y) in [(k, v) for (k, v) in list(g.px) if g.px[(k, v)] == "."]: del g.px[(x, y)]
    g.disc(26, 17, 6, "K", ry=8)                # face in shadow
    g.rect(22, 16, 23, 16, "G"); g.rect(28, 16, 29, 16, "G")   # eyes
    g.rect(23, 21, 29, 21, "g"); g.rect(24, 22, 28, 22, "g")   # screen glow on chin
    g.line(26, 26, 26, 31, "h")                 # zipper
    g.box(12, 28, 40, 43, "S")                  # laptop lid
    g.rect(13, 29, 39, 29, "W")
    g.art(23, 32, SKULL)
    g.rect(0, 44, 51, 45, "b")                  # desk
    for x, y in [(2, 3), (47, 6), (4, 30), (48, 33)]:   # flying bits
        g.art(x, y, ["G"])
    g.art(1, 10, ["g.g", ".g.", "g.g"]); g.art(46, 14, ["G", "G", ".", "G"])
    return g.svg(4, "Clip art of a hooded hacker at a laptop with a skull sticker", "clip clip-hacker")
