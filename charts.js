/* ===================================================================
 * G01 Charts —— 手写 Canvas 2D 交互式图表库 v2
 *
 * 特性：
 *   · 滚轮缩放（以光标为锚点）、拖拽平移、双击复位
 *   · 十字光标 + 悬浮提示（自动避让窗口边界）
 *   · 多序列叠加（实线 / 虚线 / 面积渐变 / 标记点）
 *   · 副图联动（共享 X 轴）
 *   · 坐标轴标签智能布局：不重叠、不裁切、按像素密度自适应
 *   · 高 DPI 适配、响应式尺寸、大数组降采样
 *
 * 无任何第三方依赖。
 * =================================================================== */

(function (global) {
  'use strict';

  const FONT = '-apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif';
  const MONO = 'ui-monospace, "SFMono-Regular", Consolas, monospace';

  /* 图表配色（深色主题）
   * Canvas 不认 CSS 变量，只能在这里写死一份，与 style.css 的 :root 保持同步。
   * 网格线刻意压得很暗：深底上网格一重就会盖过数据本身。 */
  const C = {
    grid: '#1a2233',
    axis: '#26314a',
    tick: '#7d8aa5',
    tickWeak: '#5c6780',
    ink: '#e8eef8',
    muted: '#6a7590',
    axisTitle: '#8d9ab3',   // 轴标题：比刻度略亮，便于识别
  };

  /* 语义色：涨红跌绿（国内惯例），深底上整体提亮一档 */
  const SEM = {
    up:   '#f0525c',
    down: '#2fbf8f',
    accent: '#34a48c',      // 主强调（策略净值）
    accent2: '#3dbfa3',     // 强调亮档（渐变起点）
    blue: '#3b6fd4',        // 辅助（基准 / 高亮线）
    bench: '#7d8aa5',       // 基准曲线：灰蓝，不抢主曲线
    refLine: '#3a465e',     // 参考线（净值 1.0 / 零轴）
    amber: '#e0a437',
  };

  const DPR = () => Math.max(1, Math.min(3, window.devicePixelRatio || 1));

  /* ---------------------------------------------------------------- 工具 */
  function lerp(a, b, t) { return a + (b - a) * t; }

  function niceTicks(min, max, count) {
    if (!isFinite(min) || !isFinite(max) || min === max) return [min];

    function build(step) {
      const start = Math.ceil(min / step) * step;
      const out = [];
      for (let v = start; v <= max + step * 1e-6; v += step) {
        out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
      }
      return out;
    }

    // 只用 1 / 2 / 2.5 / 5 × 10^n 这类「整」步长，避免出现 -8%、-23% 这种刻度
    function pickStep(target) {
      const mag = Math.pow(10, Math.floor(Math.log10(target)));
      const norm = target / mag;
      let s;
      if (norm <= 1) s = 1;
      else if (norm <= 1.5) s = 1.5;
      else if (norm <= 2) s = 2;
      else if (norm <= 2.5) s = 2.5;
      else if (norm <= 3) s = 3;
      else if (norm <= 4) s = 4;
      else if (norm <= 5) s = 5;
      else s = 10;
      return s * mag;
    }

    const span = max - min;
    let step = pickStep(span / Math.max(1, count));
    let ticks = build(step);

    // 太少就换更细的整步长；太多就换更粗的
    for (let k = 0; k < 3; k++) {
      if (ticks.length >= count * 0.8 || ticks.length >= count + 1) break;
      const finer = pickStep(step / 1.6);
      if (finer === step) break;
      step = finer;
      ticks = build(step);
    }
    for (let k = 0; k < 2; k++) {
      if (ticks.length <= count + 2) break;
      const coarser = pickStep(step * 1.6);
      if (coarser === step) break;
      step = coarser;
      ticks = build(step);
    }
    return ticks;
  }

  function fmtNum(v, digits) {
    if (v === null || v === undefined || !isFinite(v)) return '—';
    return v.toFixed(digits === undefined ? 2 : digits);
  }

  function fmtPct(v, digits) {
    if (v === null || v === undefined || !isFinite(v)) return '—';
    const s = v >= 0 ? '+' : '';
    return s + (v * 100).toFixed(digits === undefined ? 2 : digits) + '%';
  }

  function isDateStr(s) {
    return typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s);
  }
  function shortDate(s) {
    return isDateStr(s) ? s.slice(2) : s;
  }

  /* ---------------------------------------------------------------- 基类 */
  class Chart {
    constructor(container, opts) {
      this.el = typeof container === 'string'
        ? document.querySelector(container) : container;
      if (!this.el) throw new Error('container not found');

      this.opts = Object.assign({
        padding: { l: 58, r: 20, t: 16, b: 30 },
        height: 300,
        yFormat: (v) => fmtNum(v, 2),
        xFormat: (v) => v,
        showCrosshair: true,
        yZeroLine: false,
        minSpan: 8,
        xLabelGap: 96,        // X 轴相邻标签的最小像素间距
        yTickHeight: 54,      // 每多少个像素放一个 Y 刻度
        endLabelPad: 6,       // 首尾标签是否额外内缩，避免裁切
      }, opts || {});

      this.series = [];
      this.markers = [];
      this.bands = [];
      this.hlines = [];

      this.view = { start: 0, end: 1 };
      this.hover = null;

      this._initCanvas();
      this._bindEvents();
    }

    _initCanvas() {
      const wrap = document.createElement('div');
      wrap.className = 'chart-wrap';
      wrap.style.position = 'relative';
      wrap.style.width = '100%';

      this.canvas = document.createElement('canvas');
      this.canvas.style.display = 'block';
      this.canvas.style.width = '100%';
      this.canvas.style.cursor = 'crosshair';
      wrap.appendChild(this.canvas);

      this.tip = document.createElement('div');
      this.tip.className = 'chart-tip';
      this.tip.style.display = 'none';
      wrap.appendChild(this.tip);

      this.el.innerHTML = '';
      this.el.appendChild(wrap);
      this.wrap = wrap;

      this._resize();
    }

    _resize() {
      const dpr = DPR();
      const w = Math.max(120, this.wrap.clientWidth || 800);
      const h = this.opts.height;
      this.canvas.width = Math.round(w * dpr);
      this.canvas.height = Math.round(h * dpr);
      this.canvas.style.height = h + 'px';
      this.ctx = this.canvas.getContext('2d');
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.W = w;
      this.H = h;
      this.draw();
    }

    _bindEvents() {
      let dragging = false;
      let dragX = 0;
      let dragStart = null;

      try {
        new ResizeObserver(() => this._resize()).observe(this.wrap);
      } catch (e) { /* 老浏览器忽略 */ }

      this.canvas.addEventListener('wheel', (e) => {
        if (!this._hasData()) return;
        e.preventDefault();
        const rect = this.canvas.getBoundingClientRect();
        const mx = e.clientX - rect.left;
        const plot = this._plot();
        const rel = Math.max(0, Math.min(1, (mx - plot.x) / Math.max(1, plot.w)));
        const span = this.view.end - this.view.start;
        const delta = e.deltaY > 0 ? 1.18 : 1 / 1.18;
        const newSpan = Math.max(
          this.opts.minSpan / Math.max(1, this._n()),
          Math.min(1, span * delta)
        );
        const anchor = this.view.start + span * rel;
        let s = anchor - newSpan * rel;
        let t = s + newSpan;
        if (s < 0) { s = 0; t = newSpan; }
        if (t > 1) { t = 1; s = 1 - newSpan; }
        this.view.start = Math.max(0, s);
        this.view.end = Math.min(1, t);
        this.draw();
      }, { passive: false });

      this.canvas.addEventListener('mousedown', (e) => {
        if (!this._hasData()) return;
        dragging = true;
        dragX = e.clientX;
        dragStart = { s: this.view.start, e: this.view.end };
        this.canvas.style.cursor = 'grabbing';
      });

      window.addEventListener('mousemove', (e) => {
        const rect = this.canvas.getBoundingClientRect();
        const inside = e.clientX >= rect.left && e.clientX <= rect.right
          && e.clientY >= rect.top && e.clientY <= rect.bottom;

        if (dragging) {
          const plot = this._plot();
          const span = dragStart.e - dragStart.s;
          const dx = (e.clientX - dragX) / Math.max(1, plot.w);
          let s = dragStart.s - dx * span;
          let t = dragStart.e - dx * span;
          if (s < 0) { s = 0; t = span; }
          if (t > 1) { t = 1; s = 1 - span; }
          this.view.start = s;
          this.view.end = t;
          this.draw();
          return;
        }

        if (inside && this.opts.showCrosshair) {
          this.hover = { x: e.clientX - rect.left, y: e.clientY - rect.top,
                         cx: e.clientX, cy: e.clientY };
          this.draw();
        } else if (this.hover) {
          this.hover = null;
          this._hideTip();
          this.draw();
        }
      });

      window.addEventListener('mouseup', () => {
        if (dragging) {
          dragging = false;
          this.canvas.style.cursor = 'crosshair';
        }
      });

      this.canvas.addEventListener('dblclick', () => {
        this.view = { start: 0, end: 1 };
        this.draw();
      });

      this.canvas.addEventListener('mouseleave', () => {
        this.hover = null;
        this._hideTip();
        this.draw();
      });
    }

    _hasData() { return this.series.length > 0 && this._n() > 1; }
    _n() {
      let n = 0;
      for (const s of this.series) n = Math.max(n, s.data ? s.data.length : 0);
      return n;
    }
    _plot() {
      const p = this._plotPadding();
      const w = Math.max(10, this.W - p.l - p.r);
      const h = Math.max(10, this.H - p.t - p.b);
      return { x: p.l, y: p.t, w, h, x2: p.l + w, y2: p.t + h };
    }

    /* 计算实际内边距：若设置了轴标题，则为标题额外留出空间。
       否则标题会压住刻度标签或跑出画布。 */
    _plotPadding() {
      const p = Object.assign({}, this.opts.padding);
      if (this.opts.xTitle) {
        // 横轴标题放在刻度标签下面，需多 18px
        p.b = (p.b || 30) + (this.opts.xTitleGap || 18);
      }
      if (this.opts.yTitle) {
        // 纵轴标题竖排在左侧，需多 16px
        p.l = (p.l || 58) + (this.opts.yTitleGap || 16);
      }
      return p;
    }

    /* 绘制轴标题：横轴居中在底部，纵轴竖排在左侧 */
    _drawAxisTitles(ctx, plot) {
      const xT = this.opts.xTitle;
      const yT = this.opts.yTitle;
      if (!xT && !yT) return;

      ctx.save();
      ctx.fillStyle = C.axisTitle || '#7a8f9c';
      ctx.font = '11px ' + FONT;

      if (xT) {
        ctx.textAlign = 'center';
        ctx.textBaseline = 'bottom';
        ctx.fillText(xT, plot.x + plot.w / 2, this.H - 4);
      }
      if (yT) {
        // 竖排：旋转 90°，放在最左侧
        ctx.translate(12, plot.y + plot.h / 2);
        ctx.rotate(-Math.PI / 2);
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        ctx.fillText(yT, 0, 0);
      }
      ctx.restore();
    }

    /* ---- 数据 → 坐标 */
    _visibleRange() {
      const n = this._n();
      const i0 = Math.max(0, Math.floor(this.view.start * (n - 1)));
      const i1 = Math.min(n - 1, Math.ceil(this.view.end * (n - 1)));
      return { i0, i1, count: i1 - i0 + 1 };
    }

    _yBounds() {
      const { i0, i1 } = this._visibleRange();
      let lo = Infinity, hi = -Infinity;
      for (const s of this.series) {
        if (s.noScale || !s.data) continue;
        const d = s.data;
        for (let i = i0; i <= i1 && i < d.length; i++) {
          const v = d[i].y;
          if (v === null || v === undefined || !isFinite(v)) continue;
          if (v < lo) lo = v;
          if (v > hi) hi = v;
        }
      }
      if (!isFinite(lo)) { lo = 0; hi = 1; }
      if (lo === hi) { lo -= 0.5; hi += 0.5; }
      const pad = (hi - lo) * (this.opts.yPad === undefined ? 0.08 : this.opts.yPad);
      return { lo: lo - pad, hi: hi + pad };
    }

    _xOf(i, plot, rng) {
      const idx = rng.i1 - rng.i0;
      if (idx <= 0) return plot.x + plot.w / 2;
      return plot.x + ((i - rng.i0) / idx) * plot.w;
    }

    _yOf(v, plot, b) {
      return plot.y + (1 - (v - b.lo) / (b.hi - b.lo)) * plot.h;
    }

    _idxAt(mx, plot, rng) {
      const t = (mx - plot.x) / Math.max(1, plot.w);
      const n = this._n();
      const i = Math.round(rng.i0 + t * (rng.i1 - rng.i0));
      return Math.max(0, Math.min(n - 1, i));
    }

    /* ---- 公共 API */
    setSeries(list) {
      this.series = (list || []).map(s => Object.assign({ color: SEM.accent, width: 2 }, s));
      this.draw();
      return this;
    }
    setMarkers(list) { this.markers = list || []; this.draw(); return this; }
    setBands(list) { this.bands = list || []; this.draw(); return this; }
    setHLines(list) { this.hlines = list || []; this.draw(); return this; }
    resetZoom() { this.view = { start: 0, end: 1 }; this.draw(); return this; }

    /* ---- 绘制 */
    draw() {
      if (!this.ctx) return;
      const ctx = this.ctx;
      const plot = this._plot();
      ctx.clearRect(0, 0, this.W, this.H);

      if (!this._hasData()) {
        ctx.fillStyle = C.muted;
        ctx.font = '13px ' + FONT;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText('暂无数据', this.W / 2, this.H / 2);
        return;
      }

      const rng = this._visibleRange();
      const b = this._yBounds();

      this._drawBands(ctx, plot, rng, b);
      this._drawGrid(ctx, plot, b);
      this._drawHLines(ctx, plot, b);
      this._drawSeries(ctx, plot, rng, b);
      this._drawMarkers(ctx, plot, rng, b);
      this._drawXLabels(ctx, plot, rng);
      // 轴标题最后画，避免被网格线或柱体覆盖
      this._drawAxisTitles(ctx, plot);
      if (this.hover) this._drawCrosshair(ctx, plot, rng, b);
    }

    /* Y 刻度数量：按绘图区高度自适应，避免矮图挤成一团 */
    _yTicks(plot, b) {
      if (Array.isArray(this.opts.yTicks)) return this.opts.yTicks;
      const n = Math.max(2, Math.min(7, Math.round(plot.h / this.opts.yTickHeight)));
      return niceTicks(b.lo, b.hi, n);
    }

    _drawGrid(ctx, plot, b) {
      ctx.font = '11px ' + FONT;
      ctx.textBaseline = 'middle';

      const ticks = this._yTicks(plot, b);
      const seen = new Set();
      for (const v of ticks) {
        const y = this._yOf(v, plot, b);
        if (y < plot.y - 1 || y > plot.y2 + 1) continue;

        // 网格线：极浅实线
        ctx.strokeStyle = C.grid;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(plot.x, Math.round(y) + 0.5);
        ctx.lineTo(plot.x2, Math.round(y) + 0.5);
        ctx.stroke();

        // 刻度文字
        const label = this.opts.yFormat(v);
        if (seen.has(label)) continue;
        seen.add(label);
        ctx.fillStyle = C.tick;
        ctx.textAlign = 'right';
        ctx.fillText(label, plot.x - 9, y);
      }

      // 零线
      if ((this.opts.yZeroLine || true) && b.lo < 0 && b.hi > 0) {
        const y = this._yOf(0, plot, b);
        ctx.strokeStyle = SEM.refLine;
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(plot.x, Math.round(y) + 0.5);
        ctx.lineTo(plot.x2, Math.round(y) + 0.5);
        ctx.stroke();
        ctx.setLineDash([]);
      }

      // 边框：只画底边，其余用网格代替，更轻
      ctx.strokeStyle = C.axis;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(plot.x, plot.y2 + 0.5);
      ctx.lineTo(plot.x2, plot.y2 + 0.5);
      ctx.stroke();
    }

    _drawBands(ctx, plot, rng, b) {
      if (!this.bands.length) return;
      const span = Math.max(1, rng.i1 - rng.i0);
      for (const band of this.bands) {
        const tx1 = (band.x1 - rng.i0) / span;
        const tx2 = (band.x2 - rng.i0) / span;
        const px1 = plot.x + Math.max(-0.02, tx1) * plot.w;
        const px2 = plot.x + Math.min(1.02, tx2) * plot.w;
        if (px2 < plot.x || px1 > plot.x2) continue;
        const x1 = Math.max(plot.x, px1);
        const x2 = Math.min(plot.x2, px2);
        ctx.fillStyle = band.color || 'rgba(52,164,140,0.10)';
        ctx.fillRect(x1, plot.y, Math.max(0, x2 - x1), plot.h);
      }
    }

    _drawHLines(ctx, plot, b) {
      if (!this.hlines.length) return;
      ctx.font = '10px ' + FONT;
      for (const h of this.hlines) {
        const y = this._yOf(h.y, plot, b);
        if (y < plot.y || y > plot.y2) continue;
        ctx.strokeStyle = h.color || SEM.refLine;
        ctx.lineWidth = 1;
        ctx.setLineDash(h.dash || [4, 3]);
        ctx.beginPath();
        ctx.moveTo(plot.x, Math.round(y) + 0.5);
        ctx.lineTo(plot.x2, Math.round(y) + 0.5);
        ctx.stroke();
        ctx.setLineDash([]);
        if (h.label) {
          const w = ctx.measureText(h.label).width;
          ctx.fillStyle = h.color || C.tickWeak;
          ctx.textAlign = 'right';
          ctx.textBaseline = 'bottom';
          // 标签放在右端内侧，避开左侧 Y 轴刻度
          ctx.fillText(h.label, plot.x2 - 4, y - 3);
        }
      }
    }

    _drawSeries(ctx, plot, rng, b) {
      const maxPoints = Math.max(240, Math.floor(plot.w * 2));
      const step = Math.max(1, Math.ceil((rng.i1 - rng.i0) / maxPoints));

      for (const s of this.series) {
        const d = s.data;
        if (!d || d.length === 0) continue;

        const pts = [];
        for (let i = rng.i0; i <= rng.i1 && i < d.length; i += step) {
          const y = d[i].y;
          if (y === null || y === undefined || !isFinite(y)) continue;
          pts.push([this._xOf(i, plot, rng), this._yOf(y, plot, b)]);
        }
        const lastI = Math.min(rng.i1, d.length - 1);
        if (lastI >= 0 && d[lastI] && isFinite(d[lastI].y)) {
          const lp = [this._xOf(lastI, plot, rng), this._yOf(d[lastI].y, plot, b)];
          if (pts.length === 0 || pts[pts.length - 1][0] !== lp[0]) pts.push(lp);
        }
        if (pts.length < 2) {
          if (pts.length === 1) {
            ctx.beginPath();
            ctx.arc(pts[0][0], pts[0][1], 2.4, 0, Math.PI * 2);
            ctx.fillStyle = s.color;
            ctx.fill();
          }
          continue;
        }

        // 面积填充
        if (s.area) {
          const baseY = s.areaBase !== undefined
            ? this._yOf(s.areaBase, plot, b) : plot.y2;
          const grad = ctx.createLinearGradient(0, plot.y, 0, plot.y2);
          const c = s.color;
          grad.addColorStop(0, this._alpha(c, 0.26));
          grad.addColorStop(0.65, this._alpha(c, 0.08));
          grad.addColorStop(1, this._alpha(c, 0.015));
          ctx.beginPath();
          ctx.moveTo(pts[0][0], baseY);
          for (const p of pts) ctx.lineTo(p[0], p[1]);
          ctx.lineTo(pts[pts.length - 1][0], baseY);
          ctx.closePath();
          ctx.fillStyle = grad;
          ctx.fill();
        }

        // 折线
        ctx.beginPath();
        ctx.moveTo(pts[0][0], pts[0][1]);
        for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
        ctx.strokeStyle = s.color;
        ctx.lineWidth = s.width || 2;
        ctx.lineJoin = 'round';
        ctx.lineCap = 'round';
        if (s.dash) ctx.setLineDash(s.dash);
        ctx.stroke();
        ctx.setLineDash([]);
      }
    }

    _alpha(hex, a) {
      if (!hex) return 'rgba(52,164,140,' + a + ')';
      if (hex.startsWith('rgba') || hex.startsWith('rgb')) return hex;
      const h = hex.replace('#', '');
      if (h.length !== 6) return hex;
      const r = parseInt(h.substring(0, 2), 16);
      const g = parseInt(h.substring(2, 4), 16);
      const b = parseInt(h.substring(4, 6), 16);
      return `rgba(${r},${g},${b},${a})`;
    }

    _drawMarkers(ctx, plot, rng, b) {
      if (!this.markers.length) return;
      const nVis = rng.i1 - rng.i0 + 1;
      // 可视区间内标记过密时减小尺寸，避免糊成一片
      const scale = nVis > 600 ? 0.72 : (nVis > 250 ? 0.86 : 1);

      for (const m of this.markers) {
        if (m.x < rng.i0 || m.x > rng.i1) continue;
        const x = this._xOf(m.x, plot, rng);
        const y = this._yOf(m.y, plot, b);
        if (x < plot.x - 3 || x > plot.x2 + 3) continue;
        const isBuy = m.type === 'buy';
        const color = isBuy ? SEM.up : SEM.down;
        const r = 3.6 * scale;

        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fillStyle = color;
        ctx.fill();
        ctx.strokeStyle = '#0b0f18';
        ctx.lineWidth = 1.3;
        ctx.stroke();
      }
    }

    /* X 轴标签：按像素间距布局，去重、首尾内缩避免裁切 */
    _xLabelItems(plot, rng) {
      const s0 = this.series.find(s => s.data && s.data.length);
      if (!s0) return [];
      const count = rng.i1 - rng.i0 + 1;
      if (count < 1) return [];

      const gap = this.opts.xLabelGap;
      let k = Math.max(1, Math.floor(plot.w / gap));
      k = Math.min(k, count - 1);

      const items = [];
      const used = new Set();
      for (let j = 0; j <= k; j++) {
        const i = count === 1 ? rng.i0
          : Math.round(rng.i0 + (j / k) * (rng.i1 - rng.i0));
        if (used.has(i)) continue;
        used.add(i);
        const item = s0.data[Math.min(i, s0.data.length - 1)];
        if (!item) continue;
        items.push({
          x: this._xOf(i, plot, rng),
          label: this.opts.xFormat(shortDate(item.x)),
          raw: item.x,
        });
      }
      return items;
    }

    _drawXLabels(ctx, plot, rng) {
      if (this.opts.hideXLabels) return;
      const items = this._xLabelItems(plot, rng);
      if (!items.length) return;

      ctx.font = '11px ' + FONT;
      ctx.fillStyle = C.tick;
      ctx.textBaseline = 'top';

      // 若标签会互相压叠，自动抽稀
      const widths = items.map(it => ctx.measureText(String(it.label)).width);
      const minGap = 10;
      const keep = [];
      let lastRight = -Infinity;
      items.forEach((it, n) => {
        const w = widths[n];
        const left = it.x - w / 2;
        const right = it.x + w / 2;
        if (n === 0) {
          keep.push(n);
          lastRight = right;
        } else if (n === items.length - 1 && right <= plot.x2 + 1) {
          // 末尾标签总保留，但需与前一个不重叠
          if (left - lastRight >= minGap) {
            keep.push(n);
          } else {
            keep[keep.length - 1] = n;
          }
          lastRight = right;
        } else if (left - lastRight >= minGap) {
          keep.push(n);
          lastRight = right;
        }
      });

      keep.forEach(n => {
        const it = items[n];
        const w = widths[n];
        let x = it.x;
        let align = 'center';
        // 首尾内缩，防止文字超出画布
        if (x - w / 2 < plot.x - 1) { x = plot.x; align = 'left'; }
        else if (x + w / 2 > plot.x2 + 1) { x = plot.x2; align = 'right'; }
        ctx.textAlign = align;
        ctx.fillText(String(it.label), x, plot.y2 + 8);
      });
    }

    _drawCrosshair(ctx, plot, rng, b) {
      const h = this.hover;
      if (h.x < plot.x || h.x > plot.x2 || h.y < plot.y || h.y > plot.y2) {
        this._hideTip();
        return;
      }
      const i = this._idxAt(h.x, plot, rng);

      ctx.strokeStyle = 'rgba(160,180,215,0.45)';
      ctx.lineWidth = 1;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(Math.round(h.x) + 0.5, plot.y);
      ctx.lineTo(Math.round(h.x) + 0.5, plot.y2);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(plot.x, Math.round(h.y) + 0.5);
      ctx.lineTo(plot.x2, Math.round(h.y) + 0.5);
      ctx.stroke();
      ctx.setLineDash([]);

      const rows = [];
      const s0 = this.series.find(s => s.data && s.data.length);
      const xLabel = (s0 && s0.data[i]) ? s0.data[i].x : '';
      rows.push({ label: '日期', value: xLabel, color: null });

      for (const s of this.series) {
        if (!s.name || !s.data || !s.data[i]) continue;
        const v = s.data[i].y;
        if (v === null || v === undefined || !isFinite(v)) continue;
        const px = this._xOf(i, plot, rng);
        const py = this._yOf(v, plot, b);
        if (px >= plot.x && px <= plot.x2) {
          ctx.beginPath();
          ctx.arc(px, py, 3.4, 0, Math.PI * 2);
          ctx.fillStyle = s.color;
          ctx.fill();
          ctx.strokeStyle = '#fff';
          ctx.lineWidth = 1.4;
          ctx.stroke();
        }
        rows.push({
          label: s.name,
          value: s.fmt ? s.fmt(v) : fmtNum(v, 3),
          color: s.color,
        });
      }

      this._showTip(h, rows);
    }

    _showTip(h, rows) {
      const tip = this.tip;
      tip.innerHTML = rows.map(r => `
        <div class="tip-row">
          ${r.color ? `<i style="background:${r.color}"></i>` : '<i class="tip-dot-empty"></i>'}
          <span class="tip-k">${r.label}</span>
          <span class="tip-v">${r.value}</span>
        </div>`).join('');
      tip.style.display = 'block';

      const tw = tip.offsetWidth || 170;
      const th = tip.offsetHeight || 40;
      const rect = this.wrap.getBoundingClientRect();
      let left = h.x + 16;
      let top = h.y - th / 2;
      if (left + tw > rect.width - 4) left = h.x - tw - 16;
      if (left < 2) left = 2;
      if (top < 2) top = 2;
      if (top + th > rect.height - 2) top = rect.height - th - 2;
      tip.style.left = left + 'px';
      tip.style.top = top + 'px';
    }

    _hideTip() {
      if (this.tip) this.tip.style.display = 'none';
    }
  }

  /* ---------------------------------------------------------------- 柱状图 */
  class BarChart extends Chart {
    constructor(container, opts) {
      super(container, Object.assign({
        yZeroLine: true,
        height: 220,
        padding: { l: 58, r: 20, t: 22, b: 34 },
        barGapRatio: 0.62,
        maxBarWidth: 34,
        barRadius: 3,
        xLabelGap: 58,
        valueLabels: false,       // 柱子上方是否显示数值
        valueLabelFn: null,
        clampY: null,             // [lo, hi]：超出范围的值只画到边界
      }, opts || {}));
    }

    /* 允许外部限定 Y 轴范围，避免个别极端值把其余柱子压扁 */
    _yBounds() {
      const b = super._yBounds();
      const cl = this.opts.clampY;
      if (!cl) return b;
      return { lo: cl[0], hi: cl[1] };
    }

    /* 柱状图的横向几何：把绘图区等分成 n 个槽位，
       每个数据点居中在各自的槽位里。
       这样第 1 根柱子的左边缘不会越过 Y 轴，最后一根也不会被右边界裁掉。 */
    _barGeom(plot, rng) {
      const count = Math.max(1, rng.i1 - rng.i0 + 1);
      const slot = plot.w / count;
      const w = Math.max(1, Math.min(this.opts.maxBarWidth, slot * this.opts.barGapRatio));
      return { slot, w, count };
    }

    /* 第 i 个柱子的中心 x 坐标（相对绘图区槽位，而不是数据点位置） */
    _barX(i, plot, rng) {
      const { slot } = this._barGeom(plot, rng);
      return plot.x + (i - rng.i0 + 0.5) * slot;
    }

    _drawXLabels(ctx, plot, rng) {
      if (this.opts.hideXLabels) return;
      const d = this.series[0] && this.series[0].data;
      if (!d || !d.length) return;

      ctx.font = '11px ' + FONT;
      ctx.fillStyle = C.tick;
      ctx.textBaseline = 'top';

      const all = [];
      for (let i = rng.i0; i <= rng.i1 && i < d.length; i++) {
        const item = d[i];
        if (!item) continue;
        all.push({ x: this._barX(i, plot, rng), text: String(item.x) });
      }
      if (!all.length) return;

      const widest = Math.max(...all.map(a => ctx.measureText(a.text).width));
      const need = widest + 14;              // 每个标签占用的最小水平像素

      // 情况一：可视区间内柱子不多，且每根柱子都能放下标签 → 全部横排
      if (all.length <= Math.floor(plot.w / need) + 1) {
        ctx.textAlign = 'center';
        all.forEach(a => {
          const w = ctx.measureText(a.text).width;
          let x = a.x;
          if (x - w / 2 < plot.x - 1) { ctx.textAlign = 'left'; x = plot.x; }
          else if (x + w / 2 > plot.x2 + 1) { ctx.textAlign = 'right'; x = plot.x2; }
          else ctx.textAlign = 'center';
          ctx.fillText(a.text, x, plot.y2 + 8);
        });
        return;
      }

      // 情况二：柱子很多（如逐日持仓） → 均匀抽稀后横排
      const maxLabels = Math.max(2, Math.floor(plot.w / need));
      if (all.length > maxLabels * 2) {
        const step = Math.ceil(all.length / maxLabels);
        ctx.textAlign = 'center';
        for (let n = 0; n < all.length; n += step) {
          const a = all[n];
          const w = ctx.measureText(a.text).width;
          let x = a.x;
          if (x - w / 2 < plot.x - 1) { ctx.textAlign = 'left'; x = plot.x; }
          else if (x + w / 2 > plot.x2 + 1) { ctx.textAlign = 'right'; x = plot.x2; }
          else ctx.textAlign = 'center';
          ctx.fillText(a.text, x, plot.y2 + 8);
        }
        // 末尾补一个，保证右端有日期
        const last = all[all.length - 1];
        const lw = ctx.measureText(last.text).width;
        if (last.x - lw / 2 > plot.x2 - lw * 1.6) {
          ctx.textAlign = 'right';
          ctx.fillText(last.text, plot.x2, plot.y2 + 8);
        }
        return;
      }

      // 情况三：柱子数量中等但标签偏长 → 斜排
      ctx.save();
      ctx.textAlign = 'right';
      ctx.textBaseline = 'middle';
      const step = Math.max(1, Math.ceil(all.length / Math.max(2, Math.floor(plot.w / 46))));
      for (let n = 0; n < all.length; n += step) {
        const a = all[n];
        ctx.save();
        ctx.translate(a.x + 3, plot.y2 + 10);
        ctx.rotate(-Math.PI / 5.6);
        ctx.fillText(a.text, 0, 0);
        ctx.restore();
      }
      ctx.restore();
    }

    draw() {
      if (!this.ctx) return;
      const ctx = this.ctx;
      const plot = this._plot();
      ctx.clearRect(0, 0, this.W, this.H);
      if (!this._hasData()) {
        ctx.fillStyle = C.muted;
        ctx.font = '13px ' + FONT;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText('暂无数据', this.W / 2, this.H / 2);
        return;
      }

      const rng = this._visibleRange();
      const b = this._yBounds();
      this._drawGrid(ctx, plot, b);

      const d = this.series[0].data;
      const { w: barW } = this._barGeom(plot, rng);
      const s = this.series[0];
      const y0 = this._yOf(Math.max(b.lo, Math.min(b.hi, 0)), plot, b);

      for (let i = rng.i0; i <= rng.i1 && i < d.length; i++) {
        const v = d[i].y;
        if (v === null || v === undefined || !isFinite(v)) continue;
        const x = this._barX(i, plot, rng);
        const vClamped = Math.max(b.lo, Math.min(b.hi, v));
        const y = this._yOf(vClamped, plot, b);
        const top = Math.min(y, y0);
        const hgt = Math.max(1.5, Math.abs(y0 - y));
        if (s.colorAt) ctx.fillStyle = s.colorAt(i);
        else if (s.colorFn) ctx.fillStyle = s.colorFn(v);
        else ctx.fillStyle = v >= 0 ? SEM.up : SEM.down;
        this._roundRect(ctx, x - barW / 2, top, barW, hgt, Math.min(this.opts.barRadius, barW / 2));
        ctx.fill();

        // 超出坐标范围：在柱端画一道白色横线 + 小箭头，提示被截断
        if (v < b.lo || v > b.hi) {
          const atTop = v > b.hi;
          // 柱子的可见末端：正值取顶部，负值取底部
          const edge = atTop
            ? Math.min(top, top + hgt) + 2
            : Math.max(top, top + hgt) - 2;
          ctx.save();
          ctx.strokeStyle = 'rgba(232,238,248,0.9)';
          ctx.lineWidth = 1.8;
          ctx.beginPath();
          ctx.moveTo(x - barW / 2 + 2, edge);
          ctx.lineTo(x + barW / 2 - 2, edge);
          ctx.stroke();
          ctx.restore();
        }
      }

      this._drawXLabels(ctx, plot, rng);
      if (this.opts.valueLabels) this._drawValueLabels(ctx, plot, rng, b, barW);
      // 轴标题最后画，避免被柱体或数值标签覆盖
      this._drawAxisTitles(ctx, plot);
      if (this.hover) this._drawCrosshair(ctx, plot, rng, b);
    }

    /* 柱子上的数值标签：柱数不多且空间够时才画 */
    _drawValueLabels(ctx, plot, rng, b, barW) {
      const d = this.series[0].data;
      const count = rng.i1 - rng.i0 + 1;
      const s = this.series[0];
      const fmt = this.opts.valueLabelFn || s.fmt;

      ctx.font = '10.5px ' + FONT;
      ctx.textAlign = 'center';

      // 被截断（超出坐标范围）的柱子，无论多少都要标出真实值，
      // 否则读者会误以为它只跌到坐标下限那么多。
      for (let i = rng.i0; i <= rng.i1 && i < d.length; i++) {
        const v = d[i].y;
        if (v === null || v === undefined || !isFinite(v)) continue;
        const clamped = v < b.lo || v > b.hi;
        if (!clamped) continue;
        const x = this._barX(i, plot, rng);
        const text = fmt ? fmt(v) : fmtNum(v, 2);
        const positive = v >= 0;
        ctx.fillStyle = positive ? '#ff7b83' : '#4fd6ab';
        if (positive) {
          // 超出上界：标在绘图区顶部内侧
          ctx.textBaseline = 'top';
          ctx.fillText(text, x, plot.y + 2);
        } else {
          // 超出下界：标在柱底下方（绘图区内的最底部），
          // 用白底衬一块，避免与柱子同色看不清
          const w = ctx.measureText(text).width;
          const ty = plot.y2 - 15;
          ctx.save();
          ctx.fillStyle = 'rgba(11,15,24,0.86)';
          ctx.fillRect(x - w / 2 - 3, ty - 1, w + 6, 13);
          ctx.fillStyle = '#4fd6ab';
          ctx.textBaseline = 'top';
          ctx.fillText(text, x, ty);
          ctx.restore();
        }
      }

      // 普通柱子：数量不多且宽度够时才标注，避免糊成一片
      if (count > 16 || barW < 16) return;
      for (let i = rng.i0; i <= rng.i1 && i < d.length; i++) {
        const v = d[i].y;
        if (v === null || v === undefined || !isFinite(v)) continue;
        if (v < b.lo || v > b.hi) continue;
        const x = this._barX(i, plot, rng);
        const y = this._yOf(v, plot, b);
        const positive = v >= 0;
        ctx.textBaseline = positive ? 'bottom' : 'top';
        ctx.fillStyle = positive ? '#ff7b83' : '#4fd6ab';
        const text = fmt ? fmt(v) : fmtNum(v, 2);
        ctx.fillText(text, x, y + (positive ? -5 : 5));
      }
    }

    _roundRect(ctx, x, y, w, h, r) {
      if (r <= 0.5) { ctx.beginPath(); ctx.rect(x, y, w, h); return; }
      const rr = Math.min(r, w / 2, h / 2);
      ctx.beginPath();
      ctx.moveTo(x + rr, y);
      ctx.lineTo(x + w - rr, y);
      ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
      ctx.lineTo(x + w, y + h - rr);
      ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
      ctx.lineTo(x + rr, y + h);
      ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
      ctx.lineTo(x, y + rr);
      ctx.quadraticCurveTo(x, y, x + rr, y);
      ctx.closePath();
    }

    _drawCrosshair(ctx, plot, rng, b) {
      const h = this.hover;
      if (h.x < plot.x || h.x > plot.x2 || h.y < plot.y || h.y > plot.y2) {
        this._hideTip();
        return;
      }
      const d = this.series[0].data;
      const { slot } = this._barGeom(plot, rng);
      // 找最近的柱子
      let best = -1;
      let bestD = Infinity;
      for (let i = rng.i0; i <= rng.i1 && i < d.length; i++) {
        const px = this._barX(i, plot, rng);
        const dist = Math.abs(px - h.x);
        if (dist < bestD) { bestD = dist; best = i; }
      }
      if (best < 0 || bestD > slot) { this._hideTip(); return; }

      const px = this._barX(best, plot, rng);
      ctx.strokeStyle = 'rgba(160,180,215,0.38)';
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(Math.round(px) + 0.5, plot.y);
      ctx.lineTo(Math.round(px) + 0.5, plot.y2);
      ctx.stroke();
      ctx.setLineDash([]);

      const item = d[best];
      const s = this.series[0];
      const rows = [
        { label: '类别', value: item.x, color: null },
        { label: s.name || '数值', value: s.fmt ? s.fmt(item.y) : fmtNum(item.y, 3), color: s.color },
      ];
      this._showTip({ x: px, y: h.y }, rows);
    }
  }

  /* ---------------------------------------------------------------- 热力图 */
  class Heatmap {
    constructor(container, opts) {
      this.el = typeof container === 'string'
        ? document.querySelector(container) : container;
      this.opts = Object.assign({
        height: 340,
        padding: { l: 68, r: 82, t: 16, b: 52 },
        onPick: null,
        diverging: false,          // 是否用红-白-绿双向色阶
        rotateX: null,             // null 自动判断
      }, opts || {});
      this.matrix = [];
      this.xLabels = [];
      this.yLabels = [];
      this.selected = null;
      this.hover = null;
      this._init();
    }

    _init() {
      const wrap = document.createElement('div');
      wrap.className = 'chart-wrap';
      wrap.style.position = 'relative';
      wrap.style.width = '100%';
      this.canvas = document.createElement('canvas');
      this.canvas.style.display = 'block';
      this.canvas.style.width = '100%';
      this.canvas.style.cursor = 'pointer';
      wrap.appendChild(this.canvas);
      this.tip = document.createElement('div');
      this.tip.className = 'chart-tip';
      this.tip.style.display = 'none';
      wrap.appendChild(this.tip);
      this.el.innerHTML = '';
      this.el.appendChild(wrap);
      this.wrap = wrap;

      try {
        new ResizeObserver(() => this._resize()).observe(wrap);
      } catch (e) { /* ignore */ }
      this._resize();

      this.canvas.addEventListener('mousemove', (e) => {
        const r = this.canvas.getBoundingClientRect();
        this.hover = { x: e.clientX - r.left, y: e.clientY - r.top };
        this.draw();
      });
      this.canvas.addEventListener('mouseleave', () => {
        this.hover = null;
        this.tip.style.display = 'none';
        this.draw();
      });
      this.canvas.addEventListener('click', (e) => {
        const r = this.canvas.getBoundingClientRect();
        const cell = this._cellAt(e.clientX - r.left, e.clientY - r.top);
        if (cell) {
          this.selected = cell;
          if (this.opts.onPick) this.opts.onPick(cell);
          this.draw();
        }
      });
    }

    _resize() {
      const dpr = DPR();
      const w = Math.max(160, this.wrap.clientWidth || 700);
      const h = this.opts.height;
      this.canvas.width = Math.round(w * dpr);
      this.canvas.height = Math.round(h * dpr);
      this.canvas.style.height = h + 'px';
      this.ctx = this.canvas.getContext('2d');
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this.W = w; this.H = h;
      this.draw();
    }

    setData(matrix, xLabels, yLabels, valueFmt) {
      this.matrix = matrix;
      this.xLabels = xLabels;
      this.yLabels = yLabels;
      this.valueFmt = valueFmt || ((v) => fmtNum(v, 2));
      this.draw();
      return this;
    }

    setSelected(cell) { this.selected = cell; this.draw(); return this; }

    _geom() {
      const p = this.opts.padding;
      const w = this.W - p.l - p.r;
      const h = this.H - p.t - p.b;
      const rows = this.matrix.length;
      const cols = rows > 0 ? this.matrix[0].length : 0;
      return { p, w, h, rows, cols,
               cw: cols ? w / cols : 0, ch: rows ? h / rows : 0 };
    }

    _cellAt(mx, my) {
      const g = this._geom();
      if (mx < g.p.l || mx > g.p.l + g.w || my < g.p.t || my > g.p.t + g.h) return null;
      const c = Math.floor((mx - g.p.l) / g.cw);
      const r = Math.floor((my - g.p.t) / g.ch);
      if (r < 0 || r >= g.rows || c < 0 || c >= g.cols) return null;
      return { row: r, col: c, value: this.matrix[r][c],
               x: this.xLabels[c], y: this.yLabels[r] };
    }

    _scale() {
      let lo = Infinity, hi = -Infinity;
      for (const row of this.matrix) {
        for (const v of row) {
          if (v === null || !isFinite(v)) continue;
          lo = Math.min(lo, v); hi = Math.max(hi, v);
        }
      }
      if (!isFinite(lo)) { lo = 0; hi = 1; }
      return { lo, hi };
    }

    _colorOf(v, lo, hi) {
      if (v === null || !isFinite(v)) return '#161d2c';
      const t = (hi - lo) < 1e-12 ? 0.5 : (v - lo) / (hi - lo);
      let c1, c2;
      if (this.opts.zeroCentered) {
        /* 以 0 为中点的发散色阶，专供有正负意义的指标（如夏普）。
           原来的单向色阶会出现「-0.27 比 -0.05 更深」——
           观感上像「越多越好」，但两者都是负的，深浅毫无意义。
           这里让 0 处最接近底色（深），正值越强越绿、负值越强越红：
             · 正 = 绿（策略在该区间赚钱）
             · 负 = 红（亏钱）
           深色主题下「中点」必须暗：若用浅色中点，整张图会浮起一块白斑。 */
        const mid = [22, 29, 44];
        if (v >= 0) {
          const k = hi > 0 ? Math.min(1, v / hi) : 0;
          return this._mix(mid, [61, 191, 163], k * 0.95);
        }
        const k = lo < 0 ? Math.min(1, v / lo) : 0;
        return this._mix(mid, [240, 82, 92], k * 0.95);
      }
      if (this.opts.diverging) {
        // 相关性：-1 绿 → 0 底色 → +1 红（与 A 股涨跌色一致）
        const mid = [22, 29, 44];
        if (t < 0.5) {
          const k = t / 0.5;
          c1 = [47, 191, 143];
          c2 = mid;
          return this._mix(c1, c2, k);
        }
        const k = (t - 0.5) / 0.5;
        c1 = mid;
        c2 = [240, 82, 92];
        return this._mix(c1, c2, k);
      }
      c1 = [22, 29, 44];
      c2 = [61, 191, 163];
      return this._mix(c1, c2, t);
    }

    _mix(a, b, t) {
      const r = Math.round(lerp(a[0], b[0], t));
      const g = Math.round(lerp(a[1], b[1], t));
      const b2 = Math.round(lerp(a[2], b[2], t));
      return `rgb(${r},${g},${b2})`;
    }

    draw() {
      if (!this.ctx) return;
      const ctx = this.ctx;
      ctx.clearRect(0, 0, this.W, this.H);
      const g = this._geom();
      if (!g.rows || !g.cols) {
        ctx.fillStyle = C.muted;
        ctx.font = '13px ' + FONT;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText('暂无数据', this.W / 2, this.H / 2);
        return;
      }

      const { lo, hi } = this._scale();

      // 单元格
      for (let r = 0; r < g.rows; r++) {
        for (let c = 0; c < g.cols; c++) {
          const v = this.matrix[r][c];
          const x = g.p.l + c * g.cw;
          const y = g.p.t + r * g.ch;
          ctx.fillStyle = this._colorOf(v, lo, hi);
          ctx.fillRect(x + 0.5, y + 0.5, g.cw - 1, g.ch - 1);

          if (g.cw > 40 && g.ch > 18 && v !== null && isFinite(v)) {
            const t = (hi - lo) < 1e-12 ? 0.5 : (v - lo) / (hi - lo);
            /* 文字颜色要跟着色阶走。深色主题下色阶是「中点暗、两端亮」，
               所以离中点越远（背景越亮）越要用深色字，否则青绿/红底上的浅字会糊。
               变量名用 bright 而不是 dark，避免与原浅色主题的语义混淆。 */
            let bright;
            if (this.opts.zeroCentered) {
              const dPos = hi > 0 ? v / hi : 0;
              const dNeg = lo < 0 ? v / lo : 0;
              bright = (v >= 0 ? dPos : dNeg) > 0.55;
            } else if (this.opts.diverging) {
              bright = (t < 0.18 || t > 0.82);
            } else {
              bright = t > 0.5;
            }
            ctx.fillStyle = bright ? '#06130f' : '#c8d4e6';
            const fs = Math.max(9, Math.min(11, Math.floor(g.cw / 5.4)));
            ctx.font = fs + 'px ' + FONT;
            ctx.textAlign = 'center';
            ctx.textBaseline = 'middle';
            ctx.fillText(this.valueFmt(v), x + g.cw / 2, y + g.ch / 2 + 0.5);
          }
        }
      }

      // 选中框
      if (this.selected) {
        const x = g.p.l + this.selected.col * g.cw;
        const y = g.p.t + this.selected.row * g.ch;
        ctx.strokeStyle = SEM.amber;
        ctx.lineWidth = 2.5;
        ctx.strokeRect(x + 1.5, y + 1.5, g.cw - 3, g.ch - 3);
      }

      // 悬浮框
      if (this.hover) {
        const cell = this._cellAt(this.hover.x, this.hover.y);
        if (cell) {
          const x = g.p.l + cell.col * g.cw;
          const y = g.p.t + cell.row * g.ch;
          ctx.strokeStyle = 'rgba(170,190,225,0.62)';
          ctx.lineWidth = 1.6;
          ctx.strokeRect(x + 0.5, y + 0.5, g.cw - 1, g.ch - 1);
          this._tip(cell);
        } else {
          this.tip.style.display = 'none';
        }
      }

      // ---- 坐标标签
      const autoRotate = this.opts.rotateX === null || this.opts.rotateX === undefined
        ? (g.cols > 0 && g.cw < 62) : this.opts.rotateX;

      ctx.font = '11px ' + FONT;
      ctx.fillStyle = C.tick;

      if (autoRotate) {
        // 斜排：标签从轴下方起笔，向上右倾 45°，需保证底部留白足够
        const maxLen = Math.max(...this.xLabels.map(l => ctx.measureText(String(l)).width));
        const needH = Math.min(g.p.b - 14, maxLen * 0.72 + 26);
        ctx.save();
        ctx.textAlign = 'right';
        ctx.textBaseline = 'middle';
        for (let c = 0; c < g.cols; c++) {
          const cx = g.p.l + c * g.cw + g.cw / 2;
          ctx.save();
          ctx.translate(cx + 3, g.p.t + g.h + 9);
          ctx.rotate(-Math.PI / 4);
          ctx.fillText(String(this.xLabels[c]), 0, 0);
          ctx.restore();
        }
        ctx.restore();
      } else {
        ctx.textAlign = 'center';
        ctx.textBaseline = 'top';
        for (let c = 0; c < g.cols; c++) {
          ctx.fillText(String(this.xLabels[c]),
                       g.p.l + c * g.cw + g.cw / 2, g.p.t + g.h + 7);
        }
      }

      ctx.textAlign = 'right';
      ctx.textBaseline = 'middle';
      for (let r = 0; r < g.rows; r++) {
        ctx.fillText(String(this.yLabels[r]),
                     g.p.l - 9, g.p.t + r * g.ch + g.ch / 2);
      }

      // 轴标题
      if (this.opts.xTitle && !autoRotate) {
        ctx.fillStyle = '#8d9ab3';
        ctx.font = '11px ' + FONT;
        ctx.textAlign = 'center';
        ctx.fillText(this.opts.xTitle, g.p.l + g.w / 2, this.H - 13);
      }
      if (this.opts.yTitle) {
        ctx.save();
        ctx.fillStyle = '#8d9ab3';
        ctx.font = '11px ' + FONT;
        ctx.textAlign = 'center';
        ctx.translate(14, g.p.t + g.h / 2);
        ctx.rotate(-Math.PI / 2);
        ctx.fillText(this.opts.yTitle, 0, 0);
        ctx.restore();
      }

      // 色条
      const cbX = g.p.l + g.w + 18;
      const cbW = 10;
      const cbY = g.p.t + 10;
      const cbH = Math.max(40, g.h - 20);
      const grad = ctx.createLinearGradient(0, cbY + cbH, 0, cbY);
      grad.addColorStop(0, this._colorOf(lo, lo, hi));
      if (this.opts.zeroCentered && lo < 0 && hi > 0) {
        /* 色标要与格子一致的「红→白→绿」三段过渡。
           两段线性渐变画不出中点最浅的效果，会与格子颜色对不上。 */
        const zt = (hi - lo) < 1e-12 ? 0.5 : (0 - lo) / (hi - lo);
        grad.addColorStop(Math.max(0.01, Math.min(0.99, zt)),
          this._colorOf(0, lo, hi));
      }
      grad.addColorStop(1, this._colorOf(hi, lo, hi));
      ctx.fillStyle = grad;
      ctx.fillRect(cbX, cbY, cbW, cbH);
      ctx.strokeStyle = C.axis;
      ctx.lineWidth = 1;
      ctx.strokeRect(cbX + 0.5, cbY + 0.5, cbW, cbH);

      // 色条端点数值：比普通刻度亮一档。它们是读图的「标尺」，
      // 深色底上用默认刻度色会偏暗，读者要靠它换算格子的深浅。
      ctx.fillStyle = C.axisTitle;
      ctx.font = '10px ' + FONT;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'middle';
      // 数值放在色条上下两端之外，避免与格线重叠
      ctx.fillText(this.valueFmt(hi), cbX + cbW + 5, cbY + 1);
      ctx.fillText(this.valueFmt(lo), cbX + cbW + 5, cbY + cbH - 1);
      /* 0 的位置也要标出来：夏普的正负是结论分界线，
         没有这条参考线，读者不知道色标哪一段代表亏损。 */
      if (this.opts.zeroCentered && lo < 0 && hi > 0) {
        const zt = (0 - lo) / (hi - lo);
        const zy = cbY + cbH - zt * cbH;
        ctx.strokeStyle = 'rgba(170,190,225,0.6)';
        ctx.beginPath();
        ctx.moveTo(cbX - 2, zy);
        ctx.lineTo(cbX + cbW + 2, zy);
        ctx.stroke();
        ctx.fillText('0', cbX + cbW + 5, zy);
      }
    }

    _tip(cell) {
      this.tip.innerHTML = `
        <div class="tip-row"><span class="tip-k">${this.opts.yTitle || '行'}</span>
          <span class="tip-v">${cell.y}</span></div>
        <div class="tip-row"><span class="tip-k">${this.opts.xTitle || '列'}</span>
          <span class="tip-v">${cell.x}</span></div>
        <div class="tip-row"><span class="tip-k">${this.opts.valueName || '值'}</span>
          <span class="tip-v">${this.valueFmt(cell.value)}</span></div>`;
      this.tip.style.display = 'block';
      const rect = this.wrap.getBoundingClientRect();
      const tw = this.tip.offsetWidth || 150;
      const th = this.tip.offsetHeight || 50;
      let left = this.hover.x + 14;
      let top = this.hover.y - th / 2;
      if (left + tw > rect.width - 4) left = this.hover.x - tw - 14;
      if (left < 2) left = 2;
      if (top < 2) top = 2;
      if (top + th > rect.height - 2) top = rect.height - th - 2;
      this.tip.style.left = left + 'px';
      this.tip.style.top = top + 'px';
    }
  }

  /* ---------------------------------------------------------------- 导出 */
  global.G01Charts = {
    Line: Chart,
    Bar: BarChart,
    Heatmap: Heatmap,
    utils: { niceTicks, fmtNum, fmtPct },
  };

})(window);