// The demo must never turn a rejected reaction into an accepted one.
const assert = require("node:assert/strict");
const flatten = require("../site/flatten.js");

let count = 0;
function check(source, expected = source) {
  const { blocks } = flatten({ "x.tex": source });
  assert.equal(flatten.text(blocks).trim(), expected);
  count++;
}

const raw = String.raw;
for (const formula of [
  raw`\ce{H_2O}`, raw`\ce{CH_{3}OH}`, raw`\ce{H ->[\Delta][\text{low  heat}] B}`,
  raw`\ce{H2O~v}`, raw`\ce{A~-> B}`, raw`\ce   {A  ->[{low  heat}][Pt] B}`,
  raw`\ce{\ce {H~v}\,O}`, raw`\ce  {H?\,O}`, raw`\ce{A ->[$x$] B}`,
  raw`\ce{A ->[{\displaystyle  H~v}] B}`, raw`\ce{H\%O}`, raw`\ce{H\}~v}`,
  raw`\ce{A ->[H2O][Pt] B}`, raw`\ce{H\text{A~v}\,O}`, raw`\ce{A ->[\num{2}] B}`,
]) {
  check("$" + formula + "$");
  check("$$" + formula + "$$");
  check(formula, "$" + formula + "$");
  check("$x~+~" + formula + "~+~y$", "$x + " + formula + " + y$");
}
check(raw`\begin{align*}\ce{H & v}\end{align*}`, raw`$$\ce{H & v}$$`);
check(raw`$\ce% comment
   {H% comment
2O~v}$`, raw`$\ce{H2O~v}$`);
check(raw`$\mathrm{\ce{H\limits2O}}$`);
check(raw`$\frac{\ce    {H~v}}{a}$`);
check(raw`$\ce{H$ $\alpha$`);
check(raw`$\ce{H2O}`);
check(raw`$\ce{H2O} + \ce   {A~-> B}$`);
check(raw`\newcommand{\gas}{v}$\ce{H2O \gas}$`, raw`$\ce{H2O \gas}$`);
check(raw`$\center~+~x$`, raw`$\center + x$`);
for (const body of [raw`H2O\centering v`, raw`H2O\cline{1-2} v`, raw`H\small~v`, "H  ->[{low  heat}] H"]) {
  const formula = raw`\ce{` + body + "}";
  check(raw`\begin{tabular}{c} \hline $` + formula + raw`$ \end{tabular}`,
        raw`$$\begin{array}{l} ` + formula + raw` \end{array}$$`);
}
console.log("demo chemistry", count);
