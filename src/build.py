"""Build texfont: an OpenType font that typesets TeX math while it is shaped."""
import bisect
import collections
import functools
import itertools
import json
import os
import re
import string
import time
import unicodedata

from fontTools.fontBuilder import FontBuilder
from fontTools.misc.transform import Transform
from fontTools.otlLib import builder as ob
from fontTools.misc.psCharStrings import T2CharString, calcSubrBias
from fontTools.pens.areaPen import AreaPen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.reverseContourPen import ReverseContourPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont, newTable, woff2
from fontTools.ttLib.tables import otTables as ot
import uharfbuzz as hb

import symbols as S
import macros
import chem
from engine import FLAGS, Engine, layout_table

UNIT = 10  # horizontal resolution, font units


def heights(n):
    """The heights and depths that boxes can have: those that are common in
    formulas set in Computer Modern exactly, and steps in between."""
    letter, small, tiny = (431, 694, 683, 644, 615, 750, 583), (301, 486, 478, 451, 525, 389, 408, 462), (215, 347, 322, 342, 375, 278)
    common = [0, *letter, *small, *tiny, 194, 250, 83, 136, 175, 125, 97, 217, 150, 100, 286, 247, 383]
    common += [u + h for u in (413, 363, 289) for h in small] + [u + h for u in (302, 200) for h in tiny]
    common += [677 + h for h in (*letter, 864, 891)] + [686, 880, 936, 836, 933, 345, 481, 520] + [394 + h for h in small]
    common += [1050, 550, 1361, 861, 850, 350, 1150, 650, 1450, 950, 1750, 1250, 1651, 1801, 1828, 1279, 1386, 1415]
    out = []
    for h in sorted(common):
        if not out or h - out[-1] > 3:
            out.append(h)
    out.append(4020)
    while len(out) < n:  # split the widest gap, for its height
        i = max(range(len(out) - 1), key=lambda i: (out[i + 1] - out[i]) / (15 if out[i] < 900 else 30 if out[i] < 1800 else 60))
        out.insert(i + 1, (out[i] + out[i + 1]) // 2)
    return out


HV = heights(136)
NV = len(HV)
DEPTH = 7  # deepest brace nesting
AXIS = 250
SANS = os.environ.get("TEXFONT") == "sans"
THIN = [60, 60, 51, 36] if SANS else [40, 40, 34, 24]  # rules get thinner in scripts
RULE = THIN[0]
D, T, SC, SS = range(4)  # display, text, script, scriptscript
STY = range(4)
SCALE = [1, 1, 0.7, 0.5]
SIZE = [0, 0, 1, 2]  # style -> optical size
HEX = range(16)
J = range(3)

e = Engine()
# steps of HV and of a matrix's rows, the ones seen most in papers first: rules that exclude
# each other are tried in this order
e.often = [0, 45, 30, 49, 54, 15, 29, 50, 32, 12, 33, 19, 4, 8, 6, 28, 40, 22, 11, 9, 5, 34, 24, 87, 60, 77, 80, 65, 2, 47]
mark, base = e.mark, e.base
outline = {}  # glyph -> [(font, source glyph, transform)] or a rectangle
advance = {}
exits = {}  # glyph -> cursive exit (dx, dy)

fonts = {k: TTFont(f"sources/{v}") for k, v in {
    "math": "newcm/NewCMMath-Regular.otf", "rm": "lm/lmroman10-regular.otf", "rm8": "newcm/NewCM08-Regular.otf",
    "tbf": "newcm/NewCM10-Bold.otf", "tit": "newcm/NewCM10-Italic.otf", "tt": "newcm/NewCMMono10-Regular.otf",
    "sf": "newcm/NewCMSans10-Regular.otf", "sc": "lm/lmromancaps10-regular.otf",
    **({"math": "newcm/NewCMSansMath-Regular.otf", "rm": "newcm/NewCMSans10-Regular.otf", "rm8": "newcm/NewCMSans08-Regular.otf",
        "tbf": "newcm/NewCMSans10-Bold.otf", "tit": "newcm/NewCMSans10-Oblique.otf", "sc": "newcm/NewCMSans10-Regular.otf"} if SANS else {})}.items()}
cmaps = {k: f.getBestCmap() for k, f in fonts.items()}
gsets = {k: f.getGlyphSet() for k, f in fonts.items()}
if SANS:  # its small caps are a feature, not a font of their own
    _t = fonts["sc"]["GSUB"].table
    _smcp = {i for r in _t.FeatureList.FeatureRecord if r.FeatureTag == "smcp" for i in r.Feature.LookupListIndex}
    small = {a: b for i in _smcp for st in _t.LookupList.Lookup[i].SubTable for a, b in getattr(getattr(st, "ExtSubTable", st), "mapping", {}).items()}
    cmaps["sc"] = {c: small.get(g, g) for c, g in cmaps["sc"].items()}


def text_kerns(k):
    """The kerning between printable ASCII characters in a source font, as {(a, b): units}."""
    font = hb.Font(hb.Face(hb.Blob.from_file_path(fonts[k].reader.file.name)))
    chars = [chr(c) for c in range(0x21, 0x7F)]

    def width(s):
        b = hb.Buffer()
        b.add_str(s)
        b.guess_segment_properties()
        hb.shape(font, b, {"liga": False, "calt": False})
        return sum(p.x_advance for p in b.glyph_positions)
    solo = {c: width(c) for c in chars}
    return {(ord(a), ord(b)): n for a, b in itertools.product(chars, chars) if (n := width(a + b) - solo[a] - solo[b])}


MATH = fonts["math"]["MATH"].table
_ic = MATH.MathGlyphInfo.MathItalicsCorrectionInfo
italic = {g: v.Value for g, v in zip(_ic.Coverage.glyphs, _ic.ItalicsCorrection)}
_v = MATH.MathVariants
variants = {g: [r.VariantGlyph for r in c.MathGlyphVariantRecord]
            for g, c in zip(_v.VertGlyphCoverage.glyphs, _v.VertGlyphConstruction)}
ssty = {}
_g = fonts["math"]["GSUB"].table
for _fr in _g.FeatureList.FeatureRecord:
    if _fr.FeatureTag == "ssty":
        for _i in _fr.Feature.LookupListIndex:
            for _st in _g.LookupList.Lookup[_i].SubTable:
                ssty.update(getattr(_st, "ExtSubTable", _st).alternates)


def bounds(font, g):
    p = BoundsPen(gsets[font])
    gsets[font][g].draw(p)
    return p.bounds or (0, 0, 0, 0)


@functools.cache
def clockwise(font, g):
    """Many glyphs of the sans fonts are, and would cancel out where they overlap the others."""
    p = AreaPen()
    gsets[font][g].draw(p)
    return SANS and p.value < 0


def draw(name, parts, adv):
    outline[name] = parts
    advance[name] = max(0, int(round(adv)))
    return base(name)


def idx(units):
    """The nearest step."""
    i = bisect.bisect_left(HV, units)
    return 0 if units <= 0 else NV - 1 if i == NV else i if HV[i] - units <= units - HV[i - 1] else i - 1


# --- glyphs the machine emits (a DVI-like instruction set) -------------------
draw("nul", [], 0)


def move(y):
    """Vertical move by y font units, to the nearest 5."""
    y = 5 * round(y / 5)
    n = f"v_{int(round(y))}"
    if n not in e.kind:
        draw(n, [], 0)
        exits[n] = (0, int(round(y)))
    return n if round(y) else "nul"


def kern(n):
    """Constant horizontal move by n units."""
    if n == 0:
        return "nul"
    g = f"k_{n}"
    if g not in e.kind:
        draw(g, [], max(0, n * UNIT))
        exits[g] = (n * UNIT, 0)
    return g


for j, v in itertools.product(J, range(1, 16)):
    w = min(v * 16**j * UNIT, 32760)  # anchors are 16-bit: boxes stop at 32 em
    draw(f"kp_{j}_{v}", [], w)
    draw(f"km_{j}_{v}", [], 0)
    exits[f"km_{j}_{v}"] = (-w, 0)
    draw(f"bar_{j}_{v}", [("rect", 0, -RULE // 2, min(w, 30000) + 4, RULE // 2)], w)


    for th in (34, 28, 24):
        draw(f"bar_t{th}_{j}_{v}", [("rect", 0, -th // 2, min(w, 30000) + 4, th // 2)], w)
    draw(f"bar_l{j}_{v}", [("rect", -min(w, 30000) - 4, -RULE // 2, 0, RULE // 2)], 0)  # leftwards
    exits[f"bar_l{j}_{v}"] = (-w, 0)
    draw(f"bar_b{j}_{v}", [("rect", 0, 0, min(w, 30000) + 4, 120)], w)  # inside a brace
for v in range(NV):  # the sides of a frame, above and below the baseline
    draw(f"fu_{v}", [("rect", -RULE, 0, 0, 5 * round((HV[v] + 320) / 5) + RULE // 2)], 0)
    draw(f"fd_{v}", [("rect", -RULE, -5 * round((HV[v] + 320) / 5) - RULE // 2, 0, 0)], 0)


def kp(j, v): return f"kp_{j}_{v}" if v else "nul"
def km(j, v): return f"km_{j}_{v}" if v else "nul"
def bar(j, v, th=RULE): return "nul" if not v else f"bar_{j}_{v}" if th == RULE else f"bar_t{th}_{j}_{v}"


# --- text glyphs -------------------------------------------------------------
def tname(cp): return f"t_{cp:04X}"


def roman(cp):
    """The upright letter, from the 8 point design for the few that Latin Modern lacks."""
    f = "rm" if cp in cmaps["rm"] else "rm8"
    return f, cmaps[f][0x20 if cp == 0xA0 else cp]


TEXT = [cp for cp in list(range(0x20, 0x7F)) + list(range(0xA0, 0x180)) +
        [0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x201E, 0x2020, 0x2021, 0x2022, 0x2026, 0x20AC, 0x2212]
        if cp in cmaps["rm8"]]
cmap = {}
for cp in TEXT:
    f, g = roman(cp)
    cmap[cp] = draw(tname(cp), [(f, g, Transform())], gsets[f][g].width)

# The logos, with the kerns of plain TeX and LaTeX: letter, size, kern before, raise
LOGO_TEX = [("T", 1, 0, 0), ("E", 1, -1000 / 6, -215), ("X", 1, -125, 0)]
LOGOS = {"TeX": LOGO_TEX, "LaTeX": [("L", 1, 0, 0), ("A", 0.7, -360, 205), ("T", 1, -150, 0), *LOGO_TEX[1:]]}


def logo(style, font, k):
    for name, letters in LOGOS.items():
        x, parts = 0, []
        for c, size, dx, y in letters:
            f = "rm8" if font == "rm" and size < 1 else font
            g = cmaps[f][ord(c)]
            parts.append((f, g, Transform(size * k, 0, 0, size * k, x + dx * k, y * k)))
            x += (dx + gsets[f][g].width * size) * k
        draw(f"{style}_{name}", parts, x)


logo("logo", "rm", 1)
SPACE, BSL = tname(32), tname(0x5C)


def t(ch): return tname(ord(ch))
def lit(s): return [t(c) for c in s]


STYLED = {"tbf": ("tbf", 1), "tit": ("tit", 1), "tt": ("tt", 1), "sf": ("sf", 1), "sc": ("sc", 1), "h0": ("tbf", 1.73), "h1": ("tbf", 1.44), "h2": ("tbf", 1.2)}
for st, (f, k) in STYLED.items():
    for cp in TEXT:
        g = cmaps[f].get(cp)
        if g:
            draw(f"{st}_{cp:04X}", [(f, g, Transform().scale(k))], gsets[f][g].width * k)
    logo(st, f, k)

# --- math tokens -------------------------------------------------------------
tokens = {}  # token -> class
metrics = {}  # (token, size) -> (width units, height, depth)
glyph_of = {}  # (token, size) -> glyph, where it is not g{size}_{token}
slant = {}  # (token, size) -> italic correction in units, taken back by subscripts


def sized(g, z):
    return ssty.get(g, [g, g])[z - 1] if z else g


CM = json.load(open("src/cm.json"))
KERN = {k: {(int(a, 16), int(b, 16)): v for a, b, v in ks} for k, ks in CM["kerns"].items()}
if SANS:
    KERN = {k: text_kerns(k) if k in ("rm", "tbf", "tit") else {} for k in KERN}
ELSE = {0x2216: 0x5C, 0x210F: 0x127, 0x27C2: 0x22A5, 0x2223: 0x7C, 0x2225: 0x2016, 0x27E6: 0x5B, 0x27E7: 0x5D}
BUILT = {**dict.fromkeys(map(ord, "≠≅≐"), (778, 716, 215)), ord("∉"): (667, 716, 215), **dict.fromkeys(map(ord, "⟶⟵⟹⟸⟼"), (1611, 511, 11)), **dict.fromkeys(map(ord, "⟷⟺"), (1833, 511, 11)),
         **dict.fromkeys(map(ord, "↪↩"), (1111, 511, 11)), ord("⊧"): (889, 750, 250), ord("⋮"): (278, 900, 0), ord("⋱"): (1167, 820, 0)}


def plain(f, cp):
    """Bold, sans and typewriter letters are fonts of their own in TeX."""
    if f == "math":
        for a, k in ((0x1D400, "tbf"), (0x1D5A0, "sf"), (0x1D670, "tt")):
            if a <= cp < a + 52:
                return k, (cp - a) % 26 + (65 if cp < a + 26 else 97)
        for a, k in ((0x1D7CE, "tbf"), (0x1D7E2, "sf"), (0x1D7F6, "tt")):
            if a <= cp < a + 10:
                return k, cp - a + 48
        if 0x1D6A8 <= cp <= 0x1D6C0:
            return "tbf", cp - 0x1D6A8 + 0x391
    return f, cp


CPOF = {k: {} for k in fonts}  # glyph -> code point
for _k, _m in cmaps.items():
    for _u, _n in _m.items():
        CPOF[_k].setdefault(_n, _u)


def metric(f, g, z):
    """Width and italic correction as TeX's Computer Modern has them at this
    size, and how to stretch and shift our glyph to cover the same ink."""
    k = SCALE[z + 1]
    src = sized(g, z) if f == "math" else g
    w = gsets[f][src].width * k
    ic = italic.get(src, 0) * k if f == "math" else 0
    if f == "rm" and z:  # the 8 point design is closer to what TeX uses in scripts
        src = cmaps["rm8"].get(CPOF["rm"].get(g), g)
    out = ("rm8" if f == "rm" and z else f), src
    cp = CPOF[f].get(g, 0)
    if g in ("emptyset", "emptyset.alt"):
        pf, cp = ("var" if g == "emptyset" else "math"), 0x2205
    elif f == "math" and cp in BUILT and w:
        cw, *hd = (x * j for x, j in zip(BUILT[cp], ([1, 1, 1], [.79, .7, .7], [.66, .5, .5])[z]))
        return out, cw, 0, cw / w, 0, hd
    elif f == "math" and g.endswith(".alt"):
        pf, cp = "scr", CPOF[f].get(g[:-4], 0)
    else:
        pf, cp = plain(f, ELSE.get(cp, cp))
    cp = f"{cp:04X}"
    cm = CM["chars"].get(pf, {}).get(cp) or (CM["chars"]["rm"].get(cp) if f == "math" else None)
    if SANS:  # the widths are of the serif Computer Modern
        cm = None
    if cp == "0020":
        cm, w = None, (1000 / 3, 269, 226)[z] if pf == "rm" else w
    b = bounds(*out)
    if cm and w and 0.4 < cm[("10", "7", "5")[z]][0] / w < 2.5:
        cw, ci, x0, x1, *hd = cm[("10", "7", "5")[z]]
        sx = (x1 - x0) / ((b[2] - b[0]) * k) if b[2] > b[0] else 1
        if 0.8 < sx < 1.3:
            sx = sx if abs(sx - 1) > 0.012 else 1
            return out, cw, ci if f in ("math", "rm", "tbf") else 0, sx, (x0 + x1) / 2 - sx * k * (b[0] + b[2]) / 2, hd
        return out, cw, ci if f in ("math", "rm", "tbf") else 0, 1, 0, hd
    return out, w, ic, 1, 0, None


def token(name, cls, parts, center=False):
    """parts: [(font, glyph)], set side by side; a number is a space.
    Sizes: text, script, sscript."""
    if name in tokens:
        return
    tokens[name] = cls
    mark("M_" + name)
    for z in range(3):
        k, x, out, hi, lo, last, ic = [1, 0.7, 0.5][z], 0, [], 0, 0, None, 0
        for part in parts:
            if not isinstance(part, tuple):
                x += part if z == 0 else 0
                continue
            f, g = part
            if last and last[0] == f:
                x += KERN.get(f, {}).get((CPOF[f].get(last[1]), CPOF[f].get(g)), 0) * k
            last = part
            (f, g), w, ic, sx, dx, hd = metric(f, g, z)
            b = bounds(f, g)
            dy = (AXIS - (b[1] + b[3]) / 2) * k if center else 0
            out.append((f, g, Transform(k * sx, 0, 0, k, x + dx, dy)))
            x += w + (ic if f == "math" or part is parts[-1] else 0)  # only the last upright letter
            h, dp = hd if hd and not center else (b[3] * k + dy, -(b[1] * k + dy))
            hi, lo = max(hi, h), max(lo, dp)
        w = max(0, round(x / UNIT))
        draw(f"g{z}_{name}", out, x)
        metrics[name, z] = (w, idx(hi), idx(lo))
        if len(parts) == 1 and parts[0][0] in ("math", "rm", "tbf"):
            slant[name, z] = round(ic / UNIT)


def mg(ch):
    cp = ord(ch) if isinstance(ch, str) else ch
    return cmaps["math"].get(0x2225 if cp == 0x2016 else cp)  # TeX's \\| is this wide


char_tok = {}  # text glyph -> token
MI = {c: chr(0x1D44E + i) for i, c in enumerate(string.ascii_lowercase)}
MI.update({c: chr(0x1D434 + i) for i, c in enumerate(string.ascii_uppercase)})
MI["h"] = "ℎ"
for c in string.ascii_letters:
    token(c, "o", [("math", mg(MI[c]))])
    char_tok[t(c)] = c
for c in string.digits:
    token("n" + c, "o", [("math", mg(c))])
    char_tok[t(c)] = "n" + c
for c, (ch, cls) in S.ASCII.items():
    n = f"s{ord(c):02X}"
    token(n, cls, [("math", mg(ch))])
    char_tok[t(c)] = n

cmd_tok = {}
missing = []
for name, (ch, cls) in {**S.SYMBOLS, **S.BIGOPS}.items():
    if not mg(ch):
        missing.append(name)
        continue
    n = f"x{ord(ch):04X}{cls}" + (name if name in ("emptyset", "iff", "implies", "impliedby") else "")
    dot = {"…": ("rm", cmaps["rm"][ord(".")]), "⋯": ("math", mg("⋅"))}.get(ch)
    token(n, cls, [dot, 1000 / 6, dot, 1000 / 6, dot] if dot else [1000 / 9, ("math", mg(ch)), 1000 / 6] if name == "colon" else [2500 / 9, ("math", mg(ch)), 2500 / 9] if name in ("iff", "implies", "impliedby") else [("math", "emptyset.alt" if name == "emptyset" else mg(ch))], center=cls == "p" and not dot)
    cmd_tok[name] = n
    if ord(ch) > 0x7F and ord(ch) not in cmap:
        cmap[ord(ch)] = tname(ord(ch))
        g = mg(ch)
        draw(tname(ord(ch)), [("math", g, Transform())], gsets["math"][g].width)
        char_tok[tname(ord(ch))] = n
tokens["dots"] = "i"  # \\dots: which kind depends on what follows
mark("M_dots")
cmd_tok["dots"] = cmd_tok["dotso"] = "dots"
for z in range(3):
    glyph_of["dots", z], metrics["dots", z] = f"g{z}_x2026i", metrics["x2026i", z]
for f in S.FUNCS + S.LIMFUNCS:
    token("f" + f, "p", [x for i, c in enumerate(f) for x in [*([1000 / 6] if f in S.SPACED and i == 3 else []), ("rm", cmaps["rm"][ord(c)])]])
    cmd_tok[f] = "f" + f
for f in S.SPLIT:
    token("f" + f, "p", [p for i, w in enumerate(f.split()) for p in [*([1000 / 6] if i else []), *(("rm", cmaps["rm"][ord(c)]) for c in w)]])
    cmd_tok[f] = "f" + f
token("fbmod", "b", [500 / 9, *[("rm", cmaps["rm"][ord(c)]) for c in "mod"], 500 / 9])
cmd_tok["bmod"] = "fbmod"
for c in "%&#_{}$":
    n = f"e{ord(c):02X}"
    token(n, "O" if c == "{" else "c" if c == "}" else "o", [("math", mg(c))])
    cmd_tok[c] = n
if missing:
    print("not in source font:", *missing)

ALPH = {}  # alphabet -> {char: token}
HOLES = {"bb": dict(zip("CHNPQRZ", "ℂℍℕℙℚℝℤ")), "cal": dict(zip("BEFHILMR", "ℬℰℱℋℐℒℳℛ")),
         "frak": dict(zip("CHIRZ", "ℭℌℑℜℨ"))}
for a, (U, L, N) in {"bf": (0x1D400, 0x1D41A, 0x1D7CE), "bb": (0x1D538, 0x1D552, 0x1D7D8),
                     "cal": (0x1D49C, None, None), "scr": (0x1D49C, None, None), "frak": (0x1D504, 0x1D51E, None),
                     "bi": (0x1D468, 0x1D482, 0x1D7CE), "sf": (0x1D5A0, 0x1D5BA, 0x1D7E2), "tt": (0x1D670, 0x1D68A, 0x1D7F6)}.items():
    ALPH[a] = {}
    for cs, start in ((string.ascii_uppercase, U), (string.ascii_lowercase, L), (string.digits, N)):
        for i, c in enumerate(cs):
            g = start and mg(HOLES.get("cal" if a == "scr" else a, {}).get(c) or start + i)
            if g and a == "scr" and g + ".alt" in gsets["math"]:
                g += ".alt"
            if g:
                ALPH[a][c] = f"{a}{ord(c):02X}"
                # the sans math font has serif letters here
                token(ALPH[a][c], "o", [("sf", cmaps["sf"][ord(c)]) if SANS and a == "sf" else ("math", g)])
for name, (ch, _) in S.SYMBOLS.items():  # bold greek
    cp = ord(ch)
    b = cp + 0x3A if 0x1D6E2 <= cp <= 0x1D71B else cp - 0x391 + 0x1D6A8 if 0x391 <= cp <= 0x3A9 else None
    if b and mg(b):
        for a in ("bi", "bf"):
            ALPH[a][name] = f"x{b:04X}o"
        token(f"x{b:04X}o", "o", [("math", mg(b))])
ALPH["it"] = {}
for c in string.ascii_letters + string.digits:
    ALPH["it"][c] = f"it{ord(c):02X}"
    token(ALPH["it"][c], "o", [("tit", cmaps["tit"][ord(c)])])
ALPH["rm"] = {}
for cp in TEXT:
    c = chr(cp)
    ALPH["rm"][c] = f"rm{cp:02X}"
    token(ALPH["rm"][c], "o", [roman(cp)])
for cp in TEXT:  # anything without a math meaning is set upright
    char_tok.setdefault(tname(cp), ALPH["rm"][chr(cp)])

if 0x2212 in cmap:
    char_tok[tname(0x2212)] = char_tok[t("-")]

# primes come pre-raised, and are not atoms so they never add space
tokens["prime"] = None
mark("M_prime")
for z, k in enumerate([1, 0.7, 0.5]):
    draw(f"g{z}_prime", [("math", mg("′"), Transform(k, 0, 0, k, -20 * k, 0))], round(30 * k) * UNIT)
    metrics["prime", z] = (round(30 * k), idx(750 * k), 0)
char_tok[t("'")] = "prime"
for i in range(1, 5):
    token(f"prime{i}", "o", [("math", mg("′"))] * i)
    if i > 1:
        tokens[f"primes{i}"] = None
        mark(f"M_primes{i}")
        for z in range(3):
            draw(f"g{z}_primes{i}", [(f, g, Transform(*tr[:4], tr[4] + 280 * SCALE[z + 1] * j, tr[5])) for j in range(i) for f, g, tr in outline[f"g{z}_prime"]], advance[f"g{z}_prime"] * i)
            metrics[f"primes{i}", z] = (metrics["prime", z][0] * i, *metrics["prime", z][1:])

# display-size big operators
for n in sorted({cmd_tok[c] for c in S.BIGOPS} | {n for n in tokens if n.startswith("x22") and tokens[n] == "p" or n in ("x222Bp", "x222Cp", "x222Dp", "x222Ep")} | {"x2A0Cp"}):
    g0 = mg(chr(int(n[1:-1], 16)))
    g = variants.get(g0, [g0])[-1] if len(variants.get(g0, [])) < 4 else variants[g0][1]
    b = bounds("math", g)
    dy = AXIS - (b[1] + b[3]) / 2
    # the width of an integral sign includes its slant
    integral = 0x222B <= int(n[1:-1], 16) <= 0x2233
    if (many := "∫∬∭⨌".find(chr(int(n[1:-1], 16)))) > 0:  # as amsmath makes them
        one = "x222Bp"
        for z, step in enumerate((500, 350, 250, 667)):
            draw(f"g{z}_{n}", [(f, h_, Transform(*tr[:4], tr[4] + step * j, tr[5])) for j in range(many + 1) for f, h_, tr in outline[f"g{z}_{one}"]], advance[f"g{z}_{one}"] + step * many)
            metrics[n, z] = (metrics[one, z][0] + round(step * many / UNIT), *metrics[one, z][1:])
            slant[n, z] = slant[one, z]
        continue
    slant[n, 3] = 44 if integral else 0
    w = gsets["math"][g].width
    draw(f"g3_{n}", [("math", g, Transform(1, 0, 0, 1, 0, dy))], w)
    w = round(w / UNIT)
    if integral:
        for z, k in enumerate([1, 0.7, 0.5]):
            x = gsets["math"][g0].width * k
            draw(f"g{z}_{n}", outline[f"g{z}_{n}"], x)
            metrics[n, z] = (round(x / UNIT), *metrics[n, z][1:])
            slant[n, z] = round(19 * k)
    air = 0 if integral else 100
    top, bot = (b[3] + dy + air, -b[1] - dy + air) if integral else (AXIS + 800, 800 - AXIS)
    metrics[n, 3] = (w, idx(top), idx(bot))

mark("M_strut")
tokens["strut"] = None
for z in range(3):
    draw(f"g{z}_strut", [], 0)
    metrics["strut", z] = (0, idx(840), idx(360))
mark("M_not")
tokens["not"] = None
for z, k in enumerate([1, 0.7, 0.5]):
    draw(f"g{z}_not", [("math", mg("/"), Transform(k, 0, 0, k, 140 * k, 0))], 0)
    metrics["not", z] = (0, 0, 0)
for c in "23456789nmkpdqrs":  # \\sqrt[n], always in scriptscript size
    n = f"ix{ord(c):02X}"
    tokens[n] = None
    mark("M_" + n)
    (f_, g_), w_, ic_, sx_, dx_, _ = metric("math", mg(MI.get(c, c)), 2)
    draw(f"g0_{n}", [(f_, g_, Transform(0.5 * sx_, 0, 0, 0.5, dx_, 0))], w_ + ic_)
    for z in range(3):
        metrics[n, z] = (round((w_ + ic_) / UNIT), 0, 0)

LIMTOK = {cmd_tok[c] for c in [*S.BIGOPS, *S.LIMFUNCS, *S.SPLIT]}

# --- delimiters and radicals -------------------------------------------------
DTOT = [500, 700, 1000, 1200, 1800, 2400, 3000, 3600, 4200, 4800, 5400, 6000, 6600, 7200]  # TeX's sizes
DMIN = [2, 2, 1, 0]
KINDS = {}  # delimiter char -> kind name
dwidth = {}
assembly = {g: c.GlyphAssembly.PartRecords for g, c in zip(_v.VertGlyphCoverage.glyphs, _v.VertGlyphConstruction) if c.GlyphAssembly}


for _p in itertools.chain(*assembly.values()):  # New Computer Modern's sans floor brackets have these as negative numbers
    for _n in ("StartConnectorLength", "EndConnectorLength", "FullAdvance"):
        if getattr(_p, _n) > 0x7FFF:
            setattr(_p, _n, 0x10000 - getattr(_p, _n))


def pieced(g, tot):
    """A tall sign put together from its top, bottom and repeated middle."""
    rec = assembly.get(g)
    if not rec:
        return None
    for n in range(1, 60):
        ps = [p for p in rec for _ in range(n if p.PartFlags & 1 else 1)]
        lap = [min(a.EndConnectorLength, b.StartConnectorLength) for a, b in zip(ps, ps[1:])]
        full = sum(p.FullAdvance for p in ps)
        if full - 20 * len(lap) >= tot:
            break
    room = max(0, full - tot)
    each = [room * x / sum(lap) for x in lap]
    y, out = 0, []
    for p, x in zip(ps, each + [0]):
        out.append((p.glyph, y - bounds("math", p.glyph)[1]))
        y += p.FullAdvance - x
    return out, y


def tall(g, tot):
    """Parts, width and height of sign g at a given height, bottom at 0."""
    if tot > 3100 and (p := pieced(g, tot)):
        return [("math", x, Transform(1, 0, 0, 1, 0, y)) for x, y in p[0]], gsets["math"][p[0][0][0]].width
    best = None
    for x in [g] + variants.get(g, []):
        b = bounds("math", x)
        if best is None or b[3] - b[1] <= tot * 1.02:
            best = (x, b)
    x, b = best
    ky = tot / (b[3] - b[1])
    kx = ky if tot < 1000 else 1
    return [("math", x, Transform(kx, 0, 0, ky, 0, -ky * b[1]))], gsets["math"][x].width * kx


# their widths in Computer Modern: text size, four larger ones, and put together from pieces
DWIDTH = {**dict.fromkeys("()", (389, 458, 597, 736, 792, 875)), **dict.fromkeys("[]", (278, 417, 472, 528, 583, 667)), **dict.fromkeys("{}", (500, 583, 667, 750, 806, 889)),
          **dict.fromkeys("⌊⌋⌈⌉", (444, 472, 528, 583, 639, 667)), **dict.fromkeys("⟨⟩", (389, 472, 611, 750, 806, 806)), **dict.fromkeys("/\\", (500, 578, 811, 1044, 1278, 1278))}


def delimiter(ch):
    kind = "none" if ch is None else f"{ord(ch):04X}"
    KINDS[ch] = kind
    for i, tot in enumerate(DTOT):
        tot = min(tot, 3000) if ch and ch in "⟨⟩/\\" else tot  # these have no taller form
        name = f"dl_{kind}_{i}"
        if ch is None:
            draw(name, [], 120)
            dwidth[kind, i] = 12
            continue
        ax = AXIS * ([0.5, 0.7][i] if i < 2 else 1)
        parts, w0 = tall(mg(ch), tot)
        w = DWIDTH[ch][min(i - 2, 5)] if i > 1 and ch in DWIDTH else w0
        draw(name, [(f, g, Transform(tr[0] * w / w0, 0, 0, tr[3], tr[4] * w / w0, tr[5] + ax - tot / 2)) for f, g, tr in parts], w)
        dwidth[kind, i] = round(w / UNIT)


for ch in list(S.DELIMS.values()) + list(S.DELIM_CMDS.values()):
    if ch not in KINDS:
        delimiter(ch)

BIGTOK = {}
MIDDLE = {}  # token -> kind of delimiter
for cmd, (i, cls) in S.BIG.items():
    for ch, kind in list(KINDS.items()):
        n = f"B{kind}{i}{cls}" + ("m" if cmd == "middle" else "")
        BIGTOK[cmd, kind] = n
        if cmd == "middle":
            MIDDLE[n] = kind
        if n not in tokens:
            tokens[n] = cls
            mark("M_" + n)
            for z in range(3):
                glyph_of[n, z] = f"dl_{kind}_{i}"
                metrics[n, z] = (dwidth[kind, i], idx(AXIS + DTOT[i] / 2), idx(DTOT[i] / 2 - AXIS))

# height, width, scale and rule of TeX's root signs, and which of them each style tries
ROOTS = [(500, 549, .5, 28), (700, 657, .7, 34), (1000, 833, 1, 40), (1200, 500, .5, 20), (1500, 500, .5, 20), (1260, 700, .7, 28), (1680, 700, .7, 28), (2100, 700, .7, 28),
         (1200, 1000, 1, 40), (1800, 1000, 1, 40), (2400, 1000, 1, 40), (3000, 1000, 1, 40), *((x, 1056, 1, 40) for x in range(3600, 6000, 600))]
RSTY = [[2, *range(8, 16)], [2, *range(8, 16)], [1, 2, 5, 6, 7, *range(11, 16)], [0, 1, 2, 3, 4, *range(10, 16)]]
RTH = [40, 40, 34, 28]
RTOT = [x[0] for x in ROOTS]
rwidth = {}
for i, (tot, w, k, th) in enumerate(ROOTS):
    parts, w0 = tall(mg("√"), tot / k)
    kx = w / w0
    rwidth[i] = round(w / UNIT)
    # hangs from the rule: top at its upper edge, right edge at the current point
    draw(f"rad_{i}", [(f, g, Transform(tr[0] * kx, 0, 0, tr[3] * k, tr[4] * kx - w, tr[5] * k - tot + th / 2)) for f, g, tr in parts], 0)

BRACE = 180  # narrowest horizontal brace
FBOX = 34  # room and rule of a frame
for u, cp in (("u", "uni23DF"), ("o", "uni23DE")):
    for x, part, w in (("l", "lft", 450), ("m", "md", 900), ("r", "rt", 450)):
        b, rule = bounds("math", f"{cp}.{part}"), bounds("math", f"{cp}.ex")
        draw(f"cb_{u}{x}", [("math", f"{cp}.{part}", Transform((w + 4) / (b[2] - b[0]), 0, 0, 1.18, 0, -1.18 * rule[1]))], w)
_a = bounds("math", mg("→"))
draw("ar_r", [("math", mg("→"), Transform(1, 0, 0, 1, -_a[2] + 30, -AXIS))], 0)
draw("ar_l", [("math", mg("←"), Transform(1, 0, 0, 1, -bounds("math", mg("←"))[0] - 10, -AXIS))], 0)
# accent -> the character that looks like Computer Modern's, its ink there and how far that is from the middle
CMACC = {"hat": (0x2C6, 116, 383, 540, 0), "tilde": (0x2DC, 83, 416, 575, 0), "vec": (None, 182, 625, 516, 76), "dot": (0x2D9, 85, 192, 563, 0), "ddot": (0xA8, 103, 396, 569, 0), "bar": (0xAF, 69, 430, 559, 0),
         "check": (0x2C7, 118, 381, 516, 0), "breve": (0x2D8, 100, 399, 522, 0), "acute": (0xB4, 206, 392, 510, 49), "grave": (0x60, 107, 293, 510, -50), "mathring": (0x2DA, 279, 470, 541, 0)}


def accent(name, f, g, k, x0, x1, y0, off):
    b = bounds(f, g)
    sx = (x1 - x0) / (b[2] - b[0])
    draw(name, [(f, g, Transform(k * sx, 0, 0, k, k * (off - sx * (b[0] + b[2]) / 2), k * (y0 - b[1])))], 0)


for name, cp in S.ACCENTS.items():
    for z, k in enumerate([1, 0.7, 0.5]):
        b = bounds("math", mg(cp))
        alt, x0, x1, y0, off = CMACC.get(name, (None, b[0], b[2], b[1], 0))
        g = cmaps["rm"].get(alt)
        accent(f"acc_{name}_{z}", *(("rm", g) if g else ("math", mg(cp))), k, x0, x1, y0, off)

_h = dict(zip(_v.HorizGlyphCoverage.glyphs, _v.HorizGlyphConstruction))
ACCH = {"tilde": 668, "dot": 668, "ddot": 668, "bar": 568, "check": 628, "vec": 714}  # heights in Computer Modern, 694 otherwise
XHT = [435, 301, 217]  # x-heights
WIDTHS, WIDEST = {}, {}  # width -> wide accents that fit at that width
for name, cp in S.WIDE.items():
    gs = [v.VariantGlyph for v in _h[mg(cp)].MathGlyphVariantRecord]
    for z, k in enumerate([1, 0.7, 0.5]):
        for i, (w, x0, x1, y0) in enumerate([(556, -5, 561, 562), (1000, -4, 1003, 575), (1444, -3, 1446, 575)] if name == "widehat" else [(556, 0, 555, 608), (1000, 0, 999, 624), (1444, 0, 1443, 623)]):
            g = min(gs, key=lambda g: abs(bounds("math", g)[2] - bounds("math", g)[0] - w))
            accent(f"acc_{name}_{i}_{z}", "math", g, k, x0, x1, y0, 0)
            lo = round(w * k / UNIT) if i else 0
            key = f"PW_{name}_{z}"
            WIDEST[key] = WIDTHS.setdefault(lo, {})[key] = f"acc_{name}_{i}_{z}"

# =============================================================================
# 1. Lexer: works on ordinary glyphs, before anything is known about math mode
# =============================================================================
LET = string.ascii_letters
LB, RB = t("{"), t("}")
for c in LET:
    base("cl_" + c)
CL = {"cl_" + c for c in LET}
STRUCT = ["binom", "dbinom", "tbinom", "frac", "dfrac", "tfrac", "cfrac", "not", "overset", "underset", "stackrel", "underline", "begin", "end", "hline",
          "xrightarrow", "xleftarrow", "textstyle", "scriptstyle", "scriptscriptstyle", "nolimits", "nonumber", "notag", "sqrt", "left", "right", "substack"]
WORDS = [c for c in cmd_tok if c.isalpha()] + STRUCT + list(S.ACCENTS) + S.OVERLINES + \
    [c for c in S.SPACES if c.isalpha()] + S.TEXT_ALPHABETS + list(S.FONT_CMDS) + list(S.FONT_SWITCHES) + list(S.BIG) + list(S.AROUND) + list(S.WIDE) + \
    list(S.TEXT_STYLES) + list(S.LETTERS) + [c for c in S.TEXT_SYMBOLS if c.isalpha()] + S.QUIET + S.QUIET_ARG + list(S.KEYS) + ["looseness", "underbrace", "overbrace", "mleft", "mright"] + \
    [c for c in S.DELIM_CMDS if c.isalpha()] + ["displaystyle", "limits", "middle", "operatornamewithlimits"]
WORDS = sorted(set(WORDS))
PUNCT = sorted(set("()[]|{}$%&#_\\ ,:>;!"))
SPACED = lambda *seq: [(*seq[:-1], SPACE, seq[-1]), seq]


def cname(c): return "c_" + "".join(x if x.isalpha() else f"{ord(x):02X}" for x in c)


for c in WORDS + PUNCT:
    base(cname(c))
C = cname
SPELL = {C(c): lit("\\" + c) for c in WORDS + PUNCT}
for f in S.SPLIT:
    SPELL[base(C(f))] = lit("\\operatorname*{" + f.replace(" ", "\\,") + "}")

accented = {}
for a, comb in S.COMBINING.items():
    for c in LET:
        x = unicodedata.normalize("NFC", c + chr(comb))
        if len(x) > 1 or ord(x) not in cmap:
            continue
        for arg in [(t(c),)] + ([(BSL, t(c))] if c == "i" else []):
            for tail in [(LB, *arg, RB), (SPACE, *arg) if a.isalpha() else arg]:
                accented[(BSL, t(a), *tail)] = accented[(LB, BSL, t(a), *tail, RB)] = t(x)
# \\newcommand and friends: everything below only sees the expanded text
assert not any(g[0] == "z" for g in e.kind)
ce_bad = macros.install(e, TEXT, [cp for cp in cmap if cp not in TEXT], tname, before_restore=chem.guard)

e.liga(accented, "accents")
ce = chem.Quote(e, ce_bad, t, {c: C(c) for c in PUNCT}, {g: "M_" + char_tok[g] for cp, g in cmap.items() if cp > 127})
e.liga({(BSL, t(c)): C(c) for c in PUNCT} | ce.prefixes, "escapes")
cmd_letters = {t(c): "cl_" + c for c in LET}
e.ctx([([{BSL} | CL], cmd_letters, []), *ce.rules], see={ce.end}, base=True, tag="cmd letters")
ce.recover(e, {BSL} | CL, cmd_letters)
e.liga({(BSL, *("cl_" + c for c in w)): C(w) for w in WORDS}, "commands")
e.ctx([([], {C(w): SPELL[C(w)] for w in WORDS}, [CL])], base=True, tag="unknown commands")
e.simple({"cl_" + c: t(c) for c in LET}, "unknown command letters")

# \label{..} disappears once it is closed, \cite{x} becomes [x]
KEY = LET + string.digits + ":.,;_-+*/='&@() "
kinds = {"gone": S.QUIET_ARG, **{b: [c for c, x in S.KEYS.items() if x == b] for b in dict.fromkeys(S.KEYS.values())}}
# Share the scan of braced keys to cover the cost of quoting \ce above.
# Key alphabets exclude commands, so their runs cannot overlap. Keep
# the per-command undo steps in their original order.
key_rules, key_args = [], []
for n, (k, names) in enumerate(kinds.items()):
    base(f"key{n}_in", f"key{n}_out", "gone")
    key = {t(c): base(f"key{n}_" + t(c)) for c in KEY}
    inside = {f"key{n}_in"} | set(key.values())
    cmds = {C(c) for c in names}
    key_rules += [([cmds], {LB: f"key{n}_in"}, []), ([inside], {**key, RB: f"key{n}_out"}, [])]
    key_args.append((k, key, inside, cmds))
e.ctx(key_rules, base=True, tag="keys")
for n, (k, key, inside, cmds) in enumerate(key_args):
    if k == "gone":
        e.reverse([({g: "gone" for g in inside}, [{f"key{n}_out", "gone"}])], base=True, tag="keys")
        # DirectWrite doesn't run reverse lookups. This does the same, and finds nothing left in HarfBuzz.
        e.ctx([([], {g: "gone" for g in inside}, [inside] * i + [{f"key{n}_out", "gone"}]) for i in range(16)], base=True, tag="keys")
        e.again(len(e.main) - 1)
        e.ctx([([], {c: "gone" for c in cmds}, ["gone"])], base=True, tag="keys")
        e.simple({**{g: src for src, g in key.items()}, f"key{n}_in": LB, f"key{n}_out": "nul", "gone": "nul"}, "keys")
    else:
        e.ctx([([], {c: "nul" for c in cmds}, [f"key{n}_in"])], base=True, tag="keys")
        e.simple({**{g: src for src, g in key.items()}, f"key{n}_in": t(k[0]) if k[0] else "nul", f"key{n}_out": t(k[1]) if k[1] else "nul"}, "keys")
e.liga({(C("begin" if i else "end"), LB, *lit(n), RB): "nul" for n in S.QUIET_ENVS for i in (0, 1)} |
       {(C("looseness"), *lit(n)): "nul" for n in ("=-1", "=1")} |
       {(C(c), t("*")): C(c) for c in ("section", "subsection", "subsubsection", "paragraph", "vspace", "hspace")} |
       {(C(c), LB, RB): C(c) for c in [*S.LETTERS, *S.TEXT_SYMBOLS] if c.isalpha()} |
       {(C(c), SPACE): C(c) for c in [*S.LETTERS, *S.TEXT_SYMBOLS, *S.QUIET] if c.isalpha() and c != "item"}, "text commands")
# \text{..}, \mathbb{..}, \textbf{..}: a brace that switches alphabets
alph_glyphs = {"rm": {t(c): base(f"a_{tok}") for c, tok in ALPH["rm"].items() if c not in "{}$\\"}}
for a in STYLED:
    alph_glyphs[a] = {tname(cp): f"{a}_{cp:04X}" for cp in TEXT if f"{a}_{cp:04X}" in e.kind and chr(cp) not in "{}$\\"}
ESC = "%&#_$"
for a, m in alph_glyphs.items():  # escaped characters
    m.update({C(c): f"{a}_{ord(c):04X}" if a in STYLED else base(f"a_esc{ord(c):02X}") for c in ESC + ("{}" if a == "rm" else "")})
for a in STYLED:
    alph_glyphs[a] |= {C(n): f"{a}_{n}" for n in LOGOS}
# The runs start at distinct commands and contain no braces or other
# style commands. Read the letters together, then remove the braces.
alphabet_rules, styled_runs = [], []
for a, m in alph_glyphs.items():
    cmds = {C(k) for k in S.TEXT_ALPHABETS} if a == "rm" else {C(k) for k, v in S.TEXT_STYLES.items() if v == a}
    got = set(m.values())
    alphabet_rules += [([cmds, LB], m, []), ([got], m, [])]
    if a in STYLED:
        styled_runs.append((a, cmds, got))
e.ctx(alphabet_rules, base=True, tag="alphabets")
for a, cmds, got in styled_runs:
    e.ctx([([got], {RB: "nul"}, []), ([cmds | {"nul"}], {LB: "nul"}, [got]), ([], {c: "nul" for c in cmds}, [LB, got]),
           ([], {c: "nul" for c in cmds}, ["nul", got])], base=True, tag=f"braces {a}")

mark("m_co", "m_cc")  # around an accepted \\ce{...}
ce_fail, ce_tok, ce_spell = chem.install(e, t, C, ce, ALPH["rm"], alph_glyphs["rm"], cmd_tok)

# \\operatorname*{argmax}, \\not=, \\sqrt[3], \\big(
limits = {}
for f in S.LIMFUNCS + S.SPLIT:
    for mid in [()] if f in S.LIMFUNCS else [(C(","),), (SPACE,), (C(";"),), (C(" "),), (t("~"),), (C(","), SPACE)]:
        name = lit(f) if not mid else [*lit(f.split()[0]), *mid, *lit(f.split()[1])]
        limits[C("operatorname"), t("*"), LB, *name, RB] = limits[C("operatornamewithlimits"), LB, *name, RB] = C(f)
        for w in ("mathrm", "text", "operatorname", "textrm"):
            limits[C("mathop"), LB, C(w), LB, *[alph_glyphs["rm"].get(x, x) if w[:4] == "text" else x for x in name], RB, RB] = C(f)
        limits[C("mathop"), LB, C("rm"), SPACE, *name, RB] = C(f)
e.liga(limits | \
       {(C("operatorname"), LB, *lit(f), RB): C(f) for f in S.FUNCS} |
       {seq: C(b) for a, b in S.NOT.items() for seq in SPACED(C("not"), t(a) if len(a) == 1 else C(a)) if b in cmd_tok}, "\\not")
e.liga({(C("operatorname"), t("*")): C("operatorname")}, "starred")
for c in "23456789nmkpdqrs":
    base(f"idx_{c}")
    SPELL[f"idx_{c}"] = lit("\\sqrt[" + c + "]")
e.liga({(C("sqrt"), t("["), t(c), t("]")): f"idx_{c}" for c in "23456789nmkpdqrs"}, "root index")
base("cfrac_in", "cstrut")
SPELL["cstrut"] = lit("")
e.liga({(C("cfrac"), LB): "cfrac_in"}, "cfrac")
e.simple({"cfrac_in": [C("dfrac"), LB, "cstrut"]}, "cfrac")
DSRC = [(t(k), v) for k, v in S.DELIMS.items()] + [(C(k), v) for k, v in S.DELIM_CMDS.items()]
bigs = {}
for cmd in S.BIG:
    for src, ch in DSRC:
        g = base(f"big_{cmd}_{src}")
        SPELL[g] = SPELL[C(cmd)] + SPELL.get(src, [src])
        for seq in [*SPACED(C(cmd), src), (C(cmd), LB, src, RB)]:
            bigs[seq] = g
e.liga(bigs, "\\big")

# type -> (columns, alignment of column k, space before column k, cell style, line spacing)
MAT = {"c": (10, lambda k: "c", lambda k: 100, T), "l": (10, lambda k: "l", lambda k: 100, T), "L": (4, lambda k: "l", lambda k: 100, D),
       "a": (8, lambda k: "rl"[k % 2], lambda k: 0 if k % 2 else 100, D), "e": (3, lambda k: "rcl"[k], lambda k: 28, D),
       "g": (1, lambda k: "c", lambda k: 0, D), "s": (6, lambda k: "c", lambda k: 40, SC)}
# table -> its columns, how its rows are spaced, and room before and after it
TABLES = {"c": ("c", 0, 0, 0), "A": ("c", 0, 50, 50), "l": ("l", 3, 0, 0), "B": ("l", 0, 50, 50), "L": ("L", 3, 0, 0), "a": ("a", 1, 0, 0), "e": ("e", 1, 0, 0),
          "g": ("g", 1, 17, 0), "s": ("s", 2, 17, 17), "k": ("s", 4, 0, 0)}
ENVS = {"matrix": ("c",), "pmatrix": ("c", "(", ")"), "bmatrix": ("c", "[", "]"), "Bmatrix": ("c", "{", "}"), "vmatrix": ("c", "|", "|"),
        "Vmatrix": ("c", "‖", "‖"), "array": ("A",), "arrayl": ("B",), "cases": ("l", "{", None), "dcases": ("L", "{", None), "rcases": ("l", None, "}"),
        "aligned": ("a",), "split": ("a",), "alignedat": ("a",), "gathered": ("g",), "smallmatrix": ("s",), "substack": ("k",), "subarray": ("k",), "tabular": ("B",),
        "sstack": ("k",)}  # sstack is \substack{..}
TOPENVS = {**{n + x: ("a",) for n in ("align", "flalign") for x in ("", "*")}, **{n + x: ("g",) for n in ("gather", "multline") for x in ("", "*")},
           "eqnarray": ("e",), "eqnarray*": ("e",), "equation": (), "equation*": (), "displaymath": (), "math": ()}
envs = {}
for n in [*ENVS, *TOPENVS]:
    if n == "sstack":
        SPELL[base("begin_sstack")], SPELL[base("end_sstack")] = lit("\\substack{"), [RB]
        continue
    src = "array}{l" if n == "arrayl" else n + "}"
    for w in ("begin", "end"):
        if n == "arrayl" and w == "end":
            continue
        g = base(f"{w}_{n}")
        SPELL[g] = lit("\\" + w + "{" + src)
        envs[(C(w), LB, *lit(src))] = g
e.liga(envs, "environments")
# the column specification of an array
SPEC = {t(c): base("sp" + t(c)) for c in LET + string.digits + "|@.!<>:,*-+= ("} | {LB: base("sp" + LB)}
SPELL.update({v: [k] for k, v in SPEC.items()})
SPEC_IN = {"begin_array", "begin_arrayl", "begin_tabular", "begin_subarray", "begin_alignedat"} | set(SPEC.values())
base("sp_end")
SPELL["sp_end"] = [RB]
e.ctx([([SPEC_IN], {**SPEC, RB: "sp_end"}, [])], base=True, tag="column specification")

# \substack{..}: find the brace that closes it, up to 3 levels of braces inside
base("ssb")
mark("qs", "qe", "qo", "qc", *(f"q{x}_{n}" for x in "oc" for n in (1, 2, 3)))
e.liga({seq: "ssb" for seq in SPACED(C("substack"), LB)}, "\\substack")
e.simple({"ssb": "qs", LB: "qo", RB: "qc"}, "\\substack")
e.ctx([([{"qs", "qc_1"}], {"qo": "qo_1", "qc": "qe"}, []), ([{"qo_1", "qc_2"}], {"qo": "qo_2", "qc": "qc_1"}, []),
       ([{"qo_2", "qc_3"}], {"qo": "qo_3", "qc": "qc_2"}, []), ([{"qo_3"}], {"qc": "qc_3"}, [])], see={"qe"}, tag="\\substack")
e.simple({"qs": "begin_sstack", "qe": "end_sstack", **{g: b for x, b in (("o", LB), ("c", RB)) for g in (f"q{x}", *(f"q{x}_{n}" for n in (1, 2, 3)))}}, "\\substack")

# implicit braces around single-token arguments: x^2, \frac12, \sqrt x
base("ib", "ie")
single = {t(c) for c in LET + string.digits + "+-*/=<>()[],;.:!?|'"} | {C(c) for c in cmd_tok} | \
    set(alph_glyphs["rm"].values()) | {g for g in char_tok if int(g[2:], 16) > 0x7F}
wrap = {g: ["ib", g, "ie"] for g in single}
ONE = {C(c) for c in ["sqrt", "underline", "underbrace", "overbrace", *S.ACCENTS, *S.WIDE, "xrightarrow", "xleftarrow", *S.OVERLINES, *S.FONT_CMDS, *S.AROUND]} | {t("^"), t("_")} | {g for g in SPELL if g.startswith("idx_")}
FRAC = {C("frac"), C("dfrac"), C("tfrac"), C("cfrac"), C("binom"), C("dbinom"), C("tbinom"), C("overset"), C("underset"), C("stackrel")}
e.ctx([([ONE | FRAC], wrap, []), ([ONE | FRAC, SPACE], wrap, []),
       ([FRAC, "ib", single, "ie"], wrap, []), ([FRAC, "ib", single, "ie", SPACE], wrap, []),
       ([FRAC, SPACE, "ib", single, "ie"], wrap, []), ([FRAC, SPACE, "ib", single, "ie", SPACE], wrap, [])], base=True, tag="implicit args")

# =============================================================================
# 2. Find formulas and number the braces by depth
# =============================================================================
DOL = {"d": "$", "dd": "$$", "lb": "\\[", "rb": "\\]", "lp": "\\(", "rp": "\\)", "be": "", "ee": "", "ce": ""}
for r in ("d", "do", "dc", "dn", "dd", "lb", "rb", "lp", "rp", "be", "ee"):
    mark("m_" + r)
for k in "gilm":
    mark("mo_" + k, "mc_" + k)
base("dollars")
e.liga({(t("$"), t("$")): "dollars"}, "$$")
# as in pandoc, "$5 and $6" is money: an opener touches what follows it, a
# closer touches what precedes it
e.ctx([([SPACE], {t("$"): "m_dn"}, [SPACE]), ([], {t("$"): "m_dc"}, [SPACE]), ([SPACE], {t("$"): "m_do"}, []),
       ([ce.raw[" "]], {t("$"): "m_do"}, [])],
      see={ce_fail}, base=True, tag="$ direction")
DELG = {}
for side, cmd in (("L", "left"), ("R", "right")):
    for src, ch in DSRC:
        raw = f"{side}raw_{src}"
        DELG[raw] = (side, KINDS[ch], SPELL[C(cmd)] + SPELL.get(src, [src]))
        base("b" + raw)
        mark(raw, f"{side}_{KINDS[ch]}")
e.liga({seq: "b" + r for r in DELG for cmd in (("left", "mleft") if r[0] == "L" else ("right", "mright")) for seq in SPACED(C(cmd), r[5:])}, "\\left \\right")
e.simple({t("$"): "m_d", "dollars": "m_dd", C("["): "m_lb", C("]"): "m_rb", C("("): "m_lp", C(")"): "m_rp",
          **{f"begin_{n}": (["m_be"] if n in TOPENVS else []) + (["mo_l"] if x[1:] else []) + [mark(f"Bm_{n}")] + (["mo_m", "mo_i"] if x else [])
             for n, x in {**ENVS, **TOPENVS}.items()},
          **{f"end_{n}": (["mc_i", "mc_m"] if x else []) + [mark(f"Em_{n}")] + (["mc_l"] if x[1:] else []) + (["m_ee"] if n in TOPENVS else [])
             for n, x in {**ENVS, **TOPENVS}.items() if n != "arrayl"},
          t("&"): ["mc_i", mark("AMP"), "mo_i"], C("\\"): ["mc_i", mark("CR"), "mo_i"],
          LB: "mo_g", RB: "mc_g", "ib": "mo_i", "ie": "mc_i",
          ce_fail: ["mo_i"] * (DEPTH + 1),  # reject the math span using the ordinary overflow check
          **{"b" + r: ["mo_l", r] if r[0] == "L" else [r, "mc_l"] for r in DELG}}, "to marks")

# Editors keep the shaping of text on either side of an edit when the shaper
# says it is safe to split there, but one more $ can change the whole paragraph.
# Matching every character together with the one before it, and changing
# nothing, flags every position as unsafe.
SOLID = {g for g, k in e.kind.items() if k == 1 and g[0] != "z" and g not in outline or g[:2] in ("t_", "a_") or g.split("_")[0] in STYLED} | \
    {f"m{x}_{k}" for x in "oc" for k in "gilm"} | set(DELG) | {f"m_{r}" for r in ("d", "do", "dc", "dn", "dd", "lb", "rb", "lp", "rp", "be", "ee", "co", "cc")} | \
    {g for g in e.kind if g[:3] in ("Bm_", "Em_")} | {"AMP", "CR"}
SOLID.difference_update(ce.ligatures)  # as before, text ligatures only take part in the final text pass
e.ctx([([SOLID], {g: g for g in SOLID}, [])], base=True, tag="paragraph is one unit")

LV = range(1, DEPTH + 1)
for k in "gilm":
    mark(f"E_o{k}", f"E_c{k}", f"T_o{k}", f"T_c{k}")
    for d in LV:
        mark(f"o_{d}_{k}", f"c_{d}_{k}")
for l in DOL:
    mark(f"bad_{l}", f"txt_{l}", f"c0_{l}")
OPENERS = {"m_d": ("T", "d"), "m_do": ("T", "d"), "m_dd": ("D", "dd"), "m_lb": ("D", "lb"), "m_lp": ("T", "lp"), "m_be": ("D", "be")}
for s, l in dict.fromkeys(OPENERS.values()):
    mark(f"o0_{s}_{l}")
CLOSERS = {"m_d": "d", "m_dc": "d", "m_dd": "dd", "m_rb": "rb", "m_rp": "rp", "m_ee": "ee"}

# \\ce works in text too: outside math its ends open and close a formula. Inside,
# they do nothing. A dollar only opens math here if the next one can close it,
# so that chemistry can follow a price.
inside = {g: mark("i" + g) for g in OPENERS}
e.ctx([([set(inside.values())], dict.fromkeys(CLOSERS), []), ([], inside, [set(CLOSERS)])], see=set(OPENERS), tag="chemistry in text")
within = {g: mark("i" + g) for g in ("m_co", "m_cc")}
e.ctx([([{*inside.values(), *within.values()}], within, [])], see={*OPENERS, *CLOSERS}, tag="chemistry in text")
e.simple({i: g for g, i in inside.items()}, "chemistry in text")
OPENERS["m_co"], CLOSERS["m_cc"] = ("T", "ce"), "ce"
mark("o0_T_ce")
O0 = {f"o0_{s}_{l}" for s, l in OPENERS.values()}
OK3 = "gilm"
BADS = {f"E_{x}{k}" for x in "oc" for k in OK3}


def ob_(d): return {f"o_{d}_{k}" for k in OK3}
def cb_(d): return {f"c_{d}_{k}" for k in OK3}


rules = [([], {"m_co": "o0_T_ce"}, [])]
for d in range(0, DEPTH + 1):
    prev = (O0 if d == 0 else ob_(d)) | (cb_(d + 1) if d < DEPTH else set())
    m = {}
    for k in OK3:
        m[f"mo_{k}"] = f"o_{d+1}_{k}" if d < DEPTH else f"E_o{k}"
        m[f"mc_{k}"] = f"c_{d}_{k}" if d else f"E_c{k}"
    for g, l in CLOSERS.items():
        m[g] = f"c0_{l}" if d == 0 else f"bad_{l}"
    rules.append(([prev], m, []))
rules.append(([BADS], {**{f"mo_{k}": f"E_o{k}" for k in OK3}, **{f"mc_{k}": f"E_c{k}" for k in OK3},
                       **{g: f"bad_{l}" for g, l in CLOSERS.items()}}, []))
rules.append(([], {**{f"mo_{k}": f"T_o{k}" for k in OK3}, **{f"mc_{k}": f"T_c{k}" for k in OK3},
                   **{g: f"txt_{l}" for g, l in CLOSERS.items()},
                   **{g: f"o0_{s}_{l}" for g, (s, l) in OPENERS.items()}, "m_dn": "txt_d"}, []))
C0 = {f"c0_{l}" for l in DOL}
BAD0 = {f"bad_{l}" for l in DOL}
e.ctx(rules, see=C0 | BAD0, tag="depth")
mark("ok_T", "ok_D")
OK = {"ok_T", "ok_D"}
e.ctx([([], {f"o0_{s}_{l}": f"ok_{s}" for s, l in OPENERS.values()}, [C0])], see=O0 | BAD0, tag="closed formulas")

# braces inside a valid formula become structure, everything else goes back to text
valid = {}
for d in LV:
    for k in OK3:
        r = k if k in "lm" else "g"
        valid[f"o_{d}_{k}"] = mark(f"vo_{d}_{r}")
        valid[f"c_{d}_{k}"] = mark(f"vc_{d}")
for r, (side, kind, _) in DELG.items():
    valid[r] = f"{side}_{kind}"
for n, x in {**ENVS, **TOPENVS}.items():
    valid[f"Bm_{n}"] = ([f"L_{KINDS[x[1]]}"] if x[1:] else []) + [mark(f"MK_{x[0]}") if x else mark("M_nul")]
    if n != "arrayl":
        valid[f"Em_{n}"] = f"R_{KINDS[x[2]]}" if x[1:] else "M_nul"
valid["AMP"], valid["CR"] = mark("AMPv"), mark("CRv")
valid.update(dict.fromkeys(within.values(), "M_nul"))
e.ctx([([OK], valid, [])], see=O0 | BAD0 | C0, tag="valid braces")
back = {}
for k, (o, c) in {"g": ([LB], [RB]), "i": ("nul", "nul"), "l": ("nul", "nul"), "m": ("nul", "nul")}.items():
    for p in ("E", "T"):
        back[f"{p}_o{k}"], back[f"{p}_c{k}"] = o, c
    for d in LV:
        back[f"o_{d}_{k}"], back[f"c_{d}_{k}"] = o, c
for l, s in DOL.items():
    back[f"bad_{l}"] = back[f"txt_{l}"] = lit(s) or "nul"
for s, l in OPENERS.values():
    back[f"o0_{s}_{l}"] = lit(DOL[l]) or "nul"
for r, (_, _, spell) in DELG.items():
    back[r] = spell
for g in [g for g in e.kind if g[:3] in ("Bm_", "Em_")]:
    back[g] = SPELL[("begin_" if g[0] == "B" else "end_") + g[3:]]
back["AMP"], back["CR"] = t("&"), lit("\\\\")
back.update(dict.fromkeys(within.values(), "nul"))
e.simple(back, "undo outside math")

# characters after an opener are tokens; converted ones vanish from view, so
# the whole formula sees the opener directly
STYLES = {"displaystyle": "M_disp", "textstyle": "M_styT", "scriptstyle": "M_styS", "scriptscriptstyle": "M_styU"}
mark("M_space", "M_sup", "M_sub", "M_nul")
# commands with arguments: token -> roles of their arguments
ARGS = {"sup": ("sup",), "sub": ("sub",), "sqrt": ("rad",), "overline": ("overline",), "underline": ("underline",), "underbrace": ("ubn",), "overbrace": ("obn",),
        "frac": ("num", "den"), "dfrac": ("dnum", "dden"), "tfrac": ("tnum", "tden"), "binom": ("bnum", "bden"),
        "overset": ("osn", "osd"), "underset": ("usn", "usd"), "stackrel": ("ssn", "ssd"), "xrightarrow": ("xra",), "xleftarrow": ("xla",),
        **{f"acc_{a}": (f"acc_{a}",) for a in [*S.ACCENTS, *S.WIDE]}, **{f"ar_{a}": (f"ar_{a}",) for a in S.AROUND}}
SPELLING = {"sup": "^", "sub": "_", **{k: "\\" + k.split("_")[-1] for k in ARGS if k not in ("sup", "sub")}}
for k in ARGS:
    mark("M_" + k)
for f in ALPH:
    mark("M_F_" + f, "M_S_" + f)
tok = {g: "M_" + n for g, n in char_tok.items()}
tok.update({C(c): "M_" + n for c, n in cmd_tok.items()})
tok.update({alph_glyphs["rm"][t(c)]: "M_" + n for c, n in ALPH["rm"].items() if t(c) in alph_glyphs["rm"]})
for a in STYLED:  # \\textbf inside math
    tok.update({g: "M_" + ({"tit": ALPH["it"], "tt": ALPH["tt"], "sf": ALPH["sf"], "sc": ALPH["rm"]}.get(a, ALPH["bf"]).get(chr(int(src[2:], 16))) or ALPH["rm"][chr(int(src[2:], 16))]) for src, g in alph_glyphs[a].items() if g[len(a) + 1:] not in LOGOS})
tok.update({SPACE: "M_space", t("^"): "M_sup", t("_"): "M_sub", "nul": "M_nul", C("not"): "M_not", **{C(k): mark(m_) for k, m_ in STYLES.items()},
            **{C(k): "M_" + k for k in ARGS if C(k) in SPELL and k not in ("sup", "sub")}, C("cfrac"): "M_dfrac", "cstrut": "M_strut", C("dbinom"): "M_binom", C("tbinom"): "M_binom",
            **{g: "M_nul" for g in [*SPEC.values(), "sp_end"]}, **{C(k): "M_nul" for k in ("hline", "limits", "nolimits", "nonumber", "notag")},
            **{C(k): "M_F_" + f for k, f in S.FONT_CMDS.items()}, **{C(k): "M_S_" + f for k, f in S.FONT_SWITCHES.items()},
            **{C(k): ["M_F_rm", "M_ar_" + k] if k == "operatorname" else "M_ar_" + k for k in S.AROUND},
            **{f"idx_{c}": [f"M_ix{ord(c):02X}", "M_sqrt"] for c in "23456789nmkpdqrs"},
            **{f"big_{cmd}_{src}": "M_" + BIGTOK[cmd, KINDS[ch]] for cmd in S.BIG for src, ch in DSRC}})
tok.update({C(a): f"M_acc_{a}" for a in [*S.ACCENTS, *S.WIDE]})
tok.update({alph_glyphs["rm"][C(c)]: "M_" + ALPH["rm"][c] for c in ESC + "{}"})
tok.update({C(a): "M_nul" for a in [*S.TEXT_ALPHABETS, *S.QUIET]})
tok[t("~")] = tok[alph_glyphs["rm"][t("~")]] = "M_sp_" + C(" ")
SPC = {}
for c, w in S.SPACES.items():
    SPC[mark("M_sp_" + C(c))] = w
    tok[C(c)] = "M_sp_" + C(c)
tok.update(ce_tok)
for g in list(SPELL):
    if g not in tok and all(x == t("|") or x in char_tok for x in SPELL[g]):
        tok[g] = ["M_s7C" if x == t("|") else "M_" + char_tok[x] for x in SPELL[g]]
e.ctx([([OK], tok, [])], see=O0 | C0 | BAD0, base=True, tag="tokenise")
prime_runs = {1: "M_prime", **{i: f"M_primes{i}" for i in range(2, 5)}}
e.liga({("M_prime",) * i: prime_runs[i] for i in range(2, 5)}, "primes")
SV = {f"vo_{d}_{k}" for d in LV for k in "glm"} | {f"vc_{d}" for d in LV}
MTOK = {g for g in e.kind if g.startswith("M_") and g not in ("M_space", "M_nul")}
e.ctx([([m, "M_sup"], {f"vo_{d}_g": [f"vo_{d}_g", f"M_prime{i}"] for d in LV}, []) for i, m in prime_runs.items()], see=MTOK | SV, tag="primes")
e.ctx([([], {m: "M_nul" for m in prime_runs.values()}, ["M_sup"])], see=MTOK | SV, tag="primes")
e.ctx([([(OK if d == 0 else {f"vo_{d}_{k}" for k in "glm"}) | {f"vc_{d+1}"}], {m: ["M_sup", f"vo_{d+1}_g", f"M_prime{i}", f"vc_{d+1}"] for i, m in prime_runs.items()}, []) for d in range(DEPTH)],
      see=SV | OK | C0, tag="primes")
e.simple({**SPELL, **ce_spell, "cstrut": "nul", **{g: SPELL.get(src, src) for src, g in alph_glyphs["rm"].items()}, **{C(c): "nul" for c in S.QUIET}, C(","): kern(17), C("quad"): kern(100), C("qquad"): kern(200),
          **{C(c): t(x) for c, x in S.LETTERS.items()}, **{C(c): lit(x) or "nul" for c, x in S.TEXT_SYMBOLS.items()}, C("TeX"): "logo_TeX", C("LaTeX"): "logo_LaTeX", C("{"): LB, C("}"): RB}, "commands outside math")

RIGHT = {"M_" + n for n, c in tokens.items() if c == "c" and n not in ("s21", "s3F")} | {f"R_{k}" for k in KINDS.values() if f"R_{k}" in e.kind} | C0
STOPS = {"M_s2C", "M_s3B", "M_s2E"}
e.ctx([([], {"M_dots": "M_x22EFi"}, [{"M_" + n for n, c in tokens.items() if c in ("b", "r")} | {"M_" + n for n in LIMTOK}]),
       ([], {"M_dots": ["M_x2026i", "M_sp_" + C(",")], "M_x22EFi": ["M_x22EFi", "M_sp_" + C(",")]}, [RIGHT]),
       ([], {"M_x22EFi": ["M_x22EFi", "M_sp_" + C(",")]}, [STOPS]), ([], {"M_dots": "M_x2026i"}, [])],
      see={g for g in e.kind if g.startswith("M_") and g not in ("M_space", "M_nul")} | SV | {"AMPv", "CRv"}, tag="dots")

# =============================================================================
# 3. Parse: what is each brace for?
# =============================================================================
ANYB = {f"vo_{d}_{k}" for d in LV for k in "glm"} | {f"vc_{d}" for d in LV}
MT = {g for g in e.kind if g.startswith("M_") and g not in ("M_space", "M_nul")}
for d in range(0, DEPTH + 1):
    for f in ALPH:
        mark(f"FO_{d}_{f}")
# \\mathbf{..} governs its group; {\\bf ..} the rest of the group it is in
e.ctx([([f"M_F_{f}"], {f"vo_{d}_g": [f"FO_{d}_{f}", f"vo_{d}_g"] for d in LV}, []) for f in ALPH] +
      [([f"M_F_rm", "M_ar_operatorname"], {f"vo_{d}_g": [f"FO_{d}_rm", f"vo_{d}_g"] for d in LV}, [])], see=ANYB | MT, tag="font commands")
sw = []
for d in range(0, DEPTH + 1):
    prev = (OK if d == 0 else {f"vo_{d}_g", f"vo_{d}_l"}) | ({f"vc_{d+1}"} if d < DEPTH else set())
    sw.append(([prev], {f"M_S_{f}": f"FO_{d}_{f}" for f in ALPH}, []))
e.ctx(sw, see=ANYB | C0, tag="font switches")
MI_TOK = {**{c: c for c in LET}, **{c: "n" + c for c in string.digits}, **{c: cmd_tok[c] for c in S.SYMBOLS if c in cmd_tok and len(c) > 1}}
fmap = {f: {"M_" + MI_TOK[c]: "M_" + n for c, n in ALPH[f].items() if c in MI_TOK} for f in ALPH}
for d in reversed(range(0, DEPTH + 1)):
    e.ctx([([f"FO_{d}_{f}"], fmap[f], []) for f in ALPH], see={f"vc_{d}"} if d else C0 | OK, tag="fonts")
for n, cp in (("ffi", 0xFB03), ("ffl", 0xFB04), ("ff", 0xFB00), ("fi", 0xFB01), ("fl", 0xFB02)):
    token("l" + n, "o", [("rm", cmaps["rm"][cp])])
e.liga({tuple("M_" + ALPH["rm"][c] for c in n): "M_l" + n for n in ("ffi", "ffl", "ff", "fi", "fl")}, "ligatures in math")
e.ctx([([], {"ok_T": "ok_D"}, ["M_disp"]), ([], {"ok_D": "ok_T"}, ["M_styT"])], see=MT | ANYB | C0, tag="displaystyle")

NUMS = ("num", "bnum", "dnum", "tnum", "osn", "usn", "ssn")
DENS = {"num": "den", "bnum": "bden", "dnum": "dden", "tnum": "tden", "osn": "osd", "usn": "usd", "ssn": "ssd"}
NUM1 = {n: n + "1" for n in NUMS}
ROLES = ["ord", "inD", "inT", "inS", "inU", "lr", "num", "den", "sup", "sub", "sup2", "sub2", "rad", "overline",
         "hi", "lo", "hi2", "lo2", "underline", "ub", "ob", "ubn", "ubd", "obn", "obd", "xra", "xla", *(x for n in NUMS[1:] for x in (n, DENS[n]))] + \
    [f"acc_{a}" for a in [*S.ACCENTS, *S.WIDE]] + [f"ar_{a}" for a in S.AROUND]
CELLS = [f"cell_{x}_{k}" for x, m in MAT.items() for k in range(m[0])]
ROLES += [f"mat_{x}" for x in TABLES] + CELLS
FIRST = ["sup1", "sub1", "hi1", "lo1", "ubn1", "obn1", *NUM1.values()]
for d in LV:
    for r in ROLES + FIRST:
        mark(f"o_{d}_{r}", f"c_{d}_{r}")
    mark(f"o_{d}_cell")
    for x in range(5):
        mark(f"CR_{d}_{x}", f"CE_{d}_{x}")
ALLTOK = {"M_" + n for n in tokens} | {"M_" + k for k in ARGS} | set(SPC)
VO = {f"vo_{d}_g" for d in LV}
VC = {f"vc_{d}" for d in LV}


def opens(r): return {f"vo_{d}_g": f"o_{d}_{r}" for d in LV}
def OPS(d): return {f"o_{d}_{r}" for r in ROLES}
def CLS(d): return {f"c_{d}_{r}" for r in ROLES + FIRST}


CELL0 = {"AMPv", "CRv"} | {f"o_{d}_mat_{x}" for d in LV for x in TABLES}
SEEN = ALLTOK | VO | VC | {f"vo_{d}_{k}" for d in LV for k in "lm"} | OK | CELL0
LIMM = {"M_" + n for n in LIMTOK}
e.ctx([([LIMM, "M_sup"], opens("hi"), []), ([LIMM, "M_sub"], opens("lo"), []),
       *[([f"MK_{x}"], {f"vo_{d}_m": f"o_{d}_mat_{x}" for d in LV}, []) for x in TABLES],
       ([CELL0], opens("cell"), []),
       (["M_sup", "M_ar_operatorname"], opens("sup"), []), (["M_sub", "M_ar_operatorname"], opens("sub"), []),
       *[(["M_" + k], opens(rr[0]), []) for k, rr in ARGS.items()],
       *[([f"vc_{d}"], {f"vo_{x}_g": f"o_{x}_ord" for x in LV if x != d}, []) for d in LV],
       ([(SEEN - VC)], {**opens("ord"), **{f"vo_{d}_l": f"o_{d}_lr" for d in LV}}, []),
       ([], {f"vo_{d}_l": f"o_{d}_lr" for d in LV}, [])], see=SEEN | {f"o_{d}_cell" for d in LV} | set().union(*(OPS(d) for d in LV)), tag="roles")


# columns are counted from the start of each row
e.ctx([([f"vc_{d+1}"], {"CRv": f"CR_{d}_0"}, []) for d in LV if d < DEPTH], see=VC | VO | ALLTOK | CELL0, tag="row ends")
for d in LV:
    if d < DEPTH:
        rs = []
        ends = {f"CR_{d}_{x}" for x in range(5)}
        e.ctx([([f"o_{d}_mat_{x}"], {f"CR_{d}_0": f"CR_{d}_{t_[1]}"}, []) for x, t_ in TABLES.items()], tag="kind of row")
        for x, (n, *_) in MAT.items():
            cells = [f"o_{d+1}_cell_{x}_{k}" for k in range(n)]
            rs.append(([{f"o_{d}_mat_{y}" for y in TABLES if TABLES[y][0] == x}], {f"o_{d+1}_cell": cells[0]}, []))
            rs.append(([cells, ends], {f"o_{d+1}_cell": cells[0]}, []))
            rs += [([cells[k]], {f"o_{d+1}_cell": cells[min(k + 1, n - 1)]}, []) for k in range(n)]
        e.ctx(rs, see=ends, tag="columns")


def match_close():
    for d in LV:
        e.ctx([([f"o_{d}_{r}"], {f"vc_{d}": f"c_{d}_{r}"}, []) for r in ROLES], see={f"vo_{d}_g"}, tag="match")


e.ctx([([], {f"o_{d}_ord": f"o_{d}_in{x}" for d in LV}, [f"M_{m_}"]) for x, m_ in (("D", "disp"), ("T", "styT"), ("S", "styS"), ("U", "styU"))],
      see=SEEN | set().union(*(OPS(d) for d in LV)), tag="styles of groups")
match_close()
mark("M_bare_o", "M_bare_c")
bare = {"M_" + n: ["M_bare_o", "M_" + n, "M_bare_c"] for n, c in tokens.items() if c}
# Read the depth of an implicit pair from the first argument,
# instead of keeping seven copies of the alphabet.
e.ctx([([{f"c_{d}_{n}" for d in LV for n in NUMS}], bare, [])],
      see=ALLTOK | VC | VO | {"M_bare_o"} | set().union(*(CLS(d) | OPS(d) for d in LV)), tag="bare second argument")
allc = set().union(*(CLS(d) for d in LV))
allo = set().union(*(OPS(d) for d in LV))
view = ALLTOK | VC | VO | allc | allo
e.ctx([*[([f"c_{d}_{n}"], {g: f"o_{d}_{r}"}, []) for d in LV for n, r in DENS.items() for g in (f"vo_{d}_g", "M_bare_o")],
       *[([f"o_{d}_{r}", set(bare)], {"M_bare_c": f"c_{d}_{r}"}, []) for d in LV for r in DENS.values()],
       *[([], {f"vo_{d}_g": f"o_{d}_ord"}, []) for d in LV],
       *[([f"c_{d}_sub", "M_sup"], {f"o_{d}_sup": f"o_{d}_sup2"}, []) for d in LV],
       *[([f"c_{d}_sup", "M_sub"], {f"o_{d}_sub": f"o_{d}_sub2"}, []) for d in LV],
       *[([f"c_{d}_lo", "M_sup"], {f"o_{d}_sup": f"o_{d}_hi2"}, []) for d in LV],
       *[([f"c_{d}_hi", "M_sub"], {f"o_{d}_sub": f"o_{d}_lo2"}, []) for d in LV],
       *[([f"c_{d}_ubn", "M_sub"], {f"o_{d}_sub": f"o_{d}_ubd"}, []) for d in LV],
       *[([f"c_{d}_obn", "M_sup"], {f"o_{d}_sup": f"o_{d}_obd"}, []) for d in LV]], see=view, tag="second args")
for d in LV:
    e.ctx([*[([f"o_{d}_{r}"], {f"vc_{d}": f"c_{d}_{r}"}, []) for r in ROLES],
           ([f"o_{d}_sup2"], {f"c_{d}_sup": f"c_{d}_sup2"}, []),
           ([f"o_{d}_sub2"], {f"c_{d}_sub": f"c_{d}_sub2"}, []),
           ([f"o_{d}_hi2"], {f"c_{d}_sup": f"c_{d}_hi2"}, []),
           ([f"o_{d}_lo2"], {f"c_{d}_sub": f"c_{d}_lo2"}, []),
           ([f"o_{d}_ubd"], {f"c_{d}_sub": f"c_{d}_ubd"}, []),
           ([f"o_{d}_obd"], {f"c_{d}_sup": f"c_{d}_obd"}, [])], tag="match second")
e.ctx([*[([], {f"c_{d}_{n}": f"c_{d}_{NUM1[n]}"}, [f"o_{d}_{DENS[n]}"]) for d in LV for n in NUMS],
       ([], {f"c_{d}_{x}": f"c_{d}_ord" for d in LV for x in NUMS}, []),
       *[([], {f"c_{d}_sup": f"c_{d}_sup1"}, ["M_sub", f"o_{d}_sub2"]) for d in LV],
       *[([], {f"c_{d}_sub": f"c_{d}_sub1"}, ["M_sup", f"o_{d}_sup2"]) for d in LV],
       *[([], {f"c_{d}_hi": f"c_{d}_hi1"}, ["M_sub", f"o_{d}_lo2"]) for d in LV],
       *[([], {f"c_{d}_lo": f"c_{d}_lo1"}, ["M_sup", f"o_{d}_hi2"]) for d in LV],
       *[([], {f"c_{d}_ubn": f"c_{d}_ubn1"}, ["M_sub", f"o_{d}_ubd"]) for d in LV],
       *[([], {f"c_{d}_obn": f"c_{d}_obn1"}, ["M_sup", f"o_{d}_obd"]) for d in LV]], see=view, tag="pairs")
for d in LV:  # \frac{a} with no denominator yet
    e.ctx([([], {f"o_{d}_{x}": f"o_{d}_ord" for x in NUMS}, [f"c_{d}_ord"])], see={f"c_{d}_{n}" for n in NUM1.values()}, tag="half fractions")
    e.ctx([([], {f"o_{d}_{x}n": f"o_{d}_{x}"}, [f"c_{d}_{x}n"]) for x in ("ub", "ob")], see={f"c_{d}_{x}n1" for x in ("ub", "ob")}, tag="braces without labels")
    e.simple({f"c_{d}_{x}n": f"c_{d}_{x}" for x in ("ub", "ob")}, "braces without labels")

# commands still waiting for an argument stay visible as typed
def spelled(cmd): return ["M_" + ALPH["rm"][c] for c in cmd]


ROLE_OF = {"M_" + k: (rr[0], rr[0][:2]) if k.endswith("brace") else rr[:1] for k, rr in ARGS.items()}
ROLE_OF["M_sup"], ROLE_OF["M_sub"] = ("sup", "sup2", "hi", "hi2", "obd"), ("sub", "sub2", "lo", "lo2", "ubd")
OVERC = {"frac": "o", "dfrac": "o", "tfrac": "o", "binom": "o", "overset": "o", "stackrel": "r", "underset": "o"}  # class of the whole
mark("M_go", *("M_over_" + c for c in "iorpb"))
for d in LV:
    toks = {c: {"M_" + n for n, x in tokens.items() if x == c} for c in "br"}
    e.ctx([([], {f"c_{d}_{n}1": [f"c_{d}_{n}1", mark(f"KB_{d}_{c}")]}, [f"o_{d}_{DENS[n]}", toks[c], f"c_{d}_{DENS[n]}"]) for n in ("osn", "usn") for c in "br"] +
          [([], {f"c_{d}_{n}1": [f"c_{d}_{n}1", mark(f"KB_{d}_o")] for n in ("osn", "usn")}, [])], see=view, tag="class of the base")
    e.ctx([([], {f"M_{k}": f"M_over_{c}" for k in ("overset", "underset")}, [{f"o_{d}_osn", f"o_{d}_usn"}, f"KB_{d}_{c}"]) for c in "br"], see={f"KB_{d}_o"} | {f"o_{x}_{n}" for x in LV for n in ("osn", "usn")}, tag="class of the base")
LITERAL = {"M_" + k: spelled(v) for k, v in SPELLING.items()}
e.ctx([*[([], {k: "M_over_" + OVERC[k[2:]] if k[2:] in OVERC else "M_go"}, [{f"o_{d}_{x}" for d in LV for x in rr}]) for k, rr in ROLE_OF.items()],
       ([], LITERAL, [])], see=view | {f"c_{d}_{x}" for d in LV for x in FIRST} | {"c0_" + l for l in DOL}, tag="missing arguments")

# styles, from the outside in
CSTY = {}


def own(r, s):
    if r[:4] in ("mat_", "cell"):
        x = r.split("_")[1]
        return MAT[TABLES[x][0] if r[0] == "m" else x][3]
    if r[:2] == "in":
        return "DTSU".index(r[2])
    if r in ("dnum", "dnum1", "dden"):
        return max(T, s)
    if r in ("tnum", "tnum1", "tden"):
        return max(SC, own("num", s))
    if r in ("osn", "osn1", "ssn", "ssn1", "usn", "usn1", "xra", "xla"):
        return own("sup", s)
    if r in ("num", "num1", "den", "bnum", "bnum1", "bden"):
        return [T, SC, SS, SS][s]
    if r in ("ar_boxed", "ub", "ob", "ubn", "ubn1", "obn", "obn1"):
        return D
    if r[:2] in ("su", "hi", "lo") or r in ("ubd", "obd"):
        return [SC, SC, SS, SS][s]
    return s


CROLES = ["ord", "inD", "inT", "inS", "inU", "lr", "num1", "den", "sup", "sub", "sup1", "sub1", "sup2", "sub2", "rad", "overline",
          "hi", "lo", "hi1", "lo1", "hi2", "lo2", "underline", "ub", "ob", "ubn1", "ubd", "obn1", "obd", "xra", "xla", *(x for n in NUMS[1:] for x in (NUM1[n], DENS[n]))] + \
    [f"acc_{a}" for a in [*S.ACCENTS, *S.WIDE]] + [f"ar_{a}" for a in S.AROUND] + [f"mat_{x}" for x in TABLES] + CELLS


def opened(d, r, s):
    # A cell has its own style. A matrix, style switch, frame or brace
    # only needs to know whether the outer atom is in a script.
    if r in CELLS:
        s = 0
    elif r.startswith(("mat_", "in")) or r in ("ar_boxed", "ub", "ob", "ubn", "obn"):
        s = int(s >= SC)
    return f"o_{d}_{r}_{s}"


def closed(d, r, s):
    # The next atom sees the parent's style on the closing brace.
    if r in CELLS:
        _, x, k = r.split("_")
        r = f"col_{MAT[x][1](int(k))}_{k}"
    elif r.startswith("in"):
        r = "in"
    return f"c_{d}_{r}_{s}"


for d in LV:
    for s in STY:
        mark(*(opened(d, r, s) for r in ROLES), *(closed(d, r, s) for r in CROLES))
for d in LV:
    rs = []
    for s in STY:
        parents = ({f"ok_{'DT'[s]}"} if s < 2 else set()) if d == 1 else \
            {opened(d-1, r, p) for r in ROLES for p in STY if own(r, p) == s}
        rs.append(([parents], {**{f"o_{d}_{r}": opened(d, r, s) for r in ROLES},
                               **{f"c_{d}_{r}": closed(d, r, s) for r in CROLES}}, []))
    e.ctx(rs, tag="styles")

# =============================================================================
# 4. Atoms: every token becomes  class marker, glyph, width digits, height, depth
# =============================================================================
LV0 = range(0, DEPTH + 1)
CLASSES = "opbrOcui"
SPACING = {  # left -> right; 0 none, 1 thin, 2 med, 3 thick; negative = not in scripts
    "o": dict(p=1, b=-2, r=-3, i=-1), "p": dict(o=1, p=1, r=-3, i=-1), "b": dict(o=-2, p=-2, O=-2, i=-2),
    "r": dict(o=-3, p=-3, O=-3, i=-3), "O": {}, "c": dict(p=1, b=-2, r=-3, i=-1),
    "u": dict(o=-1, p=-1, r=-1, O=-1, c=-1, u=-1, i=-1), "i": dict(o=-1, p=1, b=-2, r=-3, O=-1, u=-1, i=-1)}
SPW = [0, 17, 22, 28, 14]  # units; 4 = thin space in a script
SPX = [0, 1000 / 6, 2000 / 9, 2500 / 9, 136]  # the same, exactly
for d in LV0:
    mark(f"OP_{d}")
    for c in CLASSES:
        mark(f"C_{c}_{d}_0", f"C_{c}_{d}_1", *(f"CS_{c}_{d}_{x}" for x in range(5)))
    for v in range(NV):
        mark(f"HR_{d}_{v}", f"DR_{d}_{v}")
    if d:
        for j, v in itertools.product(J, HEX):
            mark(f"r_{d}_{j}_{v}")


def digits(d, w):
    return [f"r_{d}_{j}_{(w >> 4*j) & 15}" for j in J] if d and w else []


def item(d, w, h, dp): return digits(d, w) + [f"HR_{d}_{h}", f"DR_{d}_{dp}"]
def skewed(d, n, z):
    k = round(SKEW.get(n, 0) * SCALE[z + 1] / UNIT) if d and z < 3 else 0
    return [mark(f"SW_{d}_{k}")] if k else []
def ic(d, n): return [mark(f"IC_{d}_{n}")] if n > 1 else []
def zero(d): return [mark(f"r0_{d}_{j}") for j in J] + [mark(f"HR0_{d}"), mark(f"DR0_{d}")]  # what a box starts from
def tall(d): return {f"HR0_{d}"} | {f"HR_{d}_{v}" for v in range(NV)}
def deep(d): return {f"DR0_{d}"} | {f"DR_{d}_{v}" for v in range(NV)}
def cmark(c, d, s): return f"C_{c}_{d}_{int(s >= SC)}"


SKEW = {n: CM["skew"][u] for n, u in ((n, f"{CPOF['math'].get(outline[f'g0_{n}'][0][1], 0):04X}") for n in tokens if len(outline.get(f"g0_{n}", [])) == 1 and outline[f"g0_{n}"][0][0] == "math") if u in CM["skew"]}
kerns = {}
for f, a in (("rm", "rm"), ("math", None)):
    name = {CPOF[f][c]: n for n, c in ((n, cmaps["rm"].get(ord(c))) for c, n in ALPH["rm"].items()) if c in CPOF[f]} if a else \
        {ord(ch): MI_TOK[c] for c, ch in MI.items()} | {ord(ch): cmd_tok[c] for c, (ch, _) in S.SYMBOLS.items() if c in cmd_tok} | {ord(c): char_tok[t(c)] for c in "/.,<>"}
    for (x, y), k in KERN.get(f, {}).items():
        if x in name and y in name and abs(k) >= 20 and 0x20 not in (x, y):
            kerns.setdefault("M_" + name[x], {})["M_" + name[y]] = [mark(f"M_kern{round(k / UNIT)}"), "M_" + name[y]]
            SPC[f"M_kern{round(k / UNIT)}"] = round(k / UNIT)
# upright letters in a row lose the italic correction in between
for n in ["l" + x for x in ("ff", "fi", "fl", "ffi", "ffl")] + list(ALPH["rm"].values()):
    if extra := slant.get((n, 0), 0):
        for y in [*ALPH["rm"].values(), "sp_" + C(" "), "lff", "lfi", "lfl", "lffi", "lffl"]:
            have = kerns.get("M_" + n, {}).get("M_" + y)
            k = (SPC[have[0]] if have else 0) - extra
            if k:
                kerns.setdefault("M_" + n, {})["M_" + y] = [mark(f"M_kern{k}"), "M_" + y]
                SPC[f"M_kern{k}"] = k
tokens_seen = {g for g, k in e.kind.items() if k == 3 and g.startswith(("M_", "o_", "c_", "vo_", "vc_", "ok_", "c0_"))} - {"M_nul", "M_space"}
e.ctx([([x], m, []) for x, m in kerns.items()], see=tokens_seen, tag="kerns")

BOXY = set(BIGTOK.values())
# Display and text style differ only on large operators. Separate those
# inputs so both styles share the same nested substitution for the rest
# (including the upright letters of chemical formulas), in the same pass.
display = {"M_" + n for n in tokens if (n, 3) in metrics or n in LIMTOK}
rs = []
for d, s in itertools.product(LV0, STY):
    see = set()
    if d == 0:
        if s > T:
            continue
        see = {f"ok_{'DT'[s]}"} | {closed(1, r, s) for r in CROLES}
    else:
        see = {opened(d, r, p) for r in ROLES for p in STY if own(r, p) == s}
        if d < DEPTH:
            see |= {closed(d+1, r, s) for r in CROLES}
    m = {}
    for n, cls in tokens.items():
        z = 3 if s == D and (n, 3) in metrics else SIZE[s]
        w = metrics[n, z][0]
        pads = [f"{f}_{j}" for f in ("LPa", "LPb") for j in J] if s == D and n in LIMTOK else []
        for g in pads:
            mark(g)
        m["M_" + n] = ([cmark(cls, d, s)] if cls else []) + pads + [mark(f"Mi_{d}_{MIDDLE[n]}") if n in MIDDLE else glyph_of.get((n, z), f"g{z}_{n}")] + (item(d, dwidth[MIDDLE[n], 3], 0, 0) if n in MIDDLE else item(d, *metrics[n, z])) + ic(d, slant.get((n, z), 0)) + skewed(d, n, z) + ([mark(f"BX_{d}")] if cls == "p" or n in BOXY else []) + \
            ([mark(f"OW_{w // 2}")] if pads else []) + ([cmark("O", d, s)] if n in MIDDLE else [])
    for c in "23456789nmkpdqrs":
        n = f"ix{ord(c):02X}"
        k5, k10 = round(27.78 * SCALE[s]), round(55.56 * SCALE[s])
        m["M_" + n] = [cmark("o", d, s), kern(k5), mark(f"IXa_{d}"), mark(f"IXb_{d}"), f"g0_{n}", mark(f"IXc_{d}"), mark(f"IXd_{d}"), kern(-k10)] + digits(d, k5 + metrics[n, 0][0] - k10)
    for g, w in SPC.items():
        n = round(w * (1 if abs(w) >= 100 or g == "M_sp_" + C(" ") else [1, 1, 0.82, 0.75][s]))
        m[g] = [kern(n)] + digits(d, n) + ["M_nul"]
    for c in "iorpb":
        m["M_over_" + c] = cmark(c, d, s)
    rs.append(([see], {g: m.pop(g) for g in sorted(display)}, []))
    rs.append(([see], m, []))
e.ctx(rs, see={x for x in e.kind if x[:2] in ("o_", "c_") and x[-1] in "0123" and x.count("_") >= 3}, tag="atoms")

m = {f"ok_{x}": ["OP_0"] for x in "DT"}
zero(0)
BDL = [5, 3, 2, 1]  # \\binom's parentheses: index into DTOT, by style
NDS = 12  # null delimiter space around fractions


def affix(text, p, s):
    """Fixed material around an argument, as items of level p."""
    out, last = [], " "
    for c in text:
        if c in " \x06\x08":  # a word space, 6mu, and 8mu that a display makes 18mu
            n = round(22 * SCALE[s]) if c == " " else 33 if c == "\x06" else 100 if s == D else 44
            out += [kern(n)] + digits(p, n)
        else:
            n = char_tok.get(t(c)) if ord(c) < 0x7F and not c.isalpha() else ALPH["rm"].get(c)
            n = n or next(v for v in cmd_tok.values() if v.startswith(f"x{ord(c):04X}"))
            k = round(KERN["rm"].get((ord(last), ord(c)), 0) * SCALE[s] / UNIT)
            out += ([kern(k)] + digits(p, k) if k else []) + [f"g{SIZE[s]}_{n}"] + item(p, *metrics[n, SIZE[s]])
        last = c
    return out


PH = lambda f: [mark(f"{f}_{j}") for j in J]
for d, s in itertools.product(LV, STY):
    p = d - 1
    z = [f"OP_{d}"] + zero(d)
    nds = NDS
    m[f"o_{d}_num_{s}"] = [kern(nds)] + digits(p, nds) + [mark(f"Prn_{s}")] + PH("S") + z
    m[f"o_{d}_den_{s}"] = m[f"o_{d}_bden_{s}"] = z
    lp, rp = (f"dl_{KINDS[c]}_{BDL[s]}" for c in "()")
    m[f"o_{d}_bnum_{s}"] = [lp] + digits(p, dwidth[KINDS["("], BDL[s]]) + [mark(f"Prn_{s + 4}")] + PH("S") + z
    for r, like in (("dnum", D), ("tnum", max(T, s))):
        m[f"o_{d}_{r}_{s}"] = [kern(nds)] + digits(p, nds) + [f"Prn_{like}"] + PH("S") + z
        m[f"o_{d}_{DENS[r]}_{s}"] = z
        mark(f"Prn_{like}")
    for r in ("osn", "ssn", "usn"):
        m[f"o_{d}_{r}_{s}"] = [mark("Pbd" if r == "usn" else "Pab"), mark("Pbd2" if r == "usn" else "Pab2")] + PH("S") + z
        m[f"o_{d}_{DENS[r]}_{s}"] = z
    for r in ("xra", "xla"):
        m[f"o_{d}_{r}_{s}"] = [cmark("r", p, s), kern(25)] + digits(p, 25) + [mark("Px")] + z
    m[f"o_{d}_underline_{s}"] = [cmark("o", p, s)] + z
    for r in ("ub", "ob"):
        m[opened(d, r, s)] = [cmark("p", p, s)] + PH("BS") + z
        m[opened(d, r + "n", s)] = [cmark("p", p, s)] + PH("S") + PH("BS") + z
        m[f"o_{d}_{r}d_{s}"] = z
    for a, (cls, pre, _) in S.AROUND.items():
        m[opened(d, "ar_" + a, s)] = [cmark(cls, p, s)] + affix(pre, p, s) + z
    m[opened(d, "ar_boxed", s)] = [cmark("o", p, s), kern(FBOX)] + z + digits(d, 2 * FBOX)
    for x, (_, _, before, _) in TABLES.items():
        m[opened(d, "mat_" + x, s)] = [cmark("o", p, s)] + ([kern(before)] + digits(p, before) if before else []) + [mark("PY0")] + z
    for x, (n, al, gap, cs) in MAT.items():
        for k in range(n):
            g = round(gap(k) * SCALE[cs]) if k else 0
            m[opened(d, f"cell_{x}_{k}", s)] = ([mark(f"PC_{d}")] if al(k) != "l" else []) + z + ([kern(g)] + digits(d, g) if g else []) + \
                ([cmark("o", d, cs)] if x in "ae" and k else [])
    for r in ("ord", "inD", "inT", "inS", "inU"):
        m[opened(d, r, s)] = [cmark("o", p, s)] + z
    m[f"o_{d}_lr_{s}"] = [cmark("i", p, s)] + z
    m[f"o_{d}_rad_{s}"] = [cmark("o", p, s), mark(f"Pr_{p}")] + z
    m[f"o_{d}_overline_{s}"] = [cmark("o", p, s)] + z
    for a in [*S.ACCENTS, *S.WIDE]:
        m[f"o_{d}_acc_{a}_{s}"] = [cmark("o", p, s)] + z
    for r in ("sup", "sup2") + (("hi", "hi2") if s else ()):
        two = "2" if r[-1] == "2" else ""
        m[f"o_{d}_{r}_{s}"] = [mark(f"Pu_{p}_{s}"), mark(f"Pux{two}_{s}")] + z + ([mark(f"Pkp_{p}")] if two else [])
    for r in ("sub", "sub2") + (("lo", "lo2") if s else ()):
        two = "2" if r[-1] == "2" else ""
        m[f"o_{d}_{r}_{s}"] = ([] if two else [mark(f"Pi_{p}")]) + [mark(f"Pl{two}_{p}_{s}"), mark(f"Plx{two}_{s}")] + z + ([mark(f"Pkm_{p}")] if two else [])
    if s == D:  # limits, centred on the operator
        for r in ("hi", "hi2"):
            m[f"o_{d}_{r}_{s}"] = [mark("Kb")] + PH("G") + [mark(f"Lu_{p}"), mark("Lux")] + z
        for r in ("lo", "lo2"):
            m[f"o_{d}_{r}_{s}"] = [mark("Kb")] + PH("G") + [mark(f"Ll_{p}"), mark("Llx")] + z
CRAMP = {"ubd", "sub", "sub2", "lo", "lo2", "den", "bden", "dden", "tden", "rad", "overline", "usn", *(f"acc_{a}" for a in [*S.ACCENTS, *S.WIDE])}
for d in LV:
    mark(*(f"CF_{x}_{b}" for x in (d - 1, d) for b in (0, 1)))
    # restating the parent's mark lets the next group at this level see it too
    op = {(b, up): {opened(d, r, s): [opened(d, r, s), f"CF_{d}_{0 if r in CELLS else 1 if r in CRAMP else b}", f"CF_{d-1}_{up}"] for r in ROLES for s in STY} for b, up in ((0, 0), (1, 1))}
    e.ctx([([f"CF_{d-1}_1"], op[1, 1], []), ([], op[0, 0], [])], see={f"CF_{d-1}_0"}, tag="cramped styles")
for f in ("Pux", "Pux2", "Plx", "Plx2"):
    mark(*(f"{f}_{s}" for s in range(8)))
for d in LV0:
    mark(*(f"{x}_{d}_{s}" for x in ("Pu", "Pl", "Pl2") for s in range(8)))
e.simple(m, "open boxes")

for d in LV0:
    seeC = {f"C_{c}_{d}_{b}" for c in CLASSES for b in "01"}
    stop = {f"OP_{d}"}
    ends = {closed(d, r, s) for r in CROLES for s in STY} if d else C0
    tob = {f"C_b_{d}_{b}": f"C_o_{d}_{b}" for b in "01"}
    e.ctx([([stop | {f"C_{c}_{d}_{b}" for c in "bprOu" for b in "01"}], tob, []),
           ([], tob, [ends | {f"C_{c}_{d}_{b}" for c in "rcu" for b in "01"}])], see=seeC | stop | ends, tag="unary minus")
    rs = []
    for c in CLASSES:
        m = {}
        for c2, b in itertools.product(CLASSES, (0, 1)):
            sp = SPACING[c].get(c2, 0)
            sp = (4 if sp == 1 else 0) if b else abs(sp)
            m[f"C_{c2}_{d}_{b}"] = f"CS_{c2}_{d}_{sp}"
        rs.append(([{f"CS_{c}_{d}_{x}" for x in range(5)}], m, []))
    rs.append(([], {f"C_{c}_{d}_{b}": f"CS_{c}_{d}_0" for c in CLASSES for b in "01"}, []))
    e.ctx(rs, see=stop, tag="atom spacing")
for x, w in enumerate(SPX):
    draw(f"k_s{x}", [], w)
e.simple({f"CS_{c}_{d}_{x}": [f"k_s{x}"] + digits(d, SPW[x]) if x else "nul"
          for c in CLASSES for d in LV0 for x in range(5)}, "spaces")

# =============================================================================
# 5. Boxes, innermost first
# =============================================================================
REG = ["N", "M", "R", "A", "E", "Q", "H", "U", "O", "RB", "W", "B", "F", "Z", "Y", "S", "Sb", "T", "Tb", "I",
       "G", "P", "X", "OE", "D", "D2", "DD", "RPa", "RPb", "LPa", "LPb",
       "CW", "V", "Vs", "Vm", "PO", "q", "RR", "KW",
       "BL", "BN", "BS", "BSb", "BU", "BM", "BZ", "BZa", "BZb"]
for f in REG:
    PH(f)
    for j, v in itertools.product(J, HEX):
        mark(f"{f}_{j}_{v}")
KMAX = max(m[0] for m in MAT.values())
for k, j in itertools.product(range(KMAX), J):  # column k: a cell's width, the widest so far, the final width
    mark(f"n{k}_{j}", f"w{k}_{j}")
    for v in HEX:
        mark(f"n{k}_{j}_{v}", f"w{k}_{j}_{v}", *(f"x{k}_{j}_{v}_{c}" for c in "ONE"))
TOT = 720
VM, NM = 30, 136  # step and number of steps for the rows of a matrix
STRUT = [(840, 360), (840, 360), (0, 0), (1008, 432), (0, 0)]  # every row is at least this high and deep


def pitch(x, u, v):
    """Steps from one baseline to the next, for a row u deep and the next v high."""
    t_ = (u + v) * VM
    if x in (1, 2, 4):  # TeX's \\baselineskip, \\lineskiplimit and \\lineskip
        skip, limit, more = {1: (1500, 300, 400), 2: (600, 150, 150), 4: (571, 84, 84)}[x]
        t_ = skip if skip - t_ >= limit else t_ + more
    return round(t_ / VM)


# Row heights and depths come only from the box steps and the struts.
ROW_STEPS = sorted({round(h / VM) for h in HV} | {round(h / VM) for st in STRUT for h in st})
SKIPS = 2 * NM + 14
mark("VS", "TV", "PY", *(f"{f}_{x}" for f in ("RWHr", "RWDr") for x in range(5)))
for x in range(5):
    mark(f"SK_{x}")
    for v in ROW_STEPS:
        mark(f"SK1_{x}_{v}")
for v in ROW_STEPS:
    mark(f"RWH_{v}", f"RWD_{v}", f"SKF_{v}")
for v in range(TOT):
    mark(f"YT_{v}", f"PY1_{v}", f"PY2_{v}", f"PYv_{v}")
for v in range(SKIPS):
    mark(f"SKv_{v}", f"YC_{v}")
mark("YC")
for f in ("U", "Z", "Y", "D", "D2", "DD", "V", "BU", "BZ"):
    for j, v, b in itertools.product(J, HEX, (0, 1)):
        mark(f"{f}b_{j}_{v}_{b}")
    for j, v in itertools.product(J, HEX):
        mark(f"{f}h_{j}_{v}")
for f in ("BH", "BD", "NH", "ND", "MH", "MD", "RH", "RD", "AH", "AD", "XH", "OH", "OD", "GNH", "GND", "GMH", "GMD", "GD"):
    mark(f)
    for v in range(NV):
        mark(f"{f}_{v}")
RSU = 20
NRS = 2 * HV[-1] // RSU + 1
for v in range(NRS):
    mark(f"RS_{v}")
for s in STY:
    for f in ("LZ", "Rz", "Rv", "Rw", "Vn", "Vd", "Vdx"):
        mark(f"{f}_{s}", f"{f}_{s + 4}")
    mark(f"QH_{s}", f"QD_{s}")
for f in ("FH", "FD"):
    for s in range(8):
        mark(f"{f}_{s}")
mark("QDn")
for f in ("QH", "QD"):
    for v in range(NV):
        mark(f"{f}t_0_{v}", f"{f}u_0_{v}", f"{f}f_{v}")
for i in range(len(DTOT)):
    mark(f"LZv_{i}")
for i in range(len(RTOT)):
    mark(f"Rzv_{i}")
KROOM = 18  # half of the room left in a root sign, in steps of 20 units
mark(*(f"RE_{k}" for k in range(KROOM)), "ODr", *(f"{f}_{v}" for f in ("OHk", "ODr") for v in range(NV)))
for f in ("P",):
    for j, v in itertools.product(J, HEX):
        mark(f"{f}h_{j}_{v}")
for f in ("LH", "LD"):
    mark(f)
    for v in range(NV):
        mark(f"{f}u_{v}")
mark(*(f"{f}_{j}" for f in ("NW", "FW") for j in J), *("Vl1u Vl1o Vl2u Vl2o Vk1u Vk1o Vk2u Vk2o Vbu Vbo Vcu Vco OHw ODw OHW ODW".split()), "FBvu", "FBvd", "FBt", "FBb", "FBb2", "FBt2", "OHf", "ODf")
for f in ("WH", "WD", "OHW", "ODW", "OHW1", "ODW1"):
    mark(f, *(f"{f}_{v}" for v in range(NV)))
mark("Vu", "Vx", "Kf", "ONE", "TWO")

# TeX's parameters (cmsy10 / cmex10), font units, by style
SUPU = [413, 363, 302, 202, 289, 289, 200, 147]  # the last four are cramped
SUBU = [150, 150, 100, 100]
SUB2 = [247, 247, 200, 200]
NUMU = [677, 394, 269, 194, 677, 444, 330, 252]
DENU = [686, 345, 241, 266] * 2
FCLR = [120, 40, 28, 20] * 2
RCLR = [148, 50, 35, 25]
KSS = 5


def rnum(dp, s): return max(NUMU[s], AXIS * SCALE[s % 4] + THIN[s % 4] / 2 + FCLR[s] + HV[dp])
def rden(h, s): return max(DENU[s], HV[h] + FCLR[s] + THIN[s % 4] / 2 - AXIS * SCALE[s % 4])
SUPD = 247  # a box's scripts hang this far below its top,
SUBD = 50  # and this far below its bottom




def lup(h): return HV[h] + 200
def llow(dp): return HV[dp] + 600
def above(dp): return max(200, 111 + HV[dp])  # from a box's top to the baseline of what stands on it
def below(h): return max(600, 167 + HV[h])


def val(f, j, v): return f"{f}_{j}_{v}"
def anyv(f, j): return {val(f, j, v) for v in HEX}
def A(j, v): return {f"a_{j}_{v}_0", f"a_{j}_{v}_1"}
def Aany(j): return set().union(*(A(j, v) for v in HEX))
def total(j, v=None): return ({f"r0_{j}"} if not v else set()) | (Aany(j) if v is None else A(j, v))


def fill(fams):
    """Copy the finished running sum of this level into registers next to it."""
    done = [set().union(*(anyv(f, j) for f in fams)) for j in J]
    rs = [([total(j, x)] + [total(i) for i in range(j + 1, 3)] + done[:j],
           {f"{f}_{j}": val(f, j, x) for f in fams}, []) for j in J for x in HEX]
    e.ctx(rs, tag=f"fill {fams}")


def copy_back(pairs, tag="copy"):
    """dst <- nearest src before it. pairs: [(src, dst)], srcs share one role."""
    srcs = {s for s, _ in pairs}
    e.ctx([([{val(s, j, x) for s in srcs}] + [set().union(*(anyv(s, i) for s in srcs)) for i in range(j + 1, 3)],
            {f"{dst}_{j}": val(dst, j, x) for _, dst in pairs}, []) for j in J for x in HEX], tag=tag)


def copy_ahead(src, dst):
    e.ctx([([], {f"{dst}_{j}": val(dst, j, x)},
            [f"{dst}_{i}" for i in range(j + 1, 3)] + [anyv(src, i) for i in range(j)] + [val(src, j, x)])
           for j in J for x in HEX], tag=f"{dst}<-{src}")


def subtract(x, y):
    """x (raw values) -= y, y's digits sit just before x's. Leaves xb digits with borrow."""
    rs = []
    for j in J:
        for a, b in itertools.product(HEX, (0, 1) if j else (0,)):
            back = [val(y, j, a)] + [anyv(y, i) for i in range(j + 1, 3)]
            for i in range(j):
                back.append({f"{x}b_{i}_{v}_{b if i == j-1 else q}" for v in HEX for q in (0, 1)})
            s = a + b
            rs.append((back, {val(x, j, v): f"{x}b_{j}_{(v-s) % 16}_{int(v < s)}" for v in HEX}, []))
    e.ctx(rs, tag=f"{x}-={y}")


def flag(x, b): return {f"{x}b_2_{v}_{b}" for v in HEX}


def clip(xs, half):
    """xh <- max(0, xb), optionally halved."""
    rs = []
    for x in xs:
        b01 = {f"{x}b_1_{v}_{b}" for v in HEX for b in (0, 1)}
        rs += [([], {f"{x}b_0_{v}_{b}": f"{x}h_0_0" for v in HEX for b in (0, 1)}, [b01, flag(x, 1)]),
               ([], {g: f"{x}h_1_0" for g in b01}, [flag(x, 1)]),
               ([], {g: f"{x}h_2_0" for g in flag(x, 1)}, [])]
        for j in J:
            here = {f"{x}b_{j}_{v}_{b}": v for v in HEX for b in (0, 1)}
            if half and j < 2:
                odd = {f"{x}b_{j+1}_{v}_{b}" for v in range(1, 16, 2) for b in (0, 1)}
                rs.append(([], {g: f"{x}h_{j}_{(v >> 1) + 8}" for g, v in here.items()}, [odd]))
            rs.append(([], {g: f"{x}h_{j}_{v >> 1 if half else v}" for g, v in here.items()}, []))
    e.ctx(rs, tag=f"clip {xs}")


def halve(pairs):
    rs = []
    for (x, y), j in itertools.product(pairs, J):
        if j < 2:
            rs.append(([], {val(x, j, v): val(y, j, (v >> 1) + 8) for v in HEX}, [{val(x, j + 1, v) for v in range(1, 16, 2)}]))
        rs.append(([], {val(x, j, v): val(y, j, v >> 1) for v in HEX}, []))
    e.ctx(rs, tag="halve")


def look_back(src, maps, see=(), tag="look"):
    """maps(v) -> mapping to apply when the nearest src glyph before has value v."""
    e.ctx([([f"{src}_{v}"], maps(v), []) for v in range(NV)], see=see, tag=tag)


def look_ahead(src, maps, see=()):
    e.ctx([([], maps(v), [f"{src}_{v}"]) for v in range(NV)], see=see, tag=f"ahead {src}")




# marks that remember a script's shift until its closing brace
_remember = {}


def remember(p, y):
    n = f"{p}_{int(round(y))}"
    _remember[n] = int(round(y))
    return mark(n)


PUV = {(h, s): remember("PuV", max(SUPU[s], HV[h] - SUPD)) for h in range(NV) for s in range(8)}
PLV = {(h, s): remember("PlV", max(SUBU[s], HV[h] + SUBD if h else 0)) for h in range(NV) for s in STY}
LUV = {h: remember("PuV", lup(h)) for h in range(NV)}
LLV = {h: remember("PlV", llow(h)) for h in range(NV)}
PLV2 = {(h, s): remember("PlV", max(SUB2[s], HV[h] + SUBD if h else 0)) for h in range(NV) for s in STY}


def coarse(y):
    """Large shifts in larger steps, to keep down the number of different ones."""
    k = 5 if abs(y) < 300 else 20 if abs(y) < 1000 else 60
    return k * round(y / k)


def PX(y): return remember("PxV", coarse(y))


LXV = {(k, h): PX(max(0, HV[h] - (89 if k > 0 else 433))) for h in range(NV) for k in (1, -1)}


XH4 = [108, 108, 75, 54]  # a quarter of the x-height; the others are four fifths
XH5 = [344, 344, 241, 172]


def upshift(dp, s): return max(0, HV[dp] + XH4[s % 4] - SUPU[s])


def pair(dsup, hsub, s):
    """TeX's rule for keeping a superscript and a subscript apart: how far each
    moves from its usual place (both counted away from the letter)."""
    u = max(SUPU[s], HV[dsup] + XH4[s % 4])
    clear = 4 * THIN[s % 4] - (u - HV[dsup]) + (HV[hsub] - SUB2[s % 4])
    if clear <= 0:
        return u - SUPU[s], 0
    raise_ = max(0, XH5[s % 4] - (u - HV[dsup]))
    return u + raise_ - SUPU[s], clear - raise_


def groups(pairs):
    out = {}
    for x, y in pairs:
        out.setdefault(y, []).append(x)
    return out.items()


def distances(values):
    """Group equal rows and columns. Rows with zero shifts need finer
    divisions, so keep them apart from the rest."""
    rows = groups((i, tuple(row)) for i, row in enumerate(values))
    for zero in (True, False):
        part = [(row, xs) for row, xs in rows if (0 in row) == zero]
        cols = groups((i, tuple(row[i] for row, _ in part)) for i in range(NV))
        for (row, xs), (_, ys) in itertools.product(part, cols):
            if y := row[ys[0]]:
                yield xs, ys, y


def shared(make):
    """Build these lookups once, then use them again at each level."""
    steps = []

    def run():
        if steps:
            for i in steps:
                e.again(i)
        else:
            start = len(e.main)
            make()
            steps.extend(range(start, len(e.main)))

    return run


@shared
def place_scripts():
    ups, downs = {n for n in _remember if n.startswith("PuV")}, {n for n in _remember if n.startswith("PlV")}
    base = lambda p, y: f"{p}_{int(round(y))}"
    rs1, rs2, rs3, rs4 = [], [], [], []
    ad, ah = (lambda vs: frozenset(f"BD_{v}" for v in vs)), (lambda vs: frozenset(f"BH_{v}" for v in vs))
    for s in range(8):
        U, L1, L2 = base("PuV", SUPU[s]), base("PlV", SUBU[s % 4]), base("PlV", SUB2[s % 4])
        for y, ds in groups((a, coarse(upshift(a, s))) for a in range(NV)):
            rs1.append(([U], {f"Pux_{s}": PX(y)}, ["ONE", ad(ds)]))
        for y, hs in groups((h, coarse(max(0, HV[h] - XH5[s % 4] - SUBU[s % 4]))) for h in range(NV)):
            rs2.append(([L1], {f"Plx_{s}": PX(y)}, ["ONE", ah(hs)]))
        shifts = [[pair(a, h, s) for h in range(NV)] for a in range(NV)]
        for ds, hs, y in distances([[coarse(u) for u, _ in row] for row in shifts]):
            rs1.append(([U], {f"Pux_{s}": PX(y)}, ["TWO", ad(ds), ah(hs)]))
            rs4.append(([ah(hs), U], {f"Pux2_{s}": PX(y)}, [ad(ds)]))
        for hs, ds, y in distances([[coarse(v) for _, v in col] for col in zip(*shifts)]):
            rs2.append(([L2], {f"Plx_{s}": PX(y)}, ["TWO", ah(hs), ad(ds)]))
            rs3.append(([ad(ds), L2], {f"Plx2_{s}": PX(y)}, [ah(hs)]))
    # scripts of the levels further out are still waiting, and must not match yet
    waiting = {g for g in e.kind if g.startswith(("Pu_", "Pl_", "Pl2_"))}
    for rs, see, f in ((rs1, ups, "Pux"), (rs2, downs, "Plx"), (rs3, downs, "Plx2"), (rs4, ups, "Pux2")):
        e.ctx(rs + [([see], {f"{f}_{s}": PX(0) for s in range(8)}, [])], see=see | waiting | ad(range(NV)) | ah(range(NV)) | {"ONE", "TWO"}, tag="script distance")


@shared
def fraction_sizes():
    for f, first, second, out, shift, axis in (("FH", "NH", "ND", "OH", rnum, AXIS), ("FD", "MD", "MH", "OD", rden, -AXIS)):
        names, rows, same = {}, {}, {}
        for s in range(8):
            floor = DTOT[BDL[s - 4]] / 2 + axis if s > 3 else 0
            for h in range(NV):
                row = tuple(idx(max(shift(v, s) + HV[h], floor)) for v in range(NV))
                # Stacks also read styles 0 and 1, each by its own name.
                g = f"{f}t_{s}_{h}"
                if s >= 2:
                    g = same.setdefault(row, g)
                names[s, h] = mark(g)
                rows[g] = row
        look_back(first, lambda h: {f"{f}_{s}": names[s, h] for s in range(8)})
        look_back(second, lambda v: {g: f"{out}_{row[v]}" for g, row in rows.items()})


@shared
def row_totals():
    e.ctx([([f"SKv_{v}"], {"YC": f"YC_{v}"}, []) for v in range(SKIPS)] + [([], {"YC": "YT_0"}, [])], see={f"SKF_{v}" for v in ROW_STEPS}, tag="rows so far")
    e.ctx([([f"YT_{a}"], {f"YC_{v}": f"YT_{min(TOT - 1, a + v)}" for v in range(SKIPS)}, []) for a in range(TOT)], tag="rows so far")
    e.ctx([([], {"VS": move(-v * VM)}, [f"SKv_{v}"]) for v in range(SKIPS)], see={f"SKF_{v}" for v in ROW_STEPS}, tag="next row")
    e.ctx([([f"YT_{a}"], {"TV": move(a * VM), "PY": f"PY1_{a}"}, []) for a in range(TOT)], tag="total height")
    e.ctx([([f"RWD_{u}"], {f"PY1_{a}": f"PY2_{min(TOT - 1, a + u)}" for a in range(TOT)}, []) for u in ROW_STEPS], tag="total height")
    # PYv is offset by NM, so that it is never negative. Each level then names the size its own way.
    e.ctx([([f"SKF_{h}"], {f"PY2_{a}": [f"PYv_{max(0, min(TOT - 1, a - h + NM))}", mark(f"PYh_{idx((a + h) * VM / 2 + AXIS)}"), mark(f"PYd_{idx((a + h) * VM / 2 - AXIS)}"), mark("PYb")] for a in range(TOT)}, []) for h in ROW_STEPS], tag="centring")


def matrix(d):
    """Rows of the matrices at level d, then columns of those one level up."""
    p = d - 1
    # rows: each is lowered by the usual line spacing, or more if it would touch
    e.ctx([([f"RWH_{v}"], {f"SK_{x}": f"SK1_{x}_{v}" for x in range(5)}, []) for v in ROW_STEPS], tag="row height")
    e.ctx([([f"RWD_{u}"], {f"SK1_{x}_{v}": f"SKv_{pitch(x, u, v)}" for x in range(5) for v in ROW_STEPS}, []) for u in ROW_STEPS] +
          [([], {f"SK1_{x}_{v}": f"SKF_{v}" for x in range(5) for v in ROW_STEPS}, [])], see={"OP"}, tag="row skip")
    row_totals()
    size = {f"{x}_{v}": f"{y}_{p}_{v}" for x, y in (("PYh", "HR"), ("PYd", "DR")) for v in range(NV) if f"{x}_{v}" in e.kind}
    e.simple({**size, "PYb": mark(f"BX_{p}")}, "centring")
    e.ctx([([], {"PY0": move(AXIS + (v - NM) * VM // 2)}, [f"PYv_{v}"]) for v in range(TOT)], tag="raise matrix")
    e.simple({f"PYv_{v}": move(-(AXIS + (v - NM) * VM // 2)) for v in range(TOT)}, "lower matrix")
    # columns: compare widths digit by digit from the top, row after row
    e.ctx([([val("CW", j, v)] + [anyv("CW", i) for i in range(j + 1, 3)], {f"n{k}_{j}": f"n{k}_{j}_{v}" for k in range(KMAX)}, []) for j in J for v in HEX], tag="cell width")
    if p < 1:
        return
    finals = {}
    for x, (cells, kind, *_) in TABLES.items():
        n = MAT[cells][0]
        for s in STY:
            seq = [f"CE_{p}_{kind}"]
            for k in range(n):
                seq += [mark(f"F{k}_{j}") for j in reversed(J)] + PH("q")
            finals[f"c_{p}_mat_{x}_{s}"] = seq + [f"c_{p}_mat_{x}_{s}"]
    e.simple(finals, "column totals")
    for k in range(KMAX):
        def X(j, v=None, c="ONE"): return {f"x{k}_{j}_{u}_{y}" for u in (HEX if v is None else [v]) for y in c}
        rs = []
        for a in HEX:
            rs.append(([X(2, a), X(1), X(0)], {f"n{k}_2_{v}": f"x{k}_2_{max(a, v)}_{'O' if a > v else 'N' if v > a else 'E'}" for v in HEX}, []))
        for j, prev in ((1, lambda c: [X(0), X(2, None, c)]), (0, lambda c: [X(2), X(1, None, c)])):
            for a in HEX:
                rs.append(([X(j, a), *prev("O")], {f"n{k}_{j}_{v}": f"x{k}_{j}_{a}_O" for v in HEX}, []))
                rs.append(([X(j, a), *prev("E")], {f"n{k}_{j}_{v}": f"x{k}_{j}_{max(a, v)}_{'O' if a > v else 'N' if v > a else 'E'}" for v in HEX}, []))
        rs.append(([], {f"n{k}_{j}_{v}": f"x{k}_{j}_{v}_N" for j in J for v in HEX}, []))
        e.ctx(rs, see={f"OP_{p}"}, tag=f"widest in column {k}")
        e.ctx([([X(2, v), X(1), X(0)], {f"F{k}_2": f"w{k}_2_{v}"}, []) for v in HEX] + [([X(1, v), X(0)], {f"F{k}_1": f"w{k}_1_{v}"}, []) for v in HEX] +
              [([X(0, v)], {f"F{k}_0": f"w{k}_0_{v}"}, []) for v in HEX], see={f"OP_{p}"}, tag=f"width of column {k}")
        W = [{f"w{k}_{j}_{v}" for v in HEX} for j in J]
        after = {0: [W[2], W[1]], 1: [W[0], W[2]], 2: [W[1], W[0]]}
        e.reverse([({f"w{k}_{j}": f"w{k}_{j}_{v}"}, after[j] + [f"w{k}_{j}_{v}"]) for j in J for v in HEX], tag=f"tell column {k}")
        # DirectWrite doesn't run reverse lookups. This does the same, and finds nothing left in HarfBuzz.
        # It skips up to 8 cells of the column. More would be larger: a rule for each digit and value.
        tell = []
        for j in J:
            for m in range(9):
                # the digits after j may have their value by now, in this cell and in those skipped
                wide = lambda i: {f"w{k}_{i}", *W[i]} if (j == 2 and i < 2) or (j == 1 and i == 0) else {f"w{k}_{i}"}
                rest = [wide(i) for i in range(j - 1, -1, -1)]
                skip = [wide(i) for _ in range(m) for i in reversed(J)]
                back = [{f"w{k}_1", *W[1]}] if j == 0 else []
                for v in HEX:
                    upto = [W[i] for i in range(2, j, -1)] + [{f"w{k}_{j}_{v}"}]
                    tell.append((back, {f"w{k}_{j}": f"w{k}_{j}_{v}"}, rest + skip + upto))
        e.ctx(tell, tag=f"tell column {k}")
    wany = [{f"w{k}_{j}_{v}" for k in range(KMAX) for v in HEX} for j in J]
    raw = {f"F{k}_{j}" for k in range(KMAX) for j in J}
    e.ctx([([{f"w{k}_{j}_{v}" for k in range(KMAX)}] + [wany[i] for i in reversed(range(j))], {f"{f}_{j}": val(f, j, v) for f in ("V", "q")}, [])
           for j in J for v in HEX], see=raw, tag="column width")
    subtract("V", "CW")
    clip(["V"], half=False)
    copy_back([("Vh", "Vs"), ("Vh", "Vm")])
    halve([("Vm", "Vs")])
    copy_ahead("Vs", "PO")


def registers(d):
    """Short names for the registers of one level, from measure to boxes done."""
    return {f"{x}_{d}": x for x in ("OP", "HR0", "DR0")} | \
        {f"{x}_{d}_{v}": f"{x}_{v}" for x in ("HR", "DR") for v in range(NV)} | \
        {f"{x}_{d}_{v}": f"{x}_{v}" for x in ("CR", "CE") for v in range(5)} | \
        {f"r0_{d}_{j}": f"r0_{j}" for j in J} | {f"r_{d}_{j}_{v}": f"r_{j}_{v}" for j in J for v in HEX}


totals = {mark(f"{x}_{v}") for x in ("HA", "DA") for v in range(NV)} | {mark(g) for j in J for g in Aany(j)}


@shared
def measure():
    # running sum of widths, running max of height and depth
    rs = []
    for j in J:
        for a, b in itertools.product(HEX, (0, 1) if j else (0,)):
            back = [A(j, a)] + [Aany(i) for i in range(j + 1, 3)]
            for i in range(j):
                back.append({f"a_{i}_{v}_{b if i == j-1 else k}" for v in HEX for k in (0, 1)})
            s = a + b
            rs.append((back, {f"r_{j}_{v}": f"a_{j}_{(v+s) % 16}_{(v+s) // 16}" for v in HEX}, []))
    rs.append(([], {f"r_{j}_{v}": f"a_{j}_{v}_0" for j in J for v in HEX}, []))
    rows = {f"{c}_{x}" for c in ("CR", "CE") for x in range(5)}
    e.ctx(rs, see={"OP"} | rows, tag="sum")
    for R, X in (("HR", "HA"), ("DR", "DA")):
        e.ctx([([f"{X}_{a}"], {f"{R}_{v}": f"{X}_{max(a, v)}" for v in range(NV)}, []) for a in range(1, NV)] +
              [([], {f"{R}_{v}": f"{X}_{v}" for v in range(NV)}, [])], see={"OP", f"{R}0", f"{X}_0"} | rows, tag="max")


@shared
def dimensions():
    fill(["N", "M", "R", "A", "E", "Q", "H", "X", "CW", "RR", "KW", "BL", "BN"])
    fill(["U", "RB", "W", "P"])
    fill(["B", "O"])  # O can follow RB, so it needs its own pass
    e.ctx([([{f"HA_{v}"} | ({"HR0"} if v == 0 else set())], {f: f"{f}_{v}" for f in ("WH", "NH", "MH", "RH", "AH", "BH", "XH", "OH", "GNH", "GMH")} | {f"RWHr_{x}": f"RWH_{round(max(HV[v], STRUT[x][0]) / VM)}" for x in range(5)}, []) for v in range(NV)], tag="H")
    e.ctx([([{f"DA_{v}"} | ({"DR0"} if v == 0 else set())], {f: f"{f}_{v}" for f in ("WD", "ND", "MD", "RD", "AD", "BD", "OD", "ODr", "GND", "GMD", "GD")} | {f"RWDr_{x}": f"RWD_{round(max(HV[v], STRUT[x][1]) / VM)}" for x in range(5)}, []) for v in range(NV)], tag="D")


for d in reversed(LV):
    p = d - 1
    # after a slanted letter, a superscript drawn second starts further right
    slants = [n for n in range(2, 100) if f"IC_{p}_{n}" in e.kind]
    lone = [f"OP_{d}", tall(d), deep(d), tall(d), deep(d)]
    bare = {f"c_{d}_{r_}_{s}" for r_ in ["ord", *(f"acc_{a}" for a in [*S.ACCENTS, *S.WIDE])] for s in STY}
    e.ctx([([*lone, *hx, f"IC_{d}_{n}"], {c: [c, mark(f"IC_{p}_{n}")] for c in bare}, []) for n in range(2, 100) if f"IC_{d}_{n}" in e.kind for hx in ([], [mark(f"HX_{d}")])],
          see={mark(f"BX_{d}")}, tag="letter in braces")
    slants = [n for n in range(2, 100) if f"IC_{p}_{n}" in e.kind]
    tuck = lambda n: {f"Pkm_{p}": [kern(-n)] + digits(d, -n), f"Pkp_{p}": [kern(n)] + digits(d, n)}
    e.ctx([([f"IC_{p}_{n}"], tuck(n), []) for n in slants],
          see=tall(p) | {f"OP_{p}"} | {closed(d, r_, s) for r_ in CROLES if r_ not in ("sup1", "sub1", "hi1", "lo1") for s in STY} - bare, tag="italic correction")
    e.simple({name: mark(short) for name, short in registers(d).items()}, "measure this level")
    measure()

    # closing braces emit the box's layout program, registers still blank
    m = {}
    bx = mark(f"BX_{p}")
    mark("NB", "YB", "TH_40", "TH_34", "TH_28", "TH_24")
    for s in STY:
        nds, kss = NDS, KSS
        z = SIZE[s]
        box = PH("O")
        m[f"c_{d}_ord_{s}"] = box + ["OH", "OD", mark("ICa"), mark("SWa")]
        for r in ("inD", "inT", "inS", "inU"):
            m[closed(d, r, s)] = box + ["OH", "OD", bx]
        for x, (*_, after) in TABLES.items():
            m[f"c_{d}_mat_{x}_{s}"] = PH("KW") + box + ([kern(after)] + digits(p, after) if after else [])
        for x, (n, al, *_ ) in MAT.items():
            for k in range(n):
                m[closed(d, f"cell_{x}_{k}", s)] = PH("CW") + [f"n{k}_{j}" for j in reversed(J)] + [f"w{k}_{j}" for j in reversed(J)] + PH("V") + \
                    {"l": [], "r": PH("Vs"), "c": PH("Vm")}[al(k)] + PH("q") + ["OH", "OD"]
        m[f"c_{d}_lr_{s}"] = box + ["OH", "OD", f"LZ_{own('lr', s)}"]
        m[f"c_{d}_num1_{s}"] = PH("N") + ["NH", "ND"] + PH("Sb") + [f"Vn_{s}", f"Vd_{s}"] + PH("T")
        m[f"c_{d}_den_{s}"] = PH("M") + ["MH", "MD"] + PH("U") + PH("Z") + PH("Tb") + [f"Vdx_{s}", mark("YB"), mark(f"TH_{THIN[s]}")] + PH("B") + \
            [move(-AXIS * SCALE[s]), kern(nds)] + digits(p, nds) + PH("F") + [f"FH_{s}", f"FD_{s}"]
        m[f"c_{d}_bnum1_{s}"] = PH("N") + ["NH", "ND"] + PH("Sb") + [f"Vn_{s + 4}", f"Vd_{s + 4}"] + PH("T")
        kind = KINDS[")"]
        m[f"c_{d}_bden_{s}"] = PH("M") + ["MH", "MD"] + PH("U") + PH("Z") + PH("Tb") + [f"Vdx_{s + 4}"] + ["NB"] + PH("B") + \
            [move(-AXIS * SCALE[s]), f"dl_{kind}_{BDL[s]}"] + digits(p, dwidth[kind, BDL[s]]) + PH("F") + [f"FH_{s + 4}", f"FD_{s + 4}"]
        m[f"c_{d}_rad_{s}"] = PH("R") + ["RH", "RD", f"Rv_{s}", mark(f"Re_{s}"), f"Rz_{s}", mark(f"TH_{RTH[s]}")] + PH("RB") + [mark("Rf"), f"Rw_{s}"] + box + [mark(f"OHq_{s}"), "ODr"]
        for r, like in (("dnum", D), ("tnum", max(T, s))):
            m[f"c_{d}_{NUM1[r]}_{s}"] = PH("N") + ["NH", "ND"] + PH("Sb") + [f"Vn_{like}", f"Vd_{like}"] + PH("T")
            m[f"c_{d}_{DENS[r]}_{s}"] = PH("M") + ["MH", "MD"] + PH("U") + PH("Z") + PH("Tb") + [f"Vdx_{like}", "YB", mark(f"TH_{THIN[like]}")] + PH("B") + \
                [move(-round(AXIS * SCALE[like])), kern(nds)] + digits(p, nds) + PH("F") + [f"FH_{like}", f"FD_{like}"]
        for r in ("osn", "ssn", "usn"):
            u = r == "usn"
            m[f"c_{d}_{NUM1[r]}_{s}"] = PH("N") + ["GNH", "GND"] + PH("Sb") + [mark("Vbd" if u else "Vab"), mark("Vbd2" if u else "Vab2")] + PH("T")
            m[f"c_{d}_{DENS[r]}_{s}"] = PH("M") + ["GMH", "GMD"] + PH("U") + PH("Z") + PH("Tb") + ["NB"] + PH("B") + PH("F") + \
                (["OH", mark("FDb")] if u else [mark("FHa"), "OD"])
        for r in ("xra", "xla"):
            w = 64  # 5 + 9 mu
            m[f"c_{d}_{r}_{s}"] = PH("R") + ["RH", "GD", mark("Vx1"), kern(-25), move(AXIS)] + (["ar_l"] if r == "xla" else []) + ["TH_40"] + PH("RB") + \
                [bar(0, w % 16), bar(1, w // 16)] + (["ar_r"] if r == "xra" else []) + [move(-AXIS)] + digits(p, w - 25) + box + [mark("OHx"), "OD"]
        m[f"c_{d}_underline_{s}"] = PH("R") + ["GD", mark(f"Vu1_{z}"), f"TH_{THIN[s]}"] + PH("RB") + [mark(f"Vu2_{z}")] + box + ["OH", mark(f"ODu_{z}")]
        for a, (cls, _, post) in S.AROUND.items():
            m[f"c_{d}_ar_{a}_{s}"] = box + ["OH", "OD"] + affix(post, p, s)
        # a frame: right side, bottom drawn leftwards, left side, top
        m[f"c_{d}_ar_boxed_{s}"] = ["WH", "WD", kern(FBOX - 4), "FBvu", "FBvd", kern(4), "FBb"] + PH("BL") + ["FBb2", kern(4), "FBvu", "FBvd", kern(-4), "FBt", "TH_40"] + PH("RB") + ["FBt2"] + box + ["OHf", "ODf"]
        for r, u in (("ub", "u"), ("ob", "o")):
            brace = ["WH", "WD"] + PH("BN") + PH("BSb") + [f"Vb{u}", f"cb_{u}l"] + PH("BZa") + [f"cb_{u}m"] + PH("BZb") + [f"cb_{u}r", f"Vc{u}"] + \
                [val("BM", j, (BRACE >> 4*j) & 15) for j in J] + [val("BU", j, (BRACE >> 4*j) & 15) for j in J] + PH("BZ")
            m[f"c_{d}_{r}_{s}"] = brace + PH("FW") + (["OH", "ODw"] if u == "u" else ["OHw", "OD"])
            m[f"c_{d}_{r}n1_{s}"] = brace + PH("NW") + PH("Sb") + [f"Vl1{u}", f"Vl2{u}"] + PH("T")
            m[f"c_{d}_{r}d_{s}"] = PH("M") + ["MH", "MD"] + PH("U") + PH("Z") + PH("Tb") + [f"Vk1{u}", f"Vk2{u}", "NB"] + PH("B") + PH("F") + (["OHw", "ODW"] if u == "u" else ["OHW", "ODw"])
        m[f"c_{d}_overline_{s}"] = PH("R") + ["RH", mark(f"Vo1_{z}"), f"TH_{THIN[s]}"] + PH("RB") + [mark(f"Vo2_{z}")] + box + [mark(f"OHv_{z}"), "OD"]
        for a in S.ACCENTS:
            m[f"c_{d}_acc_{a}_{s}"] = PH("H") + ["XH", mark(f"Va_{z}"), mark("Ska"), f"acc_{a}_{z}", mark("Skb"), mark(f"Vb_{z}")] + PH("I") + box + [mark(f"OHa_{ACCH.get(a, 694)}_{z}"), "OD", mark("ICa")]
        for a in S.WIDE:
            m[f"c_{d}_acc_{a}_{s}"] = PH("H") + ["XH", f"Va_{z}", "Ska", mark(f"PW_{a}_{z}"), "Skb", f"Vb_{z}"] + PH("I") + box + [mark(f"OHa_735_{z}"), "OD", "ICa"]
        ss = [kern(kss)] + digits(p, kss)
        SUPS, SUBS = [("sup", "sup1", "sup2")], [("sub", "sub1", "sub2")]
        if s:
            SUPS, SUBS = SUPS + [("hi", "hi1", "hi2")], SUBS + [("lo", "lo1", "lo2")]
        else:
            for r, x in (("hi", "LH"), ("lo", "LD")):
                body = ["AH", "AD", "Vx", "Vu"] + PH("X") + PH("P") + ["Kf"] + PH("OE")
                m[f"c_{d}_{r}_{s}"] = body + PH("D") + PH("RPa") + [x]
                m[f"c_{d}_{r}1_{s}"] = body + PH("D") + [x]
                m[f"c_{d}_{r}2_{s}"] = body + PH("D2") + PH("DD") + PH("RPa") + PH("RPb") + [x]
        for (r0, r1, r2), x, un in [(r, "QH", []) for r in SUPS] + [(r, "QD", []) for r in SUBS]:
            own_ = "BD" if x == "QH" else "BH"
            m[f"c_{d}_{r0}_{s}"] = ["ONE", own_, "AH", "AD", "Vx", "Vu"] + ss + PH("Q") + [f"{x}_{s}"]
            m[f"c_{d}_{r1}_{s}"] = ["TWO", own_, "AH", "AD"] + PH("A") + ["Vx", "Vu", f"{x}_{s}"]
            m[f"c_{d}_{r2}_{s}"] = [own_, "AH", "AD"] + PH("E") + PH("Y") + ["Vx", "Vu"] + un + ss + PH("W") + [f"{x}_{s}"]
    for x in range(5):
        m[f"CR_{x}"] = PH("RR") + [f"RWHr_{x}", f"SK_{x}", "YC", f"RWDr_{x}", "VS"]
        m[f"CE_{x}"] = PH("RR") + [f"RWHr_{x}", f"SK_{x}", "YC", f"RWDr_{x}", "TV", "PY"]
    m[f"PC_{d}"] = PH("PO")
    for r in [*DENS.values(), "ub", "ob", "ubd", "obd", "rad", "overline", "underline", "xra", "xla", *(f"ar_{a}" for a in S.AROUND)]:
        for s in STY:
            m[f"c_{d}_{r}_{s}"] = [*m[f"c_{d}_{r}_{s}"], bx]
    e.simple(m, "close boxes")
    dimensions()

    matrix(d)
    # --- a brace is at least BRACE wide; it and what it covers are centred on each other
    copy_back([("BN", "BZ")])
    subtract("BU", "BN")
    subtract("BZ", "BM")
    e.ctx([([val("BN", j, x)] + [anyv("BN", i) for i in range(j + 1, 3)] + [flag("BU", 1)], {f"NW_{j}": val("N", j, x), f"FW_{j}": val("F", j, x)}, []) for j in J for x in HEX] +
          [([], {f"{f}W_{j}": val(f, j, (BRACE >> 4*j) & 15) for f in "NF" for j in J}, [])], tag="width with brace")
    clip(["BU", "BZ"], half=True)
    copy_ahead("BUh", "BS")
    copy_ahead("BUh", "BSb")
    copy_ahead("BZh", "BZa")
    copy_ahead("BZh", "BZb")
    look_back("WD", lambda v: {"Vbu": move(-(HV[v] + 420)), "Vcu": move(HV[v] + 420), "ODw": f"OD_{idx(HV[v] + 720)}", "Vl1u": move(-(HV[v] + 720)), "Vk1u": move(HV[v] + 720), "ODW": f"ODW_{idx(HV[v] + 720)}",
                               "FBb": move(-(HV[v] + 320)), "FBb2": move(HV[v] + 320), "ODf": f"OD_{idx(HV[v] + 340)}", "FBvd": f"fd_{v}"})
    look_back("WH", lambda v: {"Vbo": move(HV[v] + 300), "Vco": move(-(HV[v] + 300)), "OHw": f"OH_{idx(HV[v] + 720)}", "Vl1o": move(HV[v] + 720), "Vk1o": move(-(HV[v] + 720)), "OHW": f"OHW_{idx(HV[v] + 720)}",
                               "FBt": move(HV[v] + 320), "FBt2": move(-(HV[v] + 320)), "OHf": f"OH_{idx(HV[v] + 340)}", "FBvu": f"fu_{v}"})
    look_ahead("MH", lambda v: {"Vl2u": move(-below(v))})
    look_back("MH", lambda v: {"Vk2u": move(below(v)), **{f"ODW_{h}": f"ODW1_{idx(HV[h] + below(v))}" for h in range(NV)}})
    look_ahead("MD", lambda v: {"Vl2o": move(above(v))})
    look_back("MD", lambda v: {"Vk2o": move(-above(v)), **{f"ODW1_{h}": f"OD_{idx(HV[h] + HV[v] + 100)}" for h in range(NV)}, **{f"OHW_{h}": f"OHW1_{idx(HV[h] + above(v))}" for h in range(NV)}})
    look_back("MH", lambda v: {f"OHW1_{h}": f"OH_{idx(HV[h] + HV[v] + 100)}" for h in range(NV)})

    # --- fractions: W = max(N, M), centre both rows
    copy_back([("N", "Z")])
    subtract("U", "N")  # M - N
    subtract("Z", "M")  # N - M
    e.ctx([([val("N", j, x)] + [anyv("N", i) for i in range(j + 1, 3)] + [flag("U", 1)],
            {val("B", j, v): f"S_{j}_{x}" for v in HEX}, [])
           for j in J for x in HEX], tag="wider row")
    # S-valued digits here stand for "width taken from the numerator"
    copy_back([("B", "F"), ("S", "F")], tag="box width")
    e.ctx([(["NB"], {val(f, j, v): kp(j, v) for f in "SB" for j in J for v in HEX}, [])], see={"YB"}, tag="no rule")
    e.ctx([([f"TH_{th}"], {val(f, j, v): bar(j, v, th) for f in ("S", "B", "RB") for j in J for v in HEX}, []) for th in (34, 28, 24)], see={"TH_40", "NB"}, tag="rule thickness")
    e.simple({val("S", j, v): bar(j, v) for j in J for v in HEX} | {val("B", j, v): bar(j, v) for j in J for v in HEX}, "rule")
    clip(["U", "Z"], half=True)
    copy_ahead("Uh", "S")
    copy_ahead("Uh", "Sb")
    copy_ahead("Zh", "T")
    copy_back([("Zh", "Tb")])
    look_ahead("ND", lambda v: {f"Prn_{s}": move(rnum(v, s)) for s in range(8)})
    look_back("ND", lambda v: {f"Vn_{s}": move(-rnum(v, s)) for s in range(8)})
    look_ahead("MH", lambda v: {f"Vd_{s}": move(-rden(v, s)) for s in range(8)})
    look_back("MH", lambda v: {f"Vdx_{s}": move(round(rden(v, s)) + round(AXIS * SCALE[s % 4])) for s in range(8)})
    fraction_sizes()

    # --- one thing over or under another
    G = {k: {f"{k}_{v}" for v in range(NV)} for k in ("GNH", "GMH")}
    # both kinds in one lookup, so that an outer one stops at an inner one
    e.ctx([([], {"Pab": move(above(v))}, [G["GNH"], f"GND_{v}"]) for v in range(NV)] + [([], {"Pbd": move(-below(v))}, [f"GNH_{v}"]) for v in range(NV)], tag="stack")
    e.ctx([([], {"Pbd2": move(-HV[v])}, [G["GMH"], f"GMD_{v}"]) for v in range(NV)] + [([], {"Pab2": move(HV[v])}, [f"GMH_{v}"]) for v in range(NV)], tag="stack")
    e.ctx([([], {"Vbd2": move(HV[v])}, [G["GMH"], f"GMD_{v}"]) for v in range(NV)] + [([], {"Vab2": move(-HV[v])}, [f"GMH_{v}"]) for v in range(NV)], tag="stack")
    look_back("GND", lambda v: {"Vab": move(-above(v))})
    look_back("GNH", lambda v: {"Vbd": move(below(v))})
    look_back("GMH", lambda v: {"FHa": f"FHt_0_{v}"})
    look_back("GMD", lambda v: {"FDb": f"FDt_0_{v}"})
    for f, o, gh, gd in (("FHt", "OH", lambda v: HV[v], above), ("FDt", "OD", below, lambda v: HV[v])):
        look_back("GNH", lambda v: {f"{f}_0_{h}": f"{f}_1_{idx(HV[h] + gh(v))}" for h in range(NV)})
        look_back("GND", lambda v: {f"{f}_1_{h}": f"{o}_{idx(HV[h] + gd(v) + 100)}" for h in range(NV)})
    # --- labelled arrows and underlines
    look_ahead("GD", lambda v: {"Px": move(367 + above(v))})
    look_back("GD", lambda v: {"Vx1": move(-(367 + above(v))), **{k: x for z in range(3) for k, x in ((f"Vu1_{z}", move(-(HV[v] + 3.5 * THIN[z + 1]))), (f"Vu2_{z}", move(HV[v] + 3.5 * THIN[z + 1])), (f"ODu_{z}", f"OD_{idx(HV[v] + 5 * THIN[z + 1])}"))}})
    look_back("RH", lambda v: {**{k: x for z in range(3) for k, x in ((f"Vo1_{z}", move(HV[v] + 3.5 * THIN[z + 1])), (f"Vo2_{z}", move(-(HV[v] + 3.5 * THIN[z + 1]))), (f"OHv_{z}", f"OH_{idx(HV[v] + 5 * THIN[z + 1])}"))}, "OHx": f"OH_{idx(HV[v] + 667)}"})

    # --- \left \right
    rs = []
    for i, tot in enumerate(DTOT):
        lim = min(tot / 1.802, (tot + 500) / 2)
        for s in STY:
            if i >= DMIN[s]:
                ax = AXIS * SCALE[s]
                last = i == len(DTOT) - 1
                rs.append(([{f"OH_{h}" for h in range(NV) if last or HV[h] - ax <= lim + 4},
                            {f"OD_{h}" for h in range(NV) if last or HV[h] + ax <= lim + 4}], {f"LZ_{s}": f"LZv_{i}"}, []))
    e.ctx(rs, tag="delimiter size")
    e.reverse([({f"Mi_{d}_{k}": f"dl_{k}_{i}" for k in KINDS.values() if f"Mi_{d}_{k}" in e.kind}, [f"LZv_{i}"]) for i in range(len(DTOT))], tag="middle delimiters")
    # DirectWrite doesn't run reverse lookups. This does the same, and finds nothing left in HarfBuzz.
    mids = {g for g in e.kind if g.startswith("Mi_")}
    e.ctx([([], {f"Mi_{d}_{k}": f"dl_{k}_{i}" for k in KINDS.values() if f"Mi_{d}_{k}" in e.kind}, [mids] * skip + [{f"LZv_{i}"}])
           for skip in range(3) for i in range(len(DTOT))], tag="middle delimiters")
    LR = {f"{x}_{k}" for x in "LR" for k in KINDS.values()}
    Rs = {f"R_{k}" for k in KINDS.values()}
    rs = []
    for i in range(len(DTOT)):
        def use(x): return {f"{x}_{k}": [f"dl_{k}_{i}"] + digits(p, dwidth[k, i]) for k in KINDS.values()}
        rs += [([], use("L"), [Rs, f"LZv_{i}"]), ([], use("R"), [f"LZv_{i}"])]
    e.ctx(rs, see=LR, tag="delimiters")
    # Every wide accent fits in two digits. Try the widest first.
    low, mid, high = (anyv("H", j) for j in J)
    rs = [([low, mid, high - {val("H", 2, 0)}], WIDEST, [])]
    for w, glyphs in sorted(WIDTHS.items(), reverse=True):
        rs.append(([low, {val("H", 1, v) for v in HEX if v > w // 16} if w else mid, high], glyphs, []))
        if w:
            rs.append(([{val("H", 0, v) for v in HEX if v >= w % 16}, val("H", 1, w // 16), high], glyphs, []))
    e.ctx(rs, tag="wide accents")
    middle = lambda i: (.5 if i == 0 else .7 if i == 1 else 1) * AXIS
    e.simple({f"LZv_{i}": [mark(f"LZh_{i}"), mark(f"LZd_{i}"), bx] for i in range(len(DTOT))}, "delimiter box")
    look_back("OH", lambda v: {f"LZh_{i}": f"HR_{p}_{max(v, idx(tot / 2 + middle(i)))}" for i, tot in enumerate(DTOT)}, tag="delimiter box")
    look_back("OD", lambda v: {f"LZd_{i}": f"DR_{p}_{max(v, idx(tot / 2 - middle(i)))}" for i, tot in enumerate(DTOT)}, tag="delimiter box")

    # --- roots
    look_back("RH", lambda v: {f"RD_{x}": f"RS_{round((HV[x] + HV[v]) / RSU)}" for x in range(NV)})
    look_back("RH", lambda v: {**{f"Rv_{s}": move(HV[v] + RCLR[s] + RTH[s] / 2) for s in STY},
                               **{f"Rw_{s}": move(-(HV[v] + RCLR[s] + RTH[s] / 2)) for s in STY},
                               **{f"{x}_{s}": f"{y}_{idx(HV[v] + RCLR[s] + 2 * RTH[s])}" for s in STY for x, y in (("OHq", "OHk"),)}})
    def root(v, s):
        need = v * RSU + RCLR[s] + RTH[s]
        i = next(i for i in RSTY[s] if i == len(RTOT) - 1 or need <= RTOT[i])
        return i, min(KROOM - 1, round(max(0, RTOT[i] - need) / 2 / 20))
    fits = [(v, [root(v, s) for s in STY]) for v in range(NRS)]
    e.ctx([([{f"RS_{v}" for v in vs}], {f"Rz_{s}": f"Rzv_{i}" for s, i in zip(STY, sizes)}, [])
           for sizes, vs in groups((v, tuple(i for i, _ in row)) for v, row in fits)], tag="root size")
    # Re and Rz come together, in the same style, and see the same RS.
    signs = {f"Rzv_{i}" for i in range(len(RTOT))}
    e.ctx([([{f"RS_{v}" for v in vs}], {f"Re_{s}": [move(20 * k), f"RE_{k}"] for s, k in zip(STY, rooms)}, [signs])
           for rooms, vs in groups((v, tuple(k for _, k in row)) for v, row in fits)], tag="room in the root")
    e.ctx([([], {f"Pr_{p}": [kern(rwidth[i])] + digits(p, rwidth[i])}, [f"Rzv_{i}"]) for i in range(len(RTOT))], tag="root indent")
    e.ctx([([f"RE_{k}"], {"Rf": move(-20 * k), **{f"OHk_{v}": f"HR_{p}_{idx(HV[v] + 20 * k)}" for v in range(NV)}, **{f"ODr_{v}": f"DR_{p}_{idx(HV[v] + 20 * k)}" for v in range(NV)}}, [])
           for k in range(KROOM)], tag="room in the root")
    e.simple({f"Rzv_{i}": f"rad_{i}" for i in range(len(RTOT))}, "root sign")
    for reg, box_, sign in (("IXa", "HR", .6), ("IXc", "HR", -.6), ("IXb", "DR", -.6), ("IXd", "DR", .6)):
        look_ahead(f"{box_}_{p}", lambda v: {f"{reg}_{p}": move(sign * HV[v])})

    # --- accents: halve the width, centre, come back
    # over a lone character they follow its slant, and scripts ignore them
    lone = ["OP", {"HR0"}, {f"HA_{v}" for v in range(NV)}]
    e.ctx([([*lone, f"IC_{d}_{n}"], {"ICa": [mark(f"HX_{p}"), mark(f"IC_{p}_{n}")]}, []) for n in range(2, 100) if f"IC_{d}_{n}" in e.kind] +
          [([*lone, mark(f"HX_{d}"), f"IC_{d}_{n}"], {"ICa": [f"HX_{p}", f"IC_{p}_{n}"]}, []) for n in range(2, 100) if f"IC_{d}_{n}" in e.kind] +
          [(lone, {"ICa": f"HX_{p}"}, []), ([*lone, f"HX_{d}"], {"ICa": f"HX_{p}"}, []), ([], {"ICa": bx}, [])], see={mark(f"BX_{d}")}, tag="lone character")
    e.ctx([([{f"IC_{p}_{n}" for n in slants}], {f"IC_{p}_{n}": "nul" for n in slants}, [])], see=tall(p) | {f"OP_{p}", f"HX_{p}"}, tag="italic correction once")
    e.ctx([([*lone, f"SW_{d}_{n}"], {"Ska": kern(n), "Skb": kern(-n), "SWa": mark(f"SW_{p}_{n}")}, []) for n in range(-20, 40) if f"SW_{d}_{n}" in e.kind] + [([], dict.fromkeys(("Ska", "Skb", "SWa"), "nul"), [])], tag="skew")
    halve([("H", "Z")])
    copy_back([("Z", "I")])
    e.simple({val("Z", j, v): km(j, v) for j in J for v in HEX}, "back to the middle")
    look_back("XH", lambda v: {**{f"{f}_{z}": move(sign * max(0, HV[v] - XHT[z])) for f, sign in (("Va", 1), ("Vb", -1)) for z in range(3)},
                               **{f"OHa_{a}_{z}": f"OH_{idx(max(0, HV[v] - XHT[z]) + a * SCALE[z + 1])}" for a in {*ACCH.values(), 694, 735} for z in range(3)}})

    # boxes other than scripts are now items of the enclosing list
    done = {f"OH_{v}": f"HR_{p}_{v}" for v in range(NV)} | {f"OD_{v}": f"DR_{p}_{v}" for v in range(NV)}
    for j, v in itertools.product(J, HEX):
        done[val("O", j, v)] = done[val("F", j, v)] = f"r_{p}_{j}_{v}" if p else "nul"
        for f in ("N", "M", "R", "Sb", "Tb", "BN", "BSb"):
            done[val(f, j, v)] = km(j, v)
        for f in ("S", "T", "I", "BS"):
            done[val(f, j, v)] = kp(j, v)
        done[val("RB", j, v)] = bar(j, v)
        done[val("BL", j, v)] = f"bar_l{j}_{v}" if v else "nul"
        done[val("BZa", j, v)] = done[val("BZb", j, v)] = f"bar_b{j}_{v}" if v else "nul"
        done[val("BM", j, v)] = done[f"BUh_{j}_{v}"] = done[f"BZh_{j}_{v}"] = "nul"
        done[f"Uh_{j}_{v}"] = done[f"Zh_{j}_{v}"] = "nul"
    for j, v in itertools.product(J, HEX):
        done[val("q", j, v)] = f"r_{p}_{j}_{v}" if p else "nul"
        done[val("CW", j, v)] = "nul"
        done[f"Vh_{j}_{v}"] = done[val("KW", j, v)] = done[val("PO", j, v)] = kp(j, v)
        done[val("Vs", j, v)] = done[val("RR", j, v)] = km(j, v)
        for k in range(KMAX):
            done[f"w{k}_{j}_{v}"] = "nul"
            for c in "ONE":
                done[f"x{k}_{j}_{v}_{c}"] = "nul"
    done.update({f"F{k}_{j}": "nul" for k in range(KMAX) for j in J if f"F{k}_{j}" in e.kind})
    done.update({f"{f}_{v}": "nul" for f in ("RWH", "RWD", "SKF") for v in ROW_STEPS})
    done.update({f"YT_{v}": "nul" for v in range(TOT)} | {f"SKv_{v}": "nul" for v in range(SKIPS)})
    for f in ("WH", "WD", "NH", "ND", "MH", "MD", "RH", "XH", "GNH", "GND", "GMH", "GMD", "GD"):
        done.update({f"{f}_{v}": "nul" for v in range(NV)})
    done.update(dict.fromkeys(("NB", "YB", "TH_40", "TH_34", "TH_28", "TH_24"), "nul"))
    done.update({f"RS_{v}": "nul" for v in range(NRS)} | {f"RE_{k}": "nul" for k in range(KROOM)})
    done.update(dict.fromkeys(totals | set(registers(d).values()), "nul"))
    e.simple(done, "boxes done")

    # --- scripts: shift by the nucleus' height or depth
    e.ctx([([f"CF_{p}_1"], {f"{x}_{p}_{s}": f"{x}_{p}_{s + 4}" for x in ("Pu", "Pl", "Pl2") for s in STY}, [])], see={f"CF_{p}_0"}, tag="cramped scripts")
    e.ctx([([f"{x}_{p}_{s + 4}"], {f"{f}_{s}": f"{f}_{s + 4}" for f in fs_}, []) for s in STY for x, fs_ in (("Pu", ("Pux", "Pux2")), ("Pl", ("Plx", "Plx2")), ("Pl2", ("Plx", "Plx2")))],
          see={g for g in e.kind if g.startswith(("Pu_", "Pl_", "Pl2_"))}, tag="cramped scripts")
    e.ctx([([{f"HR_{p}_{v}"} | ({f"HR0_{p}"} if v == 0 else set()), bx], {**{f"Pu_{p}_{s}": PUV[v, s] for s in range(8)}, f"Lu_{p}": LUV[v]}, []) for v in range(NV)] +
          [([], {**{f"Pu_{p}_{s}": PUV[0, s] for s in range(8)}, f"Lu_{p}": LUV[0]}, [])], see={f"OP_{p}", mark(f"HX_{p}")}, tag="sup shift")
    e.ctx([([], {f"Pl_{p}_{s}": f"Pl2_{p}_{s}" for s in range(8)}, ["TWO"])], see={"ONE"}, tag="sub of a pair")
    e.ctx([([{f"DR_{p}_{v}"} | ({f"DR0_{p}"} if v == 0 else set()), bx], {**{f"Pl_{p}_{s}": PLV[v, s % 4] for s in range(8)}, **{f"Pl2_{p}_{s}": PLV2[v, s % 4] for s in range(8)}, f"Ll_{p}": LLV[v]}, []) for v in range(NV)] +
          [([], {**{f"Pl_{p}_{s}": PLV[0, s % 4] for s in range(8)}, **{f"Pl2_{p}_{s}": PLV2[0, s % 4] for s in range(8)}, f"Ll_{p}": LLV[0]}, [])], see={f"OP_{p}", f"HX_{p}"}, tag="sub shift")
    place_scripts()
    pu = {n: y for n, y in _remember.items() if n.startswith("PuV")}
    pl = {n: y for n, y in _remember.items() if n.startswith("PlV")}
    usual = {*SUPU, *SUBU, *SUB2}
    pu, pl = (dict(sorted(x.items(), key=lambda t: t[1] not in usual)) for x in (pu, pl))
    px = {n: y for n, y in _remember.items() if n.startswith("PxV")}
    e.ctx([([set(pu)], {"Lux": LXV[1, v]}, [f"AD_{v}"]) for v in range(NV)], see={f"Lu_{x}" for x in range(DEPTH)}, tag="limit distance")
    e.ctx([([set(pl)], {"Llx": LXV[-1, v]}, [f"AH_{v}"]) for v in range(NV)], see={f"Ll_{x}" for x in range(DEPTH)}, tag="limit distance")
    # extra shifts of superscripts count up, those of subscripts down; Vx undoes either
    e.ctx([([n], {"Vu": move(-y)}, []) for n, y in pu.items()] + [([n], {"Vu": move(y)}, []) for n, y in pl.items()], tag="unshift")
    e.ctx([([pn, n], {"Vx": move(-y * sign)}, []) for n, y in sorted(px.items(), key=lambda t: t[1] != 0) for pn, sign in ((frozenset(pu), 1), (frozenset(pl), -1))], tag="unshift extra")
    slants = [n for n in range(2, 100) if f"IC_{p}_{n}" in e.kind]
    # after a slanted letter a subscript tucks in; in a pair, the second script starts from the other's place
    e.ctx([([f"IC_{p}_{n}"], {f"Pi_{p}": [kern(-n)] + digits(p, -n), **tuck(n)}, []) for n in slants],
          see=tall(p) | {f"OP_{p}"}, tag="italic correction")
    look_back("AH", lambda v: {f"QH_{s}": f"QHt_0_{v}" for s in STY} | {f"QD_{s}": "QDn" for s in STY})
    look_back("AD", lambda v: {"QDn": f"QDt_0_{v}"})
    e.ctx([([n], {f"QHt_0_{h}": f"QHu_0_{idx(HV[h] + y)}" for h in range(NV)}, []) for n, y in pu.items()] +
          [([n], {f"QDt_0_{h}": f"QDu_0_{idx(HV[h] + y)}" for h in range(NV)}, []) for n, y in pl.items()], tag="script box")
    e.ctx([([n], {**{f"QHu_0_{h}": f"QHf_{idx(HV[h] + y)}" for h in range(NV)}, **{f"QDu_0_{h}": f"QDf_{idx(HV[h] + y)}" for h in range(NV)}}, []) for n, y in sorted(px.items(), key=lambda t: t[1] != 0)], tag="script box")

    # --- limits: centre each on the operator, pad the operator if they stick out
    halve([("P", "Ph")])
    copy_ahead("Ph", "G")
    ow = [n for n in range(200) if f"OW_{n}" in e.kind]
    e.ctx([([f"OW_{n}"], {"Kb": kern(-n), "Kf": kern(n), **{f"OE_{j}": val("OE", j, (n >> 4*j) & 15) for j in J}}, []) for n in ow], tag="operator width")
    copy_back([("Ph", "D"), ("Ph", "D2")])
    subtract("D", "OE")
    subtract("D2", "OE")
    clip(["D", "D2"], half=False)
    copy_back([("D2h", "DD")])
    subtract("DD", "Dh")
    clip(["DD"], half=False)
    copy_back([("Dh", "RPa")])
    copy_back([("DDh", "RPb")])
    copy_ahead("Dh", "LPa")
    copy_ahead("DDh", "LPb")
    look_back("AH", lambda v: {"LH": f"LHu_{v}"})
    look_back("AD", lambda v: {"LD": f"LDu_{v}"})
    e.ctx([([n], {f"LHu_{h}": f"QHf_{idx(HV[h] + y + 100)}" for h in range(NV)}, []) for n, y in pu.items()] +
          [([n], {f"LDu_{h}": f"QDf_{idx(HV[h] + y + 100)}" for h in range(NV)}, []) for n, y in pl.items()], tag="limit box")

    # --- two scripts share a start; the pair is as wide as the wider one
    copy_back([("A", "Y")])
    subtract("Y", "E")
    e.ctx([([val("A", j, x)] + [anyv("A", i) for i in range(j + 1, 3)] + [flag("Y", 0)],
            {val("W", j, v): f"Q_{j}_{x}" for v in HEX}, []) for j in J for x in HEX], see=flag("Y", 1), tag="wider script")
    clip(["Y"], half=False)
    done = {}
    for j, v in itertools.product(J, HEX):
        done[val("Q", j, v)] = done[val("W", j, v)] = f"r_{p}_{j}_{v}" if p else "nul"
        done[val("A", j, v)] = km(j, v)
        done[f"Yh_{j}_{v}"] = kp(j, v)
        done[val("E", j, v)] = done[val("OE", j, v)] = "nul"
        done[val("X", j, v)] = done[val("G", j, v)] = km(j, v)
        done[f"Ph_{j}_{v}"] = kp(j, v)
        for f in ("LPa", "LPb", "RPa", "RPb"):
            done[val(f, j, v)] = [kp(j, v)] + digits(p, v << 4*j)
        for f in ("Dh", "D2h", "DDh"):
            done[f"{f}_{j}_{v}"] = "nul"
    for v in range(NV):
        done[f"AH_{v}"] = done[f"AD_{v}"] = done[f"BH_{v}"] = done[f"BD_{v}"] = "nul"
        done["ONE"] = done["TWO"] = "nul"
        done[f"QHf_{v}"], done[f"QDf_{v}"] = f"HR_{p}_{v}", f"DR_{p}_{v}"
    done.update({n: move(y) for n, y in pu.items()} | {n: move(-y) for n, y in pl.items()})
    e.ctx([([pl], {n: move(-y) for n, y in px.items()}, []), ([], {n: move(y) for n, y in px.items()}, [])], see=set(pu), tag="extra shifts")
    if d == 1:
        done.update({ce.names["ce_head_" + side]: [move(AXIS), "ar_" + side, move(-AXIS)] for side in "lr"})
    e.simple(done, "scripts done")

e.simple({g: "nul" for g, k in e.kind.items() if k != 1}, "sweep up")
# Collapse the leftovers with ligatures. That also merges each formula into a
# single cluster, so carets and selections treat it as one wide character.
for _ in range(3):
    e.liga({("nul",) * n: "nul" for n in range(2, 17)}, "collapse")
SHOWN = [g for g in e.order if e.kind[g] == 1 and g.startswith(("g0_", "g1_", "g2_", "g3_", "v_", "k_", "kp_", "km_", "bar_", "dl_", "rad_", "acc_", "ar_", "cb_", "fu_", "fd_"))]
WORD_SPACES = [f"g{z}_{ALPH['rm'][' ']}" for z in range(3)]
moved = {g: draw(f"k_w{g}", [], advance[g]) for g in WORD_SPACES}
SHOWN += moved.values()


def nuls_into_the_piece_before():
    # A merged glyph counts as coming from its first part.
    e.liga({("nul",) * n: "nul" for n in range(2, 5)}, "one cluster")
    e.liga({(g, "nul"): g for g in SHOWN}, "one cluster")


# Each piece brings a nul that joins it to the leftovers before it.
e.simple({g: ["nul", g] for g in SHOWN}, "one cluster")
nuls_into_the_piece_before()
# Safari makes every glyph that comes from a space as wide as a space, so none
# may be left. Move the spaces of \text into a nul of the piece before them.
CLOSER = [f"k_{n}" for n in range(-20, 0) if f"k_{n}" in e.kind]  # takes back the slant of a letter before a space
e.simple({g: [g, "nul"] for g in SHOWN}, "word spaces")
e.ctx([([set(moved.values()), set(CLOSER)], {"nul": "nul"}, [])] +
      [([], {"nul": ["nul", k, to]}, [k, "nul", g]) for g, to in moved.items() for k in CLOSER] +
      [([], {"nul": ["nul", to]}, [g]) for g, to in moved.items()], base=True, tag="word spaces")
e.ctx([([to], dict.fromkeys([g, *CLOSER], "nul"), []) for g, to in moved.items()] +
      [([to, "nul", "nul"], {g: "nul"}, []) for g, to in moved.items()], base=True, tag="word spaces")
nuls_into_the_piece_before()

# --- text niceties, once formulas are out of the way ---
for n, cp in (("ff", 0xFB00), ("fi", 0xFB01), ("fl", 0xFB02), ("ffi", 0xFB03), ("ffl", 0xFB04)):
    f, g = roman(cp)
    cmap[cp] = draw(tname(cp), [(f, g, Transform())], gsets[f][g].width)
LIGA = {tuple(lit(n)): tname(cp) for n, cp in (("ff", 0xFB00), ("fi", 0xFB01), ("fl", 0xFB02), ("ffi", 0xFB03), ("ffl", 0xFB04),
                                             ("---", 0x2014), ("--", 0x2013), ("``", 0x201C), ("''", 0x201D))}
e.liga(LIGA, "text ligatures")
e.simple({t("'"): tname(0x2019)}, "apostrophe")
seen = [g for g in e.order if e.kind[g] == 1 and g in outline and g not in (SPACE, "nul")]
e.ctx([([set(seen) - {t(c) for c in "/=~"}], {t("~"): tname(0xA0)}, [{*seen, "nul"} - {t(c) for c in ".,/=~)"}])], base=True, tag="ties")


# =============================================================================
# Output
# =============================================================================
# Up to here every piece moves the pen, often backwards, and Pango turns such
# moves around. So each piece now hangs from the one before it, as an accent
# hangs from its letter, and the formula pays for its width once, at the end.
# The width is added up in five hex digits, as a two's complement number.
PIECES = [*SHOWN, "nul"]
MOVE = {g: exits.get(g, (advance[g], 0)) for g in PIECES}
# No marks are left in the text by now, so their glyphs can be used again.
slots = []


def slot(it=(g for g in e.order if e.kind[g] == 3 and g not in outline and g[0] != "z")):
    slots.append(next(it))
    return slots[-1]


pad = slot()
digit = {(j, v): slot() for j in range(4) for v in HEX}
total = {(j, v, c): slot() for j in range(4) for v in HEX for c in (0, 1)}
# The highest digit of the width so far, and whether that is in range or negative. OVER: it doesn't fit five digits
FITS, BELOW = 0, -1
high = {(v, state): slot() for state in (FITS, BELOW) for v in HEX}
OVER, EARLY = slot(), slot()  # EARLY: this isn't the end of the formula, or its width is negative
hung = {g: slot() for g in PIECES}


def pay(units):
    """Blank glyphs that are this wide together."""
    big, rest = divmod(units, 1 << 14)
    for w in {big and 1 << 14, rest} - {0}:
        if f"pay_{w}" not in e.kind:
            draw(f"pay_{w}", [], w)
    return [f"pay_{1 << 14}"] * big + [f"pay_{rest}"] * (rest > 0) or [pad]


assert all(abs(x) < 1 << 19 for x, _ in MOVE.values())  # so the highest bit of the highest digit is the sign
alone = {v: high[v, FITS - (v >> 3)] for v in HEX}  # the highest digit of one piece
# CoreText puts these glyphs in place of deleted letters if there are enough, and Safari makes a
# blank that takes the place of a space as wide as a space. One glyph more makes that rare.
# Windows gives up on a line that gets much longer than its text, so blanks that only move up or down
# go without. After the last piece with a width they come after what it pays, where nothing is drawn.
upright = {hung[g]: g for g, (x, _) in MOVE.items() if not x and not outline.get(g)}
e.simple({g: [hung[g], *(total[j, x >> 4*j & 15, 0] for j in range(4)), alone[x >> 16 & 15], pad] if hung[g] not in upright else hung[g] for g, (x, _) in MOVE.items()}, "hang")
e.liga({(g, pad): g for g in alone.values()}, "hang")
# A piece adds the widths before it to its own. The first one has nothing to add.
for j in range(4):
    e.ctx([([{total[j, p, c] for c in (0, 1)}] + ([{total[j - 1, v, carry] for v in HEX}] if j else []),
            {total[j, v, 0]: total[(j, *divmod(p + v + carry, 16)[::-1])] if p or carry else None for v in HEX}, [])
           for p in HEX for carry in ((0, 1) if j else (0,))], base=True, tag="add widths")


def highest(so_far, v, carry):
    if so_far == OVER:
        return OVER
    p, state = so_far
    c, v_ = divmod(p + v + carry, 16)
    return high.get((v_, state + c - (v >> 3)), OVER)


e.ctx([([g, {total[3, v, carry] for v in HEX}], {alone[v]: highest(so_far, v, carry) if so_far != (0, FITS) or carry else None for v in HEX}, []) for carry in (0, 1)
       for so_far, g in [*high.items(), (OVER, OVER)]], base=True, tag="add widths")
# If a width doesn't fit, the whole formula goes back to moving the pen.
e.reverse([(dict.fromkeys(high.values(), OVER), [OVER])], base=True, tag="width in range")
# Only the last width counts. Windows doesn't run the lookup above, so do this in order.
ends = {high[v, FITS] for v in HEX}
e.ctx([([], dict.fromkeys(high.values(), EARLY), [{total[0, v, c] for v in HEX for c in (0, 1)}]), ([], {high[v, BELOW]: EARLY for v in HEX}, [])], base=True, tag="last width")
for j in (3, 2, 1, 0):
    e.ctx([([], {total[j, v, c]: digit[j, v] for v in HEX for c in (0, 1)}, [ends if j == 3 else {digit[j + 1, v] for v in HEX}])], base=True,
          see={OVER, EARLY, *(total[j + 1, v, c] for v in HEX for c in (0, 1) if j < 3)}, tag="last width")
wide = {v: total[0, v, 0] for v in HEX if v}  # the highest digit takes many glyphs: with a pad after it, none is in the place of a space
e.simple({**{digit[j, v]: pay(v << 4*j) for j, v in digit}, **{high[v, FITS]: [wide.get(v, pad), pad] for v in HEX}, **dict.fromkeys(total.values(), pad)}, "pay")
e.simple({g: pay(v << 16) for v, g in wide.items()}, "pay")
e.liga({(pad,) * 4 + (OVER,): OVER, (pad,) * 4 + (EARLY,): pad, (pad,) * 6: pad}, "tidy")
e.reverse([(upright, [{OVER, *upright.values()}])], base=True, tag="too wide")
e.ctx([([{OVER, *upright.values()}], upright, []), *[([], upright, [set(upright)] * n + [OVER]) for n in range(4)]], base=True, tag="too wide")
e.liga({(hung[g], OVER): g for g in PIECES if hung[g] not in upright}, "too wide")


# =============================================================================
# Font file
# =============================================================================
def gpos(font):
    """Pieces hang from each other. In formulas too wide for that, moves are cursive exits."""
    def anchor(x, y): return ob.buildAnchor(int(x), int(y))
    ids = font.getReverseGlyphMap()
    hang = ob.MarkMarkPosBuilder(font, None)
    for g, to in [(pad, (0, 0)), *((hung[g], MOVE[g]) for g in PIECES)]:
        hang.marks[g] = ("piece", anchor(0, 0))
        hang.baseMarks[g] = {"piece": anchor(*to)}
    cur = ot.Lookup()
    cur.LookupType, cur.LookupFlag = 3, 0
    att = {g: (anchor(0, 0), anchor(*MOVE[g])) for g in PIECES}
    cur.SubTable = [ob.buildCursivePosSubtable(att, ids)]
    cur.SubTableCount = 1
    # kerning for running text
    chars = {c for c in TEXT if c < 0x7F and chr(c) not in "\\{}$^_"}
    pairs = {(t(chr(a)), t(chr(b))): (ob.buildValue({"XAdvance": k}), None) for (a, b), k in text_kerns("rm").items() if a in chars and b in chars}
    kl = ot.Lookup()
    kl.LookupType, kl.LookupFlag = 2, 0
    kl.SubTable = ob.buildPairPosGlyphs(pairs, ids)
    kl.SubTableCount = len(kl.SubTable)
    tab = newTable("GPOS")
    # Microsoft's layout for Latin text lists mark as required and doesn't list curs.
    tab.table = layout_table(ot.GPOS(), [hang.build(), cur, kl], {"mkmk": [0], "curs": [1], "kern": [2], "mark": [0, 1]})
    return tab


def share_outlines(subrs, charstrings):
    """Keep one copy of each outline that several glyphs draw."""
    same = {}
    for g, c in charstrings.items():
        wide = 1 if advance.get(g) else 0
        same.setdefault(tuple(c.program[wide:-1]), []).append((c, wide))  # without the width and endchar
    shared = [(body, cs) for body, cs in same.items() if len(cs) > 1 and len(body) > 8]
    bias = calcSubrBias(shared)
    for i, (body, cs) in enumerate(shared):
        subrs.append(T2CharString(program=[*body, "return"], globalSubrs=subrs))
        for c, wide in cs:
            c.program[wide:-1] = [i - bias, "callgsubr"]


def order_glyphs(e, outline, slots):
    """Choose the glyph ids.

    Two glyph cache bugs in shipped HarfBuzz versions limit the order. 12: ligature
    lookups confuse ids that are 32768 apart, so visible glyphs come before that,
    as nothing else is left when the final merge runs. 14: contextual lookups skip
    ids 32512-32767, so heading letters go there, as no contextual rule replaces
    them.

    HarfBuzz also skips a lookup when no glyph id of the text can be in it, going
    by a few bits of the id. So all text glyphs (TEXT and the ligatures) come first,
    and the macro machine and the marks that several lookups take stay out of the
    ids with the same low 12 bits as theirs. Glyphs that are numbered in their
    names get consecutive ids, which makes coverages and substitutions small.
    """
    TEXT_SET = set(TEXT) | {0xFB00, 0xFB01, 0xFB02, 0xFB03, 0xFB04}
    quiet = [g for g in e.order if g.startswith(("h0_", "h1_"))][:256]
    parked, reused = set(quiet), set(slots)

    # how many lookups take each glyph, counting repeats
    nin = collections.Counter()
    for x in e.main:
        k, p, m, t_ = e.main[x[1]] if x[0] == "same" else x
        if t_ == "sweep up":  # takes every mark, whatever its use
            continue
        gs = p if k == "simple" else {q[0] for q in p} if k == "liga" else set().union(*(r[1] for r in p))
        for g in gs:
            nin[g] += 1

    # A family is what differs in one number: HR_1_42 is number 42 of HR_1_. In
    # a_d_j_v_c and Xb_j_v_c that number is the digit v, not the carry c after it
    re_carry = re.compile(r'^([A-Za-z]+_(?:\d+_)?\d+)_(\d+)_([01])$')
    re_tail = re.compile(r'^(.*?)(\d+)$')
    def fam_key(g):
        m = re_carry.match(g)
        if m:
            return (m.group(1) + "_c" + m.group(3), int(m.group(2)), g)
        m = re_tail.match(g)
        if m:
            return (m.group(1), int(m.group(2)), g)
        return (g, -1, g)

    text_t = sorted([g for g in e.order if g.startswith("t_") and int(g[2:], 16) in TEXT_SET and g not in parked])
    text_set = set(text_t)
    # the whole blocks of 64 ids that .notdef and the text glyphs take
    TXT_LIM = ((len(text_t) + 1 + 63) // 64) * 64
    other_bases = [g for g in e.order if e.kind[g] == 1 and g != ".notdef" and g not in parked and g not in text_set]
    # visible glyphs, then the other bases, then the macro machine's ("z"), each by family
    vis_bases = sorted([g for g in other_bases if g[0] != "z" and outline.get(g)], key=fam_key)
    nonvis_bases = sorted([g for g in other_bases if g[0] != "z" and not outline.get(g)], key=fam_key)
    z_bases = sorted([g for g in other_bases if g[0] == "z"], key=fam_key)

    marks = [g for g in e.order if e.kind[g] != 1 and g not in parked and g not in reused]
    fams = collections.defaultdict(list)
    # The macro machine's marks: HarfBuzz looks a mark up in one step if the marks that a
    # lookup sees span at most 512 ids. So first what the copying of letters sees, then
    # everything but the letters, and then each family of letters.
    copied = frozenset().union(*(m for _, _, m, t_ in e.nested if t_ == "macros"))
    assert len(copied) <= 512
    size = collections.Counter(g.split("_")[0] for g in marks if g[0] == "z")
    for i, g in enumerate(marks):
        head = g.split("_")[0]
        if g[0] != "z":
            fk = fam_key(g)
        elif g in copied:
            fk = ("z copied", i)
        else:
            fk = (f"z {head}" if size[head] > 50 and g not in ("zm_o", "zm_c") else "z rest", i)
        fams[fk[0]].append((fk[1], g))
    hot_fams, cold_fams = [], []
    for fn in sorted(fams):
        gs = [g for _, g in sorted(fams[fn])]
        # a cold family may share the bits of the text: no macro glyph, none that two lookups take
        if all(g[0] != "z" and nin[g] <= 1 for g in gs):
            cold_fams.append(gs)
        else:
            hot_fams.append(gs)
    cold_pool = [g for gs in cold_fams for g in gs]
    hot_fams.sort(key=lambda gs: (gs[0][0] == "z", -len(gs), gs[0]))

    total = len(e.order)
    assert len(quiet) == 256 and total >= 32768
    res = [None] * total
    res[0] = ".notdef"
    for i, g in enumerate(text_t, 1):
        res[i] = g
    res[32512:32512 + 256] = quiet

    def next_free(pos):
        while pos < total and res[pos] is not None:
            pos += 1
        return pos

    pos = next_free(1 + len(text_t))
    for g in vis_bases + nonvis_bases:
        pos = next_free(pos)
        res[pos] = g
        pos += 1
    # then the marks that end up as pieces of the formula, in order for the lookups that add their widths
    for g in slots:
        pos = next_free(pos)
        res[pos] = g
        pos += 1
    assert pos < 32512, f"visible glyphs overflowed 32512: {pos}"

    # macro bases, with cold marks in the places they may not take
    for g in z_bases:
        while True:
            pos = next_free(pos)
            if pos % 4096 >= TXT_LIM:
                break
            if cold_pool:
                res[pos] = cold_pool.pop()
                pos += 1
            else:
                break
        res[pos] = g
        pos += 1

    # hot families whole, outside the bits of the text and 32512-32767
    def can_fit_hot(start, length):
        if start + length > total:
            return False
        for k in range(start, start + length):
            if res[k] is not None or (k % 4096 < TXT_LIM):
                return False
        return True

    for gs in hot_fams:
        L = len(gs)
        placed = False
        for scan_start in (pos, TXT_LIM):
            p = scan_start
            while p + L <= total:
                if res[p] is not None:
                    p += 1
                elif p % 4096 < TXT_LIM:
                    p += TXT_LIM - (p % 4096)
                elif p < 32512 + 256 and p + L > 32512:
                    p = 32512 + 256
                elif gs[0] in copied and p // 512 < (p + L - 1) // 512:
                    # that one step also needs them in one block of 512 ids
                    p = ((p // 512) + 1) * 512
                elif can_fit_hot(p, L):
                    for j, g in enumerate(gs):
                        res[p + j] = g
                    if scan_start == pos:
                        pos = p + L
                    placed = True
                    break
                else:
                    for k in range(p, p + L):
                        if res[k] is not None or (k % 4096 < TXT_LIM):
                            p = k + 1
                            break
            if placed:
                break
        if not placed:
            cold_pool.extend(gs)

    # cold marks fill what is left
    p = 0
    for g in cold_pool:
        p = next_free(p)
        res[p] = g
        p += 1
    assert None not in res and len(res) == total and res[32512] == quiet[0]
    e.order = res


def main():
    t0 = time.time()
    suffix, family, ps = ("-sans", "TexFont Sans", "TexFontSans-Regular") if SANS else ("", "TexFont", "TexFont-Regular")
    out = f"dist/texfont{suffix}"
    order_glyphs(e, outline, slots)
    ink = outline | {hung[g]: outline[g] for g in PIECES}
    fb = FontBuilder(1000, isTTF=False)
    fb.setupGlyphOrder(e.order)
    fb.setupCharacterMap(cmap)
    cs, metricsH = {}, {}
    for g in e.order:
        w = advance.get(g, 0) if g != ".notdef" else 500
        pen = T2CharStringPen(w or None, None)  # CFF defaults to zero width
        for part in ink.get(g, []):
            if part[0] == "rect":
                _, x0, y0, x1, y1 = part
                pen.moveTo((x0, y0)); pen.lineTo((x1, y0)); pen.lineTo((x1, y1)); pen.lineTo((x0, y1)); pen.closePath()
            else:
                f, src, tr = part
                to = TransformPen(pen, tr)
                gsets[f][src].draw(ReverseContourPen(to) if clockwise(f, src) else to)
        cs[g] = pen.getCharString()
        metricsH[g] = (w, 0)
    fb.setupCFF(ps, {"FullName": family}, cs, {})
    share_outlines(fb.font["CFF "].cff.GlobalSubrs, cs)
    fb.setupHorizontalMetrics(metricsH)
    fb.setupHorizontalHeader(ascent=1050, descent=-550)
    fb.setupNameTable({"familyName": family, "styleName": "Regular", "psName": ps, "fullName": family,
                       "uniqueFontIdentifier": f"{family} 2.2", "version": "Version 2.200",
                       "licenseDescription": "Outlines from New Computer Modern and Latin Modern. This font is released under the GUST Font License.",
                       "licenseInfoURL": "https://tug.org/fonts/licenses/GUST-FONT-LICENSE.txt",
                       "vendorURL": "https://github.com/theblazehen/texfont"})
    fb.setupOS2(sTypoAscender=1050, sTypoDescender=-550, sTypoLineGap=0, usWinAscent=1050, usWinDescent=550,
                fsSelection=0xC0, fsType=0, version=4, **({"sxHeight": 444, "sCapHeight": 694} if SANS else {"sxHeight": 431, "sCapHeight": 683}))
    fb.font["head"].fontRevision = 2.2
    # Without these, Windows takes the font for one without Latin letters, and Word uses Courier New.
    fb.font["OS/2"].recalcCodePageRanges(fb.font)
    fb.setupPost()
    gsub, gdef = e.build(["ccmp"])
    fb.font["GSUB"], fb.font["GDEF"] = gsub, gdef
    fb.font["GPOS"] = gpos(fb.font)
    print(f"{len(e.order)} glyphs, {len(e.main)} lookups, {sum(len(p) for k, p, _, _ in e.main + e.nested if k in FLAGS)} rules, {time.time()-t0:.1f}s", flush=True)
    fb.save(out + ".otf")
    # with longer blocks to choose codes for, Brotli makes it 2% smaller
    woff2.brotli.compress = functools.partial(woff2.brotli.compress, lgblock=24)
    fb.font.flavor = "woff2"
    fb.save(out + ".woff2")
    # what each glyph is made of, for compare.py
    json.dump({g: [[p[0], p[1], round(p[2][3], 3), p[2][4], p[2][5], round(p[2][0], 3)] if p[0] != "rect" else ["rect", *p[1:]] for p in ps] for g, ps in outline.items() if ps}, open(f"dist/glyphs{suffix}.json", "w"))
    # and what each reused glyph stands for, for shape.py and trace.py
    names = {pad: "pad"} | {h: g for g, h in hung.items()} | {g: f"w_{j}_{v}" for (j, v), g in digit.items()} | {g: f"s_{j}_{v}_{c}" for (j, v, c), g in total.items()} | {g: f"s_4_{v}_{-state}" for (v, state), g in high.items()} | {OVER: "over", EARLY: "early"}
    json.dump(names, open(f"dist/pieces{suffix}.json", "w"))
    print({x: os.path.getsize(out + x) for x in (".otf", ".woff2")}, f"{time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
