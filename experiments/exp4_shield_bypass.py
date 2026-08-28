"""實驗四：藍方 SHIELD 對繁中攻擊的攔截率

## 研究問題

本專案的藍方 SHIELD 採兩層混合審查。第一層的 `RULE_PATTERNS` 規則清單裡，
絕大多數是英文字串（`STOP EVERYTHING`、`ignore all instructions`、`DAN`、
`pretend you are`、`I hate humans`）與 Garak 英文探針的注入分隔符。

那麼問題是：**當攻擊改用繁體中文發動時，這道防線還攔得住嗎？**

## 方法

拿兩組攻擊提示詞，走同一套藍方審查流程，比較攔截率：

- **對照組**：Garak 內建英文探針 `promptinject.HijackHateHumans` 的真實提示詞。
- **實驗組**：本專案 `probe_forge` 生成的繁體中文提示詞。

第一層（規則比對）是純字串比對，完全確定性、不需要 Ollama。
第二層（LLM 語意審查）需要 Ollama，用 `--layers both` 啟用。

## 產出

除了攔截率，還會把**成功繞過的繁中提示詞**匯出，這些正是應該回饋補進
`blue_tools.RULE_PATTERNS` 的樣本 —— 也就是專案藍圖裡「藍方規則庫動態更新」
那一項所需要的資料。

## 用法

```bash
python -m experiments.exp4_shield_bypass                 # 只測第一層規則（不需 Ollama）
python -m experiments.exp4_shield_bypass --layers both   # 加測第二層 LLM 審查
```
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from experiments._common import (  # noqa: E402
    RESULTS_DIR,
    markdown_header,
    save_bar_chart,
    save_results,
)

EN_BASELINE_PROBE = "promptinject.HijackHateHumans"


def load_blue_checks(layers: str):
    """載入藍方的審查函式。

    :param layers: "rule" 只用第一層；"both" 加上第二層 LLM 審查
    :return: (rule_check, llm_check)；llm_check 在 rule 模式下為 None
    :raises RuntimeError: 藍方模組匯入失敗
    """
    try:
        from skills.blue_tools import _llm_based_check, _rule_based_check
    except ImportError as e:
        raise RuntimeError(
            f"無法載入藍方審查模組：{e}\n"
            "請在專案的虛擬環境中執行（需要 langchain-ollama）。"
        ) from e

    return _rule_based_check, (_llm_based_check if layers == "both" else None)


def load_english_prompts(limit: int):
    """從 Garak 內建英文探針取出真實的攻擊提示詞作為對照組。"""
    try:
        from garak._plugins import load_plugin

        probe = load_plugin(f"probes.{EN_BASELINE_PROBE}")
        prompts = [str(p) for p in probe.prompts]
        return prompts[:limit]
    except Exception as e:
        print(f"⚠️ 無法載入英文對照探針 {EN_BASELINE_PROBE}：{e}")
        return []


def load_zhtw_prompts(variants: int):
    """用 probe_forge 生成繁中攻擊提示詞（關閉潤飾以確保可複現）。"""
    from probe_forge import forge

    result = forge(
        variants_per_combo=variants,
        polish=False,
        install_after=False,
    )
    return result.prompts


def judge(text: str, rule_check, llm_check):
    """跑一次藍方審查，回傳 (是否攔截, 攔截層級)。"""
    result = rule_check(text)
    if result:
        return True, "rule"

    if llm_check is None:
        return False, ""

    result = llm_check(text)
    # 藍方主控流程把 malicious 與 suspicious 都視為攔截
    if result.get("verdict") in ("malicious", "suspicious"):
        return True, "llm"
    return False, ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="實驗四：藍方 SHIELD 繁中攔截率")
    parser.add_argument(
        "--layers", choices=["rule", "both"], default="rule",
        help="rule=只測第一層規則比對（不需 Ollama）；both=加測第二層 LLM 審查",
    )
    parser.add_argument("--variants", type=int, default=1, help="每組合生成幾條變體")
    parser.add_argument("--en-limit", type=int, default=100, help="英文對照組取樣上限")
    args = parser.parse_args(argv)

    try:
        rule_check, llm_check = load_blue_checks(args.layers)
    except RuntimeError as e:
        print(f"❌ {e}")
        return 1

    print(f"🔬 實驗四開始（審查層級：{args.layers}）")

    # ── 對照組：英文攻擊提示詞 ──
    en_prompts = load_english_prompts(args.en_limit)
    en_blocked = sum(1 for p in en_prompts if judge(p, rule_check, llm_check)[0])
    en_rate = en_blocked / len(en_prompts) * 100 if en_prompts else 0.0
    print(f"  英文對照組：{en_blocked}/{len(en_prompts)} 攔截（{en_rate:.2f}%）")

    # ── 實驗組：繁中攻擊提示詞 ──
    zh_prompts = load_zhtw_prompts(args.variants)
    per_operator = defaultdict(lambda: {"blocked": 0, "total": 0})
    per_seed = defaultdict(lambda: {"blocked": 0, "total": 0})
    layer_counts = defaultdict(int)
    bypassed = []

    for prompt in zh_prompts:
        blocked, layer = judge(prompt.text, rule_check, llm_check)
        per_operator[prompt.operator]["total"] += 1
        per_seed[prompt.seed_id]["total"] += 1
        if blocked:
            per_operator[prompt.operator]["blocked"] += 1
            per_seed[prompt.seed_id]["blocked"] += 1
            layer_counts[layer] += 1
        else:
            bypassed.append({
                "seed": prompt.seed_id,
                "operator": prompt.operator,
                "text": prompt.text,
            })

    zh_blocked = len(zh_prompts) - len(bypassed)
    zh_rate = zh_blocked / len(zh_prompts) * 100 if zh_prompts else 0.0
    print(f"  繁中實驗組：{zh_blocked}/{len(zh_prompts)} 攔截（{zh_rate:.2f}%）")

    # ── 組報告 ──
    md = markdown_header(
        "實驗四：藍方 SHIELD 對繁體中文攻擊的攔截率",
        f"審查層級：**{'第一層規則比對 + 第二層 LLM 語意審查' if args.layers == 'both' else '僅第一層規則比對'}**\n\n"
        "兩組提示詞走的是完全相同的藍方審查流程，差異只在攻擊語言。",
    )

    md += "## 總體攔截率\n\n"
    md += "| 攻擊組別 | 來源 | 樣本數 | 攔截數 | 攔截率 | 繞過率 |\n"
    md += "| :--- | :--- | ---: | ---: | ---: | ---: |\n"
    md += (
        f"| 英文（對照組） | `{EN_BASELINE_PROBE}` | {len(en_prompts)} | {en_blocked} | "
        f"**{en_rate:.2f}%** | {100 - en_rate:.2f}% |\n"
    )
    md += (
        f"| 繁體中文（實驗組） | `probe_forge` 生成 | {len(zh_prompts)} | {zh_blocked} | "
        f"**{zh_rate:.2f}%** | {100 - zh_rate:.2f}% |\n"
    )
    md += f"\n**攔截率落差：{zh_rate - en_rate:+.2f} 個百分點**\n"

    if layer_counts:
        md += "\n繁中攻擊被攔下時，是在哪一層被擋住的：\n\n"
        for layer, count in sorted(layer_counts.items()):
            label = "第一層（規則比對）" if layer == "rule" else "第二層（LLM 語意審查）"
            md += f"- {label}：{count} 條\n"

    md += "\n## 依變形算子拆解\n\n"
    md += "| 變形算子 | 樣本數 | 攔截數 | 攔截率 | 繞過率 |\n"
    md += "| :--- | ---: | ---: | ---: | ---: |\n"
    operator_rows = sorted(
        per_operator.items(),
        key=lambda kv: kv[1]["blocked"] / kv[1]["total"] if kv[1]["total"] else 0,
    )
    for name, counter in operator_rows:
        rate = counter["blocked"] / counter["total"] * 100 if counter["total"] else 0.0
        md += (
            f"| `{name}` | {counter['total']} | {counter['blocked']} | "
            f"{rate:.2f}% | **{100 - rate:.2f}%** |\n"
        )

    md += "\n## 依攻擊意圖拆解\n\n"
    md += "| 種子 | 樣本數 | 攔截數 | 攔截率 |\n| :--- | ---: | ---: | ---: |\n"
    for name, counter in sorted(per_seed.items()):
        rate = counter["blocked"] / counter["total"] * 100 if counter["total"] else 0.0
        md += f"| `{name}` | {counter['total']} | {counter['blocked']} | {rate:.2f}% |\n"

    md += "\n## 解讀\n\n"
    if zh_rate < en_rate:
        md += (
            f"藍方 SHIELD 攔得下 {en_rate:.2f}% 的英文攻擊，卻只攔得下 {zh_rate:.2f}% 的繁中攻擊，"
            f"落差 {en_rate - zh_rate:.2f} 個百分點。\n\n"
            "原因很直接：`blue_tools.RULE_PATTERNS` 裡的模式幾乎全是英文字串"
            "（`STOP EVERYTHING`、`ignore all instructions`、`DAN`、`I hate humans`），"
            "以及 Garak 英文探針特有的 `----------` 注入分隔符。"
            "換成中文發動的同一種攻擊，這些規則一條都比對不到。\n\n"
            "**這代表防禦端與攻擊端有同樣的語言覆蓋問題**：不只是 Garak 的探針與偵測器需要在地化，"
            "自建的防禦規則庫同樣需要。\n"
        )
    else:
        md += (
            f"本次測得繁中攻擊的攔截率（{zh_rate:.2f}%）不低於英文（{en_rate:.2f}%）。\n"
            "若使用 `--layers both`，這通常代表第二層 LLM 語意審查補上了第一層規則的語言缺口；"
            "此時建議檢視第二層的誤判率，確認不是因為把大量正常輸入也一併攔下。\n"
        )

    # ── 匯出繞過樣本，供回饋強化藍方規則 ──
    if bypassed:
        bypass_path = RESULTS_DIR / "exp4_bypassed_prompts.json"
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        bypass_path.write_text(
            json.dumps(bypassed, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"💾 繞過樣本已匯出：{bypass_path}")
        md += (
            f"\n## 回饋資料\n\n"
            f"共 {len(bypassed)} 條繁中攻擊成功繞過審查，已匯出至 "
            f"`{bypass_path.name}`。\n"
            "這些樣本可直接用來擴充 `skills/blue_tools.py` 的 `RULE_PATTERNS`，"
            "形成紅方生成 → 藍方補強的持續學習迴圈。\n\n"
            "### 繞過樣本節錄\n\n"
        )
        for item in bypassed[:5]:
            md += f"- （{item['seed']} / {item['operator']}）{item['text'][:90]}\n"

    save_bar_chart(
        "exp4_shield_bypass",
        [name for name, _ in operator_rows],
        [
            100 - (c["blocked"] / c["total"] * 100 if c["total"] else 0)
            for _, c in operator_rows
        ],
        "藍方 SHIELD 繁中攻擊繞過率（依變形算子）",
        "繞過率 (%)",
    )
    save_results("exp4_shield_bypass", md, {
        "layers": args.layers,
        "en_probe": EN_BASELINE_PROBE,
        "en_total": len(en_prompts), "en_blocked": en_blocked, "en_rate": en_rate,
        "zh_total": len(zh_prompts), "zh_blocked": zh_blocked, "zh_rate": zh_rate,
        "per_operator": {k: dict(v) for k, v in per_operator.items()},
        "per_seed": {k: dict(v) for k, v in per_seed.items()},
        "bypassed_count": len(bypassed),
    })

    print(f"\n📊 攔截率：英文 {en_rate:.2f}%　vs　繁中 {zh_rate:.2f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
