"""Which lookups take the time? profile_font.py [text]"""
import os
import collections, sys, time
import uharfbuzz as hb
import build as B

SANS = "-sans" * (os.environ.get("TEXFONT") == "sans")
font = hb.Font(hb.Face(hb.Blob.from_file_path(f"dist/texfont{SANS}.otf")))
s = sys.argv[1] if len(sys.argv) > 1 else r"Let $x=\frac{-b\pm\sqrt{b^2-4ac}}{2a}$ and $\sum_{i=0}^n x_i^2 \le 1$ so that it ends. " * 10
b = hb.Buffer()
b.add_str(s)
b.guess_segment_properties()
t0, total, n = [0], collections.Counter(), collections.Counter()


def msg(m):
    if m.startswith("start lookup"):
        t0[0] = time.perf_counter()
    elif m.startswith("end lookup"):
        i = int(m.split()[2])
        if i < len(B.e.main):
            x = B.e.main[i]
            total[(B.e.main[x[1]] if x[0] == "same" else x)[3]] += time.perf_counter() - t0[0]
            n[(B.e.main[x[1]] if x[0] == "same" else x)[3]] += 1
    return True


b.set_message_func(msg)
hb.shape(font, b, {})
print(f"{len(s)} chars, {sum(total.values())*1000:.1f} ms")
for k, v in total.most_common(25):
    print(f"{v*1000:7.2f} ms  {n[k]:4}  {k[:60]}")
