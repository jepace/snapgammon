// Render a backgammon position as an SVG board.
//
//   renderBoardSVG(result, opts) -> SVG string
//
// result: { board: {"1":[p1,p2],…,"24":[p1,p2]}, bar:[p1,p2], off:[p1,p2] }
// opts:   { meIsP1, crawford, cubeValue, cubeOwner, dice, diceOwner,
//           myScore, oppScore, matchLength }  (all optional)
//
// Layout (Robertie/Trice instructional standard):
//   bottom row, left→right: 1  2  3  4  5  6  | bar | 7  8  9 10 11 12
//   top row,    left→right: 24 23 22 21 20 19  | bar | 18 17 16 15 14 13
// Point 1 is bottom-left; White bears off to the left; cube on right.

function renderBoardSVG(result, opts) {
  opts = opts || {};
  const board = result.board || {};
  const bar = result.bar || [0, 0];
  const off = result.off || [0, 0];

  // Cube / dice opts
  const isCrawford   = !!opts.crawford;
  const cubeOwner    = isCrawford ? 'center' : (opts.cubeOwner || 'center');
  const cubeValue    = (isCrawford || cubeOwner === 'center') ? 1 : (opts.cubeValue || 1);
  const diceStr      = opts.dice       || '';       // e.g. "61"
  const diceOwner    = opts.diceOwner  || 'me';     // 'me' | 'opp'
  // Score opts
  const myScore      = opts.myScore    != null ? opts.myScore  : null;
  const oppScore     = opts.oppScore   != null ? opts.oppScore : null;
  const matchLength  = opts.matchLength != null ? opts.matchLength : null;
  const showScore    = myScore !== null || oppScore !== null;

  const P1 = { fill: '#1a1a1a', stroke: '#555',  txt: '#fff' };  // me  = dark/black
  const P2 = { fill: '#ffffff', stroke: '#aaa',  txt: '#222' };  // opp = light/white

  const PW = 36, PH = 150, BAR = 34, M = 18, CG = 46;
  const SIDE  = showScore ? 52 : 36;  // left margin  (off-checker / scores)
  const RSIDE = 32;                   // right margin (cube)
  const W = 12 * PW + BAR + M * 2 + SIDE + RSIDE;
  const H = PH * 2 + CG + M * 2;

  // x of the left edge of a point given its column 0..11 (bar sits between 5 and 6)
  function colX(c) { return SIDE + M + c * PW + (c >= 6 ? BAR : 0); }

  const bottomOrder = [1,  2,  3,  4,  5,  6,  7,  8,  9,  10, 11, 12];
  const topOrder    = [24, 23, 22, 21, 20, 19, 18, 17, 16, 15, 14, 13];

  let svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" `
          + `style="width:100%;max-width:560px;height:auto;display:block">`;
  const boardX = SIDE;
  // Felt + frame
  svg += `<rect x="0" y="0" width="${W}" height="${H}" rx="8" fill="#0b3d2e"/>`;
  svg += `<rect x="${boardX + M - 6}" y="${M - 6}" width="${W - SIDE - RSIDE - 2*(M-6)}" height="${H - 2*(M-6)}" `
       + `rx="4" fill="none" stroke="#0a2c22" stroke-width="6"/>`;
  // Center bar
  svg += `<rect x="${boardX + M + 6*PW}" y="${M - 6}" width="${BAR}" height="${H - 2*(M-6)}" fill="#0a2c22"/>`;

  const R = PW / 2 - 3;
  const STEP = R * 1.85;

  function triangle(c, top, light) {
    const x0 = colX(c), x1 = x0 + PW, xc = x0 + PW / 2;
    const tint = light ? '#1c6b50' : '#114433';
    if (top) return `<polygon points="${x0},${M} ${x1},${M} ${xc},${M + PH}" fill="${tint}"/>`;
    return `<polygon points="${x0},${H - M} ${x1},${H - M} ${xc},${H - M - PH}" fill="${tint}"/>`;
  }

  function checkers(cx, count, who, top) {
    if (!count) return '';
    const c = who === 1 ? P1 : P2;
    const txt = c.txt;
    let s = '';
    const shown = Math.min(count, 5);
    for (let k = 0; k < shown; k++) {
      const cy = top ? (M + R + 2 + k * STEP) : (H - M - R - 2 - k * STEP);
      s += `<circle cx="${cx}" cy="${cy}" r="${R}" fill="${c.fill}" stroke="${c.stroke}" stroke-width="1.5"/>`;
    }
    if (count > 5) {
      const cy = top ? (M + R + 2 + (shown - 1) * STEP) : (H - M - R - 2 - (shown - 1) * STEP);
      s += `<text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="13" `
         + `font-family="sans-serif" font-weight="700" fill="${txt}">${count}</text>`;
    }
    return s;
  }

  // Points + their checkers
  for (let c = 0; c < 12; c++) {
    const light = c % 2 === 0;
    svg += triangle(c, false, light) + triangle(c, true, !light);
    const xc = colX(c) + PW / 2;

    const bp = bottomOrder[c], tp = topOrder[c];
    const [b1, b2] = board[String(bp)] || [0, 0];
    const [t1, t2] = board[String(tp)] || [0, 0];
    svg += checkers(xc, b1, 1, false) + checkers(xc, b2, 2, false);
    svg += checkers(xc, t1, 1, true)  + checkers(xc, t2, 2, true);

    // point numbers, just outside the frame
    svg += `<text x="${xc}" y="${H - 4}" text-anchor="middle" font-size="9" fill="#7fae9c">${bp}</text>`;
    svg += `<text x="${xc}" y="${11}" text-anchor="middle" font-size="9" fill="#7fae9c">${tp}</text>`;
  }

  // Bar checkers — stack outward from the center gutter so they're visually
  // distinct from point 6/7 checkers at the board edges.
  const barX = SIDE + M + 6 * PW + BAR / 2;
  function barCheckers(cx, count, who, fromTop) {
    if (!count) return '';
    const c = who === 1 ? P1 : P2;
    let s = '';
    const shown = Math.min(count, 5);
    for (let k = 0; k < shown; k++) {
      const cy = fromTop
        ? (M + PH - R - 2 - k * STEP)
        : (M + PH + CG + R + 2 + k * STEP);
      s += `<circle cx="${cx}" cy="${cy}" r="${R}" fill="${c.fill}" stroke="${c.stroke}" stroke-width="1.5"/>`;
    }
    if (count > 5) {
      const cy = fromTop
        ? (M + PH - R - 2 - (shown - 1) * STEP)
        : (M + PH + CG + R + 2 + (shown - 1) * STEP);
      s += `<text x="${cx}" y="${cy + 4}" text-anchor="middle" font-size="13" `
         + `font-family="sans-serif" font-weight="700" fill="${c.txt}">${count}</text>`;
    }
    return s;
  }
  svg += barCheckers(barX, bar[0] || 0, 1, false);  // P1 (me)  — below gutter
  svg += barCheckers(barX, bar[1] || 0, 2, true);   // P2 (opp) — above gutter

  // ── Cube (right margin) ───────────────────────────────────────────────────
  {
    const CS = 22;
    const cx = W - RSIDE / 2;
    let cy;
    if (cubeOwner === 'me')        cy = H * 3 / 4;
    else if (cubeOwner === 'opp')  cy = H / 4;
    else                           cy = H / 2;
    const cubeLabel = isCrawford ? 'C' : String(cubeValue);
    const cubeFontSize = isCrawford ? 14 : 13;
    svg += `<rect x="${cx - CS/2}" y="${cy - CS/2}" width="${CS}" height="${CS}" rx="4" `
         + `fill="#f5f0e0" stroke="#999" stroke-width="1.5"/>`;
    svg += `<text x="${cx}" y="${cy + 5}" text-anchor="middle" font-size="${cubeFontSize}" `
         + `font-weight="700" font-family="sans-serif" fill="#222">${cubeLabel}</text>`;
  }

  // ── Dice (center gutter: left half = me/home, right half = opp) ──────────
  if (diceStr && /^\d\d$/.test(diceStr)) {
    const d1 = parseInt(diceStr[0]), d2 = parseInt(diceStr[1]);
    const DS = 22, pip = 3, gap = 6;
    // "me" rolls on the right; "opp" on the left
    const diceRight = diceOwner === 'me';
    const halfLeft  = diceRight ? (colX(6))          : colX(0);
    const halfRight = diceRight ? (colX(11) + PW)    : (colX(5) + PW);
    const midX      = (halfLeft + halfRight) / 2;
    const gapCY     = M + PH + CG / 2;
    const x1 = midX - DS - gap / 2, x2 = midX + gap / 2;
    const dy = gapCY - DS / 2;

    function die(x, y, val) {
      const dots = {
        1: [[0,0]], 2: [[-1,-1],[1,1]], 3: [[-1,-1],[0,0],[1,1]],
        4: [[-1,-1],[1,-1],[-1,1],[1,1]], 5: [[-1,-1],[1,-1],[0,0],[-1,1],[1,1]],
        6: [[-1,-1],[1,-1],[-1,0],[1,0],[-1,1],[1,1]]
      };
      let s = `<rect x="${x}" y="${y}" width="${DS}" height="${DS}" rx="3" fill="#f5f0e0" stroke="#999" stroke-width="1.2"/>`;
      for (const [ddx, ddy] of (dots[val] || [])) {
        s += `<circle cx="${x + DS/2 + ddx*(DS/2-pip-1)}" cy="${y + DS/2 + ddy*(DS/2-pip-1)}" r="${pip}" fill="#222"/>`;
      }
      return s;
    }

    svg += die(x1, dy, d1);
    svg += die(x2, dy, d2);
  }

  // ── Off checkers (left margin, beside pt1 bottom and pt24 top) ───────────
  const sx = SIDE / 2;
  function offChecker(count, who, atBottom) {
    if (!count) return '';
    const c = who === 1 ? P1 : P2;
    const txt = c.txt;
    const cy = atBottom ? H - M - R - 2 : M + R + 2;
    return `<circle cx="${sx}" cy="${cy}" r="${R}" fill="${c.fill}" stroke="${c.stroke}" stroke-width="1.5"/>`
         + `<text x="${sx}" y="${cy + 5}" text-anchor="middle" font-size="13" `
         + `font-family="sans-serif" font-weight="700" fill="${txt}">${count}</text>`;
  }
  svg += offChecker(off[0] || 0, 1, true);   // P1 (me)  bottom-left
  svg += offChecker(off[1] || 0, 2, false);  // P2 (opp) top-left

  // ── Move arrows: exact checker-centre to exact landing-centre ───────────────
  if (opts.arrows && opts.arrows.length) {
    const ac = opts.arrowColor || '#4dcc80';

    // Virtual counts so that two arrows to the same point stack correctly.
    // We track P1 (me) counts only — arrows always show P1 moves.
    const vPt  = {};   // point number -> P1 count
    for (const [k, v] of Object.entries(board)) vPt[+k] = v[0] || 0;
    let vBar = bar[0] || 0;

    // y of checker k (0=outermost) in the top or bottom half
    function cyOf(isTop, k) {
      return isTop ? (M + R + 2 + k * STEP) : (H - M - R - 2 - k * STEP);
    }

    // Source: centre of the innermost (topmost) checker on this point, then decrement.
    function srcXY(pt) {
      if (pt === 'bar') {
        // P1 bar, fromTop=false: k=0 is closest to gutter
        const cy = M + PH + CG + R + 2;
        vBar = Math.max(0, vBar - 1);
        return [barX, cy];
      }
      const n = +pt;
      const bi = bottomOrder.indexOf(n);
      const isTop = bi < 0;
      const x = isTop ? colX(topOrder.indexOf(n)) + PW / 2 : colX(bi) + PW / 2;
      const cnt = vPt[n] || 0;
      const k = Math.max(0, Math.min(cnt, 5) - 1);
      vPt[n] = Math.max(0, cnt - 1);
      return [x, cyOf(isTop, k)];
    }

    // Destination: centre of where the checker lands (current count = next slot), then increment.
    // 'off' has no stacked slots — it's a single dot showing a count (see offChecker
    // above) — so every bear-off arrow converges on that same fixed point.
    function dstXY(pt) {
      if (pt === 'off') return [sx, H - M - R - 2];
      const n = +pt;
      const bi = bottomOrder.indexOf(n);
      const isTop = bi < 0;
      const x = isTop ? colX(topOrder.indexOf(n)) + PW / 2 : colX(bi) + PW / 2;
      const cnt = vPt[n] || 0;
      const k = Math.min(cnt, 4);
      vPt[n] = cnt + 1;
      return [x, cyOf(isTop, k)];
    }

    svg += `<defs><marker id="ah" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">`
         + `<polygon points="0 0,8 3,0 6" fill="${ac}"/></marker></defs>`;

    for (const {from, to} of opts.arrows) {
      const [fx, fy] = srcXY(from);
      const [tx, ty] = dstXY(to);
      svg += `<line x1="${fx}" y1="${fy}" x2="${tx}" y2="${ty}" `
           + `stroke="${ac}" stroke-width="2.5" opacity="0.9" marker-end="url(#ah)"/>`;
    }
  }

  // ── Scores (left margin) ──────────────────────────────────────────────────
  if (showScore) {
    const matchTxt = matchLength > 0 ? `/${matchLength}` : (matchLength === 0 ? '/∞' : '');
    if (oppScore !== null) {
      svg += `<text x="${sx}" y="${H/4 - 14}" text-anchor="middle" font-size="9" fill="#7fae9c" font-family="sans-serif">OPP</text>`;
      svg += `<text x="${sx}" y="${H/4 + 2}"  text-anchor="middle" font-size="16" font-weight="700" fill="#c8e6d4" font-family="sans-serif">${oppScore}${matchTxt}</text>`;
    }
    if (myScore !== null) {
      svg += `<text x="${sx}" y="${H*3/4 - 10}" text-anchor="middle" font-size="9" fill="#7fae9c" font-family="sans-serif">ME</text>`;
      svg += `<text x="${sx}" y="${H*3/4 + 6}"  text-anchor="middle" font-size="16" font-weight="700" fill="#c8e6d4" font-family="sans-serif">${myScore}${matchTxt}</text>`;
    }
  }

  // ── Tap targets (touch editing) ───────────────────────────────────────────
  // Transparent, emitted last so they sit on top for hit-testing. Each column
  // is split at the vertical midpoint: upper half = the top-row point, lower
  // half = the bottom-row point. Generous targets — they include the point
  // number labels and the gutter halves. Bar/off aren't included: they're
  // cramped against the margins, so touch mode gives them explicit steppers.
  if (opts.tapTargets) {
    for (let c = 0; c < 12; c++) {
      const x = colX(c);
      svg += `<rect data-tap-pt="${topOrder[c]}" x="${x}" y="0" `
           + `width="${PW}" height="${H / 2}" fill="transparent" pointer-events="all"/>`;
      svg += `<rect data-tap-pt="${bottomOrder[c]}" x="${x}" y="${H / 2}" `
           + `width="${PW}" height="${H / 2}" fill="transparent" pointer-events="all"/>`;
    }
  }

  svg += `</svg>`;

  // Legend — colour swatches
  const meTag = (n) => (opts.meIsP1 === undefined ? '' : (n === 1) === opts.meIsP1 ? ' (Me)' : ' (Opp)');
  const sw = (c) => `<span style="display:inline-block;width:12px;height:12px;border-radius:50%;`
                  + `background:${c.fill};border:1px solid ${c.stroke};vertical-align:middle"></span>`;
  const legend = `<div style="font-size:.78rem;color:#aaa;margin-top:.4rem;display:flex;gap:1rem;flex-wrap:wrap">`
    + `<span>${sw(P1)} Black${meTag(1)}</span>`
    + `<span>${sw(P2)} White${meTag(2)}</span>`
    + `</div>`;

  return svg + legend;
}


// ── Tag editor (shared by the position editor and the saved list) ──────────────
//
//   createTagEditor(container, initialTags, suggestions, onChange) -> { getTags }
//
// Renders removable tag chips plus a text input backed by a <datalist> of
// `suggestions`. Enter or comma commits a tag; clicking a chip's × removes it.
// `onChange(tagsArray)` fires on every add/remove. Chip labels use textContent,
// so tag text can never inject HTML.
const TAG_MAX_LEN  = 30;
const TAG_MAX_COUNT = 12;

function createTagEditor(container, initialTags, suggestions, onChange) {
  const tags = [];
  const seen = new Set();
  suggestions = Array.isArray(suggestions) ? suggestions : [];
  onChange = onChange || function () {};

  container.classList.add('tag-editor');
  container.innerHTML = '';

  const chipWrap = document.createElement('span');
  chipWrap.className = 'tag-chips';
  container.appendChild(chipWrap);

  const input = document.createElement('input');
  input.type = 'text';
  input.className = 'tag-input';
  input.placeholder = 'add tag…';
  input.setAttribute('autocomplete', 'off');
  container.appendChild(input);

  // Shared datalist for autocomplete from existing tags.
  let listId = 'tagsugg-shared';
  let dl = document.getElementById(listId);
  if (!dl) {
    dl = document.createElement('datalist');
    dl.id = listId;
    document.body.appendChild(dl);
  }
  dl.innerHTML = '';
  suggestions.forEach(s => {
    const o = document.createElement('option');
    o.value = s;
    dl.appendChild(o);
  });
  input.setAttribute('list', listId);

  function renderChips() {
    chipWrap.innerHTML = '';
    tags.forEach((t, i) => {
      const chip = document.createElement('span');
      chip.className = 'tag-chip';
      const label = document.createElement('span');
      label.textContent = t;
      chip.appendChild(label);
      const x = document.createElement('button');
      x.type = 'button';
      x.className = 'tag-x';
      x.textContent = '×';
      x.title = 'Remove tag';
      x.addEventListener('click', () => { removeAt(i); });
      chip.appendChild(x);
      chipWrap.appendChild(chip);
    });
  }

  function addTag(raw) {
    const t = String(raw || '').trim().slice(0, TAG_MAX_LEN).trim();
    if (!t) return;
    const key = t.toLowerCase();
    if (seen.has(key) || tags.length >= TAG_MAX_COUNT) return;
    seen.add(key);
    tags.push(t);
    renderChips();
    onChange(getTags());
  }

  function removeAt(i) {
    const t = tags.splice(i, 1)[0];
    if (t) seen.delete(t.toLowerCase());
    renderChips();
    onChange(getTags());
  }

  function getTags() { return tags.slice(); }

  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault();
      addTag(input.value);
      input.value = '';
    } else if (e.key === 'Backspace' && !input.value && tags.length) {
      removeAt(tags.length - 1);
    }
  });
  // Commit on blur / autocomplete pick.
  input.addEventListener('change', () => { addTag(input.value); input.value = ''; });

  (Array.isArray(initialTags) ? initialTags : []).forEach(t => {
    const v = String(t).trim().slice(0, TAG_MAX_LEN).trim();
    if (!v) return;
    const key = v.toLowerCase();
    if (seen.has(key) || tags.length >= TAG_MAX_COUNT) return;
    seen.add(key); tags.push(v);
  });
  renderChips();

  return { getTags };
}
