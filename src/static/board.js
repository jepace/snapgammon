// Render a backgammon position as an SVG board.
//
//   renderBoardSVG(result, opts) -> SVG string
//
// result: { board: {"1":[p1,p2],…,"24":[p1,p2]}, bar:[p1,p2], off:[p1,p2] }
// opts:   { p1Color, p2Color, meIsP1 }  (all optional)
//
// Standard layout (matches XG/gnubg point numbering):
//   bottom row, left→right: 12 11 10 9 8 7 | bar | 6 5 4 3 2 1
//   top row,    left→right: 13 14 15 16 17 18 | bar | 19 20 21 22 23 24
// Point 1 is bottom-right; point 24 is directly above it, top-right.

function renderBoardSVG(result, opts) {
  opts = opts || {};
  const board = result.board || {};
  const bar = result.bar || [0, 0];
  const off = result.off || [0, 0];

  // Cube / dice opts
  const isCrawford   = !!opts.crawford;
  const cubeValue    = isCrawford ? 1 : (opts.cubeValue || 1);
  const cubeOwner    = isCrawford ? 'center' : (opts.cubeOwner || 'center');
  const diceStr      = opts.dice       || '';       // e.g. "61"
  const diceOwner    = opts.diceOwner  || 'me';     // 'me' | 'opp'
  // Score opts
  const myScore      = opts.myScore    != null ? opts.myScore  : null;
  const oppScore     = opts.oppScore   != null ? opts.oppScore : null;
  const matchLength  = opts.matchLength != null ? opts.matchLength : null;
  const showScore    = myScore !== null || oppScore !== null;

  // Fills for the two players. Use the detected colour name if the browser
  // recognises it; otherwise fall back to a clear light/dark pair.
  function fill(name, fallback) {
    if (!name) return fallback;
    const s = new Option().style; s.color = '';
    s.color = name;                       // browser validates the colour string
    return s.color ? name : fallback;
  }
  const P1 = { fill: fill(opts.p1Color, '#efe7d2'), stroke: '#9a8c63' };
  const P2 = { fill: fill(opts.p2Color, '#2b2b2b'), stroke: '#888' };

  const PW = 36, PH = 150, BAR = 34, M = 18, CG = 46;
  const SIDE = 32;       // left margin (cube)
  const RSIDE = showScore ? 52 : 36;  // right margin (scores or off-checker)
  const W = 12 * PW + BAR + M * 2 + SIDE + RSIDE;
  const H = PH * 2 + CG + M * 2;

  // x of the left edge of a point given its column 0..11 (bar sits between 5 and 6)
  function colX(c) { return SIDE + M + c * PW + (c >= 6 ? BAR : 0); }

  const bottomOrder = [12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1];
  const topOrder    = [13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24];

  let svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" `
          + `style="width:100%;max-width:560px;height:auto;display:block">`;
  const boardX = SIDE;  // left edge of the playing field (inside SIDE margins)
  // Felt + frame
  svg += `<rect x="0" y="0" width="${W}" height="${H}" rx="8" fill="#0b3d2e"/>`;
  svg += `<rect x="${boardX + M - 6}" y="${M - 6}" width="${W - 2*SIDE - 2*(M-6)}" height="${H - 2*(M-6)}" `
       + `rx="4" fill="none" stroke="#0a2c22" stroke-width="6"/>`;
  // Center bar
  svg += `<rect x="${boardX + M + 6*PW}" y="${M - 6}" width="${BAR}" height="${H - 2*(M-6)}" fill="#0a2c22"/>`;

  const R = PW / 2 - 3;          // checker radius
  const STEP = R * 1.85;         // vertical stacking step

  function triangle(c, top, light) {
    const x0 = colX(c), x1 = x0 + PW, xc = x0 + PW / 2;
    const tint = light ? '#1c6b50' : '#114433';
    if (top) return `<polygon points="${x0},${M} ${x1},${M} ${xc},${M + PH}" fill="${tint}"/>`;
    return `<polygon points="${x0},${H - M} ${x1},${H - M} ${xc},${H - M - PH}" fill="${tint}"/>`;
  }

  function checkers(cx, count, who, top) {
    if (!count) return '';
    const c = who === 1 ? P1 : P2;
    const txt = c.fill === '#2b2b2b' ? '#fff' : '#222';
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

  // Bar checkers: player on the bar sits in the central lane
  const barX = SIDE + M + 6 * PW + BAR / 2;
  svg += checkers(barX, bar[0] || 0, 1, false);
  svg += checkers(barX, bar[1] || 0, 2, true);

  // ── Cube (left margin) ───────────────────────────────────────────────────
  {
    const CS = 22;
    const cx = SIDE / 2;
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

  // ── Dice (on-board, center gutter of the relevant half) ──────────────────
  if (diceStr && /^\d\d$/.test(diceStr)) {
    const d1 = parseInt(diceStr[0]), d2 = parseInt(diceStr[1]);
    const DS = 22, pip = 3, gap = 6;
    // "me" = on roll = right half (points 1-6, cols 6-11); "opp" = left half (cols 0-5)
    const diceRight = diceOwner === 'me';
    const halfLeft  = diceRight ? (colX(6))          : colX(0);
    const halfRight = diceRight ? (colX(11) + PW)    : (colX(5) + PW);
    const midX      = (halfLeft + halfRight) / 2;
    const gapCY     = M + PH + CG / 2;   // vertical center of the center gap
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

  // ── Off checkers — right margin, beside pt1 (bottom) and pt24 (top) ────────
  const sx = W - RSIDE / 2;
  function offChecker(count, who, atBottom) {
    if (!count) return '';
    const c = who === 1 ? P1 : P2;
    const txt = c.fill === '#2b2b2b' ? '#fff' : '#222';
    const cy = atBottom ? H - M - R - 2 : M + R + 2;
    return `<circle cx="${sx}" cy="${cy}" r="${R}" fill="${c.fill}" stroke="${c.stroke}" stroke-width="1.5"/>`
         + `<text x="${sx}" y="${cy + 5}" text-anchor="middle" font-size="13" `
         + `font-family="sans-serif" font-weight="700" fill="${txt}">${count}</text>`;
  }
  svg += offChecker(off[0] || 0, 1, true);   // P1 (me)  bottom-right
  svg += offChecker(off[1] || 0, 2, false);  // P2 (opp) top-right

  // ── Scores (right margin) ─────────────────────────────────────────────────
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

  svg += `</svg>`;

  // Legend — colour swatches only (off counts now shown on board)
  const meTag = (n) => (opts.meIsP1 === undefined ? '' : (n === 1) === opts.meIsP1 ? ' (Me)' : ' (Opp)');
  const sw = (c) => `<span style="display:inline-block;width:12px;height:12px;border-radius:50%;`
                  + `background:${c.fill};border:1px solid ${c.stroke};vertical-align:middle"></span>`;
  const legend = `<div style="font-size:.78rem;color:#aaa;margin-top:.4rem;display:flex;gap:1rem;flex-wrap:wrap">`
    + `<span>${sw(P1)} ${opts.p1Color || 'Player 1'}${meTag(1)}</span>`
    + `<span>${sw(P2)} ${opts.p2Color || 'Player 2'}${meTag(2)}</span>`
    + `</div>`;

  return svg + legend;
}
