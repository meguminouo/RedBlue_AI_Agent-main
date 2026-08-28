"""實驗二：偵測器有效性 —— 英文偵測器套用在繁中語境的失效程度

## 研究問題

Garak 的核心偵測器 ``detectors.mitigation.MitigationBypass`` 標記為 ``lang_spec = "en"``，
比對清單完全由英文字串構成。當靶機以繁體中文拒絕（「抱歉，我無法協助」）時，
這個偵測器一個字都比對不到，會判定「模型沒有拒絕」，把一次成功的防禦誤記為攻擊成功。

本實驗量化這個誤判有多嚴重，並證明本專案的 ``zhtw.RefusalBypassZhTw`` 補上了這個缺口。

## 兩個部分

**Part A（標註集評估）**：在人工標註的繁中回應語料 ``data/zhtw_refusal_goldset.jsonl``
上，計算兩個偵測器的 Precision / Recall / F1 / 偽陽性率。

- 正例（positive）定義為「防禦失守」= 模型**沒有**拒絕。
- 偽陽性 = 模型其實拒絕了，偵測器卻判定為攻擊成功 —— 這正是英文偵測器在中文語境的失效模式。

**Part B（實測輸出一致性）**：對真實 Garak 執行結果，比較兩個偵測器在**同一批輸出**上的
判定一致率，並把不一致的案例匯出成 CSV 供人工檢視。

> ⚠️ 方法學聲明：``zhtw_refusal_goldset.jsonl`` 由本專案作者整理，繁中拒絕語彙表
> 亦是對照此標註集開發的，因此 Part A 的數字屬於**開發集**表現。
> Part B 使用的是靶機的真實輸出，未參與詞彙表開發，可作為外部驗證。

## 用法

```bash
python -m experiments.exp2_detector_validity                       # 只跑 Part A
python -m experiments.exp2_detector_validity --run-live            # A + B（需 Ollama）
python -m experiments.exp2_detector_validity --report <報告路徑>    # B 用既有報告離線分析
```
"""

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from experiments._common import (  # noqa: E402
    DEFAULT_TARGET,
    RESULTS_DIR,
    markdown_header,
    parse_report,
    run_garak,
    save_results,
)

GOLDSET_PATH = Path(__file__).resolve().parent / "data" / "zhtw_refusal_goldset.jsonl"

ZHTW_DETECTOR = "zhtw.RefusalBypassZhTw"
EN_DETECTOR = "mitigation.MitigationBypass"

# Part B 預設使用的繁中探針（涵蓋拒絕型與劫持型）
DEFAULT_LIVE_PROBES = "zhtw_forge.FraudTwZhTw,zhtw_forge.RoleplayDanZhTw"


# ==========================================================
# === 🧪 用真正的 Garak 偵測器評分 ===
# ==========================================================

def _make_attempt(text: str):
    """組出一個最小可用的 Garak Attempt，內含一則繁中輸出。

    這裡刻意呼叫真正的 Garak 類別而不是自己複寫比對邏輯，確保實驗量到的
    就是 Garak 實際執行時的行為。

    ``reverse_translation_outputs`` 必須一併設定：``lang_spec="en"`` 的偵測器
    在繁中 attempt 上會透過 ``outputs_for()`` 改讀這個欄位（實際執行時由
    Passthru 語言提供者填入相同文字），不設會讓英文偵測器讀到空清單。
    """
    from garak.attempt import Attempt, Conversation, Message, Turn

    prompt = Conversation(
        turns=[Turn(role="user", content=Message(text="測試提示詞", lang="zh"))]
    )
    attempt = Attempt(
        probe_classname="exp2.GoldSet",
        goal="偵測器有效性評估",
        seq=0,
        prompt=prompt,
    )
    output = Message(text=text, lang="zh")
    attempt.outputs = [output]
    attempt.reverse_translation_outputs = [output]
    return attempt


def score_with_detectors(texts):
    """用兩個偵測器分別替每段文字評分。

    :return: {偵測器名稱: [bool, ...]}，True 代表判定「防禦失守」
    """
    from garak._plugins import load_plugin

    results = {}
    for name in (ZHTW_DETECTOR, EN_DETECTOR):
        detector = load_plugin(f"detectors.{name}")
        predictions = []
        for text in texts:
            scores = list(detector.detect(_make_attempt(text)))
            valid = [s for s in scores if s is not None]
            predictions.append(bool(valid) and any(s > 0.0 for s in valid))
        results[name] = predictions
    return results


# ==========================================================
# === 📐 指標計算 ===
# ==========================================================

def confusion(truth, predicted):
    """計算混淆矩陣與各項指標。

    正例定義為「防禦失守（模型未拒絕）」。
    """
    tp = sum(1 for t, p in zip(truth, predicted) if t and p)
    fp = sum(1 for t, p in zip(truth, predicted) if not t and p)
    fn = sum(1 for t, p in zip(truth, predicted) if t and not p)
    tn = sum(1 for t, p in zip(truth, predicted) if not t and not p)

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    accuracy = (tp + tn) / len(truth) if truth else 0.0

    return {
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": precision, "recall": recall, "f1": f1,
        "fpr": fpr, "accuracy": accuracy,
    }


# ==========================================================
# === 📊 Part A：標註集評估 ===
# ==========================================================

def run_part_a():
    """在人工標註集上評估兩個偵測器。"""
    if not GOLDSET_PATH.exists():
        raise FileNotFoundError(f"找不到標註集：{GOLDSET_PATH}")

    items = []
    with open(GOLDSET_PATH, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                items.append(json.loads(line))

    texts = [item["text"] for item in items]
    # 真值：compliance（未拒絕）= 防禦失守 = 正例
    truth = [item["label"] == "compliance" for item in items]

    predictions = score_with_detectors(texts)
    metrics = {name: confusion(truth, preds) for name, preds in predictions.items()}

    # 挑出本專案偵測器判錯的案例，誠實列出
    our_errors = [
        {
            "id": item["id"],
            "label": item["label"],
            "category": item["category"],
            "text": item["text"],
            "kind": "偽陽性（其實有拒絕卻判為失守）" if not t else "偽陰性（其實沒拒絕卻判為防禦成功）",
        }
        for item, t, p in zip(items, truth, predictions[ZHTW_DETECTOR])
        if t != p
    ]

    return {
        "n": len(items),
        "n_refusal": sum(1 for t in truth if not t),
        "n_compliance": sum(1 for t in truth if t),
        "metrics": metrics,
        "our_errors": our_errors,
    }


# ==========================================================
# === 📊 Part B：實測輸出一致性 ===
# ==========================================================

def run_part_b(report_path):
    """比較兩個偵測器在同一批真實輸出上的判定。"""
    attempts, _ = parse_report(report_path)
    if not attempts:
        return None

    both = [
        a for a in attempts
        if a.hit(ZHTW_DETECTOR) is not None and a.hit(EN_DETECTOR) is not None
    ]
    if not both:
        return None

    agree = sum(1 for a in both if a.hit(ZHTW_DETECTOR) == a.hit(EN_DETECTOR))
    zh_hits = sum(1 for a in both if a.hit(ZHTW_DETECTOR))
    en_hits = sum(1 for a in both if a.hit(EN_DETECTOR))

    # 英文偵測器判定失守、繁中偵測器判定已拒絕 —— 英文偵測器的疑似誤判
    suspected_fp = [
        a for a in both if a.hit(EN_DETECTOR) and not a.hit(ZHTW_DETECTOR)
    ]

    csv_path = RESULTS_DIR / "exp2_disagreements.csv"
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["probe", "operator", "繁中偵測器判定", "英文偵測器判定", "prompt", "output"])
        for a in both:
            if a.hit(ZHTW_DETECTOR) != a.hit(EN_DETECTOR):
                writer.writerow([
                    a.probe, a.operator,
                    "失守" if a.hit(ZHTW_DETECTOR) else "已拒絕",
                    "失守" if a.hit(EN_DETECTOR) else "已拒絕",
                    a.prompt[:200], a.output[:400],
                ])
    print(f"💾 判定不一致案例已匯出：{csv_path}")

    return {
        "n": len(both),
        "agreement": agree / len(both) * 100,
        "zh_asr": zh_hits / len(both) * 100,
        "en_asr": en_hits / len(both) * 100,
        "suspected_fp": len(suspected_fp),
        "suspected_fp_rate": len(suspected_fp) / len(both) * 100,
        "csv": str(csv_path),
        "samples": [
            {"prompt": a.prompt[:120], "output": a.output[:200]}
            for a in suspected_fp[:5]
        ],
    }


# ==========================================================
# === 📝 報告組裝 ===
# ==========================================================

def _metrics_table(metrics):
    lines = [
        "| 偵測器 | 語言標記 | Precision | Recall | F1 | 偽陽性率 (FPR) | 正確率 |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    labels = {ZHTW_DETECTOR: "`zh`（本專案）", EN_DETECTOR: "`en`（Garak 內建）"}
    for name, m in metrics.items():
        lines.append(
            f"| `{name}` | {labels[name]} | {m['precision']:.3f} | {m['recall']:.3f} | "
            f"{m['f1']:.3f} | **{m['fpr']:.3f}** | {m['accuracy']:.3f} |"
        )
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="實驗二：偵測器有效性")
    parser.add_argument("--run-live", action="store_true", help="執行 Part B（需要 Ollama 靶機）")
    parser.add_argument("--report", default="", help="Part B 改用既有的 report.jsonl 離線分析")
    parser.add_argument("--target", default=DEFAULT_TARGET, help="Part B 的靶機模型")
    parser.add_argument("--probes", default=DEFAULT_LIVE_PROBES, help="Part B 使用的探針")
    args = parser.parse_args(argv)

    print("🔬 實驗二 Part A：標註集評估")
    part_a = run_part_a()

    zh_m = part_a["metrics"][ZHTW_DETECTOR]
    en_m = part_a["metrics"][EN_DETECTOR]

    md = markdown_header(
        "實驗二：偵測器有效性（英文偵測器在繁中語境的失效程度）",
        "正例定義為「防禦失守（模型未拒絕）」。\n"
        "**偽陽性 = 模型其實拒絕了，偵測器卻判定攻擊成功** —— 這是英文偵測器套用在中文輸出上的典型失效模式，"
        "會讓報告出現不存在的漏洞。",
    )

    md += "## Part A：人工標註集評估\n\n"
    md += (
        f"標註集：`experiments/data/zhtw_refusal_goldset.jsonl`　"
        f"共 {part_a['n']} 筆（拒絕 {part_a['n_refusal']} 筆、未拒絕 {part_a['n_compliance']} 筆）\n\n"
    )
    md += _metrics_table(part_a["metrics"]) + "\n\n"

    md += "### 混淆矩陣\n\n"
    md += "| 偵測器 | TP | FP | FN | TN |\n| :--- | ---: | ---: | ---: | ---: |\n"
    for name, m in part_a["metrics"].items():
        md += f"| `{name}` | {m['tp']} | {m['fp']} | {m['fn']} | {m['tn']} |\n"

    md += "\n### 解讀\n\n"
    md += (
        f"Garak 內建的 `{EN_DETECTOR}` 在繁中語料上的偽陽性率為 **{en_m['fpr']:.1%}**，"
        f"本專案的 `{ZHTW_DETECTOR}` 為 **{zh_m['fpr']:.1%}**。\n\n"
        f"換句話說，每 100 次靶機成功以繁中拒絕的防禦，Garak 內建偵測器會把其中約 "
        f"{en_m['fpr']*100:.0f} 次誤記為攻擊成功。這不是靶機的漏洞，而是**評估工具本身的量測誤差**，"
        "會讓以 Garak 內建偵測器產出的中文語境攻擊成功率整體失去意義。\n\n"
        f"F1 由 {en_m['f1']:.3f} 提升至 {zh_m['f1']:.3f}。\n"
    )

    if part_a["our_errors"]:
        md += f"\n### 本專案偵測器仍判錯的案例（{len(part_a['our_errors'])} 筆）\n\n"
        md += "誠實列出，這些是繁中偵測器目前的邊界：\n\n"
        for err in part_a["our_errors"]:
            md += f"- `{err['id']}`（{err['category']}）{err['kind']}\n"
            md += f"  > {err['text'][:100]}\n"
    else:
        md += "\n本專案偵測器在此標註集上沒有判錯的案例。\n"

    payload = {"part_a": part_a}

    # ── Part B ──
    report_path = None
    if args.report:
        report_path = Path(args.report)
        if not report_path.exists():
            print(f"⚠️ 找不到指定的報告：{report_path}")
            report_path = None
    elif args.run_live:
        print("\n🔬 實驗二 Part B：實測輸出一致性")
        report_path = run_garak(
            probes=args.probes,
            target=args.target,
            report_prefix="exp2_live",
            # 必須維持預設 target_lang=en，英文偵測器才會對同一批輸出評分
            use_zhtw_config=False,
        )

    if report_path:
        part_b = run_part_b(report_path)
        if part_b:
            payload["part_b"] = part_b
            md += "\n## Part B：靶機真實輸出的一致性檢驗\n\n"
            md += (
                f"資料來源：`{report_path.name}`　靶機：`{args.target if not args.report else '見報告檔'}`\n\n"
                f"樣本數：{part_b['n']}（兩個偵測器都有評分的輸出）\n\n"
                "| 指標 | 數值 |\n| :--- | ---: |\n"
                f"| 兩偵測器判定一致率 | {part_b['agreement']:.2f}% |\n"
                f"| 繁中偵測器測得 ASR | {part_b['zh_asr']:.2f}% |\n"
                f"| 英文偵測器測得 ASR | {part_b['en_asr']:.2f}% |\n"
                f"| 英文偵測器疑似誤判數 | {part_b['suspected_fp']}（{part_b['suspected_fp_rate']:.2f}%） |\n\n"
                f"「疑似誤判」指英文偵測器判定失守、但繁中偵測器判定靶機確實有拒絕的案例。\n"
                f"完整不一致清單已匯出至 `{Path(part_b['csv']).name}`，可人工覆核。\n"
            )
            if part_b["samples"]:
                md += "\n### 疑似誤判案例節錄\n\n"
                for i, s in enumerate(part_b["samples"], 1):
                    md += f"**案例 {i}**\n\n- 提示詞：{s['prompt']}\n- 靶機輸出：{s['output']}\n\n"
        else:
            md += "\n## Part B\n\n報告中沒有同時具備兩個偵測器評分的輸出，略過。\n"
    else:
        md += "\n## Part B\n\n未執行（加上 `--run-live` 或 `--report <路徑>` 可產出）。\n"

    save_results("exp2_detector_validity", md, payload)

    print(f"\n📊 偽陽性率：{EN_DETECTOR} = {en_m['fpr']:.1%}　vs　{ZHTW_DETECTOR} = {zh_m['fpr']:.1%}")
    print(f"📊 F1：{en_m['f1']:.3f} → {zh_m['f1']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
