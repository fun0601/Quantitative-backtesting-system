/* ===================================================================
 * 图表解读 —— 纯前端本地模板（离线版）
 *
 * 背景：后端 src/core/interpret.py 在没有 API Key 时本来就会退回
 *       「本地规则模板」，界面永远有内容。但 GitHub Pages 是纯静态托管，
 *       跑不了 Python，`POST /api/interpret` 必然 404，解读框就会显示
 *       「生成失败：Unexpected token '<'」——服务器返回的 404 HTML 被
 *       当成 JSON 解析了。
 *
 * 本文件是 interpret.py 中「事实提取 + 本地判断 + 模板拼装」三段的
 * JavaScript 移植。移植而非另写，是为了让线上静态版和本地后端版
 * 说出同样的话：同一份 ctx 进来，输出的句子结构、阈值、口径完全一致。
 *
 * 与后端 LLM 版的区别只说一句：这里不调大模型，纯规则。
 * 界面底部会明确标注「本地规则解读」，不冒充 AI 生成。
 *
 * 用法：
 *   G01LocalInterpret.interpret('nav', ctx)
 *   → { text: '…', mode: 'local', offline: true }
 * =================================================================== */
(function (global) {
  'use strict';

  /* ---------------------------------------------------------- 格式化 */

  /* 宽松转数值：'NA' / null / '' / 非数字 一律返回 null。
     后端用 _f()，语义必须一致，否则「无值」会被当成 0 参与判断。 */
  function f(v) {
    if (v === null || v === undefined || v === 'NA' || v === '') return null;
    const n = Number(v);
    return isFinite(n) ? n : null;
  }

  /* 带符号百分比，对应 Python 的 "%+.2f%%" */
  function pct(v, d) {
    d = d === undefined ? 2 : d;
    const n = f(v);
    if (n === null) return 'NA';
    return (n >= 0 ? '+' : '') + (n * 100).toFixed(d) + '%';
  }

  /* 无符号数值，对应 "%.2f" */
  function num(v, d) {
    d = d === undefined ? 2 : d;
    const n = f(v);
    return n === null ? 'NA' : n.toFixed(d);
  }

  /* 取绝对值再格式化，用在已有「上涨/下跌」方向词的句子里，
     否则会出现「下跌 -25.00%」这种正负号重复。 */
  function pctAbs(v, d) {
    d = d === undefined ? 2 : d;
    const n = f(v);
    return n === null ? 'NA' : Math.abs(n * 100).toFixed(d) + '%';
  }

  /* 超额收益专用格式：用「百分点」而不是「%」。
     超额 = 策略收益 − 基准收益，是**两个收益率相减**，单位是百分点。
     直接写 -106.86% 会被读成「亏掉了 106% 的本金」——收益率不可能跌破 -100%，
     这个数字只可能来自「策略 -1.67% 对上基准 +105.19%」这种相减。
     单位写对，读者才不会以为数据出错。 */
  function pctPoint(v, d) {
    d = d === undefined ? 2 : d;
    const n = f(v);
    if (n === null) return 'NA';
    return (n >= 0 ? '+' : '') + (n * 100).toFixed(d) + ' 个百分点';
  }

  /* 参数值：整数就显示整数，避免 25.00 这种无意义的小数 */
  function fmtParam(v) {
    const n = f(v);
    if (n === null) return String(v);
    return n === Math.trunc(n) ? String(Math.trunc(n)) : String(n);
  }

  /* 参数键名 → 中文，与后端 PARAM_LABEL 保持一致 */
  const PARAM_LABEL = {
    entry_adx: '入场 ADX 阈值', exit_adx: '离场 ADX 阈值',
    entry_gap: '入场均线比值门槛', exit_gap: '离场均线比值门槛',
    period: '布林带窗口（日）', nbdev: '布林带标准差倍数',
    fast: 'MACD 快线周期（日）', slow: 'MACD 慢线周期（日）',
    oversold: 'RSI 超卖阈值', overbought: 'RSI 超买阈值',
    entry_score: '入场分数门槛', exit_score: '离场分数门槛',
    entry_ma: '入场均线', exit_ma: '离场均线',
    entry_roc: '入场动量', entry_score_gap: '入场分数差',
  };

  /* ------------------------------------------------------ 对象与基准 */

  /* 策略简称：去掉括号里的 ID。正文里反复出现 ID 太啰嗦，
     ID 只在首次出现的全名里提一次。 */
  function subjectShort(ctx) {
    const s = (ctx && ctx.subject) || {};
    const nm = String(s.name || '').trim();
    if (nm) {
      const t = nm.replace(/（[^）]*）\s*$/, '').trim();
      return t || nm;
    }
    return String(s.id || '该策略').trim();
  }

  /* 标的名称规范化：后端给的 asset 常是「510300 沪深300ETF」
     （代码在前、名称在后），直接塞进句子会读成「标的 510300 沪深300ETF」。
     A 股代码是 6 位数字，据此识别并重排成「沪深300ETF（510300）」。 */
  function normalizeAsset(a) {
    if (!a) return '';
    const m = String(a).match(/^(\d{6})\s+(.+)$/);
    return m ? m[2] + '（' + m[1] + '）' : String(a);
  }

  /* 基准名称：「买入持有（510300）」。
     asset 本身可能已带括号（「沪深300ETF（510300）」），
     直接套娃会变成「买入持有（沪深300ETF（510300））」，故先剥外层。 */
  function benchLabel(ctx) {
    const s = (ctx && ctx.subject) || {};
    let a = normalizeAsset(String(s.asset || '').trim());
    if (!a) return '买入持有';
    const m = a.match(/^[^（）]*（([^（）]+)）$/);
    if (m) a = m[1];
    return '买入持有（' + a + '）';
  }

  /* 把「本次解读针对谁」拼成一句事实行 */
  function subjectOf(ctx) {
    const s = (ctx && ctx.subject) || {};
    const name = String(s.name || '').trim();
    const sid = String(s.id || '').trim();
    const asset = normalizeAsset(String(s.asset || '').trim());
    if (!name && !sid) return { fact: '', subject: '' };
    let label;
    if (sid && name.indexOf(sid) >= 0) label = name;
    else if (sid && sid !== name) label = name ? name + '（' + sid + '）' : sid;
    else label = name;
    if (asset && label.indexOf(asset) < 0) label += '，标的 ' + asset;
    return { fact: '本次解读对象：' + label + '。', subject: label };
  }

  /* 这张图在讲什么：把固定条件、变化对象、不覆盖的范围显式写成事实。
     缺了这段，解读就只剩「策略跑赢基准」这类看不出对象的空话。 */
  function scopeFacts(ctx) {
    const out = [];
    (ctx.scope || []).forEach(function (s) {
      s = String(s || '').trim();
      if (!s) return;
      out.push(/[。；]$/.test(s) ? s : s + '。');
    });
    (ctx.caveat || []).forEach(function (s) {
      s = String(s || '').trim();
      if (!s) return;
      out.push('注意：' + (/[。；]$/.test(s) ? s : s + '。'));
    });
    return out;
  }

  /* ------------------------------------------------------ 事实提取器 */

  function factsNav(ctx) {
    const m = ctx.metrics || {};
    const main = m.main || {};
    const bench = m.bench || {};
    const start = ctx.start === undefined ? 'NA' : ctx.start;
    const end = ctx.end === undefined ? 'NA' : ctx.end;

    const s = ctx.subject || {};
    const sname = String(s.name || '').trim();
    const sid = String(s.id || '').trim();
    const asset = normalizeAsset(String(s.asset || '').trim());
    let full = sname;
    if (sid && sname.indexOf(sid) < 0 && sid !== sname) {
      full = sname ? sname + '（' + sid + '）' : sid;
    }
    const short = sname.replace(/（[^）]*）$/, '').trim() || sid || '该策略';
    const benchName = benchLabel(ctx);

    const out = [];
    if (full) out.push('本次解读的策略是 ' + full + (asset ? '，标的 ' + asset : '') + '。');

    const cr = f(main.cum_return);
    const br = f(bench.cum_return);
    out.push('评价区间 ' + start + ' 至 ' + end + '。');
    out.push(short + ' 累计收益 ' + pct(main.cum_return)
      + '，' + benchName + ' ' + pct(bench.cum_return)
      + '，超额 ' + (cr !== null && br !== null ? pct(cr - br) : 'NA') + '。');
    out.push(short + ' 年化 ' + pct(main.annual_return, 2)
      + '，' + benchName + ' 年化 ' + pct(bench.annual_return, 2) + '。');
    out.push(short + ' 最大回撤 ' + pct(main.max_drawdown)
      + '，' + benchName + ' 最大回撤 ' + pct(bench.max_drawdown) + '。');
    out.push(short + ' 夏普 ' + num(main.sharpe)
      + '，卡玛 ' + num(main.calmar)
      + '，交易 ' + (main.trade_count === undefined ? 'NA' : main.trade_count)
      + ' 笔，总成本 ' + num(main.total_cost) + ' 元。');

    if (ctx.nav_peak) {
      out.push('净值最高点出现在 ' + (ctx.nav_peak.date || 'NA')
        + '（' + Number(ctx.nav_peak.nav || 0).toFixed(4)
        + '），终点为 ' + Number(ctx.nav_last || 0).toFixed(4) + '。');
    }
    if (ctx.nav_flat_ratio !== undefined && ctx.nav_flat_ratio !== null) {
      out.push('有 ' + (ctx.nav_flat_ratio * 100).toFixed(0)
        + '% 的交易日处于空仓（净值水平不动）。');
    }
    return out;
  }

  function factsPosition(ctx) {
    const r = ctx.hold_ratio;
    if (r === undefined || r === null) return ['未统计到持仓占用的比例。'];
    const tc = ctx.trade_count === undefined ? 'NA' : ctx.trade_count;
    return [
      '整个评价期内，有 ' + (r * 100).toFixed(1) + '% 的交易日持有仓位，'
        + ((1 - r) * 100).toFixed(1) + '% 的交易日空仓。',
      '按 ' + tc + ' 笔交易计算，平均每 '
        + ((ctx.total_days || 0) / Math.max(1, ctx.trade_count || 1)).toFixed(1)
        + ' 个交易日发生一次调仓。',
    ];
  }

  function factsDrawdown(ctx) {
    const out = [];
    if (ctx.dd_max !== undefined && ctx.dd_max !== null) {
      out.push('最大回撤 ' + (ctx.dd_max * 100).toFixed(2) + '%，出现在 '
        + (ctx.dd_max_date || 'NA') + '。');
    }
    if (ctx.dd_recover_days) {
      out.push('从最深回撤恢复到前高用了约 '
        + Math.trunc(ctx.dd_recover_days) + ' 个交易日。');
    }
    if (ctx.dd_underwater_ratio !== undefined && ctx.dd_underwater_ratio !== null) {
      /* 「水下」= 净值低于此前最高点。策略空仓期净值走平，前高迟迟不被突破，
         于是水下时间占比会很高——这与「回撤幅度小」并不矛盾，但两个数字
         挨在一起容易被误读成「长期亏损」，所以这里把含义点明。 */
      out.push('有 ' + Math.trunc(ctx.dd_underwater_ratio * 100)
        + '% 的时间净值低于前高（空仓期净值走平不算新高的日子也计入其中）。');
    }
    if (ctx.dd_bench_max !== undefined && ctx.dd_bench_max !== null) {
      // 两个回撤都是负数，策略回撤较小意味着数值更大
      out.push('同期基准最大回撤 ' + (ctx.dd_bench_max * 100).toFixed(2) + '%，策略回撤'
        + ((f(ctx.dd_max) || 0) > (f(ctx.dd_bench_max) || 0) ? '小于' : '大于')
        + '基准。');
    }
    return out.length ? out : ['未取到回撤数据。'];
  }

  function factsWalkforward(ctx) {
    const nm = subjectShort(ctx);
    const pn = ctx.wf_param_names || '参数';
    const out = [];
    /* scope 里通常已经交代过「每个窗口先在训练期挑参、再到测试期验证」，
       甚至已经点了窗口数。这里只在 scope 没提到窗口数时才补这一句，
       否则会紧接着上一句再念一遍「共切出 5 个窗口」。 */
    const scopeText = (ctx.scope || []).join(' ');
    const scopeSaidFlow = scopeText.indexOf('训练期') >= 0 && scopeText.indexOf('测试期') >= 0;
    const scopeSaidCount = ctx.wf_windows
      && scopeText.indexOf(String(ctx.wf_windows) + ' 个窗口') >= 0;
    if (ctx.wf_windows && !scopeSaidCount) {
      out.push(scopeSaidFlow
        ? nm + ' 共切出 ' + ctx.wf_windows + ' 个前后相接的窗口。'
        : nm + ' 共切出 ' + ctx.wf_windows + ' 个前后相接的窗口，'
          + '每个窗口在训练期挑 ' + pn + ' 的最优值，再到紧接的测试期验证。');
    }
    if (ctx.wf_consistency !== undefined && ctx.wf_consistency !== null) {
      out.push('测试期取得正收益的窗口占 ' + (ctx.wf_consistency * 100).toFixed(0)
        + '%（' + (ctx.wf_consistency >= 0.6 ? '多数窗口有效' : '过半数窗口失效') + '）。');
    }
    if (ctx.wf_param_stable) {
      out.push('各窗口选出的 ' + pn + ' 并不固定：' + ctx.wf_param_stable + '。');
    }
    if (ctx.wf_oos_return !== undefined && ctx.wf_oos_return !== null) {
      out.push('把所有测试期拼起来的样本外净值累计 ' + pct(ctx.wf_oos_return) + '。');
    }
    /* 样本外常明显低于「同区间不换参数跑一遍」，这是滚动选参挤掉
       乐观偏差后的正常现象。不给这个参照，读者会以为策略失效。 */
    if (ctx.wf_insample !== undefined && ctx.wf_insample !== null
      && ctx.wf_oos_return !== undefined && ctx.wf_oos_return !== null) {
      const gap = ctx.wf_insample - ctx.wf_oos_return;
      out.push('参照：同区间用默认参数一次跑完的累计收益为 ' + pct(ctx.wf_insample)
        + '，与样本外相差 ' + pct(gap)
        + '，这部分差距来自「不许用未来信息挑参数」。');
    }
    return out.length ? out : ['未取到 Walk-forward 数据。'];
  }

  function factsMontecarlo(ctx) {
    const nm = subjectShort(ctx);
    const out = [];
    /* scope 往往已经把「重排几次、区块多长」讲完了（蒙特卡洛主图就是如此）。
       再复述一遍会让读者觉得同一件事说了两次，所以检测到就跳过。 */
    const scopeText = (ctx.scope || []).join(' ');
    const scopeSaidSims = ctx.mc_sims && scopeText.indexOf(String(ctx.mc_sims)) >= 0;
    if (ctx.mc_sims && !scopeSaidSims) {
      /* 区块长度可能缺失（统计表那条路径早期没传 mc_block）。
         缺了就只说重排次数，不要吐出「每次取 NA 个交易日」这种占位符。 */
      const blk = f(ctx.mc_block);
      out.push('把 ' + nm + ' 的成交记录随机重排 ' + ctx.mc_sims + ' 次'
        + (blk ? '（每次取 ' + blk + ' 个交易日的区块）' : '') + '，得到收益分布。');
    }
    if (ctx.mc_actual !== undefined && ctx.mc_actual !== null) {
      out.push(nm + ' 真实交易的累计收益为 ' + pct(ctx.mc_actual) + '。');
    }
    if (ctx.mc_pct) {
      const p = ctx.mc_pct;
      out.push('重排后的收益分位：5% 为 ' + pct(p.p5)
        + '、50% 为 ' + pct(p.p50) + '、95% 为 ' + pct(p.p95) + '。');
      if (ctx.mc_rank !== undefined && ctx.mc_rank !== null) {
        out.push('真实结果排在第 ' + Math.trunc(ctx.mc_rank * 100) + ' 百分位（'
          + (ctx.mc_rank >= 0.7 ? '高于多数重排结果，说明对交易顺序依赖较小'
            : ctx.mc_rank <= 0.3 ? '低于多数重排结果，说明收益依赖特定交易顺序'
              : '处于中位，收益对交易顺序不敏感') + '）。');
      }
    }
    return out.length ? out : ['未取到蒙特卡洛数据。'];
  }

  function factsRegime(ctx) {
    const segs = ctx.segments || [];
    if (!segs.length) return ['未取到分段数据。'];
    const ex = function (s) { return f(s.excess) === null ? 0 : f(s.excess); };
    const wins = segs.filter(function (s) { return ex(s) > 0; });
    const nm = subjectShort(ctx);
    const bl = benchLabel(ctx);

    /* 同一页挂了柱状图和下方分段表两个解读框。
       view='table' 时改成「逐段取舍」的口径：讲清跑输的段有多深、
       跑赢的段靠什么判断是否可持续，而不是把最高/最低段再念一遍。 */
    if ((ctx.view || '') === 'table') {
      const losses = segs.filter(function (s) { return ex(s) <= 0; });
      const out = ['共 ' + segs.length + ' 个半年段，' + nm + ' 跑赢 ' + wins.length
        + ' 段、跑输 ' + losses.length + ' 段，胜率 '
        + (wins.length / segs.length * 100).toFixed(0) + '%。'];
      if (losses.length) {
        const worst = losses.slice().sort(function (a, b) {
          return ex(a) - ex(b);
        })[0];
        out.push('跑输最深的 ' + (worst.range || 'NA') + ' 半年段超额 '
          + pctPoint(worst.excess) + '，策略当期收益 ' + pct(worst.strategy)
          + '，同期' + bl + ' ' + pct(worst.benchmark) + '。');
      }
      // 连续跑输/跑赢的分布，比单看总数更能看出稳定性
      let run = 0, maxRun = 0;
      segs.forEach(function (s) {
        if (ex(s) > 0) { run += 1; maxRun = Math.max(maxRun, run); } else run = 0;
      });
      out.push('最长连续跑赢 ' + maxRun + ' 个半年段。');
      out.push('判断稳定性要看的是这些段是否集中在某一种行情里，'
        + '而不是总胜率本身——单看胜率会掩盖「只在牛市有效」这类问题。');
      return out;
    }

    const out = ['共 ' + segs.length + ' 个半年段，' + nm + ' 跑赢 ' + bl + ' 的有 '
      + wins.length + ' 段、跑输 ' + (segs.length - wins.length) + ' 段。'];
    const best = segs.reduce(function (a, b) { return ex(b) > ex(a) ? b : a; });
    const worst = segs.reduce(function (a, b) { return ex(b) < ex(a) ? b : a; });
    out.push('超额最高的是 ' + (best.range || 'NA') + ' 这半年：' + nm + ' '
      + pct(best.strategy) + '、' + bl + ' ' + pct(best.benchmark)
      + '、超额 ' + pctPoint(best.excess) + '。');
    out.push('超额最低的是 ' + (worst.range || 'NA') + ' 这半年：' + nm + ' '
      + pct(worst.strategy) + '、' + bl + ' ' + pct(worst.benchmark)
      + '、超额 ' + pctPoint(worst.excess) + '。');
    return out;
  }

  function factsIc(ctx) {
    const factors = ctx.factors || [];
    if (!factors.length) return ['未取到因子 IC 数据。'];
    /* 同一页挂了两个解读框（IC 柱状图 + 下方因子表）。若喂完全相同的事实，
       两段文字会几乎一样。按 view 分工：chart 讲排序与形态，table 讲筛选与取舍。 */
    if ((ctx.view || '') === 'table') return icScreeningFacts(ctx, factors);

    const sig = factors.filter(function (x) { return Math.abs(f(x.t) || 0) >= 2; });
    const pos = factors.filter(function (x) { return (f(x.ic) || 0) > 0; });
    const out = ['共 ' + factors.length + ' 个因子，|t|≥2（统计显著）的有 ' + sig.length
      + ' 个，IC 为正（因子值高则后续易涨）的有 ' + pos.length + ' 个。'];

    // 1) 强弱榜：IC 有方向，负 IC 也是有效信息（可反向用），故按绝对值排
    const ranked = factors.slice().sort(function (a, b) {
      return Math.abs(f(b.ic) || 0) - Math.abs(f(a.ic) || 0);
    });
    const head = ranked.slice(0, 3);
    out.push('IC 绝对值最高的三个依次是：' + head.map(function (h) {
      return h.name + ' ' + num(h.ic, 3) + '（t=' + num(h.t, 1) + '）';
    }).join('、') + '。');

    const negTop = head.filter(function (h) { return (f(h.ic) || 0) < 0; });
    if (negTop.length) {
      out.push(negTop.map(function (h) { return h.name; }).join('、')
        + ' 的 IC 为负，说明因子值越高后续收益越低，若要使用需反向理解（高位看跌）。');
    }

    // 2) 稳定性：ICIR 与正 IC 占比，这是「能不能用」的关键
    const stable = factors.filter(function (x) {
      return f(x.icir) !== null && (f(x.icir) || 0) >= 0.5
        && Math.abs(f(x.t) || 0) >= 2;
    });
    if (stable.length) {
      const srt = stable.slice().sort(function (a, b) {
        return (f(b.icir) || 0) - (f(a.icir) || 0);
      });
      out.push('按 ICIR（IC 均值除以 IC 标准差，衡量稳定性）看，'
        + 'ICIR≥0.5 且显著的因子有 ' + stable.length + ' 个：'
        + srt.map(function (x) { return x.name + '（ICIR ' + num(x.icir, 2) + '）'; }).join('、')
        + '。ICIR 越高说明该因子的方向越少反复，实战中比单看 IC 高低更可靠。');
    }
    const weak = factors.filter(function (x) {
      return f(x.icir) !== null && Math.abs(f(x.t) || 0) >= 2 && (f(x.icir) || 0) < 0.3;
    });
    if (weak.length) {
      out.push(weak.slice(0, 3).map(function (x) { return x.name; }).join('、')
        + ' 虽然 t 值显著，但 ICIR 不足 0.3，说明 IC 在正负之间来回摆，单独依赖它风险较大。');
    }

    // 3) 分层梯度：单调性比 IC 数值更直观
    const mono = factors.filter(function (x) { return x.monotonic === true; });
    if (mono.length) {
      const mst = mono.slice().sort(function (a, b) {
        return Math.abs(f(b.spread) || 0) - Math.abs(f(a.spread) || 0);
      })[0];
      out.push('分层收益呈完全单调的因子有 ' + mono.length + ' 个，其中梯度最陡的是 '
        + mst.name + '，因子值最低组与最高组的后续收益相差 '
        + pct(mst.spread, 3) + '。');
    } else {
      out.push('没有任何因子的 5 组分层收益呈现完全单调，'
        + '说明这些因子与后续收益的关系都不是简单线性，按单一阈值使用会比按连续打分更难奏效。');
    }

    /* 4) 时效性：IC 在变强还是变弱。
       只讨论本身在全样本已显著的因子，否则会出现「本来就无效的因子正在衰减」
       这种无意义结论；同时要求前后半段符号一致——符号翻转属于「方向变了」，
       与「变弱」不是一回事，混在一起说会误导。 */
    const driftOk = function (x) {
      if (Math.abs(f(x.t) || 0) < 2) return false;
      const d = f(x.ic_drift), a = f(x.ic_first), b = f(x.ic_second);
      if (d === null || a === null || b === null) return false;
      if (Math.abs(d) < 0.05) return false;
      return (a > 0) === (b > 0);
    };
    const fading = factors.filter(function (x) {
      return driftOk(x) && (f(x.ic_drift) || 0) < 0;
    });
    const rising = factors.filter(function (x) {
      return driftOk(x) && (f(x.ic_drift) || 0) > 0;
    });
    if (fading.length) {
      const f0 = fading.slice().sort(function (a, b) {
        return (f(a.ic_drift) || 0) - (f(b.ic_drift) || 0);
      })[0];
      out.push('把 IC 序列切成前后两段，' + f0.name + ' 的有效性在减弱：前半段 IC 均值 '
        + num(f0.ic_first, 3) + '，后半段降到 ' + num(f0.ic_second, 3)
        + '，方向未变但幅度明显收窄。');
    }
    if (rising.length) {
      const r0 = rising.slice().sort(function (a, b) {
        return (f(b.ic_drift) || 0) - (f(a.ic_drift) || 0);
      })[0];
      out.push(r0.name + ' 则相反，IC 均值从前半段 ' + num(r0.ic_first, 3)
        + ' 升到后半段 ' + num(r0.ic_second, 3) + '，近期在增强。');
    }

    // 5) 完全无效的因子，别让读者以为它们还有用
    const dead = factors.filter(function (x) { return Math.abs(f(x.t) || 0) < 2; });
    if (dead.length) {
      out.push(dead.slice(0, 3).map(function (x) { return x.name; }).join('、')
        + ' 的 |t| 不足 2，在这段样本里与后续收益没有可靠关系，可视为无效因子。');
    }

    if (ctx.window) {
      const cnt = Math.trunc(f((factors[0] || {}).n) || 0);
      out.push('以上 IC 用过去 ' + ctx.window + ' 日的因子值与未来 '
        + (ctx.forward === undefined ? 'NA' : ctx.forward) + ' 日收益计算'
        + (cnt ? '，共 ' + cnt + ' 次滚动观测' : '') + '。');
    }
    out.push('这一步是纯统计检验（因子值与未来收益的秩相关），'
      + '不涉及任何策略的买卖规则或收益表现。');
    return out;
  }

  /* 因子表专用事实：按「能不能用」的标准做交叉筛选。
     与 IC 柱状图的分工不同——那边看排序和柱子形态，这边回答
     「表里哪几行值得留下、每一列该怎么读」。 */
  function icScreeningFacts(ctx, factors) {
    const out = [];
    const n = factors.length;
    const okT = function (x) { return Math.abs(f(x.t) || 0) >= 2; };
    const okIcir = function (x) { return f(x.icir) !== null && (f(x.icir) || 0) >= 0.5; };
    const names = function (arr) { return arr.map(function (x) { return x.name; }).join('、'); };

    const passAll = factors.filter(function (x) {
      return okT(x) && okIcir(x) && x.monotonic === true;
    });
    const passTwo = factors.filter(function (x) { return okT(x) && okIcir(x); });
    const onlySig = factors.filter(function (x) { return okT(x) && !okIcir(x); });
    const dead = factors.filter(function (x) { return !okT(x); });

    out.push('按「三项都达标」（|t|≥2、ICIR≥0.5、分层单调）筛，' + n + ' 个因子里只有 '
      + passAll.length + ' 个全过：' + (passAll.length ? names(passAll) : '无') + '。');
    out.push('放宽到「显著且 ICIR≥0.5」有 ' + passTwo.length + ' 个：'
      + passTwo.map(function (x) { return x.name + '（ICIR ' + num(x.icir, 2) + '）'; }).join('、')
      + '，这些是表里可以优先保留的行。');
    if (onlySig.length) {
      out.push(names(onlySig) + ' 显著但 ICIR 偏低，意味着 IC 的方向反复，'
        + '表里它们的 t 值有星号却不该据此加重权重。');
    }
    if (dead.length) {
      out.push(names(dead) + ' 连显著性都没过，表里这几行可以直接排除。');
    }

    out.push('读这张表要同时看四列：IC 均值给方向与强度，IC 标准差和 ICIR 一起看稳定性'
      + '（ICIR = IC 均值 / IC 标准差），正 IC 占比看方向有多一致，'
      + '分层单调与首尾组差看的是能否直接转成交易信号。');

    if (passTwo.length) {
      const topIc = factors.slice().sort(function (a, b) {
        return Math.abs(f(b.ic) || 0) - Math.abs(f(a.ic) || 0);
      })[0];
      if (passTwo.indexOf(topIc) < 0) {
        out.push('注意 ' + topIc.name + ' 的 IC 绝对值最大，但稳定性或单调性不达标，'
          + '只看 IC 均值这一列会误判。');
      }
    }
    out.push('这张表衡量的是因子与后续收益的单调相关性，是纯统计检验，'
      + '不涉及任何策略的买卖规则或收益表现。');
    return out;
  }

  function factsLayer(ctx) {
    const layers = ctx.layers || [];
    if (!layers.length) return ['未取到分层数据。'];
    const vals = layers.map(function (l) { return f(l.ret) === null ? 0 : f(l.ret); });
    let monoUp = true, monoDown = true;
    for (let i = 0; i < vals.length - 1; i++) {
      if (vals[i] > vals[i + 1]) monoUp = false;
      if (vals[i] < vals[i + 1]) monoDown = false;
    }
    const fname = ctx.factor_name === undefined ? 'NA' : ctx.factor_name;
    const fid = ctx.factor_id || '';
    const out = [];
    out.push('因子 ' + fname + (fid ? '（' + fid + '）' : '') + ' 按取值从低到高分 5 组，'
      + '各组后续 ' + (ctx.forward === undefined ? 'NA' : ctx.forward) + ' 日平均收益依次为：'
      + vals.map(function (v) { return pct(v); }).join('、') + '。');
    out.push('第 1 组（因子值最低）' + pct(vals[0])
      + '，第 5 组（最高）' + (vals.length >= 2 ? pct(vals[vals.length - 1]) : 'NA')
      + '，首尾差 ' + (vals.length >= 2 ? pct(vals[vals.length - 1] - vals[0]) : 'NA') + '。');
    out.push('5 组收益' + ((monoUp || monoDown) ? '完全' : '不') + '单调'
      + (monoUp ? '（因子值越高、后续收益越高）'
        : monoDown ? '（因子值越高、后续收益越低，属反向因子）'
          : '，说明该因子与后续收益不是简单的线性关系') + '。');
    out.push('这是单因子的分组统计，不涉及任何策略如何买卖，'
      + '也不等于按该因子单独交易就能获得该收益。');
    return out;
  }

  function factsCorr(ctx) {
    const pairs = ctx.high_pairs || [];
    const n = ctx.n_factors;
    const head = n ? '共 ' + n + ' 个因子两两配对，共 ' + (n * (n - 1) / 2) + ' 组。' : '';
    if (!pairs.length) {
      const a = head ? [head] : [];
      return a.concat(['没有任何一对因子的 |r| 超过 0.8，说明这些因子各自衡量不同维度的信息，'
        + '不存在重复计算。']);
    }
    /* 正相关是「同向重叠」，负相关是「反向重叠」——信息同样冗余
       （一个近似是另一个的取负），但说成「讲同一件事」会让读者误以为方向一致。 */
    const pos = pairs.filter(function (p) { return (f(p.r) || 0) > 0; });
    const neg = pairs.filter(function (p) { return (f(p.r) || 0) < 0; });
    const out = (head ? [head] : []).concat([
      '有 ' + pairs.length + ' 对因子的 |r| 超过 0.8，信息高度重叠（其中 '
        + pos.length + ' 对正相关、' + neg.length + ' 对负相关）。',
    ]);
    // 按相关强度排序取前 5，避免恰好前几条都围绕同一个因子打转
    const strongest = pairs.slice().sort(function (a, b) {
      return Math.abs(f(b.r) || 0) - Math.abs(f(a.r) || 0);
    });
    strongest.slice(0, 5).forEach(function (p) {
      const r = f(p.r) || 0;
      let note;
      if (Math.abs(r) > 0.95) note = '，几乎是同一个指标';
      else if (r > 0) note = '，同向重叠';
      else note = '，反向重叠（一个近似是另一个取负号）';
      out.push(p.a + ' 与 ' + p.b + ' 的相关系数 ' + num(r, 2) + note + '。');
    });
    if (pairs.length > 5) out.push('另有 ' + (pairs.length - 5) + ' 对未逐一列出。');

    // 卷入次数最多的因子：一次说清「谁最纠缠」，比逐对罗列更好判断该砍谁
    const deg = {};
    pairs.forEach(function (p) {
      ['a', 'b'].forEach(function (k) {
        const v = p[k];
        if (v) deg[v] = (deg[v] || 0) + 1;
      });
    });
    const keys = Object.keys(deg);
    if (keys.length) {
      let worst = keys[0];
      keys.forEach(function (k) { if (deg[k] > deg[worst]) worst = k; });
      out.push(worst + ' 卷入 ' + deg[worst] + ' 对冗余，是纠缠最严重的因子。');
      const heavy = keys.filter(function (k) { return deg[k] >= 3; });
      /* 不能说「这几个几乎两两相关」——它们是通过共同的高相关因子串起来的，
         集合内部未必两两相关（例如 A~B 与 A~C 强，B~C 可能很弱）。 */
      if (heavy.length >= 3) {
        out.push(heavy.join('、') + ' 这 ' + heavy.length + ' 个因子都卷入至少 3 对冗余，'
          + '彼此通过共同因子串联，合起来实际提供的独立方向明显少于 '
          + heavy.length + ' 个。');
      }
    }

    // 明确「不相关 ≠ 有用」，避免读者把低相关误读成好因子
    out.push('相关性低只说明这些因子彼此不重复，不代表每个都有预测力；'
      + '本图不涉及收益与策略表现，因子是否有效要看 IC 与分层结果。');
    return out;
  }

  function factsMulti(ctx) {
    const rows = ctx.rows || [];
    if (!rows.length) return ['未取到多标的数据。'];
    const ok = rows.filter(function (r) { return r.excess !== undefined && r.excess !== null; });
    if (!ok.length) {
      const errs = rows.filter(function (r) { return r.error; })
        .map(function (r) { return r.asset + '：' + r.error; });
      return ['本次未得到有效结果，' + (errs.length ? errs.join('；') : '所有标的均未产生交易。')];
    }
    const pool = ok.filter(function (r) { return r.role === 'asset_pool'; });
    const checks = ok.filter(function (r) { return r.role !== 'asset_pool'; });
    const wins = checks.filter(function (r) { return f(r.excess) > 0; });
    const losses = checks.filter(function (r) { return f(r.excess) <= 0; });
    const nm = subjectShort(ctx);
    const per = ctx.period || {};

    /* scope 里通常已经写明「把 X 这一套规则搬到 N 只标的、区间 A~B」。
       若判断句再复述一遍策略名和区间，开头会连着两句同样的信息。
       检测到 scope 已交代，就把开头压成一句短的。 */
    const scopeText = (ctx.scope || []).join(' ');
    const scopeSaidSubject = scopeText.indexOf(nm.replace(/（[^）]*）/g, '')) >= 0
      && (per.start ? scopeText.indexOf(per.start) >= 0 : false);
    let head;
    if (scopeSaidSubject) {
      /* scope 已把「策略+标的数+区间」说全了，这里再单独起一句交代就纯属重复。
         直接进结果：先说跑赢几只，再列逐只数字。 */
      head = '';
    } else {
      head = '本图检验的策略是 ' + nm;
      head += per.start ? '，区间 ' + per.start + ' 至 ' + per.end + '。' : '。';
      head += '同一套规则逐一跑 ' + ok.length + ' 只标的。';
    }
    const out = head ? [head] : [];

    if (pool.length) {
      const p = pool[0];
      out.push('资产池 ' + p.asset + ' ' + (p.name || '') + ' 超额 ' + pctPoint(p.excess)
        + '（策略收益 ' + pct(p.cum_return) + '，买入持有 ' + pct(p.benchmark_return) + '）。');
    } else {
      out.push('本次结果里没有资产池标的，只列出了检验样本。');
    }

    if (checks.length) {
      out.push('其余 ' + checks.length + ' 只检验样本中 ' + wins.length + ' 只跑赢、'
        + losses.length + ' 只跑输。');
      out.push('逐只超额：' + checks.map(function (r) {
        return r.name + '（' + r.category + '）' + pctPoint(r.excess);
      }).join('；') + '。');

      const worst = checks.slice().sort(function (a, b) {
        return f(a.excess) - f(b.excess);
      })[0];
      if (f(worst.excess) <= 0) {
        // 跑输的归因按实际数字判断，不预设结论
        const br = f(worst.benchmark_return);
        const tc = worst.trade_count;
        let why;
        if (br !== null && br > 1) {
          /* 基准翻倍以上的行情：策略在这类单边急涨里最容易吃亏。
             超额是相减得到的百分点差，所以可能超过 -100 个百分点，
             这跟「亏损超过本金」完全是两回事，前面已用「百分点」标清单位。 */
          why = '该标的样本期内上涨 ' + pctAbs(br) + '（买入持有几乎翻倍），'
            + '策略按趋势规则反复进出，反而错过了主升浪的大部分涨幅。';
        } else if (br !== null && br > 0.2) {
          why = '该标的样本期内上涨 ' + pctAbs(br) + '，策略的离场规则让它空仓错过了部分涨幅。';
        } else if (tc !== undefined && tc !== null && Number(tc) <= 3) {
          why = '策略在该标的上只成交 ' + tc + ' 次，说明入场条件几乎没被触发，规则并未真正生效。';
        } else if (br !== null && br < 0) {
          why = '该标的样本期内下跌 ' + pctAbs(br) + '，策略虽减少了损失，'
            + '但仍未跑赢一路持有的基准。';
        } else {
          why = '策略在该标的上未能取得正向超额。';
        }
        out.push('最差的是 ' + worst.name + '（' + worst.category + '），超额 '
          + pctPoint(worst.excess) + '，' + why);
      }
    }
    return out;
  }

  function factsOptheat(ctx) {
    const b = ctx.best || {};
    const xl = ctx.x_label || ctx.x_param || '横轴参数';
    const yl = ctx.y_label || ctx.y_param || '纵轴参数';
    const out = [];
    // 网格规模已由 scope 说明，这里只补「最优在哪、差距多大」
    if (b.params) {
      const named = Object.keys(b.params).map(function (k) {
        return (PARAM_LABEL[k] || k) + '=' + fmtParam(b.params[k]);
      });
      out.push('夏普最高的组合是 ' + named.join('、') + '。');
    }
    if (b.metrics) {
      out.push('该组合夏普 ' + num(b.metrics.sharpe)
        + '、累计收益 ' + pct(b.metrics.cum_return)
        + '、最大回撤 ' + pct(b.metrics.max_drawdown)
        + '、交易 ' + (b.metrics.trade_count === undefined ? 'NA' : b.metrics.trade_count)
        + ' 笔。');
    }
    if (ctx.sharpe_range) {
      const lo = ctx.sharpe_range[0], hi = ctx.sharpe_range[1];
      out.push('整个网格的夏普从 ' + num(lo) + ' 到 ' + num(hi)
        + '，极差 ' + num(hi - lo) + '。');
    }
    if (ctx.best_is_edge) {
      out.push('注意：最优点落在网格边缘（' + xl + ' 或 ' + yl
        + ' 的边界值），真实最优可能在此扫描范围之外，需扩大区间再确认。');
    }
    return out.length ? out : ['未取到参数网格数据。'];
  }

  function factsMetrics(ctx) {
    const m = ctx.metrics || {};
    const main = m.main || {};
    const bench = m.bench || {};
    const keys = [
      ['cum_return', '累计收益'], ['annual_return', '年化收益'],
      ['max_drawdown', '最大回撤'], ['annual_vol', '年化波动'],
      ['sharpe', '夏普'], ['calmar', '卡玛'], ['sortino', '索提诺'],
      ['win_rate', '胜率'], ['turnover', '换手'],
      ['trade_count', '交易笔数'], ['total_cost', '总成本'],
    ];
    const PCT_KEYS = ['cum_return', 'annual_return', 'max_drawdown', 'annual_vol',
      'win_rate', 'turnover'];
    /* 计数类指标：必须显示成整数，写成「交易笔数 37.00」不像话 */
    const INT_KEYS = ['trade_count'];
    const out = [];
    // 指标表也点名策略：若每行都写「策略」「基准」，读者不知道说的是谁
    const nm = subjectShort(ctx);
    const benchName = benchLabel(ctx);

    /* 数值格式化：
       - 收益类带正负号（+16.12% / -18.24%），方向本身就是信息
       - 波动、换手是「大小」而非「盈亏」，不该带正号
         （「年化波动 +10.23%」读起来像是赚了 10%）
       - 计数显示整数；无值统一显示「无」而不是裸的 NA */
    function fmtCell(k, v) {
      const n = f(v);
      if (n === null) return null;              // 交给调用方决定怎么说
      if (INT_KEYS.indexOf(k) >= 0) return String(Math.round(n));
      if (k === 'annual_vol' || k === 'turnover') {
        return (n * 100).toFixed(2) + '%';
      }
      if (PCT_KEYS.indexOf(k) >= 0) return pct(v);
      return num(v);
    }

    keys.forEach(function (pair) {
      const k = pair[0], label = pair[1];
      const a = main[k], b = bench[k];
      if ((a === undefined || a === null) && (b === undefined || b === null)) return;
      const ca = fmtCell(k, a), cb = fmtCell(k, b);
      /* 一边有值一边没有（典型是基准从不交易，胜率/换手算不出来）时，
         写成「基准无」而不是「基准 NA」——NA 是程序里的空值标记，
         不该出现在给人读的句子里。 */
      const sa = ca === null ? '无' : ca;
      const sb = cb === null ? '无' : cb;
      out.push(label + '：' + nm + ' ' + sa + '，' + benchName + ' ' + sb + '。');
    });
    const cost = f(main.total_cost);
    const equity = f(main.final_equity);
    if (cost && equity) {
      out.push('总成本占期末权益的 ' + (cost / equity * 100).toFixed(2) + '%。');
    }
    return out.length ? out : ['未取到指标数据。'];
  }

  const FACTS = {
    nav: factsNav,
    position: factsPosition,
    drawdown: factsDrawdown,
    walkforward: factsWalkforward,
    montecarlo: factsMontecarlo,
    regime: factsRegime,
    ic: factsIc,
    layer: factsLayer,
    corr: factsCorr,
    multi: factsMulti,
    optheat: factsOptheat,
    metrics: factsMetrics,
    // mc_stats：蒙特卡洛下方统计表，与 montecarlo 共用提取器
    mc_stats: factsMontecarlo,
  };

  /* ------------------------------------------------------ 本地判断句 */

  function judgeNav(ctx) {
    const m = ctx.metrics || {};
    const a = f((m.main || {}).cum_return);
    const b = f((m.bench || {}).cum_return);
    if (a === null || b === null) return '';
    const gap = a - b;
    const nm = subjectShort(ctx);
    let head;
    if (gap > 0.05) head = nm + '明显跑赢买入持有，';
    else if (gap > 0) head = nm + '小幅跑赢买入持有，';
    else if (gap > -0.05) head = nm + '与买入持有基本持平，';
    else head = nm + '跑输买入持有，';

    // 回撤对比才是关键
    const md = f((m.main || {}).max_drawdown);
    const bd = f((m.bench || {}).max_drawdown);
    let tail = '';
    if (md !== null && bd !== null) {
      tail = md > bd
        ? '回撤从基准的 ' + (bd * 100).toFixed(1) + '% 降到 ' + (md * 100).toFixed(1)
          + '%，这是收益之外更重要的一点。'
        : '但回撤并未优于基准（' + nm + ' ' + (md * 100).toFixed(1)
          + '%，基准 ' + (bd * 100).toFixed(1) + '%）。';
    }
    return head + tail;
  }

  function judgePosition(ctx) {
    const r = f(ctx.hold_ratio);
    if (r === null) return '';
    if (r < 0.15) return '绝大多数时间空仓，';
    if (r < 0.35) return '大部分时间空仓，只在少数时段持仓，';
    if (r < 0.65) return '约一半时间持仓，';
    if (r < 0.85) return '大部分时间持仓，';
    return '几乎全程持仓，';
  }

  function judgeDrawdown(ctx) {
    const md = f(ctx.dd_max);
    const bd = f(ctx.dd_bench_max);
    if (md === null) return '';
    if (bd !== null && Math.abs(md) < Math.abs(bd) * 0.7) return '回撤控制明显好于基准，';
    if (bd !== null && Math.abs(md) > Math.abs(bd)) return '回撤比基准还深，这是需要警惕的地方，';
    return '';
  }

  function judgeWf(ctx) {
    const c = f(ctx.wf_consistency);
    if (c === null) return '';
    if (c >= 0.75) return '样本外多数窗口为正，参数选择较稳定，';
    if (c >= 0.5) return '样本外胜负参半，参数稳定性一般，';
    return '样本外多数窗口为负，说明最优参数不稳定，实盘效果可能明显打折，';
  }

  function judgeMc(ctx) {
    const r = f(ctx.mc_rank);
    if (r === null) return '';
    if (r >= 0.8) return '真实结果位于分布高位，表现好于大多数随机重排，';
    if (r >= 0.4) return '真实结果处于分布中部，与随机重排差异不大，';
    return '真实结果位于分布低位，说明收益很大程度来自运气而非策略本身，';
  }

  function judgeRegime(ctx) {
    const segs = ctx.segments || [];
    if (!segs.length) return '';
    const wins = segs.filter(function (s) { return (f(s.excess) || 0) > 0; }).length;
    if (wins === segs.length) return '每个半年段都跑赢，稳定性很好，';
    if (wins >= segs.length / 2) return '多数半年段跑赢，但并非全胜，';
    return '多数半年段跑输，策略在部分行情下明显失效，';
  }

  function judgeIc(ctx) {
    const fs = ctx.factors || [];
    if (!fs.length) return '';
    const n = fs.length;
    const sig = fs.filter(function (x) { return Math.abs(f(x.t) || 0) >= 2; }).length;
    const pos = fs.filter(function (x) { return (f(x.ic) || 0) > 0; }).length;
    /* 把「几个显著、几个为正」一起说掉，事实列表里那句汇总就跳过，
       否则同一个计数会在相邻两句里各出现一次。 */
    const cnt = n + ' 个因子里 |t|≥2 的显著因子 ' + sig + ' 个、IC 为正的 ' + pos + ' 个。';
    if (sig === 0) return cnt + '没有因子的 t 值达到 2，统计上都不显著，';
    if (sig >= n * 0.7) return cnt + '整体有效性较强，';
    return cnt + '需谨慎使用其余因子，';
  }

  function judgeLayer(ctx) {
    const layers = ctx.layers || [];
    if (layers.length < 2) return '';
    const vals = layers.map(function (l) { return f(l.ret) === null ? 0 : f(l.ret); });
    let up = true, down = true;
    for (let i = 0; i < vals.length - 1; i++) {
      if (vals[i] > vals[i + 1]) up = false;
      if (vals[i] < vals[i + 1]) down = false;
    }
    if (up) return '分层收益单调递增，因子值越高后续收益越好，区分度清晰，';
    if (down) return '分层收益单调递减，因子呈反向指示，可考虑反向使用，';
    return '分层收益不单调，因子区分度有限，';
  }

  function judgeCorr(ctx) {
    const pairs = ctx.high_pairs || [];
    if (!pairs.length) return '因子之间没有严重冗余，';
    return '存在 ' + pairs.length + ' 对高相关因子，同时使用不增加信息量，';
  }

  function judgeMulti(ctx) {
    const rows = ctx.rows || [];
    const ok = rows.filter(function (r) { return r.excess !== undefined && r.excess !== null; });
    const checks = ok.filter(function (r) { return r.role !== 'asset_pool'; });
    if (!checks.length) return '';
    const wins = checks.filter(function (r) { return f(r.excess) > 0; }).length;
    const n = checks.length;
    /* 这句跟在本图检验的策略之后，策略已在上一点名，
       这里直接给结论；句末用句号收尾，避免两个短句被逗号串成一句。 */
    if (wins === n) return n + ' 只检验样本全部跑赢，结论有一定普适性。';
    if (wins >= n * 0.6) return n + ' 只检验样本中 ' + wins + ' 只跑赢，多数成立但存在反例。';
    return n + ' 只检验样本中只有 ' + wins + ' 只跑赢，不具备普适性。';
  }

  function judgeOpt(ctx) {
    if (ctx.best_is_edge) return '最优点落在网格边缘，说明真正的最优可能不在扫描范围内，';
    return '';
  }

  function judgeMetrics(ctx) {
    const m = ctx.metrics || {};
    const main = m.main || {};
    const bench = m.bench || {};
    const parts = [];
    const nm = subjectShort(ctx);
    const a = f(main.cum_return), b = f(bench.cum_return);
    const md = f(main.max_drawdown), bd = f(bench.max_drawdown);
    if (a !== null && b !== null) {
      parts.push(nm + ' 收益端' + (a > b ? '跑赢' : a < b ? '跑输' : '持平') + '买入持有');
    }
    if (md !== null && bd !== null) {
      parts.push('回撤' + (Math.abs(md) < Math.abs(bd) ? '小于'
        : Math.abs(md) > Math.abs(bd) ? '大于' : '等于') + '买入持有');
    }
    const sh = f(main.sharpe);
    if (sh !== null) {
      parts.push('夏普 ' + sh.toFixed(2) + '，'
        + (sh >= 0.5 ? '风险调整后收益尚可' : sh >= 0 ? '风险调整后收益偏低'
          : '为负，承担风险却亏损'));
    }
    const cost = f(main.total_cost);
    const equity = f(main.final_equity);
    if (cost && equity) {
      const r = cost / equity * 100;
      // 参考：4 年累计成本占权益 2% 左右属正常，5% 以上偏重
      parts.push('成本占权益 ' + r.toFixed(2) + '%，'
        + (r < 1.5 ? '负担较轻' : r < 3 ? '属正常范围' : '偏高，需关注交易频率'));
    }
    return parts.length ? parts.join('；') + '。' : '';
  }

  const JUDGE = {
    nav: judgeNav,
    position: judgePosition,
    drawdown: judgeDrawdown,
    walkforward: judgeWf,
    montecarlo: judgeMc,
    regime: judgeRegime,
    ic: judgeIc,
    layer: judgeLayer,
    corr: judgeCorr,
    multi: judgeMulti,
    optheat: judgeOpt,
    metrics: judgeMetrics,
  };

  /* ------------------------------------------------------ 模板拼装 */

  /* 各图表在判断句里已经讲过的数字，事实列表里就不再重复。
     这里的键是「事实句」整句，而不是零散词——
     后端曾用 "个因子中" 这类片段做匹配，结果把整条 IC 汇总句一起吞掉，
     连「几个显著、几个为正」都说不出来了。按整句匹配才不会误伤。 */
  const SKIP = {
    nav: ['最大回撤'],
    drawdown: ['最大回撤'],
    regime: ['共 '],
    // 「共 N 个因子，|t|≥2 …」这句的计数已并进 judgeIc 的判断句，跳过避免重复
    ic: ['共 '],
    corr: ['发现'],
    multi: ['只检验样本中'],
  };

  function isIntro(t) {
    return t.indexOf('本次解读对象') === 0 || t.indexOf('本次解读的策略') === 0
      || t.indexOf('本图检验的策略是') === 0;
  }

  function localTemplate(chartKey, ctx, facts) {
    const judgeFn = JUDGE[chartKey];
    const lead = judgeFn ? (judgeFn(ctx) || '') : '';
    const skipKeys = SKIP[chartKey] || [];

    /* 对象说明统一提到最前，判断句紧跟其后。否则会变成
       「2 只检验样本中只有 1 只跑赢…本图检验的策略是 X」这种先结论后交代对象的
       倒装，读者一开始不知道在说谁。 */
    const objs = facts.filter(isIntro);
    const others = facts.filter(function (t) {
      if (isIntro(t)) return false;
      return !skipKeys.some(function (s) { return t.indexOf(s) >= 0; });
    }).join('');
    const head = (objs.length && (lead || others)) ? objs[0] : '';

    /* 判断句多是以逗号收尾的半句（「样本外多数窗口为负，…实盘效果可能打折，」），
       本来就该直接接数字。但如果后面接的是 scope 这种独立完整句，
       直接粘起来会变成「…实盘效果可能明显打折，本图对 X 的成交记录做 400 次重排」
       这种一句到底的流水句。以逗号收尾又碰上独立句时，把逗号升级成句号。 */
    let bridge = lead;
    if (bridge && /[，,]$/.test(bridge) && others) {
      const nextIsClause = /^(本图|本表|图上|这张|本次|注意：)/.test(others);
      if (nextIsClause) bridge = bridge.replace(/[，,]$/, '。');
    }
    return (head + bridge + others).trim();
  }

  /* 清理中文排版：去掉中文字符之间多余的空格。
     事实里为了分隔字段常用空格，直接拼进正文会出现
     「布林带带宽 的 IC」这种中文中间夹空格的写法。
     英文与数字之间的空格要保留（「IC 为 0.169」「t=14.6」）。 */
  function tidy(text) {
    if (!text) return text;
    const CJK = '\\u4e00-\\u9fff\\u3000-\\u303f\\uff00-\\uffef';
    text = text.replace(new RegExp('([' + CJK + '])\\s+(?=[' + CJK + '])', 'g'), '$1');
    text = text.replace(new RegExp('([' + CJK + '])\\s+(?=[A-Za-z0-9])', 'g'), '$1 ');
    text = text.replace(new RegExp('([A-Za-z0-9])\\s+(?=[' + CJK + '])', 'g'), '$1 ');
    text = text.replace(/[ \t]{2,}/g, ' ');
    return text.trim();
  }

  /* ---------------------------------------------------------- 入口 */

  function interpret(chartKey, ctx) {
    ctx = ctx || {};
    const ext = FACTS[chartKey];
    if (!ext) {
      return { text: '未知图表类型：' + chartKey, mode: 'local', error: 'unsupported_chart' };
    }
    let facts;
    try {
      facts = ext(ctx);
    } catch (e) {
      return { text: '数据不足以生成解读（' + e.message + '）', mode: 'local', error: 'extract_failed' };
    }

    /* 数据不足时（facts 只有一句「未取到…」）不要把对象行硬插到前面，
       否则会读出「本次解读对象：xxx。未取到回撤数据。」这种别扭句子。 */
    const subj = subjectOf(ctx);
    const hasContent = facts.some(function (t) {
      return t.indexOf('未取到') !== 0 && t.indexOf('未统计') !== 0;
    });
    if (hasContent) {
      // 顺序：先交代这张图讲什么（scope），再说对象是谁，最后才是数字
      const pre = scopeFacts(ctx);
      if (subj.fact && !facts.some(function (t) {
        return t.indexOf('本次解读的对象') === 0 || t.indexOf('本次解读的策略') === 0;
      })) {
        /* scope 里若已完整交代了策略与标的，就不再单独加对象行，
           否则同一句话会出现两遍。用策略简称判断，容忍写法差异。 */
        const said = pre.join(' ') + ' ' + facts.join(' ');
        const core = String(subj.subject || '').replace(/（[^）]*）/g, '').split('，')[0].trim();
        const dup = !!core && said.indexOf(core) >= 0;
        if (!dup) pre.push(subj.fact);
      }
      if (pre.length) facts = pre.concat(facts);
    }

    return { text: tidy(localTemplate(chartKey, ctx, facts)), mode: 'local', offline: true };
  }

  global.G01LocalInterpret = { interpret: interpret, FACTS: FACTS, JUDGE: JUDGE };
})(window);