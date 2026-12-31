"""Shape strings and print what the font draws: glyph @ x,y. For debugging."""
import os
import json, sys, time
import uharfbuzz as hb

SANS = "-sans" * (os.environ.get("TEXFONT") == "sans")

face = hb.Face(hb.Blob.from_file_path(f"dist/texfont{SANS}.otf"))
font = hb.Font(face)
pieces = json.load(open(f"dist/pieces{SANS}.json"))


def shape(s):
    b = hb.Buffer()
    b.add_str(s)
    b.guess_segment_properties()
    t = time.perf_counter()
    hb.shape(font, b, {})
    dt = time.perf_counter() - t
    x, end, out, paid = 0, 0, [], False
    for i, p in zip(b.glyph_infos, b.glyph_positions):
        n = font.glyph_to_string(i.codepoint)
        n = pieces.get(n, n)
        if n.startswith(("g", "t_", "dl_", "rad", "acc", "bar", "h", ".")) or n[:4] in ("tbf_", "tit_"):
            out.append((n, x + p.x_offset, p.y_offset))
        # where the pen is left: moves after the width is paid no longer hang from the formula
        if n.startswith("pay_"):
            paid = True
        elif paid and n.startswith("v_"):
            end += int(n[2:])
        elif n != "pad" and not (paid and n == "nul"):
            end, paid = p.y_offset + (int(n[2:]) if n.startswith("v_") else 0), False
        x += p.x_advance
    return out, x, end, len(b.glyph_infos), dt


if __name__ == "__main__":
    for s in sys.argv[1:]:
        out, x, end, n, dt = shape(s)
        print(f"{s}\n  width {x}, final y {end}, {n} glyphs, {dt*1000:.1f} ms")
        print("  " + " ".join(f"{g}@{a},{b}" for g, a, b in out))
