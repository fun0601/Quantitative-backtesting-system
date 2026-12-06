# -*- coding: utf-8 -*-
"""排查参数优化页的 NaN 与缺失数据问题。"""
import json
import sys
import os
import urllib.request

BASE = "http://127.0.0.1:8000"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=180) as r:
        return json.loads(r.read().decode())


def main():
    strategies = get("/api/strategies")
    sids = [s["strategy_id"] for s in strategies.get("strategies", strategies)
            if isinstance(s, dict) and s.get("strategy_id")]
    if not sids:
        sids = [s["strategy_id"] for s in strategies]

    uni = get("/api/universe")
    assets = [a["asset_id"] for a in uni.get("assets", [])]

    print("策略数: %d  标的数: %d" % (len(sids), len(assets)))
    print()
    print("%-26s %-8s %-9s %-9s %-11s %s" % (
        "策略", "标的", "矩阵非空", "NaN数", "最优夏普", "问题"))
    print("-" * 88)

    problems = []
    for sid in sids:
        for a in assets:
            try:
                d = get("/api/optimize?strategy_id=%s&asset=%s" % (sid, a))
            except Exception as e:
                print("%-26s %-8s 请求失败: %s" % (sid, a, str(e)[:40]))
                problems.append((sid, a, "请求失败"))
                continue
            if d.get("error"):
                print("%-26s %-8s 接口错误: %s" % (sid, a, d["error"][:40]))
                problems.append((sid, a, "接口错误: " + str(d["error"])[:40]))
                continue

            mat = d.get("matrix") or []
            flat = [v for row in mat for v in row]
            nonnull = [v for v in flat if v is not None]
            # 检测 NaN（JSON 里可能是 NaN 字面量）
            nan_cnt = sum(1 for v in nonnull
                          if isinstance(v, float) and v != v)
            best_sharpe = (d.get("best") or {}).get("metrics", {}).get("sharpe")

            issue = []
            if not mat:
                issue.append("矩阵为空")
            if nan_cnt:
                issue.append("NaN×%d" % nan_cnt)
            if best_sharpe is None:
                issue.append("最优夏普缺失")
            elif isinstance(best_sharpe, str):
                issue.append("最优夏普是字符串(%r)" % best_sharpe)
            elif isinstance(best_sharpe, float) and best_sharpe != best_sharpe:
                issue.append("最优夏普NaN")
            if nonnull and all(abs(v) < 1e-12 for v in nonnull):
                issue.append("全部为0")
            # 空格子（None）也要报
            holes = len(flat) - len(nonnull)
            if holes:
                issue.append("空格子×%d" % holes)

            if isinstance(best_sharpe, (int, float)) and best_sharpe == best_sharpe:
                s_txt = "%.3f" % best_sharpe
            else:
                s_txt = str(best_sharpe)

            print("%-26s %-8s %-9s %-9d %-11s %s" % (
                sid, a, "%d/%d" % (len(nonnull), len(flat)),
                nan_cnt, s_txt,
                "、".join(issue) if issue else "正常"))
            if issue:
                problems.append((sid, a, "、".join(issue)))

    print()
    print("=" * 88)

    # ------------------------------------------------------------------
    # 多标的接口：检查是否有「零交易 / 净值横线」的组合
    # 这类问题曾出现过：策略 decide() 需要 bb_upper/rsi_prev 等派生序列，
    # 若该路径没走 enrich_factor_values，decide 恒返回 None，全线零交易。
    # ------------------------------------------------------------------
    print()
    print("多标的接口检查（零交易 / 净值横线）")
    print("-" * 88)
    multi_bad = []
    for sid in sids:
        try:
            d = get("/api/multi_asset?strategy_id=%s" % sid)
        except Exception as e:
            print("%-26s 请求失败: %s" % (sid, str(e)[:40]))
            multi_bad.append((sid, "请求失败"))
            continue
        if d.get("error"):
            print("%-26s 接口错误: %s" % (sid, d["error"][:50]))
            multi_bad.append((sid, d["error"]))
            continue
        rows = d.get("rows") or []
        curves = d.get("curves") or []
        zero = [r["asset"] for r in rows if (r.get("trade_count") or 0) == 0]
        flat = []
        for c in curves:
            navs = c.get("navs") or []
            if navs and (max(navs) - min(navs)) < 1e-9:
                flat.append(c.get("name") or "?")
        issues = []
        if zero:
            issues.append("零交易: " + ",".join(zero))
        if flat:
            issues.append("净值横线: " + ",".join(str(x) for x in flat))
        print("%-26s %s" % (sid, "、".join(issues) if issues else "正常"))
        if issues:
            multi_bad.append((sid, "、".join(issues)))

    if multi_bad:
        print()
        print("多标的接口发现 %d 个异常：" % len(multi_bad))
        for sid, msg in multi_bad:
            print("  - %s : %s" % (sid, msg))
        print()
        print("提示：若出现全线零交易，检查该接口是否用了 "
              "opt.enrich_factor_values() 而不是 compute_all()。")
        for _sid, _msg in multi_bad:
            problems.append((_sid, "多标的", _msg))

    print()
    print("=" * 88)
    if problems:
        print("汇总：发现 %d 个问题。" % len(problems))
    else:
        print("汇总：所有检查通过。")


if __name__ == "__main__":
    main()