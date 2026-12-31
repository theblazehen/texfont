"""Tiny assembler for OpenType layout programs.

Marks are used as invisible machine state: every contextual lookup names the
glyphs it wants to see and a mark filtering set hides everything else, so
"the previous glyph" can mean "the enclosing brace" or "the last digit of the
running sum", however far away it is.

GSUB is written here byte by byte: the font has far more equal coverages, class
definitions and sequences than a general compiler shares between subtables, and
this one is also much faster.
"""
import collections
import itertools
import math
import struct

from fontTools.otlLib import builder as ob
from fontTools.ttLib.tables import otTables as ot
from fontTools.ttLib import newTable
from fontTools.ttLib.tables.DefaultTable import DefaultTable


FEW = 4  # most rules in Format 3, plus runs of rules, that are written one by one, see _compile_ctx


def fs(x):
    return frozenset([x]) if isinstance(x, str) else frozenset(x)


class Call:
    """In place of a replacement glyph: run a nested lookup on the matched glyph."""
    __slots__ = ("idx",)

    def __init__(self, idx):
        self.idx = idx

    def __eq__(self, o):
        return isinstance(o, Call) and self.idx == o.idx

    def __hash__(self):
        return hash(("Call", self.idx))


def group_rules(rules):
    """Split rules into runs whose glyph sets are pairwise equal or disjoint,
    so each run fits one class-based subtable without changing its meaning."""
    out, owner = [], [{}, {}, {}]
    for rule in rules:
        back, mapping, ahead = rule
        want = [(0, x) for x in back] + [(1, fs(mapping))] + [(2, x) for x in ahead]
        for attempt in range(2):
            trial = [dict(o) for o in owner] if attempt == 0 else [{}, {}, {}]
            known = [set(o.values()) for o in trial]
            fits = True
            for w, x in want:
                if x not in known[w]:
                    if any(g in trial[w] for g in x):
                        fits = False
                        break
                    known[w].add(x)
                    trial[w].update(dict.fromkeys(x, x))
            if fits and (attempt or out and len(out[-1]) < 1000):  # offsets are 16 bits
                break
        if attempt or not out:
            out.append([])
        out[-1].append(rule)
        if not fits:  # clashes with itself: it needs coverages, so keep it alone
            out.append([])
            trial = [{}, {}, {}]
        owner = trial
    return [g for g in out if g]


# --- binary GSUB ---

def pack_coverage(gids):
    """Pack sorted unique glyph IDs into Coverage Format 1 or 2 (smaller)."""
    n = len(gids)
    if n == 0:
        return struct.pack(">HH", 1, 0)
    ranges = []
    s = p = gids[0]
    idx = 0
    for g in gids[1:]:
        if g == p + 1:
            p = g
        else:
            ranges.append((s, p, idx))
            idx += p - s + 1
            s = p = g
    ranges.append((s, p, idx))
    if 6 * len(ranges) < 2 * n:
        buf = bytearray(4 + 6 * len(ranges))
        struct.pack_into(">HH", buf, 0, 2, len(ranges))
        o = 4
        for a, b, ci in ranges:
            struct.pack_into(">HHH", buf, o, a, b, ci)
            o += 6
        return bytes(buf)
    return struct.pack(f">HH{n}H", 1, n, *gids)


def pack_classdef(gid_to_cls):
    """Pack {gid: cls} (cls > 0) into ClassDef Format 1 or 2 (smaller)."""
    if not gid_to_cls:
        return struct.pack(">HH", 2, 0)
    items = sorted(gid_to_cls.items())
    lo, hi = items[0][0], items[-1][0]
    f1_size = 6 + 2 * (hi - lo + 1)
    ranges = []
    s, c = items[0]
    p = s
    for g, cg in items[1:]:
        if g == p + 1 and cg == c:
            p = g
        else:
            ranges.append((s, p, c))
            s, p, c = g, g, cg
    ranges.append((s, p, c))
    f2_size = 4 + 6 * len(ranges)
    if f1_size <= f2_size:
        arr = [0] * (hi - lo + 1)
        for g, cg in items:
            arr[g - lo] = cg
        return struct.pack(f">HHH{len(arr)}H", 1, lo, len(arr), *arr)
    buf = bytearray(f2_size)
    struct.pack_into(">HH", buf, 0, 2, len(ranges))
    o = 4
    for a, b, cg in ranges:
        struct.pack_into(">HHH", buf, o, a, b, cg)
        o += 6
    return bytes(buf)


# A subtable to be written is either
#   ("raw", type, bytes), or
#   ("arena", type, key, header length, children, header(offsets)).
# The children (coverages, class definitions, rule sets) are shared by all the
# headers of one arena, which is small enough for 16-bit offsets. Equal keys are
# equal subtables.

def spec_single1(in_gids, delta_u16):
    cov = pack_coverage(in_gids)
    delta = delta_u16 - 0x10000 if delta_u16 >= 0x8000 else delta_u16
    return ("arena", 1, ("s1", delta, cov), 6, (cov,), lambda o: struct.pack(">HHh", 1, o[0], delta))


def spec_single2(items_gids):
    n = len(items_gids)
    in_gids = [a for a, _ in items_gids]
    out_gids = tuple(b for _, b in items_gids)
    cov = pack_coverage(in_gids)
    hdr_len = 6 + 2 * n
    tail_vals = struct.pack(f">{n}H", *out_gids)
    return ("arena", 1, ("s2", cov, tail_vals), hdr_len, (cov,),
            lambda o, n=n, tv=tail_vals: struct.pack(">HHH", 2, o[0], n) + tv)


def spec_multiple(items_gids):
    n = len(items_gids)
    in_gids = [a for a, _ in items_gids]
    cov = pack_coverage(in_gids)
    seq_cache = {}
    children = [cov]
    child_idx_for_seq = []
    for _, outs in items_gids:
        ci = seq_cache.get(outs)
        if ci is None:
            ci = len(children)
            seq_cache[outs] = ci
            children.append(struct.pack(f">H{len(outs)}H", len(outs), *outs))
        child_idx_for_seq.append(ci)
    hdr_len = 6 + 2 * n
    ch_tuple = tuple(children)
    cidx_tuple = tuple(child_idx_for_seq)
    key = ("m", cov, ch_tuple, cidx_tuple)
    return ("arena", 2, key, hdr_len, ch_tuple,
            lambda o, n=n, ci=cidx_tuple: struct.pack(f">HHH{n}H", 1, o[0], n, *(o[k] for k in ci)))


def spec_ligature(items_gids):
    by_first = collections.defaultdict(list)
    for k, v in items_gids.items():
        by_first[k[0]].append((k[1:], v))
    firsts = sorted(by_first)
    for f in firsts:
        by_first[f].sort(key=lambda x: -len(x[0]))
    cov = pack_coverage(firsts)
    n = len(firsts)
    cov_off = 6 + 2 * n
    body_start = cov_off + len(cov)
    set_blobs = []
    for f in firsts:
        ligs = by_first[f]
        m = len(ligs)
        lig_start = 2 + 2 * m
        lig_offs = []
        lig_buf = bytearray()
        for tail, out_g in ligs:
            lig_offs.append(lig_start + len(lig_buf))
            lig_buf += struct.pack(f">HH{len(tail)}H", out_g, len(tail) + 1, *tail)
        set_blobs.append(struct.pack(f">H{m}H", m, *lig_offs) + bytes(lig_buf))
    set_offs = []
    body = bytearray()
    for sb in set_blobs:
        set_offs.append(body_start + len(body))
        body += sb
    assert body_start + len(body) < 65536
    return ("raw", 4, struct.pack(f">HHH{n}H", 1, cov_off, n, *set_offs) + cov + bytes(body))


def spec_reverse(cov_gids, ahead_cov_list, subst_gids):
    n_ah = len(ahead_cov_list)
    n_sub = len(subst_gids)
    children = (pack_coverage(cov_gids), *(pack_coverage(g) for g in ahead_cov_list))
    hdr_len = 8 + 2 * n_ah + 2 + 2 * n_sub
    sub_bytes = struct.pack(f">H{n_sub}H", n_sub, *subst_gids)
    key = ("rev", children, sub_bytes)
    return ("arena", 8, key, hdr_len, children,
            lambda o, n_ah=n_ah, sb=sub_bytes:
                struct.pack(">HHHH", 1, o[0], 0, n_ah) +
                struct.pack(f">{n_ah}H", *o[1:]) + sb)


def spec_ctx3(back_covs, in_cov, ahead_covs, records):
    nb, na, nr = len(back_covs), len(ahead_covs), len(records)
    children = tuple(pack_coverage(g) for g in back_covs) + (pack_coverage(in_cov),) + tuple(pack_coverage(g) for g in ahead_covs)
    hdr_len = 2 + (2 + 2 * nb) + 4 + (2 + 2 * na) + (2 + 4 * nr)
    rec_bytes = struct.pack(">H", nr) + b"".join(struct.pack(">HH", si, li) for si, li in records)
    key = ("c3", nb, na, children, rec_bytes)
    return ("arena", 6, key, hdr_len, children,
            lambda o, nb=nb, na=na, rb=rec_bytes:
                struct.pack(f">HH{nb}H", 3, nb, *o[:nb]) +
                struct.pack(">HH", 1, o[nb]) +
                struct.pack(f">H{na}H", na, *o[nb + 1:]) + rb)


def pack_rule_set(rules):
    """Rules (back, ahead, records), of glyphs in Format 1 and of classes in Format 2."""
    pool, offs, buf, start = {}, [], bytearray(), 2 + 2 * len(rules)
    for back, ahead, recs in rules:
        rb = struct.pack(f">H{len(back)}HHH{len(ahead)}HH", len(back), *back, 1, len(ahead), *ahead, len(recs)) + b"".join(struct.pack(">HH", *r) for r in recs)
        if rb not in pool:
            pool[rb] = start + len(buf)
            buf += rb
        offs.append(pool[rb])
    if start + len(buf) >= 65536:
        raise OverflowError("these rules take more than 64 KB")
    return struct.pack(f">H{len(offs)}H", len(offs), *offs) + bytes(buf)


def spec_ctx1(by_glyph):
    """by_glyph: glyph -> its rules, as glyphs. OverflowError if they don't fit in a subtable."""
    gids = sorted(by_glyph)
    packed = {rules: pack_rule_set(rules) for rules in set(by_glyph.values())}
    children = (pack_coverage(gids), *(packed[by_glyph[g]] for g in gids))
    if 6 + 2 * len(gids) + sum(map(len, set(children))) >= 65000:
        raise OverflowError("these rules take more than 64 KB")
    return ("arena", 6, ("c1", children), 6 + 2 * len(gids), children, lambda o: struct.pack(f">HHH{len(o) - 1}H", 1, o[0], len(o) - 1, *o[1:]))


def spec_ctx2(cov_gids, back_cd, in_cd, ahead_cd, class_sets):
    n_sets = len(class_sets)
    hdr_len = 12 + 2 * n_sets
    children = [pack_coverage(cov_gids), pack_classdef(back_cd), pack_classdef(in_cd), pack_classdef(ahead_cd)]
    for cs in class_sets:
        if cs is None:
            children.append(None)
            continue
        children.append(pack_rule_set(cs))
    ch_tuple = tuple(children)
    key = ("c2", n_sets, ch_tuple)
    return ("arena", 6, key, hdr_len, ch_tuple,
            lambda o, ns=n_sets: struct.pack(f">HHHHHH{ns}H", 2, o[0], o[1], o[2], o[3], ns, *o[4:]))


# what a ctx lookup ignores: base glyphs (2) and the letters of the macro machine (4)
FLAGS = {"ctx": 6, "text": 2, "base": 0}


class Engine:
    def __init__(self):
        self.kind = {}  # glyph -> 1 base / 2 ligature / 3 mark
        self.order = [".notdef"]
        self.kind[".notdef"] = 1
        self.main = []  # (kind, payload, filter, tag)
        self.nested = []  # lookups that only a Call runs
        self.pools, self.placed = [], {}
        self.shifts = []
        self.often = []  # numbers that end the names of the most frequent glyphs

    def mark(self, *names):
        for n in names:
            if n not in self.kind:
                self.kind[n] = 3
                self.order.append(n)
        return names[0]

    def base(self, *names):
        for n in names:
            if n not in self.kind:
                self.kind[n] = 1
                self.order.append(n)
        return names[0]

    def letter(self, *names):
        """The letters of the macro machine. They are no ligatures: with a class
        apart, a lookup can skip them, or see them and skip the rest of the text."""
        for n in names:
            if n not in self.kind:
                self.kind[n] = 2
                self.order.append(n)
        return names[0]

    # --- lookups, applied in the order these are called ---
    def simple(self, mapping, tag=""):
        if mapping:
            self.main.append(("simple", dict(mapping), None, tag))

    def liga(self, mapping, tag=""):
        self.main.append(("liga", dict(mapping), None, tag))

    def _prep_ctx(self, rules, see, base):
        """The rules that can match, and the marks they must see."""
        out = []
        seen = set(see)
        for back, mapping, ahead in rules:
            if not mapping:
                continue
            back = [fs(b) for b in back]
            ahead = [fs(a) for a in ahead]
            if any(not x for x in back + ahead):
                continue
            out.append((back, dict(mapping), ahead))
            seen.update(mapping)
            for x in back + ahead:
                seen |= x
        marks = frozenset(g for g in seen if self.kind[g] == 3)
        if not base:
            text = {g for g in seen if self.kind[g] == 2}
            if any(self.kind[g] == 1 for g in seen):
                raise ValueError("rules with ordinary glyphs need base=True")
            if text:
                if len(text) != sum(k == 2 for k in self.kind.values()):
                    raise ValueError("a lookup sees all the letters of the macro machine or none")
                return out, marks, "text"
        return out, marks, "base" if base else "ctx"

    def ctx(self, rules, see=(), base=False, tag=""):
        """rules: (back, mapping, ahead); first match wins. Glyphs mapped to None stay
        as they are, not even marked as replaced: HarfBuzz hides some characters if nothing did.

        Only marks mentioned by a rule or listed in `see` are visible. With
        base=True ordinary (base) glyphs are visible as well.
        """
        out, marks, kind = self._prep_ctx(rules, see, base)
        if out:
            self.main.append((kind, out, marks, tag))

    def nested_ctx(self, rules, see=(), base=False, tag=""):
        """A ctx lookup that only runs where a rule calls it: return the Call."""
        out, marks, kind = self._prep_ctx(rules, see, base)
        if not out:
            raise ValueError(f"{tag}: a call to no rules")
        idx = len(self.nested)
        self.nested.append((kind, out, marks, tag))
        return Call(idx)

    def reverse(self, rules, base=False, tag="", see=()):
        """Right-to-left single substitution: (mapping, ahead) with what follows
        already done. As in ctx, see lists any other marks that must be visible."""
        out, marks = [], set(see)
        for mapping, ahead in rules:
            ahead = [fs(a) for a in ahead]
            out.append(([], dict(mapping), ahead))
            marks |= set(mapping).union(*ahead)
        self.main.append(("reverse_base" if base else "reverse", out, frozenset(g for g in marks if self.kind[g] == 3), tag))

    def again(self, i):
        """Run lookup i once more here. All copies share the same data."""
        self.main.append(("same", i, None, "again"))

    # --- output ---
    def check(self):
        def check_val(v, tag):
            for g in [v] if isinstance(v, str) else v:
                if g not in self.kind:
                    raise KeyError(f"{tag}: unknown glyph {g!r}")
        for lst in (self.main, self.nested):
            for kind, payload, _, tag in lst:
                if kind == "same":
                    continue
                for m in [payload] if kind in ("simple", "liga") else [r[1] for r in payload]:
                    for k, v in m.items():
                        for g in (list(k) if kind == "liga" else [k]):
                            if g not in self.kind:
                                raise KeyError(f"{tag}: unknown glyph {g!r}")
                    if None in m.values():
                        if kind not in FLAGS or any(v is not None for v in m.values()):
                            raise ValueError(f"{tag}: a rule of ctx or nested_ctx can keep all its glyphs, or replace them")
                        continue
                    calls = {v for v in m.values() if isinstance(v, Call)}
                    if not calls:
                        for v in m.values():
                            check_val(v, tag)
                    elif kind not in FLAGS or len(calls) > 1 or not all(isinstance(v, Call) for v in m.values()):
                        raise ValueError(f"{tag}: a rule of ctx or nested_ctx can make one call, and nothing else")

    def _place_subst(self, mapping, ids):
        """Where the nested substitution for `mapping` is: ("p", pool) or ("sp", shift).

        The calling rule already restricts which glyph is replaced, so maps
        that never disagree share one pool. A large map that moves every glyph by
        the same number of ids goes with others like it: that takes only a coverage.
        """
        single = all(isinstance(v, str) for v in mapping.values())
        items = [(k, v if single else ((v,) if isinstance(v, str) else tuple(v))) for k, v in mapping.items()]
        key = (single, frozenset(items))
        if key in self.placed:
            return self.placed[key]
        if single and len(items) >= 120:
            shifts = {(ids[v] - ids[k]) & 0xFFFF for k, v in items}
            if len(shifts) == 1:
                shift = shifts.pop()
                for i, (other, pool) in enumerate(self.shifts):
                    if other == shift:
                        break
                else:
                    i, pool = len(self.shifts), set()
                    self.shifts.append((shift, pool))
                pool.update(ids[k] for k, v in items)
                self.placed[key] = res = ("sp", i)
                return res
        for i, (kind, pool) in enumerate(self.pools):
            if kind == single and all(pool.get(k, v) == v for k, v in items):
                break
        else:
            i, pool = len(self.pools), {}
            self.pools.append((single, pool))
        pool.update(items)
        res = ("p", i)
        self.placed[key] = res
        return res

    def _records_for(self, mapping, ids, base_nested, base_pool, base_sp):
        call = next(iter(mapping.values()))
        if isinstance(call, Call):
            return [(0, base_nested + call.idx)]
        if call is None:
            return []
        kind, pi = self._place_subst(mapping, ids)
        li = (base_sp if kind == "sp" else base_pool) + pi
        return [(0, li)]

    def _often_first(self, rules):
        """Runs of rules that exclude each other, as one same place in their contexts
        holds a different glyph in each: put the most frequent glyphs first."""
        rank = {str(n): i for i, n in enumerate(self.often)}
        def key(r):
            near = r[0][-1:] or r[2][:1]
            return (bool(r[0]), next(iter(near[0]))) if near and len(near[0]) == 1 else None
        out, run, seen, side = [], [], set(), None
        for r in rules:
            k = key(r)
            if k is None or k[0] != side or k[1] in seen:
                out += sorted(run, key=lambda x: rank.get(key(x)[1].rsplit("_", 1)[-1], len(rank)))
                run, seen, side = [], set(), k and k[0]
            if k is None:
                out.append(r)
            else:
                run.append(r)
                seen.add(k[1])
        return out + sorted(run, key=lambda x: rank.get(key(x)[1].rsplit("_", 1)[-1], len(rank)))

    def _compile_ctx(self, group, ids, base_nested, base_pool, base_sp, apart):
        """The subtables for a group. Every format gives the same result for the same
        work, but for each class-based subtable of a lookup in the feature HarfBuzz
        keeps 1.3 KB of memory, so rules of few glyphs are written as glyphs, and
        few rules one by one, if `apart`. DirectWrite takes longer the more subtables a
        glyph goes through, so lookups that see the letters are kept in one."""
        args = ids, base_nested, base_pool, base_sp
        runs = []
        for rule in group:
            n = math.prod(len(x) for x in rule[0] + rule[2])
            # as glyphs, HarfBuzz checks the contexts once for every glyph of the rule when it loads the font
            kind = 1 if n <= 2 or n <= 5 and len(rule[1]) <= 20 else 3
            if not runs or runs[-1][0] != kind:
                runs.append((kind, []))
            runs[-1][1].append(rule)
        # fontTools expands a rule in glyphs once per input glyph when it reads the font
        if not apart or sum(len(mp) for _, mp, _ in group) > 8000 or \
                len(group) > 1 and sum(len(rs) for k, rs in runs if k == 3) + len(runs) > FEW:
            return [self._compile_ctx_subtable(group, *args)]
        out = []
        for kind, rs in runs:
            if kind == 3 or len(rs) == 1:
                out += [self._compile_ctx_subtable([x], *args) for x in rs]
                continue
            by_glyph = collections.defaultdict(list)
            for back, mapping, ahead in rs:
                recs = tuple(self._records_for(mapping, *args))
                n = len(back)
                new = [(tuple(ids[g] for g in x[:n]), tuple(ids[g] for g in x[n:]), recs) for x in itertools.product(*(sorted(g) for g in (*reversed(back), *ahead)))]
                for g in mapping:
                    by_glyph[ids[g]] += new
            try:
                out.append(spec_ctx1({g: tuple(x) for g, x in by_glyph.items()}))
            except OverflowError:
                return [self._compile_ctx_subtable(group, *args)]
        return out

    def _compile_ctx_subtable(self, group, ids, base_nested, base_pool, base_sp):
        if len(group) == 1:
            back, mapping, ahead = group[0]
            b_covs = [sorted(ids[g] for g in x) for x in reversed(back)]
            i_cov = sorted(ids[g] for g in mapping)
            a_covs = [sorted(ids[g] for g in x) for x in ahead]
            recs = self._records_for(mapping, ids, base_nested, base_pool, base_sp)
            return spec_ctx3(b_covs, i_cov, a_covs, recs)
        classes = [{}, {}, {}]
        def cls(which, glyphs):
            return classes[which].setdefault(fs(glyphs), len(classes[which]) + 1)
        by_input = {}
        for back, mapping, ahead in group:
            b_cls = [cls(0, x) for x in reversed(back)]
            a_cls = [cls(2, x) for x in ahead]
            recs = self._records_for(mapping, ids, base_nested, base_pool, base_sp)
            by_input.setdefault(cls(1, mapping), []).append((b_cls, a_cls, recs))
        cov_gids = sorted({ids[g] for gs in classes[1] for g in gs})
        back_cd = {ids[g]: n for gs, n in classes[0].items() for g in gs}
        in_cd = {ids[g]: n for gs, n in classes[1].items() for g in gs}
        ahead_cd = {ids[g]: n for gs, n in classes[2].items() for g in gs}
        csets = [None] * (len(classes[1]) + 1)
        for n, rs in by_input.items():
            csets[n] = rs
        return spec_ctx2(cov_gids, back_cd, in_cd, ahead_cd, csets)

    def _compile_replace(self, items, single, ids):
        step = 20000 if single else 3100
        out = []
        gitems = sorted(((ids[k], ids[v] if single else tuple(ids[x] for x in v)) for k, v in items), key=lambda x: x[0])
        for i in range(0, max(1, len(gitems)), step):
            chunk = gitems[i:i + step]
            if single:
                d0 = (chunk[0][1] - chunk[0][0]) & 0xFFFF
                if all(((b - a) & 0xFFFF) == d0 for a, b in chunk):
                    out.append(spec_single1([a for a, _ in chunk], d0))
                else:
                    out.append(spec_single2(chunk))
            else:
                out.append(spec_multiple(chunk))
        return out

    def _sig(self, kind, payload, marks):
        """Equal for main lookups that do the same."""
        if kind in ("simple", "liga"):
            return (kind, tuple(sorted((x, tuple(v) if isinstance(v, list) else v) for x, v in payload.items())))
        return (kind, marks, tuple((tuple(b), tuple(sorted((x, tuple(v) if isinstance(v, list) else v) for x, v in mp.items())), tuple(a)) for b, mp, a in payload))

    def build(self, features):
        """Return (GSUB table, GDEF table). All lookups go under each feature."""
        self.check()
        ids = {g: i for i, g in enumerate(self.order)}
        sets, set_ids = [], {}
        self.pools, self.placed = [], {}
        self.shifts = []

        n_main = len(self.main)

        # equal lookups of different levels are written once
        main_sig = {}
        unique_main = []
        main_at = []
        for i, (kind, payload, marks, tag) in enumerate(self.main):
            if kind == "same":
                main_at.append(main_at[payload])
                continue
            sig = self._sig(kind, payload, marks)
            prev = main_sig.get(sig)
            if prev is not None:
                main_at.append(prev)
                continue
            main_sig[sig] = len(unique_main)
            main_at.append(len(unique_main))
            unique_main.append((kind, payload, marks, tag))

        n_nested = len(self.nested)
        base_nested = n_main

        # fill the pools first: rules need the numbers of the lookups after them
        for lst in (unique_main, self.nested):
            for kind, payload, marks, tag in lst:
                if kind in FLAGS:
                    for _, mp, _ in payload:
                        if not isinstance(next(iter(mp.values())), (Call, type(None))):
                            self._place_subst(mp, ids)

        base_pool = base_nested + n_nested
        base_sp = base_pool + len(self.pools)

        compiled = []
        def compile_one(kind, payload, marks, tag, apart=True):
            if kind == "simple":
                single = all(isinstance(v, str) for v in payload.values())
                items = [(k, v if single or not isinstance(v, str) else (v,)) for k, v in payload.items()]
                # DirectWrite tries every subtable on every glyph that a lookup doesn't ignore
                kinds = {self.kind[g] for g in payload}
                return (0 if 1 in kinds else 2 if 2 in kinds else 6, None, self._compile_replace(items, single, ids))
            if kind == "liga":
                keys = sorted(payload, key=lambda k: (ids[k[0]], -len(k), [ids[g] for g in k]))
                sts = []
                for i in range(0, max(1, len(keys)), 3000):
                    chunk = {tuple(ids[g] for g in k): ids[payload[k]] for k in keys[i:i + 3000]}
                    sts.append(spec_ligature(chunk))
                return (0, None, sts)
            if marks not in set_ids:
                set_ids[marks] = len(sets)
                sets.append(marks)
            ms = set_ids[marks]
            if kind.startswith("reverse"):
                fl = 0x10 if kind == "reverse_base" else 0x16
                sts = []
                for _, mapping, ahead in payload:
                    cov_g = sorted(ids[g] for g in mapping)
                    ah_c = [sorted(ids[g] for g in x) for x in ahead]
                    subs = [ids[mapping[g]] for g in sorted(mapping, key=ids.get)]
                    sts.append(spec_reverse(cov_g, ah_c, subs))
                return (fl, ms, sts)
            sts = []
            for group in group_rules(payload if tag.startswith("macros") else self._often_first(payload)):
                sts += self._compile_ctx(group, ids, base_nested, base_pool, base_sp, apart and kind != "base")
            return (0x10 | FLAGS[kind], ms, sts)

        for kind, payload, marks, tag in unique_main:
            compiled.append(compile_one(kind, payload, marks, tag))
        nested_start = len(compiled)
        for kind, payload, marks, tag in self.nested:
            compiled.append(compile_one(kind, payload, marks, tag, False))
        pool_start = len(compiled)
        for single, pool in self.pools:
            compiled.append((0, None, self._compile_replace(list(pool.items()), single, ids)))
        sp_start = len(compiled)
        for shift, pool in self.shifts:
            compiled.append((0, None, [spec_single1(sorted(pool), shift)]))

        at = (main_at +
              list(range(nested_start, nested_start + n_nested)) +
              list(range(pool_start, pool_start + len(self.pools))) +
              list(range(sp_start, sp_start + len(self.shifts))))

        # HarfBuzz ignores a table with more subtables than this. Rules written one by one
        # take the most: put some back together, those that free more for their memory
        # first (8 subtables of a lookup have it), then those that the program repeats less.
        limit = 0x4000 - 500
        total = sum(len(compiled[i][2]) for i in at)
        if total >= limit:
            copies = collections.Counter(main_at)
            joined = {i: compile_one(*x, False) for i, x in enumerate(unique_main) if x[0] in FLAGS}
            saved = {i: len(compiled[i][2]) - len(x[2]) for i, x in joined.items()}
            for i in sorted(filter(saved.get, saved), key=lambda i: (-saved[i] / min(8, len(joined[i][2])), copies[i])):
                if total < limit:
                    break
                compiled[i] = joined[i]
                total -= saved[i] * copies[i]
        assert total < limit, total

        gsub_bytes = self._assemble_gsub(compiled, at, n_main, sorted(features))
        gsub = DefaultTable("GSUB")
        gsub.data = gsub_bytes

        gdef = newTable("GDEF")
        t = gdef.table = ot.GDEF()
        t.Version = 0x00010002
        t.GlyphClassDef = ot.GlyphClassDef()
        t.GlyphClassDef.classDefs = dict(self.kind)
        t.AttachList = t.LigCaretList = t.MarkAttachClassDef = None
        t.MarkGlyphSetsDef = ob.buildMarkGlyphSetsDef(sets, ids)
        return gsub, gdef

    def _assemble_gsub(self, compiled, at, n_main, feature_tags):
        scripts = (b"DFLT", b"cyrl", b"grek", b"latn", b"math")
        n_feat = len(feature_tags)
        lang_sys = struct.pack(f">HHH{n_feat}H", 0, 0xFFFF, n_feat, *range(n_feat))
        script_tbl = struct.pack(">HH", 4, 0) + lang_sys
        sl_hdr = 2 + 6 * len(scripts)
        script_list = struct.pack(">H", len(scripts)) + b"".join(s + struct.pack(">H", sl_hdr) for s in scripts) + script_tbl

        feat_tbl = struct.pack(f">HH{n_main}H", 0, n_main, *range(n_main))
        fl_hdr = 2 + 6 * n_feat
        feature_list = struct.pack(">H", n_feat) + b"".join(t.encode("ascii") + struct.pack(">H", fl_hdr) for t in feature_tags) + feat_tbl

        sl_off = 10
        fl_off = sl_off + len(script_list)
        ll_off = fl_off + len(feature_list)
        assert ll_off < 65536

        n_at = len(at)
        ll_hdr_len = 2 + 2 * n_at

        lk_offs = []
        cur = ll_hdr_len
        for fl, ms, sts in compiled:
            lk_offs.append(cur)
            cur += 6 + 2 * len(sts) + (2 if fl & 0x10 else 0)
        assert cur < 65536, f"LookupList offsets overflow: {cur}"

        ext_start = cur
        ext_offs_per_lk = []
        ecur = ext_start
        for lk_off, (fl, ms, sts) in zip(lk_offs, compiled):
            e_offs = []
            for _ in sts:
                rel = ecur - lk_off
                assert rel < 65536, f"Lookup->Extension offset overflow: {rel}"
                e_offs.append(rel)
                ecur += 8
            ext_offs_per_lk.append(e_offs)

        blob_start = ecur

        # each subtable once; 32-bit offsets reach them, so nothing can overflow
        raw_specs = {}    # bytes -> rel_offset_in_blob_buf
        arena_specs = {}  # key -> (ext_type, hdr_len, children, build_hdr)
        for fl, ms, sts in compiled:
            for sp in sts:
                if sp[0] == "raw":
                    raw_specs.setdefault(sp[2], None)
                else:
                    arena_specs.setdefault(sp[2], (sp[1], sp[3], sp[4], sp[5]))

        blob_buf = bytearray()
        for b in list(raw_specs):
            raw_specs[b] = blob_start + len(blob_buf)
            blob_buf.extend(b)

        arena_offs = {}  # key -> absolute offset from LookupList start
        by_type = collections.defaultdict(list)
        for k, val in arena_specs.items():
            by_type[val[0]].append((k, val))

        for ext_type, items in by_type.items():
            cur_items = []
            cur_hdr_sum = 0
            cur_pool = {}
            cur_pool_sum = 0

            def flush_arena():
                nonlocal cur_items, cur_hdr_sum, cur_pool, cur_pool_sum
                if not cur_items:
                    return
                arena_base = blob_start + len(blob_buf)
                # Keep offsets local: store a child immediately after the
                # last header using it. Building backwards lets us share
                # children and still know all offsets when writing a header.
                offsets = {None: 0}
                parts = []
                pos = cur_hdr_sum + cur_pool_sum
                for k, (et, hlen, children, build_hdr) in reversed(cur_items):
                    for cb in reversed(dict.fromkeys(children)):
                        if cb not in offsets:
                            pos -= len(cb)
                            offsets[cb] = pos
                            parts.append(cb)
                    pos -= hlen
                    arena_offs[k] = arena_base + pos
                    offs = [0 if cb is None else offsets[cb] - pos for cb in children]
                    assert all(0 <= o < 65536 for o in offs), f"Arena offset overflow: max={max(offs)}"
                    header = build_hdr(offs)
                    assert len(header) == hlen
                    parts.append(header)
                assert pos == 0
                blob_buf.extend(b"".join(reversed(parts)))
                cur_items, cur_hdr_sum, cur_pool, cur_pool_sum = [], 0, {}, 0

            for k, val in items:
                et, hlen, children, build_hdr = val
                add_pool = 0
                new_ch = []
                for cb in dict.fromkeys(children):
                    if cb is not None and cb not in cur_pool:
                        add_pool += len(cb)
                        new_ch.append(cb)
                # offsets within an arena are 16 bits
                if cur_items and (cur_hdr_sum + hlen + cur_pool_sum + add_pool >= 65000):
                    flush_arena()
                    new_ch = [cb for cb in dict.fromkeys(children) if cb is not None]
                cur_items.append((k, val))
                cur_hdr_sum += hlen
                for cb in new_ch:
                    cur_pool[cb] = True
                    cur_pool_sum += len(cb)
            flush_arena()

        ext_records = bytearray()
        ecur = ext_start
        for fl, ms, sts in compiled:
            for sp in sts:
                ext_type = sp[1]
                boff = raw_specs[sp[2]] if sp[0] == "raw" else arena_offs[sp[2]]
                ext_records += struct.pack(">HHI", 1, ext_type, boff - ecur)
                ecur += 8

        lk_headers = bytearray()
        for (fl, ms, sts), e_offs in zip(compiled, ext_offs_per_lk):
            lk_headers += struct.pack(f">HHH{len(sts)}H", 7, fl, len(sts), *e_offs)
            if fl & 0x10:
                lk_headers += struct.pack(">H", ms)

        ll_table = (struct.pack(f">H{n_at}H", n_at, *(lk_offs[i] for i in at)) +
                    bytes(lk_headers) + bytes(ext_records) + bytes(blob_buf))
        header = struct.pack(">IHHH", 0x00010000, sl_off, fl_off, ll_off)
        return header + script_list + feature_list + ll_table


def layout_table(t, lookups, features):
    t.Version = 0x00010000
    t.LookupList = ot.LookupList()
    t.LookupList.Lookup = lookups
    t.LookupList.LookupCount = len(lookups)
    t.FeatureList = ot.FeatureList()
    t.FeatureList.FeatureRecord = []
    for tag in sorted(features):
        r = ot.FeatureRecord()
        r.FeatureTag = tag
        r.Feature = ot.Feature()
        r.Feature.FeatureParams = None
        r.Feature.LookupListIndex = list(features[tag])
        r.Feature.LookupCount = len(r.Feature.LookupListIndex)
        t.FeatureList.FeatureRecord.append(r)
    t.FeatureList.FeatureCount = len(t.FeatureList.FeatureRecord)
    t.ScriptList = ot.ScriptList()
    t.ScriptList.ScriptRecord = []
    for tag in ("DFLT", "cyrl", "grek", "latn", "math"):
        s = ot.ScriptRecord()
        s.ScriptTag = tag
        s.Script = ot.Script()
        s.Script.LangSysRecord = []
        s.Script.LangSysCount = 0
        d = s.Script.DefaultLangSys = ot.DefaultLangSys()
        d.LookupOrder = None
        d.ReqFeatureIndex = 0xFFFF
        d.FeatureIndex = list(range(t.FeatureList.FeatureCount))
        d.FeatureCount = len(d.FeatureIndex)
        t.ScriptList.ScriptRecord.append(s)
    t.ScriptList.ScriptCount = len(t.ScriptList.ScriptRecord)
    return t
