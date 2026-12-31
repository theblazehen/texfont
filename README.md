# TexFont

<a href="https://theblazehen.github.io/texfont/"><img src="docs/demo.webp" width="960" alt="LaTeX being typed into a text box and turning into typeset formulas as each one is closed. Then the box's font is switched to Arial, which shows that the text was LaTeX source all along."></a>

A font that typesets LaTeX as you type. Set a text box in TexFont, type `$\frac{a}{b}$`, and the closing `$` turns it into a fraction. The box still holds your LaTeX: copy it and you get the source back.

**[Try it in your browser](https://theblazehen.github.io/texfont/)** · **[Download the font](https://github.com/theblazehen/texfont/releases/latest)** · **[How it works](#how-it-works)** · **[What it can't do](#what-it-cant-do)**

## Use it

Install `texfont.otf`, choose TexFont as the font in your app ([which apps work](#what-it-cant-do)), and type a formula with its dollar signs. Or put it on a web page:

```html
<style>
  @font-face { font-family: TexFont; src: url(texfont.woff2); }
  textarea { font: 24px/3 TexFont; text-rendering: geometricPrecision; }
</style>
<textarea>Euler: $e^{i\pi}+1=0$</textarea>
```

For slides, `texfont-sans.otf` does the same with sans serif letters. Its name in your app is TexFont Sans.

Leave plenty of line height, because a font can't push lines apart to make room for a tall formula.

| You type | You get |
|---|---|
| `$...$` `\(...\)` | A formula in the line |
| `$$...$$` `\[...\]` | The same in display style, with big operators |
| `\frac` `\sqrt[3]{x}` `\binom` `\left( \right)` `\hat` `\underbrace` | Fractions, roots, stretchy delimiters and accents |
| `\sum` `\int` `\lim` `\xrightarrow` | Operators, with their limits in the right place |
| `\ce{2H2 + O2 -> 2H2O}` `\ce{SO4^2-}` | Chemical formulas and reactions, in text or in math |
| `\mathbb` `\mathcal` `\mathbf` `\text`, Greek, about 450 symbols | Letters and symbols |
| `matrix` `cases` `aligned` `array` `gather` and friends | Up to 10 columns and 20 rows |
| `\newcommand` `\renewcommand` `\def` `\DeclareMathOperator` | Your own macros, with up to 4 arguments, for the rest of the line |
| `\section` `\textbf` `\emph` `\texttt` `\item` `\'e` | Styled text outside formulas |

Press Backspace after a formula and its source comes back, so you can edit it and type the `$` again. `It costs $5 and $6` stays as it is, because a closing `$` can't follow a space.

## How well it works

| Test | Result |
|---|---|
| Formulas in 94 recent arXiv papers it wasn't tuned on | 82,244 of 82,294 typeset in full (99.94%): 75,142 of 75,148 inline, 7,102 of 7,146 displayed |
| 924 sample lines in HarfBuzz 10.2, 12.1, 14.2 and 15.0, and in HarfRust 0.16 | The same glyphs in the same places in all five |
| Shaping a line of 830 characters | about 30 ms |

"Typeset" means that nothing was left as source, not that every formula was compared with TeX by eye. The papers go through [`flatten.js`](site/flatten.js) first, which puts each paragraph on one line and expands package macros. The [demo page](https://theblazehen.github.io/texfont/) does the same when you open a paper there.

## How it works

Fonts can carry rules for replacing and moving glyphs. They exist so that `fi` can become a ligature and Arabic letters can join up. TexFont has about 138,000 of them, and together they lay out math:

1. **Read.** Ligature rules turn `\frac` into one glyph. Contextual rules match up the braces, up to 7 deep, and only accept a formula that is complete.
2. **Measure.** Every piece carries its width as digits, in base 16. The digits are invisible glyphs.
3. **Add.** More rules add those digits up, with carries. That's how the font knows how long to draw a fraction bar, and how far back to go to center the numerator over it.
4. **Draw.** The result is a row of visible glyphs with invisible "move" glyphs in between. Each one hangs from the one before it by mark attachment, the feature that puts an accent on its letter.
5. **Pay.** Hanging glyphs take up no room, so the text after the formula would land on top of it. The font adds up all the moves, in base 16 again, and ends the formula with blanks of that width.

Macros run before all that, as their own little machine: `\newcommand` stores the body, and each use copies it back in with its arguments.

[`src/engine.py`](src/engine.py) is the small assembler the rules are written with, [`src/build.py`](src/build.py) is the math, and [`src/macros.py`](src/macros.py) is the macro machine.

## What it can't do

- **Formulas can't wrap.** If a line breaks in the middle of one, you see its source.
- **No memory between lines.** A macro works on the line that defines it. There's no equation numbering and no `\ref`, other than what the demo page fills in when it opens a paper.
- **Seven levels of nesting.** Deeper than that stays as source.
- **Chemistry.** `\ce` understands a subset of mhchem. Write water as `H2O`, `H_2O` or `H_{2}O`. Use `Na+ + Cl-` for a sum of ions, `Na+Cl-` for adjacent ions and `A ->[H2O][Pt] B` for two arrow labels. A label can also be `\Delta`, `$\Delta$` or `\text{low heat}`. Leave spaces around arrows and write hydrates as `CuSO4.5H2O` or `CuSO4 * 5H2O`. In `[Cl-]` the hyphen is a bond. Write `[Cl^-]` for a charge. Parentheses and brackets can nest three deep. Isotope numbers can have up to three digits each. `<=>` and a single-label `<->` have a fixed width. Variables and other mhchem commands stay as source. A macro can wrap the whole command. Calling a macro inside the argument leaves the expanded source visible.
- **Size.** The OTF is 7.4 MB, and the WOFF2 is 1.34 MB.
- **Screen readers read the source.** They say "dollar backslash frac" instead of the math. On pages that people read, supply MathML as well, as the demo's paper view does, or use MathML, MathJax or KaTeX instead.
- **Safari needs help from the page.** It measures a line by its source, so it can break a formula that would fit, and it widens spaces inside math. In your own pages, set `white-space: pre` on the text box and start each line with the invisible character U+FE0E. Safari is also slow with TexFont, so use it for formulas there and an ordinary font for plain sentences.
- **It depends on the app.** I've tested Chromium, Firefox, Safari 27 and Pango, the text library in GTK apps such as Geany. People report that TextEdit and LibreOffice work too. On Windows, formulas come out right in WPF apps, while RichEdit text boxes show the source. Apps that use the text layout of DirectWrite show most short formulas, but many longer ones still come out as source. I haven't tested Notepad and Word themselves. If you try another app, please [open an issue](https://github.com/theblazehen/texfont/issues) and say what happened.

## Build it

You need [mise](https://mise.jdx.dev/), which brings the rest.

| Command | What it does |
|---|---|
| `mise run build` | Builds `dist/texfont.otf` and `dist/texfont.woff2`, in about 3 minutes |
| `mise run build-sans` | Builds `dist/texfont-sans.otf` and `dist/texfont-sans.woff2` |
| `mise run test` | Layout, typing and macro tests |
| `mise run test-sans` | Layout and typing tests for the sans font |
| `mise run test-shapers` | The same lines through five shapers (needs Rust) |
| `mise run serve` | Serves the site at http://127.0.0.1:8792/ |
| `mise run film` | Renders the video above, music included (needs Chromium and ffmpeg) |

## License

The code is under the [MIT license](LICENSE), and so is [Temml](https://temml.org), which makes the MathML in the demo's paper view. The font is under the [GUST Font License](sources/GUST-FONT-LICENSE.txt), because its letters come from [New Computer Modern](https://ctan.org/pkg/newcomputermodern) by Antonis Tsolomitis and [Latin Modern](https://www.gust.org.pl/projects/e-foundry/latin-modern) by Bogusław Jackowski and Janusz M. Nowacki, which are based on Donald Knuth's Computer Modern. The spacing follows TeX's own font metrics.
