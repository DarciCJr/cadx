"use strict";
// CADX — editor 2D no navegador, no estilo CAD.
// • Editáveis por propriedade: LINE, TEXT, MTEXT, CIRCLE, ARC, LWPOLYLINE do model space.
// • Qualquer entidade do model (blocos, hachuras, cotas…) pode ser movida, copiada, girada, escalada,
//   espelhada, apagada e trocada de layer: a tela guarda a operação e o servidor aplica com o ezdxf.
// • Desenho por matriz afim (mundo → tela); viewports de layout usam a matriz model → papel do servidor.
// • A cena fica em cache: mover o mouse só redesenha cursor/snap/pré-visualização.

const $ = (id) => document.getElementById(id);
const cv = $("cv"), screenCtx = cv.getContext("2d");
// a cena é desenhada na CPU: desenho grande no GPU fazia o navegador perder o contexto (tela em branco no layout)
const sceneCv = document.createElement("canvas"), sceneCtx = sceneCv.getContext("2d", { willReadFrequently: true });
// se mesmo assim o contexto cair (GPU reiniciada, aba em segundo plano), redesenha quando ele voltar
for (const c of [cv, sceneCv]) c.addEventListener("contextrestored", () => draw());
let g = screenCtx;
const meas = document.createElement("canvas").getContext("2d");
meas.font = "100px Arial";
const BIG = 20000; // acima disso, pan/zoom deslocam a imagem e redesenham ao parar

const S = {
  doc: null, model: [], layouts: [], groups: new Map(),
  space: "Model", views: {}, vp: null,
  layerOn: new Set(), newLayers: [], ops: [], sheets: [], dels: [], vpBase: new Map(),
  baseline: new Map(),
  bg: "dark", ortho: false, osnap: true, grid: false, lwt: false,
  cmd: null, sel: new Set(), ask: null,
  undo: [], redo: [],
  drag: null, box: null,
  mouse: { sx: -1, sy: -1, wx: 0, wy: 0, shift: false, in: false },
  snap: null, measure: null, find: { q: "", hits: [], i: -1 },
  lastCmd: "", newId: 1, textH: 2.5, offsetD: 1, midClick: 0,
  sceneDirty: true, sceneView: null, interacting: false,
};

// ------------------------------------------------------------ matrizes [a b c d e f] (como o canvas)
const mul = (A, B) => [A[0] * B[0] + A[2] * B[1], A[1] * B[0] + A[3] * B[1], A[0] * B[2] + A[2] * B[3],
  A[1] * B[2] + A[3] * B[3], A[0] * B[4] + A[2] * B[5] + A[4], A[1] * B[4] + A[3] * B[5] + A[5]];
const ap = (M, p) => [M[0] * p[0] + M[2] * p[1] + M[4], M[1] * p[0] + M[3] * p[1] + M[5]];
function inv(M) {
  const d = M[0] * M[3] - M[1] * M[2];
  return [M[3] / d, -M[1] / d, -M[2] / d, M[0] / d, (M[2] * M[5] - M[3] * M[4]) / d, (M[1] * M[4] - M[0] * M[5]) / d];
}
const det = (M) => M[0] * M[3] - M[1] * M[2];
const scaleOf = (M) => Math.sqrt(Math.abs(det(M)));
const viewM = (v) => [v.s, 0, 0, -v.s, -v.ox * v.s, v.oy * v.s];
const T = (dx, dy) => [1, 0, 0, 1, dx, dy];
const about = (p, A) => mul(T(p[0], p[1]), mul(A, T(-p[0], -p[1])));
const R = (a) => [Math.cos(a), Math.sin(a), -Math.sin(a), Math.cos(a), 0, 0];
const Sc = (k) => [k, 0, 0, k, 0, 0];
function mirrorM(p1, p2) {
  const a = Math.atan2(p2[1] - p1[1], p2[0] - p1[0]), c = Math.cos(2 * a), s = Math.sin(2 * a);
  return about(p1, [c, s, s, -c, 0, 0]);
}
const D2R = Math.PI / 180;
const dist = (a, b) => Math.hypot(b[0] - a[0], b[1] - a[1]);
const angDeg = (a, b) => Math.atan2(b[1] - a[1], b[0] - a[0]) / D2R;
const fmt = (v) => String(+(+v).toFixed(4));

const layout = () => S.layouts.find((l) => l.name === S.space) || null;
const view = () => (S.views[S.space] ||= { s: 1, ox: 0, oy: 0 });
const curM = () => (S.vp ? mul(viewM(view()), S.vp.m) : viewM(view()));
const work = () => (S.space === "Model" || S.vp ? S.model : layout().entities);
const editableSpace = () => S.space === "Model" || !S.vp; // Model e papel da folha; com viewport ativo só se enquadra
const toS = (p) => ap(curM(), p);
const toW = (sx, sy) => ap(inv(curM()), [sx, sy]);
const keyOf = (e) => e.grp || e.handle;

function cssSize() { const r = cv.getBoundingClientRect(); return [r.width, r.height]; }
function resize() {
  const [w, h] = cssSize(), d = devicePixelRatio || 1;
  cv.width = sceneCv.width = Math.round(w * d); cv.height = sceneCv.height = Math.round(h * d);
  draw();
}

// ------------------------------------------------------------ geometria
/** arco de um segmento com bulge: centro, raio, ângulos e sentido */
function bulgeArc(p1, p2, b) {
  const th = 4 * Math.atan(b), c = dist(p1, p2), r = c / (2 * Math.sin(Math.abs(th) / 2));
  const mx = (p1[0] + p2[0]) / 2, my = (p1[1] + p2[1]) / 2, h = Math.sqrt(Math.max(r * r - c * c / 4, 0));
  const ux = (p2[0] - p1[0]) / c, uy = (p2[1] - p1[1]) / c, sgn = (b > 0) === (Math.abs(th) < Math.PI) ? 1 : -1;
  const cen = [mx - uy * h * sgn, my + ux * h * sgn];
  return { c: cen, r, a1: Math.atan2(p1[1] - cen[1], p1[0] - cen[0]), a2: Math.atan2(p2[1] - cen[1], p2[0] - cen[0]), ccw: b > 0 };
}
function arcPts(c, r, a1, a2, ccw, out) {
  let span = ccw ? a2 - a1 : a1 - a2;
  while (span <= 0) span += 2 * Math.PI;
  const n = Math.max(2, Math.ceil(span / (Math.PI / 32)));
  for (let i = 0; i <= n; i++) { const a = a1 + (ccw ? 1 : -1) * span * i / n; out.push([c[0] + r * Math.cos(a), c[1] + r * Math.sin(a)]); }
  return out;
}
function plSegs(e) { // [[p1, p2, bulge]…]
  const P = e.points, segs = [];
  for (let i = 0; i < P.length - (e.closed ? 0 : 1); i++) { const a = P[i], b = P[(i + 1) % P.length]; segs.push([a, b, a[2] || 0]); }
  return segs;
}
function dimGeom(e) {
  const p1 = e.p1, p2 = e.p2, bs = e.base;
  let u;
  if (e.kind === "aligned") { const L = dist(p1, p2) || 1; u = [(p2[0] - p1[0]) / L, (p2[1] - p1[1]) / L]; }
  else u = [Math.cos((e.angle || 0) * D2R), Math.sin((e.angle || 0) * D2R)];
  const n = [-u[1], u[0]], dn = (p) => (bs[0] - p[0]) * n[0] + (bs[1] - p[1]) * n[1];
  const q1 = [p1[0] + n[0] * dn(p1), p1[1] + n[1] * dn(p1)], q2 = [p2[0] + n[0] * dn(p2), p2[1] + n[1] * dn(p2)];
  const val = Math.abs((p2[0] - p1[0]) * u[0] + (p2[1] - p1[1]) * u[1]), h = e.height || S.textH;
  let rot = Math.atan2(u[1], u[0]) / D2R; if (rot > 90.01 || rot < -89.99) rot += 180;
  const mid = [(q1[0] + q2[0]) / 2 + n[0] * h * 0.4, (q1[1] + q2[1]) / 2 + n[1] * h * 0.4];
  return { lines: [[p1, q1], [p2, q2], [q1, q2]], text: { type: "TEXT", insert: mid, rotation: rot, height: h, text: fmt(val), halign: 1, valign: 1 } };
}
/** polilinhas em coordenadas do mundo (para caixa, seleção, snap, aparar) */
function pts(e) {
  if (e._pts) return e._pts;
  let out;
  switch (e.type) {
    case "LINE": out = [[e.start, e.end]]; break;
    case "CIRCLE": out = [arcPts(e.center, e.radius, 0, 2 * Math.PI - 1e-9, true, [])]; out[0].push(out[0][0]); break;
    case "ARC": out = [arcPts(e.center, e.radius, e.start_angle * D2R, e.end_angle * D2R, true, [])]; break;
    case "LWPOLYLINE": {
      const o = [e.points[0]];
      for (const [a, b, bl] of plSegs(e)) { if (Math.abs(bl) < 1e-9) o.push(b); else { const k = bulgeArc(a, b, bl); arcPts(k.c, k.r, k.a1, k.a2, k.ccw, o); } }
      out = [o.map((p) => [p[0], p[1]])]; break;
    }
    case "POLY": out = e.polys; break;
    case "POINT": out = [[e.p]]; break;
    case "DIM": { const d = dimGeom(e), c = textCorners(d.text); out = d.lines.concat([c.concat([c[0]])]); break; }
    default: { if (!e.insert) { out = []; break; } const c = textCorners(e); out = [c.concat([c[0]])]; }
  }
  return (e._pts = out);
}
function bbox(e) {
  if (e._bb !== undefined) return e._bb;
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const pl of pts(e)) for (const p of pl) { if (p[0] < x0) x0 = p[0]; if (p[0] > x1) x1 = p[0]; if (p[1] < y0) y0 = p[1]; if (p[1] > y1) y1 = p[1]; }
  return (e._bb = x0 === Infinity ? null : [x0, y0, x1, y1]);
}
const touch = (e) => { delete e._bb; delete e._pts; delete e._tl; };
function boundsOf(list, filter) {
  let b = null;
  for (const e of list) {
    if (filter && !filter(e)) continue;
    const q = bbox(e); if (!q) continue;
    b = b ? [Math.min(b[0], q[0]), Math.min(b[1], q[1]), Math.max(b[2], q[2]), Math.max(b[3], q[3])] : q.slice();
  }
  return b;
}
const visibleEnt = (e) => S.layerOn.has(e.layer) && !e.hidden;
/** Extensão para enquadrar: deixa de fora objetos perdidos muito longe do desenho (ex.: uma polilinha a 600 km,
 * comum em desenhos com coordenadas UTM), que deixariam o desenho minúsculo. Só ignora se forem poucos (≤ 2%). */
function fitBounds(list, filter) {
  const qs = [];
  for (const e of list) { if (filter && !filter(e)) continue; const q = bbox(e); if (q) qs.push([q, e]); }
  if (!qs.length) return null;
  const all = (arr) => arr.reduce((b, [q]) => (b ? [Math.min(b[0], q[0]), Math.min(b[1], q[1]), Math.max(b[2], q[2]), Math.max(b[3], q[3])] : q.slice()), null);
  if (qs.length < 20) return all(qs);
  const pct = (arr, f) => arr[Math.min(arr.length - 1, Math.floor(f * arr.length))];
  const cx = qs.map(([q]) => (q[0] + q[2]) / 2).sort((a, b) => a - b), cy = qs.map(([q]) => (q[1] + q[3]) / 2).sort((a, b) => a - b);
  const x0 = pct(cx, 0.05), x1 = pct(cx, 0.95), y0 = pct(cy, 0.05), y1 = pct(cy, 0.95);
  const span = Math.max(x1 - x0, y1 - y0, 1e-6) * 3;
  const near = (q) => (q[0] + q[2]) / 2 > x0 - span && (q[0] + q[2]) / 2 < x1 + span && (q[1] + q[3]) / 2 > y0 - span && (q[1] + q[3]) / 2 < y1 + span;
  const keep = qs.filter(([q]) => near(q)), far = qs.filter(([q]) => !near(q));
  if (!far.length || far.length > qs.length * 0.02) return all(qs);
  const key = far.map(([, e]) => e.handle).join(",");
  if (S.farWarned !== key) {
    S.farWarned = key;
    log(`Enquadramento ignorou ${far.length} objeto(s) muito longe do desenho: ` +
      far.slice(0, 3).map(([, e]) => `${e.type} no layer ${e.layer} (handle ${e.handle})`).join("; ") +
      (far.length > 3 ? "…" : "") + ". Provavelmente perdido(s) na origem; confira e apague se não for usado.");
  }
  return all(keep);
}

// ------------------------------------------------------------ texto (layout em unidades de altura)
const TEXT_PITCH = 5 / 3;
function textLayout(e) {
  const key = e.text + "|" + (e.mw || 0) + "|" + e.height;
  if (e._tl && e._tlKey === key) return e._tl;
  let lines = e.type === "MTEXT" ? String(e.text).split("\n") : [String(e.text)];
  const wf = e.wf || 1;
  // MTEXT com largura de quadro: quebra as linhas como o CAD (senão notas longas saem da folha)
  if (e.type === "MTEXT" && e.mw > 0 && e.height > 0) lines = wrapLines(lines, e.mw / e.height / wf);
  const ws = lines.map((l) => meas.measureText(l).width / 100 * wf);
  let items, y0, y1;
  if (e.type === "MTEXT") {
    const a = (e.attach || 1) - 1, col = a % 3, row = Math.floor(a / 3), n = lines.length;
    const Tt = 1 + (n - 1) * TEXT_PITCH, first = -1 + [0, Tt / 2, Tt][row];
    items = lines.map((t, i) => ({ t, x: -ws[i] * col / 2, y: first - i * TEXT_PITCH }));
    y0 = first - (n - 1) * TEXT_PITCH - 0.25; y1 = first + 1;
  } else {
    const ha = e.halign || 0, va = e.valign || 0, f = ha === 1 || ha === 4 ? 0.5 : ha === 2 ? 1 : 0;
    const base = ha === 4 ? -0.5 : [0, 0.25, -0.5, -1][va] ?? 0;
    items = [{ t: lines[0], x: -ws[0] * f, y: base }];
    y0 = base - 0.25; y1 = base + 1;
  }
  const x0 = Math.min(...items.map((it) => it.x)), x1 = Math.max(...items.map((it, i) => it.x + ws[i]));
  e._tl = { items, box: [x0, y0, x1, y1] }; e._tlKey = key;
  return e._tl;
}
/** quebra cada parágrafo em palavras para caber na largura `maxW` (em alturas de texto) */
function wrapLines(paras, maxW) {
  const out = [], w = (t) => meas.measureText(t).width / 100;
  for (const p of paras) {
    if (w(p) <= maxW) { out.push(p); continue; }
    let cur = "";
    for (const word of p.split(/(?<= )/)) {
      if (cur && w(cur + word.trimEnd()) > maxW) { out.push(cur.trimEnd()); cur = word; } else cur += word;
    }
    out.push(cur.trimEnd());
  }
  return out;
}
function textCorners(e) {
  const [x0, y0, x1, y1] = textLayout(e).box, h = e.height, a = (e.rotation || 0) * D2R;
  const c = Math.cos(a), s = Math.sin(a), sx = e.mx ? -1 : 1, sy = e.my ? -1 : 1;
  return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]].map(([x, y]) => { x *= sx * h; y *= sy * h; return [e.insert[0] + x * c - y * s, e.insert[1] + x * s + y * c]; });
}

// ------------------------------------------------------------ transformações de entidades
/** texto legível após espelhar (MIRRTEXT=0): escolhe o giro mais próximo do original */
function readableRot(e, M) {
  const a = (e.rotation || 0) * D2R, d = [Math.cos(a), Math.sin(a)];
  const md = [M[0] * d[0] + M[2] * d[1], M[1] * d[0] + M[3] * d[1]], r = Math.atan2(md[1], md[0]) / D2R;
  return Math.cos((r - (e.rotation || 0)) * D2R) >= Math.cos((r + 180 - (e.rotation || 0)) * D2R) ? r : r + 180;
}
function xformItem(e, M) {
  const P = (p) => ap(M, p), k = scaleOf(M), mir = det(M) < 0, rotA = Math.atan2(M[1], M[0]) / D2R;
  switch (e.type) {
    case "LINE": e.start = P(e.start); e.end = P(e.end); break;
    case "CIRCLE": e.center = P(e.center); e.radius *= k; break;
    case "ARC": {
      const c = e.center, sp = P([c[0] + e.radius * Math.cos(e.start_angle * D2R), c[1] + e.radius * Math.sin(e.start_angle * D2R)]);
      const ep = P([c[0] + e.radius * Math.cos(e.end_angle * D2R), c[1] + e.radius * Math.sin(e.end_angle * D2R)]);
      e.center = P(c); e.radius *= k;
      const a1 = angDeg(e.center, sp), a2 = angDeg(e.center, ep);
      [e.start_angle, e.end_angle] = mir ? [a2, a1] : [a1, a2]; break;
    }
    case "LWPOLYLINE": e.points = e.points.map((p) => [...P(p), (p[2] || 0) * (mir ? -1 : 1)]); break;
    case "POLY":
      e.polys = e.polys.map((pl) => pl.map(P));
      if (e.ends) e.ends = e.ends.map(P);
      if (e.centers) e.centers = e.centers.map(P);
      break;
    case "POINT": e.p = P(e.p); break;
    case "DIM": e.p1 = P(e.p1); e.p2 = P(e.p2); e.base = P(e.base); e.angle = (e.angle || 0) + rotA; e.height = (e.height || S.textH) * k; break;
    default:
      if (!e.insert) break;
      e.insert = P(e.insert); e.height *= k;
      if (e.editable) e.rotation = mir ? readableRot(e, M) : (e.rotation || 0) + rotA;
      else {
        const a = (e.rotation || 0) * D2R;
        e.rotation = Math.atan2(M[1] * Math.cos(a) + M[3] * Math.sin(a), M[0] * Math.cos(a) + M[2] * Math.sin(a)) / D2R;
        if (mir) e.mx = !e.mx;
      }
  }
  touch(e);
}

// ------------------------------------------------------------ vista
function fitRect(b, v, w, h, margin = 0.92) {
  const bw = Math.max(b[2] - b[0], 1e-9), bh = Math.max(b[3] - b[1], 1e-9);
  v.s = margin * Math.min(w / bw, h / bh);
  v.ox = (b[0] + b[2]) / 2 - w / 2 / v.s; v.oy = (b[1] + b[3]) / 2 + h / 2 / v.s;
}
function fit() {
  if (!S.doc) return;
  const [w, h] = cssSize();
  if (S.vp && !S.vp.locked) {
    const b = fitBounds(S.model, visibleEnt); if (!b) return;
    const m = S.vp.m, k = scaleOf(m), Rm = [m[0] / k, m[1] / k, m[2] / k, m[3] / k];
    const nk = 0.95 * Math.min(S.vp.width / Math.max(b[2] - b[0], 1e-9), S.vp.height / Math.max(b[3] - b[1], 1e-9));
    const c = [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2], rc = [Rm[0] * c[0] + Rm[2] * c[1], Rm[1] * c[0] + Rm[3] * c[1]];
    S.vp.m = [Rm[0] * nk, Rm[1] * nk, Rm[2] * nk, Rm[3] * nk, S.vp.center[0] - nk * rc[0], S.vp.center[1] - nk * rc[1]];
    S.vp.scale = nk; updateBadge(); updateDirty(); draw(); return;
  }
  const L = layout();
  let b = null;
  const add = (q) => { if (q) b = b ? [Math.min(b[0], q[0]), Math.min(b[1], q[1]), Math.max(b[2], q[2]), Math.max(b[3], q[3])] : q.slice(); };
  // layout: enquadra a folha (o que está fora dela, como blocos esquecidos longe, não conta)
  if (L) { add(L.sheet); if (!L.sheet) { L.viewports.forEach((vp) => add(vpRect(vp))); add(boundsOf(L.entities, visibleEnt)); } }
  else add(fitBounds(S.model, visibleEnt));
  fitRect(b || [0, 0, 100, 100], view(), w, h);
  draw();
}
function viewChanged() {
  if (S.vp && !S.vp.locked) { clearTimeout(S.dirtyT); S.dirtyT = setTimeout(updateDirty, 300); } // reenquadro conta como alteração
  if ((S.vp && !S.vp.locked) || S.model.length < BIG) { draw(); return; }
  S.interacting = true; clearTimeout(S.idleT);
  S.idleT = setTimeout(() => { S.interacting = false; draw(); }, 160);
  overlay();
}
function zoomAt(sx, sy, k) {
  const v = view();
  if (S.vp && !S.vp.locked) { // viewport destravado: o zoom muda a escala do viewport (como no CAD)
    const P = ap(inv(viewM(v)), [sx, sy]), m = S.vp.m;
    S.vp.m = [m[0] * k, m[1] * k, m[2] * k, m[3] * k, P[0] + k * (m[4] - P[0]), P[1] + k * (m[5] - P[1])];
    S.vp.scale *= k; updateBadge();
  } else {
    const [wx, wy] = ap(inv(viewM(v)), [sx, sy]);
    v.s *= k; v.ox = wx - sx / v.s; v.oy = wy + sy / v.s;
  }
  viewChanged();
}
function panBy(dsx, dsy) {
  const v = view();
  if (S.vp && !S.vp.locked) { S.vp.m = S.vp.m.slice(); S.vp.m[4] += dsx / v.s; S.vp.m[5] -= dsy / v.s; }
  else { v.ox -= dsx / v.s; v.oy += dsy / v.s; }
  viewChanged();
}

// ------------------------------------------------------------ cores, tipos e espessuras de linha
function col(c) {
  if (S.bg === "light") { if (/^#f[ef]f[ef]f[ef]$/i.test(c)) return "#000000"; }
  else if (c === "#000000") return "#ffffff";
  return c;
}
const BG = { dark: { bg: "#0f1215", page: "#2a3038", paper: "#0f1215", cross: "#c8d0d8", grid: "#1d242b" },
  light: { bg: "#ffffff", page: "#c9ced4", paper: "#ffffff", cross: "#333a42", grid: "#e8ecf0" } };
function dashFor(e, k, ltf) {
  if (!e.lt || !S.doc) return null;
  const pat = S.doc.linetypes[e.lt]; if (!pat) return null;
  const f = (S.doc.ltscale || 1) * (e.lts || 1) * ltf, total = pat.reduce((a, b) => a + b, 0) * f;
  if (total * k < 4) return null;
  return pat.map((v) => Math.max(v * f, 1.5 / k));
}

// ------------------------------------------------------------ desenho
let raf = 0;
/** draw(): a cena mudou; overlay(): só cursor / snap / pré-visualização */
function draw() { S.sceneDirty = true; if (!raf) raf = requestAnimationFrame(render); }
function overlay() { if (!raf) raf = requestAnimationFrame(render); }
function setM(M) { const d = g._scale || devicePixelRatio || 1; g.setTransform(...mul([d, 0, 0, d, 0, 0], M)); }

function drawText(e) {
  const tl = textLayout(e), wf = e.wf || 1;
  g.save(); g.translate(e.insert[0], e.insert[1]); g.rotate((e.rotation || 0) * D2R);
  g.scale((e.mx ? -1 : 1) * wf * e.height / 100, -(e.my ? -1 : 1) * e.height / 100);
  g.font = "100px Arial"; g.textBaseline = "alphabetic";
  for (const it of tl.items) g.fillText(it.t, it.x * 100 / wf, -it.y * 100);
  g.restore();
}
function pathItem(e) {
  switch (e.type) {
    case "LINE": g.moveTo(e.start[0], e.start[1]); g.lineTo(e.end[0], e.end[1]); break;
    case "CIRCLE": g.moveTo(e.center[0] + e.radius, e.center[1]); g.arc(e.center[0], e.center[1], e.radius, 0, 2 * Math.PI); break;
    case "ARC": { const a = e.start_angle * D2R; g.moveTo(e.center[0] + e.radius * Math.cos(a), e.center[1] + e.radius * Math.sin(a)); g.arc(e.center[0], e.center[1], e.radius, a, e.end_angle * D2R, false); break; }
    case "LWPOLYLINE":
      g.moveTo(e.points[0][0], e.points[0][1]);
      for (const [a, b, bl] of plSegs(e)) { if (Math.abs(bl) < 1e-9) g.lineTo(b[0], b[1]); else { const k = bulgeArc(a, b, bl); g.arc(k.c[0], k.c[1], k.r, k.a1, k.a2, !k.ccw); } }
      break;
    case "POLY": for (const pl of e.polys) { g.moveTo(pl[0][0], pl[0][1]); for (let i = 1; i < pl.length; i++) g.lineTo(pl[i][0], pl[i][1]); } break;
    case "DIM": for (const [a, b] of dimGeom(e).lines) { g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); } break;
  }
}
function drawItem(e, k, ltf, hl) {
  const c = hl || col(e.color);
  g.strokeStyle = c; g.fillStyle = c;
  g.lineWidth = (!hl && S.lwt && e.lw ? Math.max(1, e.lw / 100 * 3) : hl ? 2 : 1) / k;
  const dash = hl ? [6 / k, 4 / k] : dashFor(e, k, ltf);
  g.setLineDash(dash || []);
  if (e.type === "POINT") { if (!e.hidden || hl) { const r = 2 / k; g.fillRect(e.p[0] - r, e.p[1] - r, 2 * r, 2 * r); } return; }
  if (e.insert && e.type !== "DIM") {
    if (hl) { g.beginPath(); textCorners(e).forEach((p, i) => (i ? g.lineTo(...p) : g.moveTo(...p))); g.closePath(); g.stroke(); }
    if (e.height * k >= 1.2) drawText(e);
    return;
  }
  g.beginPath(); pathItem(e);
  if (e.fill && !hl) { g.globalAlpha = e.tint ? 0.25 : 1; g.fill("evenodd"); g.globalAlpha = 1; if (e.tint) g.stroke(); }
  else g.stroke();
  if (e.type === "DIM") { g.setLineDash([]); const t = dimGeom(e).text; if (t.height * k >= 1.2) drawText(t); }
}
function drawList(list, M, frozen, ltf, clipW) {
  setM(M);
  const k = scaleOf(M), tiny = 0.6 / k;
  for (const e of list) {
    if (!S.layerOn.has(e.layer) || e.hidden || (frozen && frozen.has(e.layer))) continue;
    const b = bbox(e);
    if (b && (b[2] < clipW[0] || b[0] > clipW[2] || b[3] < clipW[1] || b[1] > clipW[3])) continue;
    if (b && b[2] - b[0] < tiny && b[3] - b[1] < tiny && e.type !== "POINT") continue; // menor que um pixel
    drawItem(e, k, ltf);
  }
  g.setLineDash([]);
}
function worldRect(M, sx0, sy0, sx1, sy1) {
  const I = inv(M), p = [[sx0, sy0], [sx1, sy0], [sx1, sy1], [sx0, sy1]].map((q) => ap(I, q));
  return [Math.min(...p.map((q) => q[0])), Math.min(...p.map((q) => q[1])), Math.max(...p.map((q) => q[0])), Math.max(...p.map((q) => q[1]))];
}
function vpRect(vp) { return [vp.center[0] - vp.width / 2, vp.center[1] - vp.height / 2, vp.center[0] + vp.width / 2, vp.center[1] + vp.height / 2]; }

function drawGrid(V, w, h) {
  const k = scaleOf(V); let step = Math.pow(10, Math.ceil(Math.log10(24 / k)));
  if (step * k > 120) step /= 2;
  const r = worldRect(V, 0, 0, w, h);
  setM(V); g.lineWidth = 1 / k; g.strokeStyle = BG[S.bg].grid; g.beginPath();
  for (let x = Math.ceil(r[0] / step) * step; x <= r[2]; x += step) { g.moveTo(x, r[1]); g.lineTo(x, r[3]); }
  for (let y = Math.ceil(r[1] / step) * step; y <= r[3]; y += step) { g.moveTo(r[0], y); g.lineTo(r[2], y); }
  g.stroke();
}

function renderScene(w, h) {
  const C = BG[S.bg], V = viewM(view()), L = layout();
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.fillStyle = L ? C.page : C.bg; g.fillRect(0, 0, g.canvas.width, g.canvas.height);
  if (!S.doc) return;
  if (!L) { if (S.grid) drawGrid(V, w, h); drawList(S.model, V, null, 1, worldRect(V, 0, 0, w, h)); return; }
  setM(V); const k = scaleOf(V);
  if (L.sheet) {
    const [x0, y0, x1, y1] = L.sheet;
    g.fillStyle = "rgba(0,0,0,.35)"; g.fillRect(x0 + 3 / k, y0 - 3 / k, x1 - x0, y1 - y0);
    g.fillStyle = C.paper; g.fillRect(x0, y0, x1 - x0, y1 - y0);
  }
  for (const vp of L.viewports) {
    const [x0, y0, x1, y1] = vpRect(vp);
    setM(V); g.save(); g.beginPath(); g.rect(x0, y0, x1 - x0, y1 - y0); g.clip();
    const I = inv(vp.m), cs = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]].map((p) => ap(I, p));
    const clipW = [Math.min(...cs.map((p) => p[0])), Math.min(...cs.map((p) => p[1])), Math.max(...cs.map((p) => p[0])), Math.max(...cs.map((p) => p[1]))];
    drawList(S.model, mul(V, vp.m), new Set(vp.frozen), S.doc.psltscale ? 1 / Math.max(vp.scale, 1e-12) : 1, clipW);
    g.restore();
    setM(V); g.lineWidth = (vp === S.vp ? 2.5 : 1) / k; g.setLineDash([]);
    g.strokeStyle = vp === S.vp ? "#4fc3ff" : col(vp.color || "#ffffff");
    if (S.layerOn.has(vp.layer) || vp === S.vp) g.strokeRect(x0, y0, x1 - x0, y1 - y0);
  }
  drawList(L.entities, V, null, 1, worldRect(V, 0, 0, w, h));
}

// pré-visualização do arrasto da seleção (mover)
function dragMoveM() { const d = S.drag; if (!d || d.kind !== "move" || !d.moved) return null; const p = S.snap ? S.snap.p : [S.mouse.wx, S.mouse.wy]; return T(p[0] - d.w0[0], p[1] - d.w0[1]); }

function render() {
  raf = 0;
  const [w, h] = cssSize(), d = devicePixelRatio || 1;
  if (S.sceneDirty && !S.interacting) {
    g = sceneCtx; g._scale = 0; renderScene(w, h); g = screenCtx;
    S.sceneDirty = false; S.sceneView = { ...view(), space: S.space };
  }
  // cena (em cache) — durante pan/zoom de desenho grande, deslocada/escalada até redesenhar
  g = screenCtx; g.setTransform(1, 0, 0, 1, 0, 0);
  const sv = S.sceneView;
  if (sv && S.interacting && sv.space === S.space && !(S.vp && !S.vp.locked)) {
    const A = mul(viewM(view()), inv(viewM(sv)));
    g.fillStyle = layout() ? BG[S.bg].page : BG[S.bg].bg; g.fillRect(0, 0, cv.width, cv.height);
    g.setTransform(A[0], A[1], A[2], A[3], A[4] * d, A[5] * d); g.drawImage(sceneCv, 0, 0);
    g.setTransform(1, 0, 0, 1, 0, 0);
  } else g.drawImage(sceneCv, 0, 0);
  if (!S.doc) return;
  const M = curM(), k = scaleOf(M);
  const items = selItems(), few = items.length <= 5000;
  if (items.length && few) { setM(M); for (const e of items) drawItem(e, k, 1, "#4fc3ff"); g.setLineDash([]); }
  const pv = (S.cmd && S.cmd.previewM && S.cmd.previewM()) || dragMoveM();
  if (pv && few) { const MM = mul(M, pv), kk = scaleOf(MM); setM(MM); for (const e of items) drawItem(e, kk, 1, "#ffd54f"); g.setLineDash([]); }
  if (S.drag && S.drag.kind === "grip" && S.drag.ghost) { setM(M); drawItem(S.drag.ghost, k, 1, "#ffd54f"); g.setLineDash([]); }
  if (S.cmd && S.cmd.ghost) { const gh = S.cmd.ghost(); if (gh) { setM(M); for (const e of [].concat(gh)) drawItem(e, k, 1, "#ffd54f"); g.setLineDash([]); } }
  // tela (px CSS)
  g.setTransform(d, 0, 0, d, 0, 0);
  if (items.length === 1 && items[0].editable) for (const gr of grips(items[0])) { const [x, y] = toS(gr.p); g.fillStyle = "#2f6dff"; g.fillRect(x - 4, y - 4, 8, 8); }
  if (S.selVp && layout() && !S.vp && layout().viewports.includes(S.selVp)) {
    const r = vpRect(S.selVp), a = ap(viewM(view()), [r[0], r[1]]), c = ap(viewM(view()), [r[2], r[3]]);
    g.strokeStyle = "#ff9800"; g.lineWidth = 2.5; g.strokeRect(Math.min(a[0], c[0]), Math.min(a[1], c[1]), Math.abs(c[0] - a[0]), Math.abs(c[1] - a[1]));
    g.fillStyle = "#ff9800"; for (const [x, y] of [[a[0], a[1]], [c[0], a[1]], [a[0], c[1]], [c[0], c[1]]]) g.fillRect(x - 4, y - 4, 8, 8);
  }
  if (S.pickVp && S.pickVp.p1 && S.mouse.in) {
    const a = ap(viewM(view()), S.pickVp.p1);
    g.strokeStyle = "#4fc3ff"; g.lineWidth = 1.5; g.setLineDash([6, 4]);
    g.strokeRect(Math.min(a[0], S.mouse.sx), Math.min(a[1], S.mouse.sy), Math.abs(S.mouse.sx - a[0]), Math.abs(S.mouse.sy - a[1])); g.setLineDash([]);
  }
  const fh = S.find.hits[S.find.i];
  if (fh) {
    const Mh = fh.vp ? mul(viewM(view()), fh.vp.m) : viewM(view()), cs = textCorners(fh.e).map((p) => ap(Mh, p));
    g.strokeStyle = "#ff9800"; g.lineWidth = 2; g.beginPath(); cs.forEach((p, i) => (i ? g.lineTo(...p) : g.moveTo(...p))); g.closePath(); g.stroke();
  }
  const base = S.cmd && S.cmd.base && S.cmd.base();
  if (base) {
    const cp = currentPoint(), a = toS(base), b = toS(cp);
    g.strokeStyle = "#ffd54f"; g.lineWidth = 1; g.setLineDash([5, 4]); g.beginPath(); g.moveTo(...a); g.lineTo(...b); g.stroke(); g.setLineDash([]);
    label(b, S.cmd.name === "measure" ? measureText(base, cp, true) : `${fmt(dist(base, cp))} < ${fmt(((angDeg(base, cp) % 360) + 360) % 360)}°`);
  }
  if (S.measure) {
    const a = toS(S.measure.a), b = toS(S.measure.b);
    g.strokeStyle = "#ff9800"; g.lineWidth = 1.5; g.beginPath(); g.moveTo(...a); g.lineTo(...b); g.stroke();
    for (const p of [a, b]) { g.beginPath(); g.arc(p[0], p[1], 3, 0, 7); g.fillStyle = "#ff9800"; g.fill(); }
    label([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], measureText(S.measure.a, S.measure.b, true));
  }
  if (S.box) { // janela (esq→dir, azul) ou cruzamento (dir→esq, verde tracejado)
    const { x0, y0, x1, y1 } = S.box, cross = x1 < x0;
    g.fillStyle = cross ? "rgba(60,200,90,.12)" : "rgba(60,120,220,.15)"; g.strokeStyle = cross ? "#5cd67a" : "#5a9cff";
    g.lineWidth = 1; g.setLineDash(cross ? [5, 4] : []); g.fillRect(x0, y0, x1 - x0, y1 - y0); g.strokeRect(x0, y0, x1 - x0, y1 - y0); g.setLineDash([]);
  }
  if (S.snap) {
    const [x, y] = toS(S.snap.p); g.strokeStyle = "#7CFC00"; g.lineWidth = 2; g.beginPath();
    switch (S.snap.kind) {
      case "mid": g.moveTo(x, y - 7); g.lineTo(x + 7, y + 5); g.lineTo(x - 7, y + 5); g.closePath(); break;
      case "center": g.arc(x, y, 7, 0, 7); break;
      case "quad": g.moveTo(x, y - 7); g.lineTo(x + 7, y); g.lineTo(x, y + 7); g.lineTo(x - 7, y); g.closePath(); break;
      case "int": g.moveTo(x - 6, y - 6); g.lineTo(x + 6, y + 6); g.moveTo(x + 6, y - 6); g.lineTo(x - 6, y + 6); break;
      case "ins": g.rect(x - 6, y - 6, 12, 12); g.moveTo(x - 6, y - 6); g.lineTo(x + 6, y + 6); break;
      default: g.rect(x - 6, y - 6, 12, 12);
    }
    g.stroke();
  }
  if (S.mouse.in) {
    const { sx, sy } = S.mouse;
    g.strokeStyle = BG[S.bg].cross; g.lineWidth = 1; g.globalAlpha = 0.85; g.beginPath();
    g.moveTo(0, sy + 0.5); g.lineTo(w, sy + 0.5); g.moveTo(sx + 0.5, 0); g.lineTo(sx + 0.5, h); g.stroke(); g.globalAlpha = 1;
    if (!S.cmd || S.cmd.pick || S.cmd.selecting) g.strokeRect(sx - 4.5, sy - 4.5, 9, 9);
  }
}
function label(p, t) {
  g.font = "12px Segoe UI, sans-serif";
  const w = g.measureText(t).width + 10;
  g.fillStyle = "rgba(20,24,28,.88)"; g.fillRect(p[0] + 12, p[1] + 10, w, 20);
  g.fillStyle = "#ffcc80"; g.fillText(t, p[0] + 17, p[1] + 24);
}

// ------------------------------------------------------------ seleção
function distSeg(p, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1], L = dx * dx + dy * dy;
  let t = L ? ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L : 0;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy);
}
function inPoly(p, poly) {
  let c = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const a = poly[i], b = poly[j];
    if ((a[1] > p[1]) !== (b[1] > p[1]) && p[0] < (b[0] - a[0]) * (p[1] - a[1]) / (b[1] - a[1]) + a[0]) c = !c;
  }
  return c;
}
function hitItem(e, w, m) {
  const b = bbox(e);
  if (!b || w[0] < b[0] - m || w[0] > b[2] + m || w[1] < b[1] - m || w[1] > b[3] + m) return false;
  if (e.insert && e.type !== "DIM") return inPoly(w, textCorners(e));
  if (e.type === "POINT") return dist(w, e.p) <= m * 1.5;
  if (e.fill) { let inside = false; for (const pl of e.polys) if (inPoly(w, pl)) inside = !inside; if (inside) return true; }
  for (const pl of pts(e)) for (let i = 1; i < pl.length; i++) if (distSeg(w, pl[i - 1], pl[i]) <= m) return true;
  return false;
}
function hit(sx, sy) {
  if (!editableSpace()) return null;
  const w = toW(sx, sy), m = 6 / scaleOf(curM()), list = work();
  for (let i = list.length - 1; i >= 0; i--) { const e = list[i]; if (S.layerOn.has(e.layer) && hitItem(e, w, m)) return e; }
  return null;
}
function rebuildIndex() {
  S.groups = new Map(); S._gList = work();
  for (const e of S._gList) { const k = keyOf(e); if (!k) continue; let a = S.groups.get(k); if (!a) S.groups.set(k, (a = [])); a.push(e); }
  for (const k of [...S.sel]) if (!S.groups.has(k)) S.sel.delete(k);
}
/** grupos (objeto → itens) do espaço em edição: Model ou papel da folha aberta */
function G() { if (S._gList !== work()) rebuildIndex(); return S.groups; }
function selItems() { const out = []; for (const k of S.sel) { const a = G().get(k); if (a) out.push(...a); } return out; }
function setSel(keys, mode = "set") {
  if (mode === "set") S.sel = new Set(keys);
  else for (const k of keys) mode === "add" ? S.sel.add(k) : S.sel.delete(k);
  if (S.sel.size) S.selVp = null;
  showProps(); updateSelInfo(); setPrompt(); overlay();
}
function updateSelInfo() { $("selInfo").textContent = S.sel.size ? `${S.sel.size} selecionado(s)` : ""; }
function segRect(a, b, r) { // segmento cruza o retângulo?
  const inside = (p) => p[0] >= r[0] && p[0] <= r[2] && p[1] >= r[1] && p[1] <= r[3];
  if (inside(a) || inside(b)) return true;
  const c = [[r[0], r[1]], [r[2], r[1]], [r[2], r[3]], [r[0], r[3]]];
  for (let i = 0; i < 4; i++) if (segInt(a, b, c[i], c[(i + 1) % 4])) return true;
  return false;
}
function boxSelect(box) {
  if (!editableSpace()) return;
  const w0 = toW(box.x0, box.y0), w1 = toW(box.x1, box.y1), cross = box.x1 < box.x0;
  const r = [Math.min(w0[0], w1[0]), Math.min(w0[1], w1[1]), Math.max(w0[0], w1[0]), Math.max(w0[1], w1[1])];
  const res = new Map(); // janela: todos os itens do objeto dentro; cruzamento: qualquer item tocando
  for (const e of work()) {
    if (!S.layerOn.has(e.layer)) continue;
    const k = keyOf(e), b = bbox(e); if (!k || !b) continue;
    const inside = b[0] >= r[0] && b[2] <= r[2] && b[1] >= r[1] && b[3] <= r[3];
    let ok = inside;
    if (cross && !inside && !(b[2] < r[0] || b[0] > r[2] || b[3] < r[1] || b[1] > r[3]))
      ok = pts(e).some((pl) => (pl.length === 1 ? segRect(pl[0], pl[0], r) : pl.some((p, i) => i && segRect(pl[i - 1], p, r))));
    const prev = res.get(k);
    res.set(k, cross ? (prev || ok) : (prev === undefined ? ok : prev && ok));
  }
  setSel([...res].filter(([, v]) => v).map(([k]) => k), "add");
}
function grips(e) {
  switch (e.type) {
    case "LINE": return [{ key: "start", p: e.start }, { key: "end", p: e.end }];
    case "CIRCLE": return [{ key: "center", p: e.center }, { key: "rq", p: [e.center[0] + e.radius, e.center[1]] }];
    case "ARC": return [{ key: "center", p: e.center }];
    case "LWPOLYLINE": return e.points.map((p, i) => ({ key: "v" + i, p }));
    case "DIM": return [{ key: "p1", p: e.p1 }, { key: "p2", p: e.p2 }, { key: "base", p: e.base }];
    default: return e.insert ? [{ key: "insert", p: e.insert }] : [];
  }
}
function applyGrip(e, key, p) {
  if (key === "rq") e.radius = dist(e.center, p);
  else if (key[0] === "v" && e.type === "LWPOLYLINE") { const i = +key.slice(1); e.points = e.points.map((q) => q.slice()); e.points[i] = [p[0], p[1], e.points[i][2] || 0]; }
  else e[key] = [p[0], p[1]];
  touch(e);
}

// ------------------------------------------------------------ snap
function segInt(a, b, c, d, infinite) {
  const r = [b[0] - a[0], b[1] - a[1]], s = [d[0] - c[0], d[1] - c[1]], den = r[0] * s[1] - r[1] * s[0];
  if (Math.abs(den) < 1e-12) return null;
  const t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den, u = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den;
  if (!infinite && (t < -1e-9 || t > 1 + 1e-9 || u < -1e-9 || u > 1 + 1e-9)) return null;
  return { p: [a[0] + t * r[0], a[1] + t * r[1]], t, u };
}
function snapCandidates(e) {
  const out = [], mid = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  switch (e.type) {
    case "LINE": out.push([e.start, "end"], [e.end, "end"], [mid(e.start, e.end), "mid"]); break;
    case "CIRCLE": out.push([e.center, "center"]); for (let i = 0; i < 4; i++) out.push([[e.center[0] + e.radius * Math.cos(i * Math.PI / 2), e.center[1] + e.radius * Math.sin(i * Math.PI / 2)], "quad"]); break;
    case "ARC": { const P = pts(e)[0]; out.push([e.center, "center"], [P[0], "end"], [P[P.length - 1], "end"], [P[Math.floor(P.length / 2)], "mid"]); break; }
    case "LWPOLYLINE": e.points.forEach((p) => out.push([p, "end"])); for (const [a, b, bl] of plSegs(e)) if (Math.abs(bl) < 1e-9) out.push([mid(a, b), "mid"]); break;
    case "POLY":
      if (e.ends) e.ends.forEach((q) => out.push([q, "end"]));
      if (e.centers) e.centers.forEach((q) => out.push([q, "center"]));
      if (!e.ends && !e.centers && !e.fill && e.polys.length < 60) for (const pl of e.polys) out.push([pl[0], "end"], [pl[pl.length - 1], "end"]);
      break;
    case "POINT": out.push([e.p, e.hidden ? "ins" : "end"]); break;
    case "DIM": out.push([e.p1, "end"], [e.p2, "end"]); break;
    default: if (e.insert) out.push([e.insert, "ins"]);
  }
  return out;
}
function findSnap(sx, sy) {
  if (!S.osnap || !S.doc) return null;
  const M = curM(), m = 10 / scaleOf(M), w = ap(inv(M), [sx, sy]);
  let best = null, bd = 10;
  const segs = [], exclude = S.drag && S.drag.kind === "grip" ? S.drag.ent : null;
  for (const e of work()) {
    if (!S.layerOn.has(e.layer) || e === exclude) continue;
    const b = bbox(e);
    if (!b || w[0] < b[0] - m || w[0] > b[2] + m || w[1] < b[1] - m || w[1] > b[3] + m) continue;
    for (const [q, kind] of snapCandidates(e)) {
      const [x, y] = ap(M, q), d = Math.hypot(x - sx, y - sy) + (kind === "mid" ? 0.5 : 0);
      if (d < bd) { bd = d; best = { p: [q[0], q[1]], kind }; }
    }
    if (segs.length < 300 && !e.insert && e.type !== "POINT")
      for (const pl of pts(e)) for (let i = 1; i < pl.length && segs.length < 300; i++) if (distSeg(w, pl[i - 1], pl[i]) <= m) segs.push([pl[i - 1], pl[i]]);
  }
  for (let i = 0; i < segs.length; i++) for (let j = i + 1; j < segs.length; j++) { // interseção
    const r = segInt(segs[i][0], segs[i][1], segs[j][0], segs[j][1]); if (!r) continue;
    const [x, y] = ap(M, r.p), d = Math.hypot(x - sx, y - sy) + 0.2;
    if (d < bd) { bd = d; best = { p: r.p, kind: "int" }; }
  }
  return best;
}
function currentPoint(shift) {
  let p = S.snap ? S.snap.p : [S.mouse.wx, S.mouse.wy];
  const base = S.cmd && S.cmd.base && S.cmd.base();
  if (S.ortho !== (shift ?? S.mouse.shift) && base && !S.snap) {
    const dx = p[0] - base[0], dy = p[1] - base[1];
    p = Math.abs(dx) > Math.abs(dy) ? [p[0], base[1]] : [base[0], p[1]];
  }
  return p;
}

// ------------------------------------------------------------ alterações, desfazer, refazer
const clone = (o) => JSON.parse(JSON.stringify(o, (k, v) => (k[0] === "_" ? undefined : v)));
const EDIT_KEYS = ["layer", "start", "end", "text", "height", "rotation", "insert", "center", "radius", "start_angle", "end_angle", "points", "closed"];
const snapshot = (e) => JSON.stringify(EDIT_KEYS.reduce((o, k) => (k in e ? (o[k] = e[k], o) : o), {}));

function change() {
  const ch = { mods: new Map(), added: [], removed: [], ops: [], layers: [], sheets: [], fields: [], logos: [], drops: [], vps: [], vpdrops: [] };
  ch.mod = (e) => { if (!ch.mods.has(e) && !ch.added.includes(e)) ch.mods.set(e, clone(e)); return e; };
  ch.list = work(); // Model ou papel da folha aberta: uma alteração é sempre de um espaço só
  ch.add = (e) => { ch.list.push(e); ch.added.push(e); return e; };
  ch.remove = (e) => { const i = ch.list.indexOf(e); if (i >= 0) { ch.list.splice(i, 1); ch.removed.push([e, i]); } };
  ch.op = (o) => { if (ch.list !== S.model) o.layout = S.space; S.ops.push(o); ch.ops.push(o); };
  ch.layer = (l) => { S.newLayers.push(l); S.doc.layers.push(l.info); S.layerOn.add(l.name); ch.layers.push(l); };
  ch.sheet = (op, L) => { S.sheets.push(op); S.layouts.push(L); ch.sheets.push([op, L]); };
  ch.field = (L, f, v) => { ch.fields.push([L, f, f.value, v]); setField(L, f, v); };
  ch.logo = (lg) => { ch.logos.push([S.logo, lg]); S.logo = lg; };
  ch.dropVp = (L, vp) => {
    const r = { L, vp, i: L.viewports.indexOf(vp), ni: S.newVps.findIndex((x) => x[1] === vp) };
    L.viewports.splice(r.i, 1);
    if (r.ni >= 0) S.newVps.splice(r.ni, 1); else S.vpDels.push(r);
    if (S.vp === vp) S.vp = null; if (S.selVp === vp) S.selVp = null;
    ch.vpdrops.push(r);
  };
  ch.vp = (L, vp) => { L.viewports.push(vp); S.newVps.push([L, vp]); ch.vps.push([L, vp]); };
  ch.dropLayout = (L, i, fresh) => { const r = [L, i, fresh]; ch.drops.push(r); dropLayout(r); };
  return ch;
}
function commit(ch, label) {
  if (!ch.mods.size && !ch.added.length && !ch.removed.length && !ch.ops.length && !ch.layers.length && !ch.sheets.length && !ch.fields.length && !ch.logos.length && !ch.drops.length && !ch.vps.length && !ch.vpdrops.length) return;
  ch.after = new Map([...ch.mods.keys()].map((e) => [e, clone(e)]));
  ch.label = label; S.undo.push(ch); if (S.undo.length > 300) S.undo.shift(); S.redo = [];
  afterChange();
}
function restore(e, state) { for (const k of Object.keys(e)) if (k[0] !== "_" && !(k in state)) delete e[k]; Object.assign(e, clone(state)); touch(e); }
function undo() {
  const ch = S.undo.pop(); if (!ch) { log("Nada para desfazer."); return; }
  for (const [e, before] of ch.mods) restore(e, before);
  for (const e of ch.added) { const i = ch.list.indexOf(e); if (i >= 0) ch.list.splice(i, 1); }
  for (const [e, i] of [...ch.removed].reverse()) ch.list.splice(i, 0, e);
  for (const o of ch.ops) S.ops.splice(S.ops.lastIndexOf(o), 1);
  for (const l of ch.layers) { S.newLayers.splice(S.newLayers.indexOf(l), 1); S.doc.layers.splice(S.doc.layers.indexOf(l.info), 1); }
  for (const r of [...ch.drops].reverse()) restoreLayout(r);
  for (const r of [...ch.vpdrops].reverse()) {
    r.L.viewports.splice(r.i, 0, r.vp);
    if (r.ni >= 0) S.newVps.splice(r.ni, 0, [r.L, r.vp]); else S.vpDels.splice(S.vpDels.indexOf(r), 1);
  }
  for (const [L, vp] of [...ch.vps].reverse()) {
    L.viewports.splice(L.viewports.indexOf(vp), 1); S.newVps.splice(S.newVps.findIndex((x) => x[1] === vp), 1);
    if (S.vp === vp) S.vp = null;
  }
  for (const [L, f, old] of [...ch.fields].reverse()) setField(L, f, old);
  for (const [old] of [...ch.logos].reverse()) S.logo = old;
  for (const [op, L] of [...ch.sheets].reverse()) {
    S.sheets.splice(S.sheets.indexOf(op), 1); S.layouts.splice(S.layouts.indexOf(L), 1);
    if (S.space === L.name) { S.space = op.from; S.vp = null; S.sel.clear(); }
  }
  S.redo.push(ch); log(`Desfeito: ${ch.label || "edição"}`); afterChange();
}
function redo() {
  const ch = S.redo.pop(); if (!ch) { log("Nada para refazer."); return; }
  for (const [e, after] of ch.after) restore(e, after);
  for (const e of ch.added) ch.list.push(e);
  for (const [e] of ch.removed) { const i = ch.list.indexOf(e); if (i >= 0) ch.list.splice(i, 1); }
  for (const o of ch.ops) S.ops.push(o);
  for (const [L, vp] of ch.vps) { L.viewports.push(vp); S.newVps.push([L, vp]); }
  for (const r of ch.vpdrops) { r.L.viewports.splice(r.i, 1); if (r.ni >= 0) S.newVps.splice(r.ni, 1); else S.vpDels.push(r); }
  for (const l of ch.layers) { S.newLayers.push(l); S.doc.layers.push(l.info); }
  for (const [op, L] of ch.sheets) { S.sheets.push(op); S.layouts.push(L); }
  for (const [L, f, , v] of ch.fields) setField(L, f, v);
  for (const r of ch.drops) dropLayout(r);
  for (const [, lg] of ch.logos) S.logo = lg;
  S.undo.push(ch); log(`Refeito: ${ch.label || "edição"}`); afterChange();
}
function afterChange() { rebuildIndex(); renderSpaces(); updateBadge(); renderStamp(); updateDirty(); refreshLayers(); showProps(); updateSelInfo(); draw(); }

const isEd = (items) => items.length === 1 && items[0].editable;
/** aplica uma matriz aos objetos: editáveis no próprio objeto; demais viram operação para o servidor */
function xformKeys(ch, keys, M, copy) {
  const newKeys = [];
  for (const k of keys) {
    const items = G().get(k); if (!items) continue;
    const ed = isEd(items);
    if (copy) {
      const nk = `new-${S.newId++}`; newKeys.push(nk);
      for (const e of items) {
        const c = clone(e);
        if (ed) c.handle = nk; else { if (c.handle === k) c.handle = nk; if (c.grp) c.grp = nk; }
        xformItem(c, M); ch.add(c);
      }
      if (!ed) ch.op({ op: "copy", h: k, m: M, id: nk });
    } else {
      for (const e of items) { ch.mod(e); xformItem(e, M); }
      if (!ed) ch.op({ op: "xform", h: k, m: M });
    }
  }
  return newKeys;
}
function eraseKeys(ch, keys) {
  for (const k of keys) {
    const items = G().get(k); if (!items) continue;
    const ed = isEd(items);
    items.forEach((e) => ch.remove(e));
    if (!ed) ch.op({ op: "del", h: k });
  }
}
function setLayerKeys(keys, name) {
  const ch = change(), color = layerColor(name);
  for (const k of keys) {
    const items = G().get(k); if (!items) continue;
    for (const e of items) { const old = layerColor(e.layer); ch.mod(e); if (e.color === old) e.color = color; e.layer = name; touch(e); }
    if (!isEd(items)) ch.op({ op: "layer", h: k, layer: name });
  }
  commit(ch, "trocar layer");
}

function diff() {
  const cur = new Map(), ch = { update: [], delete: [], add: [], ops: S.ops.slice(), layers: S.newLayers.map((l) => ({ name: l.name, color: l.aci })), sheets: S.sheets.map((o) => ({ ...o })), views: vpViews(), viewports: newVpList(), vpdeletes: S.vpDels.filter((r) => S.layouts.includes(r.L)).map((r) => ({ layout: r.L.name, h: r.vp.handle })), attribs: fieldEdits(), deletes: S.dels.slice() };
  if (S.logo) ch.logo = { w: S.logo.w, h: S.logo.h, rects: S.logo.rects };
  for (const e of S.model) {
    if (!e.editable) continue;
    if (String(e.handle).startsWith("new-")) { const o = clone(e); if (o.type === "DIM") o.type = "DIMENSION"; ch.add.push(o); continue; }
    cur.set(e.handle, e);
    if (S.baseline.get(e.handle) !== snapshot(e)) ch.update.push(clone(e));
  }
  for (const h of S.baseline.keys()) if (!cur.has(h)) ch.delete.push(h);
  const live = new Set(S.layouts.map((L) => L.name));
  ch.ops = ch.ops.filter((o) => !o.layout || live.has(o.layout));
  for (const L of S.layouts) { const d = paperEdits(L); ch.update.push(...d.update); ch.delete.push(...d.delete); ch.add.push(...d.add); }
  return ch;
}
/** edições no papel da folha L (títulos, notas, linhas): mesmas regras do Model, marcadas com o layout */
function paperEdits(L) {
  const out = { update: [], delete: [], add: [] }, base = L._base || new Map(), cur = new Set();
  for (const e of L.entities) {
    if (!e.editable) continue;
    if (String(e.handle).startsWith("new-")) { const o = clone(e); if (o.type === "DIMENSION" || o.type === "DIM") o.type = "DIMENSION"; o.layout = L.name; out.add.push(o); continue; }
    cur.add(e.handle);
    if (base.get(e.handle) !== snapshot(e)) out.update.push({ ...clone(e), layout: L.name });
  }
  for (const h of base.keys()) if (!cur.has(h)) out.delete.push({ layout: L.name, h });
  return out;
}
/** a folha tem edição de papel ainda não gravada? (duplicar copia o arquivo, não a tela) */
function paperDirty(L) { const d = paperEdits(L); return d.update.length + d.delete.length + d.add.length > 0 || S.ops.some((o) => o.layout === L.name); }
/** viewports reenquadrados (destravado + zoom/pan): centro no model e altura da vista, para gravar */
const vpSavable = (vp) => vp.top_view !== false && !vp.twist;
function vpViews() {
  const out = [];
  for (const L of S.layouts) for (const vp of L.viewports) {
    if (vp.isNew || !vpSavable(vp) || JSON.stringify(vp.m) === S.vpBase.get(vp)) continue;
    out.push({ layout: L.name, h: vp.handle, center: ap(inv(vp.m), vp.center), height: vp.height / scaleOf(vp.m) });
  }
  return out;
}
/** viewports desenhados na folha nesta sessão (vão para o arquivo ao salvar) */
function newVpList() {
  return S.newVps.filter(([L]) => S.layouts.includes(L)).map(([L, vp]) => ({
    layout: L.name, center: vp.center.slice(), width: vp.width, height: vp.height,
    view_center: ap(inv(vp.m), vp.center), view_height: vp.height / scaleOf(vp.m), layer: vp.layer }));
}
function dirtyCount() { const d = diff(); return d.viewports.length + d.vpdeletes.length + d.update.length + d.delete.length + d.add.length + d.ops.length + d.layers.length + d.sheets.length + d.views.length + d.attribs.length + d.deletes.length + (d.logo ? 1 : 0); }
/** Nº da folha (campo N) e total (FL "/NN") do carimbo acompanham as folhas quando uma é criada ou excluída.
 * Só mexe em campo que está no formato padrão (número / "/número"); valor escrito à mão fica. */
function renumberSheets() {
  const sig = S.layouts.map((l) => l.name).join("|");
  if (sig === S.layoutSig) return;
  S.layoutSig = sig;
  const tot = String(S.layouts.length).padStart(2, "0");
  S.layouts.forEach((L, i) => {
    for (const f of L.fields || []) {
      if (f.kind !== "carimbo") continue;
      if (f.tag === "N" && /^\d{0,3}$/.test(f.value)) { const v = String(i + 1).padStart(2, "0"); if (f.value !== v) setField(L, f, v); }
      if (f.tag === "FL" && /^\/?\s*\d{0,3}$/.test(f.value)) { const v = "/" + tot; if (f.value !== v) setField(L, f, v); }
    }
  });
  renderStamp();
}
function updateDirty() {
  if (!S.doc) return;
  renumberSheets();
  const d = diff(), parts = [[d.update, "editada(s)"], [d.add, "nova(s)"], [d.delete, "apagada(s)"], [d.ops, "operação(ões) em blocos/outros"],
    [d.layers, "layer(s) novo(s)"], [d.sheets, "layout(s) novo(s)"], [d.viewports, "viewport(s) novo(s)"], [d.vpdeletes, "viewport(s) apagado(s)"], [d.views, "viewport(s) reenquadrado(s)"],
    [d.attribs, "campo(s) do carimbo"], [d.deletes, "layout(s) excluído(s)"], [d.logo ? [1] : [], "logo do cliente"]].filter(([a]) => a.length);
  $("dirty").textContent = parts.length ? "Não salvo: " + parts.map(([a, t]) => `${a.length} ${t}`).join(" · ") : "";
}

// ------------------------------------------------------------ painel lateral
function setTab(t) {
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === t));
  for (const p of ["props", "layers", "stamp", "info"]) $("tab-" + p).hidden = p !== t;
  if (t === "stamp") renderStamp();
}
document.querySelectorAll(".tab").forEach((b) => (b.onclick = () => setTab(b.dataset.tab)));
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };

function field(label, value, onchange, type = "number") {
  const inp = el(type === "textarea" ? "textarea" : "input");
  if (type !== "textarea") { inp.type = type; if (type === "number") inp.step = "any"; }
  inp.value = value;
  inp.onchange = () => {
    if (type === "number") { const v = parseFloat(inp.value); if (!Number.isFinite(v)) { inp.value = value; log("Valor inválido: ignorado."); return; } onchange(v); }
    else onchange(inp.value);
  };
  return el("div", {}, el("label", { textContent: label }), inp);
}
function editOne(e, fn, label) { const ch = change(); ch.mod(e); fn(e); touch(e); commit(ch, label || "editar"); }

function showProps() {
  const box = $("propBody"); box.innerHTML = "";
  const items = selItems();
  if (S.selVp && layout() && !S.vp) {
    const v = S.selVp;
    box.append(el("b", { textContent: "Viewport" }),
      el("p", { className: "muted", textContent: `${Math.round(v.width)} × ${Math.round(v.height)} mm · 1:${fmtScale(v.scale)} · ${v.locked ? "travado" : "destravado"}${v.isNew ? " · novo (não salvo)" : ""}` }),
      el("p", { className: "muted", textContent: "Duplo clique ajusta o recorte. Apagar tira só a janela da folha; o model não muda." }),
      el("button", { textContent: "✕ Apagar viewport (Delete)", onclick: deleteVp }));
    return;
  }
  if (!items.length) {
    if (S.measure) box.append(el("b", { textContent: "Medida" }), el("pre", { textContent: measureText(S.measure.a, S.measure.b).replace(/ {2}/g, "\n") }),
      el("button", { textContent: "Copiar (Ctrl+C)", onclick: copyMeasure }));
    else box.append(el("p", { className: "muted", textContent: "Nada selecionado." }));
    return;
  }
  const row = (...els) => box.append(el("div", { className: "row" }, ...els));
  const layerSel = el("select"), layers = new Set(items.map((e) => e.layer));
  if (layers.size > 1) layerSel.add(new Option("*vários*", "", true, true));
  for (const ly of S.doc.layers) layerSel.add(new Option(ly.name, ly.name, false, layers.size === 1 && layers.has(ly.name)));
  layerSel.onchange = () => layerSel.value && setLayerKeys([...S.sel], layerSel.value);
  const single = S.sel.size === 1 && isEd(items) ? items[0] : null;
  if (!single) {
    const types = {};
    for (const k of S.sel) { const a = G().get(k) || []; const t = a.length === 1 ? (a[0].src || a[0].type) : (a.some((x) => x.block) ? "Bloco" : "Grupo (cota/tabela…)"); types[t] = (types[t] || 0) + 1; }
    box.append(el("p", {}, el("b", { textContent: `${S.sel.size} objeto(s)` })),
      el("p", { className: "muted", textContent: Object.entries(types).map(([t, n]) => `${t}: ${n}`).join(" · ") }));
    if (S.sel.size === 1) {
      const blk = items.find((x) => x.block);
      box.append(el("p", { className: "muted", textContent: `${blk ? "Bloco " + blk.block : (items[0].src || items[0].type)} · handle ${[...S.sel][0]}` }));
      const attrs = items.filter((x) => x.type === "TEXT" && x.grp);
      if (blk && attrs.length) box.append(el("p", { className: "muted small", textContent: "Textos/atributos: " + attrs.map((x) => x.text).join(" | ") }));
    }
    box.append(el("label", { textContent: "Layer" }), layerSel,
      el("p", { className: "muted small", textContent: "Mover, copiar, girar, escalar, espelhar, apagar e trocar layer valem para qualquer objeto." }));
    return;
  }
  const e = single;
  setTab("props");
  box.append(el("p", {}, el("b", { textContent: e.type === "DIM" ? "COTA (nova)" : e.type }), " ", el("span", { className: "muted", textContent: `handle ${e.handle}` })));
  box.append(el("label", { textContent: "Layer" }), layerSel);
  const set = (fn) => (v) => editOne(e, (x) => fn(x, v));
  switch (e.type) {
    case "LINE": {
      row(field("X inicial", fmt(e.start[0]), set((x, v) => (x.start = [v, x.start[1]]))), field("Y inicial", fmt(e.start[1]), set((x, v) => (x.start = [x.start[0], v]))));
      row(field("X final", fmt(e.end[0]), set((x, v) => (x.end = [v, x.end[1]]))), field("Y final", fmt(e.end[1]), set((x, v) => (x.end = [x.end[0], v]))));
      const len = dist(e.start, e.end), ang = angDeg(e.start, e.end);
      row(field("Comprimento", fmt(len), set((x, v) => { x.end = [x.start[0] + v * Math.cos(ang * D2R), x.start[1] + v * Math.sin(ang * D2R)]; })),
        field("Ângulo (°)", fmt(ang), set((x, v) => { x.end = [x.start[0] + len * Math.cos(v * D2R), x.start[1] + len * Math.sin(v * D2R)]; })));
      break;
    }
    case "CIRCLE":
      row(field("Centro X", fmt(e.center[0]), set((x, v) => (x.center = [v, x.center[1]]))), field("Centro Y", fmt(e.center[1]), set((x, v) => (x.center = [x.center[0], v]))));
      row(field("Raio", fmt(e.radius), set((x, v) => { if (v > 0) x.radius = v; })), field("Diâmetro", fmt(2 * e.radius), set((x, v) => { if (v > 0) x.radius = v / 2; })));
      box.append(el("p", { className: "muted", textContent: `Área ${fmt(Math.PI * e.radius ** 2)} · perímetro ${fmt(2 * Math.PI * e.radius)}` }));
      break;
    case "ARC":
      row(field("Centro X", fmt(e.center[0]), set((x, v) => (x.center = [v, x.center[1]]))), field("Centro Y", fmt(e.center[1]), set((x, v) => (x.center = [x.center[0], v]))));
      row(field("Raio", fmt(e.radius), set((x, v) => { if (v > 0) x.radius = v; })), el("div"));
      row(field("Ângulo inicial", fmt(e.start_angle), set((x, v) => (x.start_angle = v))), field("Ângulo final", fmt(e.end_angle), set((x, v) => (x.end_angle = v))));
      box.append(el("p", { className: "muted", textContent: `Comprimento ${fmt(e.radius * ((((e.end_angle - e.start_angle) % 360) + 360) % 360 || 360) * D2R)}` }));
      break;
    case "LWPOLYLINE": {
      const cb = el("input", { type: "checkbox", checked: !!e.closed });
      cb.onchange = () => editOne(e, (x) => (x.closed = cb.checked));
      box.append(el("label", {}, cb, " Fechada"));
      let len = 0; for (const pl of pts(e)) for (let i = 1; i < pl.length; i++) len += dist(pl[i - 1], pl[i]);
      let area = 0; if (e.closed) { const P = pts(e)[0]; for (let i = 0; i < P.length; i++) { const a = P[i], b = P[(i + 1) % P.length]; area += a[0] * b[1] - b[0] * a[1]; } }
      box.append(el("p", { className: "muted", textContent: `${e.points.length} vértices · comprimento ${fmt(len)}${e.closed ? ` · área ${fmt(Math.abs(area) / 2)}` : ""}` }));
      e.points.slice(0, 60).forEach((p, i) => {
        const mk = (j, lab) => {
          const inp = el("input", { type: "number", step: "any", value: fmt(p[j] || 0), title: lab });
          inp.onchange = () => { const v = parseFloat(inp.value); if (!Number.isFinite(v)) { inp.value = fmt(p[j] || 0); return; } editOne(e, (x) => { x.points = x.points.map((q) => q.slice()); x.points[i][j] = v; }); };
          return inp;
        };
        box.append(el("div", { className: "vtx" }, el("span", { className: "muted", textContent: i }), mk(0, "X"), mk(1, "Y"), mk(2, "bulge")));
      });
      break;
    }
    case "DIM": box.append(el("p", { className: "muted", textContent: `Medida ${dimGeom(e).text.text} · ajuste pelos grips; o CAD recalcula ao salvar.` })); break;
    default:
      box.append(field("Texto", e.text, set((x, v) => (x.text = v)), e.type === "MTEXT" ? "textarea" : "text"));
      row(field("Altura", fmt(e.height), set((x, v) => { if (v > 0) x.height = S.textH = v; })), field("Rotação (°)", fmt(e.rotation || 0), set((x, v) => (x.rotation = v))));
      row(field("X", fmt(e.insert[0]), set((x, v) => (x.insert = [v, x.insert[1]]))), field("Y", fmt(e.insert[1]), set((x, v) => (x.insert = [x.insert[0], v]))));
  }
}
function layerColor(name) { const l = S.doc.layers.find((x) => x.name === name); return l ? l.color : "#ffffff"; }

function refreshLayers() {
  if (!S.doc) return;
  const cnt = {};
  for (const e of S.model) if (!e.grp || e.handle) cnt[e.layer] = (cnt[e.layer] || 0) + 1;
  for (const L of S.layouts) for (const e of L.entities) if (!e.grp) cnt[e.layer] = (cnt[e.layer] || 0) + 1;
  const box = $("layerList"); box.innerHTML = ""; box.classList.remove("muted");
  const cur = $("layer"), curV = cur.value || S.doc.current_layer;
  cur.innerHTML = "";
  for (const l of S.doc.layers) cur.add(new Option(l.name, l.name, false, l.name === curV));
  for (const l of S.doc.layers) {
    const on = S.layerOn.has(l.name);
    const cb = el("input", { type: "checkbox", checked: on });
    const row = el("div", { className: "lay" + (on ? "" : " off"), title: "Clique: tornar layer atual" }, cb,
      el("span", { className: "sw", style: `background:${l.color}` }), el("span", { className: "nm" + (l.name === cur.value ? " cur" : ""), textContent: l.name }),
      el("span", { className: "n", textContent: cnt[l.name] || 0 }));
    cb.onclick = (ev) => ev.stopPropagation();
    cb.onchange = () => { cb.checked ? S.layerOn.add(l.name) : S.layerOn.delete(l.name); row.classList.toggle("off", !cb.checked); draw(); };
    row.onclick = () => { cur.value = l.name; refreshLayers(); log(`Layer atual: ${l.name}`); };
    box.append(row);
  }
}
$("layer").onchange = () => refreshLayers();
$("layAll").onclick = () => { if (!S.doc) return; S.doc.layers.forEach((l) => S.layerOn.add(l.name)); refreshLayers(); draw(); };
$("layNone").onclick = () => { if (!S.doc) return; S.layerOn.clear(); refreshLayers(); draw(); };
$("layNew").onclick = () => newLayer();
function newLayer(name, aci) {
  if (!S.doc) return;
  name = String(name ?? prompt("Nome do novo layer:") ?? "").trim(); if (!name) return;
  if (/[<>/\\":;?*|=`]/.test(name)) { alert("Nome com caractere inválido (< > / \\ \" : ; ? * | = `)."); return; }
  if (S.doc.layers.some((l) => l.name.toLowerCase() === name.toLowerCase())) { alert("Já existe um layer com esse nome."); return; }
  aci = aci ?? parseInt(prompt("Cor ACI (1 vermelho · 2 amarelo · 3 verde · 4 ciano · 5 azul · 6 magenta · 7 branco · 8–255):", "7"), 10);
  if (!(aci >= 1 && aci <= 255)) aci = 7;
  const info = { name, color: S.doc.aci[aci], visible: true, linetype: "Continuous", lw: -3 };
  const ch = change(); ch.layer({ name, aci, info }); commit(ch, `novo layer ${name}`);
  $("layer").value = name; refreshLayers(); log(`Layer criado e atual: ${name}`);
}

function renderInfo() {
  const d = S.doc, box = $("fileInfo"); box.innerHTML = ""; box.classList.remove("muted");
  const n = (t) => S.model.filter((e) => e.type === t && e.editable).length;
  const units = { 0: "sem unidade", 1: "polegada", 2: "pé", 4: "mm", 5: "cm", 6: "m" }[d.units] ?? d.units;
  const b = boundsOf(S.model);
  const lines = [`Versão: ${d.acad_release} (${d.version})`, `Unidades: ${units}`,
    b ? `Tamanho: ${fmt(b[2] - b[0])} × ${fmt(b[3] - b[1])}` : "", `Layers: ${d.layers.length} · Blocos: ${d.blocks} · Layouts: ${d.layouts.length}`,
    `Editáveis: ${n("LINE")} linhas · ${n("CIRCLE")} círculos · ${n("ARC")} arcos · ${n("LWPOLYLINE")} polilinhas · ${n("TEXT") + n("MTEXT")} textos`];
  box.append(el("b", { textContent: d.filename }), ...lines.filter(Boolean).map((t) => el("div", { textContent: t })));
  const fails = Object.entries(d.failed || {});
  if (fails.length) box.append(el("p", { className: "nd", textContent: "Não exibidos por erro de leitura (preservados no arquivo): " + fails.map(([t, c]) => `${t} ${c}`).join(", ") }));
  const tb = el("table", { className: "types" }, el("tr", {}, el("th", { textContent: "Tipo" }), el("th", { textContent: "Model" }), el("th", { textContent: "Blocos" })));
  for (const t of d.types) tb.append(el("tr", { className: t.drawn ? "" : "nd" }, el("td", { textContent: t.type + (t.drawn ? "" : " (não desenhado)") }), el("td", { textContent: t.model }), el("td", { textContent: t.blocks })));
  box.append(tb);
}

// ------------------------------------------------------------ espaços e viewport
function renderSpaces() {
  const box = $("spaces"); box.innerHTML = "";
  if (!S.doc) return;
  const fresh = new Set(S.sheets.map((o) => o.name));
  for (const name of ["Model", ...S.layouts.map((l) => l.name)])
    box.append(el("button", {
      textContent: fresh.has(name) ? name + " *" : name, onclick: () => setSpace(name),
      className: (name === S.space ? "active" : "") + (fresh.has(name) ? " fresh" : ""),
      title: fresh.has(name) ? "Layout novo: vai para o arquivo ao salvar (Ctrl+Z desfaz)" : name === "Model" ? "" : "Botão direito: duplicar este layout",
      oncontextmenu: (ev) => { ev.preventDefault(); if (name !== "Model") tabMenu(ev, name); },
    }));
  const src = layout();
  box.append(el("button", {
    className: "dup", textContent: "⧉ Duplicar layout", disabled: !src, onclick: duplicateLayout,
    title: src ? `Cria uma cópia de "${src.name}" com folha, carimbo, viewports e plotagem (comando DL)` : "Abra a aba de um layout para duplicá-lo",
  }));
}

// ------------------------------------------------------------ carimbo (atributos do papel) e logo do cliente
// Campos = atributos visíveis dos blocos da folha (carimbo, revisões, rótulos). "Todas as folhas" grava o mesmo valor
// no mesmo campo (bloco + linha + tag) das outras folhas. Tudo fica pendente até salvar e entra no Ctrl+Z.
const FIELD_LABEL = {
  NOME_PROJETO: "Projeto", ENDERECO: "Endereço", NIVEL_PROJ: "Nível do projeto", TITULO: "Título", SUBTITULO: "Subtítulo",
  CODCLIENTE: "Nº cliente", ESC: "Escala", "XX/XX/XXXX": "Data", FL: "Total de folhas (/NN)", N: "Folha nº", ELAB: "Elaborado",
  VER: "Verificado", APR: "Aprovado", RESPTEC: "Responsável técnico", CREA: "CREA", N_ARAXA: "Nº Araxá",
  REV: "Rev.", DATA: "Data", DESCR: "Natureza da revisão", SUBTIT: "Título da vista", SUBTITB: "Título da vista",
  SUBTIT2: "Subtítulo da vista", ESCB: "Escala da vista", N_DESENHO: "Nº do desenho",
};
const normTag = (t) => t.normalize("NFKD").replace(/[^\w/]/g, "").toUpperCase();
function fieldLabel(tag) {
  const n = normTag(tag);
  if (FIELD_LABEL[n]) return FIELD_LABEL[n];
  let m;
  if ((m = n.match(/^(NIVEL_PROJ|NOME_PROJ|TITULO_DOC|SUBTITULO_DOC)_CAPA/))) return "Capa: " + { NIVEL_PROJ: "nível", NOME_PROJ: "projeto", TITULO_DOC: "título", SUBTITULO_DOC: "subtítulo" }[m[1]];
  if (n.startsWith("REFER")) return "Referências";
  if (n.startsWith("NOTAS")) return "Notas";
  return tag;
}
const fieldKey = (f) => `${f.kind}|${f.row}|${f.tag}`;
const fieldText = (f, v) => (f.multi ? v : v.replace(/\n/g, " "));
function setField(L, f, v) {
  f.value = v;
  for (const e of L.entities) if (e.grp === f.h && e.tag === f.tag) { e.text = fieldText(f, v); touch(e); }
}
function fieldEdits() {
  const out = [];
  for (const L of S.layouts) for (const f of L.fields || []) if (f.value !== f.v0) out.push({ layout: L.name, h: f.h, tag: f.tag, value: fieldText(f, f.value) });
  return out;
}
function sameFields(f) { const k = fieldKey(f), out = []; for (const L of S.layouts) for (const g of L.fields || []) if (fieldKey(g) === k) out.push([L, g]); return out; }
function editField(L, f, v, all) {
  if (v === f.value && !all) return;
  const ch = change();
  for (const [M, g] of all ? sameFields(f) : [[L, f]]) if (g.value !== v) ch.field(M, g, v);
  commit(ch, `carimbo: ${fieldLabel(f.tag)}`);
  draw();
}
function renderStamp() {
  const box = $("stampBody"); if (!box) return;
  if ($("tab-stamp").hidden) return;
  box.innerHTML = ""; box.className = "";
  if (!S.doc) { box.className = "muted"; box.textContent = "Nenhum arquivo aberto."; return; }
  const L = layout();
  if (!L) { box.className = "muted"; box.textContent = "Abra a aba de uma folha (layout) para ver e editar o carimbo."; return; }
  const hasLogo = S.layouts.some((M) => M.logo);
  const logoBtn = el("button", { textContent: S.logo ? "Trocar logo do cliente…" : "Logo do cliente…", disabled: !hasLogo, onclick: () => $("fileLogo").click(),
    title: hasLogo ? "Escolha a imagem (PNG/JPG). Ela vira desenho dentro do arquivo e aparece em todas as folhas." : "Este desenho não tem o espaço do logo: parta do modelo padrão (MODELO_ARAXA_A1)." });
  box.append(el("div", { className: "stampHead" }, el("b", { textContent: `Folha ${L.name}` }), logoBtn));
  box.append(el("p", { className: "muted hint", textContent: "Enter grava o campo. ☑ = mesmo valor em todas as folhas; desmarque para mudar só esta (ex.: título, folha nº)." }));
  if (S.logo) box.append(el("div", { className: "logoPrev" }, el("img", { src: S.logo.preview, alt: "logo" }),
    el("span", { className: "muted", textContent: `${S.logo.name} · ${S.logo.rects.length} retângulos · aparece no desenho ao salvar (Ctrl+Z desfaz)` })));
  const fields = L.fields || [];
  if (!fields.length) { box.append(el("p", { className: "muted", textContent: "Esta folha não tem blocos com atributos." })); return; }
  let group = "";
  for (const f of fields) {
    const g = f.kind === "carimbo" ? "Carimbo" : /^REVIS/i.test(f.kind) ? `Revisão — linha ${f.row + 1}` : `Bloco ${f.kind}${f.row ? ` (${f.row + 1})` : ""}`;
    if (g !== group) { group = g; box.append(el("h4", { textContent: g })); }
    const peers = sameFields(f), shared = peers.length > 1, same = shared && peers.every(([, x]) => x.value === f.value);
    const input = f.multi ? el("textarea", { rows: Math.min(5, f.value.split("\n").length + 1), value: f.value }) : el("input", { value: f.value });
    const all = el("input", { type: "checkbox", checked: same, title: "Aplicar o mesmo valor em todas as folhas" });
    input.onchange = () => editField(L, f, input.value, shared && all.checked);
    input.onkeydown = (ev) => { ev.stopPropagation(); if (ev.key === "Enter" && !f.multi) input.blur(); };
    box.append(el("label", { className: "field" + (f.value !== f.v0 ? " changed" : "") },
      el("span", { textContent: fieldLabel(f.tag), title: f.tag }), input,
      shared ? el("span", { className: "all", title: "Aplicar o mesmo valor em todas as folhas" }, all) : el("span")));
  }
}
$("fileLogo").onchange = async (ev) => {
  const f = ev.target.files[0]; ev.target.value = ""; if (!f || !S.doc) return;
  try {
    status(`Convertendo ${f.name}…`);
    const lg = await vectorizeLogo(f);
    const ch = change(); ch.logo(lg); commit(ch, "logo do cliente");
    status(`Logo ${f.name} pronto: ${lg.w}×${lg.h} px, ${lg.colors} cores. Salve para gravar em todas as folhas.`);
  } catch (e) { status("Erro: " + e.message); alert(e.message); }
};
/** k cores que cobrem a imagem: k-means ponderado pela contagem, começando pela mais comum e depois pela mais
 * distante das já escolhidas (um degradê colorido pequeno não some entre os cinzas das bordas). Igual a tools/gerar_modelo_padrao.py */
function palette(count, k) {
  const cols = [...count.entries()].map(([q, n]) => [((q >> 10) << 3) + 4, (((q >> 5) & 31) << 3) + 4, ((q & 31) << 3) + 4, n]);
  const d2 = (a, b) => (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2;
  let cen = [cols.reduce((a, b) => (b[3] > a[3] ? b : a)).slice(0, 3)];
  while (cen.length < Math.min(k, cols.length)) {
    let far = null, fd = -1;
    for (const c of cols) { const d = Math.min(...cen.map((m) => d2(c, m))) * c[3] ** 0.25; if (d > fd) { fd = d; far = c; } }
    if (Math.min(...cen.map((m) => d2(far, m))) < 1) break;
    cen.push(far.slice(0, 3));
  }
  for (let it = 0; it < 8; it++) {
    const acc = cen.map(() => [0, 0, 0, 0]);
    for (const c of cols) { let j = 0, bd = Infinity; cen.forEach((m, i) => { const d = d2(c, m); if (d < bd) { bd = d; j = i; } }); const a = acc[j]; a[0] += c[0] * c[3]; a[1] += c[1] * c[3]; a[2] += c[2] * c[3]; a[3] += c[3]; }
    cen = acc.map((a, i) => (a[3] ? [Math.round(a[0] / a[3]), Math.round(a[1] / a[3]), Math.round(a[2] / a[3])] : cen[i]));
  }
  return cen;
}
/** imagem → retângulos de cor (pixels agrupados), sem fundo branco/transparente; vira hachura no servidor */
async function vectorizeLogo(file) {
  const img = await createImageBitmap(file).catch(() => { throw new Error("Imagem não reconhecida: use PNG ou JPG."); });
  for (const MAX of [360, 260, 180, 120]) {
    const k = Math.min(1, MAX / Math.max(img.width, img.height));
    const W = Math.max(1, Math.round(img.width * k)), H = Math.max(1, Math.round(img.height * k));
    const c = el("canvas", { width: W, height: H }), g = c.getContext("2d", { willReadFrequently: true });
    g.drawImage(img, 0, 0, W, H);
    const px = g.getImageData(0, 0, W, H).data;
    const idx = new Int32Array(W * H).fill(-1), count = new Map();
    for (let i = 0; i < W * H; i++) {
      const r = px[4 * i], gg = px[4 * i + 1], b = px[4 * i + 2], a = px[4 * i + 3];
      if (a < 128 || (r > 242 && gg > 242 && b > 242)) continue; // fundo
      const q = ((r >> 3) << 10) | ((gg >> 3) << 5) | (b >> 3); idx[i] = q; count.set(q, (count.get(q) || 0) + 1);
    }
    if (!count.size) throw new Error("A imagem está vazia (só fundo branco ou transparente).");
    const pal = palette(count, 16);
    const near = new Map();
    const pick = (q) => { if (near.has(q)) return near.get(q); const r = (q >> 10) << 3, gg = ((q >> 5) & 31) << 3, b = (q & 31) << 3;
      let best = 0, bd = Infinity; pal.forEach((p, j) => { const d = (p[0] - r) ** 2 + (p[1] - gg) ** 2 + (p[2] - b) ** 2; if (d < bd) { bd = d; best = j; } }); near.set(q, best); return best; };
    let x0 = W, y0 = H, x1 = -1, y1 = -1;
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) if (idx[y * W + x] >= 0) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
    const w = x1 - x0 + 1, h = y1 - y0 + 1, rects = [];
    let open = new Map();
    for (let y = y0; y <= y1; y++) {
      const next = new Map();
      for (let x = x0; x <= x1;) {
        const q = idx[y * W + x]; if (q < 0) { x++; continue; }
        const ci = pick(q); let e = x + 1; while (e <= x1 && idx[y * W + e] >= 0 && pick(idx[y * W + e]) === ci) e++;
        const key = `${x}:${e}:${ci}`, r = open.get(key);
        if (r) { r[4]++; next.set(key, r); } else { const nr = [ci, x - x0, y - y0, e - x, 1]; rects.push(nr); next.set(key, nr); }
        x = e;
      }
      open = next;
    }
    if (rects.length > 50000) continue; // detalhado demais: tenta com menos pixels
    const rgb = pal.map((p) => (p[0] << 16) | (p[1] << 8) | p[2]);
    for (const r of rects) r[0] = rgb[r[0]];
    return { w, h, rects, colors: pal.length, name: file.name, preview: c.toDataURL("image/png") };
  }
  throw new Error("Imagem detalhada demais para virar logo: use uma versão mais simples (poucas cores).");
}
$("fileImport").onchange = async (ev) => {
  const f = ev.target.files[0]; ev.target.value = ""; if (!f) return;
  if (!S.doc) { alert("Abra antes o desenho de destino (ex.: o modelo padrão MODELO_ARAXA_A1)."); return; }
  if (dirtyCount()) { alert("Salve as alterações antes de importar."); return; }
  if (!confirm(`Importar o model de "${f.name}" para "${S.doc.filename}"?\n\nOs objetos entram nas mesmas coordenadas da origem. Blocos e layers com o mesmo nome ficam os deste desenho. Layouts da origem não vêm.\nO resultado é gravado numa cópia nova (_AAAAMMDD_HHMM); o original não muda.`)) return;
  status(`Importando ${f.name}…`);
  try {
    const j = await api.importModel(f, $("fmt").value);
    load({ ...j.drawing, session: S.doc.session, filename: S.doc.filename }, true);
    if (S.space === "Model") fit();  // o model importado pode estar longe do enquadramento anterior (modelo vazio)
    status(`Importados ${j.imported} objetos de ${j.source}. Gravado ${j.file}.`);
    log(`Model de ${j.source} importado (${j.imported} objetos). Para pôr numa prancha: selecione no Model e use "Na folha ▾".`);
  } catch (e) { status("Erro: " + e.message); alert(e.message); }
};

// ------------------------------------------------------------ duplicar layout
/** menu do botão direito na aba do layout */
function popMenu(x, y, items, below) {
  closeTabMenu();
  const m = el("div", { id: "tabMenu" }, ...items.map(([text, fn, cls, dis]) =>
    el("button", { textContent: text, className: cls || "", disabled: !!dis, onclick: () => { closeTabMenu(); fn(); } })));
  document.body.append(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 4) + "px"; m.style.top = (below ? y : Math.max(4, y - r.height - 4)) + "px";
  setTimeout(() => addEventListener("mousedown", closeTabMenuOutside, true), 0);
}
function tabMenu(ev, name) {
  const go = (fn) => () => { if (S.space !== name) setSpace(name); fn(); };
  popMenu(ev.clientX, ev.clientY, [
    [`⧉ Duplicar "${name}"…`, go(duplicateLayout)],
    ["＋ Novo viewport (desenhar na folha)", () => startNewVp(S.layouts.find((l) => l.name === name), null)],
    ["PDF deste layout", go(plotPdf)],
    [`PDF de todas as folhas (${S.layouts.length})`, plotAll],
    [`✕ Excluir "${name}"…`, () => deleteLayout(name), "danger", S.layouts.length <= 1],
  ]);
}
function pdfMenu() {
  const r = $("btnPlot").getBoundingClientRect();
  popMenu(r.left, r.bottom + 2, [
    [S.space === "Model" ? "PDF do Model (A3)" : `PDF da folha ${S.space}`, plotPdf],
    [`PDF de todas as folhas (${S.layouts.length})`, plotAll, "", !S.layouts.length],
  ], true);
}

// ------------------------------------------------------------ excluir layout
// Fica pendente até salvar (a aba some, Ctrl+Z traz de volta); o arquivo tem de manter pelo menos um layout.
function deleteLayout(name) {
  const i = S.layouts.findIndex((l) => l.name === name); if (i < 0) return;
  if (S.layouts.length <= 1) { alert("O arquivo precisa ter pelo menos um layout."); return; }
  const fresh = S.sheets.find((o) => o.name === name);
  if (fresh && S.sheets.some((o) => o.from === name)) { alert(`"${name}" é origem de outra folha nova. Salve antes de excluí-la.`); return; }
  if (!confirm(`Excluir o layout "${name}"?\n\nA folha (carimbo, viewports) sai do arquivo ao salvar. O desenho do model não é afetado.\nAntes de salvar, Ctrl+Z traz a folha de volta.`)) return;
  const L = S.layouts[i], here = S.space === name, ch = change(); ch.dropLayout(L, i, fresh); commit(ch, `excluir layout ${name}`);
  if (here) setSpace(S.layouts[Math.min(i, S.layouts.length - 1)].name);
  log(`Layout ${name} excluído. Vai para o arquivo ao salvar; Ctrl+Z desfaz.`);
}
function dropLayout(rec) {
  const [L, i, fresh] = rec;
  S.layouts.splice(S.layouts.indexOf(L), 1);
  if (fresh) S.sheets.splice(S.sheets.indexOf(fresh), 1); else S.dels.push(L.name);
  if (S.space === L.name) { S.space = "Model"; S.vp = null; S.sel.clear(); }
}
function restoreLayout(rec) {
  const [L, i, fresh] = rec;
  S.layouts.splice(Math.min(i, S.layouts.length), 0, L);
  if (fresh) S.sheets.push(fresh); else S.dels.splice(S.dels.indexOf(L.name), 1);
}
function closeTabMenuOutside(ev) { if (!ev.target.closest("#tabMenu")) closeTabMenu(); }
function closeTabMenu() { document.getElementById("tabMenu")?.remove(); removeEventListener("mousedown", closeTabMenuOutside, true); }
// Layout novo é sempre cópia de um existente: mantém folha, carimbo e plotagem do padrão da empresa.
// Fica pendente na tela até salvar (Ctrl+Z desfaz); o servidor confere tudo de novo antes de gravar.
const LAYOUT_BAD = /[<>\\/":;?*|,=`]/;
function layoutNameError(name) {
  if (!name) return "Informe um nome.";
  if (name.length > 255) return "Nome longo demais (máximo 255 caracteres).";
  const bad = name.match(LAYOUT_BAD); if (bad) return `O nome não pode ter o caractere ${bad[0]}  (proibidos: < > / \\ " : ; ? * | , = \`).`;
  if (name.toLowerCase() === "model" || S.layouts.some((l) => l.name.toLowerCase() === name.toLowerCase())) return `Já existe um layout chamado "${name}".`;
  return "";
}
function nextLayoutName(src) {
  const free = (c) => !layoutNameError(c), m = src.match(/^(.*?)(\d+)(\D*)$/);
  if (m) for (let n = +m[2] + 1; ; n++) { const c = m[1] + String(n).padStart(m[2].length, "0") + m[3]; if (free(c)) return c; }
  for (let i = 2; ; i++) if (free(`${src} (${i})`)) return `${src} (${i})`;
}
function duplicateLayout() {
  if (!S.doc) return;
  const src = layout();
  if (!src) {
    log(S.layouts.length ? "Abra a aba do layout que servirá de modelo e use Duplicar (DL)."
      : "Este arquivo não tem layout para duplicar. Parta do template da empresa (ex.: CADX_TESTE_ARAXA.dxf).");
    return;
  }
  if (S.sheets.length >= 50) { log("Limite de 50 layouts novos por gravação: salve antes de criar mais."); return; }
  if (S.vpDels.some((r) => r.L === src) || paperDirty(src)) { log(`A folha ${src.name} tem alteração ainda não gravada: salve antes de duplicar.`); return; }
  let name = nextLayoutName(src.name), err = "";
  for (;;) {
    const v = prompt(`${err}Duplicar "${src.name}" (folha, carimbo, viewports e plotagem).\nNome do novo layout:`, name);
    if (v === null) { log("Duplicar layout: cancelado."); return; }
    name = v.trim(); err = layoutNameError(name); if (!err) break; err += "\n\n";
  }
  endCmd();
  const L = clone(src); L.name = name; L._base = src._base;
  L.viewports.forEach((vp, i) => S.vpBase.set(vp, S.vpBase.get(src.viewports[i])));
  if (L.viewports.some((v) => v.isNew)) { L.viewports = L.viewports.filter((v) => !v.isNew); log("Viewport novo ainda não gravado não vai para a cópia: salve antes de duplicar se quiser levá-lo."); } // reenquadro já feito no original vai junto
  const ch = change(); ch.sheet({ from: src.name, name }, L); commit(ch, `duplicar layout ${name}`);
  setSpace(name);
  log(`Layout ${name} criado como cópia de ${src.name}. Ele vai para o arquivo ao salvar; Ctrl+Z desfaz.`);
}
// ------------------------------------------------------------ mostrar a seleção do Model numa prancha
const NICE = [1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 7.5];
/** menor escala "redonda" 1:N (N ≥ n) — mm de papel por unidade do desenho, como no CAD */
function niceScale(n) {
  const e = Math.pow(10, Math.floor(Math.log10(n)));
  for (const m of [...NICE, 10]) if (m * e >= n * (1 - 1e-9)) return m * e;
  return n;
}
const mainVp = (L) => L.viewports.filter(vpSavable).sort((a, b) => b.width * b.height - a.width * a.height)[0] || null;
function toSheetMenu(ev) {
  if (!S.doc) return;
  if (S.space !== "Model") { setSpace("Model"); log("Selecione no Model o que vai para a prancha e use Na folha ▾ de novo."); return; }
  if (!S.sel.size) { log("Na folha: selecione antes, no Model, o que vai aparecer na prancha (janela ou clique)."); return; }
  const folhas = S.layouts.filter((L) => mainVp(L));
  if (!folhas.length) { log("Nenhum layout com viewport neste arquivo. Parta do modelo padrão (MODELO_ARAXA_A1)."); return; }
  const r = ev.currentTarget.getBoundingClientRect();
  const tit = (L) => { const f = (L.fields || []).find((x) => /^SUBTIT/.test(x.tag) && x.value); return f ? ` · ${f.value}` : ""; };
  const b = boundsOf(selItems());
  const vpLabel = (vp, i) => `viewport ${i + 1} · ${Math.round(vp.width)}×${Math.round(vp.height)} mm · 1:${fmtScale(vp.scale)}`;
  popMenu(r.left, r.bottom + 2, [
    ...folhas.flatMap((L) => {
      const vps = L.viewports.filter(vpSavable);
      return vps.length === 1 ? [[`Folha ${L.name}${tit(L)}`, () => toSheet(L)]]
        : vps.map((vp, i) => [`Folha ${L.name}${tit(L)} · ${vpLabel(vp, i)}`, () => toSheet(L, null, vp)]);
    }),
    ...S.layouts.map((L) => [`Folha ${L.name} · ＋ novo viewport (desenhe o retângulo na folha)`, () => startNewVp(L, b)]),
    [`＋ Nova folha (cópia da ${folhas[folhas.length - 1].name})`, () => toSheet(null, folhas[folhas.length - 1])],
  ], true);
}
function toSheet(L, base, which) {
  const b = boundsOf(selItems()); if (!b) { log("Na folha: a seleção não tem extensão."); return; }
  if (!L) {
    if (S.sheets.length >= 50) { log("Limite de 50 layouts novos por gravação: salve antes de criar mais."); return; }
    if (S.vpDels.some((r) => r.L === base) || paperDirty(base)) { log(`A folha ${base.name} tem alteração ainda não gravada: salve antes de criar a folha nova.`); return; }
    L = clone(base); L.name = nextLayoutName(base.name); L._base = base._base;
    L.viewports.forEach((vp, i) => S.vpBase.set(vp, S.vpBase.get(base.viewports[i])));
    L.viewports = L.viewports.filter((v) => !v.isNew);
    const ch = change(); ch.sheet({ from: base.name, name: L.name }, L); commit(ch, `nova folha ${L.name}`);
  }
  const vp = which || mainVp(L);
  if (!vp) { log(`A folha ${L.name} não tem viewport que possa ser enquadrado.`); return; }
  frameVp(vp, b);
  setSpace(L.name); S.vp = null; updateBadge(); updateDirty();
  const n = 1 / vp.scale, em = n < 10 ? ` — com o desenho em metros, 1:${+(n * 1000).toPrecision(4)}` : "";
  log(`Folha ${L.name}: viewport mostra a seleção em 1:${fmtScale(vp.scale)} (unidades do desenho por mm de papel${em}) e fica travado. ` +
    `Confira o título/escala da vista no painel Carimbo. Ajuste fino: duplo clique no viewport → VT. Grava ao salvar; outra seleção pode ir para outra folha.`);
}
/** enquadra a extensão b (model) no viewport, em escala redonda, travado */
function frameVp(vp, b) {
  const n = niceScale(0.95 * Math.max((b[2] - b[0]) / vp.width, (b[3] - b[1]) / vp.height, 1e-12)), k = 1 / n;
  const cx = (b[0] + b[2]) / 2, cy = (b[1] + b[3]) / 2;
  vp.m = [k, 0, 0, k, vp.center[0] - k * cx, vp.center[1] - k * cy]; vp.scale = k; vp.twist = 0; vp.locked = true;
}
function deleteVp() {
  const L = layout(), vp = S.selVp; if (!L || !vp) return;
  const ch = change(); ch.dropVp(L, vp); commit(ch, `apagar viewport da ${L.name}`);
  showProps(); overlay();
  log(`Viewport apagado da folha ${L.name} (o model não muda). Grava ao salvar; Ctrl+Z desfaz.`);
}
/** novo viewport: o usuário desenha o retângulo na folha (2 cantos); a vista enquadra b (seleção) ou o model todo */
function startNewVp(L, b) {
  if (S.space !== L.name) setSpace(L.name);
  S.vp = null; S.pickVp = { L, b: b || fitBounds(S.model, visibleEnt), p1: null }; updateBadge();
  log(`Novo viewport na folha ${L.name}: clique o 1º canto e depois o canto oposto do retângulo (Esc cancela).`);
}
function pickVpClick(p) {
  const pv = S.pickVp;
  if (!pv.p1) { pv.p1 = p; log("Agora o canto oposto."); return; }
  const x0 = Math.min(pv.p1[0], p[0]), x1 = Math.max(pv.p1[0], p[0]), y0 = Math.min(pv.p1[1], p[1]), y1 = Math.max(pv.p1[1], p[1]);
  S.pickVp = null; S.pickVpAt = performance.now(); updateBadge();
  if (x1 - x0 < 5 || y1 - y0 < 5) { log("Viewport pequeno demais (mínimo 5 × 5 mm): cancelado."); overlay(); return; }
  if (!pv.b) { log("O model está vazio: nada para mostrar no viewport."); overlay(); return; }
  const L = pv.L, ref = L.viewports.find((v) => !v.isNew && v.layer && v.layer !== "0") || L.viewports[0];
  const vp = { handle: `newvp-${S.newId++}`, isNew: true, center: [(x0 + x1) / 2, (y0 + y1) / 2], width: x1 - x0, height: y1 - y0,
    twist: 0, top_view: true, frozen: [], layer: ref ? ref.layer : "0", locked: true, m: [1, 0, 0, 1, 0, 0], scale: 1 };
  frameVp(vp, pv.b);
  const ch = change(); ch.vp(L, vp); commit(ch, `novo viewport em ${L.name}`);
  const n = 1 / vp.scale, em = n < 10 ? ` — com o desenho em metros, 1:${+(n * 1000).toPrecision(4)}` : "";
  log(`Viewport novo na folha ${L.name}, 1:${fmtScale(vp.scale)} (unidades do desenho por mm de papel${em}), travado. Grava ao salvar; Ctrl+Z desfaz. Ajuste fino: duplo clique nele → VT.`);
}

function setSpace(name) {
  const first = !S.views[name];
  // altura de texto separada: Model (unidade do desenho) × papel (mm)
  const was = S.space === "Model" ? "m" : "p", now = name === "Model" ? "m" : "p";
  if (was !== now) {
    S._th = S._th || {}; S._th[was] = S.textH;
    if (S._th[now]) S.textH = S._th[now];
    else if (now === "p") { const L = S.layouts.find((l) => l.name === name), hs = L ? L.entities.filter((e) => e.insert && e.editable && e.height).map((e) => e.height).sort((a, b) => a - b) : []; S.textH = hs.length ? hs[Math.floor(hs.length / 2)] : 2.5; }
  }
  endCmd(); S.space = name; S.vp = null; S.selVp = null; S.sel.clear(); S.measure = null; S.snap = null;
  renderSpaces(); renderStamp(); showProps(); updateSelInfo(); updateBadge();
  if (first) fit(); else draw();
}
function vpAt(sx, sy) {
  const L = layout(); if (!L) return null;
  const p = ap(inv(viewM(view())), [sx, sy]);
  for (let i = L.viewports.length - 1; i >= 0; i--) { const r = vpRect(L.viewports[i]); if (p[0] >= r[0] && p[0] <= r[2] && p[1] >= r[1] && p[1] <= r[3]) return L.viewports[i]; }
  return null;
}
function setVp(vp) {
  if (S.vp === vp) return;
  endCmd(); S.vp = vp; S.selVp = null; S.sel.clear(); S.snap = null; S.measure = null;
  showProps(); updateSelInfo(); updateBadge(); draw();
  log(vp ? `Viewport ativo (1:${fmtScale(vp.scale)}): só ajusta o recorte do model que aparece na folha — VT destrava, zoom/pan reenquadram, EV dá a escala. Duplo clique fora volta à folha.` : "Folha (papel).");
}
function fmtScale(s) { return String(+(1 / s).toPrecision(4)); }
function updateBadge() {
  const b = $("vpBadge");
  if (S.vp) {
    b.hidden = false; b.style.background = "";
    b.textContent = `Viewport ativo · escala 1:${fmtScale(S.vp.scale)}${S.vp.twist ? ` · giro ${S.vp.twist}°` : ""} · ` +
      (S.vp.locked ? "travado: zoom e pan movem a folha (VT destrava para reenquadrar)"
        : vpSavable(S.vp) ? "destravado: zoom e pan reenquadram; grava ao salvar, já travado (VT trava)" : "destravado: viewport girado, o reenquadro não é salvo (VT trava)");
  }
  else if (layout() && S.pickVp) { b.hidden = false; b.style.background = "#2f6db3cc"; b.textContent = `Novo viewport na folha ${S.space}: clique os dois cantos do retângulo · Esc cancela`; }
  else if (layout()) { b.hidden = false; b.style.background = "#3a434dcc"; b.textContent = `Layout ${S.space} · papel da folha: títulos, notas e linhas se editam aqui como no Model · carimbo no painel Carimbo · o desenho vai no Model (Na folha ▾) · clique no viewport seleciona, duplo clique ajusta o recorte`; }
  else b.hidden = true;
}

// ------------------------------------------------------------ medir
function measureText(a, b, short) {
  const dx = b[0] - a[0], dy = b[1] - a[1], d = Math.hypot(dx, dy);
  let ang = Math.atan2(dy, dx) / D2R; if (ang < 0) ang += 360;
  return short ? `${fmt(d)}  Δx ${fmt(dx)}  Δy ${fmt(dy)}  ${ang.toFixed(2)}°` : `Distância = ${fmt(d)}  ΔX = ${fmt(dx)}  ΔY = ${fmt(dy)}  Ângulo = ${ang.toFixed(4)}°`;
}
function copyMeasure() { if (S.measure) navigator.clipboard?.writeText(measureText(S.measure.a, S.measure.b)).then(() => log("Medida copiada.")); }

// ------------------------------------------------------------ comandos
function log(t) { const h = $("history"), lines = (h.textContent ? h.textContent.split("\n") : []).concat(t); h.textContent = lines.slice(-3).join("\n"); }
function setPrompt() { $("prompt").textContent = S.cmd ? S.cmd.prompt() : "Comando:"; }
const curLayer = () => $("layer").value || "0";
const newEnt = (o) => ({ handle: `new-${S.newId++}`, editable: true, layer: curLayer(), color: layerColor(curLayer()), ...o });
const addOne = (o, label) => { const ch = change(); const e = ch.add(newEnt(o)); commit(ch, label); return e; };

/** escolha de objetos antes de comandos de modificação (Enter conclui) */
function needSel(title, next) {
  if (S.sel.size) return next();
  return { name: "sel", selecting: true, prompt: () => `${title} Selecione objetos (${S.sel.size}) e Enter:`,
    enter() { if (!S.sel.size) { endCmd(); return; } const n = next(); if (n) { S.cmd = n; setPrompt(); } else endCmd(); } };
}
const CMDS = {
  line: () => {
    const P = []; let first = 0;
    return { name: "line", prompt: () => (P.length ? "LINHA Próximo ponto [F fecha · D desfaz] (Enter encerra):" : "LINHA Primeiro ponto:"),
      base: () => P[P.length - 1],
      point(p) { if (P.length) addOne({ type: "LINE", start: P[P.length - 1], end: p }, "linha"); else first = S.undo.length; P.push(p); },
      text(s) {
        if (/^F$/i.test(s) && P.length >= 3) { addOne({ type: "LINE", start: P[P.length - 1], end: P[0] }, "linha"); endCmd(); return true; }
        if (/^[DU]$/i.test(s)) { if (S.undo.length > first && P.length > 1) { undo(); P.pop(); } else P.length = 0; return true; }
      } };
  },
  pline: () => {
    const P = [];
    const finish = (closed) => { if (P.length >= 2) addOne({ type: "LWPOLYLINE", points: P.map((p) => [p[0], p[1], 0]), closed }, "polilinha"); endCmd(); };
    return { name: "pline", prompt: () => (P.length ? `POLILINHA Próximo ponto [F fecha · D desfaz] (Enter conclui, ${P.length} vért.):` : "POLILINHA Primeiro ponto:"),
      base: () => P[P.length - 1], point(p) { P.push(p); },
      ghost: () => (P.length ? { type: "LWPOLYLINE", points: [...P, currentPoint()].map((p) => [p[0], p[1], 0]) } : null),
      text(s) { if (/^F$/i.test(s)) { finish(true); return true; } if (/^[DU]$/i.test(s)) { P.pop(); return true; } },
      enter() { finish(false); } };
  },
  rect: () => {
    let a = null;
    const box = (b) => [[a[0], a[1], 0], [b[0], a[1], 0], [b[0], b[1], 0], [a[0], b[1], 0]];
    return { name: "rect", prompt: () => (a ? "RETÂNGULO Canto oposto (ou @largura,altura):" : "RETÂNGULO Primeiro canto:"), base: () => a,
      ghost: () => (a ? { type: "LWPOLYLINE", points: box(currentPoint()), closed: true } : null),
      point(p) { if (!a) { a = p; return; } addOne({ type: "LWPOLYLINE", points: box(p), closed: true }, "retângulo"); endCmd(); } };
  },
  circle: () => {
    let c = null;
    const make = (r) => { if (r > 0) addOne({ type: "CIRCLE", center: c, radius: r }, "círculo"); endCmd(); };
    return { name: "circle", prompt: () => (c ? "CÍRCULO Raio (ou clique; D<valor> = diâmetro):" : "CÍRCULO Centro:"), base: () => c,
      ghost: () => (c ? { type: "CIRCLE", center: c, radius: Math.max(dist(c, currentPoint()), 1e-9) } : null),
      point(p) { if (!c) c = p; else make(dist(c, p)); },
      text(s) { if (!c) return; const m = s.match(/^D\s*([\d.]+)$/i); if (m) { make(+m[1] / 2); return true; } if (/^[\d.]+$/.test(s)) { make(+s); return true; } } };
  },
  arc: () => {
    const P = [];
    const arc3 = (a, b, c) => {
      const d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1])); if (Math.abs(d) < 1e-12) return null;
      const s = (p) => p[0] * p[0] + p[1] * p[1];
      const cen = [(s(a) * (b[1] - c[1]) + s(b) * (c[1] - a[1]) + s(c) * (a[1] - b[1])) / d, (s(a) * (c[0] - b[0]) + s(b) * (a[0] - c[0]) + s(c) * (b[0] - a[0])) / d];
      const ccw = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) > 0, A1 = angDeg(cen, a), A3 = angDeg(cen, c);
      return { type: "ARC", center: cen, radius: dist(cen, a), start_angle: ccw ? A1 : A3, end_angle: ccw ? A3 : A1 };
    };
    return { name: "arc", prompt: () => ["ARCO Ponto inicial:", "ARCO Segundo ponto:", "ARCO Ponto final:"][P.length], base: () => P[P.length - 1],
      ghost: () => (P.length === 2 ? arc3(P[0], P[1], currentPoint()) : null),
      point(p) { P.push(p); if (P.length === 3) { const a = arc3(...P); if (a) addOne(a, "arco"); else log("Pontos alinhados: arco inválido."); endCmd(); } } };
  },
  text: () => {
    let at = null, askH = false;
    return { name: "text", wantsText: () => !!at,
      prompt: () => (askH ? `TEXTO Altura <${fmt(S.textH)}>:` : at ? "TEXTO Digite o texto (Enter conclui):" : `TEXTO Ponto de inserção (altura ${fmt(S.textH)}; A = altura):`),
      point(p) { at = p; },
      text(s, raw) {
        if (askH) { const v = parseFloat(s); if (v > 0) S.textH = v; askH = false; return true; }
        if (!at && /^A$/i.test(s)) { askH = true; return true; }
        if (at) { if (raw.trim()) addOne({ type: "TEXT", insert: at, text: raw, height: S.textH, rotation: 0, halign: 0, valign: 0 }, "texto"); endCmd(); return true; }
      },
      enter() { endCmd(); } };
  },
  dimlin: () => dimCmd("linear"), dimali: () => dimCmd("aligned"),
  measure: () => {
    let a = null;
    return { name: "measure", prompt: () => (a ? "MEDIR Segundo ponto:" : "MEDIR Primeiro ponto:"), base: () => a,
      point(p) { if (!a) a = p; else { S.measure = { a, b: p }; log(measureText(a, p)); a = null; showProps(); } } };
  },
  move: () => needSel("MOVER", () => baseTarget("move", "MOVER", false)),
  copy: () => needSel("COPIAR", () => baseTarget("copy", "COPIAR", true)),
  rotate: () => needSel("GIRAR", () => {
    let b = null;
    const M = (a) => about(b, R(a * D2R));
    const apply = (m) => { const ch = change(); xformKeys(ch, [...S.sel], m); commit(ch, "girar"); endCmd(); };
    return { name: "rotate", prompt: () => (b ? "GIRAR Ângulo em graus (ou clique):" : "GIRAR Ponto base:"), base: () => b,
      previewM: () => (b ? M(angDeg(b, currentPoint())) : null),
      point(p) { if (!b) b = p; else apply(M(angDeg(b, p))); },
      text(s) { if (b && /^-?[\d.]+$/.test(s)) { apply(M(+s)); return true; } } };
  }),
  scale: () => needSel("ESCALA", () => {
    let b = null;
    const M = (k) => about(b, Sc(k));
    const apply = (m) => { const ch = change(); xformKeys(ch, [...S.sel], m); commit(ch, "escala"); endCmd(); };
    return { name: "scale", prompt: () => (b ? "ESCALA Fator (ou clique: distância ao ponto base):" : "ESCALA Ponto base:"), base: () => b,
      previewM: () => (b && dist(b, currentPoint()) > 0 ? M(dist(b, currentPoint())) : null),
      point(p) { if (!b) b = p; else if (dist(b, p) > 0) apply(M(dist(b, p))); },
      text(s) { if (b && /^[\d.]+$/.test(s) && +s > 0) { apply(M(+s)); return true; } } };
  }),
  mirror: () => needSel("ESPELHAR", () => {
    let a = null, b = null;
    const apply = (erase) => {
      const ch = change(), keys = [...S.sel], M = mirrorM(a, b);
      if (erase) xformKeys(ch, keys, M); else S.sel = new Set(xformKeys(ch, keys, M, true));
      commit(ch, "espelhar"); endCmd();
    };
    return { name: "mirror", prompt: () => (b ? "ESPELHAR Apagar os originais? [S/N] <N>:" : a ? "ESPELHAR Segundo ponto do eixo:" : "ESPELHAR Primeiro ponto do eixo:"),
      base: () => (b ? null : a),
      previewM: () => (b ? mirrorM(a, b) : a && dist(a, currentPoint()) > 0 ? mirrorM(a, currentPoint()) : null),
      point(p) { if (!a) a = p; else if (!b && dist(a, p) > 0) b = p; },
      text(s) { if (b && /^[SN]$/i.test(s)) { apply(/^S$/i.test(s)); return true; } },
      enter() { if (b) apply(false); else endCmd(); } };
  }),
  offset: () => {
    let target = null;
    return { name: "offset", pick: true,
      prompt: () => (target ? "OFFSET Clique o lado:" : `OFFSET Distância <${fmt(S.offsetD)}> ou clique o objeto (linha, círculo, arco, polilinha reta):`),
      text(s) { if (/^[\d.]+$/.test(s) && +s > 0) { S.offsetD = +s; return true; } },
      pickAt(sx, sy) {
        const e = hit(sx, sy);
        if (e && ["LINE", "CIRCLE", "ARC", "LWPOLYLINE"].includes(e.type) && e.editable) { target = e; this.pick = false; }
        else log("Escolha uma linha, círculo, arco ou polilinha editável.");
      },
      point(p) {
        if (!target) return;
        const o = offsetOf(target, S.offsetD, p);
        if (o) addOne({ ...o, layer: target.layer, color: target.color }, "offset"); else log("Offset impossível (polilinha com arcos ou raio negativo).");
        target = null; this.pick = true;
      },
      ghost: () => (target ? offsetOf(target, S.offsetD, currentPoint()) : null) };
  },
  trim: () => ({ name: "trim", pick: true, prompt: () => "APARAR Clique a parte da linha a remover (Enter encerra):", pickAt: (sx, sy) => trimAt(sx, sy) }),
  extend: () => ({ name: "extend", pick: true, prompt: () => "ESTENDER Clique perto da ponta da linha a estender (Enter encerra):", pickAt: (sx, sy) => extendAt(sx, sy) }),
  erase: () => needSel("APAGAR", () => { const ch = change(); eraseKeys(ch, [...S.sel]); S.sel.clear(); commit(ch, "apagar"); return null; }),
};
function baseTarget(name, title, copy) {
  let b = null;
  const mk = (p) => T(p[0] - b[0], p[1] - b[1]);
  return { name, prompt: () => (b ? `${title} Segundo ponto (ou @dx,dy)${copy ? " — Enter encerra" : ""}:` : `${title} Ponto base:`), base: () => b,
    previewM: () => (b ? mk(currentPoint()) : null),
    point(p) {
      if (!b) { b = p; return; }
      const ch = change(); xformKeys(ch, [...S.sel], mk(p), copy); commit(ch, title.toLowerCase());
      if (!copy) endCmd();
    } };
}
function dimCmd(kind) {
  const P = [];
  const mk = (base) => {
    let angle = 0;
    if (kind === "linear") {
      const dx = Math.abs(P[1][0] - P[0][0]), dy = Math.abs(P[1][1] - P[0][1]), mx = (P[0][0] + P[1][0]) / 2, my = (P[0][1] + P[1][1]) / 2;
      angle = Math.abs(base[1] - my) * (dx || 1) >= Math.abs(base[0] - mx) * (dy || 1) ? 0 : 90;
    }
    return { type: "DIM", kind, p1: P[0], p2: P[1], base, angle, height: S.textH };
  };
  return { name: kind === "linear" ? "dimlin" : "dimali", prompt: () => ["COTA Primeira origem:", "COTA Segunda origem:", "COTA Posição da linha de cota:"][P.length],
    base: () => (P.length === 1 ? P[0] : null), ghost: () => (P.length === 2 ? mk(currentPoint()) : null),
    point(p) { if (P.length < 2) { P.push(p); return; } addOne(mk(p), "cota"); endCmd(); } };
}

// --------- offset, aparar, estender
function offsetOf(e, d, side) {
  const sideOf = (a, b) => Math.sign((b[0] - a[0]) * (side[1] - a[1]) - (b[1] - a[1]) * (side[0] - a[0])) || 1;
  if (e.type === "LINE") {
    const L = dist(e.start, e.end); if (!L) return null;
    const s = sideOf(e.start, e.end), n = [-(e.end[1] - e.start[1]) / L * d * s, (e.end[0] - e.start[0]) / L * d * s];
    return { type: "LINE", start: [e.start[0] + n[0], e.start[1] + n[1]], end: [e.end[0] + n[0], e.end[1] + n[1]] };
  }
  if (e.type === "CIRCLE" || e.type === "ARC") {
    const r = e.radius + (dist(e.center, side) > e.radius ? d : -d); if (r <= 0) return null;
    const o = { type: e.type, center: e.center.slice(), radius: r };
    if (e.type === "ARC") Object.assign(o, { start_angle: e.start_angle, end_angle: e.end_angle });
    return o;
  }
  if (e.type === "LWPOLYLINE") {
    if (e.points.some((p) => Math.abs(p[2] || 0) > 1e-9)) return null;
    const segs = plSegs(e); let k = 0, best = Infinity;
    segs.forEach(([a, b], i) => { const dd = distSeg(side, a, b); if (dd < best) { best = dd; k = i; } });
    const s = sideOf(segs[k][0], segs[k][1]);
    const lines = segs.map(([a, b]) => { const L = dist(a, b) || 1, o = [-(b[1] - a[1]) / L * d * s, (b[0] - a[0]) / L * d * s]; return [[a[0] + o[0], a[1] + o[1]], [b[0] + o[0], b[1] + o[1]]]; });
    const out = [];
    for (let i = 0; i < e.points.length; i++) {
      const prev = e.closed ? lines[(i - 1 + lines.length) % lines.length] : lines[i - 1], next = lines[i] || null;
      if (!prev) out.push(next[0]); else if (!next) out.push(prev[1]);
      else { const x = segInt(prev[0], prev[1], next[0], next[1], true); out.push(x ? x.p : next[0]); }
    }
    return { type: "LWPOLYLINE", points: out.map((p) => [p[0], p[1], 0]), closed: e.closed };
  }
  return null;
}
function cutters(except) {
  const segs = [];
  for (const e of work()) { if (e === except || !visibleEnt(e) || (e.insert && e.type !== "DIM")) continue; for (const pl of pts(e)) for (let i = 1; i < pl.length; i++) segs.push([pl[i - 1], pl[i]]); }
  return segs;
}
function trimAt(sx, sy) {
  const e = hit(sx, sy);
  if (!e || e.type !== "LINE" || !e.editable) { log("APARAR: só linhas editáveis por enquanto."); return; }
  const w = toW(sx, sy), d = [e.end[0] - e.start[0], e.end[1] - e.start[1]], L2 = d[0] ** 2 + d[1] ** 2;
  const t = ((w[0] - e.start[0]) * d[0] + (w[1] - e.start[1]) * d[1]) / L2;
  const ts = []; for (const [a, b] of cutters(e)) { const r = segInt(e.start, e.end, a, b); if (r && r.t > 1e-9 && r.t < 1 - 1e-9) ts.push(r.t); }
  const lo = Math.max(0, ...ts.filter((x) => x < t)), hi = Math.min(1, ...ts.filter((x) => x > t));
  if (lo === 0 && hi === 1) { log("Nenhuma interseção: use Apagar."); return; }
  const at = (u) => [e.start[0] + d[0] * u, e.start[1] + d[1] * u], ch = change();
  if (lo > 0 && hi < 1) { const tail = newEnt({ type: "LINE", start: at(hi), end: e.end, layer: e.layer, color: e.color }); if (e.lt) tail.lt = e.lt; ch.add(tail); ch.mod(e); e.end = at(lo); }
  else if (lo > 0) { ch.mod(e); e.end = at(lo); } else { ch.mod(e); e.start = at(hi); }
  touch(e); commit(ch, "aparar");
}
function extendAt(sx, sy) {
  const e = hit(sx, sy);
  if (!e || e.type !== "LINE" || !e.editable) { log("ESTENDER: só linhas editáveis por enquanto."); return; }
  const w = toW(sx, sy), atEnd = dist(w, e.end) < dist(w, e.start), a = atEnd ? e.start : e.end, b = atEnd ? e.end : e.start;
  let best = null;
  for (const [c, d] of cutters(e)) { const r = segInt(a, b, c, d, true); if (!r || r.u < -1e-9 || r.u > 1 + 1e-9 || r.t <= 1 + 1e-9) continue; if (!best || r.t < best.t) best = r; }
  if (!best) { log("Nenhum limite encontrado nessa direção."); return; }
  const ch = change(); ch.mod(e); e[atEnd ? "end" : "start"] = best.p; touch(e); commit(ch, "estender");
}

// --------- motor de comandos
const ALIASES = {
  line: ["L", "LINE", "LINHA"], pline: ["PL", "PLINE", "POLILINHA"], rect: ["REC", "RECTANG", "RETANGULO", "RETÂNGULO"],
  circle: ["C", "CIRCLE", "CIRCULO", "CÍRCULO"], arc: ["A", "ARC", "ARCO"], text: ["T", "DT", "TEXT", "TEXTO"],
  dimlin: ["DLI", "DIMLINEAR", "COTA"], dimali: ["DAL", "DIMALIGNED"], measure: ["DI", "DIST", "MEA", "MEDIR"],
  move: ["M", "MOVE", "MOVER"], copy: ["CO", "CP", "COPY", "COPIAR"], rotate: ["RO", "ROTATE", "GIRAR"], scale: ["SC", "SCALE", "ESCALA"],
  mirror: ["MI", "MIRROR", "ESPELHAR"], offset: ["O", "OFFSET"], trim: ["TR", "TRIM", "APARAR"], extend: ["EX", "EXTEND", "ESTENDER"],
  erase: ["E", "ERASE", "APAGAR", "DEL"], undo: ["U", "UNDO", "DESFAZER"], redo: ["REDO", "REFAZER"], fit: ["Z", "ZE", "ZOOM", "EXTENSAO"],
  bg: ["B", "FUNDO"], layers: ["LA", "LAYER"], newlayer: ["LN", "NOVOLAYER"], find: ["FIND", "LOCALIZAR"], ms: ["MS", "MSPACE"], ps: ["PS", "PSPACE"],
  duplayout: ["DL", "DUPLAYOUT", "DUPLICARLAYOUT", "LAYOUT"], tosheet: ["NAFOLHA", "NF"], newvp: ["MV", "MVIEW", "NOVOVP"], vpscale: ["EV", "VPSCALE"], vplock: ["VT", "VPTRAVA", "VPLOCK"], ortho: ["ORTO", "ORTHO"], osnap: ["OSNAP", "OS"], grid: ["GRADE", "GRID"], lwt: ["LWT", "ESP"],
  png: ["PNG"], svg: ["SVG"], plot: ["PLOT", "PLOTAR", "PDF"], plotall: ["PDFTODAS", "PLOTTODAS"], save: ["SAVE", "QSAVE", "SALVAR"], regen: ["RE", "REGEN"], all: ["TODOS", "ALL"],
};
const CMD = {};
for (const [k, list] of Object.entries(ALIASES)) for (const a of list) CMD[a] = k;

function startCmd(name) {
  if (!S.doc) return;
  if (!editableSpace() && name !== "measure") { log("Com o viewport ativo só se ajusta o recorte. Duplo clique fora dele volta ao papel da folha (títulos, notas); o desenho é feito no Model."); return; }
  endCmd();
  S.cmd = CMDS[name]() || null;
  document.querySelectorAll("[data-cmd]").forEach((b) => b.classList.toggle("active", !!S.cmd && b.dataset.cmd === name));
  $("hint").textContent = S.cmd ? "Pontos: clique ou digite x,y · @dx,dy · @dist<ângulo · só a distância. F3 snap · F8 orto · Esc cancela." : "";
  setPrompt(); overlay();
}
function endCmd() {
  S.cmd = null; document.querySelectorAll("[data-cmd]").forEach((b) => b.classList.remove("active")); setPrompt();
  $("hint").textContent = "Clique/janela seleciona (esq→dir dentro, dir→esq cruzando) · Shift+clique tira · arraste o selecionado para mover · botão do meio = pan.";
  overlay();
}
function cancelCmd() { if (S.cmd) log("*Cancelado*"); endCmd(); }

/** entrada de ponto: x,y · @dx,dy · @d<a · d<a · d (distância direta na direção do cursor) */
function parsePoint(s) {
  s = s.replace(/\s+/g, "").replace(/;/g, ",");
  let m; const rel = s.startsWith("@"); if (rel) s = s.slice(1);
  const base = S.cmd && S.cmd.base && S.cmd.base(), ref = rel ? (base || [0, 0]) : [0, 0];
  if ((m = s.match(/^(-?[\d.]+),(-?[\d.]+)$/))) return [ref[0] + +m[1], ref[1] + +m[2]];
  if ((m = s.match(/^(-?[\d.]+)<(-?[\d.]+)$/))) { const a = +m[2] * D2R; return [ref[0] + m[1] * Math.cos(a), ref[1] + m[1] * Math.sin(a)]; }
  if (!rel && base && (m = s.match(/^([\d.]+)$/))) {
    const c = currentPoint(), dx = c[0] - base[0], dy = c[1] - base[1], L = Math.hypot(dx, dy); if (L < 1e-12) return null;
    return [base[0] + +m[1] * dx / L, base[1] + +m[1] * dy / L];
  }
  return null;
}
function execute(raw) {
  const s = raw.trim();
  if (S.ask) { const a = S.ask; S.ask = null; setPrompt(); if (s) a(s); return; }
  if (S.cmd) {
    const c = S.cmd;
    if (c.text && c.text(s, raw)) { setPrompt(); overlay(); return; }
    if (!s) { if (c.enter) c.enter(); else endCmd(); setPrompt(); overlay(); return; }
    const p = c.point && parsePoint(s);
    if (p) { c.point(p); setPrompt(); overlay(); return; }
    if (!CMD[s.toUpperCase().split(/\s+/)[0]]) { log(`Entrada inválida: "${s}"`); return; }
  }
  const [word, ...args] = (s || S.lastCmd).toUpperCase().split(/\s+/);
  if (!word) return;
  const c = CMD[word];
  if (!c) { log(`Comando desconhecido: ${word}`); return; }
  S.lastCmd = s || S.lastCmd; log(`Comando: ${S.lastCmd}`);
  runCommand(c, args);
}
function runCommand(c, args = []) {
  if (CMDS[c]) { startCmd(c); return; }
  switch (c) {
    case "undo": undo(); break;
    case "redo": redo(); break;
    case "fit": fit(); break;
    case "bg": S.bg = S.bg === "dark" ? "light" : "dark"; draw(); break;
    case "layers": setTab("layers"); break;
    case "newlayer": newLayer(args[0]); break;
    case "find": $("find").focus(); break;
    case "ms": { const L = layout(); if (L && L.viewports.length) setVp(vpAt(S.mouse.sx, S.mouse.sy) || L.viewports[0]); break; }
    case "ps": setVp(null); break;
    case "duplayout": duplicateLayout(); break;
    case "tosheet": toSheetMenu({ currentTarget: $("btnToSheet") }); break;
    case "newvp": if (layout()) startNewVp(layout(), S.sel.size ? boundsOf(selItems()) : null); else log("MV: abra a aba da folha onde o viewport vai ficar (ou use Na folha ▾ a partir do Model)."); break;
    case "vplock":
      if (!S.vp) { log("Ative um viewport (duplo clique) antes de VT."); break; }
      S.vp.locked = !S.vp.locked; updateBadge(); updateDirty();
      log(S.vp.locked ? "Viewport travado: zoom e pan voltam a mover a folha." : vpSavable(S.vp) ? "Viewport destravado: zoom e pan reenquadram (EV define a escala). Ao salvar, o novo enquadramento é gravado e o viewport fica travado."
        : "Viewport destravado (girado: o reenquadro não é salvo)."); break;
    case "vpscale": {
      if (!S.vp) { log("Ative um viewport (duplo clique) antes de EV."); break; }
      if (S.vp.locked) { log("Viewport travado: VT destrava antes de mudar a escala."); break; }
      const apply = (txt) => { const n = parseFloat(String(txt).replace(/^1:/, "")); if (!(n > 0) || !S.vp) { log("Escala inválida."); return; } zoomAt(...ap(viewM(view()), S.vp.center), (1 / n) / S.vp.scale); log(`Viewport em 1:${n}`); };
      if (args[0]) apply(args[0]); else { S.ask = apply; $("prompt").textContent = `EV Escala do viewport 1:N <${fmtScale(S.vp.scale)}>:`; }
      break;
    }
    case "ortho": case "osnap": case "grid": case "lwt": toggle(c); break;
    case "png": exportPng(); break;
    case "svg": exportSvg(); break;
    case "plot": plotPdf(); break;
    case "plotall": plotAll(); break;
    case "save": save(); break;
    case "all": selectAll(); break;
    case "regen": S.model.forEach(touch); S.layouts.forEach((l) => l.entities.forEach(touch)); draw(); break;
  }
}
const TGL = { ortho: ["tglOrtho", "ORTO"], osnap: ["tglSnap", "OSNAP"], grid: ["tglGrid", "GRADE"], lwt: ["tglLwt", "Espessuras"] };
function toggle(k) { S[k] = !S[k]; $(TGL[k][0]).classList.toggle("on", S[k]); log(`${TGL[k][1]} ${S[k] ? "ligado" : "desligado"}`); draw(); }
for (const k of Object.keys(TGL)) $(TGL[k][0]).onclick = () => toggle(k);
function selectAll() { if (!editableSpace() || !S.doc) return; setSel([...new Set(work().filter(visibleEnt).map(keyOf).filter(Boolean))]); }

// ------------------------------------------------------------ mouse
cv.addEventListener("wheel", (ev) => { ev.preventDefault(); zoomAt(ev.offsetX, ev.offsetY, ev.deltaY < 0 ? 1.2 : 1 / 1.2); }, { passive: false });
cv.addEventListener("contextmenu", (ev) => ev.preventDefault());
cv.addEventListener("mouseenter", () => { S.mouse.in = true; });
cv.addEventListener("mouseleave", () => { S.mouse.in = false; S.snap = null; overlay(); });

cv.addEventListener("mousedown", (ev) => {
  if (!S.doc) return;
  const sx = ev.offsetX, sy = ev.offsetY;
  if (ev.button === 1) {
    ev.preventDefault();
    const now = performance.now();
    if (now - S.midClick < 350) { S.midClick = 0; fit(); return; }
    S.midClick = now;
  }
  if (ev.button === 1 || (ev.button === 0 && ev.altKey)) { S.drag = { kind: "pan", sx, sy }; return; }
  if (ev.button === 0 && S.pickVp && layout()) { pickVpClick(ap(inv(viewM(view())), [sx, sy])); overlay(); return; }
  if (ev.button === 0 && layout() && !S.vp && S.selVp) { S.selVp = null; showProps(); overlay(); }
  if (ev.button === 2) { if (S.cmd) { const v = $("cmd").value; $("cmd").value = ""; execute(v); } return; } // botão direito = Enter no comando
  const c = S.cmd;
  if (c && !c.selecting) {
    if (c.wantsText && c.wantsText()) return;
    if (c.pick && c.pickAt) { c.pickAt(sx, sy); setPrompt(); overlay(); return; }
    if (c.point) { c.point(currentPoint(ev.shiftKey)); setPrompt(); focusCmd(); overlay(); }
    return;
  }
  // seleção (sem comando, ou etapa "Selecione objetos")
  const items = selItems();
  if (!c && items.length === 1 && items[0].editable) for (const gr of grips(items[0])) {
    const [gx, gy] = toS(gr.p);
    if (Math.abs(gx - sx) <= 6 && Math.abs(gy - sy) <= 6) { S.drag = { kind: "grip", ent: items[0], key: gr.key, ghost: null }; return; }
  }
  const e = hit(sx, sy), k = e && keyOf(e);
  if (e && ev.shiftKey) { setSel([k], "remove"); return; }
  if (e && S.sel.has(k) && !c) { S.drag = { kind: "move", w0: toW(sx, sy), moved: false }; return; }
  if (e) { setSel([k], "add"); return; }
  S.drag = { kind: "box", sx, sy, vp: !c && layout() && !S.vp ? vpAt(sx, sy) : null }; // na folha, clique sem arrastar num viewport o seleciona
});

cv.addEventListener("dblclick", (ev) => {
  if (!S.doc || ev.button !== 0 || S.cmd || S.pickVp || performance.now() - (S.pickVpAt || 0) < 600) return;
  if (layout() && !hit(ev.offsetX, ev.offsetY)) { setVp(vpAt(ev.offsetX, ev.offsetY)); return; }
  const e = hit(ev.offsetX, ev.offsetY);
  if (e && e.insert && e.editable) { setSel([keyOf(e)]); const t = $("propBody").querySelector("input[type=text],textarea"); t && (t.focus(), t.select()); }
});

cv.addEventListener("mousemove", (ev) => {
  const sx = ev.offsetX, sy = ev.offsetY, d = S.drag;
  S.mouse.in = true;
  if (d && d.kind === "pan") { panBy(sx - d.sx, sy - d.sy); d.sx = sx; d.sy = sy; }
  [S.mouse.wx, S.mouse.wy] = toW(sx, sy); S.mouse.sx = sx; S.mouse.sy = sy; S.mouse.shift = ev.shiftKey;
  $("coords").textContent = `x: ${S.mouse.wx.toFixed(3)}  y: ${S.mouse.wy.toFixed(3)}  · ${S.vp ? "model (viewport)" : layout() ? "papel" : "model"}`;
  const wantSnap = (S.cmd && !S.cmd.selecting && !S.cmd.pick) || (d && (d.kind === "grip" || d.kind === "move"));
  S.snap = S.doc && wantSnap ? findSnap(sx, sy) : null;
  if (d && d.kind === "grip") { d.ghost = clone(d.ent); applyGrip(d.ghost, d.key, S.snap ? S.snap.p : [S.mouse.wx, S.mouse.wy]); d.p = S.snap ? S.snap.p : [S.mouse.wx, S.mouse.wy]; }
  else if (d && d.kind === "move") { if (dist(toS(d.w0), [sx, sy]) > 4) d.moved = true; }
  else if (d && d.kind === "box") { if (Math.hypot(sx - d.sx, sy - d.sy) > 4) S.box = { x0: d.sx, y0: d.sy, x1: sx, y1: sy }; }
  overlay();
});

window.addEventListener("mouseup", () => {
  const d = S.drag; S.drag = null;
  if (!d) return;
  if (d.kind === "pan") { if (S.interacting) { clearTimeout(S.idleT); S.interacting = false; } draw(); return; }
  if (d.kind === "grip") { if (d.p) editOne(d.ent, (x) => applyGrip(x, d.key, d.p), "grip"); overlay(); return; }
  if (d.kind === "move") {
    if (d.moved) { const p = S.snap ? S.snap.p : [S.mouse.wx, S.mouse.wy], ch = change(); xformKeys(ch, [...S.sel], T(p[0] - d.w0[0], p[1] - d.w0[1])); commit(ch, "mover"); }
    S.snap = null; overlay(); return;
  }
  if (d.kind === "box") {
    if (S.box) { boxSelect(S.box); S.box = null; }
    else if (!S.cmd) { if (d.vp) { S.sel.clear(); S.selVp = d.vp; updateSelInfo(); showProps(); } else setSel([]); }
    overlay();
  }
});

// ------------------------------------------------------------ teclado
function focusCmd() { if (document.activeElement !== $("cmd")) $("cmd").focus({ preventScroll: true }); }
const typing = () => /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && document.activeElement !== $("cmd");
window.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") closeTabMenu();
  const k = ev.key, cmd = $("cmd"), empty = !cmd.value, low = k.toLowerCase();
  if (ev.ctrlKey && low === "f") { ev.preventDefault(); $("find").focus(); $("find").select(); return; }
  if (ev.ctrlKey && low === "s") { ev.preventDefault(); save(); return; }
  if (k === "F3") { ev.preventDefault(); toggle("osnap"); return; }
  if (k === "F7") { ev.preventDefault(); toggle("grid"); return; }
  if (k === "F8") { ev.preventDefault(); toggle("ortho"); return; }
  if (typing()) return;
  if (k === "Escape" && S.pickVp) { S.pickVp = null; updateBadge(); log("Novo viewport: cancelado."); overlay(); cmd.value = ""; return; }
  if (k === "Escape") { if (S.cmd || S.ask) { S.ask = null; cancelCmd(); } else { setSel([]); S.measure = null; S.find.hits = []; S.find.i = -1; $("findCount").textContent = ""; showProps(); } cmd.value = ""; overlay(); return; }
  if (ev.ctrlKey && low === "z") { ev.preventDefault(); undo(); return; }
  if (ev.ctrlKey && low === "y") { ev.preventDefault(); redo(); return; }
  if (ev.ctrlKey && low === "a" && empty) { ev.preventDefault(); selectAll(); return; }
  if (ev.ctrlKey && low === "c" && S.measure && empty) { ev.preventDefault(); copyMeasure(); return; }
  if (ev.ctrlKey || ev.altKey || ev.metaKey) return;
  const textEntry = S.cmd && S.cmd.wantsText && S.cmd.wantsText();
  if (empty && !S.cmd && !S.ask) {
    if (k === "Delete" && S.selVp && layout() && !S.vp) { deleteVp(); return; }
    if (k === "Delete" && S.sel.size) { runCommand("erase"); return; }
    const arrows = { ArrowLeft: [60, 0], ArrowRight: [-60, 0], ArrowUp: [0, 60], ArrowDown: [0, -60] };
    if (arrows[k]) { ev.preventDefault(); panBy(...arrows[k]); return; }
    if (k === "+" || k === "=") { const [w, h] = cssSize(); zoomAt(w / 2, h / 2, 1.25); return; }
    if (k === "-") { const [w, h] = cssSize(); zoomAt(w / 2, h / 2, 1 / 1.25); return; }
  }
  if (k === "Enter" || (k === " " && !textEntry)) { ev.preventDefault(); const v = cmd.value; cmd.value = ""; execute(v); return; }
  if (k.length === 1 && document.activeElement !== cmd) focusCmd();
});

// ------------------------------------------------------------ localizar texto
function findAll(q) {
  const hits = [], ql = q.toLowerCase(), match = (e) => e.insert && e.type !== "DIM" && visibleEnt(e) && String(e.text).toLowerCase().includes(ql);
  const L = layout();
  if (!L) { for (const e of S.model) if (match(e)) hits.push({ e }); return hits; }
  for (const e of L.entities) if (match(e)) hits.push({ e });
  for (const vp of L.viewports) {
    const fr = new Set(vp.frozen), r = vpRect(vp);
    for (const e of S.model) { if (!match(e) || fr.has(e.layer)) continue; const p = ap(vp.m, e.insert); if (p[0] >= r[0] && p[0] <= r[2] && p[1] >= r[1] && p[1] <= r[3]) hits.push({ e, vp }); }
  }
  return hits;
}
function gotoHit(step) {
  const F = S.find; if (!F.hits.length) return;
  F.i = (F.i + step + F.hits.length) % F.hits.length;
  const h = F.hits[F.i], cs = textCorners(h.e).map((p) => (h.vp ? ap(h.vp.m, p) : p));
  if (S.vp) setVp(null);
  const xs = cs.map((p) => p[0]), ys = cs.map((p) => p[1]);
  const b = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)], pad = Math.max(b[2] - b[0], b[3] - b[1]) * 4;
  const [w, hh] = cssSize(); fitRect([b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad], view(), w, hh, 1);
  $("findCount").textContent = `${F.i + 1}/${F.hits.length}`; draw();
}
$("find").addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") { ev.target.blur(); return; }
  if (ev.key !== "Enter" || !S.doc) return;
  ev.preventDefault();
  const q = ev.target.value.trim(); if (!q) return;
  if (q !== S.find.q || !S.find.hits.length) {
    S.find = { q, hits: findAll(q), i: -1 };
    if (!S.find.hits.length) { $("findCount").textContent = "0"; log(`"${q}" não encontrado (layers ocultos não entram).`); overlay(); return; }
  }
  gotoHit(ev.shiftKey ? -1 : 1);
});

// ------------------------------------------------------------ exportar, plotar, extrair
function download(href, name) { const a = el("a", { href, download: name }); document.body.append(a); a.click(); a.remove(); }
const stem = () => (S.doc ? S.doc.filename.replace(/\.[^.]+$/, "") : "cadx") + (S.space === "Model" ? "" : "_" + S.space);
function exportPng() {
  if (!S.doc) return;
  const [w, h] = cssSize(), f = 2, off = el("canvas", { width: w * f, height: h * f });
  g = off.getContext("2d"); g._scale = f;
  try { renderScene(w, h); } finally { g = screenCtx; }
  off.toBlob((b) => { download(URL.createObjectURL(b), stem() + ".png"); log("PNG exportado."); });
}
function exportSvg() {
  if (!S.doc) return;
  const [w, h] = cssSize(), C = BG[S.bg], V = viewM(view()), L = layout();
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const mat = (M) => `matrix(${M.map((v) => +v.toFixed(9)).join(" ")})`, n = (v) => +(+v).toFixed(6);
  const txt = (e, c) => `<g transform="translate(${n(e.insert[0])} ${n(e.insert[1])}) rotate(${n(e.rotation || 0)}) scale(${n((e.mx ? -1 : 1) * (e.wf || 1) * e.height / 100)} ${n(-(e.my ? -1 : 1) * e.height / 100)})" fill="${c}">` +
    textLayout(e).items.map((it) => `<text x="${n(it.x * 100 / (e.wf || 1))}" y="${n(-it.y * 100)}">${esc(it.t)}</text>`).join("") + "</g>";
  const pathD = (e) => {
    switch (e.type) {
      case "LINE": return `M${n(e.start[0])} ${n(e.start[1])}L${n(e.end[0])} ${n(e.end[1])}`;
      case "LWPOLYLINE": {
        let s = `M${n(e.points[0][0])} ${n(e.points[0][1])}`;
        for (const [a, b, bl] of plSegs(e)) {
          if (Math.abs(bl) < 1e-9) s += `L${n(b[0])} ${n(b[1])}`;
          else { const k = bulgeArc(a, b, bl); s += `A${n(k.r)} ${n(k.r)} 0 ${Math.abs(4 * Math.atan(bl)) > Math.PI ? 1 : 0} ${bl > 0 ? 1 : 0} ${n(b[0])} ${n(b[1])}`; }
        }
        return s;
      }
      case "ARC": { const P = pts(e)[0], a = P[0], b = P[P.length - 1], sp = (((e.end_angle - e.start_angle) % 360) + 360) % 360; return `M${n(a[0])} ${n(a[1])}A${n(e.radius)} ${n(e.radius)} 0 ${sp > 180 ? 1 : 0} 1 ${n(b[0])} ${n(b[1])}`; }
      case "DIM": return dimGeom(e).lines.map(([a, b]) => `M${n(a[0])} ${n(a[1])}L${n(b[0])} ${n(b[1])}`).join("");
      default: return e.polys.map((pl) => "M" + pl.map((p) => `${n(p[0])} ${n(p[1])}`).join("L")).join("");
    }
  };
  const svgEnt = (e, k, frozen, ltf, clipW) => {
    if (!S.layerOn.has(e.layer) || e.hidden || (frozen && frozen.has(e.layer))) return "";
    const b = bbox(e); if (b && (b[2] < clipW[0] || b[0] > clipW[2] || b[3] < clipW[1] || b[1] > clipW[3])) return "";
    const c = col(e.color), dash = dashFor(e, k, ltf), da = dash ? ` stroke-dasharray="${dash.map(n).join(" ")}"` : "";
    const sw = S.lwt && e.lw ? ` style="stroke-width:${Math.max(1, e.lw / 100 * 3)}px"` : "";
    if (e.type === "POINT") return `<circle cx="${n(e.p[0])}" cy="${n(e.p[1])}" r="${n(1.5 / k)}" fill="${c}"/>`;
    if (e.type === "CIRCLE") return `<circle cx="${n(e.center[0])}" cy="${n(e.center[1])}" r="${n(e.radius)}" stroke="${c}" fill="none"${da}${sw}/>`;
    if (e.insert && e.type !== "DIM") return txt(e, c);
    if (e.fill) return `<path d="${pathD(e)}" fill="${c}" fill-rule="evenodd" ${e.tint ? 'fill-opacity=".25" ' : ""}stroke="none"/>`;
    return `<path d="${pathD(e)}" stroke="${c}" fill="none"${da}${sw}/>` + (e.type === "DIM" ? txt(dimGeom(e).text, c) : "");
  };
  const group = (list, M, frozen, ltf, clipW) => `<g transform="${mat(M)}">` + list.map((e) => svgEnt(e, scaleOf(M), frozen, ltf, clipW)).join("") + "</g>";
  let body = "", defs = "";
  if (!L) body = group(S.model, V, null, 1, worldRect(V, 0, 0, w, h));
  else {
    if (L.sheet) { const [x0, y0, x1, y1] = L.sheet; body += `<g transform="${mat(V)}"><rect x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}" fill="${C.paper}"/></g>`; }
    L.viewports.forEach((vp, i) => {
      const [x0, y0, x1, y1] = vpRect(vp), I = inv(vp.m), cs = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]].map((p) => ap(I, p));
      const clipW = [Math.min(...cs.map((p) => p[0])), Math.min(...cs.map((p) => p[1])), Math.max(...cs.map((p) => p[0])), Math.max(...cs.map((p) => p[1]))];
      defs += `<clipPath id="vp${i}"><rect transform="${mat(V)}" x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}"/></clipPath>`;
      body += `<g clip-path="url(#vp${i})">` + group(S.model, mul(V, vp.m), new Set(vp.frozen), S.doc.psltscale ? 1 / vp.scale : 1, clipW) + "</g>";
      if (S.layerOn.has(vp.layer)) body += `<g transform="${mat(V)}"><rect x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}" fill="none" stroke="${col(vp.color || "#ffffff")}"/></g>`;
    });
    body += group(L.entities, V, null, 1, worldRect(V, 0, 0, w, h));
  }
  const svg = `<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}">` +
    `<style>*{vector-effect:non-scaling-stroke;stroke-width:1px}text{font:100px Arial;stroke:none}</style><defs>${defs}</defs>` +
    `<rect width="100%" height="100%" fill="${L ? C.page : C.bg}"/>${body}</svg>`;
  download(URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" })), stem() + ".svg"); log("SVG exportado.");
}
async function plotAll() {
  if (!S.doc) return;
  if (!S.layouts.length) { alert("Este desenho não tem folhas (layouts)."); return; }
  if (dirtyCount() && !confirm("Há alterações não salvas (inclusive folhas novas ou excluídas). O PDF usa o último estado salvo/aberto. Continuar?")) return;
  log("Plotando todas as folhas em PDF…");
  try { await api.plotAll(); status("PDF de todas as folhas gerado."); } catch (e) { status("Erro: " + e.message); alert(e.message); }
}
async function plotPdf() {
  if (!S.doc) return;
  if (S.sheets.some((o) => o.name === S.space)) { alert(`O layout ${S.space} ainda não foi salvo. Salve antes de plotar.`); return; }
  if (dirtyCount() && !confirm("Há alterações não salvas. A plotagem usa o último estado salvo/aberto. Continuar?")) return;
  log(`Plotando ${S.space} em PDF…`);
  try { await api.plot(S.space); status(`PDF de ${S.space} gerado.`); } catch (e) { status("Erro: " + e.message); alert(e.message); }
}
$("extract").onchange = async (ev) => {
  const k = ev.target.value; ev.target.value = ""; if (!k || !S.doc) return;
  if (dirtyCount()) log("Aviso: a extração usa o último estado salvo/aberto.");
  try { await api.extract(k); } catch (e) { status("Erro: " + e.message); alert(e.message); }
};

// ------------------------------------------------------------ botões
document.querySelectorAll("[data-cmd]").forEach((b) => (b.onclick = () => { if (S.cmd && S.cmd.name === b.dataset.cmd) cancelCmd(); else startCmd(b.dataset.cmd); }));
$("btnUndo").onclick = undo;
$("btnRedo").onclick = redo;
$("btnFit").onclick = fit;
$("btnToSheet").onclick = toSheetMenu;
$("btnBg").onclick = () => runCommand("bg");
$("btnZoomIn").onclick = () => { const [w, h] = cssSize(); zoomAt(w / 2, h / 2, 1.25); };
$("btnZoomOut").onclick = () => { const [w, h] = cssSize(); zoomAt(w / 2, h / 2, 1 / 1.25); };
$("btnPng").onclick = exportPng;
$("btnSvg").onclick = exportSvg;
$("btnPlot").onclick = pdfMenu;

// ------------------------------------------------------------ motor: servidor local (FastAPI) ou navegador (Pyodide)
// Com o servidor local (iniciar.bat) as operações vão para /api. Sem ele (hospedagem estática, ex. araxaeletrica.com.br/cad)
// o mesmo motor Python roda no navegador, num Web Worker: o arquivo não sai do computador do usuário.
const API = { web: false, ready: false, dwg: true, worker: null, seq: 0, wait: new Map() };
const CDN = { jspdf: "https://cdn.jsdelivr.net/npm/jspdf@4.2.1/+esm", svg2pdf: "https://cdn.jsdelivr.net/npm/svg2pdf.js@2.9.0/+esm" };
function eng(fn, ...args) {
  if (!API.worker) {
    API.worker = new Worker("engine/worker.js", { type: "module" });
    API.worker.onmessage = (ev) => {
      const { id, ok, result, error } = ev.data, p = API.wait.get(id); if (!p) return;
      API.wait.delete(id); ok ? p[0](result) : p[1](new Error(error));
    };
    API.worker.onerror = (ev) => { for (const [, p] of API.wait) p[1](new Error("Falha no motor: " + (ev.message || "veja o console"))); API.wait.clear(); };
  }
  const id = ++API.seq;
  return new Promise((res, rej) => { API.wait.set(id, [res, rej]); API.worker.postMessage({ id, fn, args }); });
}
async function apiJson(r) { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.detail || r.statusText); return j; }
function downloadBlob(blob, name) { const u = URL.createObjectURL(blob); download(u, name); setTimeout(() => URL.revokeObjectURL(u), 60000); }
function b64Blob(b64) { const s = atob(b64), a = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i); return new Blob([a], { type: "application/octet-stream" }); }
/** uma ou mais páginas (SVG da folha) → um PDF; `next()` devolve a próxima página ou null */
async function svgToPdf(j, next) {
  status("Gerando PDF…");
  const [{ jsPDF }, { svg2pdf }] = await Promise.all([import(CDN.jspdf), import(CDN.svg2pdf)]);
  let pdf = null, n = 0;
  for (let pg = j; pg; pg = next ? await next() : null) {
    const or = pg.w > pg.h ? "landscape" : "portrait";
    if (!pdf) pdf = new jsPDF({ unit: "mm", format: [pg.w, pg.h], orientation: or }); else pdf.addPage([pg.w, pg.h], or);
    const svg = new DOMParser().parseFromString(pg.svg, "image/svg+xml").documentElement;
    const host = el("div", { style: "position:absolute;left:-99999px;top:0;width:0;height:0;overflow:hidden" }); host.append(svg); document.body.append(host);
    try { await svg2pdf(svg, pdf, { x: 0, y: 0, width: pg.w, height: pg.h }); } finally { host.remove(); }
    status(`Gerando PDF… página ${++n}`);
  }
  downloadBlob(pdf.output("blob"), j.file);
}
const api = {
  async open(f) {
    if (!API.web) { const fd = new FormData(); fd.append("file", f); return apiJson(await fetch("api/open", { method: "POST", body: fd })); }
    if (/\.dwg$/i.test(f.name) && !API.dwg) throw new Error("A versão web abre arquivos DXF. No AutoCAD: Salvar como → DXF. Para DWG direto, use a versão local do CADX.");
    const j = JSON.parse(await eng("open", f.name, await f.arrayBuffer()));
    API.ready = true; return j;
  },
  async save(body) {
    if (API.web) { const j = JSON.parse(await eng("save", JSON.stringify(body))); downloadBlob(b64Blob(j.b64), j.file); return j; }
    const j = await apiJson(await fetch(`api/save/${S.doc.session}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }));
    download(`api/download/${S.doc.session}`, j.file); return j;
  },
  async importModel(f, fmt) {
    if (API.web) {
      if (/\.dwg$/i.test(f.name) && !API.dwg) throw new Error("A versão web importa DXF. No AutoCAD: Salvar como → DXF.");
      const j = JSON.parse(await eng("import", f.name, await f.arrayBuffer(), fmt)); downloadBlob(b64Blob(j.b64), j.file); return j;
    }
    const fd = new FormData(); fd.append("file", f);
    const j = await apiJson(await fetch(`api/import/${S.doc.session}?format=${fmt}`, { method: "POST", body: fd }));
    download(`api/download/${S.doc.session}`, j.file); return j;
  },
  async plot(layout) {
    if (!API.web) { download(`api/plot/${S.doc.session}?layout=${encodeURIComponent(layout)}`, ""); return; }
    await svgToPdf(JSON.parse(await eng("plot", layout, true)));
  },
  async plotAll() {
    if (!API.web) { download(`api/plot_all/${S.doc.session}`, ""); return; }
    const { names, file } = JSON.parse(await eng("sheets"));
    let i = 0;
    const page = async () => (i < names.length ? JSON.parse(await eng("plot", names[i++], true)) : null);
    const first = await page(); first.file = file;
    await svgToPdf(first, page);
  },
  async extract(kind) {
    if (!API.web) { download(`api/extract/${S.doc.session}?kind=${kind}`, ""); return; }
    const j = JSON.parse(await eng("extract", kind));
    downloadBlob(new Blob([j.csv], { type: "text/csv;charset=utf-8" }), j.file);
  },
  close() {
    if (!S.doc) return;
    if (API.web) eng("close").catch(() => {});
    else fetch(`api/session/${S.doc.session}`, { method: "DELETE", keepalive: true }).catch(() => {});
  },
};
function noDwg() {
  $("fmt").value = "dxf"; $("fmt").querySelector('option[value="dwg"]').disabled = true;
}
async function startEngine() {
  try {
    const j = await (await fetch("api/status", { cache: "no-store" })).json();
    API.ready = true; API.dwg = !!j.dwg;
    if (!j.dwg) { noDwg(); status("Conversor DWG ausente: abre/salva só DXF (veja README)."); }
    return;
  } catch { /* sem servidor: versão web */ }
  API.web = true; API.dwg = false; noDwg(); $("file").accept = ".dxf";
  document.body.classList.add("web");
  status("Carregando o motor do CADX no navegador…");
  try {
    const st = await eng("status");
    API.ready = true; API.dwg = !!st.dwg;
    status("Pronto. Versão web: o desenho é processado no seu navegador e não é enviado a nenhum servidor. Formato: DXF.");
  } catch (e) { status("Erro ao carregar o motor: " + e.message); }
}

// ------------------------------------------------------------ abrir / salvar
function load(data, keepView) {
  const prevVp = S.vp && S.vp.handle, prevLayer = $("layer").value;
  S.doc = data; S.model = data.entities; S.layouts = data.layouts || []; S.undo = []; S.redo = []; S.ops = []; S.newLayers = []; S.sheets = []; S.dels = []; S.logo = null; S.newVps = []; S.pickVp = null; S.vpDels = []; S.selVp = null; S._th = {};
  for (const L of S.layouts) for (const f of L.fields || []) f.v0 = f.value;
  S.layoutSig = S.layouts.map((l) => l.name).join("|");
  S.vpBase = new Map(S.layouts.flatMap((L) => L.viewports.map((vp) => [vp, JSON.stringify(vp.m)])));
  S.sel.clear(); S.newId = 1;
  S.baseline = new Map(S.model.filter((e) => e.editable).map((e) => [e.handle, snapshot(e)]));
  for (const L of S.layouts) L._base = new Map(L.entities.filter((e) => e.editable).map((e) => [e.handle, snapshot(e)]));
  if (!keepView) {
    S.layerOn = new Set(data.layers.filter((l) => l.visible).map((l) => l.name));
    S.views = {}; S.space = "Model"; S.find = { q: "", hits: [], i: -1 }; S.measure = null; $("findCount").textContent = "";
    const hs = S.model.filter((e) => e.insert && e.editable).map((e) => e.height).sort((a, b) => a - b);
    if (hs.length) S.textH = hs[Math.floor(hs.length / 2)];
  } else for (const l of data.layers) if (!S.knownLayers.has(l.name)) S.layerOn.add(l.name);
  S.knownLayers = new Set(data.layers.map((l) => l.name));
  if (!S.layouts.some((l) => l.name === S.space)) S.space = "Model";
  S.vp = prevVp && layout() ? layout().viewports.find((v) => v.handle === prevVp) || null : null;
  $("layer").innerHTML = "";
  const curName = keepView && prevLayer && S.knownLayers.has(prevLayer) ? prevLayer : data.current_layer;
  $("layer").add(new Option(curName, curName));
  for (const id of ["btnSave", "btnPlot", "extract"]) $(id).disabled = false;
  rebuildIndex(); refreshLayers(); renderInfo(); renderSpaces(); renderStamp(); updateDirty(); showProps(); updateSelInfo(); updateBadge(); endCmd();
  if (!keepView) fit(); else draw();
}
function closeSession() { api.close(); }
window.addEventListener("pagehide", closeSession);

$("file").onchange = async (ev) => {
  const f = ev.target.files[0]; if (!f) return;
  if (S.doc && dirtyCount() && !confirm("Há alterações não salvas no desenho atual. Abrir outro mesmo assim?")) { ev.target.value = ""; return; }
  status(API.web && !API.ready ? `Carregando o motor e abrindo ${f.name}…` : `Abrindo ${f.name}…`);
  try {
    const t0 = performance.now();
    if (!API.web) closeSession(); // no navegador, abrir já substitui o desenho anterior
    const j = await api.open(f);
    load(j, false); status(`${j.filename} aberto.`);
    log(`${j.filename}: ${j.entities.length} itens no model, ${j.layouts.length} layout(s), ${((performance.now() - t0) / 1000).toFixed(1)} s.`);
  } catch (e) { status("Erro: " + e.message); alert(e.message); }
  ev.target.value = "";
};
async function save() {
  if (!S.doc) return;
  const ch = diff(), fmtSel = $("fmt").value;
  status("Salvando…");
  try {
    const j = await api.save({ ...ch, format: fmtSel });
    load({ ...j.drawing, session: S.doc.session, filename: S.doc.filename }, true);
    const st = j.stats;
    status(`Salvo ${j.file} — ${st.update} editadas, ${st.add} novas, ${st.delete} apagadas, ${st.ops} operações${st.sheets ? `, ${st.sheets} layout(s) novo(s)` : ""}${st.views ? `, ${st.views} viewport(s) reenquadrado(s)` : ""}${st.attribs ? `, ${st.attribs} campo(s) do carimbo` : ""}${st.logo ? ", logo do cliente" : ""}${st.deletes ? `, ${st.deletes} layout(s) excluído(s)` : ""}${st.skipped.length ? `, ${st.skipped.length} ignoradas` : ""}.`);
    if (st.skipped.length) log("Ignorados: " + st.skipped.join(", "));
  } catch (e) { status("Erro: " + e.message); alert(e.message); }
}
$("btnSave").onclick = save;
function status(t) { const s = $("status"); s.textContent = t; s.title = t; }

startEngine();
new ResizeObserver(resize).observe($("stage"));
resize(); endCmd();
