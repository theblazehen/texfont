"""Randomised checks of the built font through HarfBuzz."""
import os
import random
import re
from shape import shape, font
from test_chem import chemistry, random_chemistry, recovery

ADV = {}


def adv(g):
    if g not in ADV:
        ADV[g] = font.get_glyph_h_advance(font.get_glyph_from_name(g))
    return ADV[g]


R = random.Random(7)
def cells(d):
    rows, cols = R.randint(1, 3), R.randint(1, 3)
    return r" \\ ".join(" & ".join(gen(d-1).strip() for _ in range(cols - (R.random() < .2 and cols > 1))) for _ in range(rows))


ATOMS = ["x", "y", "a", "f", "V", "1", "42", r"\alpha", r"\Gamma", "+", "-", "=", r"\le", ",", "(", ")", r"\sin", r"\int", r"\cdots", r"\mathbb{R}", r"\text{if }", "'", r"\,", r"\!", r"\bigl(", r"\Big|", r"\bm\alpha", r"\not\in", r"\|", r"\mathsf{A}", r"{\rm d}", r"\sqrt[3]{x}", r"\bmod"]


def gen(d):
    out = []
    for _ in range(R.randint(1, 4)):
        k = R.random()
        if d == 0 or k < 0.5:
            out.append(R.choice(ATOMS))
        elif k < 0.62:
            out.append(r"\frac{%s}{%s}" % (gen(d-1), gen(d-1)))
        elif k < 0.68:
            out.append(r"\sqrt{%s}" % gen(d-1))
        elif k < 0.74:
            out.append(r"\left%s %s\right%s" % (R.choice("([|."), gen(d-1), R.choice(")]|.")))
        elif k < 0.8:
            out.append(r"\sum" + R.choice(["_{%s}^{%s}", "^{%s}_{%s}"]) % (gen(d-1), gen(d-1)))
        elif k < 0.84:
            out.append(r"\lim_{%s}" % gen(d-1))
        elif k < 0.88:
            out.append(r"\binom{%s}{%s}" % (gen(d-1), gen(d-1)))
        elif k < 0.895 and d > 1:
            env = R.choice(["matrix", "pmatrix", "bmatrix", "cases", "aligned", "smallmatrix"])
            out.append(r"\begin{%s} %s \end{%s}" % (env, cells(d), env))
        elif k < 0.92:
            out.append(R.choice([r"\hat", r"\widehat", r"\underline", r"\overline", r"\mathbf", r"\operatorname", r"\norm", r"\pmod", r"\xrightarrow", r"\mathrel"]) + "{%s}" % gen(d-1))
        elif k < 0.94:
            out.append(R.choice([r"\dfrac", r"\tfrac", r"\overset", r"\underset", r"\stackrel"]) + "{%s}{%s}" % (gen(d-1), gen(d-1)))
        else:
            out.append("z" + R.choice(["_{%s}", "^{%s}", "_{%s}^{%s}", "^{%s}_{%s}"]).replace("%s", "\0").replace("\0", gen(d-1), 1).replace("\0", gen(d-1)))
        out.append(" ")
    return "".join(out)


def box_error(f, q):
    """\\overline's rule is as long as the font thinks the box is; the pen is
    where the box really ends."""
    out, x, y, _, _ = shape(q + r"\overline{" + f + "}" + q)
    last = [o for o in out if o[0].startswith("bar")]
    got = last[-1][1] + adv(last[-1][0]) if last else 0
    if x > 40000 or x <= 0:
        return None
    return (y, got - x) if y or got != x or any(g.startswith("t_") for g, *_ in out) else None


def groups(s):
    """(start, end) of every balanced {...} in s."""
    st, out = [], []
    for i, c in enumerate(s):
        if c == "{":
            st.append(i)
        elif c == "}" and st:
            out.append((st.pop(), i))
    return out


def well_formed(c):
    """Environments match up, and no & or \\\\ is outside of one."""
    open_ = []
    for m in re.finditer(r"\\(begin|end)\{(\w+)\}|&|\\\\ ", c):
        if m[1] == "begin" and len(m[2]) > 1:
            open_.append(m[2])
        elif not open_ or m[1] and m[2] != open_.pop():
            return False
    return not open_


def shrink(f, q):
    """Smallest formula still failing: replace arguments by x, drop pieces."""
    again = True
    while again:
        again = False
        cands = [f[:a+1] + "x" + f[b:] for a, b in groups(f) if f[a+1:b] != "x"] + [f[a+1:b] for a, b in groups(f)]
        parts, depth, cur = [], 0, ""
        for c in f:  # top-level pieces
            depth += (c == "{") - (c == "}")
            cur += c
            if c == " " and depth == 0:
                parts.append(cur)
                cur = ""
        cands += ["".join(parts[:i] + parts[i+1:]) + cur for i in range(len(parts)) if len(parts) > 1]
        for a, b in groups(f):  # pieces inside arguments
            inner = f[a+1:b].split(" ")
            cands += [f[:a+1] + " ".join(inner[:i] + inner[i+1:]) + f[b:] for i in range(len(inner)) if len(inner) > 1]
        for c in sorted(set(cands), key=len):
            if len(c) < len(f) and well_formed(c) and c.count("{") == c.count("}") and c.count("left") == 2 * c.count("right") - c.count("right") and box_error(c, q):
                f, again = c, True
                break
    return f


def measured_width():
    bad, n, small = 0, 1500, set()
    for _ in range(n):
        q = R.choice(["$", "$$"])
        f = gen(R.randint(0, 4))
        if box_error(f, q):
            bad += 1
            if len(small) < 12 and bad < 40:
                s = shrink(f, q)
                small.add((len(s), s, q, box_error(s, q)))
    for s in sorted(small):
        print("  BAD", *s[1:])
    print(f"box sizes: {n - bad}/{n}")
    return bad


def typing():
    """Every prefix of a formula shapes, ends on the baseline, and shows its source until closed."""
    bad = n = 0
    for _ in range(150):
        s = "Let $x" + gen(3).strip() + "$ be"
        close = s.rindex("$")
        for i in range(1, len(s) + 1):
            n += 1
            out, x, y, _, _ = shape(s[:i])
            typeset = any(g.startswith("g") and g[2] == "_" for g, *_ in out)
            if y != 0 or typeset != (i > close):
                bad += 1
                if typeset != (i > close):
                    print("  BAD", repr(s[:i]), y, typeset)
    print(f"typing: {n - bad}/{n}")
    return bad


def plain():
    """Text without formulas is left alone."""
    bad = 0
    for s in ["costs $5 and $6 today", r"C:\Users\foo", "a_b^c {x}", r"\alpha beta", "$$", "$", "} $x", r"5 \frac{1}{2}", "snake_case_name"]:
        out, x, y, _, _ = shape(s)
        want = "".join(c for c in s)
        got = "".join(chr(int(g[2:], 16)) if g.startswith("t_") else "?" for g, *_ in out)
        if got != want:
            bad += 1
            print("  BAD", s, "->", got)
    for s, want in {r"50\% \& \$5 a\_b": "50% & $5 a_b", r"na\"{\i}ve \'etude \c{c}a": "naïve étude ça", r"\o re \ss{}x": "øre ßx", r"Fig.~\ref{fig:a_1}, ~/x a~": "Fig.\xa0\ufb01g:a_1, ~/x a~",
                    r"see \cite{k_1,b} or \eqref{e}": "see [k_1,b] or (e)", r"a\label{eq:x y} b": "a b", r"a\label{eq:x": r"a\label{eq:x", r"\noindent Hi\ldots\ ok": "Hi… ok",
                    r"\item one": "• one", r"\begin{itemize}": "", r"\looseness=-1": ""}.items():
        got = "".join(chr(int(g[2:], 16)) if g.startswith("t_") else "" if g == "nul" else "?" for g, *_ in shape(s)[0])
        if got != want:
            bad += 1
            print("  BAD", s, "->", got)
    print("plain text:", "ok" if not bad else f"{bad} bad")
    return bad


MACROS = [
    (r"\newcommand{\R}{\mathbb{R}}", r"Let $x \in \R^n$ and $f:\R\to\R$.", r"Let $x \in \mathbb{R}^n$ and $f:\mathbb{R}\to\mathbb{R}$."),
    (r"\newcommand{\norm}[1]{\left\| #1 \right\|}", r"$\norm{\frac{a}{b}}_2 \le \norm{x}$", r"$\left\| \frac{a}{b} \right\|_2 \le \left\| x \right\|$"),
    (r"\def\ip#1#2{\langle #1,#2\rangle}\newcommand{\v}[1]{\mathbf{#1}}", r"$\ip{\v x}{\v{y}}$", r"$\langle \mathbf{x},\mathbf{y}\rangle$"),
    (r"\DeclareMathOperator*{\argmin}{arg\,min}", r"$$\argmin_{x} f(x)$$", r"$$\operatorname*{arg\,min}_{x} f(x)$$"),
    (r"\newcommand{\p}[2]{\frac{\partial #1}{\partial #2}} \newcommand{\E}{\mathbb{E}} \newcommand{\e}{\varepsilon}",
     r"$$\p{}{\e}\E[\p{f}{x}] = \p uv$$", r"$$\frac{\partial }{\partial \varepsilon}\mathbb{E}[\frac{\partial f}{\partial x}] = \frac{\partial u}{\partial v}$$"),
    ("", r"$$\sum_{\substack{i<n\\j<m}}a_{ij}+x_{\substack {a\\b}}$$", r"$$\sum_{\begin{substack}i<n\\j<m\end{substack}}a_{ij}+x_{\begin{substack}a\\b\end{substack}}$$"),
    ("", r"$$\sum_{\substack{x_{ij}\in\mathbb{R}\\\sqrt{y_{a_{b}}}\le\frac{1}{2}}}\frac{c}{d}$$",
     r"$$\sum_{\begin{substack}x_{ij}\in\mathbb{R}\\\sqrt{y_{a_{b}}}\le\frac{1}{2}\end{substack}}\frac{c}{d}$$"),
    (r"\newcommand{\st}[2]{\substack{#1\\#2}}", r"$$\sum_{\st{i}{j}}x$$", r"$$\sum_{\begin{substack}i\\j\end{substack}}x$$"),
]


def macros():
    """A definition and its uses draw what the expanded text draws."""
    bad = 0
    for defs, use, want in MACROS:
        a, b = shape(defs + use), shape(want)
        if a[:3] != b[:3]:
            bad += 1
            print("  BAD", defs + use, "\n   ", a[:3], "\n   ", b[:3])
    print(f"macros: {len(MACROS) - bad}/{len(MACROS)}")
    return bad


def budget():
    """HarfBuzz gives up on a line that takes too much work, and charges long
    distances. This one takes 94% of what it allows."""
    s = r"\def\b#1{" + "#1" * 40 + "}$" + r"\b{{\begin{aligned}x&y\end{aligned}}}" * 4 + "$xxx"
    try:
        got = shape(s)[3]
    except MemoryError:
        got = "out of budget"
    want = 2257 if os.environ.get("TEXFONT") == "sans" else 2258  # glyphs
    print("budget:", "ok" if got == want else f"BAD, {got}")
    return got != want


def speed():
    for n in (1, 10, 40):
        s = r"Consider $x=\frac{-b\pm\sqrt{b^2-4ac}}{2a}$ and $\sum_{i=0}^n x_i^2$ in this line. " * n
        shape(s)
        out = [shape(s) for _ in range(5)]
        print(f"speed: {len(s)} chars, {min(o[4] for o in out)*1000:.1f} ms, final y {out[0][2]}")


if __name__ == "__main__":
    raise SystemExit(bool(sum([measured_width(), typing(), plain(), macros(), budget(), chemistry(), random_chemistry(), recovery(), speed() or 0])))
