"""The same formulas must come out the same from every shaper people have."""
import os
import json, random, subprocess, sys, tempfile

SANS = "-sans" * (os.environ.get("TEXFONT") == "sans")

if sys.argv[1:] and sys.argv[1] == "shape":
    import uharfbuzz as hb
    font = hb.Font(hb.Face(hb.Blob.from_file_path(f"dist/texfont{SANS}.otf")))
    out = []
    for s in json.load(open(sys.argv[2])):
        b = hb.Buffer(); b.add_str(s); b.guess_segment_properties(); hb.shape(font, b, {})
        out.append(" ".join(f"{i.codepoint}:{p.x_offset},{p.y_offset},{p.x_advance}" for i, p in zip(b.glyph_infos, b.glyph_positions)))
    json.dump([hb.version_string(), out], sys.stdout)
    sys.exit()

import test_font as T
import test_chem
T.R.seed(11)
texts = [r"$\begin{matrix} a \\ b+c \end{matrix}$", r"$x_i^2 + \begin{pmatrix} 1 & 2 \\ 3 & 44 \end{pmatrix}$"]
texts += [f"Text ${T.gen(T.R.randint(0, 4))}$ and $${T.gen(3)}$$." for _ in range(400)]
texts += [d + u for d, u, _ in T.MACROS]
texts += [r"$$\underbrace{a_1+\cdots+a_n}_{n\text{ terms}}+\overbrace{x^2}^{r}+\underbrace{b}$$", r"$$\boxed{E=mc^2}+\boxed{\frac1x}$$", r"$$\left\{x\;\middle|\;\frac{x}{2}\right\}$$",
          r"$A\xrightarrow{f\circ g}B\xleftarrow{h}C$", r"$\begin{cases}1&x>0\\0\end{cases}$ $\left(\begin{array}{cc}1&2\\3&4\end{array}\right)$", r"$$\sum_{\substack{i<n\\j<m}}a_{ij}$$",
          r"$$\begin{aligned}f(x)&=1\\&=\prod_{k=1}^{n}\left(1-\frac{x^2}{k^2}\right)\end{aligned}$$", r"$\overset{a}{\to}\underset{b}{+}\widehat{xyz}_{\widetilde{ab}}\sqrt{x_{\sqrt{2}}^{\frac12}}$"]
texts += test_chem.examples()
f = tempfile.NamedTemporaryFile("w", suffix=".json"); json.dump(texts, f); f.flush()
res = {}
for v in ["0.45.0", "0.52.0", "0.54.0", "0.57.0"]:
    p = subprocess.run(["uv", "run", "-q", "--no-project", "--python", "3.12", "--with", f"uharfbuzz=={v}", "python", "tests/test_shapers.py", "shape", f.name], capture_output=True, text=True)
    name, res_ = json.loads(p.stdout)
    res["HarfBuzz " + name] = res_
p = subprocess.run(["tests/harfrust/target/release/hr", f"dist/texfont{SANS}.otf"], input="\n".join(texts), capture_output=True, text=True)
res["HarfRust 0.16.2"] = p.stdout.strip("\n").split("\n")
ref = res["HarfBuzz " + name]
bad = 0
for k, v in res.items():
    if len(v) != len(texts):
        sys.exit(f"{k} returned {len(v)} of {len(texts)} lines")
    d = [t for t, a, b in zip(texts, v, ref) if a != b]
    bad += len(d)
    print(f"{k}: {len(texts) - len(d)}/{len(texts)} same", min(d, key=len)[:160] if d else "")
sys.exit(bool(bad))
