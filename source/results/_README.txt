results/ 目录结构说明
============================================================

每个子目录 = 一次完整的回测运行，内含 7 个文件：
  config.json    程序实际读取的配置快照（含你设的参数）
  run.json       本次运行的记录（环境、状态、输出位置、数据指纹）
  metrics.csv    指标（收益、波动、回撤、夏普、卡玛、换手、成本等）
  equity.csv     逐日净值与权益
  positions.csv  逐日持仓与现金
  trades.csv     逐笔成交（信号日、成交日、成交价、费用、决策理由）
  signals.csv    逐日信号与因子值、决策解释

命名规则
------------------------------------------------------------
<策略ID>_<用途>_<日期>_<时间>[_<变体>]
  用途 = historical_backtest（历史回测）/ sample_check（B 样本复算）
  变体 = main（主方案）/ all（全策略对比）/ cost_zero|cost_high（成本敏感性）
         adx20|adx25|adx30（阈值敏感性）

特殊目录
------------------------------------------------------------
  b_sample_replay_001/   B 阶段小样本的正式复算，用于证明引擎规则与 B 一致
  factor_analysis/       13 个因子的 IC / 分层 / 相关性分析结果
  optimize_robustness/   参数网格、Walk-forward、蒙特卡洛、分段表现
  multi_asset_compare/   6 只 ETF 的跨资产对比

关于「参数敏感性」那几条
------------------------------------------------------------
20261124_215956 / 215959 / 220002 三次运行分别用 entry_adx = 20 / 25 / 32，
得到累计收益 +13.22% / +23.22% / -4.08%，交易笔数 46 / 30 / 16。
这三条不是预先准备的，是同一套代码换参数现场跑出来的——
可打开各自的 config.json 核对 strategy 字段，再对比 metrics.csv。

如何重新生成
------------------------------------------------------------
  python src/run.py            # 主方案
  python src/run.py --all      # 全部 6 个策略
  python src/run.py --extra    # 成本与阈值敏感性
  python src/run.py --analyze  # 参数优化与稳健性
  python src/run.py --multi    # 多标的对比
  python build/run_sample_check.py   # B 样本复算
