/* ---------------------------------------------------------------- 自定义策略
 *
 * 这里只做三件事：
 *   1. 拼条件行（因子下拉 + 算子下拉 + 阈值输入）
 *   2. 把表单读成一个 rule 对象，交给后端校验/试算/保存
 *   3. 编辑已有自定义策略时把 rule 回填到表单
 *
 * 刻意不在前端做规则校验的「业务判断」——阈值是否合理、
 * 条件组合会不会自相矛盾，都由后端 custom_strategy.validate_rule 决定，
 * 避免两边各写一套规则、日后改一处忘一处。
 */
(function () {
  const $ = s => document.querySelector(s);
  let ops = [];
  let editingId = null;     // 非空表示正在编辑已有策略

  function factors() {
    return (window.state && window.state.factors) || [];
  }

  function labelOf(fid) {
    const f = factors().find(x => x.factor_id === fid);
    return f ? f.name : fid;
  }

  function opOptions(sel) {
    return ops.map(o =>
      `<option value="${o.key}"${o.key === sel ? ' selected' : ''}>${o.label}（${o.sym}）</option>`
    ).join('');
  }

  function factorOptions(sel) {
    return factors().map(f =>
      `<option value="${f.factor_id}"${f.factor_id === sel ? ' selected' : ''}>${f.name}</option>`
    ).join('');
  }

  /* 一行条件。阈值默认值按因子给：比值类常用 1.0，
     指标类常用 20/50 这类中间值，省得每个都手输。 */
  function condRow(side, c) {
    c = c || {};
    const fid = c.factor || (factors()[0] && factors()[0].factor_id) || '';
    const op = c.op || 'lt';
    const val = (c.value === undefined || c.value === null) ? 1 : c.value;
    return `
      <div class="cs-cond" data-side="${side}">
        <select class="cs-f">${factorOptions(fid)}</select>
        <select class="cs-op">${opOptions(op)}</select>
        <input type="number" class="cs-v" value="${val}" step="any">
        <button class="ghost cs-rm" title="删除这条">×</button>
      </div>`;
  }

  function addRow(side, c) {
    const box = $(side === 'entry' ? '#csEntry' : '#csExit');
    if (!box) return;
    box.insertAdjacentHTML('beforeend', condRow(side, c));
    bindRows();
    updateRuleText();
  }

  function readSide(side) {
    const box = $(side === 'entry' ? '#csEntry' : '#csExit');
    if (!box) return [];
    return [...box.querySelectorAll('.cs-cond')].map(row => {
      const fid = row.querySelector('.cs-f').value;
      return {
        factor: fid,
        factor_name: labelOf(fid),
        op: row.querySelector('.cs-op').value,
        value: Number(row.querySelector('.cs-v').value),
      };
    });
  }

  function readForm() {
    return {
      strategy_id: editingId || undefined,
      name: ($('#csName') || {}).value || '',
      description: ($('#csDesc') || {}).value || '',
      entry_logic: ($('#csEntryLogic') || {}).value || 'all',
      exit_logic: ($('#csExitLogic') || {}).value || 'any',
      entry: readSide('entry'),
      exit: readSide('exit'),
    };
  }

  /* 规则预览：把当前表单拼成一句人话，边改边看。
     这比等保存后再看结果快得多，能立刻发现「条件写反了」。 */
  const SYM = { gt: '>', gte: '≥', lt: '<', lte: '≤' };
  const INV = { gt: '≤', gte: '<', lt: '≥', lte: '>' };

  function fmtV(v) {
    const n = Number(v);
    if (!isFinite(n)) return String(v);
    return Number.isInteger(n) ? String(n) : String(Number(n.toFixed(4)));
  }

  function ruleSentence(rule) {
    const ent = rule.entry || [];
    const ex = rule.exit || [];
    if (!ent.length) return '<span class="cs-warn">还没有入场条件，至少加一条。</span>';
    const j = rule.entry_logic === 'all' ? ' 且 ' : ' 或 ';
    const entTxt = ent.map(c =>
      `${labelOf(c.factor)} ${SYM[c.op] || '?'} ${fmtV(c.value)}`).join(j);

    let exTxt;
    if (ex.length) {
      const j2 = rule.exit_logic === 'all' ? ' 且 ' : ' 或 ';
      exTxt = ex.map(c =>
        `${labelOf(c.factor)} ${SYM[c.op] || '?'} ${fmtV(c.value)}`).join(j2);
    } else {
      // 与后端 normalized() 保持一致：留空则取反向、任一条即离场
      exTxt = ent.map(c =>
        `${labelOf(c.factor)} ${INV[c.op] || '≤'} ${fmtV(c.value)}`).join(' 或 ')
        + '<span class="cs-auto">（自动取入场条件的反向）</span>';
    }
    return `<b>入场</b>：${entTxt}　→　买<br><b>出场</b>：${exTxt}　→　卖`;
  }

  function updateRuleText() {
    const box = $('#csRuleText');
    if (box) box.innerHTML = ruleSentence(readForm());
  }

  function bindRows() {
    document.querySelectorAll('.cs-cond').forEach(row => {
      row.querySelector('.cs-rm').onclick = () => {
        row.remove();
        // 入场条件不能清空；出场可以（表示用自动反向）
        updateRuleText();
      };
      row.querySelector('.cs-f').onchange = () => updateRuleText();
      row.querySelector('.cs-op').onchange = () => updateRuleText();
      row.querySelector('.cs-v').oninput = () => updateRuleText();
    });
  }

  function setStatus(text, kind) {
    const el = $('#csStatus');
    if (!el) return;
    el.textContent = text || '';
    el.className = 'hint' + (kind ? ' cs-' + kind : '');
  }

  function resetForm() {
    editingId = null;
    if ($('#csName')) $('#csName').value = '';
    if ($('#csDesc')) $('#csDesc').value = '';
    if ($('#csEntry')) $('#csEntry').innerHTML = '';
    if ($('#csExit')) $('#csExit').innerHTML = '';
    if ($('#csEntryLogic')) $('#csEntryLogic').value = 'all';
    if ($('#csExitLogic')) $('#csExitLogic').value = 'any';
    if ($('#csPreviewBox')) $('#csPreviewBox').innerHTML = '';
    /* 只给一行起始条件。
       原来给两行，两行默认都选第一个因子、阈值都是 1，
       规则预览里就成了「均线比值 < 1 且均线比值 < 1」——
       看着像写重了，其实只是默认值相同。 */
    addRow('entry');
    setStatus('');
  }

  function fillForm(s) {
    editingId = s.strategy_id;
    if ($('#csName')) $('#csName').value = s.name || '';
    if ($('#csDesc')) $('#csDesc').value = s.description || '';
    if ($('#csEntryLogic')) $('#csEntryLogic').value = s.entry_logic || 'all';
    if ($('#csExitLogic')) $('#csExitLogic').value = s.exit_logic || 'any';
    if ($('#csEntry')) $('#csEntry').innerHTML = '';
    if ($('#csExit')) $('#csExit').innerHTML = '';
    (s.entry || []).forEach(c => addRow('entry', c));
    /* 自动反向的出场条件不要回填：它本来就是「没填」推出来的，
       回填会让用户以为自己手填过，之后改入场条件也跟着不联动。 */
    if (!s.exit_auto) (s.exit || []).forEach(c => addRow('exit', c));
    bindRows();
    updateRuleText();
    setStatus('正在编辑「' + s.name + '」，保存会覆盖原策略', 'info');
    const card = $('#customCard');
    if (card) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  /* ---- 试算：在最近几天真实行情上跑一遍，把每天的判定摊开 */
  async function preview() {
    const rule = readForm();
    setStatus('正在试算…', 'loading');
    try {
      const r = await api('/api/strategy_preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(rule),
      });
      if (r.errors && r.errors.length) {
        setStatus('规则有问题：' + r.errors.join('；'), 'err');
        return;
      }
      setStatus('试算完成（截到 ' + r.end + '）', 'ok');
      const box = $('#csPreviewBox');
      const rows = r.rows || [];
      if (!rows.length) { box.innerHTML = '<div class="empty">没有取到可试算的日期</div>'; return; }
      let html = `<div class="cs-preview">
        <div class="cs-pr-head">最近 ${rows.length} 个交易日的判定过程（${r.asset}）</div>
        <table class="data"><thead><tr>
          <th>日期</th><th class="num">收盘</th><th>决策前</th>
          <th>判定</th><th class="num">目标</th>
        </tr></thead><tbody>`;
      rows.forEach(x => {
        const tgt = x.target === null || x.target === undefined
          ? '<span class="zero-flat">无新目标</span>'
          : (x.target === 1 ? '<span class="up">买入/持有</span>'
            : '<span class="down">卖出/空仓</span>');
        html += `<tr>
          <td>${x.date}</td>
          <td class="num">${x.close === null || x.close === undefined ? 'NA' : Number(x.close).toFixed(4)}</td>
          <td>${x.prev_state === 1 ? '持有' : '现金'}</td>
          <td class="cs-reason">${x.reason || ''}</td>
          <td class="num">${tgt}</td>
        </tr>`;
      });
      html += '</tbody></table></div>';
      box.innerHTML = html;
    } catch (e) {
      setStatus('试算失败：' + e.message, 'err');
    }
  }

  async function save() {
    const rule = readForm();
    setStatus('正在保存…', 'loading');
    try {
      const r = await api('/api/strategy_save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(rule),
      });
      if (r.errors && r.errors.length) {
        setStatus('保存失败：' + r.errors.join('；'), 'err');
        return;
      }
      setStatus('已保存，可直接去「设置与运行」选它回测', 'ok');
      if (typeof toast === 'function') toast('策略已保存：' + r.strategy.name);
      // 刷新策略表，让新策略立刻出现在列表和各个下拉里
      await refreshStrategies();
      resetForm();
    } catch (e) {
      setStatus('保存失败：' + e.message, 'err');
    }
  }

  /* 重新拉策略表并重绘所有引用它的地方 */
  async function refreshStrategies() {
    try {
      const d = await api('/api/strategies');
      window.state.strategies = d.strategies || [];
      if (window.state.meta) window.state.meta.primary_strategy = d.primary;
      if (typeof renderStrategies === 'function') renderStrategies();
      if (typeof fillStrategySelect === 'function') fillStrategySelect();
      /* 其它页的策略下拉：全量重建，并重新对齐到「主策略」。
         如果只保留原选中值，删掉的策略会留下一个失效的选中项，
         而刚设为主策略的那个也不会自动被选中。 */
      const primary = d.primary;
      ['#optStrategy', '#rbStrategy', '#maStrategy'].forEach(sel => {
        const el = document.querySelector(sel);
        if (!el) return;
        el.innerHTML = window.state.strategies.map(s =>
          `<option value="${s.strategy_id}">${s.name}（${s.strategy_id}）</option>`).join('');
        if ([...el.options].some(o => o.value === primary)) el.value = primary;
      });
    } catch (e) { /* 静默：重绘失败不该挡住主流程 */ }
  }

  async function setPrimaryStrategy(sid, btn) {
    if (btn) btn.disabled = true;
    try {
      await api('/api/strategy_primary', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ strategy_id: sid }),
      });
      await refreshStrategies();
      /* 主策略换了，首屏的数字必须跟着换——否则顶部的名字变了、
         下面四张卡还是旧策略的，看起来像没生效。
         总览页的切换条也由 refreshPrimaryBar 一起重绘。 */
      await reloadOverview();
      if (typeof toast === 'function') toast('已切换到：' + nameOfStrategy(sid));
    } catch (e) {
      if (typeof toast === 'function') toast('设置失败：' + e.message);
      if (btn) btn.disabled = false;
    }
  }

  function nameOfStrategy(sid) {
    const s = (window.state.strategies || []).find(x => x.strategy_id === sid);
    return s ? s.name : sid;
  }

  /* 重新拉总览数据并重绘。切换主策略后调用。 */
  async function reloadOverview() {
    try {
      window.state.overview = await api('/api/overview');
      window.state.meta = await api('/api/meta');
      if (typeof renderOverview === 'function') renderOverview();
    } catch (e) {
      if (typeof toast === 'function') toast('刷新总览失败：' + e.message);
    }
  }

  // 供总览页的切换条调用
  window.setPrimaryStrategy = setPrimaryStrategy;

  function editCustomStrategy(sid) {
    const s = (window.state.strategies || []).find(x => x.strategy_id === sid);
    if (!s) return;
    fillForm(s);
  }

  async function deleteCustomStrategy(sid) {
    const s = (window.state.strategies || []).find(x => x.strategy_id === sid);
    const nm = s ? s.name : sid;
    if (!confirm('确定删除策略「' + nm + '」？\n\n已经用它跑过的回测记录不会受影响，只是以后不能再用这套规则。')) {
      return;
    }
    try {
      await api('/api/strategy_delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ strategy_id: sid }),
      });
      await refreshStrategies();
      if (typeof toast === 'function') toast('已删除「' + nm + '」');
    } catch (e) {
      if (typeof toast === 'function') toast('删除失败：' + e.message);
    }
  }

  /* ---- 初始化：只在「因子与策略」页被打开时调一次 */
  let inited = false;
  window.initCustomStrategy = async function () {
    if (inited) { updateRuleText(); return; }
    inited = true;
    try {
      const d = await api('/api/strategy_ops');
      ops = d.ops || [];
    } catch (e) { ops = []; }

    document.querySelectorAll('.cs-add').forEach(b => {
      b.onclick = () => addRow(b.dataset.side);
    });
    // 「+ 添加策略」：滚到表单并清空，等于「新建」
    const addBtn = document.querySelector('#strategyAdd');
    if (addBtn) {
      addBtn.onclick = () => {
        editingId = null;
        resetForm();
        const card = document.querySelector('#customCard');
        if (card) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
        const nm = document.querySelector('#csName');
        if (nm) setTimeout(() => nm.focus(), 320);
      };
    }
    if ($('#csEntryLogic')) $('#csEntryLogic').onchange = updateRuleText;
    if ($('#csExitLogic')) $('#csExitLogic').onchange = updateRuleText;
    if ($('#csPreview')) $('#csPreview').onclick = preview;
    if ($('#csSave')) $('#csSave').onclick = save;
    if ($('#csReset')) $('#csReset').onclick = () => {
      editingId = null;
      resetForm();
    };
    resetForm();
  };

  // 供外部（例如「另存为」）复用
  window.customStrategyFill = fillForm;
  window.customStrategyRefresh = refreshStrategies;
})();


/* ---------------------------------------------------------------- 自定义因子
 *
 * 与策略表单分开写，因为两者关注点不同：
 * 策略是「选因子 + 设阈值」，因子是「写公式 + 看数值是否合理」。
 * 公式的语法校验在后端（custom_factor.analyze），前端只负责拼串和展示，
 * 避免两边各写一套解析器。
 */
(function () {
  const $ = s => document.querySelector(s);
  let meta = null;          // /api/factor_ops 的返回：可用字段/函数/类别

  function setStatus(text, kind) {
    const el = $('#cfStatus');
    if (!el) return;
    el.textContent = text || '';
    el.className = 'hint' + (kind ? ' cs-' + kind : '');
  }

  function toggleForm(show) {
    const box = $('#factorForm');
    if (!box) return;
    const willShow = show === undefined ? box.hidden : show;
    box.hidden = !willShow;
    if (willShow) {
      const f = $('#cfName');
      if (f) f.focus();
      box.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }

  /* 帮助区：把可用字段和函数列出来，省得用户去猜。
     这些都是后端给的，前端不硬编码——加函数时只改后端。 */
  function renderHelp() {
    if (!meta) return;
    const fbox = $('#cfFields');
    if (fbox) {
      fbox.innerHTML = (meta.fields || []).map(f =>
        `<code class="cf-token" title="${f.label}">${f.key}</code>`).join('');
    }
    const nbox = $('#cfFuncs');
    if (nbox) {
      nbox.innerHTML = (meta.funcs || []).map(f =>
        `<code class="cf-token" title="${f.desc}">${f.key}(${f.min_args === 1 ? 'x' : 'x, n'})</code>`
      ).join('');
    }
    const cat = $('#cfCategory');
    if (cat && !cat.options.length) {
      cat.innerHTML = (meta.categories || []).map(c =>
        `<option value="${c}">${c}</option>`).join('')
        + '<option value="自定义">自定义</option>';
    }
    const ex = $('#cfExamples');
    if (ex) {
      const samples = [
        'close / SMA(close, 20)',
        'ROC(close, 10) - ROC(close, 60)',
        '(close - MIN(low, 20)) / (MAX(high, 20) - MIN(low, 20))',
        'COUNT(DELTA(close, 1), 10)',
      ];
      ex.innerHTML = samples.map(s =>
        `<code class="cf-token cf-eg" title="点一下填入">${s}</code>`).join('');
      ex.querySelectorAll('.cf-eg').forEach(c => {
        c.onclick = () => {
          const inp = $('#cfFormula');
          if (inp) { inp.value = c.textContent; inp.focus(); }
        };
      });
    }
  }

  async function preview() {
    const formula = ($('#cfFormula') || {}).value || '';
    setStatus('正在试算…', 'loading');
    try {
      const r = await api('/api/factor_preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ formula }),
      });
      if (r.errors && r.errors.length) {
        setStatus(r.errors.join('；'), 'err');
        $('#cfPreviewBox').innerHTML = '';
        return;
      }
      const rows = r.rows || [];
      if (!rows.length) { setStatus('没有取到可试算的日期', 'err'); return; }
      const st = r.stat || {};
      let html = `<div class="cs-preview">
        <div class="cs-pr-head">
          最近 ${rows.length} 个交易日的取值（${r.asset}）·
          回看 ${r.lookback} 日 · 用到的字段：${(r.fields || []).join('、') || '无'}
          ${st.min !== undefined
            ? ` · 区间 [${fmt(st.min)}, ${fmt(st.max)}]` : ''}
        </div>
        <table class="data"><thead><tr>
          <th>日期</th><th class="num">收盘</th><th class="num">因子值</th>
        </tr></thead><tbody>`;
      rows.forEach(x => {
        html += `<tr>
          <td>${x.date}</td>
          <td class="num">${x.close === null || x.close === undefined
            ? 'NA' : Number(x.close).toFixed(4)}</td>
          <td class="num">${x.value === null || x.value === undefined
            ? '<span class="zero-flat">NA（窗口不足）</span>'
            : fmt(x.value)}</td>
        </tr>`;
      });
      html += '</tbody></table></div>';
      $('#cfPreviewBox').innerHTML = html;
      setStatus('试算完成，请确认数值量级是否符合预期', 'ok');
    } catch (e) {
      setStatus('试算失败：' + e.message, 'err');
    }
  }

  function fmt(v) {
    const n = Number(v);
    if (!isFinite(n)) return 'NA';
    if (n === 0) return '0';
    const a = Math.abs(n);
    if (a >= 1000) return n.toFixed(1);
    if (a >= 1) return n.toFixed(4);
    return n.toPrecision(4);
  }

  async function save() {
    const payload = {
      name: ($('#cfName') || {}).value || '',
      category: ($('#cfCategory') || {}).value || '',
      formula: ($('#cfFormula') || {}).value || '',
    };
    setStatus('正在保存…', 'loading');
    try {
      const r = await api('/api/factor_save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (r.errors && r.errors.length) {
        setStatus(r.errors.join('；'), 'err');
        return;
      }
      setStatus('已保存：' + r.factor.name + '（' + r.factor.factor_id + '）', 'ok');
      if (typeof toast === 'function') toast('因子已添加：' + r.factor.name);
      await refreshFactors();
      // 保存后清空表单但保留展开状态，方便连续加几个
      if ($('#cfName')) $('#cfName').value = '';
      if ($('#cfFormula')) $('#cfFormula').value = '';
      $('#cfPreviewBox').innerHTML = '';
    } catch (e) {
      setStatus('保存失败：' + e.message, 'err');
    }
  }

  /* 重新拉因子表，并重绘所有依赖它的界面 */
  async function refreshFactors() {
    try {
      const d = await api('/api/factors');
      window.state.factors = d.factors || [];
      window.state.categories = d.categories || {};
      window.state.coverage = d.coverage || null;
      if (typeof renderFactors === 'function') renderFactors();
      if (typeof renderStrategies === 'function') renderStrategies();
      /* 策略表单里已有的条件行必须一起重建：
         删掉一个因子后，旧行还留着它的 id，保存时会报
         「引用了不存在的因子」，而用户看不出是哪一行。
         重建时保留每行原本选的因子（若已不存在则退回第一项）。 */
      rebuildCondRows();
    } catch (e) { /* 静默 */ }
  }

  /* 重绘已存在的条件行，保留原选择。
     只在因子表变化时调用（新增/删除因子之后）。 */
  function rebuildCondRows() {
    const ids = factors().map(f => f.factor_id);
    document.querySelectorAll('#csEntry .cs-cond, #csExit .cs-cond').forEach(row => {
      const sel = row.querySelector('.cs-f');
      if (!sel) return;
      const cur = sel.value;
      sel.innerHTML = factorOptions(ids.includes(cur) ? cur : '');
    });
    updateRuleText();
  }

  async function deleteFactor(fid) {
    const f = (window.state.factors || []).find(x => x.factor_id === fid);
    const nm = f ? f.name : fid;
    if (!confirm('确定删除因子「' + nm + '」？\n\n'
      + '如果它已被策略使用，系统会拒绝删除。')) {
      return;
    }
    try {
      const r = await api('/api/factor_delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ factor_id: fid }),
      });
      if (r.errors && r.errors.length) {
        // 被策略引用：把原因完整显示出来，而不是吞掉
        alert(r.errors.join('\n'));
        return;
      }
      if (typeof toast === 'function') toast('已删除因子「' + nm + '」');
      await refreshFactors();
    } catch (e) {
      alert('删除失败：' + e.message);
    }
  }

  window.deleteCustomFactor = deleteFactor;

  let inited = false;
  window.initCustomFactor = async function () {
    if (inited) return;
    inited = true;
    try {
      meta = await api('/api/factor_ops');
    } catch (e) { meta = null; }
    renderHelp();

    const add = $('#factorAdd');
    if (add) add.onclick = () => toggleForm();
    const cancel = $('#cfCancel');
    if (cancel) cancel.onclick = () => { toggleForm(false); setStatus(''); };
    if ($('#cfPreview')) $('#cfPreview').onclick = preview;
    if ($('#cfSave')) $('#cfSave').onclick = save;
  };

  window.customFactorRefresh = refreshFactors;
})();