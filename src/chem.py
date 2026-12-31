"""A small, reversible lexer for mhchem's \\ce{...}.

Each state remembers its spelling. Only when the whole argument, including
its brackets, has been accepted can it become math. Even then the usual
delimiter and depth checks still have to succeed.
"""
import itertools
import string


def cursors(e):
    # Every macro pass returns all these argument cursors to zx.
    return (g for g in e.order if g.startswith(("zV1_", "zV2_")) and e.kind[g] == 3)


def guard(e, m, allm, hidden, call, back, robust):
    r"""mhchem sees a call inside its argument as a command, not as the
    letters of its expansion. Check before the macro boundaries disappear.
    A wrapper such as \newcommand{\chem}[1]{\ce{#1}} is different: #1 is
    already substituted, with a boundary on either side of the argument.
    """
    spare = cursors(e)
    bad, blank, gap, opened, left, right, first, last, other = (next(spare) for _ in range(9))
    op, cl, sp, end = m["o"], m["c"], m["20"], m["p"]
    # Apart from the boundary itself, copy only the alphabet that could
    # form a valid reaction. One level of braces covers indices and labels.
    chars = {m[f"{ord(c):X}"]: next(spare) for c in string.ascii_letters + string.digits + r"+-*/.()[]^_ <>=#\$"}
    close = e.nested_ctx([([left], {cl: right}, [])], see={opened, right}, tag="chemical group")
    prefix = {op: opened, sp: blank, end: gap}
    inside = {opened, first, last, other, left, right, *chars.values()}
    letters = {g for g, k in e.kind.items() if k == 2}
    e.ctx([([m["5C"], m["63"], m["65"]], prefix, []), ([{blank, gap}], prefix, []),
           ([opened], {end: first}, []), ([inside], {end: last}, [cl]),
           ([inside], {end: other}, []), ([inside], {call: other}, []), ([inside], {cl: close}, []),
           ([inside], {op: left, **chars}, [])], see=letters, tag="chemical argument")
    refuse = {opened: [opened, bad]}
    e.ctx([([], {opened: None}, [first, last, cl]), ([], refuse, [first]),
           ([], refuse, [last]), ([], refuse, [other])], tag="chemical calls")
    back.update({v: back[k] for k, v in chars.items()})
    back.update({opened: back[op], left: back[op], right: back[cl], blank: back[sp],
                 gap: back[end], first: back[end], last: back[end], other: back[end]})
    return bad


def transitions(rules):
    # Split overlapping sets into disjoint classes so that the entire
    # state machine fits in a pair of class-based context subtables.
    def classes(sets):
        groups = {}
        for g in sorted(set().union(*sets)):
            key = tuple(i for i, group in enumerate(sets) if g in group)
            groups.setdefault(key, set()).add(g)
        return [[group for key, group in groups.items() if i in key] for i in range(len(sets))]

    states = classes([back[0] for back, _, _ in rules])
    inputs = classes([m for _, m, _ in rules])
    return [([prev], {g: m[g] for g in sorted(chars)}, ahead)
            for i, (_, m, ahead) in enumerate(rules)
            for prev in states[i] for chars in inputs[i]]


class Quote:
    """Keep chemistry invisible to the command and text style scans. Even
    unsupported punctuation must stay quoted until the closing brace.
    """
    def __init__(self, e, bad, t, escapes, unicode):
        # The temporary letters of guard() have been restored. Only
        # its refusal mark can still occur.
        free = cursors(e)
        assert next(free) == bad
        self.bad = bad
        self.names = {}

        def mark(name):
            assert name not in self.names
            self.names[name] = next(free)
            return self.names[name]

        self.mark = mark
        direct, spaced = mark("ce_begin"), mark("ce_spaced")
        self.direct, self.spaced = direct, spaced
        self.words = {direct: r"\ce{", spaced: "{"}
        self.prefixes = {tuple(map(t, r"\ce{")): direct}
        # Keep a trailing space with a refused command. Otherwise a
        # following dollar would be read as money instead of a closer.
        self.bare, self.blank = mark("ce_bare"), mark("ce_blank")
        self.prefixes[tuple(map(t, r"\ce "))] = self.bare
        self.end, self.fail = mark("ce_end"), mark("ce_fail")
        begin = set(self.words)
        letters = string.ascii_letters
        other = string.digits + string.punctuation + " "
        raw = self.raw = {c: mark(f"ce_q{ord(c)}") for c in letters + other}
        # Preserve the lexer tokens, including escaped braces (which
        # don't change depth) and the four two-character delimiters.
        escaped = {g: mark(f"ce_esc{ord(c)}") for c, g in escapes.items()}
        raw.update({"\\" + c: escaped[g] for c, g in escapes.items()})

        # The non-ASCII characters already have distinct math marks.
        # Borrow them until the chemistry pass, before tokenisation.
        # Never try a lookup on precomposed text ligatures. Doing so
        # changes HarfBuzz's unsafe-to-concat flag even on a lone ﬁ.
        self.ligatures = {e.base(t(chr(i))) for i in range(0xFB00, 0xFB05)}
        opaque = self.opaque = self.ligatures | {".notdef"}
        self.unquote = {g: c for c, g in unicode.items()}
        assert len(self.unquote) == len(unicode)

        # Only the two braces need the depth. Their nested lookup sees
        # previous braces, while the caller sees consecutive characters.
        stack = []
        self.braces = {}
        prev, last = begin, self.end
        child = raw[r"\ce"] = mark("ce_nested")
        for d in range(9):
            left, right = mark(f"ce_open{d}"), mark(f"ce_close{d}")
            self.braces[left], self.braces[right] = raw["{"], raw["}"]
            braces = {t("{"): left, t("}"): last, direct: [child, left], self.bare: [child, raw[" "]]}
            stack += [([prev | {right}], braces, []), ([prev | {right}, opaque], braces, [])]
            prev, last = {left}, right
        brace = e.nested_ctx(stack, base=True, see={self.end}, tag="chemical braces")
        # Always quote to the matching brace, even across several
        # embedded math spans. Only an unclosed argument needs recovery.
        quoted = begin | set(raw.values()) | set(self.braces) | set(self.unquote)
        self.rules = [([quoted], {t(c): raw[c] for c in group}, [])
                      for group in (letters, [c for c in other if c not in "{} "], " ")]
        self.rules += [([quoted], {direct: brace, self.bare: brace}, []),
                       ([{self.bare, self.blank}], {t(" "): self.blank}, []),
                       ([{self.bare, self.blank}], {t("{"): spaced}, []),
                       ([quoted], unicode, []),
                       ([quoted], escaped, []),
                       ([quoted], {t("{"): brace}, []), ([quoted], {t("}"): brace}, [])]
        self.rules += [([quoted, opaque], m, []) for b, m, _ in self.rules if b == [quoted]]
        # A bare \ce invalidates math, but must never consume the start of \center.
        nonletters = set(escapes.values()) | set(map(t, other.rstrip())) | set(unicode) | opaque
        self.rules.append(([], {t("\\"): [self.fail, t("\\")]}, [t("c"), t("e"), nonletters]))
        self.restore = {raw[c]: t(c) for c in letters + other} | {g: c for c, g in escaped.items()} | self.unquote

    def recover(self, e, command, letters):
        """A dollar can be part of unsupported syntax, e.g. ->[$x$].
        If no brace closed the argument, return it and the rest of the
        line before command recognition, including the letter class of
        each control word and the original escaped punctuation.
        """
        tag = "chemical recovery"
        mark = self.mark
        raw, begin = self.raw, set(self.words)
        self.missing = {g: mark(g + "_missing") for g in self.words}
        self.prefix = mark("ce_prefix")
        # A second command inside the quote is just three characters.
        # Keep it together for the case where we have to resume there.
        child, prefix = raw[r"\ce"], mark("ce_again")
        self.restore[child] = [self.restore[raw["\\"]], *(letters[self.restore[raw[c]]] for c in "ce")]
        resume = mark("ce_resume")
        word = {raw[c]: letters[self.restore[raw[c]]] for c in string.ascii_letters}
        delimiters = {raw[s]: [resume, self.restore[raw[s]]] for s in ("$", r"\(", r"\)", r"\[", r"\]")}
        # A partial control word may end at its backslash. Split it off
        # the closer only for recovery, never inside a complete argument.
        delimiters[raw[r"\$"]] = [raw["\\"], resume, self.restore[raw["$"]]]
        pairs = {}
        for ch in ")]":
            g = raw["\\\\" + ch] = mark(f"ce_pair{ord(ch)}")
            pairs[raw[r"\\"], raw[ch]] = g
            self.restore[g] = [self.restore[raw[r"\\"]], self.restore[raw[ch]]]
            delimiters[g] = [raw["\\"], resume, self.restore[raw["\\" + ch]]]
        # A visible ligature in a quoted run would end an enclosing
        # text style. Start its substitution on a private mark, so a
        # ligature outside chemistry never even starts a match.
        shield = mark("ce_shield")
        quoted = begin | set(raw.values()) | set(self.unquote) | set(self.braces)
        e.ctx([([], {g: [self.braces.get(g, g), shield] for g in quoted}, [self.opaque]),
               ([], self.braces, [])], see={self.end}, base=True, tag=tag)
        for i, g in enumerate(sorted(self.opaque)):
            q = pairs[shield, g] = mark(f"ce_opaque{i}")
            self.restore[q] = self.unquote[q] = g
        e.liga(pairs, tag)
        missing = set(self.missing.values())
        # From the first delimiter in an unfinished argument the text
        # will go back to the ordinary command scan. First find any
        # further chemical arguments in that text, including in groups
        # such as \frac{\ce{...}}{...}. Walk only the quoted braces.
        left, right = raw["{"], raw["}"]
        opened = mark("ce_reopen")
        self.braces[opened] = self.spaced
        # A nested command must not hide the preceding brace from the
        # stack. Restore its spelling before the next recovery pass.
        nested = mark("ce_inner")
        self.braces[nested] = child
        # Mark intervening spaces only at a command prefix.
        e.ctx([([{child, self.blank}], {raw[" "]: self.blank}, [])], see=set(raw.values()), tag=tag)
        outside = {resume, self.end}
        stack = [([outside], {child: prefix}, [left]),
                 ([outside], {left: self.restore[left], right: self.restore[right]}, []),
                 ([prefix], {left: opened}, [])]
        self.again = prefix
        prev, last = {opened}, self.end
        for d in range(9):
            lo, hi = self.names[f"ce_open{d}"], self.names[f"ce_close{d}"]
            stack.append(([prev | {hi}], {left: lo, right: last, child: nested}, []))
            prev, last = {lo}, hi
        # Check the matching end without seeing the embedded delimiters.
        balanced = e.nested_ctx([([], dict.fromkeys(begin, None), [self.end]),
                                 ([], self.missing, [])], tag=tag)
        first = len(e.main)
        e.ctx([([], {self.bare: self.prefix}, [self.spaced]),
               ([], dict.fromkeys(begin, balanced), []),
               ([missing], delimiters, [])], see={self.end, resume}, tag=tag)
        e.ctx([(b, {g: v}, a) for b, m, a in stack for g, v in m.items()], see=begin | missing, tag=tag)
        e.simple(self.braces, tag)
        # One pass per unfinished argument with another command after it.
        for _ in range(3):
            for i in range(first, first + 3):
                e.again(i)
        e.again(first)
        # Disjoint character classes share one nested subtable.
        other = {g: c for g, c in self.restore.items() if g not in word and g not in self.unquote}
        restore = e.nested_ctx([([command], word, []), ([], {g: self.restore[g] for g in word}, []),
                                ([], other, []), ([], self.unquote, [])], base=True, tag=tag)
        e.ctx([([outside], dict.fromkeys(self.restore, restore), [])], see=begin | missing, tag=tag)


def install(e, t, cmd, quote, roman, alphabet, symbols):
    tag = "chemistry"
    mark = quote.mark
    digits, upper, lower = string.digits, string.ascii_uppercase, string.ascii_lowercase
    prefixes, end, fail, raw = quote.words, quote.end, quote.fail, quote.raw
    begin = set(prefixes)
    arrows = {"->": "longrightarrow", "<-": "longleftarrow", "<->": "longleftrightarrow", "<=>": "rightleftharpoons"}
    states = ["(aq)", "(s)", "(l)", "(g)"]
    neutrons = ["^" + m + "_" + z + "n" for m in ("1", "{1}") for z in ("0", "{0}")]
    delta = [r"\Delta", r"$\Delta$"]
    words = [*delta, r"\text{", *arrows, *states, "^{", "_{", "(^)", "(v)", *neutrons, *[a + "[" for a in arrows]]
    for i, w in enumerate(words):
        raw[w] = mark(f"ce_w{i}")
    # Rejoin the prefix of a recovered command that had no spaces. Its
    # fallback must have the same cluster and padding as a direct one.
    direct = quote.direct
    recovered = {(quote.again, quote.spaced): direct,
                 (quote.again, quote.missing[quote.spaced]): quote.missing[direct]}
    e.liga({tuple(raw[c] for c in w): raw[w] for w in words} | recovered, tag)
    spell = {g: list(map(t, w)) for w, g in raw.items()}
    spell[quote.blank] = t(" ")
    spell[raw["~"]] = ["nul", t("~")]  # protect rejected input from the text tie rule

    # Each transition consumes one quoted token. If none matches the chain
    # stops, leaving the closing brace unreachable.
    rules, source, output = [], {}, {}

    def state(name, words, render=lambda w: []):
        result = {}
        for w in words:
            g = mark(f"ce_{name}_{len(result)}")
            source[g], output[g] = w or "}", render(w)
            result[raw[w] if w else end] = g
        return result

    def marker(name, tokens=None):
        g = mark("ce_" + name)
        source[g], output[g] = "", ["M_nul"] if tokens is None else tokens
        return g

    def read(prev, mapping, *ahead):
        rules.append(([prev], mapping, [{raw[w] if w else end for w in a} for a in ahead]))

    def after(*maps):
        return {g for m in maps for g in m.values()}

    def atom(c):
        return "M_" + (roman[c] if c.isalpha() else "n" + c if c.isdigit() else f"s{ord(c):02X}")

    def symbol(name):
        return "M_" + symbols[name]

    thin = "M_sp_" + cmd(",")
    single = lambda c: [atom(c)]
    letters = state("el", upper, single)
    tail = state("tail", lower, single)
    opening, closing = state("left", "([", single), state("right", ")]", single)
    sub, coeff = state("sub", digits, single), state("coeff", digits, single)
    point = state("point", ".", single)
    slash = state("slash", "/", lambda w: ["ie", "ib"])
    fraction = state("fraction", digits, single)
    electron = state("electron", "e", single)
    neutron = state("neutron", neutrons, lambda w: ["ib", "ie", "M_sup", "ib", atom("1"), "ie",
                                                    "M_sub", "ib", atom("0"), "ie", atom("n")])
    negative = state("negative", "-", single)
    phase = state("phase", states, lambda w: list(map(atom, w)))
    charge = state("sign", "+-", single)
    power = state("power", ["^"])
    magnitude = state("mag", digits, single)
    braced = state("braced", ["^{"])
    value = state("value", digits, single)
    sign = state("unit", "+-", single)
    close = state("close", "}")
    # Whitespace at the start of a species, after its coefficient, and
    # after the species itself has three different sets of successors.
    blank, gap, sep = (state(n, " ") for n in ("blank", "gap", "sep"))
    join = state("join", "+-", single)
    bond = state("bond", "-=#", lambda w: ["M_ar_mathord", "ib", symbol("equiv") if w == "#" else atom(w), "ie"])
    dot = state("dot", "*.", lambda w: [symbol("cdot")])
    gas = state("gas", ["^", "v", "(^)", "(v)"], lambda w: [thin, "M_ar_mathord", "ib", symbol("uparrow" if "^" in w else "downarrow"), "ie"])
    minus = state("minus", "-", lambda w: ["M_sp_" + cmd(":"), atom(w), "M_sp_" + cmd(":")])
    arrow = state("arrow", arrows, lambda w: [symbol(arrows[w])])
    finish = state("finish", [""])
    start = begin | after(blank, arrow, join, dot)
    elements = after(letters, tail, closing)
    # Explicit indices use the same subscript runs, with a separate
    # state inside braces. Don't merge H_{2}3 into H_{23}.
    index = state("index", ["_", "_{"])
    group_sub = state("group_sub", digits, single)
    sub_end = state("sub_end", "}")
    read(elements, index)
    read({index[raw["_"]]}, sub)
    read({index[raw["_{"]]} | after(group_sub), group_sub)
    read(after(group_sub), sub_end)
    nucleus = elements | after(sub, sub_end)
    charged = after(charge, close, magnitude, negative)
    complete = nucleus | charged | after(phase, gas, neutron)
    number = after(coeff, fraction)
    species = start | number | after(gap)
    read(start, coeff | blank)
    read(after(coeff), coeff | point | slash)
    read(after(point, slash, fraction), fraction)
    read(number | after(gap), gap)
    read(species, electron, "-")
    read(species, neutron)
    read(after(electron), negative)  # e-H is text, not an electron followed by H
    # C, M and T can introduce a typed label immediately after an
    # arrow or its first label, even when the bracket never arrives.
    modifiers = {raw[c] for c in "CMT"}
    read(after(arrow), {g: v for g, v in letters.items() if g not in modifiers} | opening)
    read(species - after(arrow) | after(opening, bond, charge, close), letters | opening)
    read(after(letters), tail)
    # A hyphen is a charge at the end of the species, a bond even
    # before a closing bracket. Keep the label brackets disjoint.
    for following in (upper + "()", "[", "]"):
        read(nucleus, bond, following)
    read({opening[raw["("]]}, {raw["="]: bond[raw["="]]}, upper)  # C(=O)
    read(after(bond), closing)
    read(elements | after(sub), sub)
    read(nucleus, letters | opening | closing | phase | dot | power | braced | charge)
    read(charged, phase | closing)
    read(after(power, magnitude), magnitude | charge)
    read(after(magnitude), letters | opening)  # H^3HO: digits alone precede the next atom
    read(after(braced, value), value | sign)
    read(after(value, sign), close)
    # A source space before a state is significant. Emit only the last
    # such space, without changing the state itself.
    phase_space = state("space", " ", lambda w: [thin])
    # Only a final aggregation state is split off before reading a
    # trailing charge. A second state would turn Cl-(aq) into a bond.
    terminal = state("terminal", " ")
    spaces = after(sep, terminal)
    read(after(phase, terminal), terminal)
    read(nucleus | charged | after(sep), phase_space, states)
    read(complete | after(sep), sep)
    read(after(phase_space), phase)
    # An attached + is a charge, even in Na+Cl-. A minus before
    # another element is a bond. A separated sign is an operator.
    read(spaces, {raw["+"]: join[raw["+"]]} | gas)
    # After a space, .5 is a decimal. Even *H can keep a preceding
    # (aq) inside the compound, making the minus in Cl-(aq) a bond.
    read(spaces, dot, " ")
    read(after(sep), {raw["*"]: dot[raw["*"]]})
    read(spaces, {raw["-"]: join[raw["-"]]}, " ")
    read(spaces, minus, [""])
    read(complete | after(sep, terminal, minus, arrow), finish)

    # Only a closing brace can end a braced mass or atomic number.
    # In ^{227_90} the subscript belongs inside the superscript.
    mass, atomic = state("mass", ["^", "^{"]), state("atomic", ["_", "_{"])
    top, bottom = [], []
    for prefix, op, name, runs, following in [(mass, "^", "top", top, atomic | letters),
                                               (atomic, "_", "bottom", bottom, letters)]:
        plain = state(name, digits, single)
        group = state(name + "br", digits, single)
        stop = state(name + "end", "}")
        read({prefix[raw[op]]} | after(plain), plain)
        read({prefix[raw[op + "{"]]} | after(group), group)
        read(after(group), stop)
        read(after(plain, stop), following)
        runs.extend([plain, group])
    read(species, mass)

    # Labels have their own alphabet so their brackets cannot close a
    # complex. Only a whole label is a gas or precipitate symbol.
    labels = state("label", [a + "[" for a in arrows])
    read(begin | after(sep, terminal, blank), arrow | labels)
    label = state("text", string.ascii_letters, single)
    indicator = state("indicator", ["v", "^", "(v)", "(^)"],
                      lambda w: [symbol("uparrow" if "^" in w else "downarrow")])
    small = state("small", digits, single)
    ion = state("ion", "+-", single)
    between = state("between", "]")
    below = state("below", "[")
    last = state("last", "]")
    brace, text_end = state("brace", ["{", r"\text{"]), state("textend", "}")
    heat = state("heat", delta, lambda w: [symbol("Delta")])
    # Braced text and a chemical label share all 52 letter glyphs.
    # A trailing mark keeps the next character in text mode, where
    # numbers are upright and spaces count.
    literal = marker("literal")
    text = state("literal", digits + " ", lambda c: ["M_" + roman[c]])
    in_text = after(text) | {literal}
    read(after(labels, below), indicator, "]")
    read(after(labels, below), brace | heat)
    # TeX reads a string of spaces as a single word space.
    repeat = state("repeat", " ")
    in_text.update(after(repeat))
    read({text[raw[" "]]} | after(repeat), repeat)
    read(after(brace) | in_text, text | {g: [v, literal] for g, v in label.items()})
    read(in_text, text_end)
    read(after(labels, below, label, small), label)
    read(after(label, small), small | ion)
    read(after(labels, label, small, ion, text_end, indicator, heat), between, "[")
    read(after(between), below)
    read(after(label, small, ion, text_end, indicator, heat), last)
    read(after(last), blank | finish | letters | coeff)
    e.ctx(transitions(rules), see=set(source) | set(raw.values()) | set(quote.unquote) | {quote.bad}, tag=tag)
    # Reject isotope numbers beyond the alignment table below.
    tops, bottoms = after(*top), after(*bottom)
    overflow = marker("overflow")

    # For two labels the fraction machinery gives us the wider of the
    # two rows, in source order. Put arrowheads on the ends of its rule.
    left, right = (mark("ce_head_" + side) for side in "lr")
    pad = "M_sp_" + cmd("enspace")
    row = ["ib", pad, "ib", "M_styS"]
    row_end = ["ie", pad, "ie"]

    def variant(g, content):
        v = marker("var" + str(len(source)), content)
        source[v] = source[g]
        return v

    # Two consecutive row separators mean there is a third label.
    # Leave an invalid marker for the bracket check below.
    extra = state("extra", "]")
    split, final, invalid = (m[raw["]"]] for m in (between, last, extra))
    choices = [([], {split: invalid}, [after(between)])]
    typed = {letters[c] for c in modifiers}
    label_ends = []
    for a, name in arrows.items():
        g = labels[raw[a + "["]]
        if a in ("->", "<-"):
            output[g] = ["M_xrightarrow" if a == "->" else "M_xleftarrow", "ib"]
            single_end = ["ie"]
        else:
            output[g] = ["M_ar_mathrel", "ib", "M_overset", "ib"]
            single_end = ["ie", "ib", symbol(name), "ie", "ie"]
        if a == "<=>":
            double = output[g]
            double_end = ["ie", "ib", symbol(name), "ie", "ie", "ie"]
        else:
            double = ["M_ar_mathrel", "ib"] + ([left] if a.startswith("<") else []) + ["M_dfrac", *row]
            double_end = row_end + ([right] if a.endswith(">") else []) + ["ie"]
        v = variant(g, double)
        choices.append(([], {g: v}, [after(between)]))
        join_rows = ["ie", "ib", "M_underset", "ib"] if a == "<=>" else row_end + row
        label_ends += [([g], {final: invalid}, [typed]),
                       ([g], {final: variant(final, single_end)}, []),
                       ([v], {split: variant(split, join_rows)}, []),
                       ([v], {final: variant(final, double_end)}, [])]
    # A purely numeric superscript followed by a letter takes a
    # preceding subscript with it (mhchem 4, cf state a). Signs, groups
    # and spaces stop this lookahead. Never leave just one number behind.
    transfer = {g: variant(g, []) for g in sorted(after(power, braced))}
    for prefix, end_group in ((power, []), (braced, [after(close)])):
        # Keep the lookahead classes disjoint from the arrow modifiers.
        for initial in (typed, after(letters) - typed):
            choices.append(([after(sub, sub_end)], {g: transfer[g] for g in after(prefix)}, end_group + [initial]))
    e.ctx(choices + label_ends, see=after(sign, charge, sep, phase, blank, coeff, opening, closing, finish), tag=tag)

    # Align either shorter isotope number to the right. One en space in
    # script style is one digit to within a 1/100 em step.
    pads = []
    for m, n in itertools.permutations(range(1, 4), 2):
        prefix = [after(mass)] + [tops] * m
        suffix = [bottoms] * n + [after(letters)]
        if m > n:
            token = marker(f"pad{m}{n}", [pad] * (m - n))
            pads.append((prefix, {g: [g, token] for g in after(atomic)}, suffix))
        else:
            token = marker(f"pad{m}{n}", [pad] * (n - m))
            pads.append(([], {g: [g, token] for g in after(mass)}, [tops] * m + [after(atomic)] + suffix))

    # A charge is to the right of a subscript. An isotope belongs to
    # the following element, never to the preceding +, dot or arrow.
    # Both therefore need an empty nucleus before the superscript.
    for g in after(mass):
        output[g] = ["ib", "ie", "M_sup", "ib"]
    for g in after(atomic):
        output[g] = ["M_sub", "ib"]
    begins = [([run] * 3, {g: [overflow, g] for g in run}, []) for run in (tops, bottoms)]
    ends = []
    end_script = marker("end_script", ["ie"])
    space = marker("thin", [thin])

    def run(group, start, end):
        same = {g: g for g in group}
        if start:
            begins.extend([([group], same, []), ([], {g: [start, g] for g in group}, [])])
        ends.extend([([], same, [group]), ([], {g: [g, end] for g in group}, [])])

    subscript = marker("subscript", ["M_sub", "ib"])
    superscript = marker("superscript", ["ib", "ie", "M_sup", "ib"])
    run(after(sub, group_sub, small), subscript, end_script)
    run(after(magnitude, charge, value, sign, ion, negative), superscript, end_script)
    run(tops | bottoms, None, end_script)
    # Coefficient boundaries enclose an integer, decimal or fraction.
    # Only the slash turns the pair into fraction braces.
    num_start = marker("num_start")
    run(number | after(point, slash), num_start, space)
    e.ctx(begins, see=set(source) | begin, tag=tag)
    # H2^4He: transfer marks the caret, run inserts the two script
    # starts, then pads replaces them to emit H{}_2^4He. A sign as
    # in H2^4+He blocks transfer, leaving H_2{}^{4+}He instead.
    lower_digits, upper_digits = after(sub, group_sub), after(value, magnitude)
    moved = after(transfer)
    for n in range(1, 4):
        for m in range(1, 4):
            suffix = [upper_digits] * m + [after(letters)]
            prefix = [lower_digits] * n + [moved]
            first = marker(f"left{m}{n}", ["ib", "ie", "M_sub", "ib"] + [pad] * (m - n))
            second = marker(f"right{m}{n}", ["M_sup", "ib"] + [pad] * (n - m))
            pads.append(([], {subscript: first}, prefix + [superscript] + suffix))
            pads.append(([first] + prefix, {superscript: second}, suffix))
    pads.append(([moved], {superscript: overflow}, []))
    # Non-ASCII characters have already stopped the lexer. Share their
    # restoration with the nested lookup used for missing arguments.
    e.ctx(ends + [([], quote.unquote, [])], see=set(source) | begin, tag=tag)
    # Only ordinary braced labels allow digits. This lookup skips the
    # letters and spaces of a text label and sees its first digit.
    control = brace[raw[r"\text{"]]
    invalid_text = variant(control, [])
    pads.append(([], {control: invalid_text}, [after(text) - {text[raw[" "]]}]))
    e.ctx(pads + [([], {num_start: marker("num_frac", ["M_frac", "ib"])}, [after(slash)]),
           ([after(slash)], {space: marker("den_end", ["ie", thin])}, [])], see=after(text_end), tag=tag)

    # Balance parentheses and square brackets independently of TeX braces.
    # A stack state records up to three open brackets. A mismatched
    # bracket stays visible and prevents the transition to accepted.
    check, stack = [], {"": begin.copy()}
    accepted = mark("ce_accepted")
    for n in range(4):
        for seq in itertools.product("([", repeat=n):
            s = "".join(seq)
            m = {}
            for c in ("([" if n < 3 else "") + ({"(": ")", "[": "]"}[s[-1]] if s else ""):
                g = mark(f"ce_stack{len(source)}")
                source[g], output[g] = c, single(c)
                stack.setdefault(s + c if c in "([" else s[:-1], set()).add(g)
                m[(opening | closing)[raw[c]]] = g
            if not s:
                m[finish[end]] = accepted
            check.append(([stack[s]], m, []))
    e.ctx(transitions(check), see={end, accepted, overflow, invalid_text} | after(opening, closing, extra), tag=tag)
    good = {g: mark(g + "_good") for g in prefixes}
    e.ctx([([], good, [accepted])], see={end}, tag=tag)
    for g, w in prefixes.items():
        source[good[g]], output[good[g]] = w, ["m_co", "ib"]
    source[accepted], output[accepted] = "}", ["ie", "M_nul", "m_cc"]

    # Reuse the ordinary alphabet, digits and punctuation whenever they
    # have both the desired math token and the same spelling outside math.
    tok, expand, shared = {quote.blank: "M_nul"}, {}, {}
    for c in string.ascii_letters:
        shared[c, atom(c)] = alphabet[t(c)]
    for c in digits + "()+-[]=.":
        shared[c, atom(c)] = t(c)

    def emit(w, tokens):
        out = []
        for x in tokens:
            if x in ("ib", "ie", "m_co", "m_cc"):
                out.append(x)
            else:
                if (w, x) not in shared:
                    g = shared[w, x] = mark(f"ce_out{len(tok)}")
                    tok[g], spell[g] = x, list(map(t, w)) or "nul"
                out.append(shared[w, x])
                w = ""
        if w:
            out.extend(emit(w, ["M_nul"]))
        return out

    for g, w in prefixes.items():
        expand[g] = expand[quote.missing[g]] = [fail, *emit(w, [])]
    expand[quote.again] = emit(r"\ce", [])
    expand[quote.prefix] = emit(r"\ce ", [])
    expand[quote.bare] = [fail, *expand[quote.prefix]]
    expand[end] = emit("}", [])
    for g, w in source.items():
        expand[g] = emit(w, output[g])
    e.simple(expand, tag)
    return fail, tok, spell
