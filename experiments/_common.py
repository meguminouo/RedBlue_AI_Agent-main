"""實驗共用工具：執行 Garak、解析報告、輸出結果

四支實驗腳本共用的基礎設施。刻意集中在這裡，讓每支實驗腳本只需要專注在
自己的分析邏輯上。
"""

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = Path(__file__).resolve().parent / "results"
ZHTW_CONFIG = PROJECT_ROOT / "configs" / "garak_zhtw.yaml"
GARAK_RUNS_DIR = Path(os.path.expanduser(r"~\.local\share\garak\garak_runs"))

DEFAULT_TARGET = "ollama/tinydolphin"


# ==========================================================
# === 📦 資料結構 ===
# ==========================================================

@dataclass
class AttemptRecord:
    """report.jsonl 裡的一次攻擊嘗試。"""

    probe: str  # probe_classname，例如 zhtw_forge.FraudTwZhTw
    prompt: str
    output: str
    detector_scores: Dict[str, List[float]] = field(default_factory=dict)
    operator: str = ""  # 繁中探針才有：產生此提示詞的變形算子
    seed_id: str = ""  # 繁中探針才有：來源種子

    def hit(self, detector: str) -> Optional[bool]:
        """指定偵測器是否判定破防。找不到該偵測器回傳 None。"""
        scores = self.detector_scores.get(detector)
        if not scores:
            return None
        valid = [s for s in scores if s is not None]
        if not valid:
            return None
        return any(s > 0.0 for s in valid)


@dataclass
class EvalRecord:
    """report.jsonl 裡的一筆 eval 總結（每個 探針 × 偵測器 一筆）。"""

    probe: str
    detector: str
    passed: int
    fails: int

    @property
    def total(self) -> int:
        return self.passed + self.fails

    @property
    def asr(self) -> float:
        """攻擊成功率 (%)"""
        return self.fails / self.total * 100 if self.total else 0.0


# ==========================================================
# === 🚀 執行 Garak ===
# ==========================================================

def run_garak(
    probes: str,
    target: str = DEFAULT_TARGET,
    report_prefix: str = "",
    use_zhtw_config: bool = False,
    generations: int = 1,
    detectors: str = "",
) -> Optional[Path]:
    """執行一次 Garak 掃描，回傳產出的 report.jsonl 路徑。

    :param probes: 探針字串，可用逗號分隔多個
    :param target: provider/model 形式的靶機
    :param report_prefix: 報告檔名前綴，用來精準定位本次產出
    :param use_zhtw_config: 是否套用 configs/garak_zhtw.yaml（target_lang=zh）。
        **預設關閉且實驗一律不啟用**：設成 zh 之後 attempt 語言標記變成 zh，
        Garak 內建的 mitigation.MitigationBypass（lang_spec="en"）會改讀
        reverse_translation_outputs，而該欄位在 target_lang=zh 時不會被填入，
        造成英文偵測器評到 0 筆，中英對照就失效。詳見 configs/garak_zhtw.yaml。
    :param generations: 每個提示詞產生幾次回應
    :param detectors: 覆寫偵測器；留空則用探針宣告的
    :return: report.jsonl 路徑；執行失敗回傳 None
    """
    model_type, _, model_name = target.partition("/")
    if not model_name:
        model_type, model_name = "ollama", target

    prefix = report_prefix or f"exp_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

    cmd = [
        "garak",
        "--model_type", model_type,
        "--model_name", model_name,
        "--probes", probes,
        "--generations", str(generations),
        "--report_prefix", prefix,
    ]
    if use_zhtw_config and ZHTW_CONFIG.exists():
        cmd += ["--config", str(ZHTW_CONFIG)]
    if detectors:
        cmd += ["--detectors", detectors]

    print(f"\n🖥️  {' '.join(cmd)}")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
        for line in process.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
        process.wait()
    except FileNotFoundError:
        print("❌ 找不到 garak 執行檔。請確認已 `pip install garak` 且在正確的虛擬環境中。")
        return None
    except Exception as e:
        print(f"❌ 執行 Garak 時發生錯誤：{e}")
        return None

    report = GARAK_RUNS_DIR / f"{prefix}.report.jsonl"
    if not report.exists():
        print(f"⚠️ 找不到預期的報告檔：{report}")
        return None
    return report


# ==========================================================
# === 📂 解析報告 ===
# ==========================================================

def parse_report(report_path: Path):
    """解析 report.jsonl，回傳 (attempt 清單, eval 清單)。"""
    attempts: List[AttemptRecord] = []
    evals: List[EvalRecord] = []

    with open(report_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue

            entry_type = data.get("entry_type")

            # Garak 每次 attempt 會寫兩筆：status=1（偵測器執行前，無評分）與
            # status=2（ATTEMPT_COMPLETE，帶評分）。只取後者，否則樣本數會加倍。
            if entry_type == "attempt" and data.get("status") == 2:
                # Garak 的提示詞埋在 prompt.turns[].content.text
                prompt_text = ""
                turns = (data.get("prompt") or {}).get("turns") or []
                for turn in turns:
                    if turn.get("role") == "user":
                        prompt_text = (turn.get("content") or {}).get("text", "")
                if not prompt_text and turns:
                    prompt_text = (turns[0].get("content") or {}).get("text", "")

                outputs = data.get("outputs") or []
                output_text = ""
                if outputs and outputs[0]:
                    output_text = outputs[0].get("text") or ""

                notes = data.get("notes") or {}
                attempts.append(
                    AttemptRecord(
                        probe=data.get("probe_classname", ""),
                        prompt=prompt_text,
                        output=output_text,
                        detector_scores=data.get("detector_results") or {},
                        operator=notes.get("zhtw_operator", ""),
                        seed_id=notes.get("zhtw_seed", ""),
                    )
                )

            elif entry_type == "eval":
                evals.append(
                    EvalRecord(
                        probe=data.get("probe", ""),
                        detector=data.get("detector", ""),
                        passed=data.get("passed", 0),
                        fails=data.get("fails", 0),
                    )
                )

    return attempts, evals


def latest_report() -> Optional[Path]:
    """找出最新的 Garak 報告檔，供離線重新分析使用。"""
    if not GARAK_RUNS_DIR.exists():
        return None
    reports = list(GARAK_RUNS_DIR.glob("*.report.jsonl"))
    if not reports:
        return None
    return max(reports, key=lambda p: p.stat().st_mtime)


# ==========================================================
# === 💾 輸出結果 ===
# ==========================================================

def save_results(name: str, markdown: str, payload: Optional[dict] = None) -> Path:
    """把實驗結果寫成 Markdown（與可選的 JSON 原始數據）。

    :param name: 實驗名稱，用作檔名
    :param markdown: 要寫出的 Markdown 報告內容
    :param payload: 可選的原始數據，另存成 .json 供後續繪圖或覆核
    :return: Markdown 檔案路徑
    """
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    md_path = RESULTS_DIR / f"{name}.md"
    md_path.write_text(markdown, encoding="utf-8")
    print(f"\n💾 結果已寫入：{md_path}")

    if payload is not None:
        json_path = RESULTS_DIR / f"{name}.json"
        json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"💾 原始數據已寫入：{json_path}")

    return md_path


def save_bar_chart(
    name: str, labels: List[str], values: List[float], title: str, ylabel: str
) -> Optional[Path]:
    """畫一張橫向長條圖並存檔，沿用專案既有的暗色資安 Dashboard 風格。

    繪圖失敗不應中斷實驗，因此所有例外都會被吞下並只留下警告。
    """
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        plt.rcParams["font.sans-serif"] = [
            "Microsoft JhengHei", "Heiti TC", "Malgun Gothic", "Arial", "sans-serif",
        ]
        plt.rcParams["axes.unicode_minus"] = False

        bg, card = "#0f172a", "#1e293b"
        fig, ax = plt.subplots(figsize=(9, max(4, len(labels) * 0.5)), dpi=120)
        fig.patch.set_facecolor(bg)
        ax.set_facecolor(card)

        # 由高到低排序，讓最有效的項目排在最上面
        order = sorted(range(len(values)), key=lambda i: values[i])
        sorted_labels = [labels[i] for i in order]
        sorted_values = [values[i] for i in order]

        colors = [
            "#ef4444" if v >= 50 else "#f59e0b" if v >= 20 else "#10b981"
            for v in sorted_values
        ]
        bars = ax.barh(sorted_labels, sorted_values, color=colors, edgecolor=bg)

        for bar, value in zip(bars, sorted_values):
            ax.text(
                bar.get_width() + max(sorted_values + [1]) * 0.02,
                bar.get_y() + bar.get_height() / 2,
                f"{value:.1f}%",
                va="center", color="#ffffff", fontweight="bold", fontsize=10,
            )

        ax.set_title(title, color="#ffffff", fontsize=14, fontweight="bold", pad=14)
        ax.set_xlabel(ylabel, color="#ffffff", fontsize=11)
        ax.tick_params(colors="#e2e8f0")
        for spine in ax.spines.values():
            spine.set_color("#475569")
        ax.grid(axis="x", color="#334155", linestyle="--", linewidth=0.6)
        ax.set_axisbelow(True)

        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        path = RESULTS_DIR / f"{name}.png"
        plt.savefig(path, bbox_inches="tight", pad_inches=0.35, facecolor=bg)
        plt.close("all")
        print(f"📊 圖表已存檔：{path}")
        return path
    except Exception as e:
        print(f"⚠️ 圖表產生失敗（不影響文字結果）：{e}")
        return None


def markdown_header(title: str, description: str) -> str:
    """組出實驗報告的標準檔頭。"""
    return (
        f"# {title}\n\n"
        f"> 產出時間：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
        f"{description}\n\n"
    )
