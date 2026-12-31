"""trace.py [regex] < in.txt: the glyph buffer after every lookup that changes it."""
import os
import json, re, sys
import uharfbuzz as hb

SANS = "-sans" * (os.environ.get("TEXFONT") == "sans")
face = hb.Face(hb.Blob.from_file_path(f"dist/texfont{SANS}.otf")); font = hb.Font(face); pieces = json.load(open(f"dist/pieces{SANS}.json"))
b = hb.Buffer(); b.add_str(open("in.txt").read()); b.guess_segment_properties()
last, stage, pat = [None], [0], re.compile(sys.argv[1] if len(sys.argv) > 1 else ".")


def msg(m):
    if m.startswith("end lookup"):
        names = [font.glyph_to_string(i.codepoint) for i in b.glyph_infos]
        # Glyphs that are reused at the end have new names once the pieces hang.
        loose = any(n in pieces.values() for n in names if n != "nul")
        stage[0] = 1 if loose else 2 if stage[0] else 0
        s = " ".join(n for n in (pieces.get(n, n) if stage[0] == 2 else n for n in names) if n not in ("nul", "pad") and pat.search(n))
        if s != last[0]:
            print(m.split()[2], s)
        last[0] = s
    return True


b.set_message_func(msg)
hb.shape(font, b, {})
