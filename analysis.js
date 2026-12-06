/* ===================================================================
 * 高级分析页面：参数优化 / 稳健性 / 因子分析 / 多标的
 *
 * 依赖 charts.js（G01Charts）与 app.js 暴露的全局工具
 * =================================================================== */

'use strict';

/* 从 app.js 暴露的全局工具中取值。
   注意：不能在这里再声明一次 `const $`，因为 app.js 与 analysis.js 都是
   普通 <script>，共享同一个顶层作用域，重复声明会抛 SyntaxError
   并导致整个文件不执行。改用带前缀的名字。 */
const $q = (s, r) => window.$(s, r);
const apiCall = (p, o) => window.api(p, o);

/* HTML 转义（复用 app.js 的 esc）。

   为什么本文件也需要：标的名称、类别、错误文案都来自 universe.json
   与后端异常信息，属于外部数据。直接拼进 innerHTML 时，
   含 & < > 的取值会被当成标签解析——轻则显示错乱，重则整段结构被吃掉。
   app.js 在 boot 时把它挂到 window 上；这里加一层兜底，
   保证 analysis.js 单独被加载（或加载顺序变化）时也不会炸。 */
function escH(v) {
  if (typeof window.esc === 'function') return window.esc(v);
  return String(v === null || v === undefined ? '' : v)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/* ---------------------------------------------------------- 通用 */
function setStatus(el, text, kind) {
  const node = $q(el);
  if (!node) return;
  node.className = 'status-bar' + (kind ? ' ' + kind : '');
  node.textContent = text;
}

/* 把后端因子结果压成解读用的精简结构。

   以前只传 name/ic/t 三个字段，模型只能「按 IC 排序报一遍数」，
   说不出因子稳不稳、分层有没有梯度、IC 是在变强还是变弱。
   后端其实给了 icir / positive_ratio / monotonic / spread /
   hit_rate / ic_series，全部用上才能讲出有信息量的话。 */
function packFactors(fs) {
  return (fs || []).map(f => {
    // IC 序列切成前后两段，用来看有效性是衰减还是增强
    const ser = f.ic_series || [];
    let first = null, second = null, drift = null;
    if (ser.length >= 8) {
      const h = Math.floor(ser.length / 2);
      const a = ser.slice(0, h).map(x => Number(x.ic)).filter(isFinite);
      const b = ser.slice(h).map(x => Number(x.ic)).filter(isFinite);
      if (a.length && b.length) {
        first = a.reduce((s, v) => s + v, 0) / a.length;
        second = b.reduce((s, v) => s + v, 0) / b.length;
        drift = second - first;
      }
    }
    // 分层：各组平均收益与命中率，用于判断单调性有多强
    const lay = f.layered || [];
    return {
      name: f.name, ic: f.ic_mean, t: f.t_stat,
      icir: f.icir, pos_ratio: f.positive_ratio,
      n: f.ic_n,
      monotonic: f.monotonic === true,
      spread: f.spread,
      layers: lay.map(g => ({ ret: g.mean_return, hit: g.hit_rate })),
      ic_first: first, ic_second: second, ic_drift: drift,
    };
  });
}

/* ---------------------------------------------------- 图表解读上下文
 *
 * 参数优化 / 稳健性 / 因子分析这三页的图，同时牵扯「策略 / 标的 / 因子 /
 * 参数」好几个维度。以前每个 builder 只把自己那几个数字塞进 ctx，
 * 模型不知道这张图固定了什么、变化了什么、说的是哪只标的，只能写
 * 「策略跑赢基准」「因子表现分化」这类放之四海皆准却看不出对象的空话。
 *
 * 这里统一构造 chartctx：把「这张图在讲什么」显式写清楚——
 *   subject  策略名+ID+标的（谁）
 *   scope    这张图的固定条件与变化对象（讲什么）
 *   chart    图表本身的类型与口径
 * 后端 facts 提取与 prompt 都读它，避免模型自由发挥。
 */
function chartCtx(o) {
  /* 注意：不能在分析页直接沿用 G01Interpret.subject。
     那个值是「结果比较」页最近一次选中运行的策略，分析页是独立计算的，
     若沿用会张冠李戴（例如在因子分析页显示上一个运行的策略名）。
     所以这里只认调用方显式传入的 subject。

     其余字段（best / sharpe_range / segments / factors 等）必须原样带上——
     这里只做 scope/caveat 的规整，不能当成白名单，
     否则图表数据会被悄悄丢掉，解读只剩「未取到数据」。 */
  const out = Object.assign({}, o);
  out.chart = o.chart || '';
  out.title = o.title || '';
  out.subject = Object.assign({}, o.subject || {});
  out.scope = (o.scope || []).filter(Boolean);
  out.caveat = (o.caveat || []).filter(Boolean);
  return out;
}

/* 策略下拉的值 → 「名字（id）」 */
function stratLabel(sid) {
  const s = (window.state.strategies || []).find(x => x.strategy_id === sid);
  return s ? `${s.name}（${s.strategy_id}）` : (sid || '');
}

/* 标的代码 → 「名字（代码）」 */
function assetLabel(code) {
  const a = ((window.state.universe || {}).assets || []).find(x => x.asset_id === code);
  return a ? `${a.name}（${code}）` : (code || '');
}

function clearStatus(el) {
  const node = $q(el);
  if (!node) return;
  node.className = 'hint';
  node.textContent = '';
}

/* 把图表容器换成一句占位文字，并**丢弃缓存的图表实例**。

   为什么必须丢掉：图表实例（G01Charts.Line/Bar）在构造时把 canvas 挂进
   容器，是「一次性」的。若只写 `container.innerHTML = '无数据'`，
   容器里的 canvas 被移除、实例仍缓存在 state 里指向那个游离的 canvas。
   之后再拿到数据时，代码走 `if (!state.chart) 新建` 的分支——实例还在，
   于是 setSeries 把图画在一块已经不在文档里的 canvas 上：
   页面永远空白，而且没有任何报错。

   这条路径是真实可达的：先把结束日期改到很短（分不出窗口 / 分段不足），
   再改回来，图就再也画不出来了。

   参数：
     holder  容器选择器（如 '#wfChart'）
     state   哪个页面的图表缓存对象（rbState / faState / optState）
     key     该对象里存图表实例的字段名（如 'wf'）
     msg     占位文字

   为什么显式传 state 而不是靠 key 猜：三个 state 里都有 data 字段，
   且将来很可能加同名字段。靠「哪个对象有这个 key 就清哪个」会在
   一个页面里悄悄清掉另一个页面的图表实例，且不会报错。 */
function emptyChart(holder, state, key, msg) {
  const el = $q(holder);
  if (!el) return;
  el.innerHTML = '<div class="empty">' + msg + '</div>';
  /* state 由调用方显式传入（rbState / faState / optState）。
     不靠「哪个对象有同名 key 就清哪个」来猜：三个 state 里都有 data，
     将来也可能加同名字段，靠猜会在一个页面里悄悄清掉另一个页面的
     图表实例，而且不会报错——这种错最难查。 */
  if (state && key) state[key] = null;
}

function fillSelect(sel, items, valueKey, labelFn, defaultVal) {
  const el = $q(sel);
  if (!el) return;
  el.innerHTML = items.map(it => {
    const v = it[valueKey];
    return `<option value="${v}">${labelFn(it)}</option>`;
  }).join('');
  if (defaultVal !== undefined) el.value = defaultVal;
}

/* 标的池。资产池只有 510300，由 universe.json 的 role 字段标识；
   其余标的是为跨资产检验加入的样本。
   下拉里全部列出，但会标注角色，避免误以为它们同属资产池。 */
const POOL_ASSET = '510300';

/* 取某标的的角色：'asset_pool' 或 'robustness_check' */
function roleOf(assetId) {
  const assets = (window.state.universe && window.state.universe.assets) || [];
  const a = assets.find(x => x.asset_id === assetId);
  return (a && a.role) || (assetId === POOL_ASSET ? 'asset_pool' : 'robustness_check');
}

/* 从 universe.json 汇总标的构成。
   页面上原来把「6 只」「5 只检验样本」写死在文案里，一旦标的池增删就变成假话，
   这里统一从数据算，所有计数都引用它。 */
function assetStats() {
  const assets = (window.state.universe && window.state.universe.assets) || [];
  const pool = assets.filter(a => a.role === 'asset_pool');
  const checks = assets.filter(a => a.role !== 'asset_pool');
  return {
    assets, pool, checks,
    nAll: assets.length, nPool: pool.length, nChecks: checks.length,
  };
}

/* 资产池标的 id（正常情况下只有 1 只），供各页文案点名用 */
function poolAssetId() {
  const a = assetStats().pool[0];
  return (a && a.asset_id) || POOL_ASSET;
}

function fillAssetSelect(sel) {
  const assets = (window.state.universe && window.state.universe.assets) || [];
  if (!assets.length) {
    $q(sel).innerHTML = '<option value="510300">510300 沪深300ETF（资产池）</option>';
    return;
  }
  $q(sel).innerHTML = assets.map(a => {
    const tag = (a.role === 'asset_pool') ? '（资产池）' : '（检验样本）';
    return `<option value="${a.asset_id}">${a.asset_id} ${a.name}${tag}</option>`;
  }).join('');
  $q(sel).value = POOL_ASSET;
}

/* 在非资产池标的上操作时给出提醒：这些标的只用于检验，不用于选参。
   独立容器，不与状态栏混用（状态栏会被 setStatus 反复覆盖）。 */
function noteIfNotPool(hostId, asset) {
  const host = $q(hostId);
  if (!host) return;
  const boxId = hostId.replace('#', '') + 'Warn';
  const existing = $q('#' + boxId);

  if (asset === POOL_ASSET) {
    if (existing) existing.remove();
    return;
  }

  const html = `<div class="status-bar warn" id="${boxId}" style="margin:10px 0">
    <span>当前标的是<b>检验样本</b>，不属于资产池。
    在这里扫出的最优参数只适用于该标的，<b>不能用作策略参数</b>——
    否则等于拿检验样本调参，结论会虚高且无法证伪。
    主策略的正式参数请看 510300（资产池）。</span>
  </div>`;

  if (existing) {
    existing.outerHTML = html;
  } else {
    // 插到卡片里第一个图表容器之前，位置固定在结果上方
    host.insertAdjacentHTML('beforebegin', html);
  }
}

/* ===================================================================
 * 一、参数优化
 * =================================================================== */
/* 参数名到中文说明，用于热力图轴标题（用户不一定知道 entry_adx 是什么） */
const PARAM_LABEL = {
  entry_adx: '入场 ADX 阈值',
  exit_adx: '离场 ADX 阈值',
  entry_gap: '入场均线比值门槛',
  exit_gap: '离场均线比值门槛',
  period: '布林带窗口（日）',
  nbdev: '布林带标准差倍数',
  fast: 'MACD 快线周期（日）',
  slow: 'MACD 慢线周期（日）',
  oversold: 'RSI 超卖阈值',
  overbought: 'RSI 超买阈值',
  entry_score: '入场分数门槛',
  exit_score: '离场分数门槛',
};
function paramLabel(p) {
  return PARAM_LABEL[p] ? `${PARAM_LABEL[p]}（${p}）` : p;
}

/* 各页策略下拉的默认选中项：一律跟「当前主策略」。
   原来各页都写 (cat[0] && cat[0].strategy_id)，等于默认永远选中策略目录第一条；
   用户设了主策略后，只有运行页跟着变，参数优化/稳健性/多标的还停在旧策略，
   同一套分析里出现两种默认对象，很容易看串。 */
function defaultStrategyId() {
  const cat = (window.state && window.state.strategies) || [];
  const primary = ((window.state && window.state.meta) || {}).primary_strategy || '';
  if (cat.some(s => s.strategy_id === primary)) return primary;
  return (cat[0] && cat[0].strategy_id) || 'g01_multi_trend';
}

/* 参数值显示：25.0 → 25。
   接口返回的是浮点（15.0/25.0），直接印出来是「25.0」，
   而参数本身都是整数档位，多一个小数位既占宽又显得像精确测量。 */
function fmtParamVal(v) {
  const n = Number(v);
  if (!isFinite(n)) return String(v);
  return Number.isInteger(n) ? String(n) : String(Number(n.toFixed(4)));
}

const optState = { data: null, heat: null, curve: null };

async function initOptimize() {
  // 默认选中当前主策略，与运行页保持一致
  const cat = (window.state && window.state.strategies) || [];
  fillSelect('#optStrategy', cat, 'strategy_id',
    s => `${s.name}（${s.strategy_id}）`, defaultStrategyId());
  fillAssetSelect('#optAsset');

  $q('#optStrategy').onchange = async () => {
    /* 顺序很重要：先跑扫描拿到该策略的数据，再画敏感性曲线。
       原来反了（先画曲线再扫描），曲线那一步拿不到新策略的数据，
       只能自己再请求一次 /api/optimize —— 一次切换打两遍几十组回测。 */
    await runOptimize();
    await loadOneDParams();
  };
  // 切换标的时重新扫描（警告由 runOptimize 内部统一处理，避免重复插入）
  $q('#optAsset').onchange = async () => {
    await runOptimize();
    await renderOneDCurve();
  };
  $q('#optRun').onclick = runOptimize;

  /* 首次进入：先扫描，再填下拉并画曲线。
     原先是 loadOneDParams() 内部直接画，同样会多请求一次。 */
  await runOptimize();
  await loadOneDParams();
}

let oneDGrids = {};

async function loadOneDParams() {
  try {
    const g = await apiCall('/api/grids');
    oneDGrids = g.one_d || {};
  } catch (e) { oneDGrids = {}; }

  const sid = $q('#optStrategy').value;
  const params = Object.keys(oneDGrids[sid] || {});
  if (params.length) {
    /* 直接填充字符串数组，不能传对象（会渲染成 [object Object]）。
       下拉里显示中文名 + 键名，与页面上其他选择器保持一致——
       原来只有英文键名 entry_adx，非专业读者看不出这是什么。 */
    const el = $q('#optOneDParam');
    el.innerHTML = params.map(p =>
      `<option value="${p}">${PARAM_LABEL[p] || p}（${p}）</option>`).join('');
    /* 显式选中第一项，不依赖「浏览器会自动选第一个」。
       切换策略后，若新策略的参数名与旧的不同（entry_adx → entry_gap），
       浏览器确实会把 value 重置为第一项；但这一步在部分场景下
       （例如同参数名但列表变短）不一定发生，届时 value 会是空串，
       renderOneDCurve 取不到 grid，曲线区就停在上一只策略的图上。 */
    if (!el.value && params.length) el.value = params[0];
    el.onchange = () => renderOneDCurve();
    renderOneDCurve();
  } else {
    $q('#optOneDParam').innerHTML = '<option>该策略无单参数曲线</option>';
    emptyChart('#optCurve', optState, 'curve', '该策略未定义单参数扫描');
  }
}

/* 参数扫描的请求序号。一次扫描要跑几十次回测（秒级），
   用户在等待中换策略/换标的会再发一次请求。
   若不加守卫，两次请求同时在路上：
     · 服务器白跑两份
     · 先发的后到，会把新策略的结果覆盖成旧的 —— 界面显示的策略名
       与热力图数字来自不同策略，且看不出来。
   用自增序号只认最后一次。 */
let optSeq = 0;

async function runOptimize() {
  const sid = $q('#optStrategy').value;
  const asset = $q('#optAsset').value;
  const start = $q('#optStart').value;
  /* 结束日为空时传 latest，而不是空串：
     后端对空串的处理是「取该标的末日」，行为虽然一样，
     但空串在 URL 里会变成 `end=`，日志里看不出是「没选」还是「选了空值」。 */
  const end = $q('#optEnd').value || 'latest';

  /* 前端先做一次明显错误的自检，省掉一次必然失败的请求。
     后端仍会校验（地址栏可以绕过），这里只是让提示更快更近。 */
  if (start && end !== 'latest' && start > end) {
    setStatus('#optStatus',
      `起始日期（${start}）不能晚于结束日期（${end}），请调整后再扫描。`, 'err');
    return;
  }

  const seq = ++optSeq;
  const btn = $q('#optRun');
  if (btn) btn.disabled = true;

  noteIfNotPool('#optStatus', asset);
  setStatus('#optStatus', '正在扫描参数网格…', 'loading');
  try {
    const q = `strategy_id=${encodeURIComponent(sid)}`
      + `&asset=${encodeURIComponent(asset)}`
      + `&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
    const d = await apiCall('/api/optimize?' + q);
    if (seq !== optSeq) return;      // 已发起新的扫描，这份结果作废
    if (d.error) throw new Error(d.error);
    optState.data = d;

    // 热力图
    if (!optState.heat) {
      optState.heat = new G01Charts.Heatmap('#optHeatmap', {
        height: 360,
        xTitle: paramLabel(d.x_param),
        yTitle: paramLabel(d.y_param),
        valueName: '夏普',
        /* 夏普有正负意义：>0 才是赚钱。用「以 0 为中点」的发散色阶，
           正绿负红。单向色阶会让 -0.27 显得比 -0.05 更深，
           观感上像「越多越好」，与事实相反。 */
        zeroCentered: true,
        onPick: onHeatPick,
      });
    }
    optState.heat.opts.xTitle = '横轴：' + paramLabel(d.x_param);
    optState.heat.opts.yTitle = '纵轴：' + paramLabel(d.y_param);
    optState.heat.setData(d.matrix, d.x_values, d.y_values,
      // 空值（无交易/样本不足）显示短横线，不要显示 NaN
      v => (v === null || v === undefined || v === '' || isNaN(Number(v)))
        ? '—' : Number(v).toFixed(2));

    // 默认选中最优单元格
    const best = d.best;
    if (best) {
      const col = d.x_values.indexOf(best.params[d.x_param]);
      const row = d.y_values.indexOf(best.params[d.y_param]);
      if (row >= 0 && col >= 0) {
        optState.heat.setSelected({ row, col });
        showPickDetail(row, col, true);
      }
    }

    // 判断「这组参数是否真的产生了交易」：
    // 夏普为空通常意味着零交易或收益无波动，此时不能说"最优夏普 NaN"
    const bestSharpe = best && best.metrics ? best.metrics.sharpe : null;
    const bestTrades = best && best.metrics ? best.metrics.trade_count : null;
    const sharpeOk = bestSharpe !== null && bestSharpe !== undefined
      && bestSharpe !== 'NA' && !isNaN(Number(bestSharpe));

    if (sharpeOk) {
      /* 带上「相对默认参数提升多少」：单说「最优夏普 0.396」
         读者无法判断这次扫描值不值得采纳。 */
      const bm = d.base_metrics || {};
      const bs = bm.sharpe;
      let cmp = '';
      if (bs !== null && bs !== undefined && bs !== 'NA' && !isNaN(Number(bs))) {
        const up = Number(bestSharpe) - Number(bs);
        cmp = ` · 默认参数夏普 ${Number(bs).toFixed(3)}`
          + `（${up >= 0 ? '+' : ''}${up.toFixed(3)}）`;
      }
      setStatus('#optStatus',
        `扫描完成：${d.total} 组参数，最优夏普 ${Number(bestSharpe).toFixed(3)}`
        + ` （${paramLabel(d.y_param)}=${best.params[d.y_param]}，`
        + `${paramLabel(d.x_param)}=${best.params[d.x_param]}）`
        + cmp,
        '');
    } else if (bestTrades === 0) {
      /* 原来写「4 年内一次都没触发」——区间不一定 4 年，改为按实际区间说 */
      const per = d.period || {};
      const span = per.start && per.end ? `${per.start} ~ ${per.end}` : '该区间';
      setStatus('#optStatus',
        `扫描完成：${d.total} 组参数，但该参数区间的组合均未产生交易`
        + `（入场条件过严，${span} 内一次都没触发）。请放宽搜索区间或检查策略逻辑。`,
        'warn');
    } else {
      setStatus('#optStatus',
        `扫描完成：${d.total} 组参数，但无法计算夏普`
        + `（可能收益无波动或样本过少）。`,
        'warn');
    }
    bindOptimizeInsight(d);
  } catch (e) {
    // 旧请求的失败不该覆盖新扫描的状态提示
    if (seq !== optSeq) return;
    /* 自定义组合策略没有可扫描的数值参数（阈值就是规则本身），
       后端会返回「该策略未定义可优化参数」。
       这不是错误，要说清楚原因和替代做法，否则页面上只剩一句「失败」，
       用户会以为策略有问题。 */
    const msg = e.message || '';
    if (/未定义可优化参数/.test(msg)) {
      setStatus('#optStatus',
        '这套自定义策略没有可扫描的数值参数——阈值就是规则本身。'
        + '要比较不同阈值，请在「因子与策略」页复制一份策略、改阈值后分别回测。',
        'warn');
      /* 必须走 emptyChart：直接写 innerHTML 会把 canvas 从文档里摘掉，
         而 optState.heat 仍缓存着那个游离的图表实例。之后切到有参数
         的策略时，setData 会画在一块不存在的 canvas 上——热力图永远空白
         且不报错。 */
      emptyChart('#optHeatmap', optState, 'heat',
        '组合策略的阈值写在规则里，没有可扫描的数值参数');
      $q('#optPick').innerHTML = '';
    } else {
      setStatus('#optStatus', '扫描失败：' + msg, 'err');
      /* 失败时同样要清空热力图与详情：
         否则页面留着上一次成功的热力图，而状态行写着「扫描失败」，
         读者会把旧图的数字当成本次结果。 */
      emptyChart('#optHeatmap', optState, 'heat',
        '本次扫描失败，图中无结果（' + msg + '）');
      $q('#optPick').innerHTML = '';
    }
  } finally {
    // 只有最后一次请求才恢复按钮；被取代的请求不要提前解开
    if (seq === optSeq && btn) btn.disabled = false;
  }
}

/* 参数优化热力图的实时解读 */
function bindOptimizeInsight(d) {
  if (typeof G01Interpret === 'undefined') return;
  G01Interpret.attach('optHeatmap', 'optheat', () => {
    if (!d || !d.best) return null;
    // 夏普取值范围
    const flat = [];
    (d.matrix || []).forEach(row => (row || []).forEach(v => {
      if (v !== null && v !== undefined && isFinite(v)) flat.push(v);
    }));
    const bestRow = d.y_values.indexOf(d.best.params[d.y_param]);
    const bestCol = d.x_values.indexOf(d.best.params[d.x_param]);
    const edge = bestRow === 0 || bestRow === d.y_values.length - 1
      || bestCol === 0 || bestCol === d.x_values.length - 1;
    /* 这张图同时涉及策略、标的、两个参数。
       以前只传 best/sharpe_range，模型不知道横纵轴是什么参数、
       在哪个标的、扫描了多少组，只能写「参数敏感」这类空话。 */
    const cells = (d.x_values.length * d.y_values.length);
    return chartCtx({
      chart: 'optheat',
      title: '参数优化热力图',
      subject: {
        id: d.strategy_id,
        name: stratLabel(d.strategy_id),
        asset: assetLabel(d.asset),
      },
      scope: [
        `图中固定为策略 ${stratLabel(d.strategy_id)}、标的 ${assetLabel(d.asset)}、`
        + `区间 ${d.period.start} 至 ${d.period.end}；`
        + `唯一变化的是两个参数：横轴 ${paramLabel(d.x_param)}（${d.x_values.join('/')}），`
        + `纵轴 ${paramLabel(d.y_param)}（${d.y_values.join('/')}），共 ${cells} 组。`,
        /* 色阶说明必须与实际图例一致：
           深色主题下的色阶是「青绿=夏普高、暗红=夏普低、中间偏暗=接近 0」，
           不是「越深越高」——早期这句照搬浅色主题的说法，与图完全对不上。 */
        `每个格子是该参数组合下的夏普比率：青绿越亮夏普越高，红色越亮夏普越低，`
        + `接近 0 的格子颜色最暗。`,
      ],
      best: { params: d.best.params, metrics: d.best.metrics },
      best_is_edge: edge,
      sharpe_range: flat.length ? [Math.min(...flat), Math.max(...flat)] : null,
      x_param: d.x_param, y_param: d.y_param,
      x_label: paramLabel(d.x_param), y_label: paramLabel(d.y_param),
      x_values: d.x_values, y_values: d.y_values,
      n_cells: cells,
    });
  }, { title: '参数热力图解读' });
}

function onHeatPick(cell) {
  showPickDetail(cell.row, cell.col);
}

function showPickDetail(row, col, isBest) {
  const d = optState.data;
  if (!d || !d.detail[row] || !d.detail[row][col]) return;
  const m = d.detail[row][col];

  const bestP = d.best ? d.best.params : {};
  const isDefault = (m.y === bestP[d.y_param] && m.x === bestP[d.x_param]);
  const base = d.base_params || {};

  /* 与策略默认值对比。只报「最优夏普 0.396」读者无法判断好坏，
     必须给出参照：这一组相对默认参数把哪几个参数改成了什么。 */
  const deltas = [];
  const fmtV = v => (typeof v === 'number' && v % 1 !== 0 ? v.toFixed(2) : String(v));
  [d.y_param, d.x_param].forEach(p => {
    if (!p) return;
    const cur = m[p === d.y_param ? 'y' : 'x'];
    const dv = base[p];
    if (dv !== undefined && dv !== null && String(dv) !== String(cur)) {
      deltas.push(`${paramLabel(p)}：默认 ${fmtV(dv)} → 本组 ${fmtV(cur)}`);
    }
  });

  const numOr = (v, dg = 3) =>
    (v === null || v === undefined || v === 'NA' || isNaN(Number(v)))
      ? 'NA' : Number(v).toFixed(dg);
  const pctOr = v => (v === null || v === undefined || v === 'NA' || isNaN(Number(v)))
    ? 'NA' : (Number(v) * 100).toFixed(2) + '%';

  /* 夏普用中性色：它是风险调整后的强度，不是「涨跌」；
     累计/年化收益按涨红跌绿；回撤按风险色（负数标红）。 */
  const sh = m.sharpe;
  const shCls = (sh === null || sh === undefined || sh === 'NA' || isNaN(Number(sh)))
    ? '' : (Number(sh) < 0 ? 'up' : '');
  const retCls = v => (Number(v) >= 0 ? 'up' : 'down');
  const ddCls = v => (Number(v) < 0 ? 'up' : '');

  $q('#optPick').innerHTML = `
    <div class="decision-box">
      <div class="dtitle">
        选中参数组合${isDefault ? '（全网格最优）' : ''}
      </div>
      <span class="metric-pill">${paramLabel(d.y_param)} = ${fmtV(m.y)}</span>
      &nbsp;
      <span class="metric-pill">${paramLabel(d.x_param)} = ${fmtV(m.x)}</span>
      ${deltas.length
        ? `<div class="hint" style="margin-top:8px">相对策略默认参数：${deltas.join('；')}</div>`
        : `<div class="hint" style="margin-top:8px">与策略默认参数一致，未做调整。</div>`}
    </div>
    <div class="stat-grid">
      <div class="stat-cell">
        <div class="sk">夏普比率</div>
        <div class="sv"><span class="${shCls}">${numOr(m.sharpe)}</span></div>
      </div>
      <div class="stat-cell">
        <div class="sk">累计收益</div>
        <div class="sv"><span class="${retCls(m.cum_return)}">${pctOr(m.cum_return)}</span></div>
      </div>
      <div class="stat-cell">
        <div class="sk">年化收益</div>
        <div class="sv"><span class="${retCls(m.annual_return)}">${pctOr(m.annual_return)}</span></div>
      </div>
      <div class="stat-cell">
        <div class="sk">最大回撤</div>
        <div class="sv"><span class="${ddCls(m.max_drawdown)}">${pctOr(m.max_drawdown)}</span></div>
      </div>
      <div class="stat-cell">
        <div class="sk">交易笔数</div>
        <div class="sv">${m.trade_count}</div>
      </div>
    </div>`;
}

async function renderOneDCurve() {
  const sid = $q('#optStrategy').value;
  const param = $q('#optOneDParam').value;
  const grid = (oneDGrids[sid] || {})[param];
  /* param 为空说明下拉没有选中项。真实浏览器里 select 会自动选中
     第一项，但切换策略后若新策略的参数列表不含旧选中值，
     value 会变成空串——这时既不画图也不该留上一次的曲线。
     原来这里直接 return，页面上是上一只策略的曲线，看不出已经换策略。 */
  if (!param) {
    emptyChart('#optCurve', optState, 'curve', '请选择要扫描的参数');
    return;
  }
  if (!grid) {
    emptyChart('#optCurve', optState, 'curve',
      `该策略未定义「${PARAM_LABEL[param] || param}」的单参数扫描`);
    return;
  }
  const asset = $q('#optAsset').value;
  const start = $q('#optStart').value;
  /* 必须与 runOptimize 用同一套默认值（空 → 'latest'）。
     否则 runOptimize 按 end='latest' 请求、后端回填成 2026-12-04，
     这里再用 '' 去比 sameScope，永远不相等 → 每次切参数都白跑一遍全量扫描。 */
  const end = $q('#optEnd').value || 'latest';

  /* 复用已经拿到的扫描结果，不要重复请求。
     原来这里又调了一次 /api/optimize（与 runOptimize 完全同参数），
     等于切换策略时服务器白跑两遍几十组回测；而且两次请求并发时，
     状态栏会先显示「扫描中」再被改成「计算敏感性曲线」，
     最后又被扫描结果覆盖，文字来回跳。 */
  const cached = optState.data;
  /* 比「缓存这次扫描是否覆盖同一个区间」。

     不能直接拿 end 与 cached.period.end 比：end 可能是 'latest'
     或空，而后端一定会把它回填成具体交易日（2026-12-04）。
     两者永不相等 → sameScope 恒为 false → 每次换参数都白跑一遍全量扫描。
     这里按语义比：latest/空 只要缓存的 end 等于数据末日就算同区间。 */
  const lastDate = ((window.state && window.state.meta || {}).data || {}).last_date;
  const endIsLatest = (!end || end === 'latest');
  const sameScope = !!(cached
    && cached.strategy_id === sid && cached.asset === asset
    && (cached.period || {}).start === start
    && (endIsLatest
      ? (!lastDate || (cached.period || {}).end === lastDate)
      : (cached.period || {}).end === end));

  setStatus('#optStatus', '正在计算参数敏感性曲线…', 'loading');
  try {
    let d = cached;
    if (!sameScope) {
      const q = `strategy_id=${encodeURIComponent(sid)}`
        + `&asset=${encodeURIComponent(asset)}`
        + `&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
      d = await apiCall('/api/optimize?' + q);
      if (d.error) throw new Error(d.error);
    }

    // 后端已按 ONE_D_GRIDS 做了真正的单参数扫描（其余参数固定为默认值），
    // 直接用 one_d[param]，不再靠二维网格取边际（那样只有 5 个点且取值不符）
    const pts = (d.one_d && d.one_d[param]) || [];
    if (!pts.length) {
      emptyChart('#optCurve', optState, 'curve', '未取到该参数的单轴扫描结果');
      clearStatus('#optStatus');
      return;
    }

    const valid = pts.filter(p => p.sharpe !== null && p.sharpe !== undefined);
    if (!valid.length) {
      const allZeroTrades = pts.every(p => !p.trade_count);
      /* 走 emptyChart 而不是直接写 innerHTML：
         后者会把 canvas 摘出文档，而 optState.curve 仍缓存着图表实例，
         之后换了参数再画就画在游离 canvas 上（永远空白、不报错）。 */
      emptyChart('#optCurve', optState, 'curve',
        allZeroTrades
          ? '该参数的取值区间内均未产生交易（条件过严），无法绘制曲线。'
          : '该参数的取值均无法计算夏普。');
      clearStatus('#optStatus');
      return;
    }

    if (!optState.curve) {
      optState.curve = new G01Charts.Line('#optCurve', {
        height: 248,
        yFormat: v => Number(v).toFixed(2),
        yZeroLine: true,
        yTickHeight: 56,
        xTitle: '参数取值',
        yTitle: '夏普比率',
      });
    }
    optState.curve.setSeries([{
      name: `夏普（${param} 变化，其余参数取默认）`,
      color: '#34a48c',
      width: 2.2,
      area: true,
      areaBase: 0,
      fmt: v => Number(v).toFixed(3),
      data: valid.map(p => ({ x: String(p.x), y: Number(p.sharpe) })),
    }]);
    // 单参数曲线的横轴是离散取值，标签少而必须全部显示
    optState.curve.opts.xLabelGap = 1;
    optState.curve.draw();

    // 找出峰值所在取值，给一句结论
    const bestPt = valid.reduce((a, b) => (b.sharpe > a.sharpe ? b : a));
    setStatus('#optStatus',
      `${param} 在 ${bestPt.x} 处夏普最高（${Number(bestPt.sharpe).toFixed(3)}）`
      + `，共 ${valid.length} 个有效取值。`, '');
  } catch (e) {
    setStatus('#optStatus', '曲线绘制失败：' + e.message, 'err');
  }
}


/* ===================================================================
 * 二、稳健性
 * =================================================================== */
const rbState = { data: null, wf: null, mc: null, rg: null };
/* 检验请求序号：只认最后一次，避免换策略/换标的时旧响应覆盖新结果 */
let rbSeq = 0;

async function initRobustness() {
  // 默认选中当前主策略，与运行页保持一致
  const cat = (window.state && window.state.strategies) || [];
  fillSelect('#rbStrategy', cat, 'strategy_id',
    s => `${s.name}（${s.strategy_id}）`, defaultStrategyId());
  fillAssetSelect('#rbAsset');
  $q('#rbAsset').onchange = () => runRobustness();
  $q('#rbRun').onclick = runRobustness;
  runRobustness();
}

async function runRobustness() {
  const sid = $q('#rbStrategy').value;
  const asset = $q('#rbAsset').value;
  /* 次数要在前端也夹一次：后端会夹到 50~1000，
     但页面上的状态行读的是后端返回的真实 n_sims，
     这里只需保证不把 NaN 传出去（空输入框时 parseInt 得 NaN）。 */
  const simsRaw = parseInt($q('#rbSims').value, 10);
  const sims = isFinite(simsRaw) ? Math.max(50, Math.min(1000, simsRaw)) : 400;
  /* 区间必须显式传。原来只传 strategy_id/asset/n_sims，
     后端就退回写死的 2022-01-01 ~ 2025-12-31，
     导致 2026 年的行情根本没被检验，而页面上看不出这一点。 */
  const start = $q('#rbStart').value;
  const end = $q('#rbEnd').value || 'latest';

  /* 与参数优化页一致的并发守卫：一次检验要跑 25 组×N 窗口回测 + N 次重采样，
     用户等不及换策略/换标的会再发一次。不加守卫时先发的后到，
     会把新对象的结果覆盖成旧的——图上写着新策略，数字来自旧策略。 */
  const seq = ++rbSeq;
  const btn = $q('#rbRun');
  if (btn) btn.disabled = true;

  noteIfNotPool('#rbStatus', asset);
  setStatus('#rbStatus', '正在做 Walk-forward 与蒙特卡洛检验（可能需要几秒）…', 'loading');
  try {
    const q = `strategy_id=${encodeURIComponent(sid)}&asset=${encodeURIComponent(asset)}`
      + `&n_sims=${sims}`
      + `&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
    const d = await apiCall('/api/robustness?' + q);
    if (seq !== rbSeq) return;        // 已发起新的检验，这份结果作废
    if (d.error) throw new Error(d.error);
    rbState.data = d;

    renderWalkForward(d);
    renderMonteCarlo(d);
    renderRegime(d);
    bindRobustnessInsights(d);

    const wf = d.walk_forward.oos_metrics || {};
    /* 状态行补上「谁、在哪、什么区间」：一次检验有三个结论区块
       （样本外 / 蒙特卡洛 / 分段），不点明对象读者容易记混。 */
    const wins = (d.walk_forward.windows || []).length;
    const segs = d.regime || [];
    const segWins = segs.filter(s => s.excess !== null && s.excess > 0).length;
    /* 把实际区间写进状态行。读者必须能确认「这次检验覆盖到哪一天」，
       否则区间被默认值悄悄截断也不会发现（这正是之前的问题）。 */
    const per = d.period || {};
    /* 窗口不足时 oos_metrics 只有一条 cum_return: null（后端 _clean 已把
       'NA' 转成 null）。原来写 `wf.cum_return === 'NA' ? 'NA' : (x*100)`，
       字符串比较漏掉 null，于是 `null * 100` = 0 显示成「样本外收益 0.00%」——
       把「算不出来」说成了「刚好打平」，是最容易误导的一种显示。
       空窗口时也不该报「0 个窗口的样本外收益」，直接说明原因。 */
    const oosTxt = !wins
      ? '区间太短，切不出完整的训练+测试窗口'
      : '样本外收益 ' + fmtPctCell(wf.cum_return);
    /* 样本外只覆盖到最后一个完整窗口的结束日，尾部剩下的交易日
       没有被检验。这一点必须说出来，否则读者看到「区间 …~2026-12-04」
       会以为整段都验过了。 */
    const span = d.walk_forward.oos_span || {};
    const tailNote = (span.uncovered_days > 0)
      ? `；样本外实际覆盖至 ${span.last}，其后 ${span.uncovered_days} 个交易日`
        + `（不足一轮训练+测试窗口）未纳入`
      : '';
    setStatus('#rbStatus',
      `完成：${stratLabel(d.strategy_id)} 在 ${assetLabel(d.asset)} 上，`
      + `区间 ${per.start || '?'} ~ ${per.end || '?'}，`
      + `${wins} 个滚动窗口（${oosTxt}）`
      + `，${segs.length} 个分段中 ${segWins} 段跑赢`
      + `，蒙特卡洛重采样 ${d.monte_carlo.n_sims} 次${tailNote}`, '');
  } catch (e) {
    if (seq !== rbSeq) return;
    setStatus('#rbStatus', '检验失败：' + e.message, 'err');
  } finally {
    if (seq === rbSeq && btn) btn.disabled = false;
  }
}

function renderWalkForward(d) {
  /* walk_forward 可能整体缺失（后端异常、或旧记录没有这项）。
     原来直接 `wf.oos_navs.length` —— wf 为 undefined 时抛
     "Cannot read properties of undefined"，整个稳健性页一片空白。 */
  const wf = (d && d.walk_forward) || {};
  const oosNavs = Array.isArray(wf.oos_navs) ? wf.oos_navs : [];
  /* 日期序列必须与净值等长，否则 _xOf(i) 取到 undefined，
     折线会画在 NaN 坐标上（整张图消失）而不报错。 */
  const oosDates = Array.isArray(wf.oos_dates) ? wf.oos_dates : [];
  if (!oosNavs.length || oosNavs.length !== oosDates.length) {
    emptyChart('#wfChart', rbState, 'wf',
      '样本不足以切分窗口（每段需要训练期 189 日 + 测试期 63 日，'
      + '当前区间太短，请把起始日期提前）');
    $q('#wfTable').innerHTML = '';
    return;
  }
  const oos = oosNavs.map((v, i) => ({ x: oosDates[i], y: v }));
  const bn = d.benchmark || { dates: [], navs: [] };
  /* 基准必须按**日期**对齐到样本外曲线，不能按「取前 N 个点」。

     原来写 `bn.navs.slice(0, oos.length)`：样本外曲线从第一个测试期
     （2022-10-19）开始，基准却从评价起点（2022-01-04）开始。
     两条线被画在同一批 X 索引上，图看起来是同期对比，
     实际基准多算了前面整个训练期（约 9 个月）的涨跌——
     这张图的核心结论「策略跑赢/跑输买入持有」会因此失真。
     现在后端直给与 oos_dates 逐个对应的 bench_navs_aligned。 */
  let benchPts;
  if (Array.isArray(wf.bench_navs_aligned) && wf.bench_navs_aligned.length) {
    benchPts = wf.bench_navs_aligned.map((v, i) => ({
      x: wf.oos_dates[i], y: v,
    }));
  } else {
    /* 兼容旧接口：仍按日期逐个对齐到 oos_dates。
       注意不能用 filter 缩短数组——折线图的 X 坐标是**按数组下标**算的
       （_xOf(i)），长度一变就和样本外曲线错位，等于换了个错的方式。 */
    const byDate = {};
    bn.navs.forEach((v, i) => { byDate[bn.dates[i]] = v; });
    benchPts = wf.oos_dates.map(dt => ({
      x: dt, y: byDate[dt] === undefined ? null : byDate[dt],
    }));
  }

  // 每段测试期用不同底色区分
  const bands = [];
  let acc = 0;
  (Array.isArray(wf.windows) ? wf.windows : []).forEach((w, k) => {
    const startIdx = acc;
    acc += w.test_days;
    if (k % 2 === 0) {
      bands.push({ x1: startIdx, x2: acc, color: 'rgba(52,164,140,0.09)' });
    }
  });

  if (!rbState.wf) {
    rbState.wf = new G01Charts.Line('#wfChart', {
      height: 318,
      yFormat: v => Number(v).toFixed(2),
      xTitle: '交易日期',
      yTitle: '样本外净值（起点 = 1.00）',
    });
  }
  rbState.wf.setBands(bands);
  rbState.wf.setSeries([
    { name: '样本外净值', color: '#34a48c', width: 2.2, area: true, areaBase: 1,
      fmt: v => Number(v).toFixed(4), data: oos },
    { name: '买入持有', color: '#7d8aa5', width: 1.5, dash: [5, 3],
      fmt: v => Number(v).toFixed(4), data: benchPts },
  ]);
  rbState.wf.setHLines([{ y: 1.0, color: '#3a465e', dash: [4, 3] }]);

  const m = wf.oos_metrics || {};
  /* 样本外结果是「完全没用未来信息」的成绩，与样式内回测比会明显变差，这是正常的。
     给每个数字配一句参照，避免读者拿它和结果比较页的数字直接对比后误判。

     注意 m.cum_return 可能是 null（后端 _clean 把 'NA' 转成 null）：
     原来只判 `=== 'NA'`，null 会走进 Number(null)=0 的分支，
     于是「样本外仍为正」判断错误，图上还显示 0.00%。 */
  const numOr = v => (v === null || v === undefined || v === 'NA' || !isFinite(Number(v)))
    ? null : Number(v);
  const oosRet = numOr(m.cum_return);
  const fullRet = numOr(d.in_sample_return);
  /* 差额说明「选了参数」带来的乐观偏差。只有两者都有值时才给。 */
  const gapNote = (oosRet !== null && fullRet !== null)
    ? (oosRet >= 0
      ? '样本外仍为正，规则有一定可迁移性'
      : `样本外为负；同区间不换参数的一次性回测为 ${fmtPctCell(fullRet)}，`
        + `差额 ${fmtPctCell(fullRet - oosRet, true)} 来自滚动选参`)
    : (oosRet === null ? '' : (oosRet > 0 ? '样本外仍为正' : '样本外为负'));

  let html = '<div class="stat-grid">';
  html += statCell('样本外累计收益', fmtPctCell(m.cum_return), gapNote);
  html += statCell('同区间一次性回测', fmtPctCell(d.in_sample_return),
    '不换参数跑满全区间，作参照');
  html += statCell('样本外最大回撤', fmtPctCell(m.max_drawdown), '不看未来时的最差回撤');
  html += statCell('窗口数', wf.windows.length, '每个窗口各自选参再验证');
  html += statCell('样本外交易', m.trade_count, '所有测试期累计成交笔数');
  html += '</div>';

  /* 样本外覆盖范围说明。放在图表关键数字下方，而不是只写在状态行：
     「只验到 2026-03 而区间到 2026-12」这件事决定了结论能推广到哪，
     读者扫数字时就必须看到。 */
  const span = wf.oos_span || {};
  if (span.first && span.last && span.uncovered_days > 0) {
    html += `<div class="hint" style="margin:-4px 0 10px">
        样本外净值覆盖 <b>${span.first} ~ ${span.last}</b>；
        区间尾部还有 <b>${span.uncovered_days}</b> 个交易日没有进入检验——
        滚动窗口是「训练 ${span.train_days} 日 + 测试 ${span.test_days} 日」推进，
        剩余不足一轮就停下。想让最后一整年都被检验，把起始日期往后挪，
        让窗口整体前移。
      </div>`;
  }

  const stab = wf.param_stability || {};
  const stabKeys = Object.keys(stab);
  if (stabKeys.length) {
    /* 表格对齐：表头用了 class="num" 右对齐，单元格也必须加 num，
       否则表头贴右、数据贴左，视觉上就是错位。
       这张表原来五个 td 都没加 class，是唯一漏掉的地方。
       另外「各窗口取值」原来写成 `15.0(1)、35.0(1)`，数字和括号里的次数
       贴在一起不好读，改成 `15.0 ×1` 这种形式，次数用弱化的颜色。 */
    html += '<h3>参数稳定性</h3>';
    /* 列名「不同取值个数」容易误解成「平均每档选了几次」，
       实际是「这几个窗口里一共选出过几种不同的值」。
       下方补一句说明，并在括号里给出窗口总数。 */
    html += `<div class="hint" style="margin:-2px 0 8px">
        共 ${wf.windows.length} 个滚动窗口；「不同取值个数」指这批窗口里一共选出过几种不同的值，
        越小越稳定。`
      + `「各窗口取值」后面的 ×N 是该值被选中的次数。</div>`;
    html += '<table class="data"><thead><tr><th>参数</th><th>各窗口取值</th>'
      + '<th class="num">最常选出</th><th class="num">占比</th>'
      + '<th class="num">不同取值个数</th></tr></thead><tbody>';
    stabKeys.forEach(k => {
      const s = stab[k];
      /* 按出现次数降序，把最常出现的放前面，读者一眼能看到主次。
         mode_share 理论上是 0~1 的比例，但若后端给了 null（窗口全无有效参数），
         `null * 100` = 0 会显示成「占比 0%」，看起来像「这个值一次都没选中」，
         与 mode 那一列自相矛盾。加个兜底。 */
      const vals = Object.entries(s.values || {})
        .sort((a, b) => b[1] - a[1] || Number(a[0]) - Number(b[0]))
        .map(([v, c]) => `${fmtParamVal(v)} <span class="stab-cnt">×${c}</span>`)
        .join('、') || '—';
      const share = (s.mode_share === null || s.mode_share === undefined
        || !isFinite(Number(s.mode_share))) ? 'NA'
        : (Number(s.mode_share) * 100).toFixed(0) + '%';
      html += `<tr>
        <td>${paramLabel(k)}</td>
        <td class="stab-vals">${vals}</td>
        <td class="num"><b>${fmtParamVal(s.mode)}</b></td>
        <td class="num">${share}</td>
        <td class="num">${s.changes === null || s.changes === undefined ? 'NA' : s.changes}</td></tr>`;
    });
    html += '</tbody></table>';
  } else {
    /* 自定义组合策略没有可扫的参数（default_grid 返回空），
       这时 param_stability 是空对象。原来整块静默消失，
       读者会以为「参数很稳定所以没得报」，实际是「没有参数可选」。
       与参数优化页保持一致，说明原因并给出替代做法。 */
    html += '<h3>参数稳定性</h3>';
    html += `<div class="hint" style="margin:-2px 0 10px">
        该策略没有可滚动优化的参数（内置策略按 ADX/均线等阈值扫参，
        自定义组合策略的阈值是固定规则），所以没有参数稳定性可报。
        滚动窗口仍会照常切分并验证样本外表现，只是每个窗口用的是同一套规则。
      </div>`;
  }

  html += '<h3>各窗口明细</h3>';
  html += '<table class="data"><thead><tr><th class="ctr">#</th><th>训练期</th><th>测试期</th>'
    + '<th>选出的参数</th><th class="num">训练夏普</th>'
    + '<th class="num">测试收益</th></tr></thead><tbody>';
  wf.windows.forEach((w, i) => {
    /* 参数名转中文，值也统一去掉多余小数（25.0 → 25），
       与上方「参数稳定性」表用同一套显示规则。 */
    const ps = Object.entries(w.best_params || {})
      .map(([k, v]) => `${paramLabel(k)}=${fmtParamVal(v)}`).join('，') || '—';
    /* 测试收益：0 要区分「空仓没交易」和「真的刚好打平」。
       回测里前者很常见（入场条件没满足，整段不进場），
       直接显示 0.00% 会被误读成「数据缺失」或「算错了」。
       但仅凭 0 无法断定是哪一种（也可能整段满仓恰好打平），
       所以措辞写成「未交易/持平」，别把猜测写成结论。 */
    const tr = w.test_return;
    const trCell = (tr === null || tr === undefined || tr === 'NA'
      || !isFinite(Number(tr)))
      ? 'NA'
      : (Math.abs(Number(tr)) < 1e-9
        ? '<span class="zero-flat" title="该测试期净值未变动（未入场，或恰好打平）">0.00%（持平）</span>'
        : (Number(tr) * 100).toFixed(2) + '%');
    const ts = Number(w.train_score);
    html += `<tr>
      <td class="ctr">${i + 1}</td>
      <td>${w.train[0]} ~ ${w.train[1]}</td>
      <td>${w.test[0]} ~ ${w.test[1]}</td>
      <td>${ps}</td>
      <td class="num">${isFinite(ts) ? ts.toFixed(3) : 'NA'}</td>
      <td class="num">${trCell}</td>
    </tr>`;
  });
  html += '</tbody></table>';
  $q('#wfTable').innerHTML = html;
}

function renderMonteCarlo(d) {
  const mc = d.monte_carlo;
  /* 两种「没有分布」的情况合并处理：
       · distribution 为空 —— 后端判定样本过短（< 3 个完整区块）
       · 有记录但 cum 全不是有效数字 —— 极端情况下重采样没算出收益
     原来只判第一种，第二种会让 Math.min(...[]) 得到 Infinity，
     后面分箱、坐标计算全部变成 NaN，图上是一片空白且无任何提示。 */
  const vals = (mc.distribution || [])
    .map(x => x.cum).filter(v => isFinite(v));
  if (!vals.length) {
    emptyChart('#mcChart', rbState, 'mc', '样本不足，无法做重采样（需要至少 3 个完整区块）');
    $q('#mcStats').innerHTML = '';
    return;
  }
  /* 真实值可能为 null（样本过短时 fast_backtest 只给 cum_return: 'NA'）。
     Math.min(...vals, null) 会把 null 当 0 参与比较——
     于是分箱区间被硬拉拉到位含 0 的一侧，直方图整体偏移；
     realBin 也会算成一个具体位置，图上标出一根「真实值在这里」的琥珀色柱，
     而那个位置根本没发生过。只在有真实值时才纳入边界与高亮。 */
  const hasReal = mc.real_cum !== null && mc.real_cum !== undefined
    && isFinite(mc.real_cum);
  const lo = hasReal ? Math.min(...vals, mc.real_cum) : Math.min(...vals);
  const hi = hasReal ? Math.max(...vals, mc.real_cum) : Math.max(...vals);
  /* 分箱数按样本量自适应。固定 24 箱时，100 次重采样平均每箱只有 4 个，
     柱子忽高忽低看似噪声；1000 次又显得太粗。
     用 Sturges 规则的简化版：约 √n 箱，限制在 10~30。 */
  const nBins = Math.max(10, Math.min(30, Math.round(Math.sqrt(vals.length))));
  const bins = new Array(nBins).fill(0);
  vals.forEach(v => {
    let k = Math.floor((v - lo) / (hi - lo || 1) * nBins);
    k = Math.max(0, Math.min(nBins - 1, k));
    bins[k]++;
  });
  const binW = (hi - lo) / nBins;
  let realBin = -1;
  if (hasReal) {
    realBin = Math.floor((mc.real_cum - lo) / (hi - lo || 1) * nBins);
    realBin = Math.max(0, Math.min(nBins - 1, realBin));
  }
  const series = bins.map((c, i) => ({
    /* 分箱中心值。这是收益率，刻度必须带 %，否则「131.5」看起来像价格。
       原来只 toFixed(1) 没有单位，X 轴一长串 -21.7 … 131.5 读不出含义。 */
    x: ((lo + (i + 0.5) * binW) * 100).toFixed(1) + '%',
    y: c,
  }));

  if (!rbState.mc) {
    rbState.mc = new G01Charts.Bar('#mcChart', {
      height: 278,
      yFormat: v => String(Math.round(v)),
      yTickHeight: 54,
      xTitle: '累计收益率区间',
      // 「共重采样 N 次」里的 N 要填真实次数，原来直接印了个字母 N
      yTitle: `出现次数（共重采样 ${mc.n_sims} 次）`,
      maxBarWidth: 40,
      barGapRatio: 0.72,
      barRadius: 2,
      xLabelGap: 52,
    });
  } else {
    // 改动蒙特卡洛次数后重新运行时，标题要跟着更新
    rbState.mc.opts.yTitle = `出现次数（共重采样 ${mc.n_sims} 次）`;
  }
  rbState.mc.setSeries([{
    name: '路径数',
    color: '#4aa8c8',
    data: series,
    /* realBin = -1 表示没有真实值可标（见上），此时所有柱子同色，
       不能出现「i === -1」误把第一根染成琥珀色（i 从 0 起不会命中，
       但把条件写全避免以后改循环起点时踩坑）。 */
    colorAt: i => (realBin >= 0 && i === realBin ? '#e0a437' : '#4f8fb0'),
    fmt: v => Math.round(v) + ' 条',
  }]);
  rbState.mc.setHLines([]);

  /* 每个数字都配一句「怎么读」。
     原来只有六个裸数字，读者不知道 51.2% 算好还是坏、
     「真实值分位」在什么区间说明什么问题。 */
  const rank = mc.real_rank === null || mc.real_rank === undefined
    ? null : mc.real_rank;
  const rankNote = rank === null ? ''
    : rank >= 0.9 ? '高于九成重排 → 结果对交易顺序敏感'
      : rank <= 0.1 ? '低于九成重排 → 交易顺序不利'
        : '处于中部 → 不依赖成交先后';
  const prob = mc.prob_positive;
  const probNote = prob === null || prob === undefined ? ''
    : prob >= 0.7 ? '大概率赚钱'
      : prob <= 0.3 ? '大概率亏钱' : '接近对半，不稳固';

  let html = '<div class="stat-grid">';
  html += statCell('真实累计收益', fmtPctCell(mc.real_cum), '策略实际跑出的结果');
  html += statCell('重采样中位数', fmtPctCell(mc.cum_p50), '打乱顺序后的典型水平');
  html += statCell('5% 分位', fmtPctCell(mc.cum_p05), '最差 5% 的情形');
  html += statCell('95% 分位', fmtPctCell(mc.cum_p95), '最好 5% 的情形');
  html += statCell('正收益概率', prob === null || prob === undefined
    ? 'NA' : (prob * 100).toFixed(1) + '%', probNote);
  html += statCell('真实值分位', rank === null
    ? 'NA' : (rank * 100).toFixed(1) + '%', rankNote);
  html += '</div>';

  // 静态「如何解读」已改为 AI 解读（见 bindRobustnessInsights 的 mcStats）
  html += '<div id="mcStatsInsight"></div>';
  $q('#mcStats').innerHTML = html;
}

/* 稳健性页三张图的实时解读 */
function bindRobustnessInsights(d) {
  if (typeof G01Interpret === 'undefined') return;

  // —— Walk-forward
  G01Interpret.attach('wfChart', 'walkforward', () => {
    const wf = d.walk_forward || {};
    const wins = wf.windows || [];
    if (!wins.length) return null;
    /* 只统计有真实收益的窗口。
       原来 `Number(w.test_return || 0) > 0`：null / undefined 会被算成 0，
       分母却是全部窗口，于是「正收益窗口占比」被系统性低估——
       而这些窗口其实是「算不出来」，不是「打平」。 */
    const validWins = wins.filter(w => w.test_return !== null
      && w.test_return !== undefined && w.test_return !== 'NA'
      && isFinite(Number(w.test_return)));
    const good = validWins.filter(w => Number(w.test_return) > 0).length;
    const ps = wf.param_stability || {};
    /* 参数键名要转中文，否则会给模型和读者看到 entry_adx 这种代码里的键。
       参数值也要按人习惯写：25.0 应写成 25，否则读起来像有精度要求。 */
    const pv = v => {
      const n = Number(v);
      return isFinite(n) ? (n === Math.trunc(n) ? String(Math.trunc(n)) : String(n)) : String(v);
    };
    const parts = Object.keys(ps).map(k =>
      `${paramLabel(k)} 最常选 ${pv(ps[k].mode)}（占 ${(ps[k].mode_share * 100).toFixed(0)}%），`
      + `${ps[k].n} 个窗口里换了 ${ps[k].changes} 次`);
    /* 这张图讲的是「同一策略在不同时间窗口里，训练期选参、测试期验证」，
       不是策略与基准的收益对比。必须说清窗口怎么切、优化的是哪几个参数。 */
    const pnames = Object.keys(ps).map(k => paramLabel(k)).join('、') || '参数';
    const w0 = wins[0], wn = wins[wins.length - 1];
    return chartCtx({
      chart: 'walkforward',
      title: 'Walk-forward 样本外检验',
      subject: {
        id: d.strategy_id,
        name: stratLabel(d.strategy_id),
        asset: assetLabel(d.asset),
      },
      scope: [
        `图上画的是 ${stratLabel(d.strategy_id)} 在 ${assetLabel(d.asset)} 上`
        + `把 ${wins.length} 个窗口的测试期拼起来的样本外净值（起点 1），`
        + `覆盖 ${w0.test[0]} 至 ${wn.test[1]}。`,
        `每个窗口先在训练期挑 ${pnames} 的最优值，再到紧接的测试期验证。`,
      ],
      caveat: [
        `这张图只说明 ${stratLabel(d.strategy_id)} 在滚动选参下的样本外稳定性，`
        + `不涉及因子有效性或多标的表现`,
      ],
      wf_windows: wins.length,
      wf_consistency: validWins.length ? good / validWins.length : null,
      wf_param_stable: parts.join('；'),
      wf_oos_return: wf.oos_metrics && wf.oos_metrics.cum_return,
      wf_insample: d.in_sample_return,
      wf_param_names: pnames,
    });
  }, { title: 'Walk-forward 解读' });

  // —— 蒙特卡洛
  G01Interpret.attach('mcChart', 'montecarlo', () => {
    const mc = d.monte_carlo || {};
    if (mc.n_sims === undefined) return null;
    /* 这张图讲的是「把交易顺序随机重排后，真实结果落在什么位置」，
       属于运气检验，不是策略与基准的对比。 */
    return chartCtx({
      chart: 'montecarlo',
      title: '蒙特卡洛收益分布',
      subject: {
        id: d.strategy_id,
        name: stratLabel(d.strategy_id),
        asset: assetLabel(d.asset),
      },
      scope: [
        /* 「做」与数字之间必须留空格：模板里断行拼接后
           「做」+「400」会直接粘成「做400 次」，中文与阿拉伯数字之间
           没有空格读起来很挤。 */
        `本图对 ${stratLabel(d.strategy_id)} 在 ${assetLabel(d.asset)} 上的成交记录做 `
        + `${mc.n_sims} 次随机重排（每次抽取长度 ${mc.block_days || 'NA'} 个交易日的区块），`
        + `考察收益在多大程度上依赖交易发生的先后顺序。`,
        `横轴是重排后得到的累计收益，竖线是真实回测的位置。`,
      ],
      caveat: [
        '这是对同一批交易的顺序做重排，不改变交易次数与持仓天数，'
        + '因此只能检验「顺序依赖」这一种运气，不能替代样本外检验',
      ],
      mc_actual: mc.real_cum,
      mc_pct: { p5: mc.cum_p05, p50: mc.cum_p50, p95: mc.cum_p95 },
      mc_sims: mc.n_sims,
      mc_rank: mc.real_rank,
      mc_block: mc.block_days,
    });
  }, { title: '蒙特卡洛解读' });

  // —— 蒙特卡洛下方的统计表解读（原静态「如何解读」）
  G01Interpret.attach('mcStatsInsight', 'mc_stats', () => {
    const mc = d.monte_carlo || {};
    if (mc.n_sims === undefined) return null;
    return {
      mc_actual: mc.real_cum,
      mc_pct: { p5: mc.cum_p05, p50: mc.cum_p50, p95: mc.cum_p95 },
      mc_sims: mc.n_sims,
      mc_rank: mc.real_rank,
      /* mc_block 必须一起传：缺了它，解读会写出
         「每次取 NA 个交易日的区块」这种带占位符的句子。 */
      mc_block: mc.block_days,
      prob_positive: mc.prob_positive,
    };
  }, { title: '分布解读', mount: 'inside' });

  // —— 分段表现
  const regimeCtx = () => {
    const segs = d.regime || [];
    if (!segs.length) return null;
    /* 「策略 vs 基准」是这张图的内容，但必须点名是哪个策略、哪只基准。 */
    return chartCtx({
      chart: 'regime',
      title: '分半年表现',
      subject: {
        id: d.strategy_id,
        name: stratLabel(d.strategy_id),
        asset: assetLabel(d.asset),
      },
      scope: [
        `本图把 ${assetLabel(d.asset)} 的样本期按自然半年切开，`
        + `逐段比较 ${stratLabel(d.strategy_id)} 与买入持有的同期收益。`,
        `每根柱是这半年内的累计收益，超额 = 策略收益 − 买入持有收益。`,
      ],
      caveat: [
        '这是逐段回顾，不含参数优化，'
        + '某一段跑输不代表策略失效，要看是否长期稳定',
      ],
      segments: segs.map(s => ({
        range: s.segment,
        strategy: s.strategy_return,
        benchmark: s.benchmark_return,
        excess: s.excess,
      })),
    });
  };

  G01Interpret.attach('regimeChart', 'regime', regimeCtx,
    { title: '分段表现解读' });

  // —— 分段明细表解读（原静态「分段结论」）
  /* 分段表也挂一份解读。它与上方柱状图用的是同一批数据，
     但若 ctx 完全相同，两段文字会一字不差地重复出现——
     所以这里加 view='table'，让解读侧重「逐段该怎么取舍」，
     而不是复述柱状图已经讲过的最高/最低段。 */
  G01Interpret.attach('regimeTableInsight', 'regime', () => {
    const base = regimeCtx();
    if (!base) return null;
    return Object.assign({}, base, { view: 'table' });
  }, { title: '分段结论', mount: 'inside' });
}

function renderRegime(d) {
  const segs = d.regime || [];
  if (!segs.length) {
    emptyChart('#regimeChart', rbState, 'rg', '无分段数据（每段至少需要 20 个交易日）');
    $q('#regimeTable').innerHTML = '';
    return;
  }

  /* 分段标签：「2022-01-04 ~ 2022-06-30」→「22H1」。
     原来取 segment.slice(0,7) 得到「2022-01」，读者看不出这是上半年还是下半年，
     而且一整排「2022-01 / 2022-07 / 2023-01…」扫一眼很难定位。
     H1 = 上半年（1-6 月），H2 = 下半年（7-12 月）。 */
  const segLabel = s => {
    const m = /^(\d{4})-(\d{2})/.exec(s);
    if (!m) return s;
    const yy = m[1].slice(2);
    const half = Number(m[2]) <= 6 ? 'H1' : 'H2';
    return yy + half;
  };
  /* 超额为 null（策略或基准在某段没有有效收益）时不能画成 0，
     否则「算不出来」看起来像「刚好打平基准」。保留 null，让图表跳过。 */
  const series = segs.map(s => ({
    x: segLabel(s.segment),
    y: (s.excess === null || s.excess === undefined) ? null : s.excess,
  }));

  if (!rbState.rg) {
    rbState.rg = new G01Charts.Bar('#regimeChart', {
      height: 278,
      yFormat: v => (v * 100).toFixed(0) + '%',
      yTickHeight: 48,
      xTitle: '分段区间（H1 = 上半年、H2 = 下半年）',
      yTitle: '相对基准的超额收益',
      maxBarWidth: 62,
      barGapRatio: 0.56,
      valueLabels: true,
      valueLabelFn: v => (v * 100).toFixed(1) + '%',
      xLabelGap: 92,
    });
  }
  rbState.rg.setSeries([{
    name: '超额收益',
    color: '#f0525c',
    data: series,
    colorFn: v => (v >= 0 ? '#f0525c' : '#2fbf8f'),
    fmt: v => (v * 100).toFixed(2) + '%',
  }]);
  rbState.rg.setHLines([{ y: 0, color: '#3a465e' }]);

  let html = '<table class="data"><thead><tr><th>区间</th>'
    + '<th class="num">交易日</th><th class="num">策略收益</th>'
    + '<th class="num">基准收益</th><th class="num">超额</th>'
    + '<th class="num">策略回撤</th><th class="num">交易</th>'
    + '</tr></thead><tbody>';
  segs.forEach(s => {
    const ex = s.excess;
    const cls = ex === null ? '' : (ex >= 0 ? 'up' : 'down');
    /* 回撤用风险色（负数标红）。
       fmtPctCell 会把负回撤标成绿色——在中国配色里绿=跌，
       而回撤本身就是跌幅，用绿等于把「亏得多」说成正常。 */
    const mdd = (s.strategy_mdd === null || s.strategy_mdd === 'NA')
      ? '<span>NA</span>'
      : `<span class="${Number(s.strategy_mdd) < 0 ? 'up' : ''}">${
          fmtPctCell(s.strategy_mdd)}</span>`;
    html += `<tr>
      <td>${s.segment}</td>
      <td class="num">${s.days}</td>
      <td class="num">${fmtPctCell(s.strategy_return)}</td>
      <td class="num">${fmtPctCell(s.benchmark_return)}</td>
      <td class="num"><span class="${cls}">${fmtPctCell(ex, true)}</span></td>
      <td class="num">${mdd}</td>
      <td class="num">${s.trades}</td>
    </tr>`;
  });
  html += '</tbody></table>';

  /* 汇总行：8 个分段里赢了几段、最好与最差分别是哪段。
     原来只有一张明细表，读者要自己数胜负——而「胜负几段」
     正是分段检验最直接的结论。 */
  const ok = segs.filter(s => s.excess !== null && s.excess !== undefined);
  if (ok.length) {
    const wins = ok.filter(s => s.excess > 0).length;
    const best = ok.reduce((a, b) => (a.excess > b.excess ? a : b));
    const worst = ok.reduce((a, b) => (a.excess < b.excess ? a : b));
    html += `<div class="trade-sum">
        ${ok.length} 个分段中 <b>${wins}</b> 段跑赢、<b>${ok.length - wins}</b> 段跑输 ·
        最好 <b>${segLabel(best.segment)}</b>（${fmtPctCell(best.excess, true)}）·
        最差 <b>${segLabel(worst.segment)}</b>（${fmtPctCell(worst.excess, true)}）
      </div>`;
  }

  // 原「分段结论」只有胜负计数 + 一句通用提示，改为 AI 具体分析
  // （哪个半年段最好/最差、对应什么行情）
  html += '<div id="regimeTableInsight"></div>';
  $q('#regimeTable').innerHTML = html;
}

/* ===================================================================
 * 三、因子分析
 * =================================================================== */
const faState = { data: null, ic: null, lay: null, corr: null };
/* 因子分析请求序号：只认最后一次（换标的 / 改窗口后连点「分析」） */
let faSeq = 0;

async function initFactors() {
  fillAssetSelect('#faAsset');
  $q('#faRun').onclick = runFactorAnalysis;
  $q('#faAsset').onchange = () => runFactorAnalysis();
  /* 窗口与未来收益期改完必须重算：它们决定 IC 与分层收益的数值，
     不重算的话下拉/输入框变了而图表还是旧参数的结果，
     标题（「后续 5 日平均收益」）却会按新参数写，属于自相矛盾。 */
  $q('#faWindow').onchange = () => runFactorAnalysis();
  $q('#faForward').onchange = () => runFactorAnalysis();
  $q('#layFactor').onchange = renderLayered;
  runFactorAnalysis();
}

async function runFactorAnalysis() {
  const asset = $q('#faAsset').value;
  // 注意：不能把这个变量命名为 window，会遮蔽全局 window 对象
  /* 前端也夹一次范围：地址栏或手输可以给出 0 / 负数，
     后端会夹到 20~250 与 1~60，但状态行回显的是后端值，
     这里只需保证不把空串原样拼进 query。 */
  const winRaw = parseInt($q('#faWindow').value, 10);
  const fwdRaw = parseInt($q('#faForward').value, 10);
  const winLen = isFinite(winRaw) ? Math.max(20, Math.min(250, winRaw)) : 120;
  const forward = isFinite(fwdRaw) ? Math.max(1, Math.min(60, fwdRaw)) : 5;
  /* 区间显式传。原来不传 start/end，后端退回写死的 2022-01-01~2025-12-31，
     2026 年的行情会静默缺席，而页面上没有任何提示。 */
  const start = $q('#faStart').value;
  const end = $q('#faEnd').value || 'latest';

  const seq = ++faSeq;
  const btn = $q('#faRun');
  if (btn) btn.disabled = true;

  noteIfNotPool('#faStatus', asset);
  /* 因子个数不能写死「13 个」：因子表增删后这里就成了假话，
     先给个不带数字的提示，拿到结果后再补上真实数量。 */
  setStatus('#faStatus', '正在计算各因子的 IC 与分层收益…', 'loading');
  try {
    const q = `asset=${encodeURIComponent(asset)}&window=${winLen}&forward=${forward}`
      + `&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
    const d = await apiCall('/api/factor_analysis?' + q);
    if (seq !== faSeq) return;        // 已发起新的分析，这份结果作废
    if (d.error) throw new Error(d.error);
    faState.data = d;

    renderICChart(d);
    renderFactorTable(d);
    renderCorrelation(d);

    /* 分层因子下拉：换标的会换掉整批因子（例如自定义因子只对某标的有效），
       原来固定选 d.factors[0]，用户此前选的因子就丢了；
       这里尽量保留同名因子，找不到再退回第一个。 */
    const prevLay = $q('#layFactor').value;
    const keep = (d.factors || []).some(f => f.factor_id === prevLay)
      ? prevLay : (d.factors[0] || {}).factor_id;
    fillSelect('#layFactor', d.factors, 'factor_id',
      f => `${f.name}（${f.factor_id}）`, keep);
    renderLayered();
    bindFactorInsights(d);

    /* 状态行报「实际算出 IC 的区间」，而不是请求区间。
       算 IC 需要 window 天历史 + forward 天未来，再叠上因子预热期，
       首个 IC 会比起始日晚上一年多（2022-01-01 起算、首个 IC 在 2023-08）。
       只报请求区间会让读者以为 2022 全年都参与了检验。 */
    const span = d.ic_span || {};
    const coverTxt = (span.first && span.last)
      ? `，IC 实际覆盖 ${span.first} ~ ${span.last}`
      : '，未能算出任何 IC';
    setStatus('#faStatus',
      `完成：${d.factors.length} 个因子，请求区间 ${(d.period || {}).start || '?'}`
      + ` ~ ${(d.period || {}).end || '?'}${coverTxt}，`
      + `IC 窗口 ${d.window} 日、未来收益 ${d.forward} 日`, '');
  } catch (e) {
    if (seq !== faSeq) return;
    setStatus('#faStatus', '分析失败：' + e.message, 'err');
  } finally {
    if (seq === faSeq && btn) btn.disabled = false;
  }
}

/* 因子分析页三张图的实时解读 */
function bindFactorInsights(d) {
  if (typeof G01Interpret === 'undefined') return;

  // —— IC
  G01Interpret.attach('icChart', 'ic', () => {
    const fs = d.factors || [];
    if (!fs.length) return null;
    /* IC 图只讲「单个因子对未来收益的预测力」，
       跟策略赚多少、回撤多大没有关系。必须把这条边界写清，
       否则模型会顺手把策略业绩扯进来。 */
    return chartCtx({
      chart: 'ic',
      title: '因子 IC 柱状图',
      /* 因子分析页不针对任何策略：IC 检验是「因子值 vs 未来收益」的
         纯统计过程，与策略的买卖规则无关。这里 subject 只给标的，
         不给策略——早期后端默认塞了 strategy_id，导致解读里莫名出现
         某个策略名，读者会误以为这张图在评价那个策略。 */
      subject: { asset: assetLabel(d.asset) },
      scope: [
        `本图在 ${assetLabel(d.asset)} 上逐个检验 ${fs.length} 个因子的 IC（信息系数）：`
        + `用过去 ${d.window} 日的因子值与未来 ${d.forward} 日的收益做秩相关。`,
        `IC 为正表示因子值越高、后续收益越高；|t|≥2 视为统计上显著。`,
        `这一步只做统计检验，不涉及任何策略的买卖规则。`,
      ],
      caveat: [
        'IC 只衡量单调相关性，不反映阈值型规则的效果；'
        + 'IC 高也不等于按该因子做出来的策略一定赚钱',
      ],
      // 注意：后端字段是 t_stat（不是 t_value）
      factors: packFactors(fs),
      window: d.window,
      forward: d.forward,
      asset: d.asset,
    });
  }, { title: 'IC 解读' });

  // —— 因子表下方解读（原静态「如何解读」，含错误的 ROC 硬编码）
  G01Interpret.attach('faTableInsight', 'ic', () => {
    const fs = d.factors || [];
    if (!fs.length) return null;
    return chartCtx({
      chart: 'ic',
      // view='table' 让后端走「筛选与取舍」那套事实，
      // 避免与上方 IC 柱状图的解读写成两段几乎一样的话
      view: 'table',
      title: '因子有效性表',
      subject: { asset: assetLabel(d.asset) },
      scope: [
        `本表逐行列 ${assetLabel(d.asset)} 上 ${fs.length} 个因子的 IC、ICIR、`
        + `正 IC 占比、t 值与分层单调性，IC 用过去 ${d.window} 日因子值`
        + `对未来 ${d.forward} 日收益计算。`,
      ],
      caveat: ['本表只评价因子，不评价策略收益'],
      factors: packFactors(fs),
      window: d.window,
      forward: d.forward,
      asset: d.asset,
    });
  }, { title: '因子有效性解读', mount: 'inside' });

  // —— 分层（数据在 factors[i].layered）
  G01Interpret.attach('layChart', 'layer', () => {
    const src = faState.data || d;
    const fid = $q('#layFactor') ? $q('#layFactor').value : '';
    const f = (src.factors || []).find(x => x.factor_id === fid);
    if (!f || !f.layered) return null;
    /* 分层图只讲「某一个因子」把样本分成 5 组后的收益差异，
       一次只涉及一个因子，必须点名是哪个，读者才看得懂。 */
    return chartCtx({
      chart: 'layer',
      title: '因子分层收益（' + (f.name || f.factor_id) + '）',
      subject: { asset: assetLabel(d.asset) },
      scope: [
        `本图只看单个因子 ${f.name}（${f.factor_id || fid}）：`
        + `把 ${assetLabel(d.asset)} 的每个交易日按该因子值从小到大排成 5 组，`
        + `各组取等权，统计其 ${d.forward || 5} 日后的平均收益。`,
        `第 1 组是因子值最低的 20%，第 5 组是因子值最高的 20%；`
        + `若 5 组收益单调上升或下降，说明该因子有稳定的方向性。`,
      ],
      caveat: [
        '分层收益是单因子效果，未考虑与其他因子的相互作用，'
        + '也不等于按此因子单独做策略就能获得该收益',
      ],
      layers: f.layered.map(g => ({ ret: g.mean_return })),
      factor_name: f.name,
      factor_id: f.factor_id || fid,
      forward: d.forward,
    });
  }, { title: '分层收益解读' });

  // —— 相关性（直接使用后端算好的 redundant_pairs）
  G01Interpret.attach('corrChart', 'corr', () => {
    const corr = d.correlation;
    if (!corr || !corr.matrix) return { high_pairs: [] };
    const ids = corr.factor_ids || [];

    /* 注意：corr.matrix 是**字典**结构 {因子A: {因子B: r}}，不是二维数组。
       早期这里按数组遍历（matrix.length / matrix[i][j]），对 dict 取 length
       得到 undefined，循环一次都不执行，于是 pairs 永远为空——
       解读就会说「没有任何一对因子超过 0.8」，而实际有 14 对，属于严重误报。
       现在直接用后端已经算好的 redundant_pairs，并把 id 换成中文名。 */
    const nameOfFactor = fid => {
      const f = (d.factors || []).find(x => x.factor_id === fid);
      return f ? f.name : fid;
    };
    const pairs = (corr.redundant_pairs || []).map(p => ({
      a: nameOfFactor(p.a), b: nameOfFactor(p.b), r: p.r,
      a_id: p.a, b_id: p.b,
    }));
    /* 相关性矩阵只讲「因子之间是否重复造轮子」，
       与收益、策略表现完全无关，边界必须说清。 */
    return chartCtx({
      chart: 'corr',
      title: '因子相关性矩阵',
      subject: { asset: assetLabel(d.asset) },
      scope: [
        `本图计算 ${ids.length} 个因子在 ${assetLabel(d.asset)} 上的两两相关系数，`
        + `用同一段行情里各因子的每日取值做皮尔逊相关。`,
        `|r|>0.8 视为信息高度重叠，这类因子同时进入模型属于重复计算。`,
      ],
      caveat: [
        '相关性高不代表因子无效，只是说明它与另一个因子讲的是同一件事；'
        + '本图不涉及收益与策略表现',
      ],
      high_pairs: pairs,
      n_factors: ids.length,
    });
  }, { title: '相关性解读' });
}

function renderICChart(d) {
  /* 按 IC 均值排序展示柱状。
     注意 null 不能画成 0：样本不足时后端给的 ic_mean 是 null，
     用 0 顶替会让图上出现一根「IC 恰好为 0」的柱子——
     读者会把它当成「这个因子完全无效」，而事实是「这段区间算不出来」。 */
  const sorted = d.factors.slice().sort(
    (a, b) => (b.ic_mean === null ? -Infinity : b.ic_mean)
      - (a.ic_mean === null ? -Infinity : a.ic_mean));
  const series = sorted.map(f => ({
    x: f.factor_id.replace('G01_', ''),
    y: (f.ic_mean === null || f.ic_mean === undefined) ? null : f.ic_mean,
  }));
  const okN = sorted.filter(f => f.ic_mean !== null && f.ic_mean !== undefined).length;
  if (!okN) {
    emptyChart('#icChart', faState, 'ic', '当前区间样本不足，所有因子都算不出 IC');
    return;
  }

  if (!faState.ic) {
    faState.ic = new G01Charts.Bar('#icChart', {
      height: 288,
      yFormat: v => Number(v).toFixed(2),
      yTickHeight: 50,
      xTitle: '因子',
      yTitle: 'IC 均值（正=因子值高则易涨）',
      maxBarWidth: 44,
      barGapRatio: 0.56,
      xLabelGap: 56,
    });
  }
  faState.ic.setSeries([{
    name: 'IC 均值',
    color: '#f0525c',
    data: series,
    colorFn: v => (v >= 0 ? '#f0525c' : '#2fbf8f'),
    fmt: v => Number(v).toFixed(4),
  }]);
  faState.ic.setHLines([{ y: 0, color: '#3a465e' }]);
}

function renderFactorTable(d) {
  let html = '<table class="data"><thead><tr>'
    + '<th>因子</th><th class="num">IC 均值</th><th class="num">IC 标准差</th>'
    + '<th class="num">ICIR</th><th class="num">t 值</th>'
    + '<th class="num">正 IC 占比</th><th class="num">分层单调</th>'
    + '<th class="num">首尾组差</th>'
    + '</tr></thead><tbody>';

  d.factors.forEach(f => {
    const ic = f.ic_mean;
    const icCls = ic === null ? '' : (ic >= 0 ? 'up' : 'down');
    const t = f.t_stat;
    const sig = t !== null && Math.abs(t) >= 2 ? '★' : '';
    html += `<tr>
      <td><b>${f.name}</b><br/><span style="font-size:11px;color:#7d8aa5">${f.factor_id}</span></td>
      <td class="num"><span class="${icCls}">${fmtNum4(ic)}</span></td>
      <td class="num">${fmtNum4(f.ic_std)}</td>
      <td class="num">${fmtNum4(f.icir)}</td>
      <td class="num">${fmtNum2(t)} ${sig}</td>
      <td class="num">${f.positive_ratio === null ? 'NA' : (f.positive_ratio * 100).toFixed(1) + '%'}</td>
      <td class="num">${f.monotonic === null ? 'NA' : (f.monotonic ? '✓ 是' : '否')}</td>
      <td class="num">${fmtPctCell(f.spread)}</td>
    </tr>`;
  });
  html += '</tbody></table>';

  // 原静态「如何解读」有两个问题：写了死数「13 个」、
  // 且硬编码举例「例如 ROC 的 IC 为负」——换个标的或窗口就可能是错的。
  // 现改为由 AI 基于当次真实数据生成。
  html += '<div id="faTableInsight"></div>';
  $q('#faTable').innerHTML = html;
}

function renderLayered() {
  const d = faState.data;
  if (!d) return;
  const fid = $q('#layFactor').value;
  const f = (d.factors || []).find(x => x.factor_id === fid);
  /* 找不到因子不能静默 return：换标的 / 删掉自定义因子后，
     x 轴还是上一次那个因子的柱子，而标题写着新选中的名字。
     直接清空并说明原因。 */
  if (!f || !Array.isArray(f.layered) || !f.layered.length) {
    emptyChart('#layChart', faState, 'lay', '该因子在当前区间没有可用的分层结果');
    const sc0 = $q('#layScope');
    if (sc0) sc0.textContent = '按因子值分组，看各组后续收益是否单调';
    return;
  }

  /* 样本不足的组不能用 0 顶替。
     `mean_return === null ? 0` 会把「这组没有样本」画成一根高度为 0 的柱，
     读者看到的是「该组收益恰好为 0%」，与事实完全不同。
     保留 null，图表会跳过不画，并在下方说明有几组缺样本。 */
  const series = f.layered.map(g => ({
    x: 'G' + g.group,
    y: (g.mean_return === null || g.mean_return === undefined) ? null : g.mean_return,
  }));
  const missing = f.layered.filter(
    g => g.mean_return === null || g.mean_return === undefined).length;

  /* 两个数字都要按当次分析取值，不能写死：
       · forward 是可调参数（1~20 日），标题里的「5 日」要跟着变
       · 分组数来自 layers，不一定是 5 组 */
  const fwd = d.forward;
  const nG = (f.layered || []).length || 5;
  const gRange = nG > 1 ? `G1 最低 → G${nG} 最高` : '单组';

  if (!faState.lay) {
    faState.lay = new G01Charts.Bar('#layChart', {
      height: 258,
      yFormat: v => (v * 100).toFixed(2) + '%',
      yTickHeight: 52,
      xTitle: `因子值分组（${gRange}）`,
      yTitle: `后续 ${fwd} 日平均收益`,
      maxBarWidth: 74,
      barGapRatio: 0.5,
      valueLabels: true,
      valueLabelFn: v => (v * 100).toFixed(2) + '%',
      xLabelGap: 60,
    });
  } else {
    // 换了未来收益期或分组数后，坐标轴标题要同步更新
    faState.lay.opts.xTitle = `因子值分组（${gRange}）`;
    faState.lay.opts.yTitle = `后续 ${fwd} 日平均收益`;
  }
  const sc = $q('#layScope');
  if (sc) {
    sc.textContent = `按因子值分 ${nG} 组，看各组后续 ${fwd} 日平均收益是否单调`
      + (missing ? `（其中 ${missing} 组样本不足，未画出）` : '');
  }
  faState.lay.setSeries([{
    name: `${f.name} 各组平均 ${fwd} 日收益`,
    color: '#f0525c',
    data: series,
    colorFn: v => (v >= 0 ? '#f0525c' : '#2fbf8f'),
    fmt: v => (v * 100).toFixed(3) + '%',
  }]);
  faState.lay.setHLines([{ y: 0, color: '#3a465e' }]);
}

function renderCorrelation(d) {
  const corr = d.correlation;
  /* 样本太短或批量因子全无效时，后端可能给出空矩阵。
     原来直接 corr.factor_ids / corr.matrix[a][b]，会抛
     "Cannot read properties of undefined" —— 整页因子分析
     因为最后一张图而中断，前面的 IC 图也一起没了。
     先拦住，给出可读的空态。 */
  const ids = (corr && corr.factor_ids) || [];
  if (!ids.length || !corr.matrix) {
    emptyChart('#corrChart', faState, 'corr', '当前区间样本不足，无法计算因子相关性');
    const note = $q('#corrNote');
    if (note) note.innerHTML = '';
    return;
  }
  const matrix = ids.map(a => ids.map(b => {
    const row = corr.matrix[a] || {};
    const v = row[b];
    return (v === undefined) ? null : v;
  }));
  /* 全部为 null 说明有效样本量不足（后端 MIN_N = 60）。
     这时画一张全是「—」的热力图没有意义，直接说明需要多长区间。 */
  const anyValid = matrix.some(r => r.some(v => v !== null && isFinite(v)));
  if (!anyValid) {
    const nv = (corr.n_valid !== undefined && corr.n_valid !== null)
      ? corr.n_valid : corr.n_obs;
    emptyChart('#corrChart', faState, 'corr',
      `有效样本只有 ${nv === undefined || nv === null ? '不足' : nv} 个重叠交易日，`
      + `至少需要 ${corr.min_obs || 60} 个才能算相关性，请把起始日期提前`);
    const note = $q('#corrNote');
    if (note) {
      note.innerHTML = '<div class="hint">样本太短时两两相关系数会系统地接近 1，'
        + '据此判断「因子冗余」并不可靠，因此这里不给结论。</div>';
    }
    return;
  }

  if (!faState.corr) {
    faState.corr = new G01Charts.Heatmap('#corrChart', {
      height: 560,
      // 左侧留白放纵轴的中文因子名（最长 6 个字），底部留白放斜排的横轴名
      padding: { l: 118, r: 86, t: 16, b: 142 },
      xTitle: '因子（横轴）',
      yTitle: '因子（纵轴）',
      valueName: '相关系数',
      diverging: true,        // -1 绿 → 0 白 → +1 红
      rotateX: true,          // 因子名横排放不下，统一斜排
    });
  }
  /* 相关性矩阵的坐标标签用中文因子名。
     原来只把 id 去掉 "G01_" 前缀（ma_ratio / macd_hist），
     对读者仍是英文代码，且不同因子可能去掉前缀后重名。
     接口的 factors[] 里带了中文 name，单独取一份 id→name 映射。 */
  const nameOf = {};
  (d.factors || []).forEach(f => { nameOf[f.factor_id] = f.name; });
  const short = ids.map(i => nameOf[i] || i.replace('G01_', ''));
  faState.corr.setData(matrix, short, short,
    v => {
      if (v === null || !isFinite(v)) return '—';
      // 避免出现「-0.00」这类负零显示
      const r = Math.abs(v) < 0.005 ? 0 : v;
      return r.toFixed(2);
    });

  /* 冗余提示：用中文因子名，并据实统计「纠缠最严重的因子」。
     原来这里写死了一句「三重共振的独立信息量小于 3 个因子」，
     和数据无关，换数据集也不变，属于假结论，已去掉。 */
  const pairs = corr.redundant_pairs || [];
  if (!pairs.length) {
    $q('#corrNote').innerHTML =
      `<div class="hint">${ids.length} 个因子两两配对共 ${ids.length * (ids.length - 1) / 2}
       组，未发现 |r| &gt; 0.8 的冗余因子对。</div>`;
    return;
  }

  const nm = fid => {
    const f = (d.factors || []).find(x => x.factor_id === fid);
    return f ? f.name : String(fid).replace('G01_', '');
  };
  // 统计每个因子卷入多少对冗余，找出纠缠最严重的
  const deg = {};
  pairs.forEach(p => {
    deg[p.a] = (deg[p.a] || 0) + 1;
    deg[p.b] = (deg[p.b] || 0) + 1;
  });
  const worst = Object.keys(deg).sort((x, y) => deg[y] - deg[x])[0];
  const worstN = deg[worst];
  const clique = Object.keys(deg).filter(k => deg[k] >= 3);
  const shown = pairs.slice(0, 8);
  const rest = pairs.length - shown.length;

  $q('#corrNote').innerHTML = `<div class="decision-box" style="border-color:#e0a437;background:#2a2210">
    <div class="dtitle">冗余提示</div>
    ${ids.length} 个因子两两配对共 <b>${ids.length * (ids.length - 1) / 2}</b> 组，
    其中 <b>${pairs.length}</b> 组 |r| &gt; 0.8，属于信息高度重叠，同时纳入不增加信息量：
    <br/>
    ${shown.map(p => {
      const r = p.r, a = Math.abs(r);
      // 负相关同样是信息冗余（一个近似是另一个取负号），但不能说成「同一件事」
      const tag = a > 0.95 ? '（几乎是同一指标）'
        : r > 0 ? '（同向重叠）' : '（反向重叠）';
      return `· ${nm(p.a)} 与 ${nm(p.b)}：r = ${r.toFixed(3)}${tag}`;
    }).join('<br/>')}
    ${rest > 0 ? `<br/>……另有 ${rest} 对未列出。` : ''}
    <br/><br/>
    <b>${nm(worst)}</b> 卷入 ${worstN} 对冗余，是纠缠最严重的因子；
    ${clique.length
      ? `${clique.map(nm).join('、')} 这 ${clique.length} 个都卷入至少 3 对冗余，`
        + `彼此通过共同因子串联，合起来提供的独立方向明显少于 ${clique.length} 个。`
      : '可按上表成对取舍。'}
  </div>`;
}

/* ===================================================================
 * 四、多标的
 * =================================================================== */
const maState = { data: null, chart: null, bar: null };
/* 多标的请求序号：只认最后一次。
   一次要跑 N 只标的的完整回测，用户换策略/改区间后很可能再点一次，
   不加守卫时先发的后到，会把新策略的结果覆盖成旧的——
   表格上方写着新策略名，数字来自旧策略。 */
let maSeq = 0;

async function initMulti() {
  // 默认选中当前主策略，与运行页保持一致
  const cat = (window.state && window.state.strategies) || [];
  fillSelect('#maStrategy', cat, 'strategy_id',
    s => `${s.name}（${s.strategy_id}）`, defaultStrategyId());
  $q('#maRun').onclick = runMulti;
  // 切换策略后自动重跑，避免用户以为数据没变
  $q('#maStrategy').onchange = () => runMulti();

  // 先取各标的最优参数（用于「参数不可跨资产迁移」的实测对比）
  // 这份快照有自己的区间，必须一起存下来：它与上方实时结果的区间不同时，
  // 同一只标的的交易笔数会不一样，不标明会让人以为哪边算错了。
  //
  // 与下方的 runMulti 并发发起：param_by_asset 是读一份 JSON（实测 3ms），
  // 多标的回测要 150ms 以上。串行 await 会让首屏白等一个几乎瞬时完成的请求。
  const pbPromise = apiCall('/api/param_by_asset').catch(() => null);
  renderUniDataNote();
  /* 记录 runMulti 完成时用的快照版本，用于判断要不要补一次重绘 */
  const runPromise = runMulti();

  const pb = await pbPromise;
  if (pb) {
    /* 空数组也要当成「没有」。
       后端在文件缺失时返回 {rows: [], missing: true}，
       而 [] 在 JS 里是 truthy——原来直接赋值，于是 paramCmpRows()
       走「有数据」分支，渲染出一张只有表头、没有数据行的空表，
       页面看起来像加载失败。 */
    const rows = Array.isArray(pb.rows) ? pb.rows : [];
    _paramByAsset = rows.length ? rows : null;
    _paramByAssetPeriod = (pb.start && rows.length)
      ? { start: pb.start, end: pb.end } : null;
    _paramByAssetMissing = !rows.length;
  } else {
    _paramByAsset = null;
    _paramByAssetPeriod = null;
    _paramByAssetMissing = true;
  }
  await runPromise;
  /* 参数快照并行取：runMulti 渲染表格时快照可能还没到（表格里那一块
     会显示「尚未生成」）。这里检查表格是否已用当前快照画过，
     没画过就补一次重绘。
     maState._snapAt 记录「上次渲染表格时用的快照签名」，
     用区间字符串当签名即可——快照重算后区间会变。 */
  if (!maState.data) return;
  const snapSig = _paramByAssetPeriod
    ? _paramByAssetPeriod.start + '~' + _paramByAssetPeriod.end
    : 'none';
  if (maState._snapAt !== snapSig) {
    renderMultiTable(maState.data);
    maState._snapAt = snapSig;
  }
}

/* 六只标的数据完整性：说明它们同源、同步、非实时流 */
function renderUniDataNote() {
  const box = $q('#uniDataNote');
  const st = assetStats();
  const assets = st.assets;
  const uni = window.state.universe || {};

  /* 页面上所有「6 只 / 5 只 / 1 只 / 标的名单」的占位统一在这里填，
     避免标的池增删后文案与数据不一致（这页原本把这些数字写死在 HTML 里）。 */
  const setText = (sel, v) => {
    const n = document.querySelectorAll(sel);
    for (let i = 0; i < n.length; i++) n[i].textContent = v;
  };
  if (assets.length) {
    setText('#uniTitleN, .uni-n', st.nAll);
    setText('#uniPoolN, #uniPoolTagN', st.nPool);
    setText('#uniCheckN, #uniCheckTagN, .uni-check-n', st.nChecks);
  }
  const pool = st.pool[0];
  const poolEl = $q('#uniPoolName');
  if (poolEl && pool) {
    poolEl.textContent = `${pool.asset_id} ${pool.name}`;
  }
  const chkEl = $q('#uniCheckNames');
  if (chkEl && st.checks.length) {
    chkEl.textContent = st.checks.map(a => a.name).join(' / ');
  }

  if (!box) return;

  /* 标的清单为空时（universe.json 缺失或未生成）不能往下渲染：
     会印出「0 只标的」「数据截止 NA」「0/0 只文件校验通过」
     以及「⚠ 0 只标的末日不一致」这类自相矛盾的话，
     读起来像系统坏了而不是缺数据。 */
  if (!assets.length) {
    box.innerHTML = `<div class="uni-row">
      <span class="uni-k">数据状态</span>
      <span class="uni-v">
        <span class="uni-warn">未取到标的清单</span>
        —— 请先运行 <code>python build/fetch_universe.py</code> 生成
        <code>data/universe.json</code>，本页随后即可使用。
      </span>
    </div>`;
    return;
  }

  const locked = assets.filter(a => a.file_ok !== false).length;
  const lastSet = new Set(assets.map(a => a.actual_last || a.last_date).filter(Boolean));
  const last = uni.actual_last || [...lastSet][0] || 'NA';
  const rows = assets[0] ? (assets[0].actual_rows || assets[0].rows) : 'NA';
  const aligned = uni.aligned !== false && lastSet.size === 1;

  const lag = (() => {
    const d = new Date(last + 'T00:00:00');
    if (isNaN(d)) return null;
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    return Math.round((today - d) / 86400000);
  })();

  /* 与总览页一致：周末不说「距今 N 天」。
     周六看到「距今 1 天」会让人以为漏取了周五数据，
     实际周五收盘后就是最新状态。用后端的 expect_reason 说清原因。 */
  const md = ((window.state && window.state.meta) || {}).data || {};
  const lagTxt = (md.last_date && md.last_date === last && md.expect_reason)
    ? `（${md.expect_reason}）`
    : (lag === null ? '' : (lag <= 0 ? '（含最新交易日）' : `（距今 ${lag} 天）`));

  box.innerHTML = `
    <div class="uni-row">
      <span class="uni-k">数据来源</span>
      <span class="uni-v">新浪财经日K接口（前复权），与主标的同一来源</span>
    </div>
    <div class="uni-row">
      <span class="uni-k">抓取方式</span>
      <span class="uni-v">${st.nAll} 只<b>一次批量抓取</b>，日期完全对齐；不是每只单独实时拉取</span>
    </div>
    <div class="uni-row">
      <span class="uni-k">数据截止</span>
      <span class="uni-v">
        <b>${last}</b>
        ${lagTxt}
        · 各 ${rows} 个交易日 · ${locked}/${assets.length} 只文件校验通过
        ${aligned ? '' : `<span class="uni-warn">⚠ ${st.nAll} 只标的末日不一致</span>`}
      </span>
    </div>
    <div class="uni-row">
      <span class="uni-k">更新方式</span>
      <span class="uni-v">
        手动触发（本页「更新数据并重算」或 <code>python build/fetch_universe.py</code>）；
        回测运行时<b>不联网</b>，只读本地文件
      </span>
    </div>`;
}

async function runMulti() {
  const sid = $q('#maStrategy').value;
  const start = $q('#maStart').value;
  // 结束日期为空或选「最新」时，交给后端取数据最新交易日，
  // 避免把日期写死导致页面永远停在一年前。
  const end = $q('#maEnd').value || 'latest';

  const seq = ++maSeq;
  const btn = $q('#maRun');
  if (btn) btn.disabled = true;

  setStatus('#maStatus', `正在 ${assetStats().nAll} 只 ETF 上逐一回测…`, 'loading');
  try {
    const q = `strategy_id=${encodeURIComponent(sid)}`
      + `&start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`;
    const d = await apiCall('/api/multi_asset?' + q);
    if (seq !== maSeq) return;        // 已发起新的检验，这份结果作废
    if (d.error) throw new Error(d.error);
    maState.data = d;

    /* 只在「用户从没选过」时把结束日补成数据最新日。

     原来无条件写 el.value = bounds.last：用户特意选了 2025-06-30
     检验某段行情，跑完一看输入框变成了 2026-12-04——再点一次「运行」
     算的就是另一段区间，而页面上不会留下任何痕迹。
     用 dataset.userPicked 区分（setupDateControls 里已维护这个标记）。 */
    const bounds = d.data_bounds || {};
    if (bounds.last) {
      const el = $q('#maEnd');
      if (el && !el.value && el.dataset.userPicked !== '1') {
        el.value = bounds.last;
      }
    }

    /* 多曲线叠加。
       原来写死 slice(0, 6)，标的池哪天扩到 7 只，第 7 只就静默消失、
       页面上看不出任何迹象。改成按实际数量画，颜色不够时循环取用。

       配色刻意避开红/绿：本系统红＝涨、绿＝跌，这是全站一致的约定。
       如果这里拿红色画「中证500」的曲线，读者会本能地以为「这条在跌」。
       所以这一组只用「中性 + 冷色」，靠色相区分身份，不携带涨跌语义。 */
    const colors = ['#4aa8c8', '#8fa4c8', '#9b7ed6', '#c9a24a',
      '#5f8fc0', '#b08ab8', '#7fa8a0', '#d0a06a', '#6f8fb8'];
    const curves = (d.curves || []).filter(
      c => Array.isArray(c.navs) && c.navs.length);
    const series = curves.map((c, i) => ({
      name: c.name,
      color: colors[i % colors.length],
      // 超过 6 条时线条略细，避免图面糊成一片
      width: curves.length > 6 ? 1.5 : 1.8,
      fmt: v => Number(v).toFixed(3),
      data: c.navs.map((v, k) => ({ x: c.dates[k], y: v })),
    }));

    /* 一只都画不出来时（区间落在数据之外、或全部标的都失败），
       必须清空容器并说明原因。
       原来是直接 setSeries([])：图表保留旧 canvas、画出「暂无数据」，
       而页面其他地方还留着上一次的表格与结论——
       读者会以为「这次也是这个结果」。 */
    if (!series.length) {
      const why = (d.summary && d.summary.failed === d.summary.total)
        ? '所有标的都未取到有效结果，请检查区间是否落在数据范围内'
        : '没有可绘制的净值曲线';
      emptyChart('#maChart', maState, 'chart', why);
      emptyChart('#maBar', maState, 'bar', why);
      renderMultiTable(d);
      setStatus('#maStatus', `运行完成，但没有任何标的产出有效结果：${why}`,
        'warn');
      return;
    }

    if (!maState.chart) {
      maState.chart = new G01Charts.Line('#maChart', {
        height: 338,
        yFormat: v => Number(v).toFixed(2),
        xTitle: '交易日期',
        yTitle: '累计净值（起点 = 1.00）',
      });
    }
    maState.chart.setSeries(series);
    maState.chart.setHLines([{ y: 1.0, color: '#3a465e', dash: [4, 3] }]);

    // 超额柱状
    const barSeries = (d.rows || [])
      .filter(r => !r.error && r.excess !== undefined && r.excess !== null)
      .map(r => ({ x: r.asset, y: r.excess }));

    /* 若某个标的超额极端（如黄金 -107%），会把其余柱子压成一条线。
       这里把 Y 轴限制在合理区间，超出边界的柱子按边界高度画，
       数值标签仍显示真实值，不改变数据本身。
       注意要防止 exVals 为空时 Math.max(...[]) 得到 -Infinity。 */
    const exVals = barSeries.map(b => b.y).filter(v => isFinite(v));
    let clampY = null;
    if (exVals.length) {
      const maxAbs = Math.max(...exVals.map(Math.abs), 0.0001);
      const others = exVals.filter(v => Math.abs(v) < 1);
      const typicalAbs = others.length
        ? Math.max(...others.map(Math.abs)) : maxAbs;
      if (maxAbs > typicalAbs * 2.4) {
        const cap = Math.min(maxAbs, Math.max(typicalAbs * 1.7, 0.05));
        clampY = [-cap * 1.35, cap * 1.35];
      }
    }

    if (!barSeries.length) {
      emptyChart('#maBar', maState, 'bar', '没有可比较的超额收益');
    } else {
      if (!maState.bar) {
        maState.bar = new G01Charts.Bar('#maBar', {
          height: 288,
          yFormat: v => (v * 100).toFixed(0) + '%',
          yTickHeight: 54,
          xTitle: '标的（代码 + 名称）',
          yTitle: '相对买入持有的超额收益',
          maxBarWidth: 66,
          barGapRatio: 0.52,
          valueLabels: true,
          valueLabelFn: v => (v * 100).toFixed(1) + '%',
          xLabelGap: 70,
        });
      }
      maState.bar.opts.clampY = clampY;
      maState.bar.setSeries([{
        name: '超额收益',
        color: '#f0525c',
        data: barSeries,
        colorFn: v => (v >= 0 ? '#f0525c' : '#2fbf8f'),
        fmt: v => (v * 100).toFixed(2) + '%',
      }]);
      maState.bar.setHLines([{ y: 0, color: '#3a465e' }]);
    }

    renderMultiTable(d);
    bindMultiInsight(d);
    renderMaFresh(d);

    /* 状态行说「跑了几只、成几只」。
       数字直接取后端的 summary，不再自己用 rows.length - failed 推算：
       区间无数据时那 N 只都会带 error，「完成 5 只」是假话。
       数据截止日与计算时间已由下方时效条逐项写明，这里不重复。 */
    const s = d.summary || {};
    const total = s.total !== undefined ? s.total : (d.rows || []).length;
    const okN = s.ok !== undefined ? s.ok : total;
    const failed = s.failed !== undefined ? s.failed : 0;
    const noTrade = s.traded !== undefined ? okN - s.traded : 0;
    let msg = failed
      ? `完成 ${okN} 只，${failed} 只失败（见下方表格标红行）`
      : `完成 ${okN} 只标的`;
    if (!failed && noTrade > 0) {
      // 零交易不是失败：策略在该标的上一直没触发入场条件。
      // 但必须说出来，否则净值是一条横线会被当成「算错了」。
      msg += `，其中 ${noTrade} 只全程未触发交易（净值恒为 1.00）`;
    }
    setStatus('#maStatus', msg, failed ? 'warn' : '');
  } catch (e) {
    if (seq !== maSeq) return;
    setStatus('#maStatus', '运行失败：' + e.message, 'err');
  } finally {
    if (seq === maSeq && btn) btn.disabled = false;
  }
}

/* 多标的页的数据时效条。
   原来写的是「本次为实时计算」，措辞会让人以为行情是实时拉取的；
   实际是「请求里现场跑一遍回测，行情来自本地已下载的日线」。
   两件事必须分开讲：计算是现场做的，数据不是实时的。 */
function renderMaFresh(d) {
  const el = $q('#maFresh');
  if (!el) return;
  const b = d.data_bounds || {};
  const p = d.period || {};
  if (!b.last) { el.innerHTML = ''; return; }
  const lag = daysBetween(b.last, todayStr());
  /* period 缺失时不能断言「结束日不是最新」——
     那会凭空冒出一句「结束日未取到数据末日，可改为 X」，
     而实际上后端就是按最新日算的。只有确实拿到了 end 且它不等于
     数据末日时，才提示可改。 */
  const hasEnd = !!(p.end && p.end !== 'latest');
  const isLatest = !hasEnd || p.end === b.last;
  const st = assetStats();
  const fresh = isLatest && lag <= 5;

  /* 「距今 N 天」在周末会误导：周六看到「距今 1 天」会以为漏取了数据。
     总览页已经改用后端的 up_to_date / expect_reason 判断，
     这里原来还在用自己算的 lag，等于把修过的问题又漏了一遍。 */
  const meta = (window.state && window.state.meta) || {};
  const md = meta.data || {};
  const reason = md.last_date === b.last ? md.expect_reason : '';
  const lagText = reason ? `（${reason}）`
    : (lag > 0 ? `，距今 ${lag} 天` : '（即最新交易日）');

  el.className = 'fresh-bar ' + (fresh ? 'is-fresh' : '');
  /* 区间可能缺失（后端异常时 period 为空）。直接插 ${p.start} 会印出
     「undefined ~ undefined」，读者会当成系统坏了。 */
  const perTxt = (p.start && p.end)
    ? ` · 回测区间 ${p.start} ~ ${p.end}`
    : ' · 回测区间未返回';
  el.innerHTML = `
    <span class="fresh-dot"></span>
    结果于 <b>${d.computed_at ? d.computed_at.slice(0, 16) : '刚刚'}</b> 现场跑出（改参数重跑即重算）·
    行情<b>不是实时流</b>，读的是本地日线，截止 <b>${b.last}</b>${lagText}${perTxt}
    ${isLatest ? '' : `（结束日未取到数据末日，可改为 ${b.last}）`}
    ${b.aligned === false ? `<span class="fresh-warn">⚠ ${st.nAll} 只标的末日期不一致</span>` : ''}
    <button type="button" class="ghost fresh-refresh" id="maRefreshData"
            title="联网拉取最新日线后重算">更新数据并重算</button>`;
  const btn = $q('#maRefreshData');
  if (btn) btn.onclick = refreshMaData;
}

/* 联网更新多标的数据，然后立刻重算并刷新显示 */
async function refreshMaData() {
  const btn = $q('#maRefreshData');
  if (btn) { btn.disabled = true; btn.textContent = '更新中…'; }
  try {
    const r = await apiCall('/api/refresh_data', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    });
    if (r && r.error) throw new Error(r.error);
    /* 取数会同时刷新主数据与 universe，但 state.meta 是页面启动时拉的那份。
       不重新取，时效条的「数据截止 / up_to_date」还是旧值，
       日期控件的 min/max 也没更新——看起来像「更新了但日期没变」。 */
    try {
      const [meta, uni] = await Promise.all([
        apiCall('/api/meta'), apiCall('/api/universe'),
      ]);
      window.state.meta = meta;
      window.state.universe = uni;
    } catch (e2) { /* 元信息取失败不影响重算 */ }

    toast('行情数据已更新，正在重算');
    await runMulti();
    // 日期控件与文案按新数据边界对齐
    if (typeof window.renderOverview === 'function') window.renderOverview();
  } catch (e) {
    toast('更新失败：' + e.message, 4000);
    if (btn) { btn.disabled = false; btn.textContent = '更新数据并重算'; }
  }
}

/* 两个日期字符串（YYYY-MM-DD）之间的天数差 */
function daysBetween(a, b) {
  const pa = new Date(a + 'T00:00:00');
  const pb = new Date(b + 'T00:00:00');
  if (isNaN(pa) || isNaN(pb)) return 0;
  return Math.round((pb - pa) / 86400000);
}

function todayStr() {
  const d = new Date();
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/* 多标的超额图的实时解读 */
function bindMultiInsight(d) {
  if (typeof G01Interpret === 'undefined') return;
  G01Interpret.attach('maBar', 'multi', () => {
    const rows = d.rows || [];
    if (!rows.length) return null;
    /* 多标的图是「同一个策略跑 N 只标的」，对象是策略而非单只标的。
       必须把 subject 传全：缺 name 时后端 _subject_short 会退回
       「该策略」，而系统提示明确禁止这种含糊指代。 */
    const sid = d.strategy_id || '';
    const snm = d.strategy_name
      || (window.state && window.state.strategies
          ? ((window.state.strategies.find(s => s.strategy_id === sid) || {}).name || '')
          : '');
    const period = d.period || {};
    const label = snm
      ? (sid && sid !== snm ? `${snm}（${sid}）` : snm)
      : (sid || '该策略');
    return chartCtx({
      chart: 'multi',
      title: '多标的跨资产检验',
      subject: {
        id: sid,
        name: label,
        asset: `${rows.length} 只标的跨资产检验（${period.start || ''}~${period.end || ''}）`,
      },
      scope: [
        `本图把 ${label} 这一套规则原样搬到 ${rows.length} 只不同标的，`
        + `区间 ${period.start || '?'} ~ ${period.end || '?'}，成本与成交规则完全相同。`,
        `柱高是各标的相对「买入持有」的超额收益；资产池标的只作参照，`
        + `真正要看的结论来自检验样本。`,
      ],
      caveat: [
        '这些检验样本不参与参数选择，只是用来暴露适用边界；'
        + '跑输的标的不能删掉，否则「检验」会退化成性能展示',
      ],
      strategy_name: snm,
      period,
      rows: rows.map(r => ({
        asset: r.asset, name: r.name, category: r.category,
        role: roleOf(r.asset),
        excess: r.excess, cum_return: r.cum_return,
        benchmark_return: r.benchmark_return,
        // 归因要用：策略是否真的在该标的上成交过、回撤多大
        trade_count: r.trade_count, max_drawdown: r.max_drawdown,
        error: r.error,
      })),
    });
  }, { title: '多标的检验解读' });
}

function renderMultiTable(d) {
  // 资产池标的与检验样本区分展示，角色取自 universe.json 的 role 字段
  /* d 或 d.rows 缺失时必须早退。

     这条路径是真实可达的：initMulti 在参数快照晚到时会对
     maState.data 做一次补绘，而 maState.data 若来自一次失败/残缺的
     响应（没有 rows 字段），这里 `d.rows.forEach` 会抛
     "Cannot read properties of undefined" —— 整页多标的因此中断，
     命令行的 unhandledRejection 里只剩一行看不懂的堆栈。 */
  const rows = (d && Array.isArray(d.rows)) ? d.rows : [];
  if (!rows.length) {
    $q('#maTable').innerHTML =
      '<div class="empty">本次没有可展示的标的结果</div>';
    return;
  }

  let html = '<table class="data"><thead><tr>'
    + '<th>代码</th><th>名称</th><th>类别</th><th>角色</th>'
    + '<th class="num">策略收益</th><th class="num">基准收益</th>'
    + '<th class="num">超额</th><th class="num">最大回撤</th>'
    + '<th class="num">夏普</th><th class="num">交易</th>'
    + '</tr></thead><tbody>';

  rows.forEach(r => {
    if (r.error) {
      /* 失败行要占满整行并保留代码/名称两列，
         否则表格列宽会被这条短行带歪（原来 td colspan=9 从第 2 列起算，
         但前面只有 1 个 td，实际只占 2 列，后面 8 列全空）。 */
      html += `<tr><td>${r.asset}</td><td>${r.name || ''}</td>
        <td colspan="8" style="color:#ff6b73">${escH(r.error)}</td></tr>`;
      return;
    }
    const ex = r.excess;
    const cls = (ex === null || ex === undefined) ? '' : (ex >= 0 ? 'up' : 'down');
    const inPool = roleOf(r.asset) === 'asset_pool';
    const role = inPool
      ? '<span class="role-tag role-pool">资产池</span>'
      : '<span class="role-tag role-check">检验</span>';
    /* 零交易要标出来：净值恒为 1.00 的平线看起来像「算错了」，
       实际是策略在该标的上一直没触发入场条件。 */
    const noTrade = (r.trade_count === 0)
      ? '<span class="zero-flat" title="该标的全程未触发入场条件">0</span>'
      : (r.trade_count === null || r.trade_count === undefined
        ? 'NA' : r.trade_count);
    html += `<tr class="${inPool ? 'row-pool' : ''}">
      <td>${r.asset}</td>
      <td>${escH(r.name || r.asset)}</td>
      <td>${r.category ? `<span class="metric-pill">${escH(r.category)}</span>` : ''}</td>
      <td>${role}</td>
      <td class="num">${fmtPctCell(r.cum_return)}</td>
      <td class="num">${fmtPctCell(r.benchmark_return)}</td>
      <td class="num"><span class="${cls}">${fmtPctCell(ex, true)}</span></td>
      <td class="num">${fmtPctRisk(r.max_drawdown)}</td>
      <td class="num">${r.sharpe === null || r.sharpe === undefined
        ? 'NA' : Number(r.sharpe).toFixed(3)}</td>
      <td class="num">${noTrade}</td>
    </tr>`;
  });
  html += '</tbody></table>';

  const ok = rows.filter(r => r.excess !== null && r.excess !== undefined);
  const checks = ok.filter(r => roleOf(r.asset) !== 'asset_pool');
  const checkWins = checks.filter(r => r.excess > 0);
  const checkLosses = checks.filter(r => r.excess <= 0);
  const worst = checkLosses.length
    ? checkLosses.reduce((a, b) => (a.excess < b.excess ? a : b)) : null;
  const st = assetStats();
  const poolId = poolAssetId();

  const sid = d.strategy_id || '';
  const snm = d.strategy_name
    || (window.state && window.state.strategies
        ? ((window.state.strategies.find(s => s.strategy_id === sid) || {}).name || '')
        : '') || sid || '这套策略';
  const sidTag = sid && sid !== snm ? `（${sid}）` : '';
  const sLabel = `<b>${snm}</b>${sidTag}`;

  /* 结论里「对哪类资产有效、对哪类无效」必须由本次结果推出，
     原来写死成「对震荡下跌的股票类资产有效、对单边上涨的商品无效」，
     换策略或换区间后这句话就可能与表格矛盾。 */
  const catList = arr => [...new Set(arr.map(r => r.category).filter(Boolean))];
  const winCats = catList(checkWins);
  const lossCats = catList(checkLosses);
  const boundary = (winCats.length || lossCats.length)
    ? `换到不同资产类别后，本次结果是`
      + (winCats.length ? ` <b>${winCats.join('、')}</b> 跑赢` : '')
      + (winCats.length && lossCats.length ? '、' : '')
      + (lossCats.length ? ` <b>${lossCats.join('、')}</b> 跑输` : '')
      + '。'
    : '';

  html += `<div class="decision-box">
    <div class="dtitle">这个检验说明了什么 · ${snm}</div>
    资产池里的 <b>${poolId}</b> 是 ${sLabel} 的训练标的，它的表现已在其余页面详细展开。<br/>
    ${checks.length
      ? `这里真正要看的是另外 <b>${checks.length}</b> 只检验样本：
         其中 <b>${checkWins.length}</b> 只跑赢买入持有、${checkLosses.length} 只跑输。`
      : /* 没有检验样本时不能写「另外 0 只」，也不能下「边界在哪」的结论。
           这种情况会真实出现：universe 只配了资产池一只，
           或全部检验标的都在本区间内无数据。 */
        `<span class="uni-warn">本次没有可用的检验样本</span>
         （标的清单里只有资产池，或检验标的在本区间内无数据），
         因此无法给出「换资产还成不成立」的判断。`}
    ${worst ? `最差的是 <b>${worst.name}</b>（${worst.category}），超额 ${fmtPctCell(worst.excess, true)}——`
      + (Number(worst.benchmark_return) > 1
        ? '它在样本期内单边上涨超过 100%，策略反复进出反而错过主升浪。'
        : Number(worst.benchmark_return) > 0
          ? '该标的样本期内整体上涨，策略的空仓机制反而错失了部分涨幅。'
          : '策略在该标的上并未生效，说明规则并非在所有资产上都有效。')
      : ''}
    ${checks.length ? `
    <br/><br/>
    这正是做跨资产检验的意义：<b>如果只在 ${poolId} 上看，会误以为 ${snm} 普遍有效</b>；
    ${boundary}<b>知道边界在哪，比多赚几个点更有价值。</b>` : ''}
  </div>`;

  // ---- 这些数据该怎么用：三类用途 + 三项禁令
  html += `<div class="usage-grid">
    <div class="usage-col ok">
      <div class="usage-head">可以这样用</div>
      <div class="usage-item">
        <b>① 证明策略的适用边界</b>
        ${st.nChecks} 只检验样本的差异本身就是结论，回答「${snm} 什么时候不管用」。
      </div>
      <div class="usage-item">
        <b>② 解释因子为何失效</b>
        同一因子在不同资产上 IC 可能反号，说明 ${snm} 依赖的因子逻辑与股票资产的价格结构绑定。
      </div>
      <div class="usage-item">
        <b>③ 佐证参数不可跨资产迁移</b>
        ${st.nAll} 只标的的最优参数各不相同，说明用检验样本调参既无意义、又污染检验。
      </div>
    </div>
    <div class="usage-col no">
      <div class="usage-head">不能这样用</div>
      <div class="usage-item">
        <b>✕ 把这里的参数写回 ${snm}</b>
        一旦这么做，检验样本就变成训练样本，问题永远无法回答。
      </div>
      <div class="usage-item">
        <b>✕ 对 ${st.nAll} 只收益取平均</b>
        平均隐含「${st.nAll} 只地位相同」，实际是 ${st.nPool} 个资产池 + ${st.nChecks} 个检验样本。
        应分别报告，不取均值。
      </div>
      <div class="usage-item">
        <b>✕ 只报跑赢、略过失败</b>
        ${worst
          ? `删掉 ${worst.name} 那次跑输，「检验」就退化成性能展示。`
          : '只留跑赢的记录，「检验」就退化成性能展示。'}
      </div>
    </div>
  </div>

  <div class="concept-note" style="margin-top:12px">
    <b>实测对比：为什么参数不能通用</b>（在「参数优化」页可逐只复现）
    <div class="param-cmp">
      ${paramCmpRows()}
    </div>
    ${paramCmpPeriodNote(d.period)}
    ${paramSpreadNote(st)}
  </div>`;

  $q('#maTable').innerHTML = html;
  /* 记下这次渲染用的是哪一版参数快照，供 initMulti 判断是否需要补画。
     不记的话，initMulti 里那次检查永远认为「没画过」，白白重绘一遍。 */
  maState._snapAt = _paramByAssetPeriod
    ? _paramByAssetPeriod.start + '~' + _paramByAssetPeriod.end
    : 'none';
}

/* 六只标的最优参数的实测对比（来自 results/optimize_robustness/param_by_asset.json） */
let _paramByAsset = null;
let _paramByAssetPeriod = null;
/* 快照文件是否缺失。缺的时候要说明「去哪生成」，
   而不是渲染一张只有表头的空表（原来就是因为 [] 是 truthy 而踩到）。 */
let _paramByAssetMissing = false;

/* 参数快照的区间说明。这份文件是独立跑出来的一份存档，
   区间可能与上方实时结果不同，不写清会出现「同是 510300，
   上面 36 笔、下面 30 笔」的矛盾，看起来像算错了。 */
function paramCmpPeriodNote(livePeriod) {
  const p = _paramByAssetPeriod;
  if (!p || !p.start) return '';
  const live = livePeriod || {};
  const same = p.start === live.start && p.end === live.end;
  if (same) return '';
  return `<div class="hint" style="margin:4px 0 0">
    这份快照的区间是 <b>${p.start} ~ ${p.end}</b>，
    与上方实时结果的 ${live.start || '?'} ~ ${live.end || '?'} 不同，
    所以同一只标的的交易笔数会有差异——两者都是对的，只是区间不一样。
  </div>`;
}

/* 参数离散程度说明。原来把「15 到 35」「12 到 103」写死在文案里，
   这份 param_by_asset.json 一旦重算（换区间、换参数网格）就成了假话。
   注意：这里的笔数来自参数快照，与上方实时表格不是同一区间，
   所以正文只强调「参数取值不同」，不拿笔数当论据，避免两处数字打架。 */
function paramSpreadNote(st) {
  const rows = (_paramByAsset || []).filter(r => r && r.entry_adx != null);
  /* 快照缺失时不要重复「尚未生成」的提示——上方 paramCmpRows 已经说过一次，
     这里再补一句「（生成中…）」会让同一块出现两句互相矛盾的说明。 */
  if (!rows.length) return '';
  const entries = rows.map(r => Number(r.entry_adx)).filter(isFinite);
  if (!entries.length) return '';
  /* 只有 1 只时无法谈「差异」：说「逐只都不相同」是废话，
     说「没有任何一组参数能同时适配」更是凭空结论。 */
  if (rows.length < 2) {
    return `参数快照目前只有 ${rows.length} 只标的数据，样本不足以下结论；`
      + `跑齐全套后再看逐只差异。`;
  }
  const emin = Math.min(...entries), emax = Math.max(...entries);
  const sameEntry = emin === emax;
  const head = sameEntry
    ? `最优 entry_adx 在这 ${rows.length} 只上恰好都是 <b>${emin}</b>`
    : `最优 entry_adx 从 <b>${emin}</b> 到 <b>${emax}</b>，逐只都不相同`;
  /* 「没有任何一组参数能同时适配」只有在取值确实分散时才成立，
     而且不能写死标的数（st.nAll 可能大于快照的行数）。 */
  const tail = sameEntry
    ? `，但同一阈值在不同资产上的触发频率差异很大——它不是一个可以照搬的常数。`
    : `，${rows.length} 只标的没有共同的最优取值。`;
  return `${head}${tail}所以本页的按钮叫「运行」而不是「优化」。`;
}
function paramCmpRows() {
  /* 没有数据时不能渲染空表：`[]` 是 truthy，原来的 `if (!_paramByAsset)`
     只在 null/undefined 时成立，于是文件缺失时页面出现一张只有表头的表，
     看起来像「加载失败」。这里按「有没有行」判断，并写明怎么生成。 */
  if (!Array.isArray(_paramByAsset) || !_paramByAsset.length) {
    return `<div class="hint">
      （参数对比快照尚未生成。运行 <code>build</code> 目录下的
      多标的最优参数脚本后刷新本页即可看到逐只对比。）
    </div>`;
  }
  return '<table class="mini"><thead><tr>'
    + '<th>标的</th><th class="num">最优 entry</th><th class="num">最优 exit</th>'
    + '<th class="num">交易</th></tr></thead><tbody>'
    + _paramByAsset.map(r => `<tr class="${r.role === 'asset_pool' ? 'row-pool' : ''}">
        <td>${r.asset}${r.role === 'asset_pool' ? ' <span class="role-tag role-pool">资产池</span>' : ''}</td>
        <td class="num">${fmtParamVal(r.entry_adx)}</td>
        <td class="num">${fmtParamVal(r.exit_adx)}</td>
        <td class="num">${r.trade_count === null || r.trade_count === undefined ? 'NA' : r.trade_count}</td>
      </tr>`).join('')
    + '</tbody></table>';
}

/* ---------------------------------------------------------- 小工具 */
function statCell(k, v, note) {
  return `<div class="stat-cell"><div class="sk">${k}</div>
    <div class="sv">${v}</div>${note ? `<div class="sn">${note}</div>` : ''}</div>`;
}

function fmtPctCell(v, sign) {
  if (v === null || v === undefined || v === 'NA') return 'NA';
  const n = Number(v);
  if (!isFinite(n)) return 'NA';
  const s = (sign && n > 0) ? '+' : '';
  return s + (n * 100).toFixed(2) + '%';
}

/* 风险类百分比：负数（回撤）标红。
   回撤是「亏了多少」，-12% 比 -5% 更差，
   不能用「负数 = 绿」的涨跌色，否则看起来像好消息。 */
function fmtPctRisk(v, sign) {
  if (v === null || v === undefined || v === 'NA') return 'NA';
  const n = Number(v);
  if (!isFinite(n)) return 'NA';
  const txt = fmtPctCell(v, sign);
  return n < 0 ? `<span class="up">${txt}</span>` : txt;
}

function fmtNum2(v) {
  if (v === null || v === undefined || !isFinite(v)) return 'NA';
  return Number(v).toFixed(2);
}
function fmtNum4(v) {
  if (v === null || v === undefined || !isFinite(v)) return 'NA';
  return Number(v).toFixed(4);
}
/* ---------------------------------------------------------- 导出到 window */
window.initOptimize = initOptimize;
window.initRobustness = initRobustness;
window.initFactors = initFactors;
window.initMulti = initMulti;
