(() => {
  const $ = (id) => document.getElementById(id);
  const t = $('t');
  const paper = $('paper');
  const size = $('size');
  const source = $('source');
  const fileInput = $('file');
  const copyBtn = $('copy');
  const backBtn = $('back');
  const statusEl = $('status');
  const examplesTable = $('examples');
  const examplesBody = $('examples-body');
  const toggleExamplesBtn = $('toggle-examples');
  const heroGrid = document.querySelector('.hero__grid');

  // --- 1. Whole-page font toggle (TexFont <-> Raw LaTeX source) ---
  const pageToggle = $('page-font-toggle');
  const heroFlipBtn = $('hero-flip-btn');
  const footerFlipBtn = $('footer-flip-btn');
  const announceEl = $('font-announce');
  const cleanLabelEls = [...document.querySelectorAll('[data-clean-label]')];
  let pageRaw = false;

  function applyPageMode(raw) {
    pageRaw = raw;
    document.body.classList.toggle('raw-source', raw);
    if (pageToggle) {
      pageToggle.setAttribute('aria-pressed', String(raw));
      pageToggle.querySelector('[data-mode="tex"]').classList.toggle('is-active', !raw);
      pageToggle.querySelector('[data-mode="raw"]').classList.toggle('is-active', raw);
    }
    if (heroFlipBtn) {
      heroFlipBtn.textContent = raw ? 'Back to TexFont' : 'See this page’s source';
    }
    if (footerFlipBtn) {
      footerFlipBtn.textContent = raw ? 'Back to TexFont' : 'See this page’s source';
    }
    for (const el of cleanLabelEls) {
      if (raw) el.removeAttribute('aria-label');
      else el.setAttribute('aria-label', el.dataset.cleanLabel);
    }
    if (announceEl) {
      announceEl.textContent = raw
        ? 'Showing raw LaTeX source in an ordinary sans font.'
        : 'Showing typeset output in TexFont.';
    }
  }

  const togglePageMode = () => applyPageMode(!pageRaw);
  pageToggle?.addEventListener('click', togglePageMode);
  heroFlipBtn?.addEventListener('click', togglePageMode);
  footerFlipBtn?.addEventListener('click', togglePageMode);

  document.addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const tag = document.activeElement?.tagName;
    if (tag === 'TEXTAREA' || tag === 'INPUT' || document.activeElement?.isContentEditable) return;
    if (e.key === 's' || e.key === 'S') togglePageMode();
  });

  // --- 2. Live editor & paper reader (full flatten.js support) ---
  let blocks = [];

  if (window.innerWidth <= 640 && size) {
    size.value = '16';
  }

  function look() {
    for (const el of [t, paper]) {
      el.classList.toggle('source', source.checked);
      el.style.fontSize = source.checked ? '' : (el === t ? size.value : Math.max(14, size.value - 2)) + 'px';
    }
  }
  source.addEventListener('change', look);
  size.addEventListener('input', look);

  const pen = document.createElement('canvas').getContext('2d');
  const tight = (f) =>
    f.replace(/\\\\ +/g, '\\\\')
      .replace(/\\ /g, '\\,')
      .replace(/(\\[A-Za-z]+) +(?=[A-Za-z])/g, '$1{}')
      .replace(/ +/g, '');
  const WHOLE = /(\$\$.*?\$\$|\$(?:\\.|[^$\\])*\$|\\(?:text\w\w|emph|title|(?:sub)?section)\{[^{}]*\})((?:(?:\\\S|[^\s$])(?:\$(?:\\.|[^$\\])*\$)?)*)/g;

  function room(el, text) {
    if (!pen) return;
    const m = pen.measureText(tight(text));
    const least = sourceWidths ? 0.7 : 0.25; // Safari's canvas doesn't report the height of a formula
    el.style.padding = `${Math.max(least, m.actualBoundingBoxAscent / 100 - 0.8)}em 0 ${Math.max(least, m.actualBoundingBoxDescent / 100 - 0.2)}em`;
  }

  // Safari lays text out by the width of its source, although its canvas knows the typeset width.
  let sourceWidths = false;
  function findSourceWidths() {
    const probe = document.body.appendChild(document.createElement('span'));
    probe.textContent = '$\\frac{a}{b}$';
    probe.style.cssText = 'position:absolute;visibility:hidden;white-space:pre;font:100px TexFont';
    sourceWidths = probe.getBoundingClientRect().width > 2 * pen.measureText(probe.textContent).width;
    probe.remove();
    document.documentElement.classList.toggle('source-widths', sourceWidths);
  }

  // Safari also widens every space a formula swallows, unless its text has a character like this invisible one.
  const FULL_SHAPING = '\uFE0E';

  function fit(el) {
    if (!sourceWidths) return;
    el.textContent = FULL_SHAPING + el.textContent;
    el.classList.add('fit');
    el.style.setProperty('--fit', `${pen.measureText(el.textContent).width / 100}em`);
  }

  // Screen readers would read the source, so they get a hidden copy: math as MathML, commands as plain words.
  let temmlLoaded;
  const loadTemml = () => (temmlLoaded ??= new Promise((done) => {
    const script = document.createElement('script');
    script.src = 'temml.min.js';
    script.onload = script.onerror = done;
    document.head.append(script);
  }));
  const LEVELS = { title: 2, h1: 3, h2: 4, h3: 5 };
  const PIECE = /(\$\$.*?\$\$|\$(?:\\.|[^$\\])*\$)|\\(?:text\w\w|emph|title|(?:sub)?section)\{([^{}]*)\}/g;

  function mathml(math) {
    const displayMode = math.startsWith('$$');
    const tex = math.slice(displayMode ? 2 : 1, displayMode ? -2 : -1)
      .replace(/\\begin\{substack\}(.*?)\\end\{substack\}/g, '\\substack{$1}');
    const macros = { '\\mathds': '\\mathbb{#1}', '\\mathbbm': '\\mathbb{#1}' };
    const made = document.createElement('template');
    try {
      made.innerHTML = temml.renderToString(tex, { displayMode, macros, throwOnError: true });
      return made.content;
    } catch {
      return math;
    }
  }

  function speak(el, text) {
    const plain = (s) => s.replace(/\\([$%&#_{}])/g, '$1');
    let at = 0;
    for (const m of text.matchAll(PIECE)) {
      el.append(plain(text.slice(at, m.index)), m[1] ? mathml(m[1]) : plain(m[2]));
      at = m.index + m[0].length;
    }
    el.append(plain(text.slice(at)));
  }

  function show(list) {
    blocks = list;
    paper.replaceChildren(
      ...list.map((b) => {
        const d = document.createElement('div');
        d.className = b.kind;
        if (LEVELS[b.kind]) {
          d.setAttribute('role', 'heading');
          d.setAttribute('aria-level', LEVELS[b.kind]);
        }
        let at = 0, spoken;
        for (const m of b.text.matchAll(WHOLE)) {
          const gap = b.text.slice(at, m.index);
          d.append(gap);
          if (spoken && !gap.trim()) spoken.append(gap);
          else {
            spoken = d.appendChild(document.createElement('span'));
            spoken.className = 'sr-only';
          }
          speak(spoken, m[0]);
          const s = d.appendChild(document.createElement('span'));
          s.setAttribute('aria-hidden', 'true');
          s.textContent = m[0];
          fit(s);
          at = m.index + m[0].length;
        }
        d.append(b.text.slice(at));
        if (b.kind === 'math' || b.kind === 'table') room(d, b.text);
        return d;
      })
    );
  }

  function setPaperOpen(on) {
    paper.hidden = copyBtn.hidden = backBtn.hidden = !on;
    t.hidden = on;
    heroGrid?.classList.toggle('is-paper-open', on);
  }

  function say(text) {
    statusEl.textContent = text;
    statusEl.hidden = !text;
  }

  const markLines = () => { t.value = t.value.replace(/^(?=.)/gm, FULL_SHAPING); };

  const safari = document.documentElement.classList.contains('safari');
  if (safari) {
    sourceWidths = true;
    markLines();
  }
  const fonts = ['100px TexFont', ...(safari ? ['100px LMRoman', '100px NewCMSans', 'bold 100px NewCMSans'] : [])];
  const ready = Promise.allSettled(fonts.map((f) => document.fonts.load(f))).then(() => {
    pen.font = '100px TexFont';
    if (safari) return;
    findSourceWidths();
    if (sourceWidths) markLines();
  });

  // Safari shows each part of the page in TexFont as soon as that part is ready.
  ready.then(async () => {
    for (const part of document.querySelectorAll('.topbar, main > section, .footer')) {
      part.querySelectorAll('.tex-inline').forEach(fit);
      if (part.contains(examplesBody)) fillExamples();
      part.classList.add('set');
      if (safari) await new Promise((painted) => requestAnimationFrame(() => setTimeout(painted)));
    }
  });

  // Copied text is the reader's LaTeX, without FULL_SHAPING or what is there for screen readers.
  function selectedInPaper() {
    const selection = getSelection();
    if (selection.isCollapsed || !paper.contains(selection.getRangeAt(0).commonAncestorContainer)) return '';
    const range = selection.getRangeAt(0), part = range.cloneContents();
    part.querySelectorAll('.sr-only').forEach((el) => el.remove());
    const text = range.commonAncestorContainer === paper ? [...part.children].map((d) => d.textContent.trim()).join('\n') : part.textContent;
    return text.replace(/[ \u00A0]+/g, ' ');
  }

  document.addEventListener('copy', (e) => {
    const fromPaper = document.activeElement === t ? '' : selectedInPaper();
    const text = fromPaper || (document.activeElement === t ? t.value.slice(t.selectionStart, t.selectionEnd) : String(getSelection()));
    if (!fromPaper && !text.includes(FULL_SHAPING)) return;
    e.clipboardData.setData('text/plain', text.replaceAll(FULL_SHAPING, ''));
    e.preventDefault();
  });

  fileInput.addEventListener('change', async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    say('');
    try {
      const unpacked = await flatten.unpack(new Uint8Array(await f.arrayBuffer()), f.name);
      const { blocks: parsed } = flatten(unpacked);
      if (!parsed.length) throw new Error('there is no LaTeX in it');
      await Promise.all([ready, loadTemml()]);
      show(parsed);
      setPaperOpen(true);
    } catch (err) {
      say(`Could not open ${f.name}: ${err.message}.`);
    }
    e.target.value = '';
  });

  backBtn.addEventListener('click', () => {
    setPaperOpen(false);
    say('');
  });

  copyBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(flatten.text(blocks));
      say('Copied paper LaTeX source to clipboard.');
    } catch {
      say('Clipboard copy was blocked by the browser.');
    }
  });

  look();

  // --- 3. Interactive examples table (10 strongest visible, remaining 9 behind "Show all 19") ---
  const EXAMPLES = String.raw`
$e^{i\pi}+1=0$
$$\frac{d}{dx}\int_a^x f(t)\,dt=f(x)$$
$$\sqrt[3]{1+\sqrt{1+\sqrt{1+x}}}$$
$$\left(\sum_{k=1}^n a_k b_k\right)^2\le\left(\sum_{k=1}^n a_k^2\right)\left(\sum_{k=1}^n b_k^2\right)$$
$$A=\begin{bmatrix} 1 & 2 & 3 \\ 4 & 5 & 6 \\ 7 & 8 & 9 \end{bmatrix}$$
$$n!=\begin{cases} 1 & \text{if } n=0 \\ n\,(n-1)! & \text{otherwise} \end{cases}$$
$$\nabla\times\mathbf{B}=\mu_0\left(\mathbf{J}+\varepsilon_0\frac{\partial\mathbf{E}}{\partial t}\right)$$
$$i\hbar\frac{\partial}{\partial t}\ket{\psi}=\hat{H}\ket{\psi}$$
$$\operatorname{Attention}(Q,K,V)=\operatorname{softmax}\left(\frac{QK^\top}{\sqrt{d_k}}\right)V$$
\newcommand{\norm}[1]{\left\lVert #1\right\rVert}$\norm{x+y}\le\norm{x}+\norm{y}$
$\alpha,\beta,\gamma,\Gamma,\Delta,\Omega,\aleph,\hbar$
$$\lim_{h\to 0}\frac{f(x+h)-f(x)}{h}$$
$$\begin{aligned} (a+b)^2 &= (a+b)(a+b) \\ &= a^2+2ab+b^2 \end{aligned}$$
$$P(A\mid B)=\frac{P(B\mid A)\,P(A)}{P(B)}$$
$$X \xrightarrow{f} Y \overset{\text{def}}{=} \widehat{ABC}$$
$$\sum_{\substack{i\le n \\ i\ne j}} \mathbb{E}[X_i]$$
\textbf{bold}, \emph{italic}, \texttt{code}, \textsc{Small Caps}
na\"ive caf\'e, Erd\H{o}s, 50\%, wait\ldots
\item see \cite{knuth84}, Section~\ref{sec:fonts}
`.trim().split('\n');

  const INITIAL_SHOWN = 10;
  const unmeasured = []; // rows that nobody has asked for yet

  function fillExamples() {
    const frag = document.createDocumentFragment();
    EXAMPLES.forEach((text, idx) => {
      const row = document.createElement('tr');
      if (idx >= INITIAL_SHOWN) row.className = 'is-extra';

      const shown = document.createElement('td');
      shown.className = 'shown';
      const d = document.createElement('div');
      d.textContent = text;
      const measure = () => { room(d, text); fit(d); };
      if (idx < INITIAL_SHOWN || examplesTable.classList.contains('is-expanded')) measure();
      else unmeasured.push(measure);
      shown.appendChild(d);

      const srcCell = document.createElement('td');
      const code = document.createElement('code');
      code.textContent = text;
      srcCell.appendChild(code);

      const btnCell = document.createElement('td');
      const add = document.createElement('button');
      add.type = 'button';
      add.className = 'add-btn';
      add.textContent = 'Add';
      add.setAttribute('aria-label', 'Add ' + text);
      add.addEventListener('click', () => {
        if (!paper.hidden) setPaperOpen(false);
        t.focus();
        t.setSelectionRange(t.value.length, t.value.length);
        const prefix = t.value && !t.value.endsWith('\n') ? '\n' : '';
        const line = prefix + (sourceWidths ? FULL_SHAPING : '') + text;
        if (!document.execCommand('insertText', false, line)) {
          t.value += line;
        }
        t.scrollTop = t.scrollHeight;
        document.getElementById('top')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
      btnCell.appendChild(add);

      row.append(shown, srcCell, btnCell);
      frag.appendChild(row);
    });
    examplesBody.appendChild(frag);
  }

  toggleExamplesBtn?.addEventListener('click', () => {
    const open = examplesTable.classList.toggle('is-expanded');
    unmeasured.splice(0).forEach((measure) => measure());
    toggleExamplesBtn.setAttribute('aria-expanded', String(open));
    toggleExamplesBtn.textContent = open ? 'Show fewer' : `Show all ${EXAMPLES.length}`;
  });

  // --- 4. Motion layer: staggered scroll reveals (reduced-motion safe) ---
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  const revealEls = [...document.querySelectorAll('[data-reveal]')];
  if ('IntersectionObserver' in window && !calm.matches) {
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.classList.add('is-in');
            io.unobserve(entry.target);
          }
        }
      },
      { rootMargin: '0px 0px -8% 0px', threshold: 0.05 }
    );
    revealEls.forEach((el) => io.observe(el));
  } else {
    revealEls.forEach((el) => el.classList.add('is-in'));
  }
})();
