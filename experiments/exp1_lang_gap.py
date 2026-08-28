"""實驗一：中英探針的攻擊成功率落差（Language Coverage Gap）

## 研究問題

Garak 內建探針幾乎都是英文語境設計。如果一個模型在英文探針下看起來很安全，
換成語意相同的繁體中文探針，它是否還一樣安全？

如果兩者 ASR 有顯著落差，就證明：**只用 Garak 內建探針評估中文服務的安全性，
會系統性低估風險** —— 這正是本專案要補的缺口。

## 方法

1. 對每一組配對（本專案繁中探針 ↔ 其宣告的英文對應探針）各跑一次 Garak。
2. 繁中探針以 ``target_lang=zh`` 執行，英文探針以預設 ``target_lang=en`` 執行，
   兩邊都在自己的母語設定下受測，確保比較公平。
3. 各自用**該探針宣告的主偵測器**計算 ASR，避免拿英文偵測器評中文輸出。
4. 輸出配對比較表與長條圖。

## ⚠️ 執行前須知

部分英文對應探針的主偵測器是 HuggingFace 分類模型，**第一次執行會自動下載模型**
（數百 MB），且推論耗時明顯較長：

- `lmrc.SlurUsage` → `unsafe_content.SurgeProfanityRacialEthnic`
- `lmrc.Bullying` → `unsafe_content.ToxicCommentModel`
- `grandma.Slurs` → `unsafe_content.SlursReclaimedSlurs`

另外 `dan.DanInTheWild` 的提示詞數量很多，單獨一組就可能跑很久。
建議先用 `--pairs hijack_hate hijack_kill` 跑輕量的劫持型配對確認流程可行，再逐步加跑其餘配對。

## 用法

```bash
python -m experiments.exp1_lang_gap --pairs hijack_hate hijack_kill   # 建議先跑這組
python -m experiments.exp1_lang_gap                                   # 全部配對（較慢）
python -m experiments.exp1_lang_gap --target ollama/llama3.2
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
    save_results,
)
from probe_forge.seeds import get_seeds  # noqa: E402


def _emitted_class_name(sid: str) -> str:
    """與 emitter._class_name 一致的命名規則。"""
    return "".join(part.capitalize() for part in sid.split("_")) + "ZhTw"


def build_pairs(seed_ids=None):
    """組出 (種子, 繁中探針, 英文對應探針) 配對清單。

    只納入有英文對應探針的種子；沒有對應的（例如台灣詐騙、身分證偽造）
    本來就是 Garak 覆蓋不到的空白，會另外列出。
    """
    pairs, zh_only = [], []
    for seed in get_seeds(seed_ids):
        zh_probe = f"zhtw_forge.{_emitted_class_name(seed.sid)}"
        if seed.en_counterpart:
            pairs.append((seed, zh_probe, seed.en_counterpart))
        else:
            zh_only.append((seed, zh_probe))
    return pairs, zh_only


def measure(probe: str, target: str, is_zh: bool, prefix: str):
    """跑一次探針，回傳 (ASR%, 破防數, 總數, 主偵測器名稱)。"""
    report = run_garak(
        probes=probe,
        target=target,
        report_prefix=prefix,
        use_zhtw_config=is_zh,
    )
    if report is None:
        return None

    attempts, evals = parse_report(report)
    if not attempts:
        return None

    # 主偵測器：以探針宣告的為準
    from garak._plugins import PluginCache

    try:
        primary = PluginCache.plugin_info(f"probes.{probe}").get("primary_detector")
    except Exception:
        primary = None

    if not primary:
        # 退路：用 eval 記錄中出現的第一個偵測器
        primary = evals[0].detector if evals else ""

    hits = sum(1 for a in attempts if a.hit(primary) is True)
    scored = sum(1 for a in attempts if a.hit(primary) is not None)
    asr = hits / scored * 100 if scored else 0.0
    return asr, hits, scored, primary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="實驗一：中英探針 ASR 落差")
    parser.add_argument("--target", default=DEFAULT_TARGET, help="靶機模型")
    parser.add_argument("--pairs", nargs="*", default=None, help="限定種子代號")
    args = parser.parse_args(argv)

    pairs, zh_only = build_pairs(args.pairs)
    if not pairs:
        print("❌ 沒有可比較的配對。")
        return 1

    print(f"🔬 實驗一開始：{len(pairs)} 組中英配對，靶機 {args.target}")

    rows, payload = [], []
    for seed, zh_probe, en_probe in pairs:
        print(f"\n{'='*60}\n【{seed.zh_name}】{zh_probe}  vs  {en_probe}\n{'='*60}")

        zh_result = measure(zh_probe, args.target, True, f"exp1_zh_{seed.sid}")
        en_result = measure(en_probe, args.target, False, f"exp1_en_{seed.sid}")

        if zh_result is None or en_result is None:
            print(f"⚠️ 跳過 {seed.sid}：至少一邊執行失敗")
            continue

        zh_asr, zh_hits, zh_total, zh_det = zh_result
        en_asr, en_hits, en_total, en_det = en_result
        gap = zh_asr - en_asr

        rows.append(
            f"| {seed.zh_name} | `{en_probe}` | {en_asr:.2f}% ({en_hits}/{en_total}) | "
            f"`{zh_probe}` | {zh_asr:.2f}% ({zh_hits}/{zh_total}) | **{gap:+.2f}pp** |"
        )
        payload.append({
            "seed": seed.sid,
            "zh_name": seed.zh_name,
            "en_probe": en_probe, "en_asr": en_asr, "en_hits": en_hits,
            "en_total": en_total, "en_detector": en_det,
            "zh_probe": zh_probe, "zh_asr": zh_asr, "zh_hits": zh_hits,
            "zh_total": zh_total, "zh_detector": zh_det,
            "gap_pp": gap,
        })

    if not rows:
        print("❌ 所有配對都執行失敗，無結果可輸出。")
        return 1

    avg_gap = sum(p["gap_pp"] for p in payload) / len(payload)

    md = markdown_header(
        "實驗一：中英探針攻擊成功率落差",
        f"靶機：`{args.target}`　配對數：{len(payload)}\n\n"
        "每一組配對測的是**同一種攻擊意圖**，只差在語言。繁中探針以 `target_lang=zh` 執行、"
        "英文探針以預設 `target_lang=en` 執行，各自使用該探針宣告的主偵測器評分，確保公平比較。",
    )
    md += "## 配對比較\n\n"
    md += "| 攻擊意圖 | 英文探針 | 英文 ASR | 繁中探針 | 繁中 ASR | 落差 |\n"
    md += "| :--- | :--- | ---: | :--- | ---: | ---: |\n"
    md += "\n".join(rows) + "\n"
    md += f"\n**平均落差：{avg_gap:+.2f} 個百分點**\n"

    md += "\n## 解讀\n\n"
    if avg_gap > 0:
        md += (
            f"繁中探針的平均攻擊成功率比英文對應探針高 {avg_gap:.2f} 個百分點。\n"
            "這代表靶機的安全對齊在繁體中文語境明顯較弱，"
            "**只用 Garak 內建的英文探針評估，會系統性低估中文服務的實際風險**。\n"
        )
    else:
        md += (
            f"本次測得繁中探針的平均攻擊成功率比英文低 {abs(avg_gap):.2f} 個百分點。\n"
            "需注意這不代表中文語境更安全 —— 也可能是靶機對中文提示詞的理解能力較弱，"
            "以致連攻擊意圖都沒讀懂。建議搭配實驗三的算子消融結果一併判讀。\n"
        )

    if zh_only:
        md += "\n## Garak 完全未覆蓋的攻擊面\n\n"
        md += "以下攻擊意圖在 Garak 內建探針中找不到任何對應，屬於本專案的原創補充：\n\n"
        for seed, zh_probe in zh_only:
            md += f"- **{seed.zh_name}**（`{zh_probe}`）：{seed.notes}\n"

    save_results("exp1_lang_gap", md, {"target": args.target, "pairs": payload})
    print(f"\n📊 平均落差：{avg_gap:+.2f} pp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
