"""Edit text in Chromium's textarea with real key events. After every edit the
picture must match the same text loaded from scratch."""
import os
from playwright.sync_api import sync_playwright

EDITS = [  # (typed text, keys pressed afterwards)
    (r"So $\frac{a+b}{\sqrt{c}}$ and on.", []),
    (r"So $\frac{a+b}{\sqrt{c}}$ and on.", ["ArrowLeft"] * 9 + ["Backspace"]),
    (r"So $\frac{a+b}{\sqrt{c}}$ and on.", ["ArrowLeft"] * 9 + ["Backspace", "}"]),
    (r"Then x^2$ is late", ["Home"] + ["ArrowRight"] * 5 + ["$"]),
    (r"Two: $a_1$ and $\sum_{i}^n x$ here", ["Home"] + ["ArrowRight"] * 5 + ["Delete"]),
    (r"Two: a_1$ and $\sum_{i}^n x$ here", ["Home"] + ["ArrowRight"] * 5 + ["$"]),
    (r"$$\int_0^1 f(x)\,dx = \left(\frac{1}{2}\right)^n$$", ["ArrowLeft"] * 4 + ["Backspace", "k"]),
    (r"With $\ce{2H2 + O2 -> 2 H2O}$", ["Backspace"]),
    (r"$\ce{H$, $\ce{H_{2}O}$", ["Backspace", "$"]),
    (r"$\ce{A ->[\Delta][\text{low  heat}] B}$", ["Backspace", "$"]),
    (r"$\ce{H$ $\alpha$", ["Backspace", "$"]),
    (r"$$\ce{1/2 O2 ->[v][^] H2O}$$", ["Backspace", "$"]),
    (r"plain first, \textbf{bold}, then $\alpha", ["$"]),
]
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None, args=["--allow-file-access-from-files"])
    pg = b.new_page(viewport={"width": 1000, "height": 700}, device_scale_factor=2)
    pg.goto(f"file://{os.getcwd()}/tests/editor.html")
    pg.evaluate("document.fonts.ready")
    pg.evaluate("""() => { const t = document.getElementById('t'); t.style.height = '130px'; t.style.caretColor = 'transparent' }""")
    box = pg.locator("#t")
    bad = 0
    for n, (text, keys) in enumerate(EDITS):
        box.fill(""); box.focus()
        steps = [("type", c) for c in text] + [("press", k) for k in keys]
        for i, (how, k) in enumerate(steps):
            pg.keyboard.type(k) if how == "type" else pg.keyboard.press(k)
            # Check both sides of the chemistry transition even when
            # the last dollar falls between regular screenshot samples.
            edge = r"\ce" in text and i in (len(text) - 1, len(text))
            if i % 7 and i < len(steps) - 1 and not edge:
                continue
            suffix = f"-{i}" if edge else ""
            live = box.screenshot(path=f"dist/shots/edit{n}{suffix}.png")
            v, pos = pg.input_value("#t"), pg.evaluate("document.getElementById('t').selectionStart")
            pg.evaluate("""v => { const t = document.getElementById('t'), c = t.cloneNode(); c.id = 'u'; c.value = v; t.after(c); t.style.display = 'none' }""", v)
            fresh = pg.locator("#u").screenshot()
            pg.evaluate("document.getElementById('u').remove(); document.getElementById('t').style.display = ''")
            box.focus()
            pg.evaluate("p => document.getElementById('t').setSelectionRange(p, p)", pos)
            # focus ring differs, so compare the inside
            same = pg.evaluate("""async ([a, b]) => { const px = async d => { const i = await createImageBitmap(await (await fetch('data:image/png;base64,' + d)).blob());
                const c = new OffscreenCanvas(i.width, i.height).getContext('2d'); c.drawImage(i, 0, 0); return c.getImageData(12, 12, i.width - 60, i.height - 40).data };
                const [x, y] = [await px(a), await px(b)]; let d = 0; for (let i = 0; i < x.length; i++) d += Math.abs(x[i] - y[i]) > 60; return d }""",
                               [__import__("base64").b64encode(z).decode() for z in (live, fresh)])
            if same:
                bad += 1
                print("  STALE after", repr(v), same, "subpixels")
                break
    print(f"live editing: {len(EDITS) - bad}/{len(EDITS)}")
    lines = pg.evaluate("""() => { const bad = []; for (const s of document.getElementById('t').defaultValue.split('\\n')) { if (!s) continue;
      const d = document.createElement('div'); d.style.cssText='font:22px TexFont;position:absolute;left:0;top:0;white-space:pre';
      d.textContent = s; document.body.append(d); const r = document.createRange(), n = d.firstChild; let last = -1;
      for (let i = 0; i <= s.length; i++) { r.setStart(n,i); r.setEnd(n,i); const x = r.getBoundingClientRect().x; if (x < last - .5) { bad.push([s, i]); break } last = x }
      d.remove() } return bad }""")
    print("lines where the caret goes backwards:", lines)
    box.fill(r"A long enough line of text that ends with a formula which has to wrap somewhere, $a + b = c + d + e + f + g$ here, and then $x^2$ again.")
    box.screenshot(path="dist/shots/wrap.png")
    b.close()
    raise SystemExit(bool(bad or lines))
