/* 因子策略回测系统 · 前端逻辑（原生 JS，无框架） */
'use strict';

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

const state = {
  meta: null,
  factors: [],
  categories: {},
  coverage: null,
  overview: null,
  strategies: [],
  runs: [],
  currentRunId: null,
  currentResult: null,
  factorFilter: 'all',
};

/* ---------------------------------------------------------- 工具 */
function toast(msg, ms = 2400) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('on');
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.remove('on'), ms);
}

/* 通用对话框。删除是危险操作，必须让用户先看清对象再确认，
   所以不直接用 window.confirm（样式丑、不能展示 run_id 等细节）。 */
function openDialog({ title, body, okText = '确定', cancelText = '取消',
                      danger = false, onOk = null, afterRender = null,
                      hideCancel = false }) {
  const mask = $('#dlgMask');
  const box = $('#dlgBox');
  if (!mask) return;
  $('#dlgTitle').innerHTML = title || '';
  $('#dlgBody').innerHTML = body || '';
  const ok = $('#dlgOk');
  const cancel = $('#dlgCancel');
  ok.textContent = okText;
  cancel.textContent = cancelText;
  cancel.hidden = hideCancel || !onOk;
  ok.className = danger ? 'primary danger' : 'primary';

  const close = () => {
    mask.hidden = true;
    ok.onclick = null; cancel.onclick = null;
    $('#dlgX').onclick = null; mask.onclick = null;
    document.removeEventListener('keydown', onKey);
  };
  const onKey = e => { if (e.key === 'Escape') close(); };

  ok.onclick = async () => {
    if (onOk) {
      ok.disabled = true;
      try { await onOk(); } finally { ok.disabled = false; }
    }
    close();
  };
  cancel.onclick = close;
  $('#dlgX').onclick = close;
  mask.onclick = e => { if (e.target === mask) close(); };
  document.addEventListener('keydown', onKey);

  mask.hidden = false;
  if (afterRender) afterRender(box);
}

/* 把任意值转成可安全插入 innerHTML 的文本。

   为什么需要：页面上大多数内容是数字和固定文案，直接拼进模板没问题；
   但文件名来自 results/ 目录的实际条目（用户可能放进任意文件），
   含 & < > " 时会被当成 HTML 解析——轻则显示错乱，
   重则该属性被截断、链接指向别处。 */
function esc(v) {
  return String(v === null || v === undefined ? '' : v)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/* 百分比，按中国习惯「涨红跌绿」上色。
   但**不是所有百分比都该按正负上色**：年化波动越大越差、
   回撤越负越差，用涨红跌绿会读反。这类指标用 pctNeutral / pctRisk。 */
function pct(v, digits = 2) {
  if (v === null || v === undefined || v === 'NA' || v === '') return 'NA';
  const n = Number(v);
  if (!isFinite(n)) return 'NA';
  const cls = n > 0 ? 'up' : (n < 0 ? 'down' : '');
  const sign = n > 0 ? '+' : '';
  return `<span class="${cls}">${sign}${(n * 100).toFixed(digits)}%</span>`;
}

/* 中性百分比：只格式化，不上色（波动率、换手率等「非好坏」指标用） */
function pctNeutral(v, digits = 2) {
  if (v === null || v === undefined || v === 'NA' || v === '') return 'NA';
  const n = Number(v);
  if (!isFinite(n)) return 'NA';
  return (n * 100).toFixed(digits) + '%';
}

/* 风险类百分比：负数（回撤）标红，0 与其上不着色。
   回撤是「亏了多少」，-12% 比 -5% 更差，不能用「负数=绿」的股票涨跌色。 */
function pctRisk(v, digits = 2) {
  if (v === null || v === undefined || v === 'NA' || v === '') return 'NA';
  const n = Number(v);
  if (!isFinite(n)) return 'NA';
  const txt = (n * 100).toFixed(digits) + '%';
  return n < 0 ? `<span class="up">${txt}</span>` : txt;
}
function pctPlain(v, digits = 2) {
  if (v === null || v === undefined || v === 'NA' || v === '') return 'NA';
  const n = Number(v);
  if (!isFinite(n)) return 'NA';
  return (n * 100).toFixed(digits) + '%';
}
function num(v, digits = 2) {
  if (v === null || v === undefined || v === 'NA' || v === '') return 'NA';
  const n = Number(v);
  if (!isFinite(n)) return 'NA';
  return n.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
/* 金额：千分位 + 两位小数，用于成本等以「元」为单位的数 */
function money(v) {
  if (v === null || v === undefined || v === 'NA' || v === '') return 'NA';
  const n = Number(v);
  if (!isFinite(n)) return 'NA';
  return n.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function fmtFactor(v) {
  if (v === null || v === undefined || v === 'NA') return 'NA';
  const n = Number(v);
  if (!isFinite(n)) return String(v);
  if (Math.abs(n) >= 1000) return n.toFixed(1);
  if (Math.abs(n) >= 1) return n.toFixed(4);
  return n.toFixed(6);
}
/* ===================================================================
 * 静态模式（GitHub Pages 部署用）
 *
 * 线上是纯静态托管，没有 Python 后端，/api/* 一律不可用。
 * 因此这里把「发请求」换成「读预先生成的 JSON」——
 * 数据由 build_static.py 从真实后端采集，内容与本地系统逐字节一致。
 *
 * 只改这一个函数，是因为全站所有数据请求都经过它
 * （app.js / analysis.js / custom.js 共 23 个接口）。
 * =================================================================== */
/* 判断是否静态模式。
 *
 * 不能靠域名/端口猜：本地用 SimpleHTTP 预览静态站时同样是 127.0.0.1，
 * 靠端口判断会把静态站误认成「有后端」，于是页面一片空。
 *
 * 改为运行时探测：启动时试一把 /api/meta。
 *   返回合法 JSON → 有后端，走真实接口
 *   404 / 解析失败 → 静态模式，改读预生成的 JSON
 * 探测结果缓存进 window.__backendReady，只发一次请求。 */
const _cache = Object.create(null);
let _backendReady = null;      // null=未探测, true/false=结果

/* 静态构建的显式标记。index.html 里写了 <meta name="g01-mode" content="static">，
   有它就说明这是给 GitHub Pages 用的纯静态目录，根本不会有后端。
   有了这个标记就不必再发探测请求——否则每次打开页面都会因为
   「试探 /api/meta 必然 404」而在控制台留下一条红字，看起来像站点坏了。 */
const _declaredStatic = (function () {
  try {
    const m = document.querySelector('meta[name="g01-mode"]');
    return !!m && m.getAttribute('content') === 'static';
  } catch (e) { return false; }
})();

async function _probeBackend() {
  if (_backendReady !== null) return _backendReady;
  if (_declaredStatic) {
    _backendReady = false;
    return false;
  }
  try {
    const r = await fetch(rel('api/meta'), { cache: 'no-store' });
    if (r.ok) {
      const d = await r.json();
      // 必须真的像一份 meta 数据，避免静态主机把 404 页面也返回 200
      if (d && (d.topic || d.universe || d.title || d.assets)) {
        _backendReady = true;
        return true;
      }
    }
  } catch (e) { /* 连不上，就是静态站 */ }
  _backendReady = false;
  return false;
}

/* 把以 / 开头的接口路径转成相对路径。
 * GitHub Pages 部署在 /<repo>/ 下，'/api/meta' 会指向域名根而 404；
 * 相对路径则自动带上当前目录前缀。 */
function rel(p) {
  return String(p).replace(/^\/+/, '');
}

/* 把请求路径映射到静态文件路径；返回 null 表示没有预生成。 */
function staticPathFor(path) {
  const q = path.split('?')[0];
  const m = q.match(/^\/api\/([a-z_]+)$/);
  if (!m) return null;
  const name = m[1];

  // 每个 run 各自一份
  if (name === 'result' || name === 'export' || name === 'detail') {
    const rid = new URLSearchParams(path.split('?')[1] || '').get('run_id');
    if (!rid) return null;
    return 'data/run/' + encodeURIComponent(rid) + '/' + name + '.json';
  }
  /* 注意：detail 只有主策略那条 run 预生成了 detail.json，
     其余 16 条走下面 rebuildDetail() 现场重建，不读这个文件。 */

  // 参数类接口：只有默认组合存在
  if (name === 'optimize' || name === 'robustness'
      || name === 'factor_analysis' || name === 'multi_asset') {
    return 'data/' + name + '.json';
  }

  // 固定接口
  const fixed = ['meta', 'factors', 'strategies', 'runs', 'overview',
    'universe', 'grids', 'param_by_asset', 'status'];
  if (fixed.includes(name)) return 'data/' + name + '.json';
  return null;
}

/* ---------------------------------------------------------------
 * 逐日明细：预生成优先，缺失则用 result.json 现场重建
 * ---------------------------------------------------------------
 * 为什么要有这一段：纯静态站没法按需计算「某一天的因子值和决策理由」，
 * 所以 build_static.py 把明细预生成成「日期 → 详情」的一张 detail.json。
 * 单条约 1 MB，17 个 run 全做要 14 MB，实际只给主策略生成。
 * 结果就是：切到任何别的策略点进「过程检查」，页面直接报 404。
 *
 * result.json 里其实什么都有——signals 带 factor_value 和 reason，
 * equity 带每日 quantity/cash/close，trades 带成交明细，
 * factors.json 带因子中文名。拼装规则与后端 /api/detail 完全一致，
 * 已用 Python 对主策略 1192 个交易日逐字段比对，0 差异。
 * 因此在浏览器里重建，既不增体积也不改构建产物。
 */

/* 把 /api/xxx?run_id=...&date=... 的查询串取成对象 */
function _q(path) {
  const o = {};
  const s = path.split('?')[1] || '';
  new URLSearchParams(s).forEach((v, k) => { o[k] = v; });
  return o;
}

/* 因子 id → 中文名。close 不在 factors.json 里，单独补。 */
let _facNameCache = null;
async function _factorNames() {
  if (_facNameCache) return _facNameCache;
  const map = { close: '当日收盘价' };
  try {
    const res = await fetch('data/factors.json', { cache: 'no-cache' });
    if (res.ok) {
      const d = await res.json();
      const list = Array.isArray(d) ? d : (d.factors || []);
      list.forEach(f => {
        const id = f.factor_id || f.key || f.id;
        if (id) map[id] = f.name || id;
      });
    }
  } catch (e) { /* 拿不到就用原始 id，不影响数值 */ }
  _facNameCache = map;
  return map;
}

/* 从 result.json 重建某一天的明细 */
async function _rebuildDetail(runId, day) {
  const res = await fetch(
    'data/run/' + encodeURIComponent(runId) + '/result.json',
    { cache: 'no-cache' });
  if (!res.ok) {
    throw new Error('这个策略没有可用的逐日明细：data/run/'
      + runId + '/result.json（HTTP ' + res.status + '）');
  }
  const d = await res.json();
  const names = await _factorNames();

  const sig = (d.signals || []).filter(s =>
    s.series_id !== 'benchmark' && s.date === day)[0];
  if (!sig) {
    throw new Error('静态演示版没有预生成 ' + day + ' 这一天的明细。'
      + '若该日期不在回测区间内，请换一个交易日。');
  }

  const eq = (d.equity || []).filter(e =>
    e.series_id !== 'benchmark' && e.date === day)[0] || {};
  const trades = (d.trades || []).filter(t =>
    t.series_id !== 'benchmark' && t.signal_date === day);

  let fv = {};
  try { fv = JSON.parse(sig.factor_value || '{}'); } catch (e) { fv = {}; }
  const factors = Object.keys(fv).sort().map(k => ({
    key: k,
    name: names[k] || k,
    value: fv[k]
  }));

  /* position 在后端是「字符串化的数字」，前端按原样显示，
     所以这里也要转成字符串，否则 4.08 会和 "4.08" 显示不一致。 */
  const qty = eq.quantity != null ? eq.quantity : 0;
  const cash = eq.cash != null ? eq.cash : 0;
  const close = eq.close;
  const mv = (close != null) ? qty * close : null;
  const position = {
    series_id: sig.series_id,
    date: day,
    quantity: String(qty),
    cash: String(cash),
    close: String(close),
    market_value: mv != null ? mv.toFixed(2) : String(0),
    equity: mv != null ? String(cash + mv) : String(cash),
    state: String(sig.target)
  };

  return {
    date: day,
    signal: sig,
    position: position,
    trades: trades,
    factors: factors,
    strategy_id: sig.series_id
  };
}

/* detail 的统一入口：有预生成文件就读，没有就重建 */
async function detailFor(path) {
  const o = _q(path);
  const rid = o.run_id;
  const day = o.date;
  if (!rid) throw new Error('缺少 run_id');

  /* 先查一份 142 字节的索引，确认这条 run 到底有没有 detail.json。
     不查索引直接 fetch 的话，其余 16 条 run 每次点开都会在
     控制台留下一条红色的 404，演示时看着像站点坏了。 */
  if (await _hasDetailFile(rid)) {
    const file = 'data/run/' + encodeURIComponent(rid) + '/detail.json';
    const r = await fetch(file, { cache: 'no-cache' });
    if (r.ok) {
      const table = await r.json();
      if (day && table && table[day]) return table[day];
      if (day) {
        throw new Error('静态演示版没有预生成 ' + day + ' 这一天的明细。'
          + '若该日期不在回测区间内，请换一个交易日。');
      }
      return table;
    }
  }
  return _rebuildDetail(rid, day);
}

/* 索引只读一次；读不到就当「全都没有」，一律走重建（结果一样，只是多解析一次） */
let _detailIndex = null;
async function _hasDetailFile(rid) {
  if (_detailIndex === null) {
    try {
      const r = await fetch('data/detail_available.json', { cache: 'no-cache' });
      _detailIndex = r.ok ? ((await r.json()).runs || []) : [];
    } catch (e) { _detailIndex = []; }
  }
  return _detailIndex.indexOf(rid) >= 0;
}

async function apiStatic(path) {
  /* 过程检查页的逐日明细：主策略那条 run 有预生成的 detail.json，
     其余 16 条没有（17 个 run 全预生成要多占约 14 MB）。
     早期版本直接 fetch 一个不存在的文件，读者切到别的策略就会看到
     刺眼的「静态数据缺失：...（HTTP 404）」。
     其实 result.json 里 signals / equity / trades 都齐全，足以在浏览器里
     现场拼出同一份数据（已逐日比对 1192 天，结果与后端预生成的完全一致），
     所以这里改为「先试文件，没有就重建」。 */
  if (/^\/api\/detail$/.test(path.split('?')[0])) {
    return detailFor(path);
  }

  const rel = staticPathFor(path);
  if (!rel) {
    /* 写操作（保存策略/因子、删除、切主策略、重跑）在静态版里不存在。
       这里给一句人话而不是 404 —— 否则界面上会冒出
       "HTTP 404"，读者会以为站点坏了。 */
    throw new Error('这是部署在 GitHub Pages 上的静态演示版：'
      + '只读，不支持 ' + path.split('?')[0] + ' 这类操作。'
      + '完整功能需在本地运行 python src/app.py。');
  }
  if (_cache[rel] !== undefined) return _cache[rel];

  let res;
  try {
    res = await fetch(rel, { cache: 'no-cache' });
  } catch (e) {
    throw new Error('读取静态数据失败（' + rel + '）：' + e.message);
  }
  if (!res.ok) {
    throw new Error('静态数据缺失：' + rel + '（HTTP ' + res.status + '）');
  }
  const data = await res.json();
  _cache[rel] = data;

  /* detail.json 存的是「日期 → 当日详情」的整张表（一天一个键），
     而不是把几千个日期拆成几千个小文件。前端按 ?date= 取出对应那天，
     取不到就明确说「这一天没有预生成」，不要返回整张表让上层
     去 .factors / .trades 上瞎猜。 */
  if (/\/detail\.json$/.test(rel)) {
    const day = new URLSearchParams(path.split('?')[1] || '').get('date');
    if (day && data && data[day]) return data[day];
    if (day) {
      throw new Error('静态演示版没有预生成 ' + day + ' 这一天的明细。'
        + '逐日明细在静态站点是按交易日整批预生成的，'
        + '若该日期不在回测区间内，请换一个交易日。');
    }
    return data;
  }
  return data;
}

async function api(path, opts) {
  /* 写操作（POST/加参数）一律走真实后端：静态版没有后端，
     直接给出可读提示，不去 fetch 一个注定 404 的地址。 */
  const isWrite = opts && opts.method && String(opts.method).toUpperCase() !== 'GET';
  if (isWrite) {
    if (!(await _probeBackend())) {
      throw new Error('这是部署在 GitHub Pages 上的静态演示版：只读，不支持保存/删除/重跑等操作。'
        + '完整功能需在本地运行 python src/app.py。');
    }
    const res = await fetch(rel(path), opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
    return data;
  }

  if (await _probeBackend()) {
    const res = await fetch(rel(path), opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
    return data;
  }
  return apiStatic(path);
}

/* ---------------------------------------------------------- 初始化 */

/* 首屏自动重跑期间的一条轻提示。放在 KPI 区上方，
   让用户知道「页面不是卡住了，是在按新数据重算」。
   不写进 #kpiRow，因为那块会被 renderKpi 整块重写。 */
let bootRefreshError = null;

function showBootNote(text) {
  let el = document.getElementById('bootNote');
  if (!el) {
    el = document.createElement('div');
    el.id = 'bootNote';
    el.className = 'boot-note';
    const host = document.getElementById('kpiRow');
    if (host && host.parentNode) host.parentNode.insertBefore(el, host);
    else document.querySelector('#view-overview').prepend(el);
  }
  el.innerHTML = `<span class="boot-dot"></span>${text}`;
}

function clearBootNote() {
  const el = document.getElementById('bootNote');
  if (el) el.remove();
}

async function boot() {
  try {
    let [meta, fac, strat, runs, uni, ov] = await Promise.all([
      api('/api/meta'), api('/api/factors'), api('/api/strategies'),
      api('/api/runs'), api('/api/universe').catch(() => ({ assets: [] })),
      api('/api/overview').catch(() => null),
    ]);

    /* 首屏要「跟着数据走」：数据比首屏那次回测更新时，先按原配置重跑一次，
       把结果刷新到最新交易日再渲染。否则用户更新完数据，页面数字还是旧的，
       会以为系统没联动（这就是之前遇到的问题）。

       三个前提缺一不可，避免替用户做主或制造意外记录：
         · 用户没有关掉自动刷新（meta.headline.auto_off）
         · 当前没有别的运行在进行
         · 能拿到上一次的原始配置（否则宁可不动，也不要按默认值乱跑）
       失败一律静默降级为「显示旧结果 + 提示」，不打断页面。 */
    const hl = meta && meta.headline;
    if (hl && hl.needed && hl.can_refresh && !hl.auto_off && !hl.running) {
      try {
        showBootNote('数据已更新，正在按最新数据重算首屏…');
        await api('/api/refresh_headline', { method: 'POST' });
        // 重跑后重新取一遍受影响的数据，保证首屏与列表一致
        [meta, runs, ov] = await Promise.all([
          api('/api/meta'), api('/api/runs'),
          api('/api/overview').catch(() => null),
        ]);
        clearBootNote();
      } catch (e) {
        // 重跑失败不影响浏览：照常显示旧结果，并把原因挂在提示位上
        clearBootNote();
        console.warn('自动刷新失败：', e.message);
        bootRefreshError = e.message;
      }
    }

    state.meta = meta;
    state.factors = fac.factors;
    state.categories = fac.categories || {};
    state.coverage = fac.coverage || null;
    state.strategies = strat.strategies;
    state.runs = runs.runs;
    state.universe = uni;
    state.overview = ov;

    /* 先把「标的数量、标的名称、区间年份」这类文案跟数据对齐，
       再渲染各页。原来这些数字直接写在 HTML 里，标的池或数据一变
       页面就开始说假话（例如数据已到 2026 年，总览仍写 2022—2025）。 */
    syncCopyNumbers();

    renderOverview();
    renderFactors();
    renderStrategies();
    fillStrategySelect();
    fillRunSelects();
    /* 运行记录已就位，重绘页面地图：
       首次挂载时 boot 还没返回，state.runs 为空，会把「需先跑回测」
       误标到已经有记录的页面上。 */
    if (typeof renderPageMap === 'function') {
      renderPageMap();
      VIEWS.forEach(v => refreshViewIntro(v));
    }
    if (state.runs.length) {
      selectRun(state.runs[0].run_id);
    }

    // 把工具暴露给 analysis.js，然后按需初始化分析页
    exposeGlobals();

    // 支持通过 URL hash 直达某个视图（便于分享与截图）
    const h = (location.hash || '').replace('#', '');
    if (VIEWS.includes(h)) {
      switchView(h);
    } else {
      maybeInitAnalysis('overview');
    }
  } catch (e) {
    toast('加载失败：' + e.message);
    console.error(e);
  }
}

/* 把工具暴露给 analysis.js 使用，避免重复实现 */
function exposeGlobals() {
  window.state = state;
  window.api = api;
  window.$ = $;
  window.$$ = $$;
  window.toast = toast;
  window.switchView = switchView;
  window.pct = pct;
  window.num = num;
  window.esc = esc;
  /* analysis.js 在取数后需要重绘总览（数据边界变了），
     这里把入口暴露出去，避免它自己再拼一遍渲染逻辑。 */
  window.renderOverview = renderOverview;
}

/* 各分析页只在首次进入时初始化一次。
   注意：不能在外部包装 switchView，因为 boot 与事件绑定都调用局部函数；
   必须把钩子直接放在 switchView 内部。 */
const analysisInited = {};

function maybeInitAnalysis(name) {
  const map = {
    optimize: 'initOptimize',
    robustness: 'initRobustness',
    factors: 'initFactors',
    multi: 'initMulti',
  };
  const fnName = map[name];
  if (!fnName || analysisInited[name]) return;
  const fn = window[fnName];
  if (typeof fn !== 'function') return;      // analysis.js 尚未就绪
  analysisInited[name] = true;
  // 延后一帧，确保该视图已 display:block，容器有宽度
  setTimeout(() => {
    try { fn(); } catch (e) { console.error('初始化失败', name, e); }
  }, 30);
}

/* 标的池构成统计，供导览文案等需要动态数字的地方使用。
   boot 拿到 universe 之前先返回默认值，避免导览渲染时报错。 */
function uniStat() {
  const assets = (state.universe && state.universe.assets) || [];
  const pool = assets.filter(a => a.role === 'asset_pool');
  return {
    nAll: assets.length || 6,
    nPool: pool.length || 1,
    nChecks: Math.max(0, (assets.length || 6) - (pool.length || 1)),
  };
}

/* 把页面上「写死」的数字/名称按真实数据校准。
   涉及：标的数量（.uni-n / .uni-check-n）、资产池代码（.uni-pool）、
   检验样本名单（.uni-check-list）、因子/策略数量与名单、回测年份区间。
   这些内容原本硬编码在 index.html，数据一变就会与事实不符。 */
function syncCopyNumbers() {
  const uni = state.universe || {};
  const meta = state.meta || {};
  const setAll = (sel, v) => {
    document.querySelectorAll(sel).forEach(el => { el.textContent = v; });
  };

  /* ---- 因子与策略：数量与名称都从接口取。
     页面上「13 个因子 / 6 个策略 / 15 个页面」这类数字一旦写死，
     增删因子或策略后就变成假话。 */
  const fas = state.factors || [];
  const strs = state.strategies || [];
  if (fas.length) {
    setAll('.fac-n', fas.length);
    // 按分类计数，形如「趋势与动量 6、波动与相关性 5、流动性 2」
    const byCat = {};
    fas.forEach(f => { byCat[f.category] = (byCat[f.category] || 0) + 1; });
    setAll('.fac-cats', Object.keys(byCat)
      .map(k => `${k} ${byCat[k]}`).join('、'));
    /* 「全部核对 Qlib / TA-Lib 官方定义」只对内置因子成立，
       自定义因子是用户自己写的公式，不能这么说。 */
    const nCusF = fas.filter(f => f.custom).length;
    setAll('.fac-src', nCusF
      ? `，其中内置部分核对 Qlib / TA-Lib 官方定义，另有 ${nCusF} 个自定义公式`
      : '，全部核对 Qlib / TA-Lib 官方定义');
  }
  if (strs.length) {
    setAll('.str-n', strs.length);
    setAll('.str-names', strs.map(s => s.name).join('、'));
    /* 「覆盖顺势与逆势两类思路」只对内置策略成立：
       自定义策略可能是任意思路，混在里面说就成了假话。
       有自定义策略时改成中性说法，仍点明内置部分的设计取向。 */
    const nCus = strs.filter(s => s.custom).length;
    setAll('.str-cover', nCus
      ? `，其中内置策略覆盖顺势与逆势两类思路，另有 ${nCus} 套自定义`
      : '，覆盖顺势与逆势两类思路');
  }
  const wn = meta.data && meta.data.warmup_need;
  if (wn) setAll('.warn-n', wn);
  // 页面地图只列「除总览以外」的页，所以取 PAGE_GUIDE 的长度而不是 VIEWS
  if (typeof PAGE_GUIDE !== 'undefined') setAll('.page-count', PAGE_GUIDE.length);

  /* 基准样本复算：成交份数与手续费来自 metrics.csv，不写死。
     取不到时退回「数字完全一致」的不带具体值的表述，避免引用过期数字。 */
  const scEl = document.getElementById('ovSampleCheck');
  if (scEl) {
    const sc = meta.sample_check;
    if (sc && sc.quantity != null && sc.commission != null) {
      scEl.innerHTML = `成交 <b>${Math.round(sc.quantity)}</b> 份、
        手续费 <b>${Number(sc.commission).toFixed(6)}</b> 元`;
    } else {
      scEl.textContent = '成交份数、手续费等';
    }
  }

  const assets = uni.assets || [];
  if (!assets.length) return;

  const pool = assets.filter(a => a.role === 'asset_pool');
  const checks = assets.filter(a => a.role !== 'asset_pool');
  const poolAsset = pool[0] || assets[0];

  setAll('.uni-n', assets.length);
  setAll('.uni-check-n', checks.length);
  setAll('.uni-pool', poolAsset.asset_id);
  if (checks.length) {
    setAll('.uni-check-list', checks.map(a => a.name).join(' / '));
  }

  // 回测年份区间：起始年取回测表单的起始日（不是数据首日，数据首日还被预热用掉），
  // 结束年取数据最新交易日
  const yEl = document.getElementById('ovYearSpan');
  if (yEl) {
    const sEl = document.querySelector('input[name="start"]');
    const startY = (sEl && sEl.value ? sEl.value : '').slice(0, 4);
    const endDate = (meta.data && meta.data.last_date)
      || uni.actual_last || '';
    const endY = endDate ? endDate.slice(0, 4) : '';
    if (startY && endY) yEl.textContent = startY + '—' + endY;
  }
}

/* ---------------------------------------------------------- 总览 */
/* ---------------------------------------------------------------- 日期联动
 * 各页面的日期输入默认跟到数据最新交易日（不再写死某个区间）；
 * 用户手动改过之后就不再自动覆盖，尊重用户选择。
 * 同时给出数据边界提示与 min/max 约束。
 */
const DATE_TARGETS = {
  run: { start: 'input[name="start"]', end: 'input[name="end"]', hint: '#runDateHint' },
  opt: { start: '#optStart', end: '#optEnd', hint: '#optDateHint' },
  // 多标的页原来没有边界提示：数据更新到 2026 年而结束日还停在旧值时，
  // 页面看不出「少算了一段」。
  ma: { start: '#maStart', end: '#maEnd', hint: '#maDateHint' },
  // 稳健性页原来没有日期控件，后端一直用写死的 2022-01-01~2025-12-31
  rb: { start: '#rbStart', end: '#rbEnd', hint: '#rbDateHint' },
  // 因子分析同样缺日期控件，连 2026 年的数据都没进检验
  fa: { start: '#faStart', end: '#faEnd', hint: '#faDateHint' },
};

function setupDateControls() {
  const d = state.meta && state.meta.data;
  if (!d) return;
  const first = d.first_date;
  const last = d.last_date;

  Object.entries(DATE_TARGETS).forEach(([key, cfg]) => {
    const sEl = $(cfg.start);
    const eEl = $(cfg.end);
    if (!eEl) return;

    // 用户手动改过结束日期后，就不再自动跟随最新（尊重用户意图）
    if (!eEl.dataset.bindPick) {
      eEl.dataset.bindPick = '1';
      eEl.addEventListener('change', () => { eEl.dataset.userPicked = '1'; });
    }
    if (sEl && !sEl.dataset.bindPick) {
      sEl.dataset.bindPick = '1';
      sEl.addEventListener('change', () => { sEl.dataset.userPicked = '1'; });
    }

    // 约束可选范围：不能早于数据首日，也不能晚于最新交易日
    if (sEl) { sEl.min = first; sEl.max = last; }
    eEl.min = first;
    eEl.max = last;

    // 若当前结束日期已超出数据范围（例如换了新数据），自动回收
    if (eEl.value && eEl.value > last) eEl.value = last;
    if (sEl && sEl.value && sEl.value > last) sEl.value = first;

    /* 默认跟到最新数据。
       原来结束日期写死在 HTML 里（2025-12-31），数据更新到 2026 年也不变，
       页面看起来就像静态的。这里分两种情况：
         · 用户从没碰过这个日期（等于 HTML 默认值）→ 直接用最新交易日
         · 用户手动选过更早的日期 → 尊重用户选择，不覆盖
       用 dataset.userPicked 区分，避免每次刷新都把用户的区间改掉。 */
    if (eEl.dataset.userPicked !== '1') {
      if (!eEl.value || eEl.value < last) eEl.value = last;
    }

    // 提示当前数据截止到哪天、与默认口径差多少
    if (cfg.hint) {
      const h = $(cfg.hint);
      if (h) {
        const usingLatest = eEl.value === last;
        h.innerHTML = usingLatest
          ? `当前使用<b>最新数据</b>（截至 ${last}），结果会随数据更新而变化。`
          : `数据已更新至 <b>${last}</b>；当前结束日期为 ${eEl.value}，`
            + `如需用满数据请把结束日期改为 ${last}。`;
        h.className = 'date-hint' + (usingLatest ? ' is-latest' : '');
      }
    }
  });

  /* 已移除「用最新数据」按钮：结束日期默认就跟到最新交易日，
     按钮只在「手动改过之后想一键回到最新」时有意义，场景太少、
     占着一行排版空间。想回到最新直接刷新页面即可——页面加载时
     userPicked 标记会重置，日期自动回到最新。 */
}

/* 首屏顶部的主策略切换条。

   为什么放在 KPI 上方：首屏所有数字都来自主策略，
   「当前是谁」和「怎么换」必须紧挨着数字，否则读者看完数字才去别的页
   改主策略，回来发现数字变了却不知道为什么。

   两个下拉项之外的信息：
     · 主策略若还没有任何回测记录，要提示「跑到设置页跑一次」，
       否则切换后首屏会变成兜底显示别的策略，看起来像没切换成功。 */
function renderPrimaryBar() {
  const bar = $('#primaryBar');
  if (!bar) return;

  const meta = state.meta || {};
  const ov = state.overview || {};
  const strs = state.strategies || [];
  const primary = meta.primary_strategy || '';
  const cur = strs.find(s => s.strategy_id === primary);
  const perf = ov.perf || {};

  const nameEl = $('#pbName');
  if (nameEl) nameEl.textContent = cur ? cur.name : (primary || '未设置');

  const badge = $('#pbBadge');
  if (badge) {
    badge.textContent = cur && cur.custom ? '自定义' : '内置';
    badge.className = 'pb-badge' + (cur && cur.custom ? ' is-custom' : '');
  }

  /* 提示：主策略有没有可展示的回测记录。
     首屏目前展示的策略若与主策略不同，说明主策略还没跑过。 */
  const noteEl = $('#pbNote');
  if (noteEl) {
    if (!cur) {
      noteEl.textContent = '策略表中找不到它，请重新选择';
      noteEl.className = 'pb-note warn';
    } else if (perf.strategy_id && perf.strategy_id !== primary) {
      noteEl.textContent = '该策略还没有回测记录，下方暂时显示的是其他策略';
      noteEl.className = 'pb-note warn';
    } else {
      noteEl.textContent = '';
      noteEl.className = 'pb-note';
    }
  }

  // 下拉：按内置在前、自定义在后排列，便于找
  const sel = $('#pbSelect');
  if (sel) {
    const ordered = strs.slice().sort((a, b) => {
      const ca = a.custom ? 1 : 0, cb = b.custom ? 1 : 0;
      return ca - cb;
    });
    sel.innerHTML = ordered.map(s =>
      `<option value="${s.strategy_id}"${s.strategy_id === primary ? ' selected' : ''}>`
      + `${s.name}${s.custom ? '（自定义）' : ''}</option>`).join('');
  }

  const go = $('#pbGo');
  if (go && !go.dataset.bound) {
    go.dataset.bound = '1';
    go.onclick = async () => {
      const selEl = $('#pbSelect');
      const target = selEl && selEl.value;
      /* 当前主策略必须**点击时实时读取**，不能用渲染时捕获的闭包变量。
         这个按钮只绑定一次（dataset.bound），闭包里的 primary 永远停在
         第一次渲染时的值。后果：从 A 切到 B 成功，再想切回 A 时，
         闭包里 primary 还是 A，于是判定「已经就是当前主策略」直接返回，
         点完什么都不发生——数字自然不变。 */
      const now = ((state.meta || {}).primary_strategy) || '';
      if (!target) return;
      if (target === now) {
        toast('已经就是当前主策略');
        return;
      }
      if (typeof window.setPrimaryStrategy === 'function') {
        await window.setPrimaryStrategy(target, go);
      }
      go.disabled = false;
    };
  }
}

function renderKpi(m) {
  /* 首页第一屏要回答「跑出了什么」，所以四个数字取自「首屏展示的那次回测」，
     而不是因子数/策略数这类元信息。元信息降到下面「系统概览」表里。
     选取规则见后端 _pick_main_run：优先用满数据区间的最新一次单次回测，
     不绑定任何外部文档——换区间重跑后首屏自动跟着变。 */
  const p = state.overview && state.overview.perf;
  const s = (p && p.strategy) || {};
  const b = (p && p.benchmark) || {};
  const has = s.cum_return !== undefined && s.cum_return !== null;

  if (!has) {
    /* 还没有任何回测记录时退回元信息，避免首页出现四个「—」。
       副标题不能写死「顺势 4 + 逆势 1 + 合成 1」：
       加了自定义策略后这个拆分就与总数矛盾了。
       改为按实际策略表统计「内置/自定义」。 */
    const strs = state.strategies || [];
    const nCus = strs.filter(x => x.custom).length;
    const nBuiltin = strs.length - nCus;
    const stratSub = strs.length
      ? `内置 ${nBuiltin}${nCus ? ` + 自定义 ${nCus}` : ''}`
      : '尚未加载策略表';
    const facs = state.factors || [];
    const cats = [];
    facs.forEach(f => { if (!cats.includes(f.category)) cats.push(f.category); });
    const facSub = cats.length ? cats.join(' / ') : '尚未加载因子表';

    const kpis = [
      { label: '因子总数', value: m.factor_count, sub: facSub, accent: true },
      { label: '策略总数', value: m.strategy_count, sub: stratSub },
      { label: '数据条数', value: m.data.rows, sub: `${m.data.first_date} ~ ${m.data.last_date}` },
      { label: '运行记录', value: m.runs, sub: '每次运行独立 run_id' },
    ];
    $('#kpiRow').innerHTML = kpis.map(k => kpiHtml(k)).join('');
    return;
  }

  const period = p.period || {};
  const excess = p.excess;
  /* 主页展示的是**主策略**的数据，所以要同时给出：
       · 策略名（否则读者不知道这串数字属于谁）
       · 「主策略」标注（否则与普通策略混淆）
     后端 _pick_main_run 已优先取主策略的记录；只有当主策略
     一次都没跑过时才会退回别的策略，那时 is_primary 为 false，
     改用「非主策略」的提示徽标，不能硬标成主策略。 */
  const pname = p.strategy_name
    || (state.strategies.find(x => x.strategy_id === p.strategy_id) || {}).name
    || '首屏策略';
  const isPrimary = p.is_primary === true;
  const badge = isPrimary ? '主策略' : '';
  const badgeKind = isPrimary ? 'is-primary' : 'is-fallback';
  const kpis = [
    {
      label: `${pname} 累计收益`,
      badge,
      badgeKind,
      value: pct(s.cum_return),
      sub: isPrimary
        ? `买入持有 ${pct(b.cum_return)}`
        : `买入持有 ${pct(b.cum_return)}（主策略暂无记录，此为其他策略）`,
      delta: b.cum_return !== undefined && b.cum_return !== null
        ? (s.cum_return - b.cum_return) : null,
      deltaText: '超额',
      accent: true,
      pos: (s.cum_return || 0) > 0,
    },
    {
      label: '最大回撤',
      /* 回撤用风险色（负数标红），不用 pct()：
         pct() 会把 -12.62% 标成绿色，在中国配色里等于「跌了」，
         而回撤本身就是「跌了多少」，语义会打架。 */
      value: pctRisk(s.max_drawdown),
      sub: `买入持有 ${pctRisk(b.max_drawdown)}`,
      // 回撤是负数，改善幅度用「少亏多少」表达，避免正负号绕晕读者
      delta: (b.max_drawdown !== undefined && b.max_drawdown !== null)
        ? (s.max_drawdown - b.max_drawdown) : null,
      deltaText: '少亏',
      pos: true,
    },
    {
      label: '夏普比率',
      value: num(s.sharpe, 3),
      sub: `买入持有 ${num(b.sharpe, 3)}`,
    },
    {
      label: '交易笔数',
      value: s.trade_count === null || s.trade_count === undefined
        ? '—' : Math.round(s.trade_count),
      sub: `成本 ${money(s.total_cost)} 元`,
    },
  ];
  $('#kpiRow').innerHTML = kpis.map(k => kpiHtml(k)).join('')
    + staleNote(period, p);
  bindStaleRerun();
}

/* 首屏结果与数据是否对齐。

   正常情况下会在 boot 阶段自动重跑，所以走进来时通常已经是最新，
   只显示一行普通说明。只有三种情况还需要提醒用户：
     · 自动刷新被关掉了（hl.auto_off）
     · 自动刷新失败（bootRefreshError）
     · 重跑后仍然落后（例如结束日被原始配置限制在某个更早的日期）
   —— 分别给出原因与对应的操作，而不是笼统一句「请重跑」。 */
function staleNote(period, p) {
  const ov = state.overview || {};
  const hl = (state.meta && state.meta.headline) || {};
  const dataLast = ov.data_last || hl.data_last
    || (state.meta && state.meta.data && state.meta.data.last_date);
  const runEnd = period && period.end;
  const start = (period && period.start) || '';

  const plain = `<div class="kpi-note">评价区间 ${start} ~ ${runEnd || ''}，
        含交易成本；点击下方「结果比较」看净值曲线与逐笔明细。</div>`;

  if (!dataLast || !runEnd || dataLast <= runEnd) return plain;

  const gap = gapDays(runEnd, dataLast);
  const tail = '回测不会随数据自动重算，想看到含最新数据的结果需要重跑一次。';
  let cause = '';
  let action = `<button type="button" class="link-btn" id="rerunLatest"
        data-last="${dataLast}">去「设置与运行」按最新数据重跑 →</button>`;

  if (bootRefreshError) {
    cause = `自动重跑没有成功（${bootRefreshError}）。`;
  } else if (hl.auto_off) {
    cause = '「随数据自动刷新」已关闭，所以数据更新后不会自动重算。';
    action = `<button type="button" class="link-btn" id="rerunLatest"
        data-last="${dataLast}">立即重跑 →</button>
      <button type="button" class="link-btn" id="autoOn">重新开启自动刷新</button>`;
  } else if (hl.can_refresh) {
    // 可以刷新却没刷 = 多半是用户在别处刚触发过运行，给个手动入口
    cause = '本次打开页面时没有自动重算。';
  } else {
    cause = '这一条记录的配置无法复用，需要手动跑一次。';
  }

  return `<div class="kpi-note is-stale">
      <b>以上结果止于 ${runEnd}，${gap === 1 ? dataLast + ' 这 1 天' : '之后的 ' + gap + ' 天'}尚未计入。</b>
      ${cause}${cause ? tail : ''}
      ${action}
    </div>`;
}

/* 落后提示上的两个按钮。
   「立即重跑」直接调后端按原配置重算（0.2 秒级），比让用户跳到运行页
   自己确认更符合「我只想它跟着数据动」的诉求；
   「重新开启自动刷新」清掉标记文件，下次打开页面恢复自动重跑。 */
function bindStaleRerun() {
  const btn = $('#rerunLatest');
  if (btn) {
    btn.onclick = async () => {
      if (btn.disabled) return;
      btn.disabled = true;
      btn.textContent = '重算中…';
      bootRefreshError = null;
      try {
        const r = await api('/api/refresh_headline', { method: 'POST' });
        if (r && r.error) throw new Error(r.error);
        toast(`已按最新数据重算：${(r.period || {}).start || ''} ~ ${(r.period || {}).end || ''}`);
        await reloadAfterRefresh();
      } catch (e) {
        bootRefreshError = e.message;
        toast('重算失败：' + e.message, 5000);
        renderKpi(state.meta);
        bindStaleRerun();
      }
    };
  }

  const on = $('#autoOn');
  if (on) {
    on.onclick = async () => {
      try {
        await api('/api/auto_refresh', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ off: false }),
        });
        if (state.meta && state.meta.headline) state.meta.headline.auto_off = false;
        toast('已重新开启：以后数据更新，首屏会自动重跑');
        renderKpi(state.meta);
        bindStaleRerun();
      } catch (e) {
        toast('操作失败：' + e.message, 4000);
      }
    };
  }
}

/* 重跑完成后统一刷新受影响的数据，避免首屏数字与下方列表不一致 */
async function reloadAfterRefresh() {
  const [meta, runs, ov] = await Promise.all([
    api('/api/meta'), api('/api/runs'), api('/api/overview').catch(() => null),
  ]);
  state.meta = meta;
  state.runs = runs.runs;
  state.overview = ov;
  bootRefreshError = null;
  renderOverview();
  renderRecentRuns();
  fillRunSelects();
  if (typeof renderPageMap === 'function') renderPageMap();
}

/* 两个 YYYY-MM-DD 之间差多少自然日（用于「结果比数据晚几天」）。
   只做自然日相减，不去推交易日——交易日要考虑节假日，算错反而误导。 */
function gapDays(from, to) {
  const a = new Date(from + 'T00:00:00');
  const b = new Date(to + 'T00:00:00');
  if (isNaN(a) || isNaN(b)) return '?';
  return Math.round((b - a) / 86400000);
}

/* 成本参数的可读描述。取不到返回值时给一句占位，
   不返回写死的「万三 / 0.05%」——那正是要和引擎脱钩的东西。
   佣金按「万 N」表述（3‱ 这种写法中文读者反而要多想一步）。 */
function costSummary(c) {
  if (!c || c.commission_rate === undefined) return '见 config.json';
  const rate = r => {
    const wan = Number(r) * 10000;   // 0.0003 → 3，即「万 3」
    const s = Math.abs(wan - Math.round(wan)) < 1e-9
      ? String(Math.round(wan)) : wan.toFixed(2);
    return s;
  };
  const parts = [`佣金万 ${rate(c.commission_rate)}`];
  if (c.minimum_commission !== undefined && c.minimum_commission !== null) {
    parts.push(`最低 ${Number(c.minimum_commission)} 元`);
  }
  if (c.slippage_rate !== undefined && c.slippage_rate !== null) {
    // 滑点常被写成百分比，0.0005 → 0.05%
    parts.push(`滑点 ${(Number(c.slippage_rate) * 100).toFixed(2)}%`);
  }
  return parts.join(' + ');
}

function kpiHtml(k) {
  const d = (k.delta !== null && k.delta !== undefined)
    ? `<span class="kpi-delta ${k.delta >= 0 ? 'up' : 'down'}">
         ${k.deltaText} ${k.delta >= 0 ? '+' : ''}${(k.delta * 100).toFixed(2)}pt
       </span>` : '';
  // badge：标签旁的小徽标（如「主策略」）。不是所有 KPI 都需要，故可选。
  const badge = k.badge
    ? `<span class="kpi-badge ${k.badgeKind || ''}">${k.badge}</span>` : '';
  return `
    <div class="kpi ${k.accent ? 'accent' : ''}">
      <div class="label">${k.label}${badge}</div>
      <div class="value">${k.value}${d}</div>
      <div class="sub">${k.sub}</div>
    </div>`;
}

/* 首屏这次回测的身份：策略 + 评价区间。
   原来表格里没有这一行，读者只能从 KPI 标签里猜「这是谁的结果」。 */
function perfLine() {
  const p = (state.overview || {}).perf;
  if (!p || !p.strategy_id) return '尚无回测记录';
  const nm = p.strategy_name
    || (state.strategies.find(x => x.strategy_id === p.strategy_id) || {}).name
    || p.strategy_id;
  const per = p.period || {};
  const tag = p.is_primary === true ? '（主策略）' : '（非主策略）';
  return `${nm}${tag}　${per.start || '?'} ~ ${per.end || '?'}`;
}

/* 数据范围要区分「全部日线」与「实际参与评价的部分」。
   本地 csv 从 2019 起是给因子预热用的，评价区间从 warmup_start 才开始。
   两个数字混在一起报，会让人误以为回测覆盖了 1900 个交易日。 */
function dataRangeText() {
  const d = (state.meta || {}).data || {};
  const ws = d.warmup_start || '';
  const last = d.last_date || '';
  // 评价区间的条数 = 总条数 - 预热段条数
  const evaluated = (typeof d.rows === 'number' && typeof d.warmup_before === 'number')
    ? Math.max(0, d.rows - d.warmup_before) : null;
  if (!ws) {
    return `${d.first_date} ~ ${last}（${d.rows} 条）`;
  }
  const head = `评价区间 ${ws} ~ ${last}`
    + (evaluated !== null ? `（${evaluated} 个交易日）` : '');
  const tail = d.warmup_before
    ? `；${ws} 之前另有 ${d.warmup_before} 条仅用于因子预热`
    : '';
  return head + tail;
}

function renderOverview() {
  const m = state.meta;
  renderPrimaryBar();
  renderKpi(m);
  /* 元信息表全部取自接口，不写死数字：
     换因子表、换策略版本、改成本参数后，这里要跟着变，
     否则页面会成为一份「过期说明书」。 */
  const nFac = m.factor_count;
  const nStr = m.strategy_count;
  /* 版本号归属：接口只给了一个 version，但因子表与策略库各自有版本，
   不能都标成同一个数。策略版本从策略定义里取（strategy_catalog 会带），
   取不到就不显示版本，宁缺勿错。 */
const strVers = [...new Set((state.strategies || [])
  .map(s => s.version).filter(Boolean))];
const strVerText = strVers.length === 1 ? `版本 ${strVers[0]}` : '';

const rows = [
    ['标的（资产池）', m.data.asset],
    // 首屏这次跑的是谁、什么区间：这是读者最先想知道的，原来缺这一行
    ['首屏回测', perfLine()],
    /* 数据条数必须分成两段说清。
       原来写「2019-02-01 ~ 2026-12-04（1900 条）」，可 1900 条里有 708 条
       是给因子预热用的，真正参与评价的只有 2022-01-01 起的部分。
       混在一起会让人以为回测跑了 1900 个交易日。 */
    ['数据范围', dataRangeText()],
    ['数据口径', m.data.adjust + '，日频'],
    ['因子表', `${nFac} 个因子`],
    ['策略库', `${nStr} 个策略${strVerText ? '（' + strVerText + '）' : ''}`],
    ['成交规则', 'T 日收盘出信号 → T+1 开盘成交'],
    ['成本参数', costSummary(m.cost)],
    // 这两行原先用的是方法论术语，普通读者读不懂，换成一句人话
    ['收益怎么算', `当日总资产（持仓市值 + 现金），年化按 ${m.data.trading_days || 252} 个交易日折算`],
  ];
  $('#metaTable').innerHTML = rows.map(([k, v]) =>
    `<tr><td>${k}</td><td>${v}</td></tr>`).join('');

  /* 作业身份信息（编号/主题）与字段列表对读者价值低，
     但又不能不写，折叠起来以免把左栏撑得过高、右栏大片留白。 */
  const extra = [
    ['提交单元', m.submitter || 'G01（何德标，单人）'],
    ['主题', m.topic || 'T02 择时 / T02.01 趋势跟随'],
    ['数据字段', m.data.fields.join('、')],
  ];
  const ex = $('#metaExtra');
  if (ex) {
    ex.innerHTML = extra.map(([k, v]) =>
      `<tr><td>${k}</td><td>${v}</td></tr>`).join('');
  }
  const toggle = $('#metaToggle');
  if (toggle) {
    toggle.onclick = () => {
      const t = $('#metaExtraWrap');
      if (!t) return;
      t.hidden = !t.hidden;
      toggle.textContent = t.hidden ? '展开作业信息与字段' : '收起作业信息与字段';
    };
  }
  // 浏览顺序快捷入口
  $$('.nh-step').forEach(el => el.onclick = () => switchView(el.dataset.goto));

  // 数据新鲜度提示：明确告诉使用者数据截止到哪一天、文件何时更新
  const box = $('#dataFresh');
  if (box) {
    const lag = m.data.stale_days;
    const d = m.data;
    /* 「距今 N 天」单独看会误导：周六看数据说「距今 1 天」，
       读者会以为漏取了周五或今天的行情。后端给了「最近应有交易日」
       （expect_last）与是否已对齐（up_to_date），据此分三种说法：
         · 已对齐        → 写在括号里，说明为什么今天没有更新的数据
         · 确实落后      → 明确写「落后 N 天」并说明预期日期
         · 判断不了      → 退回中性的「距今 N 天」 */
    const up = d.up_to_date;
    let lagText;
    if (up === true) {
      lagText = d.expect_reason ? `（${d.expect_reason}）` : '（含最新交易日）';
    } else if (up === false && d.expect_last) {
      lagText = `（落后于应有的 ${d.expect_last}）`;
    } else {
      lagText = lag === null ? ''
        : (lag <= 0 ? '（含最新交易日）' : `（距今 ${lag} 天）`);
    }
    const behind = up === false;
    const cls = behind ? 'warn' : '';

    /* 预热余量：取数按「最近 N 根」返回，起点会随更新前移。
       若余量不足，回测会在不报错的情况下少算前几十天，必须显式提示。 */
    const spare = d.warmup_spare;
    let warmHtml = '';
    if (spare !== undefined && spare !== null) {
      const lowCls = spare < 0 ? 'danger' : (spare < 30 ? 'alert' : '');
      const txt = spare < 0
        ? `起点已不足以支撑 ${d.warmup_need} 条预热，回测结果会偏`
        : `预留 ${spare} 条预热余量`;
      warmHtml = `<span class="fresh-warm ${lowCls}" title="回测从 ${d.warmup_start} 开始，引擎需要在此前再取 ${d.warmup_need} 个交易日计算因子">${txt}</span>`;
    }

    box.className = 'fresh-bar ' + (spare !== undefined && spare !== null && spare < 30 ? 'warn' : cls);
    /* 数据与结果是否对齐：这句是本页最实用的信息。
       「数据已更新」和「页面上的数字已包含新数据」是两件事，
       混在一起说会让用户改完数据却看不出页面变化。 */
    const runEnd = (state.overview && state.overview.perf
                    && state.overview.perf.period
                    && state.overview.perf.period.end) || '';
    const aligned = runEnd && runEnd === d.last_date;
    const g = runEnd ? gapDays(runEnd, d.last_date) : '?';
    const alignHtml = !runEnd ? ''
      : aligned
        ? `<span class="fresh-align ok">首屏结果已用满数据（止于 ${runEnd}）</span>`
        : `<span class="fresh-align stale">首屏结果止于 ${runEnd}，比数据早 ${g} 天</span>`;

    box.innerHTML = `
      <div class="fresh-main">
        <span class="fresh-dot"></span>
        <b>数据截止 ${d.last_date}</b>
        <span class="fresh-lag">${lagText}</span>
        <span class="fresh-meta">
          ${d.rows} 条日线 · 文件更新于 ${d.file_mtime || 'NA'}
        </span>
        ${alignHtml}
        ${warmHtml}
      </div>
      <button class="ghost fresh-btn" id="refreshData">更新数据</button>
      ${behindHint(d)}`;
    $('#refreshData').onclick = refreshData;
  }

  renderRecentRuns();
  // 数据边界可能变化（如刚点过「更新数据」），每次渲染都同步日期控件
  setupDateControls();
}

/* 真的落后时补一句「该怎么办」。
   只在 up_to_date === false 时出现：这时用户最需要知道的是
   「点更新数据」还是「上游还没发布」，而不是一个干巴巴的日期。 */
function behindHint(d) {
  if (d.up_to_date !== false || !d.expect_last) return '';
  return `<div class="fresh-behind">
      按日历推算应该有 <b>${d.expect_last}</b> 的日线，本地还没有。
      先点右侧「更新数据」；若仍然没有，多为上游尚未收盘或当日休市。
    </div>`;
}

/* 现场向上游接口拉最新行情。这是系统唯一联网的操作，由用户主动触发。 */
async function refreshData() {
  const btn = $('#refreshData');
  if (!btn || btn.disabled) return;
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = '取数中…';
  try {
    const r = await api('/api/refresh_data', { method: 'POST' });
    if (r.error) throw new Error(r.error);
    const d = r.data;
    toast(`数据已更新至 ${d.last_date}，共 ${d.rows} 条`);
    /* 取完数要同时刷新 meta 与 overview：
       meta 决定「数据截止/预热余量」，overview 决定「首屏结果止于哪天」。
       只刷 meta 会让「首屏结果比数据早 N 天」那句提示用旧值，
       刚更新完数据却仍然说落后，看起来像更新没生效。 */
    const [meta, ov] = await Promise.all([
      api('/api/meta'), api('/api/overview'),
    ]);
    state.meta = meta;
    state.overview = ov;
    renderOverview();
  } catch (e) {
    toast('更新失败：' + e.message + '（可手动运行 python build/fetch_universe.py）', 6000);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

/* 运行记录：按策略分组，组内按实验类型折叠，每条可删除 */
function renderRecentRuns() {
  const box = $('#recentRuns');
  if (!state.runs.length) {
    box.innerHTML = '<div class="empty">还没有运行记录，请到「设置与运行」发起一次回测</div>';
    return;
  }

  const ov = state.overview;
  const byStrat = (ov && ov.by_strategy) || null;
  if (!byStrat) return renderRunsFlat(box);

  const nameOf = sid =>
    (state.strategies.find(s => s.strategy_id === sid) || {}).name || sid || '—';

  /* 回测本来就是分策略跑的，所以外层按策略分组：
     用户先找「哪个策略」，再看「这个策略跑过哪几类实验」。
     组内每条记录一行，右侧有删除按钮。 */
  const total = ov.run_total;
  const trash = ov.trash_count || 0;

  box.innerHTML = `
    <div class="run-scope">
      共 <b>${total}</b> 条记录，分属 <b>${byStrat.length}</b> 个策略。
      点任一记录直接在「结果比较」中打开；右侧 <b>删除</b> 会移入回收站（可恢复）。
      ${trash ? `回收站现有 <b>${trash}</b> 条，<a href="#" id="openTrash">查看</a>。` : ''}
    </div>`
    + byStrat.map((s, si) => {
      const uname = nameOf(s.strategy_id);
      const poolTag = s.is_pool
        ? '<span class="strat-tag">资产池</span>' : '';
      // 不再有「报告口径」这种身份标记：所有运行同等地位
      const curTag = '';

      /* 组内再按实验类型折一层：
         主策略有 17 条，全平铺要滚很久；按「主方案 / 成本 / 阈值…」
         归类后，每类占一行，点开才展开。只有 1 条的类别直接显示，不必折叠。 */
      const byKind = {};
      s.runs.forEach(r => {
        (byKind[r.batch_name] = byKind[r.batch_name] || []).push(r);
      });
      /* 普通单次回测排最前（那是最常用的），其余实验类按原顺序。
         不再有「主方案」这个身份。 */
      const FIRST = ['单次回测'];
      const kinds = Object.keys(byKind).sort((a, b) => {
        const ia = FIRST.indexOf(a), ib = FIRST.indexOf(b);
        if (ia >= 0 || ib >= 0) return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
        return 0;
      });

      const body = kinds.map((k, ki) => {
        const rs = byKind[k];
        /* 单条类别不再折叠（折叠反而多一次点击），
           用一个小标题标明它属于哪一类。
           注意：既然小标题已经写了类别，卡片内就不再重复显示同一个标签，
           否则一行里会出现两次「B 样本复算」。 */
        if (rs.length === 1) {
          return `<div class="kind-single">
              <span class="kind-label">${k}</span>
            </div>` + runRowHtml(rs[0], si, 0, true);
        }
        const gh = `hb-${si}-${ki}`;
        return `
          <div class="kind-head" data-toggle-kind="${gh}">
            <span class="kind-caret">▸</span>
            <span class="kind-name">${k}</span>
            <span class="kind-count">${rs.length} 条</span>
          </div>
          <div class="kind-body" id="${gh}" hidden>
            ${rs.map((r, ri) => runRowHtml(r, si, ri)).join('')}
          </div>`;
      }).join('');

      return `
      <div class="strat-group" data-strat="${s.strategy_id}">
        <div class="strat-head" data-toggle-strat="${si}">
          <span class="strat-caret">▾</span>
          <span class="strat-name">${uname}</span>
          ${poolTag}${curTag}
          <span class="strat-count">${s.run_count} 条</span>
        </div>
        <div class="strat-body" id="sb-${si}">
          ${body}
        </div>
      </div>`;
    }).join('');

  /* 策略组折叠 */
  $$('.strat-head', box).forEach(h => h.onclick = e => {
    if (e.target.closest('.btn-del')) return;
    const body = document.getElementById('sb-' + h.dataset.toggleStrat);
    if (!body) return;
    body.hidden = !body.hidden;
    h.querySelector('.strat-caret').textContent = body.hidden ? '▸' : '▾';
  });

  /* 组内「实验类型」二级折叠 */
  $$('.kind-head', box).forEach(h => h.onclick = e => {
    if (e.target.closest('.btn-del')) return;
    const b = document.getElementById(h.dataset.toggleKind);
    if (!b) return;
    b.hidden = !b.hidden;
    h.querySelector('.kind-caret').textContent = b.hidden ? '▸' : '▾';
  });

  /* 点击记录行 → 打开该结果（删除按钮除外） */
  $$('.run-row', box).forEach(el => el.onclick = e => {
    if (e.target.closest('.btn-del')) return;
    selectRun(el.dataset.run);
    switchView('result');
  });

  /* 删除 */
  $$('.btn-del', box).forEach(btn => btn.onclick = e => {
    e.stopPropagation();
    askDeleteRun(btn.dataset.run, btn.dataset.label);
  });

  const ot = $('#openTrash');
  if (ot) ot.onclick = e => { e.preventDefault(); showTrash(); };
}

function runRowHtml(r, si, ri, hideKind) {
  const KIND = {
    '单次回测': 'k-teal', '多策略横向对比': 'k-blue',
    '成本敏感性': 'k-amber', 'ADX 阈值敏感性': 'k-amber',
    '参数敏感性': 'k-amber', '基准样本核对': 'k-purple',
  };
  const kc = KIND[r.batch_name] || 'k-gray';

  /* 主标题直接用后端生成的 label：「策略名 · 区间 · 参数差异」。
     这样一行就够读出「哪一次运行」，不必再点进去看 run_id。
     批次名（单次回测 / 成本敏感性 …）降为辅助标签，放在左侧。 */
  const title = r.label || nameOf_(r.strategy_id);
  const p = r.period ? `${r.period.start} ~ ${r.period.end}` : '';
  // label 里已含区间与参数，这里只在缺 label 时兜底显示
  const meta = r.label ? '' : `${p}${r.params_brief
    ? ` · <span class="run-params">${r.params_brief}</span>` : ''}`;

  return `
    <div class="run-row" data-run="${r.run_id}">
      <div class="run-main">
        <div class="run-title">
          ${hideKind ? '' : `<span class="run-kind ${kc}">${r.batch_name}</span>`}
          <span class="run-name">${title}</span>
        </div>
        ${meta ? `<div class="rmeta">${meta}</div>` : ''}
        <div class="rid">${r.run_id}</div>
      </div>
      <div class="run-side">
        <span class="rmeta">${r.mtime.slice(5, 16)}</span>
        <button class="ghost btn-del" data-run="${r.run_id}"
                data-label="${title}"
                title="移入回收站（可恢复）">删除</button>
      </div>
    </div>`;
}

function nameOf_(sid) {
  return (state.strategies.find(s => s.strategy_id === sid) || {}).name || sid || '—';
}

/* 拿不到 overview 时的降级渲染（保持可用，不报错） */
function renderRunsFlat(box) {
  const nameOf = sid =>
    (state.strategies.find(s => s.strategy_id === sid) || {}).name || sid || '—';
  box.innerHTML = state.runs.slice(0, 15).map(r => `
    <div class="run-row" data-run="${r.run_id}">
      <div class="run-main">
        <div class="run-title"><span class="run-name">${nameOf(r.strategy_id)}</span></div>
        <div class="rid">${r.run_id}</div>
      </div>
      <div class="run-side"><span class="rmeta">${r.mtime.slice(5, 16)}</span></div>
    </div>`).join('');
  $$('.run-row', box).forEach(el => el.onclick = () => {
    selectRun(el.dataset.run); switchView('result');
  });
}

/* 删除确认：先说清后果，再让用户确认 */
function askDeleteRun(runId, label) {
  /* 不再有「报告引用」这种特殊保护：任何运行都可由同一区间与策略重跑得到，
     删除的后果只有「需要重跑一次」，因此统一给出中性提示。 */
  const warn = '<div class="dlg-note">删除后可在「回收站」恢复，不会立刻彻底消失。'
    + '需要复现时按同一策略与区间重跑即可。</div>';
  openDialog({
    title: '删除这条运行记录？',
    body: `<div class="dlg-rid">${label || ''}</div>
           <div class="dlg-rid mono">${runId}</div>
           ${warn}`,
    okText: '移入回收站',
    danger: true,
    onOk: async () => {
      await api('/api/run?run_id=' + encodeURIComponent(runId),
                { method: 'DELETE' });
      toast('已移入回收站');
      await refreshRunsAll();
    },
  });
}

/* 删除/恢复后：重拉 runs 与 overview，保持两处一致 */
async function refreshRunsAll() {
  const [runs, ov] = await Promise.all([
    api('/api/runs'), api('/api/overview').catch(() => null),
  ]);
  state.runs = runs.runs;
  state.overview = ov;
  renderRecentRuns();
  fillRunSelects();
  // 若当前选中记录已被删掉，回退到第一条
  if (!state.runs.some(r => r.run_id === state.currentRunId)) {
    if (state.runs.length) selectRun(state.runs[0].run_id);
  }
}

/* 回收站 */
async function showTrash() {
  const d = await api('/api/trash');
  const list = d.trash || [];
  const body = list.length
    ? `<div class="trash-tip">
         这里是被删除的记录，文件仍在 results/_trash/ 下。
         <b>恢复</b>可放回原位置；<b>彻底删除</b>才是真正销毁，无法撤销。
       </div>
       <div class="trash-list">${list.map(t => `
        <div class="trash-item">
          <div class="ti-main">
            <div class="ti-name">${t.trash_name.split('__')[0]}</div>
            <div class="ti-meta">${(t.size / 1024).toFixed(0)} KB ·
              删除于 ${t.trash_name.split('__')[1] || t.mtime}</div>
          </div>
          <div class="ti-act">
            <button class="ghost btn-restore" data-n="${t.trash_name}">恢复</button>
            <button class="ghost btn-purge" data-n="${t.trash_name}">彻底删除</button>
          </div>
        </div>`).join('')}</div>
       <div class="trash-all">
         <button class="ghost btn-purge-all" data-n="">清空回收站（${list.length} 条）</button>
       </div>`
    : '<div class="empty">回收站是空的</div>';

  const doPurge = async name => {
    await api('/api/trash_purge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ trash_name: name }),
    });
    toast(name ? '已彻底删除' : '回收站已清空');
    await refreshRunsAll();
    showTrash();
  };

  openDialog({
    title: `回收站（${list.length} 条）`,
    body,
    okText: '关闭',
    onOk: null,
    afterRender: root => {
      $$('.btn-restore', root).forEach(b => b.onclick = async () => {
        await api('/api/trash_restore', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ trash_name: b.dataset.n }),
        });
        toast('已恢复');
        await refreshRunsAll();
        showTrash();
      });
      /* 彻底删除是不可逆操作，统一走本系统的对话框二次确认，
         不用 window.confirm（样式割裂且无法显示要删的对象）。 */
      $$('.btn-purge', root).forEach(b => b.onclick = () => {
        confirmPurge(`彻底删除这条记录？`, b.dataset.n,
                     b.dataset.n.split('__')[0], () => doPurge(b.dataset.n));
      });
      const all = $('.btn-purge-all', root);
      if (all) all.onclick = () => {
        confirmPurge('清空整个回收站？', '', `${list.length} 条记录`,
                     () => doPurge(''));
      };
    },
  });
}

/* 彻底删除的二次确认：红字警告 + 明示对象 */
function confirmPurge(title, name, label, onOk) {
  openDialog({
    title,
    body: `<div class="dlg-rid">${label}</div>
           <div class="dlg-warn">
             彻底删除会<b>直接从磁盘移除</b>这些文件，无法通过回收站恢复。
             报告若引用了其中的数字，将无法再复现。
           </div>`,
    okText: '确认彻底删除',
    danger: true,
    onOk,
  });
}

/* 参数键名的中文说明（避免界面直接暴露英文键） */
const PARAM_LABEL_APP = {
  ma_d: '均线窗口', roc_d: '动量窗口', adx_n: 'ADX 窗口',
  entry_ma: '入场均线比值', entry_roc: '入场动量下限', entry_adx: '入场 ADX 下限',
  exit_ma: '离场均线比值', exit_adx: '离场 ADX 上限',
  entry_gap: '入场门槛', exit_gap: '离场门槛',
  fast: '快线周期', slow: '慢线周期',
  period: '窗口', nbdev: '标准差倍数', min_width: '最小带宽',
  n: '周期', oversold: '超卖阈值', overbought: '超买阈值',
  entry_score: '入场分数', exit_score: '离场分数',
};
function paramLabelApp(k) {
  return PARAM_LABEL_APP[k] || k;
}

/* ---------------------------------------------------------- 因子库 */
/* 分类按钮按实际因子生成。
   原来写死「全部（13）/ 趋势与动量（9）/ 波动与相关性（2）/ 流动性（2）」，
   加一个自定义因子后这些数字全都不对，而且新类别不会出现在筛选里。 */
function renderFactorFilter() {
  const box = $('#factorFilter');
  if (!box) return;
  const all = state.factors || [];
  const cats = [];
  all.forEach(f => { if (!cats.includes(f.category)) cats.push(f.category); });

  /* 当前筛选指向的类别可能已经不存在了（删掉了该类最后一个因子），
     这时必须退回「全部」——否则列表会空白、按钮也没有一个高亮，
     看起来像页面坏了。 */
  if (state.factorFilter !== 'all' && !cats.includes(state.factorFilter)) {
    state.factorFilter = 'all';
  }
  const cur = state.factorFilter || 'all';

  const items = [{
    key: 'all', label: '全部', n: all.length,
  }].concat(cats.map(c => ({
    key: c, label: c, n: all.filter(f => f.category === c).length,
  })));

  box.innerHTML = items.map(it => `
    <button class="chip${it.key === cur ? ' active' : ''}"
            data-cat="${it.key}">${it.label}（${it.n}）</button>`).join('');

  box.querySelectorAll('.chip').forEach(c => {
    c.onclick = () => {
      box.querySelectorAll('.chip').forEach(x => x.classList.remove('active'));
      c.classList.add('active');
      state.factorFilter = c.dataset.cat;
      renderFactors();
    };
  });
}

function renderFactors() {
  const all = state.factors;
  const list = all.filter(f =>
    state.factorFilter === 'all' || f.category === state.factorFilter);

  renderFactorFilter();

  // 类别说明：切到某个类别时，先解释这类因子在干什么
  const catBox = $('#catNote');
  if (catBox) {
    if (state.factorFilter === 'all') {
      catBox.innerHTML = '';
    } else {
      const c = (state.categories || {})[state.factorFilter] || {};
      /* 自定义类别（用户新建因子时选「自定义」）没有预置说明，
         此时要有兜底，不能显示「自定义：」后面一片空白。 */
      const what = c.what || '这个类别下的因子由你自己定义。';
      const why = c.why ? `<span class="cn-why">${c.why}</span>` : '';
      catBox.innerHTML = `<b>${state.factorFilter}</b>：${what}${why}`;
    }
  }

  // 覆盖说明：哪些因子进了策略、哪些只做检验。数字取自后端反查结果
  const coverBox = $('#coverNote');
  if (coverBox) {
    const cv = state.coverage || {total: all.length, used: 0, unused: 0};
    const un = all.filter(f => !(f.used_by || []).length);
    if (!cv.unused) {
      coverBox.innerHTML = '';
    } else {
      coverBox.innerHTML = `
        <div class="cover-head">
          ${cv.total} 个因子中，<b>${cv.used} 个</b>进入了策略规则，<b>${cv.unused} 个</b>没有。
        </div>
        <div class="cover-body">
          未进策略的是 ${un.map(f => `<b>${f.name}</b>`).join('、')}。
          它们不是漏做，而是<b>不适合直接当买卖条件</b>——
          每个因子的具体原因写在该卡片的「为什么没进策略」里。
          这 ${cv.unused} 个因子仍然完整参与了「因子分析」页的 IC 检验与分层收益检验。
        </div>`;
    }
  }

  $('#factorList').innerHTML = list.map(f => {
    const p = f.plain || {};
    const users = (f.used_by || []).map(id =>
      (state.strategies.find(s => s.strategy_id === id) || {}).name || id);
    const usedByHtml = users.length
      ? `<div class="fused"><b>用于</b>${users.map(n => `<span class="ftag">${n}</span>`).join('')}</div>`
      : `<div class="fused funused"><b>状态</b><span class="ftag tag-unused">未进策略 · 仅作检验</span></div>`;
    const custom = !!f.custom;
    return `
    <div class="factor${users.length ? '' : ' is-unused'}${custom ? ' is-custom' : ''}">
      <div class="fhead">
        <span class="fname">${f.name}</span>
        <span class="fcat">${f.category}</span>
        ${custom ? '<span class="badge-custom">自定义</span>' : ''}
        ${custom ? `<button class="f-del" data-fid="${f.factor_id}" title="删除这个因子">×</button>` : ''}
      </div>
      ${p.analogy ? `<div class="fanalogy">${p.analogy}</div>` : ''}
      <div class="fid">${f.factor_id}</div>

      ${p.explain ? `<div class="fblock"><b>怎么算</b><p>${p.explain}</p></div>` : ''}
      ${custom && f.formula
        ? `<div class="fblock"><b>公式</b><p class="cf-formula-text">${f.formula}</p></div>`
        : ''}
      ${p.howto ? `<div class="fblock"><b>怎么读</b><p>${p.howto}</p></div>` : ''}
      ${p.limit ? `<div class="fblock fwarn"><b>什么时候不管用</b><p>${p.limit}</p></div>` : ''}
      ${!users.length && p.no_strategy
        ? `<div class="fblock fnostrat"><b>为什么没进策略</b><p>${p.no_strategy}</p></div>` : ''}

      ${usedByHtml}

      <div class="fmeta">
        <span>${custom
          ? '公式自定义'
          : `参数 ${Object.entries(f.params || {}).map(([k, v]) => k + '=' + v).join(', ') || '无'}`}</span>
        <span>至少 ${f.lookback} 条日线</span>
        <span>${f.unit || ''}</span>
      </div>
      <div class="fsrc">出处：${f.source || ''}</div>
    </div>`;
  }).join('') || '<div class="empty">这个类别下还没有因子</div>';

  // 删除按钮
  document.querySelectorAll('#factorList .f-del').forEach(btn => {
    btn.onclick = () => deleteCustomFactor(btn.dataset.fid);
  });
}

/* ---------------------------------------------------------- 策略库 */
function renderStrategies() {
  const fname = id => (state.factors.find(f => f.factor_id === id) || {}).name || id;
  /* 页面文案里的数量（「一共算了 N 个读数」「N 套规则」）不能写死：
     加自定义策略后数字会变，写死就成了假话。 */
  document.querySelectorAll('.nFac').forEach(el => {
    el.textContent = (state.factors || []).length;
  });
  document.querySelectorAll('.nStrat').forEach(el => {
    el.textContent = (state.strategies || []).length;
  });
  // 主策略取自后端 settings，不再写死某个 id
  const primary = (state.meta && state.meta.primary_strategy) || '';
  const cnt = $('#stratCount');
  if (cnt) cnt.textContent = state.strategies.length;

  $('#strategyList').innerHTML = state.strategies.map(s => {
    const p = s.plain || {};
    const isMain = s.strategy_id === primary;
    const custom = !!s.custom;
    /* 自定义策略没有 params（阈值就是规则本身），
       此时「当前参数」这一块不该显示成空白，改成显示规则。 */
    const paramsHtml = custom
      ? `<div class="sparams"><b>规则</b>
           <div class="srule">${s.rule || ''}</div></div>`
      : `<div class="sparams"><b>当前参数</b>
           ${Object.entries(s.params || {}).map(([k, v]) =>
             `<span class="ptag">${paramLabelApp(k)}=${v}</span>`).join('')}
         </div>`;
    return `
    <div class="strategy${isMain ? ' is-main' : ''}${custom ? ' is-custom' : ''}">
      <div class="shead">
        <div>
          <div class="sname">${s.name}</div>
          <div class="sid">${s.strategy_id} / v${s.version}</div>
        </div>
        <div class="sbadges">
          ${isMain ? '<span class="badge-main">当前主策略</span>' : ''}
          ${custom ? '<span class="badge-custom">自定义</span>' : ''}
        </div>
      </div>

      ${p.idea ? `<div class="sidea">${p.idea}</div>`
        : (s.description ? `<div class="sdesc">${s.description}</div>` : '')}

      ${p.why ? `<div class="sblock"><b>为什么这样设计</b><p>${p.why}</p></div>` : ''}
      ${p.analogy ? `<div class="sanology">打个比方：${p.analogy}</div>` : ''}
      ${p.cost ? `<div class="sblock swarn"><b>代价 / 风险</b><p>${p.cost}</p></div>` : ''}

      <div class="sfactors">
        <b>用到的因子</b>
        ${(s.factor_ids || []).map(id => `<span class="ftag">${fname(id)}</span>`).join('')}
      </div>
      ${paramsHtml}

      <div class="sops">
        ${isMain ? '' :
          `<button class="ghost s-op" data-op="primary" data-sid="${s.strategy_id}"
                   title="设为当前主策略，各页默认使用它">设为当前</button>`}
        ${custom ? `<button class="ghost s-op" data-op="edit" data-sid="${s.strategy_id}">编辑</button>
                    <button class="ghost s-op s-danger" data-op="del" data-sid="${s.strategy_id}">删除</button>` : ''}
      </div>
    </div>`;
  }).join('');

  // 事件委托：列表会重绘，不能绑在具体按钮上
  $('#strategyList').onclick = e => {
    const btn = e.target.closest('.s-op');
    if (!btn) return;
    const sid = btn.dataset.sid;
    const op = btn.dataset.op;
    if (op === 'primary') return setPrimaryStrategy(sid, btn);
    if (op === 'edit') return editCustomStrategy(sid);
    if (op === 'del') return deleteCustomStrategy(sid);
  };
}

/* ---------------------------------------------------------- 运行表单 */
function fillStrategySelect() {
  const sel = $('#strategySelect');
  sel.innerHTML = state.strategies.map(s =>
    `<option value="${s.strategy_id}">${s.name}（${s.strategy_id}）</option>`).join('');
  /* 默认选中「当前主策略」。主策略来自后端 settings，
     可由用户在「因子与策略」页切换；这里不再假设是策略目录第一条，
     否则用户设了主策略、回到运行页却发现选中的还是别人。 */
  const cat = state.strategies || [];
  const primary = (state.meta && state.meta.primary_strategy) || '';
  const hasPrimary = cat.some(s => s.strategy_id === primary);
  sel.value = hasPrimary ? primary
    : ((cat[0] && cat[0].strategy_id) || 'g01_multi_trend');
  sel.onchange = renderParamRow;
  renderParamRow();
  syncRunFormDefaults();
}

/* 表单默认值与流程说明文字都从后端取，不写死在 HTML 里。
   原来「初始资金 100000 / 佣金 0.0003 / 滑点 0.0005」和
   「预热 60 个交易日 / 手续费按万三 / 写出 7 个文件」都是硬编码，
   一旦引擎默认值或实现改了，页面就会变成一份过期说明书。 */
function syncRunFormDefaults() {
  const f = $('#runForm');
  const m = state.meta || {};
  const c = m.cost || {};
  const d = m.data || {};
  if (!f) return;

  const setV = (name, v) => {
    const el = f.querySelector(`[name="${name}"]`);
    if (!el) return;
    // 用户已经改过就不覆盖，尊重当前输入
    if (el.dataset.userPicked === '1') return;
    if (v !== undefined && v !== null) el.value = v;
  };
  setV('initial_cash', 100000);
  setV('commission_rate', c.commission_rate);
  setV('minimum_commission', c.minimum_commission);
  setV('slippage_rate', c.slippage_rate);

  // 用户动过任一成本输入后，就不再自动回填：
  // 否则改完再切策略，输入会被悄悄重置
  ['commission_rate', 'minimum_commission', 'slippage_rate', 'initial_cash']
    .forEach(name => {
      const el = f.querySelector(`[name="${name}"]`);
      if (el && !el.dataset.bindPick) {
        el.dataset.bindPick = '1';
        el.addEventListener('input', () => { el.dataset.userPicked = '1'; });
      }
    });

  /* 执行规则说明：时间点、成本口径都来自 /api/meta，
     不写成「T 日 15:05 … 手续费按万三」。 */
  const hint = $('#runHint');
  if (hint) {
    const sig = fmtClock(c.signal_time || '15:05:00');
    const fill = fmtClock(c.fill_time || '09:30:00');
    hint.textContent = `T 日 ${sig} 出信号，T+1 ${fill} 按开盘价计滑点成交`;
  }

  /* 「一次回测到底做了什么」的 5 步说明：数字全部替换成真实值 */
  const setText = (sel, v) => {
    document.querySelectorAll(sel).forEach(el => { el.textContent = v; });
  };
  if (d.warmup_need) setText('.warm-n', d.warmup_need);
  if (m.factor_count) setText('.fac-n', m.factor_count);
  if (m.factor_count) setText('.fac-n2', m.factor_count);
  const sigT = fmtClock(c.signal_time || '15:05:00');
  const fillT = fmtClock(c.fill_time || '09:30:00');
  setText('.sig-time', sigT);
  setText('.fill-time', fillT);
  if (c.commission_rate !== undefined) {
    setText('.comm-text', commWording(c.commission_rate));
  }
  if (c.minimum_commission !== undefined && c.minimum_commission !== null) {
    setText('.min-comm', Number(c.minimum_commission));
  }
  // 输出文件数：config/run + 5 个 CSV = 7，来自后端规则而非硬编码
  if (m.output_file_count) setText('.out-files', m.output_file_count);
}

/* 15:05:00 → 15:05（去掉秒，页面不需要秒级精度） */
function fmtClock(t) {
  return String(t || '').slice(0, 5);
}

/* 0.0003 → 「万分之三」，供中文句子直接嵌入 */
function commWording(rate) {
  const wan = Number(rate) * 10000;
  const cn = ['零', '一', '二', '三', '四', '五', '六', '七', '八', '九'];
  if (Math.abs(wan - Math.round(wan)) < 1e-9) {
    const n = Math.round(wan);
    const txt = n <= 10 ? cn[n] : String(n);
    return `万分之${txt}`;
  }
  return `万分之${wan.toFixed(2)}`;
}

/* 策略参数的中文标签，避免界面暴露英文键名 */
const PARAM_LABELS = {
  entry_ma: '入场 均线比值上限',
  entry_roc: '入场 ROC 下限(%)',
  entry_adx: '入场 ADX 下限',
  exit_ma: '出场 均线比值上限',
  exit_adx: '出场 ADX 下限',
  fast_ema_d: '快线 EMA 窗口',
  slow_ma_d: '慢线 MA 窗口',
  entry_gap: '入场 spread 阈值',
  exit_gap: '出场 spread 阈值',
  fast: 'MACD 快线',
  slow: 'MACD 慢线',
  signal: 'MACD 信号线',
  period: '窗口周期',
  nbdev: '标准差倍数',
  min_width: '最窄带宽阈值',
  n: '平滑周期',
  oversold: '超卖线',
  overbought: '超买线',
  w_trend: '趋势权重',
  w_momentum: '动量权重',
  w_vol: '波动权重',
  w_volume: '量能权重',
  w_position: '位置权重',
  entry_score: '入场总分阈值',
  exit_score: '持仓总分阈值',
  d: '窗口长度',
};

function renderParamRow() {
  const sid = $('#strategySelect').value;
  const s = state.strategies.find(x => x.strategy_id === sid);
  if (!s) return;
  const skip = ['ma_d', 'roc_d', 'adx_n'];
  const entries = Object.entries(s.params || {}).filter(([k]) => !skip.includes(k));
  if (!entries.length) {
    /* 自定义策略的阈值就是规则本身，不是「没有参数」，
       而这里的输入框改不了规则——说清楚，别让人以为功能坏了。 */
    $('#paramRow').innerHTML = s.custom
      ? '<span class="hint">这是自定义组合策略，阈值写在规则里；要改条件请到「因子与策略」页编辑</span>'
      : '<span class="hint">该策略无可调参数</span>';
    return;
  }
  $('#paramRow').innerHTML = entries.map(([k, v]) => `
    <label>${PARAM_LABELS[k] || k}
      <input type="number" step="any" name="p_${k}" value="${v}" title="${k}">
    </label>`).join('');
}

/* 提交前的参数校验。返回错误文案（null 表示通过）。

   与后端 _build_config 的校验保持一致，但**不是替代**：
   后端仍然完整校验一遍（防的是绕过前端的请求），
   前端这层只是让用户不用等一次往返、也不用读懂后端措辞。
   校验项刻意只放「填错了会跑出无意义结果」的那些。 */
function validateRunPayload(p, params) {
  const isNum = x => typeof x === 'number' && isFinite(x);

  if (!p.strategy_id) return '请先选择一个策略';

  // 日期
  const dateRe = /^\d{4}-\d{2}-\d{2}$/;
  if (!dateRe.test(p.start || '')) return '起始日期格式不对，请重新选择';
  if (p.end && !dateRe.test(p.end)) return '结束日期格式不对，请重新选择';
  if (p.end && p.start > p.end) return '起始日期不能晚于结束日期';

  // 账户与成本
  if (!isNum(p.initial_cash) || p.initial_cash <= 0) {
    return '初始资金必须大于 0';
  }
  if (p.initial_cash > 1e10) return '初始资金过大（上限 100 亿）';
  if (!isNum(p.commission_rate) || p.commission_rate < 0 || p.commission_rate > 0.1) {
    return '佣金费率应在 0 ~ 0.1 之间（0.0003 即万分之三）';
  }
  if (!isNum(p.minimum_commission) || p.minimum_commission < 0) {
    return '最低佣金不能为负数';
  }
  if (!isNum(p.slippage_rate) || p.slippage_rate < 0 || p.slippage_rate > 0.1) {
    return '滑点率应在 0 ~ 0.1 之间（0.0005 即万分之五）';
  }

  // 策略参数：任何一项为空/非数字都不该静默变成 NaN 传给后端
  for (const k in params) {
    if (!isNum(params[k])) {
      return `策略参数「${k}」不是有效数字`;
    }
  }
  return null;
}

async function submitRun(e) {
  e.preventDefault();
  const f = e.target;
  const params = {};
  $$('#paramRow input').forEach(inp => {
    params[inp.name.replace('p_', '')] = parseFloat(inp.value);
  });
  const payload = {
    strategy_id: f.strategy_id.value,
    start: f.start.value,
    end: f.end.value,
    initial_cash: parseFloat(f.initial_cash.value),
    commission_rate: parseFloat(f.commission_rate.value),
    minimum_commission: parseFloat(f.minimum_commission.value),
    slippage_rate: parseFloat(f.slippage_rate.value),
    strategy_params: params,
  };

  /* 提交前先自己校验一遍，把问题说清楚。
     浏览器原生校验只会说「值必须大于等于 1」，不知道是哪一项、为什么。
     后端虽然也校验，但那时已经点过按钮、要等一次往返才看到错误。 */
  const bad = validateRunPayload(payload, params);
  if (bad) {
    toast(bad, 4200);
    return;
  }

  const btn = $('#runBtn');
  btn.disabled = true;
  btn.textContent = '运行中…';
  $('#progressWrap').classList.add('on');
  $('#runResult').innerHTML = '';
  try {
    const r = await api('/api/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    /* 必须检查返回体里的 error。

       api() 只在 HTTP 非 2xx 时 reject，而 /api/run 的「已有运行在进行中」
       回的是 409 + {error}。原来不看 error 就直接 pollStatus()：
       进度条开始转、按钮被禁用，而实际上什么也没启动——
       用户会盯着一个永远不动的 0% 等下去。
       另外后端把「参数校验失败」也放在 400 的 error 里，
       同样要走这个分支。 */
    if (r && r.error) throw new Error(r.error);
    if (r && r.started !== true) {
      throw new Error(r && r.note ? r.note : '服务端没有确认启动，请重试');
    }
    pollStatus();
  } catch (err) {
    btn.disabled = false;
    btn.textContent = '开始回测';
    $('#progressWrap').classList.remove('on');
    toast('启动失败：' + err.message, 5000);
  }
}

async function pollStatus() {
  try {
    const st = await api('/api/status');
    $('#progressFill').style.width = st.progress + '%';
    $('#progressText').textContent = st.message + (st.error ? '：' + st.error : '');
    if (st.running) {
      pollStatus._fails = 0;
      setTimeout(pollStatus, 400);
      return;
    }
    const btn = $('#runBtn');
    btn.disabled = false;
    btn.textContent = '开始回测';
    if (st.error) {
      toast('运行失败：' + st.error, 5000);
      /* 错误文案可能含 < > &（例如 Python 异常里带路径或类型名），
         直接用 innerHTML 会被当标签解析，整块内容可能消失。 */
      $('#runResult').innerHTML = `<div class="decision-box" style="border-color:#f0525c">运行失败：${esc(st.error)}</div>`;
      return;
    }
    toast('运行完成：' + st.last_run_id);
    const runs = await api('/api/runs');
    state.runs = runs.runs;
    renderRecentRuns();
    fillRunSelects();
    selectRun(st.last_run_id);
    $('#runResult').innerHTML = `<div class="decision-box">
      <div class="dtitle">运行完成</div>
      run_id：<b>${st.last_run_id}</b>　已写入 results/ 目录，可在「结果比较」查看。
    </div>`;
  } catch (e) {
    /* 连续失败要有个头。
       原来无条件 setTimeout 900ms 重试：如果服务已经停了或被重启，
       页面会永远每 0.9 秒打一次请求，控制台刷满错误，按钮也一直禁用，
       用户既不知道发生了什么、也没法重新发起。

       连续 10 次（约 9 秒）仍失败就收尾：恢复按钮、明确提示。 */
    pollStatus._fails = (pollStatus._fails || 0) + 1;
    if (pollStatus._fails > 10) {
      pollStatus._fails = 0;
      const btn = $('#runBtn');
      if (btn) { btn.disabled = false; btn.textContent = '开始回测'; }
      const pw = $('#progressWrap');
      if (pw) pw.classList.remove('on');
      toast('无法获取运行状态（服务可能已停止）：' + e.message, 6000);
      const rr = $('#runResult');
      if (rr) {
        rr.innerHTML = `<div class="decision-box" style="border-color:#f0525c">
          无法获取运行状态：${esc(e.message)}<br/>
          如果是服务重启过，回测可能已经中断。请确认服务正常后重新发起。
        </div>`;
      }
      return;
    }
    setTimeout(pollStatus, 900);
  }
}

/* ---------------------------------------------------------- 运行选择器 */
function fillRunSelects() {
  /* 原来只有 run_id 一串字符，用户根本分不清哪条是哪条。
     现在按策略分组（optgroup），每条显示：实验类型 + 参数差异 + 日期，
     便于在「过程检查」里快速定位要翻的那次运行。 */
  const nameOf = sid =>
    (state.strategies.find(s => s.strategy_id === sid) || {}).name || sid || '—';

  /* 选择器里必须能一眼看出「哪次运行」，否则多条同名记录无法选。
     后端已给出 label＝「策略名 · 区间 · 参数差异」，直接用它；
     再补上运行时刻，区分同策略同区间但不同时间跑的两次。
     optgroup 已按策略分组，故 label 里若以策略名开头会重复，去掉它。 */
  const labelOf = r => {
    let t = r.label || '';
    const sname = nameOf(r.strategy_id);
    if (t.startsWith(sname + ' · ')) t = t.slice(sname.length + 3);
    if (!t) t = r.run_id;
    const m = String(r.run_id).match(/(\d{8})_(\d{6})/);
    if (m) t += `（${m[1].slice(4, 6)}-${m[1].slice(6, 8)} ${m[2].slice(0, 2)}:${m[2].slice(2, 4)}）`;
    /* 批次标签一律保留。早期跳过了「单次回测」，导致选择器里出现两条
       完全一样的「22.01.01~25.12.31（11-25 21:30）」，
       用户根本无从选择。宁可多两个字，也不能出现无法分辨的选项。 */
    if (r.batch_name) t = `[${r.batch_name}] ` + t;
    return t;
  };

  const groups = {};
  state.runs.forEach(r => {
    const sid = r.strategy_id || 'na';
    (groups[sid] = groups[sid] || []).push(r);
  });
  // 主策略排最前，其余按名称
  const order = Object.keys(groups).sort((a, b) => {
    if (a === 'g01_multi_trend') return -1;
    if (b === 'g01_multi_trend') return 1;
    return a.localeCompare(b);
  });

  const opts = order.map(sid => {
    const rows = groups[sid];
    return `<optgroup label="${nameOf(sid)}（${rows.length} 条）">`
      + rows.map(r => `<option value="${r.run_id}">${labelOf(r)}</option>`).join('')
      + '</optgroup>';
  }).join('');

  ['#runSelect', '#inspectRun', '#exportRun'].forEach(sel => {
    const el = $(sel);
    if (!el) return;
    const prev = el.value;
    el.innerHTML = opts;
    // 保持用户原先选中的那条；它被删掉了才回落到第一条（最新）
    const runs = state.runs || [];
    if (prev && runs.some(r => r.run_id === prev)) el.value = prev;
  });
}

async function selectRun(runId) {
  state.currentRunId = runId;
  if ($('#runSelect')) $('#runSelect').value = runId;
  try {
    /* 结果页与导出页各自取自己的数据：
       结果比较/过程检查要 equity、trades、signals 全量；
       导出页只要运行身份 + 配置 + 文件清单。
       原来两者共用一次 /api/result，为了导出那几个字段，
       每次切运行都要传近 1 MB。 */
    const [res, exp] = await Promise.all([
      api('/api/result?run_id=' + encodeURIComponent(runId)),
      api('/api/export?run_id=' + encodeURIComponent(runId)).catch(() => null),
    ]);
    state.currentResult = res;
    renderResult(res);
    renderInspect(res);
    /* export 取不到时退回用 result 里的字段（都含 run/config/file_meta），
       保证导出页不会因为轻量接口失败而空白。 */
    renderExport(exp || res);
  } catch (e) {
    /* 读取失败要把页面清空，不能留着上一条记录的图表和数据。
       原来只弹一句 toast，页面仍是旧记录的内容——
       用户会以为「切过去了但数字没变」，比直接报错更容易误判。 */
    state.currentResult = null;
    clearRunViews();
    toast('读取结果失败：' + e.message, 4200);
  }
}

/* 清空与「当前运行」相关的所有视图，避免残留上一条记录的内容 */
function clearRunViews() {
  const empty = (sel, msg) => {
    const el = $(sel);
    if (el) el.innerHTML = `<div class="empty">${msg}</div>`;
  };
  const box = $('#resultKpi');
  if (box) box.innerHTML = '';
  empty('#navChart', '未读取到结果');
  empty('#volChart', '未读取到结果');
  empty('#ddChart', '未读取到结果');
  const mt = $('#metricsTable');
  if (mt) mt.innerHTML = '';
  const sd = $('#inspectDetail');
  if (sd) sd.innerHTML = '';
  const sd2 = $('#inspectInfo');
  if (sd2) sd2.innerHTML = '';
  const tt = $('#tradeTable');
  if (tt) tt.innerHTML = '';
  const el = $('#exportList');
  if (el) el.innerHTML = '';
  const cp = $('#configPre');
  if (cp) cp.textContent = '';
  /* 导出页还有三块内容会残留：顶部身份、底部汇总、范围说明。
     只清列表的话，会出现「列表空了但上面仍写着上一次的区间与文件数」。 */
  const ei = $('#exportInfo');
  if (ei) ei.innerHTML = '';
  const es = $('#exportSummary');
  if (es) es.innerHTML = '';
  /* 变量名不能叫 esc —— 那会遮蔽上面的 HTML 转义函数 esc()，
     之后本函数内（或将来往里加的代码）再调 esc(...) 就会报
     "esc is not a function"，而且是运行期才炸。 */
  const escScope = $('#exportScope');
  if (escScope) escScope.textContent = '未读取到结果';
}

/* ---------------------------------------------------------- 结果比较 */
/* 图表实例缓存，切换运行时不重建 DOM 造成闪烁 */
const charts = {};

function renderResult(res) {
  /* metrics 可能缺失：例如记录被损坏、或旧版本产出的 metrics.csv 为空。
     原来直接 res.metrics.find → 抛 "Cannot read properties of undefined"，
     结果比较页整页空白，而顶部已切换成新记录，看起来像「切过去但没数据」。
     这里退成空数组，后面各块自行显示「无数据」。 */
  const metrics = (res && Array.isArray(res.metrics)) ? res.metrics : [];
  if (!metrics.length) {
    const box = $('#resultKpi');
    if (box) box.innerHTML = '<div class="empty">这次记录没有可用的指标数据</div>';
    const mt = $('#metricsTable');
    if (mt) mt.innerHTML = '';
    return;
  }
  const main = metrics.find(m => m.series_id !== 'benchmark') || metrics[0];
  const bench = metrics.find(m => m.series_id === 'benchmark');
  /* 同样防御 equity / trades / signals：
     三者由 CSV 逐行转成 JSON，任一文件缺失或为空时后端会给 []，
     但记录损坏时可能整个字段都没有。统一退成空数组，
     下面各块用空数组也能正常走完（图表空、表格空），不会整页报错。 */
  const equity = Array.isArray(res.equity) ? res.equity : [];
  const trades = Array.isArray(res.trades) ? res.trades : [];
  const signals = Array.isArray(res.signals) ? res.signals : [];

  const label = id => id === 'benchmark' ? '买入持有基准'
    : ((state.strategies.find(s => s.strategy_id === id) || {}).name || id);

  /* 当前解读对象：策略名 + strategy_id + 标的。
     交给 AI 解读用它点名，避免模型只说「该策略」。 */
  /* 字段名是 data.asset（形如「510300 沪深300ETF」），
     不是 data.symbol——原来写的是 symbol，接口里根本没这个字段，
     于是 subject.asset 永远是空串，AI 解读拿不到标的名称。 */
  const assetName = (state.meta && state.meta.data
                     && (state.meta.data.asset || state.meta.data.symbol)) || '';
  state.subject = {
    id: main && main.series_id !== 'benchmark' ? main.series_id : '',
    name: main ? label(main.series_id) : '',
    asset: assetName || '',
    run_id: state.currentRunId || '',
  };
  if (typeof G01Interpret !== 'undefined') {
    G01Interpret.subject = state.subject;
    G01Interpret.subjectProvider = () => state.subject;
  }
  const colorOf = id => id === 'benchmark' ? '#7d8aa5' : '#34a48c';

  // ---- 整理数据：按系列分组，并统一日期轴
  const byId = {};
  equity.forEach(r => {
    (byId[r.series_id] = byId[r.series_id] || []).push(r);
  });
  const firstId = metrics.map(m => m.series_id).find(id => byId[id]);
  const dateAxis = (byId[firstId] || []).map(r => r.date);

  const idxOf = {};
  Object.keys(byId).forEach(id => {
    const m = {};
    byId[id].forEach((r, i) => { m[r.date] = i; });
    idxOf[id] = m;
  });

  const navSeries = metrics.map(m => {
    const id = m.series_id;
    const arr = byId[id] || [];
    return {
      name: label(id),
      color: colorOf(id),
      width: id === 'benchmark' ? 1.5 : 2.1,
      dash: id === 'benchmark' ? [5, 3] : null,
      // 基准不填充，避免盖住主策略曲线；主策略用很淡的渐变
      area: id !== 'benchmark',
      areaBase: 1.0,
      fmt: v => Number(v).toFixed(4),
      data: arr.map(r => ({ x: r.date, y: Number(r.nav) })),
    };
  });

  // ---- 买卖点标记：把成交日映射到净值序列的索引
  const mainId = main.series_id;
  const mainAcc = byId[mainId] || [];
  const mainIdx = {};
  mainAcc.forEach((r, i) => { mainIdx[r.date] = i; });

  const markers = [];
  if (state.showTrades !== false) {
    trades.filter(t => t.series_id === mainId).forEach(t => {
      const i = mainIdx[t.date];
      if (i === undefined) return;
      markers.push({
        x: i,
        y: Number(mainAcc[i].nav),
        type: t.action === 'buy' ? 'buy' : 'sell',
      });
    });
  }

  // ---- 净值图
  if (!charts.nav) {
    charts.nav = new G01Charts.Line('#navChart', {
      height: 360,
      yFormat: v => Number(v).toFixed(2),
      yTickHeight: 62,
      xLabelGap: 104,
      xTitle: '交易日期',
      yTitle: '累计净值（起点 = 1.00）',
    });
    charts.nav.setSeries([]);
  }
  charts.nav.setSeries(navSeries);
  charts.nav.setMarkers(markers);
  charts.nav.setHLines([{ y: 1.0, color: '#3a465e', dash: [4, 3], label: '净值 1.0' }]);

  // ---- 仓位状态图（与净值共享 X 轴）
  // 用 0/1 柱状表示是否持仓。Y 轴不能按数值格式化，
  // 否则多个刻度会同时渲染成「持仓」，在 110px 高度里叠成一团。
  const posData = (byId[mainId] || []).map(r => ({
    x: r.date,
    y: (Number(r.quantity) || 0) > 0 ? 1 : 0,
  }));
  if (!charts.vol) {
    charts.vol = new G01Charts.Bar('#volChart', {
      height: 108,
      padding: { l: 58, r: 20, t: 10, b: 12 },
      yTitle: '是否持仓',
      yTicks: [0, 1],                       // 固定只画两个刻度
      yFormat: v => (v >= 0.5 ? '持仓' : '空仓'),
      yPad: 0.22,
      hideXLabels: true,                    // 副图不再重复日期，跟随上方净值图
      maxBarWidth: 5,
      barGapRatio: 0.78,
      barRadius: 0,
      endLabelPad: 0,
    });
  }
  charts.vol.setSeries([{
    name: '仓位',
    color: '#34a48c',
    data: posData,
    colorFn: v => (v > 0.5 ? '#2fbf8f' : '#1b2334'),
    fmt: v => (v > 0.5 ? '持有' : '空仓'),
  }]);
  charts.vol.setHLines([]);

  // ---- 回撤图
  const ddSeries = metrics.map(m => {
    const id = m.series_id;
    const arr = byId[id] || [];
    let peak = -Infinity;
    const pts = arr.map(r => {
      const v = Number(r.nav);
      peak = Math.max(peak, v);
      return { x: r.date, y: v / peak - 1 };
    });
    return {
      name: label(id),
      color: id === 'benchmark' ? '#7d8aa5' : '#e0a437',
      width: 1.9,
      dash: id === 'benchmark' ? [5, 3] : null,
      area: id !== 'benchmark',
      areaBase: 0,
      fmt: v => (v * 100).toFixed(2) + '%',
      data: pts,
    };
  });
  if (!charts.dd) {
    charts.dd = new G01Charts.Line('#ddChart', {
      height: 240,
      yFormat: v => (v * 100).toFixed(0) + '%',
      yZeroLine: true,
      yTickHeight: 40,        // 多给几条网格线，回撤的层次更清楚
      xLabelGap: 104,
      xTitle: '交易日期',
      yTitle: '回撤幅度（相对历史高点）',
    });
  }
  charts.dd.setSeries(ddSeries);

  // ---- 缩放联动：净值 / 仓位 / 回撤 三图同步
  linkZoom([charts.nav, charts.vol, charts.dd]);

  /* 图例：系列色块 + 买卖点标记。
   买卖点颜色与图表里实际用的标记色保持一致，写死字符串容易图例与图形不符，
   这里集中成常量，改一处即可。 */
const MARK_COLOR = { buy: '#f0525c', sell: '#2fbf8f' };
  $('#chartLegend').innerHTML = metrics.map(m =>
    `<span><i style="background:${colorOf(m.series_id)}"></i>${label(m.series_id)}</span>`).join('')
    + '<span style="margin-left:12px;color:#7d8aa5">'
    + `<i class="dot" style="background:${MARK_COLOR.buy}"></i>买入　`
    + `<i class="dot" style="background:${MARK_COLOR.sell}"></i>卖出</span>`;

  renderMetricsTable(res, main, bench);
  renderResultKpi(res, main, bench);
  bindResultInsights(res, main, bench);
}

/* 结果页三张图的实时解读 */
function bindResultInsights(res, main, bench) {
  if (typeof G01Interpret === 'undefined') return;

  /* 这里没有 renderResult 里那两个局部变量（metrics / equity），
     必须从 res 自己取。原来是 res.metrics / res.equity；
     上一轮批量替换时被误改成裸名，导致
     "metrics is not defined" —— 结果比较页的 KPI、指标表、三张图
     与解读块全部消失，只剩一片空白。 */
  const metrics = (res && Array.isArray(res.metrics)) ? res.metrics : [];
  const equity = (res && Array.isArray(res.equity)) ? res.equity : [];

  const byId = {};
  metrics.forEach(m => {
    byId[m.series_id] = equity.filter(r => r.series_id === m.series_id);
  });
  /* 主策略的净值序列：必须用当前这条运行的主 series_id。
     原来写成 byId['g01_multi_trend'] 优先，换策略看结果时
     会取不到（返回 undefined），解读框直接空白。 */
  const mainEq = byId[main.series_id] || [];

  // —— 净值曲线
  G01Interpret.attach('navChart', 'nav', () => {
    if (!mainEq.length) return null;
    const navs = mainEq.map(r => Number(r.nav));
    let peak = -Infinity, peakIdx = 0;
    navs.forEach((v, i) => { if (v > peak) { peak = v; peakIdx = i; } });
    // 净值完全不动的比例（空仓日）
    let flat = 0;
    for (let i = 1; i < navs.length; i++) {
      if (Math.abs(navs[i] - navs[i - 1]) < 1e-9) flat++;
    }
    return {
      subject: state.subject,
      start: mainEq[0] && mainEq[0].date,
      end: mainEq[mainEq.length - 1] && mainEq[mainEq.length - 1].date,
      metrics: { main, bench },
      nav_peak: mainEq[peakIdx] ? { date: mainEq[peakIdx].date, nav: navs[peakIdx] } : null,
      nav_last: navs[navs.length - 1],
      nav_flat_ratio: navs.length > 1 ? flat / (navs.length - 1) : null,
    };
  }, { title: '净值曲线解读' });

  // —— 仓位状态（用 equity.csv 里的 quantity 判断，不依赖 positions 字段）
  G01Interpret.attach('volChart', 'position', () => {
    const eq = byId[main.series_id] || mainEq;
    if (!eq.length) return null;
    const held = eq.filter(r => Number(r.quantity || 0) > 0).length;
    return {
      hold_ratio: held / eq.length,
      trade_count: main.trade_count,
      total_days: eq.length,
    };
  }, { title: '仓位状态解读' });

  // —— 回撤
  G01Interpret.attach('ddChart', 'drawdown', () => {
    if (!mainEq.length) return null;
    const navs = mainEq.map(r => Number(r.nav));
    let peak = -Infinity, maxDd = 0, maxDdDate = '', peakAtMax = 0, under = 0;
    navs.forEach((v, i) => {
      if (v > peak) { peak = v; peakAtMax = i; }
      const dd = v / peak - 1;
      if (dd < maxDd) { maxDd = dd; maxDdDate = mainEq[i].date; }
      if (dd < -1e-9) under++;
    });
    // 恢复天数：最深回撤之后首次回到前高
    let rec = null;
    const idxMax = mainEq.findIndex(r => r.date === maxDdDate);
    if (idxMax >= 0) {
      const refPeak = Math.max(...navs.slice(0, idxMax + 1));
      for (let i = idxMax; i < navs.length; i++) {
        if (navs[i] >= refPeak - 1e-9) { rec = i - idxMax; break; }
      }
    }
    return {
      dd_max: maxDd,
      dd_max_date: maxDdDate,
      dd_recover_days: rec,
      dd_underwater_ratio: under / navs.length,
      dd_bench_max: bench && bench.max_drawdown !== undefined
        ? Number(bench.max_drawdown) : null,
    };
  }, { title: '回撤解读' });

  // —— 11 项指标对比表（原静态「如何解读」）
  G01Interpret.attach('metricsTableInsight', 'metrics', () => {
    if (!main) return null;
    return { metrics: { main, bench } };
  }, { title: '指标对比解读', mount: 'inside' });
}

/* 结果页顶部的四个关键数字 */
function renderResultKpi(res, main, bench) {
  const box = $('#resultKpi');
  if (!box || !main) return;

  const v = (x, d = 2) => (x === 'NA' || x === null || x === undefined
    ? 'NA' : (Number(x) * 100).toFixed(d) + '%');
  /* 数值安全转换：'NA' / null / NaN 一律当「无值」。
     直接用 Number(x) >= 0 判断正负会出错——Number('NA') 是 NaN，
     NaN >= 0 为 false，于是「无数据」会被标成下跌色（绿）。
     零交易或样本不足时确实会出现 'NA'，这条路是走得到的。 */
  const numOrNull = x => {
    if (x === 'NA' || x === null || x === undefined || x === '') return null;
    const n = Number(x);
    return isFinite(n) ? n : null;
  };
  const diff = (bench && numOrNull(main.cum_return) !== null
    && numOrNull(bench.cum_return) !== null)
    ? (numOrNull(main.cum_return) - numOrNull(bench.cum_return)) : null;

  const items = [
    {
      label: '累计收益',
      value: v(main.cum_return),
      cls: numOrNull(main.cum_return) === null ? ''
        : (numOrNull(main.cum_return) >= 0 ? 'up' : 'down'),
      sub: `基准 ${v(bench && bench.cum_return)}`,
    },
    {
      label: '超额收益',
      value: diff === null ? 'NA' : (diff >= 0 ? '+' : '') + (diff * 100).toFixed(2) + ' pt',
      cls: diff === null ? '' : (diff >= 0 ? 'up' : 'down'),
      sub: '相对买入持有（百分点）',
    },
    {
      label: '最大回撤',
      value: v(main.max_drawdown),
      /* 回撤是亏损幅度，用红色强调；不能用 'down'（绿）——
         在中国配色里绿色代表下跌，会把「亏 12%」读成好消息。 */
      cls: (numOrNull(main.max_drawdown) ?? 0) < 0 ? 'up' : '',
      sub: `基准 ${v(bench && bench.max_drawdown)}`,
    },
    {
      label: '夏普 / 交易',
      value: numOrNull(main.sharpe) === null ? 'NA' : Number(main.sharpe).toFixed(2),
      cls: '',
      sub: `${main.trade_count} 笔交易`,
    },
  ];

  /* 补一行口径说明：这条结果属于哪次运行、哪个策略、什么区间、多少钱成本。
     原来 KPI 只有四个数字，切换运行后看不出「这四个数是谁的」，
     也没法判断成本与资金规模是否可比。 */
  const cfg = res.config || {};
  const per = cfg.period || {};
  const acc = cfg.account || {};
  const costs = cfg.costs || {};
  const sname = (state.strategies.find(s => s.strategy_id === main.series_id) || {}).name
    || main.series_id;
  const money = x => (x === null || x === undefined || !isFinite(x))
    ? 'NA' : Number(x).toLocaleString('zh-CN');
  const days = res.equity
    ? new Set(res.equity.filter(r => r.series_id === main.series_id).map(r => r.date)).size
    : 0;

  box.innerHTML = items.map(k => `
    <div class="kpi">
      <div class="label">${k.label}</div>
      <div class="value ${k.cls}">${k.value}</div>
      <div class="sub">${k.sub}</div>
    </div>`).join('')
    + `<div class="kpi-note">
        <b>${sname}</b> · ${per.start || ''} ~ ${per.end || ''}
        ${days ? `（${days} 个交易日）` : ''}
        · 初始资金 ${money(acc.initial_cash)} 元
        · ${costSummary(costs)}
        ${cfg.strategy_version ? ` · 策略版本 ${cfg.strategy_version}` : ''}
      </div>`;

  // 指标表标题右侧同步显示范围，避免只看到表却不知属于哪次运行
  const scope = $('#metricsScope');
  if (scope) scope.textContent = `${sname} 与买入持有基准 · ${per.start || ''} ~ ${per.end || ''}`;
}

/* 让多张图共享同一个可视区间。
   注意：不能在 draw 外面包一层递归调用（会无限递归），
   改为在 setView 这类入口处广播。 */
function linkZoom(list) {
  const group = list.filter(Boolean);
  group.forEach(c => {
    if (c._linkGroup) return;
    c._linkGroup = group;
    const origDraw = c.draw.bind(c);
    c.draw = function () {
      origDraw();
      if (c._syncing) return;
      for (const o of group) {
        if (o === c) continue;
        if (Math.abs(o.view.start - c.view.start) > 1e-9 ||
            Math.abs(o.view.end - c.view.end) > 1e-9) {
          o._syncing = true;
          o.view = { start: c.view.start, end: c.view.end };
          o.draw();
          o._syncing = false;
        }
      }
    };
  });
}

/* 净值图工具栏：复位 / 放大 / 缩小 */
function zoomBy(factor) {
  const c = charts.nav;
  if (!c) return;
  const span = c.view.end - c.view.start;
  const newSpan = Math.max(0.04, Math.min(1, span * factor));
  const mid = (c.view.start + c.view.end) / 2;
  let s = mid - newSpan / 2;
  let t = mid + newSpan / 2;
  if (s < 0) { s = 0; t = newSpan; }
  if (t > 1) { t = 1; s = 1 - newSpan; }
  c.view = { start: s, end: t };
  c.draw();
}

function renderMetricsTable(res, main, bench) {
  const label = id => id === 'benchmark' ? '买入持有基准'
    : ((state.strategies.find(s => s.strategy_id === id) || {}).name || id);

  /* 指标对比表的行定义。
   注意每行的着色方式不同：
     · 收益类（累计/年化）→ 涨红跌绿
     · 波动、换手       → 中性，不上色（这些数字本身没有好坏方向）
     · 最大回撤         → 负数标红（亏得越多越显眼），不能用「负数=绿」 */
  const rows = [
    ['累计收益', m => pct(m.cum_return)],
    ['年化收益', m => pct(m.annual_return)],
    ['年化波动', m => pctNeutral(m.annual_vol)],
    ['最大回撤', m => pctRisk(m.max_drawdown)],
    ['夏普比率', m => (m.sharpe === 'NA' ? 'NA' : Number(m.sharpe).toFixed(3))],
    ['卡玛比率', m => (m.calmar === 'NA' ? 'NA' : Number(m.calmar).toFixed(3))],
    ['交易笔数', m => m.trade_count],
    ['换手（双边/年）', m => (m.turnover === 'NA' ? 'NA' : Number(m.turnover).toFixed(2))],
    ['总成本（元）', m => num(m.total_cost)],
    ['期末净值', m => (m.final_nav === 'NA' ? 'NA' : Number(m.final_nav).toFixed(4))],
    ['期末权益（元）', m => num(m.final_equity)],
  ];

  // 首列固定宽度，其余等分，避免「指标」列被拉得过宽
  /* res.metrics 缺失时（记录损坏）这里会抛 undefined.map，
     指标表整块空白而 KPI 正常，看起来像「表被删了」。 */
  const mList = Array.isArray(res.metrics) ? res.metrics : [];
  let html = '<table class="data metrics"><colgroup><col style="width:34%">'
    + mList.map(() => '<col>').join('') + '</colgroup>'
    + '<thead><tr><th>指标</th>'
    + mList.map(m => `<th class="num">${label(m.series_id)}</th>`).join('')
    + '</tr></thead><tbody>';
  rows.forEach(([name, fn]) => {
    html += `<tr><td>${name}</td>` +
      mList.map(m => `<td class="num">${fn(m)}</td>`).join('') + '</tr>';
  });
  html += '</tbody></table>';

  // 指标表下方的解读改由 AI 生成（原静态「如何解读」已移除）
  html += '<div id="metricsTableInsight"></div>';
  $('#metricsTable').innerHTML = html;
}
/* ---------------------------------------------------------- 过程检查 */
function renderInspect(res) {
  /* signals 缺失时不能直接 .filter：
     记录损坏、或样本核对这类特殊记录没有 signals.csv，
     会让过程检查页整页空白，且控制台只留一句看不懂的堆栈。 */
  const signals = (res && Array.isArray(res.signals)) ? res.signals : [];
  const tradesAll = (res && Array.isArray(res.trades)) ? res.trades : [];
  const sigs = signals.filter(s => s.series_id !== 'benchmark');
  const sel = $('#inspectDate');
  const prev = sel.value;

  /* 日期下拉的文案要说人话。
     原来只写「2026-11-27　持有　目标 1」——「目标 1」看不出是持仓还是现金。
     现在改成「2026-11-27 · 转持有 / 保持现金」，并标出「有交易」的日子，
     用户可以直接跳到真正下单的那几天。 */
  const tradeDates = new Set(tradesAll
    .filter(t => t.series_id !== 'benchmark')
    .map(t => t.signal_date));
  const fmtTarget = t => (String(t) === '1' ? '持有' : '现金');
  sel.innerHTML = sigs.map(s => {
    const changed = String(s.target) !== 'NA'
      && String(s.target) !== String(s.state_before);
    const tag = changed
      ? `转${fmtTarget(s.target)}`
      : `保持${fmtTarget(s.state_before)}`;
    const hasTrade = tradeDates.has(s.date) ? ' · 有交易' : '';
    return `<option value="${s.date}">${s.date}　${tag}${hasTrade}</option>`;
  }).join('');

  /* 默认停在**最后一个交易日**。
     早期不设默认值，浏览器会选第一项（区间最早那天），
     看起来像「记录里没有最新日期」——其实选项里一直有，
     只是没被选中，下拉框收起来时只显示第一项。 */
  if (prev && sigs.some(s => s.date === prev)) {
    sel.value = prev;
  } else if (sigs.length) {
    sel.value = sigs[sigs.length - 1].date;
  }
  sel.onchange = () => loadDetail();

  // 本页说明：这条记录属于谁、什么区间、一共多少信号/交易
  const info = $('#inspectInfo');
  if (info) {
    const cfg = res.config || {};
    const per = cfg.period || {};
    const mArr = Array.isArray(res.metrics) ? res.metrics : [];
    const sid = (mArr.find(m => m.series_id !== 'benchmark') || {}).series_id;
    const sname = (state.strategies.find(s => s.strategy_id === sid) || {}).name || sid;
    const trades = tradesAll.filter(t => t.series_id !== 'benchmark');
    const holdDays = sigs.filter(s => String(s.state_before) === '1'
      || String(s.target) === '1').length;
    info.innerHTML = `记录 <b>${(res.run || {}).run_id || '—'}</b> · 策略 <b>${sname}</b>`
      + ` · ${per.start || ''} ~ ${per.end || ''}`
      + ` · 共 ${sigs.length} 个交易日信号、${trades.length} 笔成交`
      + (sigs.length ? `、持仓 ${holdDays} 天` : '')
      + (cfg.strategy_version ? ` · 策略版本 ${cfg.strategy_version}` : '');
  }

  // 交易明细
  const trades = tradesAll.filter(t => t.series_id !== 'benchmark');
  if (!trades.length) {
    $('#tradeTable').innerHTML = '<div class="empty">本次运行无交易</div>';
  } else {
    let html = '<table class="data"><thead><tr>'
      + '<th>信号日</th><th>成交日</th><th>动作</th>'
      + '<th class="num">数量</th><th class="num">成交价</th>'
      + '<th class="num">成交额</th><th class="num">手续费</th>'
      + '<th class="num">成交后现金</th></tr></thead><tbody>';
    trades.forEach(t => {
      const act = t.action === 'buy' ? '<span class="up">买入</span>'
        : t.action === 'sell' ? '<span class="down">卖出</span>'
          : '未成交';
      html += `<tr>
        <td>${t.signal_date}</td><td>${t.date}</td><td>${act}</td>
        <td class="num">${t.quantity}</td>
        <td class="num">${Number(t.fill_price).toFixed(4)}</td>
        <td class="num">${num(t.amount)}</td>
        <td class="num">${num(t.fee, 4)}</td>
        <td class="num">${num(t.cash_after, 2)}</td>
      </tr>`;
    });
    html += '</tbody></table>';

    /* 汇总行：逐笔看不出一共花了多少成本、买卖各几次，
       补一行小计，省得用户自己加。 */
    const buys = trades.filter(t => t.action === 'buy');
    const sells = trades.filter(t => t.action === 'sell');
    const sumFee = trades.reduce((a, t) => a + (Number(t.fee) || 0), 0);
    const sumAmt = trades.reduce((a, t) => a + (Number(t.amount) || 0), 0);
    html += `<div class="trade-sum">
        买入 <b>${buys.length}</b> 笔、卖出 <b>${sells.length}</b> 笔 ·
        成交总额 <b>${num(sumAmt)}</b> 元 ·
        手续费合计 <b>${num(sumFee, 4)}</b> 元
      </div>`;
    $('#tradeTable').innerHTML = html;
  }
  loadDetail();
}

/* 逐日详情的请求序号。快速连点「下一日/下笔交易」会并发多个请求，
   而它们返回顺序不保证与发出顺序一致——旧请求后到就会把新日期的内容
   覆盖掉，界面显示的日期与内容对不上。用自增序号只认最后一次。 */
let detailSeq = 0;

async function loadDetail() {
  const runId = state.currentRunId;
  const date = $('#inspectDate').value;
  if (!runId || !date) return;
  const seq = ++detailSeq;
  try {
    const d = await api(`/api/detail?run_id=${encodeURIComponent(runId)}&date=${encodeURIComponent(date)}`);
    // 期间又发起了新的请求 → 这次的结果已经过期，直接丢弃
    if (seq !== detailSeq) return;
    /* 后端在正常路径下一定给 factors / trades / signal，
       但记录被截断、或 CSV 某列为空时字段可能缺失。
       直接 .map 会抛 "Cannot read properties of undefined"，
       过程检查页的详情区整块空白 —— 而日期下拉还是好的，
       看起来像「这一天没有数据」。统一退成空数组/空对象。 */
    const dFactors = Array.isArray(d.factors) ? d.factors : [];
    const dTrades = Array.isArray(d.trades) ? d.trades : [];
    const sig = d.signal || {};
    const pos = d.position || null;
    const factors = dFactors.map(f => `
      <div class="fitem">
        <div class="fk" title="${f.key}">${f.key.replace(/^G01_/, '')}</div>
        <div class="fv">${fmtFactor(f.value)}</div>
        <div class="fn">${f.name && f.name !== f.key ? f.name : f.key.replace(/^G01_/, '')}</div>
      </div>`).join('');

    const tradeRows = dTrades.map(t => `
      <tr><td>${t.date} ${t.time}</td><td>${t.action}</td>
      <td class="num">${t.quantity}</td>
      <td class="num">${Number(t.fill_price).toFixed(4)}</td>
      <td class="num">${num(t.amount)}</td>
      <td class="num">${num(t.fee, 4)}</td></tr>`).join('');

    /* 状态字段是字符串 "0"/"1"（后端从 CSV 读出），不是数字也不是 'NA'。
   原来用 `=== 'NA'` 判断「无新目标」，那条分支永远不成立，
   而且 `== 1` 松散比较在 "1" 上凑巧能通过——都是隐患，这里统一成显式转换。 */
    const toState = v => (String(v) === '1' ? '持有' : '现金');
    const stateBefore = toState(sig.state_before);
    const hasTarget = sig.target !== undefined && sig.target !== null
      && String(sig.target) !== 'NA' && String(sig.target) !== '';
    const stateTarget = hasTarget ? toState(sig.target) : '无新目标（保持原状态）';
    const changed = hasTarget
      && String(sig.target) !== String(sig.state_before);

    $('#inspectDetail').innerHTML = `
      <div class="day-head">
        <div class="day-date">${d.date}</div>
        <div class="day-flow">
          <span class="flow-node">决策前 ${stateBefore}</span>
          <span class="flow-arrow ${changed ? 'on' : ''}">→</span>
          <span class="flow-node ${changed ? 'target' : ''}">${changed ? '转为' : '保持'} ${stateTarget.replace('（保持原状态）', '')}</span>
        </div>
      </div>

      <h3>当日因子值</h3>
      <div class="factor-grid">${factors}</div>

      <div class="decision-box">
        <div class="dtitle">为什么这样决策</div>
        ${sig.reason ? esc(sig.reason) : '（该日无决策说明）'}
      </div>

      <table class="kv" style="margin-top:14px">
        <tr><td>决策前状态</td><td>${stateBefore}</td></tr>
        <tr><td>目标状态</td><td>${stateTarget}</td></tr>
        <tr><td>当日收盘价</td><td>${num(pos && pos.close, 4)}</td></tr>
        <tr><td>当日持仓</td><td>${pos
          ? `${pos.quantity} 份，市值 ${num(pos.market_value)} 元，现金 ${num(pos.cash)} 元，权益 ${num(pos.equity)} 元`
          : 'NA'}</td></tr>
      </table>

      ${dTrades.length ? `<h3>该信号产生的交易（次日执行）</h3>
        <table class="data"><thead><tr><th>成交时间</th><th>动作</th>
        <th class="num">数量</th><th class="num">成交价</th>
        <th class="num">成交额</th><th class="num">手续费</th>
        </tr></thead>
        <tbody>${tradeRows}</tbody></table>`
        : `<p class="hint" style="margin-top:14px">该日未产生订单${
            changed ? '（目标虽有变化，但次日数据不足以成交）' : '（状态未变，无需下单）'}。</p>`}
    `;
  } catch (e) {
    // 同样只认最后一次请求：旧请求的失败不该盖住新日期的内容
    if (seq !== detailSeq) return;
    $('#inspectDetail').innerHTML = `<div class="empty">${e.message}</div>`;
  }
}

/* ---------------------------------------------------------- 导出 */
/* 结果导出页。
   原来只列一串文件名 + 「下载」链接（还是字母序），读者不知道：
   这些文件各是什么、有多大、能不能直接用 Excel 打开、这一共是多少数据。
   现在每项都带用途说明与体积，并在顶部交代「这次运行是哪一次」。

   注意：数据来自 /api/export 而不是 /api/result。
   导出页只需要「运行身份 + 配置 + 文件清单」，而 /api/result 会把
   equity/trades/signals 几千行一起传过来（实测 868 KB），
   其中 99% 在浏览器里被直接丢掉。 */
function renderExport(res) {
  const run = res.run || {};
  const cfg = res.config || {};
  const metas = res.file_meta || [];
  const runId = run.run_id || '';

  // —— 顶部：这次运行的身份
  const info = $('#exportInfo');
  if (info) {
    const per = (run.period || cfg.period || {});
    const sid = run.strategy_id || cfg.strategy_id;
    const sname = (state.strategies.find(s => s.strategy_id === sid) || {}).name
      || sid || '—';
    const bits = [
      `记录 <b>${runId || '—'}</b>`,
      `策略 <b>${sname}</b>`,
      `区间 <b>${per.start || '?'} ~ ${per.end || '?'}</b>`,
    ];
    if (run.code_version) bits.push(`代码版本 ${run.code_version}`);
    if (run.status) bits.push(`状态 ${run.status}`);
    info.innerHTML = bits.join(' · ');
  }

  // —— 文件列表
  const items = metas.length
    ? metas
    // 后端没给 file_meta 时（旧数据）退回文件名列表，保证页面不空
    : (res.files || []).map(n => ({ name: n, desc: '', kind: '', size: null, rows: null }));

  /* 没有 run_id 时不能生成下载链接：
     原来拼出 `/api/download?run_id=&file=xxx`，点「下载」会得到
     400「需要 run_id 与 file 参数」，读者看不出是哪里出的问题。 */
  const list = $('#exportList');
  if (!runId) {
    if (list) list.innerHTML = '<div class="empty">未选中运行记录，无法下载</div>';
    const sum0 = $('#exportSummary');
    if (sum0) sum0.innerHTML = '';
    const cp0 = $('#configPre');
    if (cp0) cp0.textContent = '';
    const sc0 = $('#exportScope');
    if (sc0) sc0.textContent = '未选中运行记录';
    return;
  }

  const base = `/api/download?run_id=${encodeURIComponent(runId)}`;

  if (list) {
    list.innerHTML = items.map(f => {
      const kb = (f.size === null || f.size === undefined) ? '' :
        (f.size >= 1024 * 1024
          ? (f.size / 1024 / 1024).toFixed(2) + ' MB'
          : Math.max(1, Math.round(f.size / 1024)) + ' KB');
      const rowTxt = (f.rows === null || f.rows === undefined) ? '' : `${f.rows} 行`;
      const metaTxt = [kb, rowTxt].filter(Boolean).join(' · ');
      // CSV 提示可直接用 Excel / WPS 打开；json 提示用编辑器看
      const tip = f.kind === 'csv' ? '可直接用 Excel / WPS 打开'
        : f.kind === 'json' ? 'JSON，可用任意文本编辑器查看' : '';
      /* 静态演示版没有下载接口：文件本身没有打包进站点（不然要多带上百兆），
         所以这里把链接换成不可点的说明，而不是留一个点了必然 404 的「下载」。
         读者一眼能看出「这是演示版限制」，不会以为是文件坏了。 */
      const dl = _declaredStatic
        ? `<span class="edl edl-off" title="静态演示版不提供文件下载，完整导出请在本地运行后端">演示版不支持下载</span>`
        : `<a class="edl" href="${base}&file=${encodeURIComponent(f.name)}">下载</a>`;
      return `
    <div class="export-item">
      <div class="export-main">
        <div class="export-head">
          <span class="ename">${esc(f.name)}</span>
          ${metaTxt ? `<span class="esize">${metaTxt}</span>` : ''}
        </div>
        ${f.desc ? `<div class="edesc">${esc(f.desc)}</div>` : ''}
        ${tip ? `<div class="etip">${tip}</div>` : ''}
      </div>
      ${dl}
    </div>`;
    }).join('') || '<div class="empty">这次运行没有产出文件</div>';
  }

  // —— 底部汇总：一共几个文件、多大
  const sum = $('#exportSummary');
  if (sum) {
    const total = items.reduce((a, f) => a + (Number(f.size) || 0), 0);
    const csvN = items.filter(f => f.kind === 'csv').length;
    const jsonN = items.filter(f => f.kind === 'json').length;
    const otherN = items.length - csvN - jsonN;
    const parts = [];
    if (csvN) parts.push(`${csvN} 个 CSV`);
    if (jsonN) parts.push(`${jsonN} 个 JSON`);
    if (otherN) parts.push(`${otherN} 个其他`);
    sum.innerHTML = items.length
      ? `共 <b>${items.length}</b> 个文件（${parts.join('、')}），`
        + `合计 <b>${(total / 1024).toFixed(0)} KB</b>。`
        + `要复现这次结果，把整个目录一起保存即可。`
      : '';
  }

  // —— config 全文
  const cp = $('#configPre');
  if (cp) {
    /* 后端在 config.json 缺失/损坏时给空对象，这时不能显示 "{}"：
       读者会以为配置真的是空的。 */
    const text = res.config_text
      || (cfg && Object.keys(cfg).length ? JSON.stringify(cfg, null, 2) : '');
    cp.textContent = text || '（这次运行没有可读的 config.json）';
  }

  const sc = $('#exportScope');
  if (sc) {
    sc.textContent = items.length
      ? `${items.length} 个文件 · 配置、元数据、逐日净值与成交记录`
      : '这次运行没有产出文件';
  }
}

/* ---------------------------------------------------------- 视图切换 */
function switchView(name) {
  $$('.tab').forEach(t => t.classList.toggle('active', t.dataset.view === name));
  $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + name));
  if (location.hash !== '#' + name) {
    history.replaceState(null, '', '#' + name);
  }
  window.scrollTo({ top: 0, behavior: 'smooth' });
  maybeInitAnalysis(name);
  // 切到含日期的页面时同步控件（首次进入该页时元素才可用）
  if (name === 'run' || name === 'optimize' || name === 'multi'
      || name === 'robustness' || name === 'factors') {
    setupDateControls();
  }
  // 顶部那句说明里的「需先跑回测」会随运行记录变化，切换时重算一次
  if (typeof refreshViewIntro === 'function') refreshViewIntro(name);
  // 自定义策略表单首次进入时初始化（依赖已加载的因子/算子表）
  if (name === 'library') {
    if (typeof window.initCustomStrategy === 'function') window.initCustomStrategy();
    if (typeof window.initCustomFactor === 'function') window.initCustomFactor();
  }
}

const VIEWS = ['overview', 'library', 'run', 'result', 'inspect',
               'optimize', 'robustness', 'factors', 'multi', 'export'];

/* ---------------------------------------------------------- 事件绑定 */
$$('.tab').forEach(t => t.onclick = () => switchView(t.dataset.view));
$('#runForm').addEventListener('submit', submitRun);
$('#runSelect').onchange = e => selectRun(e.target.value);
$('#inspectRun').onchange = e => { selectRun(e.target.value); };

/* 逐日浏览：演示时可快速翻到想看的那天。
   到两端时给一句提示，原来点了没反应会让人以为按钮坏了。 */
function stepInspect(delta) {
  const sel = $('#inspectDate');
  const i = sel.selectedIndex + delta;
  if (i < 0 || i >= sel.options.length) {
    toast(delta < 0 ? '已经是第一个交易日' : '已经是最后一个交易日');
    return;
  }
  sel.selectedIndex = i;
  loadDetail();
}
$('#inspectPrev').onclick = () => stepInspect(-1);
$('#inspectNext').onclick = () => stepInspect(1);
$('#inspectTradePrev').onclick = () => jumpTrade(-1);

/* 在「有成交的日子」之间跳转。
   原来只有向后跳，且找不到时只说「后面没有更多交易了」，
   用户不知道已经跳到第几笔、还剩几笔。现在双向跳转，并在提示里报位置。 */
function jumpTrade(dir) {
  const sel = $('#inspectDate');
  const res = state.currentResult;
  if (!res) return;
  const dates = [...new Set(res.trades
    .filter(t => t.series_id !== 'benchmark')
    .map(t => t.signal_date))].sort();
  if (!dates.length) { toast('本次运行没有成交记录'); return; }

  const cur = sel.value;
  const target = dir > 0
    ? dates.find(d => d > cur)
    : [...dates].reverse().find(d => d < cur);
  if (!target) {
    toast(dir > 0 ? '已经是最后一笔交易' : '已经是第一笔交易');
    return;
  }
  const idx = dates.indexOf(target) + 1;
  sel.value = target;
  loadDetail();
  toast(`第 ${idx} / ${dates.length} 笔交易（信号日 ${target}）`);
}
$('#inspectTrade').onclick = () => jumpTrade(1);
/* 导出页独立的运行下拉。
   只切导出页，不联动结果比较页（两者用途不同，各自选各自的记录）。
   加请求序号：连点下拉会并发请求，先发的后到就会把新记录的文件清单
   覆盖成旧的——列表写着 A 记录，下载链接指向 B 记录。 */
let exportSeq = 0;
$('#exportRun').onchange = async e => {
  const runId = e.target.value;
  state.currentRunId = runId;
  const seq = ++exportSeq;
  try {
    const res = await api('/api/export?run_id=' + encodeURIComponent(runId));
    if (seq !== exportSeq) return;      // 已切到别的记录
    if (res && res.error) throw new Error(res.error);
    renderExport(res);
  } catch (err) {
    if (seq !== exportSeq) return;
    /* 失败必须清空旧内容：否则文件列表还是上一条记录的，
       而顶部没有提示，读者会照旧点下载，拿到的是别的运行的文件。 */
    const list = $('#exportList');
    if (list) list.innerHTML = `<div class="empty">读取失败：${err.message}</div>`;
    const info = $('#exportInfo');
    if (info) info.innerHTML = '';
    const sum = $('#exportSummary');
    if (sum) sum.innerHTML = '';
    const cp = $('#configPre');
    if (cp) cp.textContent = '';
    toast('读取导出清单失败：' + err.message, 4200);
  }
};
/* 「刷新」只是重新读取这条记录（不重算）。
   文案上要说清区别，否则用户会以为它能把结果更新到最新行情——
   那是「设置与运行」里重跑才做的事。 */
$('#refreshResult').onclick = async () => {
  const id = $('#runSelect').value;
  if (!id) return;
  const btn = $('#refreshResult');
  if (btn.disabled) return;
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = '读取中…';
  try {
    await selectRun(id);
    // 顺带把最新数据边界与运行列表同步，避免页面停在旧状态
    const [meta, runs] = await Promise.all([api('/api/meta'), api('/api/runs')]);
    state.meta = meta;
    state.runs = runs.runs;
    fillRunSelects();
    toast('已重新读取这条记录（不会重算）');
  } catch (e) {
    /* 原来是 try/finally 没有 catch：读取失败时异常会冒成
       unhandledrejection，控制台报错而用户只看到按钮恢复原状，
       不知道发生了什么。 */
    toast('读取失败：' + (e.message || e), 4000);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
};

/* 净值图工具栏 */
$('#navReset').onclick = () => {
  if (charts.nav) { charts.nav.view = { start: 0, end: 1 }; charts.nav.draw(); }
};
$('#navZoomIn').onclick = () => zoomBy(0.62);
$('#navZoomOut').onclick = () => zoomBy(1.6);
$('#showTrades').onchange = e => {
  state.showTrades = e.target.checked;
  if (state.currentResult) renderResult(state.currentResult);
};

/* ---------------------------------------------------------- 页面导览
 *
 * 系统有 10 个页面，光靠标签名看不出每页解决什么问题。
 * 这里集中维护一份导览：总览页的页面地图、顶栏悬停提示、
 * 每页顶部的一句话说明都从这里取，避免三处各写一份而互相不一致。
 *
 * 字段：
 *   id     与 data-view 一致
 *   name   页面名
 *   group  分组（quick 上手 / core 核心分析 / adv 进阶检验 / tool 工具）
 *   ask    这一页回答什么问题（一句话，尽量用提问句）
 *   does   具体做什么（1-2 句，说清操作与产出）
 *   read   看的时候该看哪些数字
 *   needs  前提条件（例如要先跑一次回测）
 */
const PAGE_GUIDE = [
  {
    id: 'library', name: '因子与策略', group: 'quick',
    ask: '系统到底用了哪些因子、哪些策略？规则是怎么定义的？',
    does: '列出全部 {nFac} 个因子与 {nStr} 个策略的完整定义、参数、引用关系，'
        + '并标注哪些因子没有进入任何策略。可按类别筛选。',
    read: '因子看「类别 / 参数 / 最少历史数据」，策略看「引用哪些因子 / 顺势还是逆势」',
    needs: '',
  },
  {
    id: 'run', name: '设置与运行', group: 'quick',
    ask: '改参数、换区间之后结果会怎样？',
    does: '选策略、选区间、改成本与阈值，点「开始回测」真的从头跑一遍撮合，'
        + '生成一条可回溯的运行记录。',
    read: '先看「一次回测到底做了什么」那个流程，再改参数',
    needs: '',
  },
  {
    id: 'result', name: '结果比较', group: 'quick',
    ask: '这套策略跑下来到底赚了还是亏了？比买入持有好在哪？',
    does: '净值曲线、仓位状态、11 项指标对比、回撤曲线四张图，'
        + '每张图下方有 AI 解读，并可与基准逐项对比。',
    read: '累计收益、最大回撤、夏普；再看空仓比例——低仓位会同时压低收益和回撤',
    needs: 'need_run',
  },
  {
    id: 'inspect', name: '过程检查', group: 'quick',
    ask: '某一天为什么买、为什么卖？依据是什么？',
    does: '按日期逐日翻，看当天所有因子的取值、信号方向、决策理由与最终成交，'
        + '可跳到下一笔交易。',
    read: '重点看「决策前 → 目标」的变化，以及触发它的那几个因子',
    needs: 'need_run',
  },
  {
    id: 'optimize', name: '参数优化', group: 'core',
    ask: '参数调到多少最好？换个参数结果会不会崩？',
    does: '对两个参数做 5×5 网格扫描，画成热力图，点任一格子看该组合的完整指标；'
        + '另有单参数敏感性曲线。',
    read: '不要只看最优点，要看最优点周围是否平坦——四周陡降的最优点通常是过拟合',
    needs: '', cost: '现场计算，1 秒内出结果',
  },
  {
    id: 'robustness', name: '稳健性', group: 'core',
    ask: '这个结果是真本事还是运气？换个时间段还成立吗？',
    does: 'Walk-forward 滚动选参验证样本外表现、蒙特卡洛重排检验是否依赖交易顺序、'
        + '按半年分段看稳定性。',
    read: '样本外是否仍为正、正收益窗口占比、真实结果在重排分布中的百分位',
    needs: '', cost: '现场计算，通常 1 秒内',
  },
  {
    id: 'factors', name: '因子分析', group: 'core',
    ask: '{nFac} 个因子里，哪些真的能预测未来收益？哪些在失效？',
    does: '逐因子算 Rank IC、ICIR、分层收益与相关性矩阵，'
        + '判断预测力强弱、稳定性与是否重复。',
    read: 'IC 看方向与强度，ICIR 看稳定性，分层单调看能否转成信号；'
        + '相关性高说明因子之间在重复计量',
    needs: '', cost: '现场计算，通常 1 秒内',
  },
  {
    id: 'multi', name: '多标的', group: 'adv',
    ask: '这套规则换到别的市场还成立吗？适用边界在哪？',
    // 数量由 uniStat() 动态取，避免标的池增删后导览文案与实际不符
    does: () => `把这套参数原封不动搬到另外 ${uniStat().nChecks} 只不同类别的 ETF 上跑，`
        + '逐一对比策略与买入持有的超额。',
    read: '看有几只跑赢、哪只最差、差在什么行情下；这里的结果不能反过来用于调参',
    needs: '', cost: () => `现场跑 ${uniStat().nAll} 只，通常 1 秒内`,
  },
  {
    id: 'export', name: '结果导出', group: 'tool',
    ask: '这些数字怎么带走、怎么核对？',
    does: '下载某次运行的 config.json、run.json 与五个 CSV，'
        + '页面内直接显示 config 全文。',
    read: '要复现某个结果，把对应 run_id 的整个目录下载下来即可',
    needs: 'need_run',
  },
];

const PAGE_GROUP = {
  quick: { label: '上手三步', desc: '第一次用按这个顺序走一遍' },
  core: { label: '核心分析', desc: '回答「这套策略靠不靠得住」' },
  adv: { label: '边界检验', desc: '回答「换个市场还灵不灵」' },
  tool: { label: '工具', desc: '把结果带走、核对' },
};

/* 把导览注入三个位置：总览页地图、顶栏悬停提示、各页顶部说明 */
function mountPageGuide() {
  renderPageMap();
  mountTabHints();
  mountViewIntros();
}

/* 总览页：页面地图 */
function renderPageMap() {
  const box = $('#pageMap');
  if (!box) return;
  const groups = {};
  PAGE_GUIDE.forEach(p => (groups[p.group] = groups[p.group] || []).push(p));

  /* 「需先跑回测」的提示要按实际情况显示：
     已有运行记录时不该还写着需要先跑，否则读者会以为系统没准备好。 */
  const hasRun = (state.runs || []).length > 0;
  const NEEDS_ICON = p => {
    if (p.needs !== 'need_run') return '';
    return hasRun
      ? '<span class="pm-ok">已有记录</span>'
      : '<span class="pm-need" title="本页需要一个运行结果作为输入">需先跑一次回测</span>';
  };

  box.innerHTML = Object.keys(PAGE_GROUP).map(g => {
    const items = groups[g] || [];
    if (!items.length) return '';
    return `
      <div class="pm-group${items.length === 1 ? ' single' : ''}">
        <div class="pm-gh">
          <span class="pm-gname">${PAGE_GROUP[g].label}</span>
          <span class="pm-gdesc">${PAGE_GROUP[g].desc}</span>
        </div>
        ${items.map(p => {
          // does / cost 允许写成函数：依赖数据的数字（几只标的）在渲染时才求值，
          // 否则标的池一变，导览文案就与页面实际不符。
          /* {nFac} / {nStr} 之类的占位符也在渲染时替换：
             因子和策略都能增删，写死「13 个因子」迟早变假话。 */
          const val = v => {
            let s = typeof v === 'function' ? v() : (v || '');
            if (typeof s !== 'string') return s;
            const nF = (state.factors || []).length;
            const nS = (state.strategies || []).length;
            // 数据还没加载时不要渲染成「全部 0 个因子」，退成中性说法
            s = s.replace(/\{nFac\}/g, nF > 0 ? String(nF) : '全部')
              .replace(/\{nStr\}/g, nS > 0 ? String(nS) : '全部');
            return s;
          };
          return `
          <div class="pm-item" data-goto="${p.id}" tabindex="0" role="button">
            <div class="pm-top">
              <span class="pm-name">${p.name}</span>
              ${NEEDS_ICON(p)}
              <span class="pm-go">进入 →</span>
            </div>
            <div class="pm-ask">${val(p.ask)}</div>
            <div class="pm-does">${val(p.does)}</div>
            <div class="pm-read"><b>看什么</b>${val(p.read)}</div>
            ${p.cost ? `<div class="pm-cost">${val(p.cost)}</div>` : ''}
          </div>`;
        }).join('')}
      </div>`;
  }).join('');

  $$('.pm-item', box).forEach(el => {
    el.onclick = () => switchView(el.dataset.goto);
    el.onkeydown = e => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        switchView(el.dataset.goto);
      }
    };
  });
}

/* 顶栏：悬停显示这一页干什么 */
function mountTabHints() {
  $$('.tab').forEach(t => {
    const g = PAGE_GUIDE.find(p => p.id === t.dataset.view);
    if (!g) return;
    if (!t.title) t.title = `${g.name}：${g.ask}`;
  });
}

/* 单独刷新某一页的顶部说明（运行记录增删后调用） */
function refreshViewIntro(name) {
  const g = PAGE_GUIDE.find(p => p.id === name);
  const sec = document.getElementById('view-' + name);
  if (!g || !sec) return;
  const div = sec.querySelector('.view-intro');
  if (!div) return;
  let need = '';
  if (g.needs === 'need_run') {
    need = (state.runs || []).length
      ? '' : '<span class="vi-need">本页需要一个运行结果，请先到「设置与运行」跑一次</span>';
  }
  div.innerHTML = `<span class="vi-q">${g.ask}</span>` + need
    + (g.cost ? `<span class="vi-cost">${typeof g.cost === 'function' ? g.cost() : g.cost}</span>` : '');
}

/* 各页顶部：一行说明「这页回答什么问题」 */
function mountViewIntros() {
  PAGE_GUIDE.forEach(p => {
    const sec = document.getElementById('view-' + p.id);
    if (!sec || sec.querySelector('.view-intro')) return;
    const div = document.createElement('div');
    div.className = 'view-intro';
    let need = '';
    if (p.needs === 'need_run') {
      need = (state.runs || []).length
        ? '' : '<span class="vi-need">本页需要一个运行结果，请先到「设置与运行」跑一次</span>';
    }
    div.innerHTML = `<span class="vi-q">${p.ask}</span>` + need
      + (p.cost ? `<span class="vi-cost">${typeof p.cost === 'function' ? p.cost() : p.cost}</span>` : '');
    sec.insertBefore(div, sec.firstChild);
  });
}

/* 先同步暴露全局工具，再启动。
   顺序很重要：analysis.js 在 app.js 之后加载，其顶层的
   `const api = window.api` 需要此时已有值。 */
exposeGlobals();
boot();
/* 导览不依赖后端数据，直接挂载，保证首屏就能看到页面地图 */
mountPageGuide();