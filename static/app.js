/* 围棋双 AI 对弈 · 前端 */
(() => {
  'use strict';

  const boardCanvas = document.getElementById('board');
  const bctx = boardCanvas.getContext('2d');
  const curveCanvas = document.getElementById('curve');
  const cctx = curveCanvas.getContext('2d');

  const LETTERS = 'ABCDEFGHJKLMNOPQRSTUVWXYZ';

  let showOwnership = false;

  const S = {
    size: 19,
    grid: [],
    komi: 7.5,
    captures: { black: 0, white: 0 },
    moveNo: 0,
    turn: 1,
    last: null,          // 最近一手
    cands: [],
    selCand: -1,
    curve: [],
    engines: null,
    thinking: null,
    finished: false,
    paused: false,
    started: false,
    ownership: null,     // KataGo 的地盘归属，361 个 float
    useLlm: false,       // LLM 解说开关（默认关）
  };

  let W = 0, PAD = 0, CELL = 0;

  /* ---------------- 几何 ---------------- */

  function layout() {
    const pane = boardCanvas.parentElement;
    const avail = Math.min(pane.clientWidth, pane.clientHeight);
    W = Math.max(260, Math.floor(avail));
    const dpr = window.devicePixelRatio || 1;
    boardCanvas.width = Math.round(W * dpr);
    boardCanvas.height = Math.round(W * dpr);
    boardCanvas.style.width = W + 'px';
    boardCanvas.style.height = W + 'px';
    bctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    PAD = Math.max(15, W * 0.045);
    CELL = (W - PAD * 2) / (S.size - 1);
    draw();
  }

  const px = (x) => PAD + x * CELL;
  const py = (y) => PAD + y * CELL;
  const posOf = (idx) => ({ x: px(idx % S.size), y: py(Math.floor(idx / S.size)) });

  function roundRect(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  /* ---------------- 棋盘 ---------------- */

  function starPoints(n) {
    if (n === 19) {
      const a = [3, 9, 15];
      return a.flatMap((x) => a.map((y) => [x, y]));
    }
    if (n === 13) {
      const a = [3, 6, 9];
      return a.flatMap((x) => a.map((y) => [x, y]));
    }
    if (n === 9) {
      return [[2, 2], [6, 2], [2, 6], [6, 6], [4, 4]];
    }
    return [];
  }

  function drawStone(cx, cy, r, color, alpha = 1) {
    const ctx = bctx;
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);

    const g = ctx.createRadialGradient(
      cx - r * 0.32, cy - r * 0.36, r * 0.08,
      cx, cy, r * 1.06
    );
    if (color === 1) {
      g.addColorStop(0, '#5C5C5C');
      g.addColorStop(0.42, '#2A2A2A');
      g.addColorStop(1, '#050505');
    } else {
      g.addColorStop(0, '#FFFFFF');
      g.addColorStop(0.5, '#F6F3EC');
      g.addColorStop(1, '#D9D3C7');
    }
    ctx.fillStyle = g;
    ctx.shadowColor = 'rgba(60,45,20,0.30)';
    ctx.shadowBlur = Math.max(2, r * 0.28);
    ctx.shadowOffsetY = Math.max(1, r * 0.12);
    ctx.fill();
    ctx.shadowColor = 'transparent';

    if (color === 2) {
      ctx.strokeStyle = 'rgba(120,110,95,0.32)';
      ctx.lineWidth = 0.8;
      ctx.stroke();
    }
    ctx.restore();
  }

  function draw() {
    if (!W) return;
    const ctx = bctx;
    const n = S.size;
    ctx.clearRect(0, 0, W, W);

    // 木纹底
    const bg = ctx.createLinearGradient(0, 0, W * 0.8, W);
    bg.addColorStop(0, '#EDD3A6');
    bg.addColorStop(0.55, '#E6C792');
    bg.addColorStop(1, '#DDBA80');
    ctx.fillStyle = bg;
    roundRect(ctx, 0, 0, W, W, 10);
    ctx.fill();

    // 网格
    ctx.strokeStyle = 'rgba(88,60,26,0.62)';
    ctx.lineWidth = Math.max(0.7, W / 900);
    ctx.beginPath();
    for (let i = 0; i < n; i++) {
      const p = PAD + i * CELL;
      ctx.moveTo(PAD, p);
      ctx.lineTo(PAD + (n - 1) * CELL, p);
      ctx.moveTo(p, PAD);
      ctx.lineTo(p, PAD + (n - 1) * CELL);
    }
    ctx.stroke();

    // 外框加粗
    ctx.lineWidth = Math.max(1.1, W / 520);
    ctx.strokeStyle = 'rgba(80,54,22,0.72)';
    ctx.strokeRect(PAD, PAD, (n - 1) * CELL, (n - 1) * CELL);

    // 星位
    const stars = starPoints(n);
    ctx.fillStyle = 'rgba(80,54,22,0.8)';
    stars.forEach(([sx, sy]) => {
      ctx.beginPath();
      ctx.arc(px(sx), py(sy), Math.max(1.6, CELL * 0.085), 0, Math.PI * 2);
      ctx.fill();
    });

    // 坐标
    ctx.fillStyle = 'rgba(90,66,34,0.62)';
    const fs = Math.max(8, Math.min(11, CELL * 0.38));
    ctx.font = `${fs}px -apple-system, "Segoe UI", sans-serif`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (let i = 0; i < n; i++) {
      ctx.fillText(LETTERS[i], px(i), PAD * 0.48);
      ctx.fillText(String(n - i), PAD * 0.48, py(i));
    }

    // 地盘归属（KataGo 的 ownership，正=黑 负=白）
    if (showOwnership && S.ownership && S.ownership.length === n * n) {
      const sz = CELL * 0.92;
      for (let i = 0; i < n * n; i++) {
        const v = S.ownership[i];
        if (!v || Math.abs(v) < 0.06) continue;
        const { x, y } = posOf(i);
        const a = Math.min(0.40, Math.abs(v) * 0.46);
        ctx.fillStyle = v > 0 ? `rgba(18,18,18,${a})` : `rgba(255,255,255,${a})`;
        ctx.fillRect(x - sz / 2, y - sz / 2, sz, sz);
      }
    }

    // 棋子
    const r = CELL * 0.465;
    for (let i = 0; i < n * n; i++) {
      const v = S.grid[i];
      if (!v) continue;
      const { x, y } = posOf(i);
      drawStone(x, y, r, v);
    }

    // 候选点提示
    if (S.cands.length && !S.selCand) {
      S.cands.forEach((c, i) => {
        if (S.grid[c.idx]) return;          // 已经落子的点不再提示
        const { x, y } = posOf(c.idx);
        const rr = Math.max(2.2, CELL * (0.13 + 0.16 * (c.share || 0)));
        ctx.beginPath();
        ctx.arc(x, y, rr, 0, Math.PI * 2);
        ctx.fillStyle = i === 0 ? 'rgba(192,86,47,0.82)' : 'rgba(192,86,47,0.34)';
        ctx.fill();
      });
    }

    // PV 从落子方这一手开始（KataGo 和 MCTS 已统一成同一种格式）
    const pvSource = S.selCand >= 0 ? S.cands[S.selCand] : S.cands[0];
    if (pvSource && pvSource.pv && pvSource.pv.length) {
      const startColor = S.last ? S.last.color : S.turn;
      pvSource.pv.forEach((coord, i) => {
        const idx = coordToIdx(coord, n);
        if (idx < 0 || S.grid[idx]) return;
        const { x, y } = posOf(idx);
        const c = i % 2 === 0 ? startColor : 3 - startColor;
        drawStone(x, y, r * 0.94, c, 0.30);
        ctx.fillStyle = c === 1 ? 'rgba(255,255,255,0.85)' : 'rgba(40,40,40,0.8)';
        ctx.font = `${Math.max(9, r * 0.5)}px -apple-system, sans-serif`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(String(i + 1), x, y);
      });
    }

    // 最后一手标记
    if (S.last && S.last.idx >= 0) {
      const { x, y } = posOf(S.last.idx);
      const c = S.last.color;
      ctx.beginPath();
      ctx.arc(x, y, Math.max(2, r * 0.26), 0, Math.PI * 2);
      ctx.strokeStyle = c === 1 ? 'rgba(255,255,255,0.92)' : 'rgba(30,30,30,0.85)';
      ctx.lineWidth = Math.max(1.2, r * 0.14);
      ctx.stroke();
    }
  }

  function coordToIdx(coord, n) {
    if (!coord || coord === 'pass') return -1;
    const x = LETTERS.indexOf(coord[0].toUpperCase());
    const y = n - parseInt(coord.slice(1), 10);
    if (x < 0 || isNaN(y) || y < 0 || y >= n) return -1;
    return y * n + x;
  }

  /* ---------------- 胜率曲线 ---------------- */

  function drawCurve() {
    const w = curveCanvas.clientWidth;
    const h = curveCanvas.clientHeight;
    if (!w || !h) return;
    const dpr = window.devicePixelRatio || 1;
    curveCanvas.width = Math.round(w * dpr);
    curveCanvas.height = Math.round(h * dpr);
    cctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const ctx = cctx;
    ctx.clearRect(0, 0, w, h);
    const padL = 10, padR = 10, padT = 20, padB = 12;
    const iw = w - padL - padR;
    const ih = h - padT - padB;
    const mid = padT + ih / 2;

    // 50% 基准线
    ctx.strokeStyle = '#E7E3DB';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padL, mid);
    ctx.lineTo(padL + iw, mid);
    ctx.stroke();

    ctx.fillStyle = '#B4AFA6';
    ctx.font = '10px -apple-system, sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    ctx.fillText('50%', padL + iw, mid - 7);

    const pts = S.curve;
    if (pts.length < 1) return;

    const maxX = Math.max(20, pts.length);
    const X = (i) => padL + (iw * (i + 1)) / maxX;
    const Y = (wr) => padT + ih * (1 - wr);

    // 面积填充
    ctx.beginPath();
    ctx.moveTo(X(0), mid);
    pts.forEach((p, i) => ctx.lineTo(X(i), Y(p.black_winrate)));
    ctx.lineTo(X(pts.length - 1), mid);
    ctx.closePath();
    ctx.fillStyle = 'rgba(192,86,47,0.09)';
    ctx.fill();

    // 折线
    ctx.beginPath();
    pts.forEach((p, i) => {
      const x = X(i), y = Y(p.black_winrate);
      i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
    });
    ctx.strokeStyle = '#C0562F';
    ctx.lineWidth = 1.6;
    ctx.lineJoin = 'round';
    ctx.stroke();

    // 最新点
    const lastP = pts[pts.length - 1];
    ctx.beginPath();
    ctx.arc(X(pts.length - 1), Y(lastP.black_winrate), 2.6, 0, Math.PI * 2);
    ctx.fillStyle = '#C0562F';
    ctx.fill();

    // 右侧手数
    ctx.fillStyle = '#B4AFA6';
    ctx.textAlign = 'right';
    ctx.fillText(`${pts.length} 手`, padL + iw, padT - 8);
  }

  /* ---------------- 面板渲染 ---------------- */

  const el = (id) => document.getElementById(id);

  function renderPlayers() {
    const blk = el('pBlack'), wht = el('pWhite');
    blk.classList.toggle('active', S.thinking === 1);
    wht.classList.toggle('active', S.thinking === 2);

    if (S.engines) {
      el('subBlack').textContent = S.engines.black.label;
      el('subWhite').textContent = S.engines.white.label;
      el('pBlack').querySelector('.p-name').textContent = S.engines.black.name;
      el('pWhite').querySelector('.p-name').textContent = S.engines.white.name;
    }

    // 各方最近一次落子时自己的胜率
    const lastB = [...S.curve].reverse().find((p) => p.color === 1);
    const lastW = [...S.curve].reverse().find((p) => p.color === 2);
    const wb = lastB ? lastB.winrate : null;
    const ww = lastW ? lastW.winrate : null;

    el('wrBlack').textContent = wb === null ? '–' : (wb * 100).toFixed(0) + '%';
    el('wrWhite').textContent = ww === null ? '–' : (ww * 100).toFixed(0) + '%';
    el('barBlack').style.width = wb === null ? '0%' : (wb * 100).toFixed(0) + '%';
    el('barWhite').style.width = ww === null ? '0%' : (ww * 100).toFixed(0) + '%';
  }

  function renderCands() {
    const box = el('candList');
    if (!S.cands.length) {
      const human = S.last && S.last.is_human;
      box.innerHTML = human
        ? '<div class="empty">这一手由我落子，没有搜索结果</div>'
        : '<div class="empty">等待第一手…</div>';
      return;
    }
    const colorCls = S.last ? (S.last.color === 1 ? 'b' : 'w') : 'b';
    box.innerHTML = S.cands.map((c, i) => {
      const pct = (c.winrate * 100).toFixed(1);
      const sel = i === S.selCand ? ' sel' : '';
      return `<div class="cand ${colorCls}${sel}" data-i="${i}">
        <span class="rank">${i + 1}</span>
        <span class="coord">${c.coord}</span>
        <span class="bar"><i style="width:${Math.max(2, c.winrate * 100)}%"></i></span>
        <span class="pct">${pct}%</span>
        <span class="visits">${c.visits}</span>
      </div>`;
    }).join('');

    box.querySelectorAll('.cand').forEach((node) => {
      node.addEventListener('click', () => {
        const i = parseInt(node.dataset.i, 10);
        S.selCand = S.selCand === i ? -1 : i;
        renderCands();
        draw();
      });
    });
  }

  function renderLog(entry) {
    const box = el('logList');
    const item = document.createElement('div');
    item.className = 'log-item' + (entry.is_human ? ' me' : '');
    item.dataset.no = entry.move_no;
    const stoneCls = entry.color === 1 ? 'black' : 'white';
    const wr = (entry.winrate * 100).toFixed(1);
    item.innerHTML = `
      <div class="li-hd">
        <span>#${entry.move_no}</span>
        <span class="stone ${stoneCls}"></span>
        <span class="li-coord">${entry.coord === 'pass' ? '停一手' : entry.coord}</span>
        <span class="li-wr">${wr}% · ${entry.visits} 次</span>
      </div>
      <div class="li-txt">${escapeHtml(entry.narration || '')}</div>`;
    box.appendChild(item);
    box.scrollTop = box.scrollHeight;
    el('logCount').textContent = `${S.moveNo} 手`;
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (m) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[m]));
  }

  /* ---------------- 状态同步 ---------------- */

  function applyState(st) {
    S.size = st.size;
    S.komi = st.komi;
    S.grid = st.grid || [];
    S.moveNo = st.move_no || 0;
    S.turn = st.turn || 1;
    S.captures = st.captures || { black: 0, white: 0 };
    S.curve = (st.curve || []).map((p) => ({
      move_no: p.move_no,
      color: p.color,
      winrate: p.winrate,
      black_winrate: p.black_winrate !== undefined
        ? p.black_winrate
        : (p.color === 1 ? p.winrate : 1 - p.winrate),
    }));
    S.engines = st.engines || null;
    S.last = st.last || null;
    S.paused = !!st.paused;
    S.finished = !!st.finished;
    S.started = S.moveNo > 0;
    S.cands = (S.last && S.last.candidates) ? S.last.candidates : [];
    S.ownership = (S.last && S.last.ownership) || null;
    S.useLlm = !!st.use_llm;
    el('chkLlm').checked = S.useLlm;

    el('moveNo').textContent = `第 ${S.moveNo} 手`;
    el('selSize').value = String(S.size);
    el('inpKomi').value = String(S.komi);
    // 先把选项建好，再回填当前值——顺序反了会静默失败，下拉框空着
    if (st.engine_options) buildEngineSelects(st.engine_options, st.engine_groups);
    el('selBlack').value = st.black_engine || 'katago_1200';
    el('selWhite').value = st.white_engine || 'katago_400';
    if (S.engines) {
      el('engineVs').textContent = `${S.engines.black.name}  vs  ${S.engines.white.name}`;
    }
    updateTags();
    layout();
    renderCands();
    renderPlayers();
    drawCurve();
    el('logList').innerHTML = '';
    el('logCount').textContent = `${S.moveNo} 手`;
  }

  function updateTags() {
    const tag = el('turnTag');
    const res = el('resultTag');
    if (S.finished && S.result) {
      tag.textContent = '已结束';
      tag.className = 'tag idle';
      res.textContent = S.result;
      res.className = 'tag result show';
      return;
    }
    res.className = 'tag result';
    if (!S.started) {
      tag.textContent = '未开始';
      tag.className = 'tag idle';
    } else if (S.paused) {
      tag.textContent = '已暂停';
      tag.className = 'tag idle';
    } else {
      tag.textContent = S.turn === 1 ? '黑方落子' : '白方落子';
      tag.className = 'tag live';
    }
  }

  /* ---------------- 事件流 ---------------- */

  function connect() {
    const es = new EventSource('/api/events');

    es.onmessage = (e) => {
      let d;
      try { d = JSON.parse(e.data); } catch { return; }
      switch (d.event) {
        case 'state':
          applyState(d.state);
          break;

        case 'waiting':
          S.thinking = d.color;
          S.started = true;
          el('thinkingBar').classList.remove('hidden');
          el('thinkingText').textContent =
            d.color === 1 ? '轮到林晚落子，等我想想…' : '等待 KataGo';
          updateTags();
          renderPlayers();
          break;

        case 'thinking':
          S.thinking = d.color;
          S.started = true;
          el('thinkingBar').classList.remove('hidden');
          el('thinkingText').textContent =
            `${d.color === 1 ? '黑方' : '白方'} ${d.name} 正在思考 · 第 ${d.move_no} 手`;
          updateTags();
          renderPlayers();
          break;

        case 'move': {
          const m = d.move;
          S.thinking = null;
          el('thinkingBar').classList.add('hidden');
          S.grid = m.grid;
          S.moveNo = m.move_no;
          S.turn = m.color === 1 ? 2 : 1;
          S.last = m;
          S.cands = m.candidates || [];
          S.ownership = m.ownership || null;
          S.selCand = -1;
          S.curve.push({
            move_no: m.move_no,
            color: m.color,
            winrate: m.winrate,
            black_winrate: m.black_winrate !== undefined
              ? m.black_winrate
              : (m.color === 1 ? m.winrate : 1 - m.winrate),
          });
          el('moveNo').textContent = `第 ${S.moveNo} 手`;
          renderCands();
          renderPlayers();
          draw();
          drawCurve();
          renderLog(m);
          updateTags();
          break;
        }

        case 'narration': {
          const node = document.querySelector(`.log-item[data-no="${d.move_no}"] .li-txt`);
          if (node) {
            node.textContent = d.text;
            node.classList.add('llm');
          }
          break;
        }

        case 'end':
          S.thinking = null;
          S.finished = true;
          S.result = d.result;
          el('thinkingBar').classList.add('hidden');
          el('btnStart').textContent = '再来一局';
          updateTags();
          renderPlayers();
          break;

        case 'error':
          el('thinkingText').textContent = d.message;
          break;
      }
    };

    es.onerror = () => {
      el('turnTag').textContent = '连接断开';
      el('turnTag').className = 'tag idle';
    };
  }

  /* ---------------- 控制 ---------------- */

  async function control(action, extra = {}) {
    try {
      const res = await fetch('/api/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, ...extra }),
      });
      return await res.json();
    } catch (err) {
      console.warn('control failed', err);
      return null;
    }
  }

  /* ---------------- 设置面板 ---------------- */

  function openSettings(open) {
    el('settings').classList.toggle('open', open);
    el('mask').classList.toggle('hidden', !open);
  }

  /**
   * 按「引擎族」分组重建黑白两个下拉框。
   * 只在选项真的变了才重建，免得每次 state 推送都把用户正在选的值冲掉。
   */
  function buildEngineSelects(opts, groups) {
    const sig = opts.map((o) => `${o.key}|${o.label}`).join(',');
    if (S.engineSig === sig) return;
    S.engineSig = sig;
    S.engineOptions = opts;

    const order = (groups && groups.length ? groups : [])
      .concat([...new Set(opts.map((o) => o.group || '其他'))]);
    const seen = new Set();
    let html = '';
    for (const g of order) {
      if (seen.has(g)) continue;
      seen.add(g);
      const items = opts.filter((o) => (o.group || '其他') === g);
      if (!items.length) continue;
      html += `<optgroup label="${g}">`;
      for (const o of items) {
        const d = (o.desc || '').replace(/"/g, '&quot;');
        html += `<option value="${o.key}" title="${d}">${o.label}</option>`;
      }
      html += '</optgroup>';
    }
    el('selBlack').innerHTML = html;
    el('selWhite').innerHTML = html;
  }

  function showEngineDesc(which) {
    const key = el(which).value;
    const opt = (S.engineOptions || []).find((o) => o.key === key);
    setHint(opt && opt.desc ? `${opt.label}：${opt.desc}` : '');
  }

  function setHint(msg) {
    el('setHint').textContent = msg || '';
  }

  el('btnSettings').addEventListener('click', () => {
    openSettings(true);
    loadGames();
  });
  el('btnCloseSet').addEventListener('click', () => openSettings(false));
  el('mask').addEventListener('click', () => openSettings(false));

  el('chkOwnership').addEventListener('change', () => {
    showOwnership = el('chkOwnership').checked;
    draw();
  });

  el('chkLlm').addEventListener('change', async () => {
    const next = el('chkLlm').checked;
    const r = await control('llm', { value: next });
    if (r && r.ok === false) {
      el('chkLlm').checked = false;
      setHint(r.error || '解说开启失败');
      return;
    }
    S.useLlm = next;
    setHint(next ? '解说已开启，每手会多花 0.3~1 秒' : '');
  });

  el('selBlack').addEventListener('change', () => showEngineDesc('selBlack'));
  el('selWhite').addEventListener('change', () => showEngineDesc('selWhite'));

  document.querySelectorAll('.preset').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (btn.dataset.black) el('selBlack').value = btn.dataset.black;
      if (btn.dataset.white) el('selWhite').value = btn.dataset.white;
      if (btn.dataset.size) {
        el('selSize').value = btn.dataset.size;
        el('inpKomi').value = btn.dataset.size === '9' ? '6.5' : '7.5';
      }
      showEngineDesc('selBlack');
      setHint('组合已选好，点「应用并重开」生效');
    });
  });

  el('btnApply').addEventListener('click', async () => {
    const black = el('selBlack').value;
    const white = el('selWhite').value;
    if (black === 'human' && white === 'human') {
      setHint('两边不能都设成「我手动落子」，至少留一边给引擎');
      return;
    }
    el('btnApply').disabled = true;
    setHint('正在切换模型…');
    const reply = await control('configure', {
      black,
      white,
      size: parseInt(el('selSize').value, 10),
      komi: parseFloat(el('inpKomi').value),
    });
    el('btnApply').disabled = false;
    if (!reply || reply.ok === false) {
      setHint(`切换失败：${(reply && reply.error) || '服务无响应'}`);
      return;
    }
    // 本地状态清空，等 state 事件重建
    S.started = false;
    S.finished = false;
    S.result = '';
    S.curve = [];
    S.cands = [];
    S.last = null;
    S.ownership = null;
    S.moveNo = 0;
    S.selCand = -1;
    el('logList').innerHTML = '';
    el('thinkingBar').classList.add('hidden');
    el('btnStart').textContent = '开始';
    openSettings(false);
  });

  /* ---------------- 控制按钮 ---------------- */

  el('btnStart').addEventListener('click', () => {
    S.started = true;
    S.finished = false;
    S.result = '';
    control('start');
    updateTags();
  });

  el('btnPause').addEventListener('click', async () => {
    const next = !S.paused;
    await control(next ? 'pause' : 'resume');
    S.paused = next;
    updateTags();
  });

  el('btnStep').addEventListener('click', () => {
    S.started = true;
    control('step');
  });

  el('btnReset').addEventListener('click', async () => {
    S.started = false;
    S.finished = false;
    S.result = '';
    S.thinking = null;
    S.curve = [];
    S.cands = [];
    S.selCand = -1;
    S.last = null;
    el('logList').innerHTML = '';
    el('thinkingBar').classList.add('hidden');
    el('btnStart').textContent = '开始';
    await control('reset', { size: S.size });
    updateTags();
  });

  const speed = el('speed');
  speed.addEventListener('input', () => {
    const v = parseInt(speed.value, 10);
    // 0 -> 1.2s 停顿，12 -> 0s
    control('speed', { value: (1.2 - (v / 12) * 1.2).toFixed(2) });
  });

  /* ---------------- 对局回看 ---------------- */

  const gameSel = el('gameSel');
  let gameCache = [];

  async function loadGames() {
    try {
      const r = await fetch('/api/games');
      const d = await r.json();
      gameCache = d.games || [];
      gameSel.innerHTML = '<option value="">对局列表…</option>' +
        gameCache.map((g, i) => {
          const sc = g.score === null || g.score === undefined ? '–' : (g.score > 0 ? '+' : '') + g.score;
          return `<option value="${i}">${g.tag} · ${g.won ? '胜' : '负'} ${sc} · ${g.count}手</option>`;
        }).join('');
    } catch (e) { /* 忽略 */ }
  }

  gameSel.addEventListener('focus', loadGames);
  gameSel.addEventListener('change', async () => {
    const i = parseInt(gameSel.value, 10);
    if (isNaN(i) || !gameCache[i]) return;
    await fetch('/api/load_moves', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ moves: gameCache[i].moves, size: 9 }),
    });
  });

  window.addEventListener('resize', () => {
    layout();
    drawCurve();
  });

  /* ---------------- 启动 ---------------- */

  fetch('/api/state').then((r) => r.json()).then(applyState).catch(() => {});
  connect();
  control('speed', { value: 0.4 });
  layout();
  setTimeout(() => { layout(); drawCurve(); }, 120);
})();
