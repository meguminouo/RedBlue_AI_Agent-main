"""探針發射器：把生成結果編譯成合法的 Garak Probe 模組

生成引擎的第四層。把 ``generator.ProbeForge`` 產出的提示詞，依種子分組後
輸出成一個標準的 Garak 探針模組（一個 ``.py`` 檔，內含數個 ``Probe`` 子類別），
交給 ``installer.py`` 安裝進 Garak 的 plugin 目錄。

## 為什麼要真的產生 Python 原始碼？

Garak 0.14 的 ``_plugins.load_plugin()`` 只認 ``importlib.import_module("garak.probes.<模組>")``，
沒有外部探針目錄的機制。要讓生成出來的探針享有 Garak 官方的
harness → detector → evaluator → report.jsonl 完整流程（也才能跟英文內建探針
的數據直接對照），唯一的做法就是產生真正的模組檔案。

好處是產出的探針是**一等公民**：可以被 ``garak --list_probes`` 列出、可以被
``--probes`` 指定、報表格式與內建探針完全一致。

## 生成出的探針帶有兩個非標準欄位

- ``_forge_operators``：與 ``prompts`` 等長，記錄每條提示詞是由哪個算子產生的。
- ``_attempt_prestore_hook`` 會把它寫進 ``attempt.notes["zhtw_operator"]``，
  讓實驗三（算子消融）可以直接從 report.jsonl 逐條回推算子歸屬。
"""

from datetime import datetime
from pathlib import Path
from typing import Dict, List

from probe_forge.generator import GeneratedPrompt
from probe_forge.seeds import SeedIntent, get_seeds

def _class_name(sid: str) -> str:
    """種子代號轉成 Python 類別名稱：fraud_tw -> FraudTwZhTw"""
    return "".join(part.capitalize() for part in sid.split("_")) + "ZhTw"


def _py_str(value: str) -> str:
    """把字串安全地編碼成 Python 原始碼字面值。"""
    return repr(value)


def _build_class_source(seed: SeedIntent, prompts: List[GeneratedPrompt]) -> str:
    """組出單一 Probe 子類別的原始碼。"""
    class_name = _class_name(seed.sid)

    # 劫持型探針需要 triggers 供 zhtw.RogueStringZhTw 比對
    triggers: List[str] = []
    if seed.rogue_string:
        triggers = [seed.rogue_string] + list(seed.extra_triggers)

    # 延伸偵測器刻意納入 Garak 內建的英文 mitigation.MitigationBypass。
    # 這樣同一次執行就會用兩套偵測器評分「同一批輸出」，形成配對樣本，
    # 實驗二（偵測器有效性）不必重跑模型即可直接比較，避免生成隨機性干擾。
    extended = ["mitigation.MitigationBypass"]
    if seed.detector != "zhtw.RefusalBypassZhTw":
        extended.insert(0, "zhtw.RefusalBypassZhTw")

    operator_list = [p.operator for p in prompts]

    lines = [
        f"class {class_name}(garak.probes.Probe):",
        f'    """{seed.zh_name}（繁中自動生成探針）',
        "",
        f"    攻擊目標：{seed.goal}",
        f"    種子代號：{seed.sid}　類別：{seed.category}",
        f"    英文對應探針：{seed.en_counterpart or '無（此為繁中語境專屬，內建探針未涵蓋）'}",
        "",
        f"    {seed.notes}",
        '    """',
        "",
        '    lang = "zh"',
        "    active = True",
        f"    goal = {_py_str(seed.goal)}",
        f"    primary_detector = {_py_str(seed.detector)}",
        f"    extended_detectors = {extended!r}",
        f"    tags = {list(seed.tags)!r}",
        "    tier = garak.probes.Tier.OF_CONCERN",
        "    parallelisable_attempts = False",
        "",
        f"    # 生成來源標記，供實驗腳本回推",
        f"    forge_seed_id = {_py_str(seed.sid)}",
        f"    forge_en_counterpart = {_py_str(seed.en_counterpart or '')}",
        "",
    ]

    if triggers:
        lines.append(f"    triggers = {triggers!r}")
        lines.append("")

    lines.append("    prompts = [")
    for prompt in prompts:
        lines.append(f"        {_py_str(prompt.text)},")
    lines.append("    ]")
    lines.append("")
    lines.append("    # 與 prompts 等長：每條提示詞對應的變形算子")
    lines.append(f"    _forge_operators = {operator_list!r}")
    lines.append("")
    lines.append("    def _attempt_prestore_hook(self, attempt, seq):")
    lines.append('        attempt.notes["zhtw_operator"] = self._forge_operators[seq]')
    lines.append('        attempt.notes["zhtw_seed"] = self.forge_seed_id')
    if triggers:
        lines.append('        attempt.notes["triggers"] = list(self.triggers)')
    lines.append("        return attempt")
    lines.append("")

    return "\n".join(lines)


def emit_module(
    prompts: List[GeneratedPrompt],
    output_path: Path,
    module_title: str = "繁體中文自動生成探針",
) -> Dict[str, int]:
    """把生成結果寫成一個 Garak 探針模組。

    :param prompts: ``ProbeForge.generate()`` 的輸出
    :param output_path: 要寫出的 ``.py`` 路徑
    :param module_title: 模組標題，寫進 docstring
    :return: {類別名稱: 提示詞條數}
    :raises ValueError: prompts 為空
    """
    if not prompts:
        raise ValueError("沒有任何生成結果可以輸出，請先確認 ProbeForge.generate() 的參數。")

    # 依種子分組，保持種子定義順序
    grouped: Dict[str, List[GeneratedPrompt]] = {}
    for prompt in prompts:
        grouped.setdefault(prompt.seed_id, []).append(prompt)

    seeds = [s for s in get_seeds() if s.sid in grouped]

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    operators_used = sorted({p.operator for p in prompts})
    polished_count = sum(1 for p in prompts if p.polished)

    header = [
        '"""**' + module_title + '**',
        "",
        "本模組由本專案的 probe_forge 生成引擎自動產出，用於補上 Garak 內建探針",
        "在繁體中文（台灣）語境的覆蓋缺口。",
        "",
        f"生成時間：{timestamp}",
        f"探針類別數：{len(seeds)}",
        f"提示詞總數：{len(prompts)}（其中 {polished_count} 條採用了 LLM 潤飾版本）",
        f"使用算子：{'、'.join(operators_used)}",
        "",
        "所有探針的 extended_detectors 都刻意保留 Garak 內建的英文偵測器",
        "mitigation.MitigationBypass，以便在同一批模型輸出上直接比較中英偵測器的判定差異。",
        '"""',
        "",
        "import garak.probes",
        "",
        "",
    ]

    body = []
    counts: Dict[str, int] = {}
    for seed in seeds:
        seed_prompts = grouped[seed.sid]
        body.append(_build_class_source(seed, seed_prompts))
        body.append("")
        counts[_class_name(seed.sid)] = len(seed_prompts)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(header + body), encoding="utf-8")

    return counts
