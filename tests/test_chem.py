"""Chemical formulas must draw what their expansion in ordinary math draws.

test_chem.py [seed [count [base.otf]]] compares the surrounding runs with
the unmodified font when given, otherwise with a line without chemistry.
"""
import random
import sys
import uharfbuzz as hb
from shape import font, shape, pieces


def labeled(above, below):
    # The rule and centering must track the wider label. The zero-width
    # arrowheads (not included by shape()) are checked separately.
    def row(label):
        return r"{\enspace{\scriptstyle " + label + r"}\enspace}"
    return r"\mathrel{\dfrac" + row(above) + row(below) + "}"


CASES = {
    "H2O": r"\mathrm{H}_2\mathrm{O}",
    "H_2O": r"\mathrm{H}_2\mathrm{O}",
    "H_{2}O": r"\mathrm{H}_2\mathrm{O}",
    "C_{12}H_22O_{11}": r"\mathrm{C}_{12}\mathrm{H}_{22}\mathrm{O}_{11}",
    "Ca(OH)_{2}": r"\mathrm{Ca}(\mathrm{OH})_2",
    "SO_4^{2-}": r"\mathrm{SO}_4{}^{2-}",
    "2H2O": r"2\,\mathrm{H}_2\mathrm{O}",
    "2 H2O": r"2\,\mathrm{H}_2\mathrm{O}",
    "12C6H12O6": r"12\,\mathrm{C}_6\mathrm{H}_{12}\mathrm{O}_6",
    "Ca(OH)2": r"\mathrm{Ca}(\mathrm{OH})_2",
    "K4[Fe(CN)6]": r"\mathrm{K}_4[\mathrm{Fe}(\mathrm{CN})_6]",
    "Na+": r"\mathrm{Na}{}^{+}",
    "Fe3+": r"\mathrm{Fe}_3{}^{+}",
    "SO4^2-": r"\mathrm{SO}_4{}^{2-}",
    "SO4^{2-}": r"\mathrm{SO}_4{}^{2-}",
    "SO4^2 -": r"\mathrm{SO}_4{}^2\:-\:",
    "[Fe(CN)6]^3-": r"[\mathrm{Fe}(\mathrm{CN})_6]{}^{3-}",
    "Na+(aq) + Cl-(aq)": r"\mathrm{Na}{}^+(\mathrm{aq}) + \mathrm{Cl}{}^-(\mathrm{aq})",
    "Na+Cl-": r"\mathrm{Na}{}^+\mathrm{Cl}{}^-",
    "2H2 + O2 -> 2 H2O": r"2\,\mathrm{H}_2 + \mathrm{O}_2 \longrightarrow 2\,\mathrm{H}_2\mathrm{O}",
    "A <- B <-> C <=> D": r"\mathrm{A}\longleftarrow\mathrm{B}\longleftrightarrow\mathrm{C}\rightleftharpoons\mathrm{D}",
    r"A ->[\Delta] B": r"\mathrm{A}\xrightarrow{\Delta}\mathrm{B}",
    r"A <-[$\Delta$] B": r"\mathrm{A}\xleftarrow{\Delta}\mathrm{B}",
    r"A ->[Pt][\text{low   heat}] B": r"\mathrm{A}" + labeled(r"\mathrm{Pt}", r"\text{low heat}") + r"\mathrm{B}",
    "A ->[{low   heat}] B": r"\mathrm{A}\xrightarrow{\text{low heat}}\mathrm{B}",
    "A ->[H2O] B": r"\mathrm{A}\xrightarrow{\mathrm{H}_2\mathrm{O}}\mathrm{B}",
    "A -> C2H4": r"\mathrm{A}\longrightarrow\mathrm{C}_2\mathrm{H}_4",
    "A ->[Pt] C2": r"\mathrm{A}\xrightarrow{\mathrm{Pt}}\mathrm{C}_2",
    "A ->[Pt][Ni]C2": r"\mathrm{A}" + labeled(r"\mathrm{Pt}", r"\mathrm{Ni}") + r"\mathrm{C}_2",
    "A ->[above][below] B": r"\mathrm{A}" + labeled(r"\mathrm{above}", r"\mathrm{below}") + r"\mathrm{B}",
    "A ->[{text above}][{text below}] B": r"\mathrm{A}" + labeled(r"\text{text above}", r"\text{text below}") + r"\mathrm{B}",
    "A <-[Pt][{low heat}] B": r"\mathrm{A}" + labeled(r"\mathrm{Pt}", r"\text{low heat}") + r"\mathrm{B}",
    "A <->[H2O][Pt] B": r"\mathrm{A}" + labeled(r"\mathrm{H}_2\mathrm{O}", r"\mathrm{Pt}") + r"\mathrm{B}",
    "A <=>[above][below] B": r"\mathrm{A}\mathrel{\overset{\mathrm{above}}{\underset{\mathrm{below}}{\rightleftharpoons}}}\mathrm{B}",
    "A <-[Pt] B": r"\mathrm{A}\xleftarrow{\mathrm{Pt}}\mathrm{B}",
    "^{227}_{90}Th+": r"{}^{227}_{\enspace 90}\mathrm{Th}{}^+",
    "^227_90Th+": r"{}^{227}_{\enspace 90}\mathrm{Th}{}^+",
    "^2_1H + ^3_1H -> ^4_2He + ^1_0n": r"{}^2_1\mathrm{H}+{}^3_1\mathrm{H}\longrightarrow{}^4_2\mathrm{He}+{}^1_0\mathrm{n}",
    "^{1}_{0}n": r"{}^1_0\mathrm{n}",
    "CH3-C(=O)-OH": r"\mathrm{CH}_3\mathord{-}\mathrm{C}(\mathord{=}\mathrm{O})\mathord{-}\mathrm{OH}",
    "A + ^{14}_{6}C": r"\mathrm{A}+{}^{14}_{\enspace 6}\mathrm{C}",
    "A ->[Pt] ^2H": r"\mathrm{A}\xrightarrow{\mathrm{Pt}}{}^2\mathrm{H}",
    "A ->[X][Y] ^2H": r"\mathrm{A}" + labeled(r"\mathrm{X}", r"\mathrm{Y}") + r"{}^2\mathrm{H}",
    "^{238}_{92}U -> ^{234}_{90}Th + ^{4}_{2}He": r"{}^{238}_{\enspace 92}\mathrm{U}\longrightarrow{}^{234}_{\enspace 90}\mathrm{Th}+{}^4_2\mathrm{He}",
    "(CH2-CH2-)3": r"(\mathrm{CH}_2\mathord{-}\mathrm{CH}_2\mathord{-})_3",
    "(CH2-CH2^-)3": r"(\mathrm{CH}_2\mathord{-}\mathrm{CH}_2{}^-)_3",
    "[Cl-]": r"[\mathrm{Cl}\mathord{-}]",
    "[Cl^-]": r"[\mathrm{Cl}{}^-]",
    "[Cl^2-]": r"[\mathrm{Cl}{}^{2-}]",
    "(H-)": r"(\mathrm{H}\mathord{-})",
    "Cl-": r"\mathrm{Cl}{}^-",
    "Cl-(aq)": r"\mathrm{Cl}{}^-(\mathrm{aq})",
    "Cl-(aq) * H": r"\mathrm{Cl}{}^-(\mathrm{aq})\cdot\mathrm{H}",
    "Cl^-(aq) . H": r"\mathrm{Cl}{}^-(\mathrm{aq})\cdot\mathrm{H}",
    "H2^4He": r"\mathrm{H}{}_2^4\mathrm{He}",
    "H2^{4}He": r"\mathrm{H}{}_2^4\mathrm{He}",
    "H2^18O": r"\mathrm{H}{}_{\enspace 2}^{18}\mathrm{O}",
    "H12^{4}He": r"\mathrm{H}{}_{12}^{\enspace 4}\mathrm{He}",
    "SO4^2Cl": r"\mathrm{SO}{}_4^2\mathrm{Cl}",
    "H2^4+He": r"\mathrm{H}_2{}^{4+}\mathrm{He}",
    "H2^{4-}He": r"\mathrm{H}_2{}^{4-}\mathrm{He}",
    "H2^4(OH)": r"\mathrm{H}_2{}^4(\mathrm{OH})",
    "H^3HO": r"\mathrm{H}{}^3\mathrm{HO}",
    "H2O(l)": r"\mathrm{H}_2\mathrm{O}(\mathrm{l})",
    "H2O (l)": r"\mathrm{H}_2\mathrm{O}\,(\mathrm{l})",
    "Na+ (aq) + Cl- (aq)": r"\mathrm{Na}{}^+\,(\mathrm{aq}) + \mathrm{Cl}{}^-\,(\mathrm{aq})",
    "Cu^2+ + 2e- -> Cu": r"\mathrm{Cu}{}^{2+}+2\,\mathrm{e}{}^-\longrightarrow\mathrm{Cu}",
    "e- (aq)": r"\mathrm{e}{}^-\,(\mathrm{aq})",
    "CuSO4.5H2O": r"\mathrm{CuSO}_4\cdot5\,\mathrm{H}_2\mathrm{O}",
    "0.5 H2O": r"0.5\,\mathrm{H}_2\mathrm{O}",
    "1/2 O2": r"\frac{1}{2}\,\mathrm{O}_2",
    "12/34O2 + 0.50H2": r"\frac{12}{34}\,\mathrm{O}_2+0.50\,\mathrm{H}_2",
    "2 ^14_6C": r"2\,{}^{14}_{\enspace 6}\mathrm{C}",
    "A-B=C#D": r"\mathrm{A}\mathord{-}\mathrm{B}\mathord{=}\mathrm{C}\mathord{\equiv}\mathrm{D}",
    "CuSO4*5H2O": r"\mathrm{CuSO}_4\cdot5\,\mathrm{H}_2\mathrm{O}",
    "AgCl v + H2 ^": r"\mathrm{AgCl}\,\mathord{\downarrow} + \mathrm{H}_2\,\mathord{\uparrow}",
}

# Unbraced labels use mhchem syntax. A lone v has a special meaning,
# unlike the letter in hv or a v protected by braces.
for arrow, command in (("->", "xrightarrow"), ("<-", "xleftarrow"),
                       ("<->", "longleftrightarrow"), ("<=>", "rightleftharpoons")):
    for label, token in (("v", r"\downarrow"), ("^", r"\uparrow"), ("(v)", r"\downarrow"), ("(^)", r"\uparrow"),
                         ("{v}", r"\mathrm{v}"), ("hv", r"\mathrm{hv}"), ("v2", r"\mathrm{v}_2"),
                         ("v+", r"\mathrm{v}{}^+")):
        pt = r"\mathrm{Pt}"
        for top, bottom, first, second in [(label, "", token, ""), ("Pt", label, pt, token), (label, "Pt", token, pt)]:
            if second and arrow != "<=>":
                tex = labeled(first, second)
            elif arrow in ("->", "<-"):
                tex = "\\" + command + "{" + first + "}"
            else:
                base = "\\" + command
                if second:
                    base = r"\underset{" + second + "}{" + base + "}"
                tex = r"\mathrel{\overset{" + first + "}{" + base + "}}"
            src = "A " + arrow + "[" + top + "]" + ("[" + bottom + "]" if bottom else "") + " B"
            CASES[src] = r"\mathrm{A}" + tex + r"\mathrm{B}"

UNSUPPORTED = ["^{227_90}Th", "^{1_2}H", "^{22_9}Th+", "^{12_{6}}C", "^12_{6C}O", "^1234_5C", "A + ^{14_6}C",
               "2.3.4H", "1/2/3O", "2.H", "2/H", "e+", "1/e-", "e-H", "A + 2e-Na", r"H2\,O", r"A ->[{a\&b}] B",
               "A ->[{label}2] B", "Fe^n+", "H2O +", "Ca(OH2", "K[OH)", "Na++", "SO4^", "C#", "A->B",
               "A <=>> B", "A ->[broken B", "A ->[a][b][c] B", r"H2O + \unknown{X}", r"C\bond{...}C", "NO_x", "A ->[$x$] B"]
UNSUPPORTED += ["H1234^2He", "H2^{1234}He", "H2^1234He", "H-(aq) (s)", "e-(aq) (l)"]
UNSUPPORTED += ["CuSO4 .5H2O", "Cl-(aq) *H2O", "Cl-(aq) .H2O", "^1_1n", "^2_0n", "A ->C[Pt]B", "A ->[Pt]C[H2O]B"]
for left in ("", " ", "  "):
    for right in ("", " "):
        for dot in ".*":
            s = "H" + left + dot + right + "2H"
            if left and dot == "." and not right:
                UNSUPPORTED.append(s)
            else:
                CASES[s] = r"\mathrm{H}\cdot 2\,\mathrm{H}"
for label in ("", "[Pt]"):
    for initial in "CMT":
        UNSUPPORTED += ["A ->" + label + initial + tail for tail in ("2H", "+", "[H]B")]
UNSUPPORTED += ["A ->[" + s + "] B" for s in ("+", "-", "=", ".", "*", "v v", "^2", "{^}", r"\pm")]
UNSUPPORTED += ["H_{}O", "H_{2}3", "H_2_3", "H_+O", r"H\Delta", r"\text{H}", r"A ->[\text{heat 2}] B"]
DELIMS = [("$", "$"), ("$$", "$$"), (r"\(", r"\)"), (r"\[", r"\]")]


def ce(s):
    return r"\ce{" + s + "}"


BROKEN = [r"\ce", r"\ce ", r"\ce   ", r"\ce H2O", r"\ce{", r"\ce {H", r"\ce{H", r"\ce{H?", r"\ce{H\,O", r"\ce{\alpha",
          "\\ce{H\\", r"\ce{H ", r"\ce{H\$", r"\ce{H\$}", r"\ce{H\\)}", r"\ce{H\\]}",
          r"\ce{H^", r"\ce{H^{", r"\ce{H^{2", r"\ce{H^{2}", r"\ce{A ->[", r"\ce{A ->[{hot",
          r"\ce{A ->[Pt][", r"\ce{A ->[Pt][x]", r"\ce{C(", r"\ce{K[Fe(CN)6]", r"\ce{^14_",
          r"\ce{H?}", r"\ce{A ->[bad}", r"\ce{NO_x}", r"\ce{H\,O}", r"\ce{A ->[$x$] B}", r"\ce{Hé\,O}", r"\ce{H∑"]
GOOD = ["x", r"\alpha", r"\frac12", r"\sqrt[3]{x}", r"\frac{\alpha}{\sqrt{b}}", r"\text{a b}", r"\mathbf{x}",
        r"\left(\sum_{k=1}^n k\right)", r"\begin{matrix} x & y \\ a & b \end{matrix}", r"\,\% + \{x\}"]
TEXT = [r"\textbf{a b}", r"\section{Title}", r"\emph{note}", r"\texttt{ab}", r"\cite{a}", r"\ref{key}",
        r"\LaTeX{}", r"\unknown{Z}", r"\'e", r"\center", r"\label{x}", r"\quad", r"\%", r"\textbf{café}"]


REFUSED = [r"\ce" + " " * n + "{" + arg + "}" for n in (0, 1, 2, 5, 16)
           for arg in (r"H?\,O", r"\ce{H}\,O", r"\ce  {H}O", r"\ce   {\ce{N}}\%\,O", r"H\text{X}\,O",
                       r"A$X$\ce{H}\,O", r"A$X$ \ce{H}\,O", r"A\$   \ce{H}\,O", r"A\[K\] \ce{Cl}\,H",
                       r"A\$\ce{H}\,O", r"H\{N\}\,O", r"H%O\,N", r"H\%O\,N", "A~-> B", "H2O~v", r"A ->[{a~b}] B")]
REFUSED += [ce(group + suffix) for group in ("(H)", "[H]")
            for suffix in (r" \alpha\ce{Y}\,Z", r" \x\ce{Y}\label{Z}", r"  \foo \ce{Y}Z")]
REFUSED += [ce(r"A$X$ " + s) for s in (r"\alpha\ce{Y}\,Z", r"\foo{\ce{Y}\,Z}", r"\x{y} \ce{Y}\label{Z}")]


REFUSED += [ce(r"A ->[$x$ $\ce{H2}$] B"), ce(r"$x$ $\ce{H2O}$\label{X}"), ce(r"A ->[$\Delta$][bad!] B")]

# These are calls *inside* the argument. Ordinary macro expansion has
# already happened when the font spells out the rejected math.
INNER = [(r"\newcommand{\gas}{v}$\ce{H2O \gas}$", r"$\ce{H2O v}$"),
         (r"\def\ion{Fe3+}$\ce{\ion}$", r"$\ce{Fe3+}$"),
         (r"\def\water{H2O}$\ce{\water}$", r"$\ce{H2O}$"),
         (r"\def\one#1{#1}$\ce{A ->[\one{v}] B}$", r"$\ce{A ->[v] B}$"),
         (r"\def\chem{\ce}\def\water{H2O}$\chem{\water}$", r"$\ce{H2O}$"),
         (r"\def\X{2}\def\Y{\ce{H\X O}}$\Y$", r"$\ce{H2 O}$")]


def examples():
    return ([s for s, _ in INNER] + [r"\def\chem#1{\ce{#1}}$\chem{H2O}$", r"$\ce{H$, $\ce{H2O}$"]
            + ["$" + ce(s) + "$" for s in [*CASES, *UNSUPPORTED]] + [a + ce("H2O") + b for a, b in DELIMS[1:]]
            + [a + ce("1/2 O2") + b for a, b in DELIMS[1:]]
            + [a + r"\ce{H" + b + " " + a + cmd + b for a, b in DELIMS for cmd in GOOD]
            + ["$" + x + "$" for x in REFUSED]
            + [r"\textbf{a " + x + " b}" for x in REFUSED]
            + [r"$\ce{H$ $\frac{\ce{CO2}}{\ce{H2}}$", r"$\ce   {H2O}$"]
            + [r"$\ce H2O$", r"$\ce {H2O}$", r"$\ce{H2O$ $x$"])


def drawn(s):
    buf = hb.Buffer()
    buf.add_str(s)
    buf.guess_segment_properties()
    hb.shape(font, buf)
    return [(pieces.get(name := font.glyph_to_string(g.codepoint), name), g.cluster, p.y_offset) for g, p in zip(buf.glyph_infos, buf.glyph_positions)]


def source(s):
    """Spell the input through normal text layout (protecting literal ties)."""
    # A quiet command before the tilde keeps it out of the text tie rule.
    quoted = {"\\": r"\textbackslash{}", "~": r"\noindent ~", "$": r"\$", "{": r"\{", "}": r"\}"}
    return "".join(quoted.get(c, c) for c in s)


def correct(s, expected):
    out, x, y = shape(s)[:3]
    if expected is None:
        return not y and [g for g, *_ in out] == [f"t_{ord(c):04X}" for c in s]
    return not y and (out, x, y) == shape(expected)[:3]


def chemistry():
    n = bad = 0

    def check(s, expected=None):
        nonlocal n, bad
        n += 1
        if not correct(s, expected):
            print("  BAD", s, "->", shape(s)[:3], "expected", expected or s)
            bad += 1

    for s, body in CASES.items():
        check("$" + ce(s) + "$", "${" + body + "}$")
    for s in UNSUPPORTED:
        check("$x+" + ce(s) + "+y$")
    for a, b in DELIMS:
        check(a + ce("H2O") + b, a + "{" + CASES["H2O"] + "}" + b)
        check(a + ce("1/2 O2") + b, a + "{" + CASES["1/2 O2"] + "}" + b)
        check(a + ce("H2O") + "+" + ce("NO_x") + b)
        water, tex = a + ce("H2O") + b, a + "{" + CASES["H2O"] + "}" + b
        broken = a + r"\ce{H" + b
        check(" ".join([water, broken, water]), " ".join([tex, source(broken), tex]))
        check(" ".join([broken, broken, water]), " ".join([source(broken), source(broken), tex]))
        styled = r" \textbf{a \ce{H2O} b}"
        check(broken + styled, source(broken) + styled)
    check(r"$\frac{\ce{H2O}}{\ce{Na+}}$", r"$\frac{{\mathrm{H}_2\mathrm{O}}}{{\mathrm{Na}{}^+}}$")
    for arg in (r"Hα\label{x}O", r"H{{{{{{{{X}}}}}}}}\label{x}", r"Hﬁ\label{x}O"):
        s = "$" + ce(arg) + "$"
        check(s, source(s))
    check(r"$\ce{H2O}$ﬁ", "${" + CASES["H2O"] + "}$ﬁ")
    for s, expanded in INNER:
        check(s, source(expanded))
    check(r"\newcommand{\chem}[1]{\ce{#1}}$\chem{H2O}$", "${" + CASES["H2O"] + "}$")
    check(r"\newcommand{\water}{\ce{H2O}}$\water$", "${" + CASES["H2O"] + "}$")
    check(r"\def\pair#1#2{\ce{#1} + \ce{#2}}$\pair{H2}{O2}$", r"$\ce{H2} + \ce{O2}$")
    check(r"\def\pair#1#2{#1+#2}$\pair{\ce{H2}}{\ce{O2}}$", r"$\ce{H2} + \ce{O2}$")
    # Outside math, \ce is a formula of its own.
    for s, body in CASES.items():
        check(ce(s), "${" + body + "}$")
        check("Mix " + ce(s) + ", then", "Mix ${" + body + "}$, then")
    for s in UNSUPPORTED:
        check("Mix " + ce(s) + ", then")
    h, tex = r"\ce{H2O}", "{" + CASES["H2O"] + "}"
    for a in ("$x$", r"\(x\)", "$$x$$", r"\[x\]", r"\begin{equation}x\end{equation}", r"$x+\ce{CO2}$", h):
        b = a.replace(h, f"${tex}$")
        check(f"{a} {h} {a}", f"{b} ${tex}$ {b}")
        check(f"{h}, {a}, {h}", f"${tex}$, {b}, ${tex}$")
    for a, b in DELIMS:
        check(f"{a}{h}+{h}+x{b} {h}", f"{a}{tex}+{tex}+x{b} ${tex}$")
    check(f"It costs $5 per {h} or $6 per {h}.", rf"It costs \$5 per ${tex}$ or \$6 per ${tex}$.")
    check(f"{h} for $5", rf"${tex}$ for \$5")
    check(rf"$K_{h}$", f"$K_{tex}$")
    check(rf"\newcommand{{\water}}{{{h}}}Pure \water, $\water$", f"Pure ${tex}$, ${tex}$")
    check(rf"{{{h}}}", rf"\{{${tex}$\}}")
    check(r"$\ce H2O$")
    check(r"$\ce {H2O}$", "${" + CASES["H2O"] + "}$")
    check(r"$\ce{H2O$ $x$", r"\$\textbackslash{}ce\{H2O\$ $x$")
    check(r"$\text{a \ce{H2O} b}$", r"$\text{a }{\mathrm{H}_2\mathrm{O}}\text{ b}$")
    check(r"\def\ce#1{#1}$\ce{x}$", "$x$")
    for style in ("textbf", "section"):
        check("\\" + style + r"{a \ce{H2O} b}", "\\" + style + r"{a }\ce{H2O}" + "\\" + style + "{ b}")
    for name in (r"\center", r"\cellcolor", r"\cefoo"):
        n += 1
        if [c for _, c, _ in drawn(name)] != list(range(len(name))):
            print("  BAD command clusters", name)
            bad += 1
    # Even transient marks cost work. The borrowed macro cursors
    # should never appear on a line without macros or chemistry.
    for s in ("Plain text with spaces", r"\center \cefoo \cellcolor{red}", r"$\alpha + \frac12$"):
        n += 1
        buf = hb.Buffer()
        buf.add_str(s)
        buf.guess_segment_properties()
        seen = set()

        def trace(message):
            if message.startswith("end lookup"):
                seen.update(g.codepoint for g in buf.glyph_infos)
            return True

        buf.set_message_func(trace)
        hb.shape(font, buf)
        if any(font.glyph_to_string(g).startswith(("zV1_", "zV2_")) for g in seen):
            print("  BAD chemistry mark", s)
            bad += 1
    for x in REFUSED + [ce(r"A$X$ \textbf{a \ce{Y}\,Z} b")]:
        check("$" + x + "$", source("$" + x + "$"))
        for style in (r"\textbf", r"\section"):
            check(style + "{a " + x + " b}", style + "{a }" + source(x) + style + "{ b}")
    for spaces in (2, 3, 5, 16):
        check(r"$\ce" + " " * spaces + "{H2O}$", "$" + ce("H2O") + "$")
    for a, b in DELIMS:
        for body in (ce("H2O"), r"\frac{\ce{CO2}}{\ce{H2}}", r"\text{a \ce{H2O} b}"):
            good = a + body + b
            for suffix in ("", "\\"):
                broken = a + r"\ce{H" + suffix + b
                for separator in (" ", ", ", ". ", "? "):
                    check(broken + separator + good, source(broken) + separator + good)
    # Everything printable must be protected, even letters and escapes
    # inside a refused argument. Balance the two structural braces.
    for i in font.face.unicodes:
        c = chr(i)
        arg = {"{": "{q}", "}": "{q}", "\\": r"\,"}.get(c, c)
        s = ce("H" + arg + r"\,O")
        check("$" + s + "$", source("$" + s + "$"))
        for style in (r"\textbf", r"\section"):
            check(style + "{a " + s + " b}", style + "{a }" + source(s) + style + "{ b}")
    for arrow, heads in [("->", ["ar_r"]), ("<-", ["ar_l"]), ("<->", ["ar_l", "ar_r"])]:
        s = "$" + ce("A " + arrow + "[Pt][{low heat}] B") + "$"
        n += 1
        if [(g, y) for g, _, y in drawn(s) if g.startswith("ar_")] != [(h, 250) for h in heads]:
            print("  BAD arrowheads", s)
            bad += 1
        check(s[:-1], r"\$" + s[1:-1])  # without its dollar it is chemistry in text
    s = r"$\ce{2H2 + O2 -> 2 H2O}$"
    for i in range(1, len(s) - 1):
        check(s[:i])
    check(s, "${" + CASES["2H2 + O2 -> 2 H2O"] + "}$")
    check(s[:-1], r"\$" + s[1:-1])  # Backspace
    check(s[:-2])
    # At 2^20 font units the last width no longer fits. The same
    # drawings must switch from hanging marks to cursive positioning.
    for count, hanging in [(100, True), (240, False)]:
        src = " -> ".join(["2H2O"] * count)
        tex = r"\longrightarrow ".join([CASES["2H2O"]] * count)
        s = "$" + ce(src) + "$"
        check(s, "$" + "{" + tex + "}$")
        n += 1
        if any(g.startswith("pay_") for g, _, _ in drawn(s)) != hanging:
            print("  BAD width fallback", count)
            bad += 1
    print(f"chemistry: {n - bad}/{n}")
    return bad


def random_chemistry(seed=777123, count=150):
    """Generate source and ordinary TeX together. Reduce bad reactions by
    deleting whole species, preserving both the grammar and the oracle."""
    rnd = random.Random(seed)
    choose = rnd.choice
    separators = [(" + ", "+"), (" -> ", r"\longrightarrow "), (" <- ", r"\longleftarrow "),
                  (" <-> ", r"\longleftrightarrow "), (" <=> ", r"\rightleftharpoons "),
                  (" ->[Pt] ", r"\xrightarrow{\mathrm{Pt}}"), (" * ", r"\cdot "), (" . ", r"\cdot "),
                  (" ->[Pt][X] ", labeled(r"\mathrm{Pt}", r"\mathrm{X}"))]
    coeffs = [("", ""), ("2", r"2\,"), ("0.5 ", r"0.5\,"), ("1/2", r"\frac{1}{2}\,")]

    def species():
        name = choose(["C", "U", "Na", "He", "Cl", "Th"])
        m, z = (str(rnd.randrange(1, n)) for n in (300, 100))
        braces = lambda x: choose([x, "{" + x + "}"])
        coeff, tex = choose(coeffs)
        mode = rnd.randrange(6)
        if mode == 0:
            return coeff + "^{" + m + "_" + z + "}" + name, None
        if mode == 1:
            return choose([("H2O", CASES["H2O"]), ("2e-", r"2\,\mathrm{e}{}^-"), ("Ca(OH)2", CASES["Ca(OH)2"])])
        both = mode > 2
        src = coeff + "^" + braces(m) + ("_" + braces(z) if both else "") + name
        tex += "{}^{" + (r"\enspace " * (len(z) - len(m)) if both else "") + m + "}"
        if both:
            tex += "_{" + r"\enspace " * (len(m) - len(z)) + z + "}"
        suffix, expansion = choose([("", ""), ("2+", "_2{}^+"), ("^2-", "{}^{2-}"), ("^{3+}", "{}^{3+}"),
                                    (" (aq)", r"\,(\mathrm{aq})"), ("(s)", r"(\mathrm{s})")])
        return src + suffix, tex + r"\mathrm{" + name + "}" + expansion

    def pair(parts):
        def join(j):
            return "".join((sep[j] if i else "") + atom[j] for i, (sep, atom) in enumerate(parts))
        ok = all(atom[1] is not None for _, atom in parts)
        return a + ce(join(0)) + b, a + "{" + join(1) + "}" + b if ok else None

    print(f"chemistry random seed {seed}", flush=True)
    for i in range(count):
        a, b = choose(DELIMS)
        parts = [(choose(separators), species()) for _ in range(rnd.randint(2, 4))]
        if not correct(*pair(parts)):
            for j in reversed(range(len(parts))):
                less = parts[:j] + parts[j+1:]
                if less and not correct(*pair(less)):
                    parts = less
            source, expected = pair(parts)
            print(f"  BAD at {i}, reduced to {source}, expected {expected or 'source'}")
            return 1
    print(f"chemistry random: {count}/{count}")
    return 0


def recovery(base=None, seed=121230, count=200):
    """Compare the runs on either side of a bad command, clusters included.
    Pass the unmodified font to exercise its normal command and style lexer."""
    def run(f, s, start, stop):
        b = hb.Buffer()
        b.add_str(s)
        b.guess_segment_properties()
        hb.shape(f, b)
        names = pieces if f is font else reference_pieces
        return [(names.get(name := f.glyph_to_string(g.codepoint), name), g.cluster, p.x_advance, p.y_advance, p.x_offset, p.y_offset)
                for g, p in zip(b.glyph_infos, b.glyph_positions)
                if g.cluster < start or g.cluster >= stop]

    reference = hb.Font(hb.Face(hb.Blob.from_file_path(base))) if base else font

    if base:
        import json
        from pathlib import Path
        reference_pieces = json.loads(Path(base).with_name("pieces.json").read_text())

    def matches(left, bad, right, ref=reference):
        # Replace just the bad span, keeping cluster numbers and the
        # neighbouring spaces that determine dollar direction.
        start = len(left) + 1
        stop = start + len(bad)
        def line(body):
            return left + " " + body + " " + right
        return run(font, line(bad), start, stop) == run(ref, line("x" * len(bad)), start, stop)

    def formula(ds, body):
        return ds[0] + body + ds[1]

    rnd = random.Random(seed)
    choose = rnd.choice
    good = [formula(ds, body) for ds in DELIMS for body in GOOD] + TEXT
    print(f"chemistry recovery seed {seed}", flush=True)
    cases = [(r"$\alpha$", formula(ds, r"\ce{H"), cmd) for ds in DELIMS for cmd in good]
    cases += [(r"\textbf{a}", formula(ds, bad), r"$\frac12$") for ds in DELIMS for bad in BROKEN]
    cases += [(r"$\alpha$", r"$\ce{H", "$" + cmd + "$") for cmd in GOOD]
    for _ in range(count):
        damaged = choose(BROKEN)
        if rnd.randrange(2):
            s = ce(choose(list(CASES)))
            damaged = s[:rnd.randrange(3, len(s))]
        cases.append((choose(good), formula(choose(DELIMS), damaged), choose(good)))
    # When a second command follows, compare to the same font on a
    # line without the damaged first one. Include invisible padding.
    for follow in (r"\ce{$\ce{}}", r"\ce{\ce{$}}", r"\ce{\ce{}}$", r"\ce{$\ce{", r"\ce{H$, $\ce{H$"):
        right = follow + r", $\ce{H2O}$"
        if not matches(r"$\alpha$", r"$\ce{H$,", right, font):
            print("  BAD recovered command", right)
            return 1
    for i, (left, bad, right) in enumerate(cases):
        if not matches(left, bad, right):
            # Keep both math delimiters and the command during reduction.
            a, b = max(((a, b) for a, b in DELIMS if bad.startswith(a) and bad.endswith(b)), key=lambda d: len(d[0]))
            for j in reversed(range(len(a) + 3, len(bad) - len(b))):
                less = bad[:j] + bad[j+1:]
                if not matches(left, less, right):
                    bad = less
            print(f"  BAD at {i}, reduced to {left} {bad} {right}")
            return 1
    print(f"chemistry recovery: {len(cases)}/{len(cases)}")
    return 0


if __name__ == "__main__":
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 777123
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 150
    base = sys.argv[3] if len(sys.argv) > 3 else None
    raise SystemExit(bool(chemistry() + random_chemistry(seed, count) + recovery(base, seed, count)))
