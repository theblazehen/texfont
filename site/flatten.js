// Turns a LaTeX project into lines the font can typeset. The font sees one line
// at a time, so everything that needs memory happens here: \input, the author's
// macros, numbering, references, citations, and joining paragraphs and
// equations into single lines.
//
//   flatten({"main.tex": "...", "refs.bbl": "..."}) -> {blocks: [{kind, text}], dropped: {command: count}}
//   bun flatten.js <folder or .tex> > paper.txt
"use strict";

const flatten = (() => {
  // ---------------------------------------------------------------- scanning
  const CS = /\\(?:[A-Za-z@]+|[^A-Za-z])/y;

  /** End of the {...} that starts at i. */
  function braceEnd(s, i) {
    let depth = 0;
    for (let j = i; j < s.length; j++) {
      const c = s[j];
      if (c === "\\") j++;
      else if (c === "{") depth++;
      else if (c === "}" && !--depth) return j + 1;
    }
    return s.length;
  }

  const skipSpace = (s, i) => { while (i < s.length && /\s/.test(s[i])) i++; return i; };

  // A tie or a command inside \ce can change the meaning of a reaction.
  // Leave normalization to the font, even for an unclosed argument.
  function outsideChem(s, normalize) {
    if (!s.includes("\\ce")) return normalize(s);
    const re = /\\\\|\\ce\s*\{/g;
    let out = "", start = 0;
    for (let m; (m = re.exec(s));) {
      if (m[0] === "\\\\") continue;
      const end = braceEnd(s, re.lastIndex - 1);
      out += normalize(s.slice(start, m.index)) + s.slice(m.index, end).replace(/[\t\n]/g, " ");
      start = re.lastIndex = end;
    }
    return out + normalize(s.slice(start));
  }

  /** The argument at i, a group or one token: [contents, end]. */
  function arg(s, i) {
    i = skipSpace(s, i);
    if (i >= s.length) return ["", i];
    if (s[i] === "{") { const j = braceEnd(s, i); return [s.slice(i + 1, s[j - 1] === "}" ? j - 1 : j), j]; }
    if (s[i] === "}") return ["", i];
    CS.lastIndex = i;
    const m = CS.exec(s);
    if (m) return [m[0], CS.lastIndex];
    const c = String.fromCodePoint(s.codePointAt(i));
    return [c, i + c.length];
  }

  /** An optional [...] at i: [contents or null, end]. */
  function opt(s, i) {
    const j = skipSpace(s, i);
    if (s[j] !== "[" || /\n\s*\n/.test(s.slice(i, j))) return [null, i];
    let depth = 0;
    for (let k = j; k < s.length; k++) {
      if (s[k] === "\\") k++;
      else if (s[k] === "{" || s[k] === "[") depth++;
      else if ((s[k] === "}" || s[k] === "]") && !--depth) return [s.slice(j + 1, k), k + 1];
    }
    return [null, i];
  }

  /** Joins pieces of TeX, keeping \\in and a following Q apart. */
  function glue(parts) {
    let out = "", cmd = false;
    for (const p of parts) {
      if (!p) continue;
      out += cmd && /^[A-Za-z]/.test(p) ? " " + p : p;
      cmd = /\\[A-Za-z]+$/.test(p.length > 60 ? p.slice(-60) : p);
    }
    return out;
  }

  function args(s, i, n) {
    const out = [];
    while (out.length < n) { const [a, j] = arg(s, i); out.push(a); i = j; }
    return [out, i];
  }

  /** Where the environment opened just before i ends: [contents, end]. */
  function envBody(s, i, name) {
    const re = new RegExp(String.raw`\\(begin|end)\s*\{${name.replace(/[*]/g, "\\*")}\}`, "g");
    re.lastIndex = i;
    for (let depth = 1, m; (m = re.exec(s));) {
      depth += m[1] === "begin" ? 1 : -1;
      if (!depth) return [s.slice(i, m.index), re.lastIndex];
    }
    return [s.slice(i), s.length];
  }

  /** Split at `sep` (a sticky regex), ignoring braces and nested environments. */
  function split(s, sep) {
    const out = [];
    let depth = 0, from = 0;
    for (let i = 0; i < s.length;) {
      sep.lastIndex = i;
      const m = depth ? null : sep.exec(s);
      if (m) { out.push(s.slice(from, i)); i = from = sep.lastIndex; continue; }
      if (s[i] === "\\") {
        CS.lastIndex = i;
        const c = CS.exec(s);
        if (!c) break;
        if (c[0] === "\\begin") depth++; else if (c[0] === "\\end") depth--;
        i = CS.lastIndex;
        continue;
      }
      if (s[i] === "{") depth++; else if (s[i] === "}") depth--;
      i++;
    }
    out.push(s.slice(from));
    return out;
  }
  const ROW = /\\\\\*?(?:\s*\[-?[\d.]+\s*[a-z]+\])?|\\cr(?![A-Za-z])|\\tabularnewline/y, CELL = /&/y;

  // ----------------------------------------------------------------- project
  const stripComments = s => s.replace(/\r\n?/g, "\n").replace(/(\\begin\{(verbatim|lstlisting|Verbatim)\*?\}[\s\S]*?\\end\{\2\*?\})|(?<!\\)((?:\\\\)*)%[^\n]*(?:\n[ \t]*|$)/g, (m, verb, _, bs) => verb || bs)
    .replace(/\\begin\{comment\}[\s\S]*?\\end\{comment\}/g, "").replace(/\\iffalse(?![A-Za-z])[\s\S]*?\\fi(?![A-Za-z])/g, "");

  function project(input) {
    const files = {};
    for (const [name, text] of Object.entries(input)) if (/\.(tex|ltx|sty|cls|bbl)$|^[^.]*$/i.test(name.split("/").pop())) files[name.replace(/^\.\//, "")] = stripComments(text);
    const mains = Object.keys(files).filter(f => !/\.(sty|cls)$/.test(f) && /\\begin\s*\{document\}/.test(files[f]));
    const main = mains.sort((a, b) => /\\documentclass/.test(files[b]) - /\\documentclass/.test(files[a]) || files[b].length - files[a].length)[0];
    if (!main) return { src: Object.keys(files).filter(f => /\.tex$/.test(f)).map(f => files[f]).join("\n\n") || Object.values(files)[0] || "", bbl: "" };
    const dir = main.includes("/") ? main.slice(0, main.lastIndexOf("/") + 1) : "";
    const find = n => { n = n.trim().replace(/^\.\//, ""); for (const c of [n, n + ".tex", dir + n, dir + n + ".tex"]) if (c in files) return files[c]; return ""; };
    const join = (s, d = 0) => d > 8 ? s : s.replace(/\\(?:input|include|subfile)(?![A-Za-z])\s*(?:\{([^}]*)\}|([^\s{}\\]+))/g, (_, a, b) => join(find(a || b), d + 1))
      .replace(/\\(?:sub)?import\*?\s*\{([^}]*)\}\s*\{([^}]*)\}/g, (_, a, b) => join(find(a + b) || find(b), d + 1));
    const src = join(files[main]);
    const local = [...src.matchAll(/\\(?:usepackage|RequirePackage|documentclass)\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}/g)].flatMap(m => m[1].split(",")).map(p => find(p.trim() + ".sty")).join("\n");
    const bbl = files[main.replace(/\.\w+$/, ".bbl")] || files[Object.keys(files).find(f => /\.bbl$/.test(f))] || "";
    return { local, src, bbl };
  }

  // ------------------------------------------------------------------ macros
  // What common packages define, in terms of what the font knows. ASCII only, as
  // Bun writes other characters in raw strings as \u escapes.
  const PACKAGES = String.raw`
    \newcommand{\ketbra}[2]{\ket{#1}\bra{#2}} \newcommand{\mel}[3]{\langle #1|#2|#3\rangle} \newcommand{\ev}[1]{\langle #1\rangle}
    \newcommand{\innerproduct}[2]{\langle #1|#2\rangle} \newcommand{\ip}[2]{\langle #1|#2\rangle} \newcommand{\dyad}[1]{\ket{#1}\bra{#1}}
    \newcommand{\Ket}[1]{\left|#1\right\rangle} \newcommand{\Bra}[1]{\left\langle #1\right|} \newcommand{\Braket}[1]{\left\langle #1\right\rangle}
    \newcommand{\dv}[2]{\frac{\mathrm{d}#1}{\mathrm{d}#2}} \newcommand{\pdv}[2]{\frac{\partial #1}{\partial #2}} \newcommand{\dd}{\,\mathrm{d}}
    \newcommand{\faktor}[2]{#1/#2} \newcommand{\nicefrac}[2]{#1/#2} \newcommand{\sfrac}[2]{#1/#2} \newcommand{\cancel}[1]{#1} \newcommand{\order}[1]{\mathcal{O}(#1)}
    \newcommand{\mathpzc}[1]{\mathcal{#1}} \newcommand{\mathbfcal}[1]{\mathcal{#1}} \newcommand{\mathbold}[1]{\bm{#1}} \newcommand{\bold}[1]{\mathbf{#1}} \newcommand{\mathtext}[1]{\text{#1}} \newcommand{\mathnormal}[1]{#1}
    \newcommand{\upmu}{\mu} \newcommand{\uppi}{\pi} \newcommand{\transpose}{\top} \newcommand{\set}[1]{\{#1\}} \newcommand{\given}{\mid} \newcommand{\trace}{\operatorname{tr}} \newcommand{\Trace}{\operatorname{Tr}}
    \newcommand{\widebar}[1]{\overline{#1}} \newcommand{\utilde}[1]{\underline{#1}} \newcommand{\uline}[1]{#1} \newcommand{\lvertiii}{\|} \newcommand{\rvertiii}{\|}
    \newcommand{\operatornamewithlimits}[1]{\operatorname*{#1}} \newcommand{\Mod}[1]{\pmod{#1}} \newcommand{\textsuperscript}[1]{$^{\text{#1}}$} \newcommand{\textsubscript}[1]{$_{\text{#1}}$}
    \newcommand{\qedhere}{\square} \newcommand{\qedsymbol}{\square} \newcommand{\eps}{\epsilon} \newcommand{\oiint}{\oint} \newcommand{\mathbbold}[1]{\mathbb{#1}} \newcommand{\dotsm}{\cdots}
    \newcommand{\num}[1]{#1} \newcommand{\ang}[1]{#1^\circ} \newcommand{\numrange}[2]{#1\text{--}#2} \newcommand{\Longmapsto}{\Longrightarrow} \newcommand{\ie}{i.e.} \newcommand{\eg}{e.g.}
    \newcommand{\Hat}{\hat} \newcommand{\Tilde}{\tilde} \newcommand{\Bar}{\bar} \newcommand{\Vec}{\vec} \newcommand{\Dot}{\dot} \newcommand{\Ddot}{\ddot} \newcommand{\Check}{\check} \newcommand{\Breve}{\breve} \newcommand{\Acute}{\acute} \newcommand{\Grave}{\grave} \newcommand{\etal}{et al.} \newcommand{\arcsec}{^{\prime\prime}} \newcommand{\arcmin}{^\prime} \newcommand{\farcs}{.\!^{\prime\prime}} \newcommand{\farcm}{.\!^\prime} \newcommand{\scaleto}[2]{#1} \newcommand{\Call}[2]{\text{#1}(#2)} \newcommand{\ac}[1]{#1} \newcommand{\acp}[1]{#1s} \newcommand{\acs}[1]{#1} \newcommand{\PV}{\mathrm{PV}} \newcommand{\xlongrightarrow}[1]{\xrightarrow{#1}} \newcommand{\xlongleftarrow}[1]{\xleftarrow{#1}} \newcommand{\xrightharpoonup}[1]{\xrightarrow{#1}} \newcommand{\xhookrightarrow}[1]{\xrightarrow{#1}} \newcommand{\xmapsto}[1]{\xrightarrow{#1}} \newcommand{\xleftrightarrow}[1]{\overset{#1}{\longleftrightarrow}} \newcommand{\fs}{.\!^{\mathrm{s}}} \newcommand{\slashed}[1]{\not{#1}} \newcommand{\degr}{^\circ} \newcommand{\underaccent}[2]{\underline{#2}} \newcommand{\overleftrightarrow}[1]{\overline{#1}} \newcommand{\overrightarrow}[1]{\vec{#1}} \newcommand{\Bbb}[1]{\mathbb{#1}} \newcommand{\EuScript}[1]{\mathcal{#1}} \newcommand{\mathpalette}[2]{#1{}{#2}} \newcommand{\vb}[1]{\mathbf{#1}} \newcommand{\vu}[1]{\hat{\mathbf{#1}}} \newcommand{\va}[1]{\vec{\mathbf{#1}}}
    \newcommand{\prescript}[3]{{}^{#1}_{#2}#3} \newcommand{\overbracket}[1]{\overline{#1}} \newcommand{\underbracket}[1]{\underline{#1}} \newcommand{\overparen}[1]{\widehat{#1}} \newcommand{\textcelsius}{$^\circ$C}
    \newcommand{\arrowvert}{|} \newcommand{\rq}{'} \newcommand{\slash}{/} \newcommand{\textasciitilde}{\~{}} \newcommand{\textunderscore}{\_} \newcommand{\textgreater}{>} \newcommand{\textless}{<}`;
  const CSN = String.raw`\\(?:[A-Za-z@]+|[^A-Za-z\s])`;
  const DEF = new RegExp(String.raw`\\(?:(newcommand|renewcommand|providecommand|DeclareRobustCommand|DeclareDocumentCommand|NewDocumentCommand|RenewDocumentCommand)\*?\s*(?:\{\s*(${CSN})\s*\}|(${CSN}))` +
    String.raw`|DeclareMathOperator(\*?)\s*(?:\{\s*(${CSN})\s*\}|(${CSN}))|(?:def|gdef|edef|xdef)\s*(${CSN})((?:#\d)*)\s*(?=\{)|let\s*(${CSN})\s*=?\s*(${CSN})` +
    String.raw`|DeclarePairedDelimiterX?\s*\{?\s*(${CSN})\s*\}?|(?:re)?newenvironment\*?\s*\{([^}]*)\}|(?:newtheorem|declaretheorem)(\*?)|(?:long|global|protected|outer)(?=\s*\\))`, "g");

  function definitions(s, defs, thms) {
    const out = [];
    let i = 0;
    DEF.lastIndex = 0;
    for (let m; (DEF.lastIndex = i, m = DEF.exec(s));) {
      out.push(s.slice(i, m.index));
      let j = DEF.lastIndex, n, dflt, body;
      if (m[1]) {
        const name = m[2] || m[3];
        if (m[1].endsWith("DocumentCommand")) {
          let spec;
          [spec, j] = arg(s, j);
          [body, j] = arg(s, j);
          const kinds = spec.replace(/\{[^}]*\}/g, "").replace(/\s|\+/g, "");
          defs[name] = { spec: kinds, defaults: [...spec.matchAll(/O\s*\{([^}]*)\}/g)].map(x => x[1]), body };
        } else {
          [n, j] = opt(s, j);
          [dflt, j] = n === null ? [null, j] : opt(s, j);
          [body, j] = arg(s, j);
          if (m[1] !== "providecommand" || !defs[name]) defs[name] = { n: +n || 0, dflt, body };
        }
      } else if (m[5] || m[6]) {
        [body, j] = arg(s, j);
        defs[m[5] || m[6]] = { n: 0, dflt: null, body: `\\operatorname${m[4]}{${body}}` };
      } else if (m[7]) {
        [body, j] = arg(s, j);
        defs[m[7]] = { n: m[8].length / 2, dflt: null, body };
      } else if (m[9]) {
        if (m[9] !== m[10]) defs[m[9]] = defs[m[10]] || { n: 0, dflt: null, body: m[10], final: true }; // the original, even if redefined later
      } else if (m[11]) {
        let count;
        [count, j] = opt(s, j);
        [[n, dflt], j] = args(s, j, 2);
        if (count !== null) { [body, j] = arg(s, j); defs[m[11]] = { n: +count || 1, dflt: null, body: `\\left${n} ${body.replace(/\\(?:delimsize|nonscript|mathopen|mathclose)(?![A-Za-z])/g, "")} \\right${dflt}`, pair: [n, dflt] }; }
        else defs[m[11]] = { n: 1, dflt: null, body: `${n} #1 ${dflt}`, pair: [n, dflt] };
      } else if (m[12] !== undefined) {
        [n, j] = opt(s, j);
        [dflt, j] = n === null ? [null, j] : opt(s, j);
        [[body, m[0]], j] = args(s, j, 2);
        defs["\\begin{" + m[12] + "}"] = { n: +n || 0, dflt, body };
        defs["\\end{" + m[12] + "}"] = { n: 0, dflt: null, body: m[0] };
      } else if (m[13] !== undefined) {
        let name, shared, title, within;
        const declare = m[0].includes("declare");
        [shared, j] = declare ? opt(s, j) : [null, j];
        [name, j] = arg(s, j);
        if (declare) {
          if (shared === null) [shared, j] = opt(s, j);
          const get = k => (new RegExp(`(?:^|,)\\s*${k}\\s*=\\s*(\\{[^}]*\\}|[^,]*)`).exec(shared || "") || [])[1]?.replace(/[{}]/g, "").trim();
          title = get("name") || get("title") || name[0].toUpperCase() + name.slice(1);
          within = get("numberwithin") || get("within") || get("parent");
          shared = get("sibling") || get("numberlike") || get("sharenumber");
        } else {
          [shared, j] = opt(s, j);
          [title, j] = arg(s, j);
          [within, j] = opt(s, j);
        }
        thms[name] = { title, shared, within, starred: m[13] === "*" };
      }
      i = j;
    }
    out.push(s.slice(i));
    for (const m of s.matchAll(/\\(?:DeclareMathAlphabet|DeclareSymbolFontAlphabet)\*?\s*\{?\s*(\\[A-Za-z]+)/g)) defs[m[1]] ??= { n: 1, dflt: null, body: "\\mathcal{#1}" };
    for (const d of Object.values(defs)) if (/\\romannumeral\s*#1/.test(d.body)) d.body = "\\ROMAN{#1}";
    // macros that do layout or bookkeeping by TeX tricks are better left unknown
    for (const n of Object.keys(defs)) if (/@|\\(?:csname|expandafter|setbox|futurelet|halign|if[a-z]*(?![A-Za-z]))/.test(defs[n].body)) delete defs[n];
    return out.join("");
  }

  function expand(s, defs, depth = 0, budget = { n: 200000 }) {
    const out = [];
    const re = /\\(?:(?:begin|end)\s*\{[^{}]*\}|[A-Za-z@]+|[^A-Za-z])/g;
    let i = 0;
    for (let m; (re.lastIndex = i, m = re.exec(s));) {
      const name = m[0].replace(/\s/g, "") || m[0], d = Object.hasOwn(defs, name) ? defs[name] : null;
      if (!d && name === "\\ce") {
        const j = skipSpace(s, re.lastIndex);
        if (s[j] === "{") re.lastIndex = braceEnd(s, j);
      }
      if (!d || depth > 30 || budget.n-- <= 0) { out.push(s.slice(i, re.lastIndex)); i = re.lastIndex; continue; }
      out.push(s.slice(i, m.index));
      let j = re.lastIndex;
      if (d.final) { out.push(d.body); i = j; continue; }
      const a = [];
      if (d.spec !== undefined) {
        let k = 0;
        for (const c of d.spec) {
          let v;
          if (c === "m") [v, j] = arg(s, j);
          else if (c === "s") { v = s[j] === "*" ? "\\BooleanTrue" : "\\BooleanFalse"; if (s[j] === "*") j++; }
          else { [v, j] = opt(s, j); if (v === null) v = c === "O" ? d.defaults[k] ?? "" : "\\NoValue"; if (c === "O") k++; }
          a.push(v);
        }
      } else {
        if (d.pair) {
          if (s[j] === "*") j++;
          let size;
          [size, j] = opt(s, j);
        }
        if (d.n && d.dflt !== null) { const [v, k] = opt(s, j); a.push(v === null ? d.dflt : v); j = k; }
        while (a.length < d.n) { const [v, k] = arg(s, j); a.push(v); j = k; }
      }
      let body = d.body.replace(/(\\[A-Za-z]+)?#(\d)/g, (_, c = "", k) => { const v = a[k - 1] ?? ""; return c + (c && /^[A-Za-z]/.test(v) ? " " : "") + v; });
      // \IfValueTF{arg}{yes}{no} and its relatives
      for (let m; d.spec && (m = /\\If(Boolean|Value|NoValue)(TF|T|F)(?![A-Za-z])/.exec(body));) {
        const [t, k] = arg(body, m.index + m[0].length), [parts, end] = args(body, k, m[2].length);
        const none = t.trim() === "\\NoValue", yes = m[1] === "Boolean" ? t.trim() === "\\BooleanTrue" : m[1] === "Value" ? !none : none;
        body = body.slice(0, m.index) + (m[2] === "TF" ? parts[yes ? 0 : 1] : yes === (m[2] === "T") ? parts[0] : "") + body.slice(end);
      }
      body = body.replace(/\\NoValue(?![A-Za-z])/g, "");
      // a body that ends in another macro reads its arguments from what follows
      const last = /\\[A-Za-z]+\s*$/.exec(body), ld = last && Object.hasOwn(defs, last[0].trim()) && last[0].trim() !== name ? defs[last[0].trim()] : null;
      if (ld && (ld.n || ld.spec)) {
        s = body + s.slice(j);
        const inner = Object.fromEntries(Object.entries(defs));
        delete inner[name];
        out.push(expand(s, defs, depth + 1, budget));
        return glue(out);
      }
      let scope = defs;
      if (body.includes(name)) { scope = { ...defs }; delete scope[name]; }
      body = expand(body, scope, depth + 1, budget);
      out.push(body);
      i = j;
    }
    out.push(s.slice(i));
    return glue(out);
  }

  // ------------------------------------------------------------------- tables
  const DISPLAY = { equation: 1, "equation*": 0, align: 1, "align*": 0, gather: 1, "gather*": 0, multline: 1, "multline*": 0, eqnarray: 1, "eqnarray*": 0, flalign: 1, "flalign*": 0,
    alignat: 1, "alignat*": 0, displaymath: 0, dmath: 1, "dmath*": 0, math: 0, IEEEeqnarray: 1, "IEEEeqnarray*": 0 };
  const DROP = { vspace: 1, hspace: 1, vskip: 0, setlength: 2, addtolength: 2, setcounter: 2, addtocounter: 2, stepcounter: 1, refstepcounter: 1, includegraphics: 1, includepdf: 1, pagestyle: 1, thispagestyle: 1, color: 1,
    definecolor: 3, colorlet: 2, rowcolor: 1, cellcolor: 1, columncolor: 1, rowcolors: 3, fontsize: 2, rule: 2, raisebox: 1, hypersetup: 1, bibliographystyle: 1, addcontentsline: 3, addtocontents: 2, markboth: 2, markright: 1,
    captionsetup: 1, usetikzlibrary: 1, tikzset: 1, lstset: 1, thanks: 1, nocite: 1, todo: 1, index: 1, phantom: 1, hphantom: 1, vphantom: 1, graphicspath: 1, usepackage: 1, RequirePackage: 1, newcounter: 1, newlength: 1,
    renewenvironment: 3, setlist: 1, allowdisplaybreaks: 0, numberwithin: 2, counterwithin: 2, theoremstyle: 1, crefname: 3, Crefname: 3, cmidrule: 1, cline: 1, addlinespace: 0, specialrule: 3, arraystretch: 0, hyphenation: 1,
    affiliation: 1, institute: 1, email: 1, address: 1, orcidlink: 1, orcid: 1, date: 1, keywords: 1, ccsdesc: 1, acmConference: 3, setcopyright: 1, copyrightyear: 1, acmYear: 1, acmDOI: 1, acmISBN: 1, icmltitlerunning: 1,
    titlerunning: 1, authorrunning: 1, pacs: 1, preprint: 1, footnotemark: 0, input: 1, bibliography: 0, printbibliography: 0, addbibresource: 1, pdfbookmark: 2, textcolor: 1, colorbox: 1, fcolorbox: 2, resizebox: 2, scalebox: 1,
    parbox: 1, hyperlink: 1, hypertarget: 1, pgfplotsset: 1, usepgfplotslibrary: 1, DeclareSymbolFont: 4, SetMathAlphabet: 5, DeclareMathAlphabet: 5, DeclareMathSymbol: 4, DeclareFontFamily: 3, DeclareFontShape: 6, multirow: 2, rotatebox: 1,
    makecell: 0, tcbox: 0, linewidth: 0, textwidth: 0, columnwidth: 0, enlargethispage: 1, linespread: 1, AtBeginDocument: 1, looseness: 0, newtcolorbox: 2, tcbset: 1, algnewcommand: 2, algrenewcommand: 2, foreignlanguage: 1, selectlanguage: 1, label: 1, ifthenelse: 3, vadjust: 1 };
  const STYLE = { textbf: "textbf", bfseries: "textbf", bf: "textbf", textit: "emph", emph: "emph", em: "emph", itshape: "emph", it: "emph", sl: "emph", textsl: "emph", slshape: "emph", texttt: "texttt", ttfamily: "texttt", tt: "texttt",
    textsf: "textsf", sffamily: "textsf", sf: "textsf", textsc: "textsc", scshape: "textsc", sc: "textsc", textrm: "", textnormal: "", text: "", mbox: "", hbox: "", textup: "", normalfont: "", rmfamily: "", rm: "", upshape: "", mdseries: "", textmd: "" };
  const SYMBOL = { ldots: "…", dots: "…", textellipsis: "…", S: "§", P: "¶", copyright: "©", pounds: "£", textbullet: "•", textendash: "–", textemdash: "—", textregistered: "®", textdegree: "°", TeX: "TeX", LaTeX: "LaTeX", LaTeXe: "LaTeX2e",
    BibTeX: "BibTeX", textbackslash: "\\", textquotedblleft: "“", textquotedblright: "”", textquoteleft: "‘", lq: "‘", textquoteright: "’", textquotesingle: "'", textquotedbl: "\"", textasciicircum: "^", textbar: "|", dag: "†", ddag: "‡", quad: "  ", qquad: "    ",
    enspace: " ", thinspace: " ", o: "ø", O: "Ø", l: "ł", L: "Ł", ss: "ß", ae: "æ", AE: "Æ", oe: "œ", OE: "Œ", aa: "å", AA: "Å", i: "ı", j: "j", bibinitperiod: ".", bibinitdelim: " ", bibnamedelima: " ", bibnamedelimc: " ", bibnamedelimd: " ", bibnamedelimb: " ", bibnamedelimi: " ", bibrangedash: "–",
    textcopyright: "©", texteuro: "€", euro: "€", today: "", lbrack: "[", rbrack: "]", textasteriskcentered: "∗", guillemotleft: "«", guillemotright: "»", space: " ", newline: " ", linebreak: " ", hfill: "  ", hfil: " ", hskip: "", textminus: "−", And: ", ", AND: ", ", and: ", " };
  const COMBINE = { "'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", "=": "\u0304", ".": "\u0307", u: "\u0306", v: "\u030C", H: "\u030B", c: "\u0327", k: "\u0328", r: "\u030A", d: "\u0323", b: "\u0331" };
  const LEVEL = { part: 0, chapter: 0, section: 1, subsection: 2, subsubsection: 3, paragraph: 4, subparagraph: 4 };
  const PLURAL = s => /s$/.test(s) ? s : /y$/.test(s) ? s.slice(0, -1) + "ies" : s + "s";
  const UNIT = { meter: "m", metre: "m", second: "s", gram: "g", kilogram: "kg", kelvin: "K", ampere: "A", mole: "mol", hertz: "Hz", newton: "N", pascal: "Pa", joule: "J", watt: "W", volt: "V", ohm: "Ω", tesla: "T", gauss: "G", bar: "bar", bit: "bit",
    byte: "B", electronvolt: "eV", eV: "eV", minute: "min", hour: "h", day: "d", liter: "L", litre: "L", degreeCelsius: "°C", celsius: "°C", degree: "°", percent: "%", angstrom: "Å", decibel: "dB", farad: "F", henry: "H", weber: "Wb", parsec: "pc", radian: "rad",
    kilo: "k", mega: "M", giga: "G", tera: "T", milli: "m", micro: "µ", nano: "n", pico: "p", femto: "f", centi: "c", kibi: "Ki", mebi: "Mi", gibi: "Gi", per: "/", squared: "²", cubed: "³", square: "", cubic: "", of: "",
    nm: "nm", um: "µm", mm: "mm", cm: "cm", km: "km", ms: "ms", us: "µs", ns: "ns", ps: "ps", fs: "fs", MHz: "MHz", GHz: "GHz", THz: "THz", kHz: "kHz", Hz: "Hz", mW: "mW", uW: "µW", K: "K", mK: "mK", GeV: "GeV", MeV: "MeV", TeV: "TeV", keV: "keV", meV: "meV" };
  const unit = s => s.replace(/\\([A-Za-z]+)\s*/g, (_, c) => UNIT[c] ?? c).replace(/[{}~]/g, "").replace(/\./g, " ").trim();

  // --------------------------------------------------------------- converter
  class Paper {
    constructor(thms, bib) {
      Object.assign(this, { thms, bib, blocks: [], cur: [], dropped: {}, labels: {}, count: {}, secs: [0, 0, 0, 0], appendix: false, notes: [], lists: [], lastNum: "", lastKind: "", within: null, pending: null, cited: [] });
    }

    // --- output: a run is {t: text, st: style} or {m: formula}
    text(t, st = "") {
      if (!t) return;
      const l = this.cur[this.cur.length - 1];
      if (l && l.st === st && l.t !== undefined) l.t += t; else this.cur.push({ t, st });
    }
    math(m) { if (m.trim()) this.cur.push({ m: m.trim() }); }
    flush(kind = this.para || "p", extra) {
      const text = outsideChem(this.render(this.cur), t => t.replace(/[ \t\n]+/g, " ")).trim();
      this.cur = [];
      const label = this.pending;
      if (!text) return;
      this.pending = null;
      this.blocks.push({ kind: label ? "item" : kind, text: (label || "") + text, ...extra });
    }
    /** Styled text is wrapped word by word, so that a line can break between words. */
    render(runs, inMath = false) {
      return runs.map(r => {
        if (r.raw !== undefined) return inMath ? r.raw.replace(/\$\$?/g, " ") : r.raw;
        if (r.m !== undefined) return inMath ? " " + r.m + " " : "$" + r.m + "$";
        if (inMath) {
          const t = r.t.replace(/\s+/g, " ").replace(/[%&#_$]/g, "\\$&").replace(/[{}\\^](?![%&#_$])/g, "");
          return t ? `\\${r.st || "text"}{${t}}` : "";
        }
        if (!r.st) return r.t.replace(/\$/g, "\\$");
        return r.t.replace(/[^\s\u00A0]+/g, w => `\\${r.st}{${w.replace(/[{}\\]/g, "").replace(/\$/g, "\\$")}}`);
      }).join("");
    }
    inner(s, st = "", inMath = false) {
      const { cur, blocks, pending } = this;
      this.cur = []; this.blocks = []; this.pending = null;
      this.walk(s, st);
      const runs = this.cur;
      if (this.blocks.length) runs.unshift({ raw: this.blocks.map(b => b.text).join(" ") + " " });
      Object.assign(this, { cur, blocks, pending });
      return this.render(runs, inMath);
    }
    line(s, st) { return outsideChem(this.inner(s, st), t => t.replace(/\s+/g, " ")).trim(); }
    /** Like walk, for text that ends up inside the current block. */
    inline(s, st) {
      const { blocks, pending, cur } = this;
      this.blocks = []; this.cur = []; this.pending = null;
      this.walk(s, st);
      this.flush();
      const got = this.blocks;
      Object.assign(this, { blocks, pending, cur });
      this.cur.push({ raw: got.map(b => b.text).join(" ") });
    }
    drop(c) { this.dropped[c] = (this.dropped[c] || 0) + 1; }

    // --- numbers
    secNum(level) {
      const n = this.secs.slice(0, level);
      return n.map((x, i) => i === 0 && this.appendix ? String.fromCharCode(64 + x) : x).join(".");
    }
    step(name, kind = name, within = null) {
      this.count[name] = (this.count[name] || 0) + 1;
      const pre = within ? this.secNum(LEVEL[within] || 1) + "." : "";
      this.lastNum = pre + this.count[name];
      this.lastKind = kind;
      return this.lastNum;
    }
    label(key) { this.labels[key.trim()] = [this.lastNum, this.lastKind]; }

    section(cmd, s, i) {
      const star = s[i] === "*";
      if (star) i++;
      let title, short;
      [short, i] = opt(s, i);
      [title, i] = arg(s, i);
      const level = LEVEL[cmd];
      this.flush();
      if (level === 4) {
        this.text(this.line(title).replace(/\$/g, "$"), "textbf");
        const r = this.cur.pop();
        this.cur = [];
        this.walk(title, "textbf");
        this.text("  ");
        return i;
      }
      let num = "";
      if (!star && level) {
        this.secs[level - 1]++;
        this.secs.fill(0, level);
        for (const [n, t] of Object.entries(this.thms)) if (t.within && LEVEL[t.within] >= level) this.count[t.shared || n] = 0;
        if (this.within && level === 1) this.count.equation = 0;
        num = this.secNum(level);
        this.lastNum = num;
        this.lastKind = this.appendix && level === 1 ? "appendix" : "section";
      }
      const name = level <= 1 ? "section" : level === 2 ? "subsection" : "textbf";
      this.walk((num ? num + "  " : "") + title, name);
      this.flush("h" + Math.max(1, level));
      return i;
    }

    // --- math
    fix(s) {
      const out = [];
      let i = 0;
      while (i < s.length) {
        const c = s[i];
        if (c === "{") {
          const j = braceEnd(s, i);
          out.push("{", this.fix(s.slice(i + 1, j - 1)), "}");
          i = j;
          continue;
        }
        if (c === "$") { i++; continue; }
        if (c !== "\\") { out.push(c); i++; continue; }
        CS.lastIndex = i;
        const m = CS.exec(s);
        if (!m) break;
        const cmd = m[0].slice(1), at = i;
        i = CS.lastIndex;
        let a, b, n;
        if (cmd === "over" || cmd === "atop" || cmd === "choose") {
          const f = { over: "frac", atop: "substack", choose: "binom" }[cmd], top = out.join(""), bottom = this.fix(s.slice(i));
          return f === "substack" ? `\\begin{substack}${top} \\\\ ${bottom}\\end{substack}` : `\\${f}{${top}}{${bottom}}`;
        }
        if (cmd === "\\") {
          if (s[i] === "*") i++;
          const [sp, j] = opt(s, i);
          if (sp !== null && /^\s*-?[\d.]+\s*[a-z]+|^\s*\\/.test(sp)) i = j;
          out.push(" \\\\ ");
        } else if (cmd === "begin" || cmd === "end") {
          [a, i] = arg(s, i);
          a = a.trim();
          if (cmd === "begin" && /^tikz/.test(a)) { [, i] = envBody(s, i, a); out.push("\\text{[diagram]}"); continue; }
          a = a.replace(/^([bBpvV]?)NiceMatrix\*?$/, "$1matrix");
          if (cmd === "begin" && /matrix$/.test(a)) [, i] = opt(s, i);
          if (cmd === "begin" && /^(array|tabular|aligned|gathered|split|alignedat|subarray|[bBpvV]?matrix\*?)$/.test(a)) {
            [n, i] = opt(s, i);
            if (a === "array" || a === "tabular") [n, i] = arg(s, i); else if (a === "alignedat" || a === "subarray") [, i] = arg(s, i);
            if (a === "array" || a === "tabular") out.push(`\\begin{array}{${/^[^clr]*l/.test(n) ? "l" : "c"}}`);
          }
          if (a === "array" || a === "tabular") { if (cmd === "end") out.push("\\end{array}"); continue; }
          a = { alignedat: "aligned", split: "aligned", "matrix*": "matrix", "pmatrix*": "pmatrix", "bmatrix*": "bmatrix", "dcases*": "dcases", "cases*": "cases", numcases: "cases", subarray: "substack", psmallmatrix: "smallmatrix", bsmallmatrix: "smallmatrix",
            multlined: "gathered", subequations: "" }[a] ?? a;
          if (Object.hasOwn(DISPLAY, a) || !a) continue;
          out.push(`\\${cmd}{${a}}`);
        } else if (/^xymatrix/.test(cmd)) {
          while (i < s.length && s[i] !== "{") i++;
          [, i] = arg(s, i);
          out.push("\\text{[diagram]}");
        } else if (cmd === "substack") {
          [a, i] = arg(s, i);
          out.push("\\begin{substack}", this.fix(a), "\\end{substack}");
        } else if (cmd === "cases" || cmd === "pmatrix" || cmd === "matrix") {
          [a, i] = arg(s, i);
          out.push(`\\begin{${cmd}}`, this.fix(a), `\\end{${cmd}}`);
        } else if (cmd === "label") { [a, i] = arg(s, i); this.label(a); }
        else if (cmd === "ref" || cmd === "eqref" || cmd === "cref" || cmd === "Cref" || /^cite/.test(cmd)) {
          const cur = this.cur;
          this.cur = [];
          i = this.reference(cmd, s, i);
          out.push(this.render(this.cur, true));
          this.cur = cur;
        } else if (cmd === "tag") { if (s[i] === "*") i++; [a, i] = arg(s, i); this.lastNum = a.replace(/[${}\\]/g, ""); this.lastKind = "equation"; out.push(`\\qquad\\text{(${this.lastNum})}`); }
        else if (/^(nonumber|notag|displaylimits|allowbreak|nobreak|noindent|xspace|protect|centering|small|footnotesize|scriptsize|tiny|normalsize|large|Large|relax|hfill|hfil|strut|mathstrut|break|hline|toprule|midrule|bottomrule|par|left(?=x)|limits|nolimits)$/.test(cmd)) { /* nothing to show */ }
        else if (cmd === "hspace" || cmd === "mspace" || cmd === "vspace") {
          if (s[i] === "*") i++;
          [a, i] = arg(s, i);
          if (cmd !== "vspace") out.push(/^\s*-/.test(a) ? "" : parseFloat(a) >= (/em|cm/.test(a) ? 0.8 : 10) ? "\\quad " : "\\,");
        } else if (cmd === "hskip" || cmd === "mskip" || cmd === "kern" || cmd === "mkern" || cmd === "vskip") {
          const d = /^\s*-?[\d.]+\s*[a-z]+(\s*plus\s*[\d.]+\s*[a-z]+)?(\s*minus\s*[\d.]+\s*[a-z]+)?/.exec(s.slice(i));
          if (d) i += d[0].length;
        } else if (cmd === "text" || cmd === "textrm" || cmd === "textnormal" || cmd === "mbox" || cmd === "hbox" || cmd === "textup" || cmd === "textbf" || cmd === "textit" || cmd === "emph" || cmd === "texttt" || cmd === "textsf" || cmd === "textsc" || cmd === "intertext" || cmd === "shortintertext") {
          [a, i] = arg(s, i);
          out.push(this.inner(a, STYLE[cmd] || "", true));
          if (cmd.endsWith("intertext")) out.push(" \\\\ ");
        } else if (cmd === "mathrm" || cmd === "mathop" || cmd === "operatorname") {
          if (cmd === "operatorname" && s[i] === "*") { out.push("\\operatorname*"); i++; } else out.push("\\" + cmd);
          [a, i] = arg(s, i);
          a = outsideChem(a, t => t.replace(/\\(?:rm|text|mathrm|kern|nolimits|limits)(?![A-Za-z])\s*/g, ""));
          if (/^\{[^{}]*\}$/.test(a)) a = a.slice(1, -1);
          out.push("{", this.fix(a).replace(/^\s+|\s+$/g, ""), "}");
        } else if (cmd === "underbrace" || cmd === "overbrace") {
          [a, i] = arg(s, i);
          out.push(`\\${cmd}{${this.fix(a)}}`);
        } else if (cmd === "ROMAN") { [a, i] = arg(s, i); out.push(`\\text{${roman(a).toUpperCase()}}`); }
        else if (/^(med|thick|thin)muskip$/.test(cmd)) i += /^\s*=?\s*(?:-?[\d.]+\s*mu|\\[a-z]+)?(?:\s*(?:plus|minus)\s*[\d.]+\s*mu)*/.exec(s.slice(i, i + 80))[0].length;
        else if (cmd === "raise" || cmd === "lower") i += /^\s*-?[\d.]*\s*(?:\\[a-z]+|[a-z]{2})?/.exec(s.slice(i, i + 40))[0].length;
        else if (cmd === "space") out.push("\\ ");
        else if (cmd === "secondlabel") [, i] = arg(s, i);
        else if (cmd === "phantomsection") { /* only an anchor */ }
        else if (cmd === "multicolumn") { [[n, , a], i] = args(s, i, 3); out.push(this.fix(a), " &".repeat(Math.max(0, Math.min(40, +n || 1) - 1))); }
        else if (/^(hat|bar|tilde|vec|dot|ddot|check|breve|acute|grave|mathring|widehat|widetilde|overline|underline)$/.test(cmd) && s[skipSpace(s, i)] === "\\") {
          [a, i] = arg(s, i);
          const j = skipSpace(s, i);
          if (s[j] === "{") { [b, i] = arg(s, j); a += `{${b}}`; }
          out.push(`\\${cmd}{${this.fix(a)}}`);
        } else if (cmd === "middle") {
          i = skipSpace(s, i);
          out.push("\\middle");
        } else if (/^[bB]igg?[lrm]?$/.test(cmd)) {
          [a, i] = arg(s, i);
          a = a.trim();
          out.push(/^(\\[A-Za-z]+|\\[|{}]|[()[\]|/<>.])$/.test(a) ? (a === "." ? "" : `\\${cmd}${a}${/[a-z]$/i.test(a) ? " " : ""}`) : this.fix(a));
        } else if (cmd === "sqrt") {
          [n, i] = opt(s, i);
          if (n !== null) { n = n.trim(); out.push(/^[2-9nmkpdqrs]$/.test(n) ? `\\sqrt[${n}]` : `{}^{${this.fix(n)}}\\sqrt`); } else out.push("\\sqrt");
          [a, i] = arg(s, i);
          out.push("{", this.fix(a), "}");
        } else if (cmd === "xrightarrow" || cmd === "xleftarrow") {
          [n, i] = opt(s, i);
          [a, i] = arg(s, i);
          if (!a.replace(/\\[ ,;:!]|\\q?quad|[{}\s~]/g, "")) { out.push(cmd === "xrightarrow" ? "\\longrightarrow " : "\\longleftarrow "); if (n) { out.pop(); out.push(`\\underset{${this.fix(n)}}{\\long${cmd.slice(1)}}`); } }
          else out.push(n ? `\\underset{${this.fix(n)}}{\\${cmd}{${this.fix(a)}}}` : `\\${cmd}{${this.fix(a)}}`);
        } else if (cmd === "SI" || cmd === "qty") {
          if (cmd === "qty" && s[skipSpace(s, i)] !== "{") { // physics' \qty(...)
            i = skipSpace(s, i);
            const close = { "(": ")", "[": "]", "|": "|" }[s[i]];
            let d = 0, j = i + 1;
            for (; j < s.length && (d || s[j] !== close); j++) { if (s[j] === "{" || s[j] === s[i]) d++; else if (s[j] === "}" || s[j] === close) d--; }
            if (close) { out.push("\\left" + s[i], this.fix(s.slice(i + 1, j)), "\\right" + close); i = j + 1; }
            continue;
          }
          [, i] = opt(s, i);
          [[a, b], i] = args(s, i, 2);
          out.push(this.fix(a.replace(/(\d)\s*[eE]\s*([+-]?\d+)/, "$1\\times10^{$2}")), "\\,", `\\text{${unit(b).replace(/%/g, "\\%")}}`);
        } else if (cmd === "si" || cmd === "unit") { [a, i] = arg(s, i); out.push(`\\text{${unit(a)}}`); }
        else if (cmd === "ce") { // Keep the argument intact for the font, including unsupported syntax.
          const j = skipSpace(s, i);
          if (s[j] === "{") i = braceEnd(s, j);
          out.push(s.slice(at, i));
        }
        else if (cmd === "textcolor" || cmd === "colorbox") { [, i] = opt(s, i); [[, a], i] = args(s, i, 2); out.push("{", this.fix(a), "}"); }
        else if (cmd === "ensuremath" || cmd === "smash" || cmd === "mathclap" || cmd === "mathllap" || cmd === "mathrlap" || cmd === "displaystyle" && false) { [, i] = opt(s, i); [a, i] = arg(s, i); out.push("{", this.fix(a), "}"); }
        else if (cmd === "href" || cmd === "hyperlink" || cmd === "hypertarget") { [[, a], i] = args(s, i, 2); out.push(this.fix(a)); }
        else if (cmd === "footnote") { [, i] = arg(s, i); }
        else if (cmd === "'" || cmd === '"' || cmd === "/" || cmd === "-" || cmd === "@") { if (cmd === "'") out.push("'"); }
        else if (cmd === "\n" || cmd === "\t") out.push("\\ ");
        else if (Object.hasOwn(DROP, cmd)) { if (s[i] === "*") i++; [, i] = opt(s, i); [, i] = args(s, i, DROP[cmd]); }
        else out.push(s.slice(at, i));
      }
      return glue(out);
    }
    formula(s, inline = false) {
      if (inline) s = split(s, ROW).join(" ");
      return outsideChem(this.fix(s), t => t.replace(/~/g, " ").replace(/\s+/g, " ").replace(/\{\\displaystyle\s*/g, "{")).trim();
    }
    nextEq() { return this.step("equation", "equation", this.within); }

    display(name, s) {
      const numbered = DISPLAY[name] && !this.sub;
      const star = name.replace("*", "");
      const own = name === "[" ? 0 : numbered;
      const before = this.cur.length;
      let f;
      const num = row => {
        if (/\\tag\*?\s*\{/.test(row) || !own || /\\(?:nonumber|notag)(?![A-Za-z])/.test(row)) return "";
        return "(" + this.nextEq() + ")";
      };
      if (/^(align|flalign|alignat|eqnarray|IEEEeqnarray|gather|multline)$/.test(star)) {
        if (star === "alignat" || star === "IEEEeqnarray") { let j; [, j] = opt(s, 0); [, j] = arg(s, j); s = s.slice(j); }
        let rows = split(s, ROW).filter((r, i, a) => r.trim() || i < a.length - 1);
        if (star === "eqnarray" || star === "IEEEeqnarray") rows = rows.map(r => { const c = split(r, CELL); return c.length > 2 ? c[0] + "&" + c.slice(1).join(" ") : r; });
        if (star === "multline") {
          const n = num(s);
          rows = rows.map((r, i) => this.formula(r) + (n && i === rows.length - 1 ? ` \\qquad ${paren(n)}` : ""));
        } else if (star === "gather") rows = rows.map(r => { const n = num(r); return this.formula(r) + (n ? ` \\qquad ${paren(n)}` : ""); });
        else {
          const cells = rows.map(r => split(r, CELL));
          let width = Math.max(...cells.map(c => c.length));
          width += width % 2;
          rows = rows.map((r, i) => {
            const n = num(r), c = cells[i].map(x => this.formula(x));
            if (!n) return c.join(" & ");
            if (width > 6) return c.join(" & ") + ` \\qquad ${paren(n)}`;
            while (c.length < width + 1) c.push("");
            c[width] = paren(n);
            return c.join(" & ");
          });
        }
        const env = star === "gather" || star === "multline" ? "gathered" : "aligned";
        f = rows.length === 1 ? outsideChem(rows[0], t => t.split(" & ").filter(x => x).join(" ")).replace(/ (\\text\{\([\w.]+\)\})$/, " \\qquad $1") : `\\begin{${env}} ${rows.join(" \\\\ ")} \\end{${env}}`;
      } else {
        const n = num(s);
        f = this.formula(s);
        if (split(f, ROW).length > 1 || split(f, CELL).length > 1) f = `\\begin{aligned} ${f} \\end{aligned}`;
        if (n) f += ` \\qquad ${paren(n)}`;
      }
      f = outsideChem(f, t => t.replace(/\s+/g, " ")).trim();
      void before;
      this.flush();
      if (f) this.blocks.push({ kind: "math", text: `$$${f}$$`, rows: height(f) });
    }

    // --- references
    reference(cmd, s, i, st = "") {
      if (s[i] === "*") i++;
      if (/cite/i.test(cmd)) {
        let a, b, keys;
        const say = t => t.includes("$") || t.includes("\\") ? this.cur.push({ raw: t }) : this.text(t, st);
        [a, i] = opt(s, i);
        [b, i] = a === null ? [null, i] : opt(s, i);
        [keys, i] = arg(s, i);
        const [pre, post] = b === null ? ["", a || ""] : [a, b];
        const es = keys.split(",").map(k => k.trim()).filter(Boolean).map(k => this.bib[k] || { key: k }).map(e => e.authors ? { ...e, authors: this.line(e.authors) } : e);
        for (const e of es) if (e.key && !this.cited.includes(e.key)) this.cited.push(e.key);
        const tail = (post ? ", " + this.line(post) : ""), head = pre ? this.line(pre) + " " : "";
        const named = es.every(e => e.authors), name = e => e.authors || "[" + (e.num || e.key) + "]", bare = e => e.authors || e.num || e.key;
        if (/author/i.test(cmd)) say(es.map(bare).join(", "));
        else if (/year/i.test(cmd) && named) say((/par/.test(cmd) ? "(" : "") + es.map(e => e.year).join(", ") + (/par/.test(cmd) ? ")" : ""));
        else if (!named || !this.bib.byName) say(/^(citet|textcite|Citet|citealt)/.test(cmd) && named ? es.map(e => `${e.authors} [${e.num}]`).join(", ") + tail : `[${head}${es.map(e => e.num || e.key).join(", ")}${tail}]`);
        else if (/^(citet|textcite|Citet)/.test(cmd) || cmd === "cite" && this.bib.textual) say(head + es.map(e => `${name(e)} (${e.year}${tail})`).join(", "));
        else if (/^citeal/.test(cmd)) say(head + es.map(e => `${e.authors}, ${e.year}`).join("; ") + tail);
        else say(`(${head}${es.map(e => `${e.authors}, ${e.year}`).join("; ")}${tail})`);
        return i;
      }
      let key;
      [key, i] = arg(s, i);
      this.text(`\u0001${cmd}|${key.replace(/\s+/g, "")}\u0002`, st);
      return i;
    }
    resolve(t) {
      return t.replace(/\u0001(\w+)\|([^\u0002]*)\u0002/g, (_, cmd, keys) => {
        const ls = keys.split(",").map(k => this.labels[k] || ["?" + k, ""]);
        const nums = ls.map(l => l[0]);
        const list = nums.length > 2 ? nums.slice(0, -1).join(", ") + ", and " + nums[nums.length - 1] : nums.join(" and ");
        if (cmd === "eqref") return "(" + list + ")";
        if (!/^([cC]|auto|name|v|V)/.test(cmd)) return list;
        const kind = ls[0][1] || "";
        const word = kind === "equation" ? (cmd[0] === "C" ? "Equation" : "Eq.") : kind[0] ? (/^[cv]/.test(cmd) ? kind.toLowerCase() : kind[0].toUpperCase() + kind.slice(1)) : "";
        return ((nums.length > 1 && word ? PLURAL(word.replace(/\.$/, "uation")) : word) + "\u00A0" + (kind === "equation" ? "(" + list + ")" : list)).replace(/^\u00A0/, "");
      });
    }

    // --- tables
    table(s) {
      const rows = split(s, ROW).map(r => split(outsideChem(r, t => t.replace(/\\(?:hline|toprule|midrule|bottomrule|endhead|endfoot|endfirsthead|endlastfoot|centering|small|footnotesize|scriptsize)(?![A-Za-z])(?:\[[^\]]*\])?|\\(?:cmidrule|cline)\s*(?:\([^)]*\))?\s*\{[^}]*\}|\\addlinespace(?:\[[^\]]*\])?/g, "")), CELL).flatMap(c => {
        const m = /^\s*\\multicolumn\s*(?=\{)/.exec(c);
        if (!m) return [c];
        const [[n, , x]] = args(c, m[0].length, 3);
        return [x, ...Array(Math.max(0, Math.min(40, +n || 1) - 1)).fill("")];
      })).filter(r => r.some(c => c.trim()));
      if (!rows.length) return;
      const cells = rows.map(r => r.map(c => ({ math: outsideChem(this.inner(c.trim(), "", true), t => t.replace(/\s+/g, " ")).trim(), text: this.line(c) })));
      const cols = Math.max(...cells.map(r => r.length));
      const width = c => c.math.replace(/\\(?:text|textbf|emph|texttt|textsf|textsc|mathrm|mathbf)\{|\\[A-Za-z]+|[{}$^_]/g, m => m.length > 2 && !m.endsWith("{") ? "x" : "").length * .45;
      const total = Array.from({ length: cols }, (_, k) => Math.max(...cells.map(r => r[k] ? width(r[k]) : 0))).reduce((a, b) => a + b + 1, 0);
      this.flush();
      if (cols <= 10 && total < 30 && rows.length <= 20)
        this.blocks.push({ kind: "table", text: `$$\\begin{array}{l} ${cells.map(r => r.map(c => c.math).join(" & ")).join(" \\\\ ")} \\end{array}$$`, rows: rows.length });
      else for (const r of cells) this.blocks.push({ kind: "row", text: r.map(c => c.text).join("  |  ") });
    }

    // --- environments
    env(name, s, i) {
      const star = name.replace(/\*$/, "");
      let body, end, o, a;
      if (Object.hasOwn(DISPLAY, name)) {
        [body, end] = envBody(s, i, name);
        if (name === "math") this.math(this.formula(body)); else this.display(name, body);
        return end;
      }
      if (/^(verbatim|lstlisting|Verbatim|minted|alltt)$/.test(star)) {
        [body, end] = envBody(s, i, name);
        this.flush();
        body = body.replace(/^\s*\[[^\]]*\]/, "").replace(/^\n|\s+$/g, "");
        for (const l of body.split("\n")) this.blocks.push({ kind: "code", text: l.replace(/^\s+/, w => "\u00A0".repeat(w.length)).replace(/[^\s\u00A0]+/g, w => /[{}\\$]/.test(w) ? w.replace(/\$/g, "\\$") : `\\texttt{${w}}`) || "\u00A0" });
        return end;
      }
      if (/^(tikzpicture|pgfpicture|picture|CCSXML|filecontents|overpic|axis|tikzcd|feynman|circuitikz|forest|pspicture)$/.test(star)) {
        [, end] = envBody(s, i, name);
        if (star !== "CCSXML" && star !== "filecontents") { this.flush(); this.blocks.push({ kind: "note", text: "[diagram]" }); }
        return end;
      }
      if (/^(tabular|tabularx|tabulary|longtable|supertabular|array|xltabular|NiceTabular|tblr|longtblr)$/.test(star)) {
        [body, end] = envBody(s, i, name);
        let j = 0;
        if (/[xy]$|^tabular\*$/.test(name) && star !== "tabularx*") [, j] = arg(body, j);
        [, j] = opt(body, j);
        [, j] = arg(body, j);
        this.table(body.slice(j));
        return end;
      }
      if (star === "thebibliography") { [body, end] = envBody(s, i, name); this.references(); return end; }
      if (/^(figure|table|wrapfigure|wraptable|SCfigure|sidewaystable|sidewaysfigure|algorithm|subfigure|subtable|longtable)$/.test(star)) {
        [body, end] = envBody(s, i, name);
        let j = 0;
        [, j] = opt(body, j);
        if (/^(wrap|sub)/.test(star)) { [, j] = args(body, j, star.startsWith("wrap") ? 2 : 1); }
        if (star === "algorithm" && this.thms[star]) return i;
        const was = this.float;
        this.flush();
        this.float = { kind: /alg/.test(star) ? "Algorithm" : /tab/.test(star) ? "Table" : "Figure", sub: star.startsWith("sub") };
        this.walk(body.slice(j));
        this.flush();
        this.float = was;
        return end;
      }
      if (/^(algorithmic|algorithm2e)$/.test(star)) {
        [body, end] = envBody(s, i, name);
        this.algorithm(body.replace(/^\s*\[[^\]]*\]/, ""));
        return end;
      }
      if (/^(itemize|enumerate|description|list|compactitem|compactenum|inparaenum|enumitem|tasks)$/.test(star)) {
        [body, end] = envBody(s, i, name);
        let j = 0;
        [o, j] = opt(body, j);
        if (star === "list") [, j] = args(body, j, 2);
        this.flush();
        const pat = /label\s*=\s*(\{[^}]*\}(?:[^,]*)|[^,]*)/.exec(o || "");
        this.lists.push({ kind: /enum/.test(star) ? "n" : star === "description" ? "d" : "b", n: 0, pat: pat ? pat[1].replace(/^\{|\}$/g, "") : /enum/.test(star) && o && !/=/.test(o) ? o : null });
        this.walk(body.slice(j));
        this.flush();
        this.pending = null;
        this.lists.pop();
        return end;
      }
      if (star === "subequations") {
        [body, end] = envBody(s, i, name);
        const n = this.nextEq(), m = /^\s*\\label\s*\{([^}]*)\}/.exec(body);
        const c = this.count.equation;
        if (m) this.label(m[1]);
        const step = this.nextEq;
        let k = 0;
        this.nextEq = () => { this.lastNum = n + String.fromCharCode(97 + k++); this.lastKind = "equation"; return this.lastNum; };
        this.walk(m ? body.slice(m[0].length) : body);
        this.nextEq = step;
        this.count.equation = c;
        return end;
      }
      const th = this.thms[name] || this.thms[star];
      if (th || star === "proof" || star === "pf") {
        [body, end] = envBody(s, i, name);
        let j = 0;
        [o, j] = opt(body, j);
        this.flush();
        if (th) {
          const root = this.thms[th.shared] || th;
          const n = th.starred || name.endsWith("*") ? "" : "\u00A0" + this.step(th.shared || name, this.line(th.title), root.within);
          this.text(this.line(th.title).replace(/\\\w+\{|\}/g, "") + n, "textbf");
          if (o) { this.text(" ("); this.walk(o); this.text(")"); }
          this.text(".  ", "textbf");
        } else { this.walk(o || "Proof", "emph"); this.text(".  ", "emph"); }
        this.walk(body.slice(j));
        if (!th) this.math("\\square");
        this.flush();
        return end;
      }
      if (/^(abstract|acknowledgments|acknowledgements|acks)$/.test(star)) {
        [body, end] = envBody(s, i, name);
        this.flush();
        this.text(star === "abstract" ? "Abstract" : "Acknowledgments", "textbf");
        this.flush("h3");
        this.walk(body);
        this.flush();
        return end;
      }
      // anything else is a box around ordinary text
      this.flush();
      if (star !== "document") {
        [o, i] = opt(s, i);
        if (/^(minipage|adjustbox|multicols|adjustwidth|spacing|savenotes|tcolorbox|mdframed|framed|scope|thm|IEEEbiography|turn|rotate)$/.test(star) && s[skipSpace(s, i)] === "{" && !/^(tcolorbox|mdframed|framed)$/.test(star)) [, i] = args(s, i, star === "adjustwidth" ? 2 : 1);
      }
      return i;
    }

    algorithm(s) {
      const WORD = { Require: "Require:", Ensure: "Ensure:", Input: "Input:", Output: "Output:", State: "", Statex: "", STATE: "", If: "if", ElsIf: "else if", For: "for", ForAll: "for all", While: "while", Else: "else", EndIf: "end if", EndFor: "end for", EndWhile: "end while",
        Function: "function", EndFunction: "end function", Procedure: "procedure", EndProcedure: "end procedure", Repeat: "repeat", Until: "until", Loop: "loop", EndLoop: "end loop", Return: "return", IF: "if", ELSE: "else", ENDIF: "end if", FOR: "for", ENDFOR: "end for",
        WHILE: "while", ENDWHILE: "end while", REQUIRE: "Require:", ENSURE: "Ensure:", RETURN: "return", KwIn: "Input:", KwOut: "Output:", ELSIF: "else if", REPEAT: "repeat", UNTIL: "until", FORALL: "for all" };
      let depth = 0;
      const re = new RegExp(`\\\\(${Object.keys(WORD).join("|")})(?![A-Za-z])`);
      this.flush();
      for (const piece of s.split(new RegExp(`(?=${re.source})`))) {
        const m = re.exec(piece);
        if (!m || m.index) { this.walk(piece); this.flush(); continue; }
        let j = m[0].length, c = null;
        if (/^(End|END|Else|ELS|Until|UNTIL)/.test(m[1])) depth = Math.max(0, depth - 1);
        this.text("\u00A0".repeat(4 * depth));
        const k = WORD[m[1]];
        if (k) this.text(k + " ", "textbf");
        if (/^(If|ElsIf|For|ForAll|While|Until|IF|ELSIF|FOR|WHILE|Function|Procedure)$/.test(m[1])) { [c, j] = arg(piece, j); this.walk(c); if (/^(Function|Procedure)$/.test(m[1])) { [c, j] = arg(piece, j); this.text("("); this.walk(c); this.text(")"); } }
        this.walk(piece.slice(j));
        this.cur = this.cur.map(r => r.t === undefined ? r : { ...r, t: r.t.replace(/\s*\n\s*/g, " ") });
        const text = outsideChem(this.render(this.cur), t => t.replace(/[ \t\n]+/g, " ")).trimEnd();
        this.cur = [];
        if (text.trim()) this.blocks.push({ kind: "alg", text });
        if (/^(If|ElsIf|Else|For|ForAll|While|Repeat|Loop|Function|Procedure|IF|ELSIF|ELSE|FOR|FORALL|WHILE|REPEAT)$/.test(m[1])) depth++;
      }
    }

    item(s, i) {
      let o;
      [o, i] = opt(s, i);
      this.flush();
      const l = this.lists[this.lists.length - 1] || { kind: "b", n: 0 }, d = Math.max(0, this.lists.length - 1);
      let mark;
      if (o !== null) mark = this.line(o, l.kind === "d" ? "textbf" : "");
      else if (l.kind === "n") {
        const n = ++l.n, abc = String.fromCharCode(96 + n), rom = ["", "i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii", "xiii", "xiv", "xv"][n] || String(n);
        const f = [n + ".", `(${abc})`, rom + ".", abc.toUpperCase() + "."][d % 4];
        mark = l.pat ? this.line(l.pat.replace(/\\(arabic|alph|roman|Alph|Roman)\s*\*?(?:\{\w+\})?/g, (_, k) => ({ arabic: n, alph: abc, Alph: abc.toUpperCase(), roman: rom, Roman: rom.toUpperCase() })[k]).replace(/^([^\\\w]*)([1aAiI])([^\w]*)$/, (_, p, k, q) => p + { 1: n, a: abc, A: abc.toUpperCase(), i: rom, I: rom.toUpperCase() }[k] + q)) : f;
        this.lastNum = mark.replace(/^\(|[.)]+$/g, "").replace(/\\\w+\{|\}/g, "");
        this.lastKind = "item";
      } else mark = d % 2 ? "–" : "•";
      this.pending = "\u00A0".repeat(4 * d) + (mark ? mark + " " : "");
      return i;
    }

    caption(s, i) {
      if (s[i] === "*") i++;
      let o, c;
      [o, i] = opt(s, i);
      [c, i] = arg(s, i);
      const f = this.float || { kind: "Figure" };
      this.flush();
      if (f.sub) {
        this.lastNum = ((this.count[f.kind] || 0) + 1) + String.fromCharCode(97 + (this.subs = (this.subs || 0) + 1) - 1);
        this.lastKind = f.kind;
        this.text(`(${this.lastNum.slice(-1)}) `);
      } else { this.subs = 0; this.text(`${f.kind} ${this.step(f.kind, f.kind)}: `, "textbf"); }
      this.walk(c);
      this.flush("caption");
      return i;
    }

    references() {
      if (this.didRefs || !this.bib.list.length) return;
      this.didRefs = true;
      this.flush();
      this.text("References", "section");
      this.flush("h1");
      for (const e of this.bib.list) {
        if (!this.bib.byName) this.text(`[${e.num}] `);
        this.walk(e.body.replace(/\n\s*\n/g, " "));
        this.flush("ref");
      }
    }

    // --- text
    walk(s, st = "") {
      let i = 0;
      const n = s.length;
      while (i < n) {
        const c = s[i];
        if (c === "\\") {
          CS.lastIndex = i;
          const m = CS.exec(s);
          if (!m) break;
          const at = i;
          i = CS.lastIndex;
          const r = this.command(m[0].slice(1), s, i, st, at);
          i = r.i;
          if (r.st !== undefined) st = r.st;
        } else if (c === "$") {
          const dd = s[i + 1] === "$";
          let j = i + (dd ? 2 : 1), from = j, depth = 0;
          for (; j < n; j++) {
            if (s[j] === "\\") j++;
            else if (s[j] === "{") depth++;
            else if (s[j] === "}") depth--;
            else if (s[j] === "$" && depth <= 0) break;
          }
          // Don't invent a closing dollar after an unfinished argument.
          if (j >= n && /\\ce\s*\{/.test(s.slice(from))) {
            this.cur.push({ raw: s.slice(i) });
            break;
          }
          if (dd) this.display("[", s.slice(from, j)); else this.math(this.formula(s.slice(from, j), true));
          i = j + (dd ? 2 : 1);
        } else if (c === "{") {
          const j = braceEnd(s, i);
          this.walk(s.slice(i + 1, s[j - 1] === "}" ? j - 1 : j), st);
          i = j;
        } else if (c === "}") i++;
        else if (c === "\n" && /^\n[ \t]*\n/.test(s.slice(i, i + 200))) {
          i = skipSpace(s, i);
          if (this.cur.some(r => r.t === undefined || r.t.trim())) this.flush();
        } else if (c === "~") { this.text("\u00A0", st); i++; }
        else if (c === "`" || c === "'") {
          const two = s[i + 1] === c;
          this.text(st === "texttt" ? c : c === "`" ? two ? "“" : "‘" : two ? "”" : "’", st);
          i += two && st !== "texttt" ? 2 : 1;
        } else if (c === "-" && s[i + 1] === "-" && st !== "texttt") { const three = s[i + 2] === "-"; this.text(three ? "—" : "–", st); i += three ? 3 : 2; }
        else if (c === "&") { this.text("  ", st); i++; }
        else {
          let j = i + 1;
          while (j < n && !/[\\${}\n~`'&-]/.test(s[j])) j++;
          this.text(s.slice(i, j), st);
          i = j;
        }
      }
    }

    command(cmd, s, i, st, at) {
      let a, b, o;
      if (Object.hasOwn(COMBINE, cmd) && !(cmd.length === 1 && /[a-zA-Z]/.test(cmd) && s[skipSpace(s, i)] === undefined)) {
        [a, i] = arg(s, i);
        a = a.replace(/^\\([ij])$/, (_, x) => x).replace(/^\{|\}$/g, "") || "";
        if (Object.hasOwn(SYMBOL, a.slice(1)) && a[0] === "\\") a = SYMBOL[a.slice(1)];
        this.text((a[0] ? a[0] + COMBINE[cmd] + a.slice(1) : "").normalize("NFC"), st);
        return { i };
      }
      if (/[^A-Za-z@]/.test(cmd)) {
        if (cmd === "(" || cmd === "[") {
          const close = s.indexOf(cmd === "(" ? "\\)" : "\\]", i), j = close < 0 ? s.length : close;
          if (cmd === "(") this.math(this.formula(s.slice(i, j), true)); else this.display("[", s.slice(i, j));
          return { i: j + 2 };
        }
        if (cmd === "\\") { if (s[i] === "*") i++; const [sp, j] = opt(s, i); if (sp !== null && /^\s*-?[\d.]+/.test(sp)) i = j; this.text(" ", st); return { i }; }
        if ("%&#_${}".includes(cmd)) this.text(cmd, st);
        else if (cmd === "," || cmd === ";" || cmd === ":") this.text("\u00A0", st);
        else if (/\s/.test(cmd)) this.text(" ", st);
        return { i };
      }
      const word = () => { i = /^[ \t]*\n?[ \t]*(?!\n)/.exec(s.slice(i, i + 200)) ? i + /^[ \t]*(?:\n(?![ \t]*\n))?[ \t]*/.exec(s.slice(i, i + 200))[0].length : i; };
      if (Object.hasOwn(SYMBOL, cmd)) {
        if (s.startsWith("{}", i)) i += 2; else if (!/^(quad|qquad|hfill)$/.test(cmd)) word();
        this.text(SYMBOL[cmd], st);
        return { i };
      }
      if (cmd in LEVEL && Object.hasOwn(LEVEL, cmd)) return { i: this.section(cmd, s, i) };
      if (Object.hasOwn(STYLE, cmd)) {
        const style = STYLE[cmd];
        if (/^(text|emph|mbox|hbox)/.test(cmd)) {
          [a, i] = arg(s, i);
          this.walk(a, st === "section" || st === "subsection" ? st : cmd === "emph" && st === "emph" ? "" : style || st);
          return { i };
        }
        word();
        return { i, st: style };
      }
      if (/^(auto|name|page|v|V|c|C|eq|labelc|)ref$|^(paren|text|foot|auto|super|full)?[cC]ite([a-zA-Z]*)$/.test(cmd)) return { i: this.reference(cmd, s, i, st) };
      switch (cmd) {
        case "ROMAN": [a, i] = arg(s, i); this.text(roman(a).toUpperCase(), st); return { i };
        case "begin": [a, i] = arg(s, i); return { i: this.env(a.trim(), s, i) };
        case "end": [a, i] = arg(s, i); if (a.trim() !== "document") this.flush(); return { i };
        case "par": case "bigskip": case "medskip": case "smallskip": case "newpage": case "clearpage": case "cleardoublepage": word(); this.flush(); return { i };
        case "label": [a, i] = arg(s, i); this.label(a); return { i };
        case "item": return { i: this.item(s, i) };
        case "caption": return { i: this.caption(s, i) };
        case "subcaption": case "subfloat": case "subfigure": [, i] = opt(s, i); [, i] = arg(s, i); return { i };
        case "captionof": [a, i] = arg(s, i); o = this.float; this.float = { kind: a === "table" ? "Table" : "Figure" }; i = this.caption(s, i); this.float = o; return { i };
        case "appendix": case "appendices": this.appendix = true; this.secs = [0, 0, 0, 0]; return { i };
        case "bibliography": case "printbibliography": if (cmd[0] === "b") [, i] = arg(s, i); else [, i] = opt(s, i); this.references(); return { i };
        case "footnote": case "footnotetext":
          [, i] = opt(s, i); [a, i] = arg(s, i);
          b = this.notes.push(null);
          this.math(`^{${b}}`);
          this.notes[b - 1] = this.line(a);
          return { i };
        case "url": case "path": case "nolinkurl": [a, i] = arg(s, i); this.text(a.replace(/\\([%#&_~])/g, "$1"), "texttt"); return { i };
        case "href": [[, a], i] = args(s, i, 2); this.walk(a, st); return { i };
        case "hyperref": [o, i] = opt(s, i); [a, i] = arg(s, i); this.walk(a, st); return { i };
        case "texorpdfstring": [[a], i] = args(s, i, 2); this.walk(a, st); return { i };
        case "verb": case "lstinline": {
          if (cmd === "lstinline") [, i] = opt(s, i);
          const q = s[i] === "{" ? "}" : s[i], j = s.indexOf(q, i + 1);
          this.text(s.slice(i + 1, j), "texttt");
          return { i: j + 1 };
        }
        case "ensuremath": [a, i] = arg(s, i); this.math(this.formula(a)); return { i };
        case "SI": case "si": case "qty": case "unit": case "num": case "ce": case "ang": {
          let j = i;
          if (s[j] === "[") [, j] = opt(s, j);
          [, j] = args(s, j, cmd === "SI" || cmd === "qty" ? 2 : 1);
          this.math(this.formula(s.slice(at, j)));
          return { i: j };
        }
        case "enquote": [a, i] = arg(s, i); this.text("“", st); this.walk(a, st); this.text("”", st); return { i };
        case "title": case "icmltitle": [, i] = opt(s, i); [a, i] = arg(s, i); this.title = this.title || a; return { i };
        case "author": [, i] = opt(s, i); [a, i] = arg(s, i); (this.authors = this.authors || []).push(a); return { i };
        case "maketitle": this.heading(); return { i };
        case "qed": this.math("\\square"); return { i };
        case "abstract": if (s[skipSpace(s, i)] === "{") { [a, i] = arg(s, i); this.pendingAbstract = a; } return { i };
        case "bibinfo": case "bibfield": case "bibnamefont": case "bibfnamefont": case "citenamefont": if (cmd === "bibinfo" || cmd === "bibfield") [, i] = arg(s, i); return { i };
        case "hrule": case "vrule": a = /^(?:\s*(?:height|width|depth)\s*-?[\d.]*\s*(?:\\[A-Za-z]+|[a-z]{2}))*\s*/.exec(s.slice(i, i + 90)); return { i: i + a[0].length };
        case "relax": case "noindent": case "indent": case "centering": word(); return { i };
        case "looseness": a = /^\s*=?\s*-?\d+\s?/.exec(s.slice(i, i + 20)); return { i: i + (a ? a[0].length : 0) };
        case "vskip": case "kern": case "hskip": a = /^\s*-?[\d.]*\s*(?:\\\w+|[a-z]{2})?(?:\s*(?:plus|minus)\s*[\d.]+\s*[a-z]{2,4})*/.exec(s.slice(i, i + 60)); return { i: i + (a ? a[0].length : 0) };
        case "newblock": word(); this.text(" ", st); return { i };
      }
      if (Object.hasOwn(DROP, cmd)) {
        if (s[i] === "*") i++;
        for (;;) { const [x, j] = opt(s, i); if (x === null) break; i = j; }
        [, i] = args(s, i, DROP[cmd]);
        if (cmd === "rowcolor" || cmd === "raisebox") [, i] = opt(s, i);
        return { i };
      }
      // math typed in text mode, as \alpha or \times sometimes is
      if (Paper.MATH && Paper.MATH.has(cmd)) { this.math("\\" + cmd); word(); return { i }; }
      if (!/^(small|footnotesize|scriptsize|tiny|normalsize|large|Large|LARGE|huge|Huge|protect|xspace|raggedright|raggedleft|sloppy|hfill|vfill|newline|nobreak|leavevmode|frontmatter|mainmatter|backmatter|tableofcontents|listoffigures|onecolumn|twocolumn|begingroup|endgroup|bgroup|egroup|unskip|ignorespaces|makeatletter|makeatother|centerline|makebox|framebox|fbox|frame|underline|hline|toprule|midrule|bottomrule|null|singlespacing|doublespacing|onehalfspacing|balance|IEEEpeerreviewmaketitle|FloatBarrier|microtypesetup|justifying|flushleft|nolinenumbers|linenumbers|selectfont|boldmath|unboldmath|bibitem|phantomsection|pagebreak|nopagebreak|allowbreak|break|em|sc)$/.test(cmd)) this.drop(cmd);
      if (/^[A-Za-z@]+$/.test(cmd) && s[i] === "[" ) [, i] = opt(s, i);
      word();
      return { i };
    }

    heading() {
      if (this.didTitle || !this.title) return;
      this.didTitle = true;
      this.flush();
      this.walk(this.title.replace(/\\\\(\[[^\]]*\])?/g, " "), "title");
      this.flush("title");
      this.para = "author";
      for (const a of this.authors || []) { this.walk(a.replace(/\\(?:inst|affil|textsuperscript|orcidID|IEEEauthorrefmark|footnotemark)\s*(?:\[[^\]]*\])?\{[^{}]*\}/g, "").replace(/\$\s*\^[^$]*\$/g, "").replace(/\\\\(\[[^\]]*\])?/g, "\n")); this.flush("author"); }
      this.para = "";
      if (this.pendingAbstract) { this.walk(`\\begin{abstract}${this.pendingAbstract}\\end{abstract}`); this.pendingAbstract = null; }
    }
  }

  const roman = n => { let v = +n || 0, r = ""; for (const [k, c] of [[100, "c"], [90, "xc"], [50, "l"], [40, "xl"], [10, "x"], [9, "ix"], [5, "v"], [4, "iv"], [1, "i"]]) while (v >= k) { r += c; v -= k; } return r || String(n); };
  const paren = n => `\\text{${n}}`;
  /** Rough height of a display, in rows. */
  const height = f => { const n = Math.max(1, ...[...f.matchAll(/\\begin\{(?:aligned|gathered|[pbBvV]?matrix|array|d?cases)\}((?:(?!\\begin\{(?:aligned|gathered|array)).)*?)\\end/g)].map(m => split(m[1], ROW).length)); return n; };

  // ------------------------------------------------------------ bibliography
  function bibliography(src, bbl) {
    const list = [], bib = { list, byName: false };
    const text = /\\bibitem/.test(bbl) || /\\entry\s*\{/.test(bbl) ? bbl : src;
    if (/\\entry\s*\{/.test(text) && !/\\bibitem/.test(text)) {
      for (const m of text.matchAll(/\\entry\s*\{([^}]*)\}\{([^}]*)\}[\s\S]*?\\endentry/g)) {
        const e = m[0], field = f => { const k = e.indexOf(`\\field{${f}}`); return k < 0 ? "" : arg(e, k + f.length + 8)[0]; };
        const who = e.indexOf("\\name{author}"), block = who < 0 ? "" : args(e, who + 5, 4)[0][3];
        const fam = [...block.matchAll(/family=\{((?:[^{}]|\{[^{}]*\})*)\}/g)].map(x => x[1]), giv = [...block.matchAll(/giveni=\{((?:[^{}]|\{[^{}]*\})*)\}/g)].map(x => x[1]);
        const year = field("year");
        list.push({ key: m[1], num: list.length + 1, authors: fam.length > 2 ? fam[0] + " et al." : fam.join(" and "), year,
          body: [fam.map((f, k) => (giv[k] ? giv[k] + " " : "") + f).join(", "), year && `(${year})`, field("title"), field("journaltitle") || field("booktitle"), [field("volume"), field("pages")].filter(Boolean).join(", ")].filter(Boolean).join(". ") });
      }
    } else {
      const start = text.search(/\\begin\s*\{thebibliography\}/);
      if (start >= 0) {
        const [body] = envBody(text, text.indexOf("}", start) + 1, "thebibliography");
        for (const piece of body.split(/\\bibitem(?![A-Za-z])/).slice(1)) {
          let j, lab, key;
          [lab, j] = opt(piece, 0);
          [key, j] = arg(piece, j);
          const e = { key: key.trim(), num: list.length + 1, body: piece.slice(j) };
          if (lab) {
            const clean = lab.replace(/\\[A-Za-z]*(?:font|emph|em|protect|natexlab|citeauthoryear|textit)(?![A-Za-z])\s*/g, "").replace(/\\ /g, " ").replace(/\{\s*et~al\.\s*\}|et~al\./g, "et al.");
            const m = /^\{?([\s\S]*?)\}?\s*\(\s*\{?(\d{4}\s*\{?[a-z]?\}?|[^()]{0,24})\}?\s*\)/.exec(clean);
            if (m && m[1].trim()) { e.authors = m[1].replace(/\\&/g, "and").replace(/\s+/g, " ").trim(); e.year = m[2].replace(/[{}\s]/g, ""); }
          }
          list.push(e);
        }
      }
    }
    for (const e of list) bib[e.key] = e;
    bib.byName = list.length > 0 && list.filter(e => e.authors).length > list.length / 2;
    if (/\\bibliographystyle\s*\{[^}]*(?:unsrt|plain|ieee|abbrv|num)/i.test(src) || /\\usepackage\s*\[[^\]]*numbers[^\]]*\]\s*\{natbib\}/.test(src)) bib.byName = false;
    if (/\\documentclass\s*(?:\[[^\]]*\])?\s*\{revtex/.test(src) && !/author-?year/.test(src)) bib.byName = false;
    bib.textual = /\\usepackage\s*(?:\[[^\]]*\])?\s*\{[^}]*natbib/.test(src);
    return bib;
  }

  function flatten(input) {
    const { local = "", src, bbl } = project(input);
    const defs = {}, thms = {};
    definitions(PACKAGES, defs, thms);
    definitions(local, defs, thms);
    const clean = definitions(src, defs, thms);
    // what the font already does, whatever a style file says
    for (const c of ["emph", "textbf", "section", "subsection", "subsubsection", "paragraph", "cite", "citep", "citet", "ref", "eqref", "label", "footnote", "caption", "item", "maketitle", "title", "author", "abstract", "thanks", "frac", "bibliography", "thebibliography", "href", "url", "and", "And", "AND", "appendix", "small", "large", "Large", "normalsize", "footnotesize"])
      delete defs["\\" + c];
    for (const c of ["abstract", "document", "figure", "table", "proof", "thebibliography"]) { delete defs[`\\begin{${c}}`]; delete defs[`\\end{${c}}`]; }
    for (const [n, t] of Object.entries({ theorem: "Theorem", lemma: "Lemma", definition: "Definition", corollary: "Corollary", proposition: "Proposition", remark: "Remark", example: "Example" })) thms[n] ??= { title: t };
    const p = new Paper(thms, bibliography(expand(src, defs), expand(bbl, defs)));
    if (/\\numberwithin\s*\{equation\}\s*\{section\}|\\counterwithin\*?\s*\{equation\}\s*\{section\}/.test(src)) p.within = "section";
    const start = clean.search(/\\begin\s*\{document\}/);
    if (start >= 0) for (const m of clean.slice(0, start).matchAll(/\\(title|author|icmltitle|abstract)(?![A-Za-z])/g)) p.command(m[1], expand(clean.slice(0, start), defs, 0), 0, "", 0, m) && 0;
    if (start >= 0) {
      const pre = expand(clean.slice(0, start), defs);
      p.title = p.authors = p.pendingAbstract = undefined;
      for (const m of pre.matchAll(/\\(title|author|icmltitle|abstract)(?![A-Za-z])/g)) p.command(m[1], pre, m.index + m[0].length, "", m.index);
    }
    let body = expand(start < 0 ? clean : clean.slice(start), defs);
    body = body.replace(/\\end\s*\{document\}[\s\S]*$/, "");
    if (!/\\maketitle/.test(body) && p.title) p.heading();
    p.walk(body);
    p.flush();
    if (p.notes.length) p.notes.forEach((t, i) => p.blocks.push({ kind: "footnote", text: `$^{${i + 1}}$ ${t}` }));
    for (const b of p.blocks) b.text = p.resolve(b.text);
    return { blocks: p.blocks, dropped: p.dropped };
  }
  flatten.Paper = Paper;

  /** Plain text: one line per block, with room around tall ones. */
  flatten.text = blocks => blocks.map((b, i) => {
    const room = "\n".repeat(b.rows > 2 ? Math.ceil((b.rows - 2) / 4) : 0);
    const prev = blocks[i - 1], tight = prev && b.kind === prev.kind && /item|row|code|alg|ref|footnote/.test(b.kind);
    return (i && !tight ? "\n" : "") + room + b.text + room;
  }).join("\n") + "\n";

  // --------------------------------------------------------------- archives
  async function inflate(bytes, format) {
    return new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream(format))).arrayBuffer());
  }
  /** The files of a .tex, .tar, .tar.gz (as arXiv serves them) or .zip. */
  flatten.unpack = async (bytes, name = "main.tex") => {
    const dec = b => { try { return new TextDecoder("utf-8", { fatal: true }).decode(b); } catch { return new TextDecoder("latin1").decode(b); } };
    const files = {}, wanted = /\.(tex|ltx|sty|cls|bbl)$/i;
    if (bytes[0] === 0x1f && bytes[1] === 0x8b) bytes = await inflate(bytes, "gzip");
    const v = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    if (bytes[0] === 0x50 && bytes[1] === 0x4b) {
      let e = bytes.length - 22;
      while (e > 0 && v.getUint32(e, true) !== 0x06054b50) e--;
      for (let k = v.getUint16(e + 10, true), p = v.getUint32(e + 16, true); k--;) {
        const method = v.getUint16(p + 10, true), size = v.getUint32(p + 20, true), nl = v.getUint16(p + 28, true), at = v.getUint32(p + 42, true);
        const n = dec(bytes.subarray(p + 46, p + 46 + nl));
        if (wanted.test(n)) {
          const from = at + 30 + v.getUint16(at + 26, true) + v.getUint16(at + 28, true), raw = bytes.subarray(from, from + size);
          files[n] = dec(method ? await inflate(raw, "deflate-raw") : raw);
        }
        p += 46 + nl + v.getUint16(p + 30, true) + v.getUint16(p + 32, true);
      }
    } else if (bytes.length > 512 && dec(bytes.subarray(257, 262)) === "ustar") {
      for (let p = 0, long = ""; p + 512 <= bytes.length && bytes[p];) {
        const str = (a, n) => dec(bytes.subarray(p + a, p + a + n)).replace(/\0[\s\S]*$/, "");
        const size = parseInt(str(124, 12), 8) || 0, type = String.fromCharCode(bytes[p + 156]), data = bytes.subarray(p + 512, p + 512 + size);
        const n = long || (str(345, 155) ? str(345, 155) + "/" : "") + str(0, 100);
        long = type === "L" ? dec(data).replace(/\0[\s\S]*$/, "") : "";
        if ((type === "0" || type === "\0") && wanted.test(n)) files[n] = dec(data);
        p += 512 + Math.ceil(size / 512) * 512;
      }
    } else files[name] = dec(bytes);
    return files;
  };
  return flatten;
})();

if (typeof module !== "undefined") {
  module.exports = flatten;
  if (require.main === module) {
    const fs = require("fs"), path = require("path"), json = process.argv.includes("--json"), out = [];
    for (const from of process.argv.slice(2).filter(a => a !== "--json")) {
      const files = {};
      const add = (p, rel) => {
        if (fs.statSync(p).isDirectory()) for (const n of fs.readdirSync(p)) add(path.join(p, n), rel ? rel + "/" + n : n);
        else if (/\.(tex|ltx|sty|cls|bbl)$|^[^.]*$/i.test(path.basename(p))) { const b = fs.readFileSync(p); let s = b.toString("utf8"); if (s.includes("\uFFFD")) s = b.toString("latin1"); files[rel || path.basename(p)] = s; }
      };
      add(from, "");
      const r = flatten(files);
      if (json) out.push(JSON.stringify({ paper: from, ...r })); else out.push(flatten.text(r.blocks));
    }
    process.stdout.write(out.join("\n") + (json ? "\n" : ""));
  }
}
