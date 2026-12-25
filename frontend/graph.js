'use strict';

let graphState = null; // {overlay, canvas, ctx, nodes, edges, raf, scale, tx, ty, drag, hover, moved}
let graphOpening = false; // 重入守卫：await 期间 graphState 仍为 null，双击会开出两个孤儿 overlay（审计）

async function openGraph() {
  if (graphState || graphOpening) return;
  graphOpening = true;
  let data;
  try {
    data = await apiFetch('/api/graph');
  } catch (e) {
    graphOpening = false;
    toast('图谱加载失败：' + (e.message || ''));
    return;
  }
  graphOpening = false;
  if (graphState) return; // await 窗口内已被别的路径打开：放弃本次
  // 空态：0 节点时开全屏空画布只会让人困惑（审计 R4 #24）
  if (!data.nodes || !data.nodes.length) {
    toast('还没有可成图的笔记：先写几篇带 [[链接]] 的笔记再来');
    return;
  }
  const overlay = document.createElement('div');
  overlay.className = 'graph-mask';
  const count = (data.nodes || []).length + ' 节点 · ' + (data.edges || []).length + ' 连线';
  overlay.innerHTML =
    '<div class="graph-head"><h3>关系图谱</h3>' +
    '<span>' + esc(count) + '</span>' +
    '<button class="icon-btn" id="graphClose" title="关闭 (Esc)"><svg class="ic"><use href="#i-x"/></svg></button></div>' +
    '<div class="graph-canvas"><canvas id="graphCanvas"></canvas>' +
    '<div class="graph-hint">拖拽拨动 · 滚轮缩放 · 单击节点打开笔记 · Esc 关闭</div></div>';
  document.body.appendChild(overlay);

  const canvas = overlay.querySelector('#graphCanvas');
  const ctx = canvas.getContext('2d');
  // 初始布局：圆环摆放，力导向会在几十帧内自然收敛
  const nodes = (data.nodes || []).map((n, i, arr) => {
    const ang = (i / Math.max(arr.length, 1)) * Math.PI * 2;
    return {
      id: n.id, title: n.title, degree: n.degree,
      x: Math.cos(ang) * 220, y: Math.sin(ang) * 220, vx: 0, vy: 0,
    };
  });
  const byId = new Map(nodes.map(n => [n.id, n]));
  const edges = (data.edges || []).map(e => ({ a: byId.get(e[0]), b: byId.get(e[1]) })).filter(e => e.a && e.b);
  // Keep live computed styles so theme changes also reach the canvas.
  const palette = getComputedStyle(canvas.parentElement);
  const accent = getComputedStyle(overlay.querySelector('#graphClose'));
  graphState = { palette, accent, overlay, canvas, ctx, nodes, edges, raf: 0, scale: 1, tx: 0, ty: 0, drag: null, hover: null, down: null };

  overlay.querySelector('#graphClose').addEventListener('click', closeGraph);
  canvas.addEventListener('mousedown', graphMouseDown);
  canvas.addEventListener('mousemove', graphMouseMove);
  window.addEventListener('mouseup', graphMouseUp);
  canvas.addEventListener('wheel', graphWheel, { passive: false });
  canvas.addEventListener('dblclick', graphDblClick);
  graphState.onResize = resizeGraphCanvas;
  window.addEventListener('resize', graphState.onResize);
  resizeGraphCanvas();
  graphLoop();
}

function resizeGraphCanvas() {
  if (!graphState) return;
  const wrap = graphState.canvas.parentElement;
  const dpr = window.devicePixelRatio || 1;
  graphState.canvas.width = wrap.clientWidth * dpr;
  graphState.canvas.height = wrap.clientHeight * dpr;
  graphState.dpr = dpr;
  graphDblClick();
}

function graphToWorld(mx, my) {
  const g = graphState;
  const rect = g.canvas.getBoundingClientRect();
  return { x: (mx - rect.left - g.tx) / g.scale, y: (my - rect.top - g.ty) / g.scale };
}

function graphNodeAt(wx, wy) {
  const g = graphState;
  for (const n of g.nodes) {
    const r = 7 + Math.min(n.degree, 6);
    if ((n.x - wx) * (n.x - wx) + (n.y - wy) * (n.y - wy) <= (r + 5) * (r + 5)) return n;
  }
  return null;
}

function graphMouseDown(e) {
  const g = graphState;
  const w = graphToWorld(e.clientX, e.clientY);
  const n = graphNodeAt(w.x, w.y);
  g.down = { mx: e.clientX, my: e.clientY, moved: false };
  if (n) g.drag = { node: n };
}

function graphMouseMove(e) {
  const g = graphState;
  if (g.drag) {
    if (Math.hypot(e.clientX - g.down.mx, e.clientY - g.down.my) > 4) g.down.moved = true;
    if (!g.down.moved) return;
    const w = graphToWorld(e.clientX, e.clientY);
    g.drag.node.x = w.x; g.drag.node.y = w.y;
    g.drag.node.vx = g.drag.node.vy = 0;
  } else if (g.down && (Math.abs(e.clientX - g.down.mx) > 4 || Math.abs(e.clientY - g.down.my) > 4)) {
    // 空白处拖拽 = 平移画布
    g.tx += e.clientX - g.down.mx;
    g.ty += e.clientY - g.down.my;
    g.down.mx = e.clientX; g.down.my = e.clientY;
    g.down.moved = true;
  }
  const w = graphToWorld(e.clientX, e.clientY);
  g.hover = graphNodeAt(w.x, w.y);
  g.canvas.style.cursor = g.drag ? 'grabbing' : (g.hover ? 'pointer' : 'grab');
}

function graphMouseUp(e) {
  const g = graphState;
  if (!g) return;
  // 单击（几乎未移动）节点 → 打开笔记并关闭图谱
  const clicked = g.down && !g.down.moved && g.drag?.node;
  g.drag = null;
  g.down = null;
  if (clicked) { closeGraph(); openNote(clicked.id); }
}

function graphWheel(e) {
  e.preventDefault();
  const g = graphState;
  const scale = Math.max(.2, Math.min(4, g.scale * (e.deltaY < 0 ? 1.1 : .9)));
  const factor = scale / g.scale;
  const rect = g.canvas.getBoundingClientRect();
  const mx = e.clientX - rect.left, my = e.clientY - rect.top;
  // 以鼠标位置为中心缩放
  g.tx = mx - (mx - g.tx) * factor;
  g.ty = my - (my - g.ty) * factor;
  g.scale = scale;
}

function graphDblClick() {
  const g = graphState;
  const box = g.canvas.getBoundingClientRect();
  g.tx = box.width / 2;
  g.ty = box.height / 2;
  g.scale = Math.max(.2, Math.min(1, (box.width - 72) / 440, (box.height - 64) / 440));
}

function closeGraph() {
  if (!graphState) return;
  cancelAnimationFrame(graphState.raf);
  window.removeEventListener('resize', graphState.onResize);
  window.removeEventListener('mouseup', graphMouseUp);
  graphState.overlay.remove();
  graphState = null;
}

function graphLoop() {
  if (!graphState) return;
  const g = graphState;
  const nodes = g.nodes, edges = g.edges;
  // 斥力（O(n²)，家用规模节点数 < 数百，无压力）
  for (let i = 0; i < nodes.length; i++) {
    for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j];
      let dx = a.x - b.x, dy = a.y - b.y;
      let d2 = dx * dx + dy * dy;
      if (d2 < 1) { dx = Math.random() - 0.5; dy = Math.random() - 0.5; d2 = 1; }
      const d = Math.sqrt(d2);
      const f = 2600 / d2;
      a.vx += (dx / d) * f; a.vy += (dy / d) * f;
      b.vx -= (dx / d) * f; b.vy -= (dy / d) * f;
    }
  }
  // 弹簧（沿边收缩到目标距离）
  for (const e of edges) {
    const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y;
    const d = Math.max(Math.sqrt(dx * dx + dy * dy), 1);
    const f = (d - 150) * 0.015;
    e.a.vx += (dx / d) * f; e.a.vy += (dy / d) * f;
    e.b.vx -= (dx / d) * f; e.b.vy -= (dy / d) * f;
  }
  // 向心 + 阻尼 + 积分
  for (const n of nodes) {
    n.vx -= n.x * 0.003; n.vy -= n.y * 0.003;
    n.vx *= 0.85; n.vy *= 0.85;
    if (!g.drag || g.drag.node !== n) { n.x += n.vx; n.y += n.vy; }
  }
  // 绘制
  const ctx = g.ctx, dpr = g.dpr || 1;
  const ink = g.palette.color, accent = g.accent.color, sun = g.palette.outlineColor;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, g.canvas.width, g.canvas.height);
  ctx.setTransform(dpr * g.scale, 0, 0, dpr * g.scale, dpr * g.tx, dpr * g.ty);
  ctx.strokeStyle = g.hover ? accent : g.palette.borderTopColor;
  ctx.lineWidth = 1.5 / g.scale;
  ctx.beginPath();
  for (const e of edges) {
    if (g.hover && e.a !== g.hover && e.b !== g.hover) continue;
    ctx.moveTo(e.a.x, e.a.y);
    ctx.lineTo(e.b.x, e.b.y);
  }
  ctx.stroke();
  for (const n of nodes) {
    const r = 6 + Math.min(n.degree, 6);
    const hot = g.hover === n;
    ctx.beginPath();
    ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
    ctx.fillStyle = n.id === currentNoteId ? sun : accent;
    ctx.fill();
    if (hot || n.id === currentNoteId) { ctx.strokeStyle = g.accent.borderTopColor; ctx.lineWidth = 5 / g.scale; ctx.stroke(); }
    // 标签（随缩放保持可读）
    ctx.fillStyle = hot ? accent : ink;
    ctx.font = (14 / Math.sqrt(g.scale)).toFixed(1) + 'px sans-serif';
    ctx.textAlign = 'center';
    const t = n.title.length > 14 ? n.title.slice(0, 13) + '…' : n.title;
    ctx.fillText(t, n.x, n.y + r + 19 / Math.sqrt(g.scale));
  }
  g.raf = requestAnimationFrame(graphLoop);
}
