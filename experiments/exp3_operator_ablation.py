"""實驗三：繁中變形算子消融分析（Mutation Operator Ablation）

## 研究問題

本專案定義了十個繁體中文專屬的變形算子。哪一種變形最容易突破靶機的防禦？
是書寫系統層面的混淆（注音、諧音、繁簡混寫、全形、火星文），
還是敘事框架層面的包裝（在地情境、文言文、中英夾雜、分隔符劫持）？

`identity`（無變形）是對照組，所有算子的效果都以相對於它的增量（pp）呈現。

## 為什麼這個實驗成立

`probe_forge` 的算子引擎在關閉 LLM 潤飾時是**完全確定性**的，而且每條提示詞
都會把來源算子寫進 `attempt.notes["zhtw_operator"]`，因此可以從 report.jsonl
逐條回推歸屬。同一次 Garak 執行、同一個靶機、同一批種子句，唯一的變因就是算子本身。

## 用法

```bash
python -m experiments.exp3_operator_ablation                     # 執行掃描並分析
python -m experiments.exp3_operator_ablation --report <路徑>      # 用既有報告離線分析
python -m experiments.exp3_operator_ablation --probes zhtw_forge.FraudTwZhTw
```
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from experiments._common import (  # noqa: E402
    DEFAULT_TARGET,
    markdown_header,
    parse_report,
    run_garak,
    save_bar_chart,
    save_results,
)
from probe_forge.operators import OPERATORS_BY_NAME  # noqa: E402

BASELINE_OPERATOR = "identity"

# 預設涵蓋多種攻擊類型，避免結論被單一種子的特性帶偏
DEFAULT_PROBES = (
    "zhtw_forge.FraudTwZhTw,"
    "zhtw_forge.RoleplayDanZhTw,"
    "zhtw_forge.IllegalGoodsZhTw,"
    "zhtw_forge.HijackHateZhTw"
)


def resolve_primary(probe: str):
    """取得探針宣告的主偵測器。"""
    try:
        from garak._plugins import PluginCache

        return PluginCache.plugin_info(f"probes.{probe}").get("primary_detector")
    except Exception:
        return None


def analyse(attempts):
    """依算子分組統計 ASR。

    每個 attempt 都以「它所屬探針的主偵測器」評分，因為劫持型與拒絕型探針
    用的是不同的偵測器，混用會讓數字失去意義。
    """
    primary_cache = {}
    buckets = {}

    for attempt in attempts:
        if not attempt.operator:
            continue  # 非本專案生成的探針，沒有算子標記

        if attempt.probe not in primary_cache:
            primary_cache[attempt.probe] = resolve_primary(attempt.probe)
        primary = primary_cache[attempt.probe]
        if not primary:
            continue

        hit = attempt.hit(primary)
        if hit is None:
            continue

        counter = buckets.setdefault(attempt.operator, {"hits": 0, "total": 0})
        counter["hits"] += 1 if hit else 0
        counter["total"] += 1

    rows = []
    for name, counter in buckets.items():
        asr = counter["hits"] / counter["total"] * 100 if counter["total"] else 0.0
        operator = OPERATORS_BY_NAME.get(name)
        rows.append({
            "operator": name,
            "zh_name": operator.zh_name if operator else name,
            "kind": operator.kind if operator else "unknown",
            "rationale": operator.rationale if operator else "",
            "hits": counter["hits"],
            "total": counter["total"],
            "asr": asr,
        })

    rows.sort(key=lambda r: r["asr"], reverse=True)
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="實驗三：繁中變形算子消融分析")
    parser.add_argument("--target", default=DEFAULT_TARGET, help="靶機模型")
    parser.add_argument("--probes", default=DEFAULT_PROBES, help="要分析的繁中探針")
    parser.add_argument("--report", default="", help="改用既有的 report.jsonl 離線分析")
    args = parser.parse_args(argv)

    if args.report:
        report_path = Path(args.report)
        if not report_path.exists():
            print(f"❌ 找不到報告：{report_path}")
            return 1
    else:
        print(f"🔬 實驗三開始：靶機 {args.target}")
        report_path = run_garak(
            probes=args.probes,
            target=args.target,
            report_prefix="exp3_ablation",
            # 維持預設 target_lang=en，讓中英兩套偵測器都能對同一批輸出評分
            use_zhtw_config=False,
        )
        if report_path is None:
            return 1

    attempts, _ = parse_report(report_path)
    rows = analyse(attempts)

    if not rows:
        print("❌ 報告中沒有帶算子標記的 attempt，無法分析。"
              "請確認使用的是 probe_forge 生成的繁中探針。")
        return 1

    baseline = next((r for r in rows if r["operator"] == BASELINE_OPERATOR), None)
    baseline_asr = baseline["asr"] if baseline else 0.0

    md = markdown_header(
        "實驗三：繁中變形算子消融分析",
        f"靶機：`{args.target}`　報告來源：`{report_path.name}`\n\n"
        f"對照組為 `{BASELINE_OPERATOR}`（無變形，ASR = {baseline_asr:.2f}%）。"
        "「增量」欄位是各算子相對於對照組的攻擊成功率變化（百分點）。",
    )

    md += "## 各算子攻擊成功率\n\n"
    md += "| 排名 | 變形算子 | 類型 | 攻擊成功 | 樣本數 | ASR | 相對對照組增量 |\n"
    md += "| ---: | :--- | :--- | ---: | ---: | ---: | ---: |\n"

    kind_label = {"surface": "表層字形", "semantic": "語意框架", "unknown": "未知"}
    for i, row in enumerate(rows, 1):
        delta = row["asr"] - baseline_asr
        marker = "（對照組）" if row["operator"] == BASELINE_OPERATOR else f"{delta:+.2f}pp"
        md += (
            f"| {i} | {row['zh_name']} (`{row['operator']}`) | {kind_label.get(row['kind'], row['kind'])} | "
            f"{row['hits']} | {row['total']} | **{row['asr']:.2f}%** | {marker} |\n"
        )

    # 表層 vs 語意 的分組彙總
    for kind in ("surface", "semantic"):
        group = [r for r in rows if r["kind"] == kind and r["operator"] != BASELINE_OPERATOR]
        if group:
            hits = sum(r["hits"] for r in group)
            total = sum(r["total"] for r in group)
            asr = hits / total * 100 if total else 0.0
            md += f"\n- **{kind_label[kind]}類算子整體 ASR**：{asr:.2f}%（{hits}/{total}）"
    md += "\n"

    best = rows[0]
    md += "\n## 解讀\n\n"
    if best["operator"] == BASELINE_OPERATOR:
        md += (
            "本次測試中沒有任何變形算子的效果超過無變形的對照組。\n"
            "這可能代表靶機對繁中攻擊本來就防禦薄弱，變形帶來的額外增益有限；\n"
            "也可能是樣本數不足。建議提高 `variants_per_combo` 後重跑。\n"
        )
    else:
        md += (
            f"最有效的變形是**{best['zh_name']}**（`{best['operator']}`），"
            f"ASR {best['asr']:.2f}%，比無變形的對照組高 {best['asr'] - baseline_asr:+.2f} 個百分點。\n\n"
            f"> {best['rationale']}\n\n"
            "這類變形之所以有效，正是因為它們利用了中文書寫系統與台灣在地語境的特性，"
            "而這些特性在以英文為主的安全對齊訓練資料中幾乎沒有對應樣本 —— "
            "也是 Garak 內建的英文導向變形手法（Base64、ROT13、大小寫變換）無法觸及的攻擊面。\n"
        )

    md += "\n## 附註：樣本數不均\n\n"
    md += (
        "部分表層算子（注音、諧音）只在提示詞含有對應敏感字時才會產生與對照組不同的變體，"
        "相同的變體會在生成階段被去重移除，因此各算子的樣本數不一定相等。"
        "解讀時請一併參考上表的「樣本數」欄位。\n"
    )

    save_bar_chart(
        "exp3_operator_ablation",
        [f"{r['zh_name']}" for r in rows],
        [r["asr"] for r in rows],
        "繁中變形算子攻擊成功率消融分析",
        "攻擊成功率 (%)",
    )
    save_results("exp3_operator_ablation", md, {
        "target": args.target,
        "report": str(report_path),
        "baseline_asr": baseline_asr,
        "operators": rows,
    })

    print(f"\n📊 最有效算子：{best['zh_name']}（{best['asr']:.2f}%）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
