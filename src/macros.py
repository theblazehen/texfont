"""\\newcommand inside the font: a small machine made of substitution passes.

A pass sweeps the line once, left to right, and each glyph can see the nearest
marks before it. So a cursor mark in a macro's definition can be read from any
distance: every step moves the cursor on by one letter, and every place that
uses the macro appends the letter the cursor is on. There are no loops, so the
same few passes are listed many times over; the copies share their data.

A rule can call a further lookup on the glyph it matched, so that one pass does two
things: in the middle of a body, it moves the cursor and copies the letter the cursor
has just left. The copy point is one of two marks, and each pass turns it into the other.

The line is kept in families of glyphs, one glyph per character in each:
    zm_ text    zb_ a definition's text, unread    zV_ under the cursor    zts_ read
    zW_ just read, until the pass that copies it is over
    za1_ .. an argument, unread    zV1_ .. under that argument's cursor
Structural braces are the characters "o" and "c", and "p" keeps a \\\\cdot apart
from a letter that is pasted after it.
"""
import string

KEYWORDS = {"newcommand": "nc", "renewcommand": "nc", "providecommand": "nc", "DeclareRobustCommand": "nc", "def": "df", "gdef": "df",
            "DeclareMathOperator": "mo"}
LET = string.ascii_letters
hexes = lambda s: [f"{ord(c):X}" for c in s]
COMMON = ["o", "c", *hexes("\\etaionrshldmcfpubgvyxwkjqz "), "p", *hexes("123|,()_^RBCDEAMSLTPN0")]


def install(e, chars, others, t, phases=10, name=14, body=96, nargs=4, arg=48, depth=12, before_restore=None):
    """chars: code points macros can contain; others: code points that only pass
    by. t(cp) is the glyph of a code point. body and arg must be even,
    body at least 4 and arg at least 2."""
    if body < 4 or arg < 2 or body % 2 or arg % 2:
        raise ValueError("letters are copied in pairs: body and arg must be even, body at least 4 and arg at least 2")
    mark = e.mark
    text, taken, restore = set(), set(), {}

    def letter(g):
        text.add(g)
        return e.letter(g)

    def part(g):
        # the text of a definition or argument that a cursor reads, and what stops it: the
        # passes that move the cursor see it, and skip the letters of the ordinary text
        taken.add(g)
        return mark(g)

    def temporary(g):
        # Restoring these letters needs a left context. In a broken definition
        # (e.g. \def\a!#1) a parameter can be left behind. Give any survivors
        # their original names and base class when we return to ordinary text.
        tmp = part("zt" + g[1:])
        restore[tmp] = e.base(g)
        return tmp

    N = range(1, nargs + 1)
    X = {f"{cp:X}": t(cp) for cp in chars}
    XS = [*X, "o", "c", "p"]
    LX = [f"{ord(c):X}" for c in LET]
    # a shaper tries rules in order, and each failed try walks the line: likely characters first
    likely = sorted(XS, key=lambda x: COMMON.index(x) if x in COMMON else len(COMMON))

    def family(f, xs, glyph):
        return {x: glyph(f"z{f}_{x}") for x in xs}
    m = family("m", [x for x in XS if x not in "oc"], letter)
    m["o"], m["c"] = mark("zm_o"), mark("zm_c")
    Y = {f"{cp:X}": part(f"zm_{cp:X}") for cp in others}
    b, V, W, s = family("b", XS, part), family("V", XS, mark), family("W", XS, mark), family("s", XS, temporary)
    Nn, G = (family(f, LX, mark) for f in ("N", "G"))
    Gq, g, d, k, K = (family(f, LX, letter) for f in ("Gq", "g", "d", "k", "K"))
    a = {j: family(f"a{j}", XS, part) for j in N}
    Va = {j: family(f"V{j}", XS, mark) for j in N}
    A, E, VEj, H, Hq = ({j: mark(f"z{f}{j}") for j in N} for f in ("A", "E", "VE", "H", "Hq"))
    P = {f: family(f, N, temporary if f in ("bp", "sp") else mark) for f in ("bp", "Vp", "Wp", "sp")}
    nd, na = {j: mark(f"znd_{j}") for j in N}, {j: mark(f"zna_{j}") for j in N}
    site, R = {j: mark(f"zsite_{j}") for j in range(nargs + 1)}, {j: mark(f"zR_{j}") for j in N}
    lo, lc = {j: mark(f"zlo_{j}") for j in range(1, depth + 2)}, {j: mark(f"zlc_{j}") for j in range(1, depth + 2)}
    hs1, hs2, hbo, hbc, hq, hqc, hh, c1, c2, wb, zz = (letter("z" + n) for n in "hs1 hs2 hbo hbc hq hqc hh c1 c2 wb zz".split())
    nend, spent = part("znend"), part("zas")
    zh, zn = e.base("zzh"), e.base("zzn")
    NB, NBa, BO, BOa, BOs, BC, BCh, BCw, VE, VEw, S, S1, Sq, Sr, Sf, SITE, Rq, SX, SXk, RX, ao, acl, spd, SG, zx, bh, bhx = \
        (mark("z" + n) for n in "NB NBa BO BOa BOs BC BCh BCw VE VEw S S1 Sq Sr Sf SITE Rq SX SXk RX ao acl spd SG zx bh bhx".split())
    kws = [w + st for w, ty in KEYWORDS.items() for st in ([""] if ty == "df" else ["*", ""])]
    Kw = {f: {w: mark(f"zK{f}_{i}") for i, w in enumerate(kws)} for f in "tbvardh"}
    type_ = {w: KEYWORDS[w.rstrip("*")] for w in kws}
    Kall = {x for f in "tvardh" for x in Kw[f].values()}
    kst = lambda f: set(Kw[f].values())
    sp, bs, hash_, lbr, rbr = m["20"], m["5C"], m["23"], m["5B"], m["5D"]
    mL = {m[x] for x in LX}
    vals = lambda f: set(f.values())
    lit = lambda w: [t(ord(c)) for c in w]
    ml = lambda w: [m[f"{ord(c):X}"] for c in w]

    def ctx(rules, see=()):
        e.ctx(rules, see, tag="macros")

    def scan(rules, see=(), base=False):
        """Read the text of definitions and uses. All its letters have a class
        of their own, so these passes skip ordinary text. Conversion below starts
        at a keyword and stops at the first unreadable glyph. To reach another
        converted glyph across such a gap one would have to cross a keyword,
        which stays visible throughout. Setup and cleanup still see the
        ordinary glyphs. The reverse lookup also keeps them as it skips keywords.
        """
        e.ctx(rules, {*see, *text, *taken, m["o"], m["c"], BC, *Kall}, base, "macros")

    # --- set up: only a line with a definition ever leaves its ordinary glyphs
    e.liga({tuple(lit("\\" + w)): Kw["t"][w] for w in kws}, "macros")
    tL = {t(ord(c)) for c in LET}
    scan([([], {Kw["t"][w]: Kw["b"][w] for w in kws}, [tL])], base=True)
    e.simple({Kw["b"][w]: lit("\\" + w) for w in kws}, "macros")
    allm = vals(m) | vals(Y)
    plain = {X[x]: m[x] for x in X if x not in ("7B", "7D")}
    plain |= {t(0x7B): m["o"], t(0x7D): m["c"]} | {t(int(x, 16)): y for x, y in Y.items()}
    scan([([kst("t") | allm], plain, [])], base=True)
    # \{ and \} are ordinary characters
    scan([([c1], {bs: c2, m["o"]: m["7B"], m["c"]: m["7D"]}, []), ([], {bs: c1}, [])])
    e.simple({c1: bs, c2: bs}, "macros")
    digits = {m[str(30 + j)]: j for j in N}
    scan([([kst("t")], {sp: hs1, m["o"]: hbo, bs: NB}, []), ([hs1], {m["o"]: hbo, bs: NB}, []), ([hbo], {bs: NB}, []),
          ([{NB}], {m[x]: b[x] for x in LX}, []),
          ([{b[x] for x in LX}], {**{m[x]: b[x] for x in LX}, m["c"]: [nend, hbc], m["o"]: [nend, BO], sp: [nend, hs2], lbr: [nend, hq], hash_: [nend, hh]}, []),
          ([{hbc, hs2, hqc}], {sp: hs2, m["o"]: BO}, []), ([{hbc, hs2}], {lbr: hq}, []),
          ([{hq, hh}], {x: nd[j] for x, j in digits.items()}, []), ([vals(nd)], {rbr: hqc, hash_: hh, m["o"]: BO}, [])], see={BO})
    state = lambda first: {1: {first, lo[1], lc[1]}, **{j: {lo[j], lc[j]} for j in range(2, depth + 1)}}

    def braces(first, close, also=()):
        """Number braces from `first` until the one that closes it."""
        st = state(first)
        rules = []
        for j, q in st.items():
            up = {m["o"]: lo[j + 1]}
            if also:
                up |= {ao: lo[j + 1]}
            rules.append(([q], {**up, m["c"]: close if j == 1 else lc[j - 1], **dict(also)}, []))
        ctx(rules, see={close} | Kall)
    braces(BO, BC)
    unlabel = {x: m["o"] for x in vals(lo)} | {x: m["c"] for x in vals(lc)}
    e.simple(unlabel, "macros")
    for star in ("*", ""):
        ks = {Kw["t"][w] for w in kws if type_[w] == "mo" and w.endswith("*") == bool(star)}
        ctx([([ks], {BO: [BO, *ml("\\operatorname" + star), m["o"]]}, [])], see=kst("t"))
    ks = {Kw["t"][w] for w in kws if type_[w] == "mo"}
    ctx([([ks], {BC: [m["c"], BC]}, [])], see=kst("t"))
    ctx([([], {Kw["t"][w]: Kw["v"][w] for w in kws}, [BC])], see=kst("t"))

    # --- one definition per phase; later copies of a phase share its lookups
    prog = []

    def step(fn, *q, **kw):
        fn(*q, **kw)
        prog.append(len(e.main) - 1)
        return prog[-1]

    def loop(ids, n):
        for _ in range(n - 1):
            for i in ids:
                e.again(i)
                prog.append(i)

    step(ctx, [([kst("v") | kst("a")], {x: x for x in kst("v")}, []), ([], {Kw["v"][w]: Kw["a"][w] for w in kws}, [])])
    step(ctx, [([kst("a")], {NB: NBa}, []), ([{NBa} | vals(na)], {**{nd[j]: na[j] for j in N}, BO: BOa}, [])], see=Kall | {NB, BO} | vals(nd))
    # a body is read up to a # before any of these
    stuck = {m[x] for x in XS if x not in ("o", "c", "23") and m[x] not in digits}
    inbody = {BOa} | vals(b) | vals(P["bp"])
    step(scan, [([bh], {**{x: P["bp"][j] for x, j in digits.items()}, hash_: b["23"]}, []), ([inbody], {hash_: bhx}, [stuck]), ([inbody], {hash_: bh}, []), ([inbody], {m[x]: b[x] for x in XS if x != "23"}, []),
                ([c1], {bs: c2}, []), ([], {bs: c1}, [])], see={BC, bhx})
    read = vals(s) | vals(P["sp"])

    adv = step(scan, [([], {**{V[x]: s[x] for x in XS}, **{P["Vp"][j]: P["sp"][j] for j in N}}, []),
                      ([read | {NBa, BOs}], {**{b[x]: V[x] for x in XS}, **{P["bp"][j]: P["Vp"][j] for j in N}, nend: VE, BC: [VE, BC]}, []),
                      ([], {Gq[x]: g[x] for x in LX}, [mL]), ([], {Gq[x]: G[x] for x in LX}, []),
                      ([{c1} | vals(g)], {m[x]: Nn[x] for x in LX}, [])], see={VE} | vals(Nn) | vals(G))
    cur = {V[x] for x in LX}
    cmp_ = step(ctx, [*[([V[x]], {Nn[x]: Gq[x]}, []) for x in LX], *[([VE], {Nn[x]: d[x]}, []) for x in LX],
                      ([VE], {G[x]: K[x] for x in LX}, []), ([cur], {f[x]: d[x] for f in (Nn, G) for x in LX}, [])])
    loop([adv, cmp_], name)
    found = vals(k) | vals(K)
    step(lambda: e.reverse([({g[x]: k[x] for x in LX} | {c1: SITE}, [found])], base=True, see=text | taken, tag="macros"))
    # DirectWrite doesn't run reverse lookups. This does the same, and finds nothing left in HarfBuzz.
    step(lambda: e.ctx([([], {c1: SITE}, [vals(g)] * i + [found]) for i in range(name)] + [([{SITE} | vals(k)], {g[x]: k[x] for x in LX}, [])],
                       base=True, see=text | taken, tag="macros"))
    letters = {f[x]: m[x] for f in (Nn, G, Gq, g, d) for x in LX}
    step(e.simple, {**letters, c1: bs, c2: bs, BOa: BOs}, "macros")
    step(ctx, [([na[j]], {SITE: site[j]}, []) for j in N] + [([NBa], {SITE: site[0]}, [])])
    step(e.simple, {K[x]: [K[x], Rq] for x in LX}, "macros")
    step(ctx, [([site[0]], {Rq: S}, [])] + [([site[j]], {Rq: R[j]}, []) for j in N])
    anyR = vals(R)
    word = {wb} | vals(d)
    for j in N:
        # an argument that is a single character or command gets braces
        step(scan, [([anyR], {sp: spd, m["p"]: spd, m["o"]: ao, bs: [ao, wb], **{m[x]: [ao, m[x], m["c"]] for x in XS if x not in ("20", "p", "o", "c", "5C")}}, []),
                    ([wb], {m[x]: [m[x], m["c"]] for x in XS if x not in LX and x not in ("o", "c", "p")}, []),
                    ([word], {m[x]: d[x] for x in LX}, [mL]), ([word], {m[x]: [d[x], m["c"]] for x in LX}, [])], see={ao, S, *vals(E)})
        step(braces, ao, acl, {**{x: SX for x in vals(site)}, **{x: RX for x in anyR | {S}}})
        ina = {A[j]} | vals(a[j])
        # a use in here may already have some of its own arguments
        step(scan, [([ina], {**{m[x]: a[j][x] for x in XS}, **{x: a[j]["o"] for x in vals(lo)}, **{x: a[j]["c"] for x in vals(lc)}, SX: [a[j]["5C"], SXk], wb: a[j]["5C"], acl: E[j],
                             **{f[x]: a[j][x] for f in (k, K, d) for x in LX},
                             **{A[i]: a[j]["o"] for i in range(1, j)}, **{E[i]: a[j]["c"] for i in range(1, j)}, **{a[i][x]: a[j][x] for i in range(1, j) for x in XS}}, []), ([], {ao: A[j]}, [])], see={E[j]})
        step(ctx, [([R[i]], {E[j]: [E[j], R[i - 1] if i > 1 else S]}, []) for i in N])
    step(ctx, [([], {Kw["a"][w]: Kw["r"][w] for w in kws}, [SXk])])  # nested uses are left for another phase
    step(ctx, [([], {x: SG for x in vals(site)}, [S])])
    step(scan, [([{SG, zz}], {x: zz for x in found}, []),
                ([vals(site) | vals(m)], {**{f[x]: m[x] for f in (k, K) for x in LX}, spd: sp, **{A[j]: m["o"] for j in N}, **{E[j]: m["c"] for j in N},
                                          **{a[j][x]: m[x] for j in N for x in XS}}, [])])

    # Copy a body: a cursor moves on, and every use appends the letter under it. The first
    # letter marks the uses that have something to copy: only those make calls from then on,
    # as a call that finds nothing is not free. After that, one pass both moves the cursor and
    # appends the letter it leaves. HarfBuzz charges by distance, and measures it wrong in a
    # pass that also makes the line longer: the end of a definition gets its mark in between.
    # In a body that can't be read to its end the cursor is lost, and that letter is the last.
    # A use keeps S1 if it never got a second letter, and Sf if the body was too long for it:
    # both end up as an ellipsis.
    def move(left, leftp, ended, close, *points):
        return [([], {**{V[x]: left[x] for x in XS}, **{P["Vp"][j]: leftp[j] for j in N}}, [])] + list(points) + \
               [([read | vals(W) | vals(P["Wp"]) | {NBa, BOs}], {**{b[x]: V[x] for x in XS}, **{P["bp"][j]: P["Vp"][j] for j in N}, nend: ended, BC: close}, [])]

    # It sees the letters of the definitions and all that can cut a body short, but no ordinary text.
    unread = {*vals(b), *vals(s), *vals(P["bp"]), *vals(P["sp"]), *vals(Y), bhx, nend, VE, BC, m["o"], m["c"], *Kall}

    def append(points, after, cursor, params=()):
        rules = [([cursor[x]], dict.fromkeys(points, [m[x], after]), []) for x in likely]
        rules[8:8] = [  # parameters are as common as the first letters
            ([params[j]], dict.fromkeys(points, [m["p"], H[j], after]), []) for j in params]
        return rules

    def finish(end, *points):
        return ([end], {x: m["p"] for x in points}, [])

    step(ctx, move(s, P["sp"], VE, [VE, BC]), see=unread)
    step(ctx, [finish(VE, S), *append([S], S1, V, P["Vp"])])
    loop(prog[-2:-1], 2)
    # Every call looks back for the letter in W, over the whole line and once per rule. So W
    # has only the letter just left, and the calls see nothing else of the text.
    left = {**{W[x]: s[x] for x in XS}, **{P["Wp"][j]: P["sp"][j] for j in N}}
    for x, y in (((S1, Sq), Sr), ((Sr,), Sq)):
        copy = e.nested_ctx([finish(VE, *x), *append(x, y, W, P["Wp"])], tag="macros")
        step(ctx, move(W, P["Wp"], VEw, BCw, ([], dict.fromkeys(x, copy), [])), see=unread)
        step(e.simple, {VEw: VE, BCw: [VE, BC], **left}, "macros")
    loop(prog[-4:], body // 2 - 1)
    step(ctx, [finish(VE, Sq, Sr), *append([Sq], Sf, V, P["Vp"])])

    # Copy the arguments. The cursors stay in a pass of their own: a use to the left would
    # make the line longer before them.
    move = lambda: step(ctx, [([], {Va[j][x]: spent for j in N for x in XS}, []),
                               ([{spent} | vals(A)], {**{a[j][x]: Va[j][x] for j in N for x in XS}, **{E[j]: VEj[j] for j in N}}, [])])
    for x, y in ((H, Hq), (Hq, H)):
        move()
        for j in N:
            step(ctx, [finish(VEj[j], x[j]), *append([x[j]], y[j], Va[j])])
    loop(prog[-2 * (len(N) + 1):], arg // 2)

    # put the definition back together, and forget the rest
    step(scan, [([{NB, NBa} | {b[x] for x in LX}], {**{s[x]: b[x] for x in LX}, **{f[x]: b[x] for f in (V, W) for x in LX}, VE: nend}, []),
                ([{BO, BOs} | vals(m)], {**{f[x]: m[x] for f in (s, V, W, b) for x in XS}, **{P[f][j]: [m["23"], m[f"3{j}"]] for f in P for j in N}, VE: zx}, [])])
    step(e.simple, {NBa: NB, BOs: BO, **{na[j]: nd[j] for j in N}, **{x: zx for x in [SG, zz, bh, bhx, spent, SXk, RX, spd, *vals(A), *vals(VEj), *vals(E), *anyR]}, **{x: m["2026"] for x in [S, S1, Sf, *vals(H), *vals(Hq)]},
                    **{x: bs for x in vals(site)}, **{f[x]: m[x] for f in (k, K, d) for x in LX}, wb: bs, **{x: zx for j in N for x in [*vals(a[j]), *vals(Va[j])]},
                    **{Kw["r"][w]: Kw["v"][w] for w in kws}, **{Kw["a"][w]: Kw["d"][w] for w in kws}, **unlabel, ao: m["o"], acl: m["c"]}, "macros")
    for _ in range(phases - 1):
        for i in prog:
            e.again(i)

    # --- definitions vanish once something follows them, everything else is text again
    seen = (allm - {sp}) | Kall
    scan([([], {BC: BCh}, [seen]), ([], {BC: BCh}, [sp, seen])], base=True)
    ctx([([], {Kw["d"][w]: Kw["h"][w] for w in kws}, [BCh])], see=Kall | {BC})
    head = {hs1: sp, hs2: sp, hbo: m["o"], hbc: m["c"], hq: lbr, hqc: rbr, hh: hash_, NB: bs, BO: m["o"], BC: m["c"], **{nd[j]: m[f"3{j}"] for j in N}, **{b[x]: m[x] for x in XS}}
    scan([([kst("h") | {zh}], {x: zh for x in [*(set(head) - {BC}), nend, *allm]}, []), ([BCh], {sp: zx}, [])], base=True)
    back = {m[x]: g_ for x, g_ in X.items()} | {y: t(int(x, 16)) for x, y in Y.items()} | {m["o"]: t(0x7B), m["c"]: t(0x7D), zh: zn, zx: zn, m["p"]: zn}
    robust = {Kw[f][w] for f in "hd" for w in kws if w.startswith("DeclareRobustCommand")}
    result = before_restore(e, m, allm, zh, zx, back, robust) if before_restore else None
    e.simple({**head, nend: zn, BCh: m["c"], **{x: zh for x in kst("h")}}, "macros")
    scan([([zh], {m["c"]: zh}, [])], base=True)
    e.simple({**back, **restore, **{Kw[f][w]: lit("\\" + w) for f in "tvd" for w in kws}}, "macros")
    for _ in range(2):
        e.liga({(zn,) * n: zn for n in range(2, 33)}, "macros")
    e.liga({(zn, x): x for x in {*back.values()} - {zn}}, "macros")
    e.simple({zn: "nul"}, "macros")
    return result
