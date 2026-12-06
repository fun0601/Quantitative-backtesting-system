/* ===================================================================
 * 图表实时解读组件
 *
 * 用法：
 *   G01Interpret.attach('navChart', 'nav', () => ({...ctx...}))
 *   - 在图表下方自动插入一块解读区
 *   - 数据变化时调用 .refresh() 重新生成
 *   - 无 API Key 时后端自动退回本地模板，界面始终有内容
 * =================================================================== */
(function (global) {
  'use strict';

  const registry = {};        // chartKey -> {el, builder, ctxKey}
  let statusCache = null;

  /* 是否处于「无后端」的纯静态环境（GitHub Pages）。
     null = 尚未探测。探测方式与 app.js 的 _probeBackend 一致：
     请求一次 status 接口并检查返回结构，而不是靠端口猜测——
     本地用 8899 跑静态站时端口照样存在，猜端口会把静态站误判成有后端。 */
  let _backendReady = null;

  /* 静态部署时页面可能挂在 /<repo>/ 子路径下，
     以 / 开头的绝对路径会指向域名根，必须改成相对路径。 */
  function rel(p) {
    return String(p).replace(/^\/+/, '');
  }

  async function probeBackend() {
    if (_backendReady !== null) return _backendReady;
    /* index.html 声明了 g01-mode=static 就直接认定无后端，
       省掉一次注定 404 的试探请求（否则控制台每次都留一条红字）。 */
    try {
      const m = document.querySelector('meta[name="g01-mode"]');
      if (m && m.getAttribute('content') === 'static') {
        _backendReady = false;
        return false;
      }
    } catch (e) { }
    try {
      const r = await fetch(rel('/api/interpret/status'), { cache: 'no-store' });
      if (r.ok) {
        const d = await r.json();
        // 只认结构对得上的响应：404 页面、占位页都会解析失败或字段不全
        if (d && typeof d === 'object' && 'enabled' in d && 'mode' in d) {
          _backendReady = true;
          return true;
        }
      }
    } catch (e) { }
    _backendReady = false;
    return false;
  }

  function api(path, body) {
    return fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    }).then(r => r.json());
  }

  /* 本地兜底：没有后端时用纯前端的规则模板生成解读。
     移植自后端的本地模板，同一份 ctx 进来说出同样的话。 */
  function localInterpret(chartKey, ctx) {
    if (!global.G01LocalInterpret) {
      throw new Error('本地解读模块未加载（interpret_local.js 缺失）');
    }
    return global.G01LocalInterpret.interpret(chartKey, ctx);
  }

  /* 请求队列：同一时刻只发一个解读请求。
     后端是单线程 ThreadingHTTPServer，且大模型调用本身耗时 5-10 秒，
     若一页里 4-5 个解读同时发起，会互相排队甚至超时。
     串行化后总耗时略长，但每个都能成功。 */
  let queue = Promise.resolve();
  function enqueue(fn) {
    const next = queue.then(fn, fn);
    // 无论成败都继续队列，避免一次失败卡死后续
    queue = next.catch(() => {});
    return next;
  }

  async function getStatus() {
    if (statusCache) return statusCache;
    if (!(await probeBackend())) {
      /* 静态站没有后端：直接标成「本地规则」，并让调用方走 localInterpret，
         不发出任何必然 404 的请求。 */
      statusCache = {
        enabled: false, mode: 'local', offline: true,
        hint: '静态演示版：解读由内置规则模板生成，不调用大模型',
      };
      return statusCache;
    }
    try {
      const r = await fetch(rel('/api/interpret/status')).then(x => x.json());
      statusCache = r;
    } catch (e) {
      statusCache = { enabled: false, mode: 'local', hint: '无法获取解读服务状态' };
    }
    return statusCache;
  }

  /* 生成解读区 DOM
   mode='after'  → 在宿主元素之后插入（图表容器用）
   mode='inside' → 直接渲染在宿主元素内部（占位 div 用） */
  function mount(hostId, chartKey, title, mode) {
    const host = document.getElementById(hostId);
    if (!host) return null;

    const boxId = hostId + 'Insight';
    let box = document.getElementById(boxId);

    if (mode === 'inside') {
      // 占位 div：每次重建内容即可（宿主本身会被 innerHTML 重写）
      box = host;
      box.className = 'insight-box';
      box.style.marginTop = '14px';
    } else if (!box) {
      box = document.createElement('div');
      box.id = boxId;
      box.className = 'insight-box';
      host.insertAdjacentElement('afterend', box);
    } else {
      return box;   // 已存在则复用，不重建（保留上次内容）
    }

    box.innerHTML = `
      <div class="insight-head">
        <span class="insight-title">
          <span class="insight-dot"></span>${title || '解读'}
        </span>
        <span class="insight-actions">
          <span class="insight-mode" data-role="mode"></span>
          <button class="insight-btn" data-role="refresh" title="重新生成">重新生成</button>
        </span>
      </div>
      <div class="insight-body" data-role="body">
        <span class="insight-idle">数据加载后自动生成解读</span>
      </div>`;
    return box;
  }

  /* 主对象 */
  const G01Interpret = {
    registry,

    /* 当前解读对象（哪个策略、哪只标的）。由调用方设置，
       所有图表共用；单个 builder 也可在自己的 ctx 里覆盖。 */
    subject: null,
    subjectProvider: null,

    /**
     * 绑定一个图表
     * @param {string} hostId   图表容器 id
     * @param {string} chartKey 后端识别的图表类型
     * @param {function} builder 返回 ctx 的函数
     * @param {object} opts     {title, autoRefresh}
     */
    attach(hostId, chartKey, builder, opts) {
      opts = opts || {};
      const box = mount(hostId, chartKey, opts.title, opts.mount);
      if (!box) return null;

      // 用 hostId 作为注册键，而不是 chartKey。
      // 因为同一种图表类型可能挂两处（如 IC 柱状图 + 因子表都用 'ic'），
      // 若以 chartKey 为键，后者会覆盖前者，导致前一个永远不生成解读。
      const key = hostId;
      const entry = { el: box, builder, chartKey, opts, busy: false };
      registry[key] = entry;

      const btn = box.querySelector('[data-role="refresh"]');
      if (btn) btn.onclick = () => G01Interpret.refresh(key, true);

      // 绑定后自动生成一次（refresh 内部已串行化）
      if (opts.autoRefresh !== false) {
        setTimeout(() => G01Interpret.refresh(key), 0);
      }

      return entry;
    },

    /** 重新生成某张图的解读 */
    refresh(key, force) {
      // 所有解读请求串行执行：避免同页多图并发挤占单线程后端
      return enqueue(() => this._doRefresh(key, force));
    },

    async _doRefresh(key, force) {
      const e = registry[key];
      if (!e || e.busy) return;
      const chartKey = e.chartKey;

      const body = e.el.querySelector('[data-role="body"]');
      const modeEl = e.el.querySelector('[data-role="mode"]');
      const btn = e.el.querySelector('[data-role="refresh"]');

      let ctx;
      try {
        ctx = e.builder ? e.builder() : null;
      } catch (err) {
        body.innerHTML = `<span class="insight-err">无法获取图表数据：${err.message}</span>`;
        return;
      }
      if (!ctx) {
        body.innerHTML = '<span class="insight-idle">暂无数据，运行后自动生成</span>';
        return;
      }

      /* 统一兜底注入「解读对象」，各图表的 builder 不必逐个处理。
         后端据此点名具体策略，避免出现「该策略」这种看不出对象的说法。

         注意：只在 ctx 里完全没有 subject 时才兜底。分析页的图表
         会显式给出自己的 subject（例如因子分析页不针对单一策略），
         若被这里的全局值覆盖，会出现张冠李戴的解读。 */
      if (!ctx.subject || Object.keys(ctx.subject).length === 0) {
        const s = G01Interpret.subjectProvider && G01Interpret.subjectProvider();
        if (s) ctx.subject = s;
      }

      e.busy = true;
      e.el.classList.add('loading');
      if (btn) btn.disabled = true;
      body.innerHTML = '<span class="insight-loading"><i></i>正在生成解读…</span>';

      try {
        const st = await getStatus();
        /* 有后端就交给后端（可能是真的 LLM，失败也会自己退回本地模板）；
           没有后端就原地跑本地规则，避免一次注定 404 的请求。 */
        const r = st.offline
          ? localInterpret(chartKey, ctx)
          : await api('/api/interpret', { chart: chartKey, ctx, use_llm: st.enabled });
        if (r.error && !r.text) throw new Error(r.error);

        body.innerHTML = '';
        const p = document.createElement('div');
        p.className = 'insight-text';
        p.textContent = r.text || '（无内容）';
        body.appendChild(p);

        // 底部标注来源与时间
        const foot = document.createElement('div');
        foot.className = 'insight-foot';
        const now = new Date();
        const hh = String(now.getHours()).padStart(2, '0');
        const mm = String(now.getMinutes()).padStart(2, '0');
        foot.textContent = (r.mode === 'llm'
          ? '由大模型基于当前数据生成'
          : r.offline
            ? '本地规则解读（静态演示版，未调用大模型）'
            : '本地规则解读（未接大模型）')
          + ' · ' + hh + ':' + mm
          + (r.cached ? ' · 数据未变，复用上次结果' : '');
        if (r.error) foot.textContent += ' · 模型调用失败，已回退本地';
        body.appendChild(foot);

        if (modeEl) {
          modeEl.textContent = r.mode === 'llm' ? 'AI' : (r.offline ? '离线' : '本地');
          modeEl.className = 'insight-mode ' + (r.mode === 'llm' ? 'm-ai' : 'm-local');
        }
      } catch (err) {
        body.innerHTML = `<span class="insight-err">生成失败：${err.message}</span>`;
      } finally {
        e.busy = false;
        e.el.classList.remove('loading');
        if (btn) btn.disabled = false;
      }
    },

    /** 刷新所有已绑定的图表 */
    refreshAll(force) {
      Object.keys(registry).forEach(k => G01Interpret.refresh(k, force));
    },

    /** 图表未就绪（数据为空）时，把解读区置为空态 */
    clear(key, msg) {
      const e = registry[key];
      if (!e) return;
      const body = e.el.querySelector('[data-role="body"]');
      if (body) body.innerHTML = `<span class="insight-idle">${msg || '暂无数据'}</span>`;
    },
  };

  global.G01Interpret = G01Interpret;
})(window);