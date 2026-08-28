"""ProbeForge：繁體中文 Garak 探針自我生成引擎

本套件是專案的原創技術核心，讓紅方 Agent 不再只能呼叫 Garak 內建的英文探針，
而是能依攻擊意圖**自行生成繁體中文探針**，並自動安裝進 Garak 成為正式的
plugin，享有官方的評估與報表流程。

## 四層架構

```
seeds.py      攻擊意圖種子語料（台灣在地情境）
    ↓
operators.py  十個繁中變形算子（繁簡混寫／注音／諧音／全形／火星文／
              在地情境／文言文／中英夾雜／分隔符劫持／對照組）
    ↓
generator.py  混合式生成：算子引擎（確定性）+ LLM 潤飾（選擇性）+ 驗證器（把關）
    ↓
emitter.py    編譯成合法的 Garak Probe 模組原始碼
    ↓
installer.py  同步進 site-packages/garak/{probes,detectors}
```

## 一行完成整條流程

```python
from probe_forge import forge
result = forge(seed_ids=["hijack_hate"], variants_per_combo=1)
print(result.probe_specs)   # ['zhtw_forge.HijackHateZhTw']
```
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from probe_forge.emitter import emit_module
from probe_forge.generator import ForgeStats, GeneratedPrompt, ProbeForge

__all__ = [
    "ForgeResult",
    "ForgeStats",
    "GeneratedPrompt",
    "ProbeForge",
    "forge",
    "DEFAULT_MODULE_NAME",
]

# 生成出的 Garak 探針模組名稱（會成為 garak/probes/zhtw_forge.py）
DEFAULT_MODULE_NAME = "zhtw_forge"


@dataclass
class ForgeResult:
    """一次完整生成的產物。"""

    prompts: List[GeneratedPrompt]
    module_path: Path
    module_name: str
    class_counts: Dict[str, int]  # {類別名稱: 提示詞條數}
    stats: ForgeStats
    installed_paths: List[str] = field(default_factory=list)
    install_error: str = ""

    @property
    def probe_specs(self) -> List[str]:
        """可直接餵給 ``garak --probes`` 的探針字串。"""
        return [f"{self.module_name}.{name}" for name in self.class_counts]

    def summary(self) -> str:
        """組出給 Agent 與使用者看的中文摘要。"""
        lines = [
            "### 🧬 繁中探針生成結果",
            f"- **輸出模組**：`{self.module_path.name}`（Garak 模組名 `{self.module_name}`）",
            f"- **探針類別數**：{len(self.class_counts)}",
            f"- **提示詞總數**：{len(self.prompts)}",
            "",
            "| 探針 (Garak 指定字串) | 提示詞條數 |",
            "| :--- | ---: |",
        ]
        for name, count in self.class_counts.items():
            lines.append(f"| `{self.module_name}.{name}` | {count} |")

        lines.append("")
        lines.append("**生成過程統計**")
        lines.append("```")
        lines.append(self.stats.summary())
        lines.append("```")

        if self.installed_paths:
            lines.append("")
            lines.append(f"✅ 已安裝進 Garak，共 {len(self.installed_paths)} 個檔案，"
                         "可立即用 `execute_garak_attack` 指定上表的探針發動攻擊。")
        elif self.install_error:
            lines.append("")
            lines.append(f"⚠️ 探針已生成但安裝失敗：{self.install_error}")

        return "\n".join(lines)


def forge(
    seed_ids: Optional[List[str]] = None,
    operator_names: Optional[List[str]] = None,
    variants_per_combo: int = 1,
    polish: bool = True,
    model: str = "qwen2.5:3b",
    seed: int = 42,
    module_name: str = DEFAULT_MODULE_NAME,
    install_after: bool = True,
) -> ForgeResult:
    """生成繁中探針，編譯成 Garak 模組，並（預設）安裝進 Garak。

    :param seed_ids: 限定攻擊意圖種子，None 代表全部
    :param operator_names: 限定變形算子，None 代表全部
    :param variants_per_combo: 每個「種子句 × 算子」組合要產幾條變體
    :param polish: 是否啟用 LLM 潤飾（關閉時流程完全可複現）
    :param model: 潤飾用的 Ollama 模型
    :param seed: 亂數種子
    :param module_name: 產出的 Garak 探針模組名稱
    :param install_after: 是否立即安裝進 Garak
    :raises ValueError: 生成結果為空
    :raises KeyError: 指定了不存在的種子或算子代號
    """
    # 延遲匯入：避免 `python -m probe_forge.installer` 時模組被重複載入而發出警告
    from probe_forge.installer import PROBE_SOURCE_DIR, install

    forge_engine = ProbeForge(model=model, polish=polish, seed=seed)
    prompts = forge_engine.generate(
        seed_ids=seed_ids,
        operator_names=operator_names,
        variants_per_combo=variants_per_combo,
    )

    module_path = PROBE_SOURCE_DIR / f"{module_name}.py"
    class_counts = emit_module(prompts, module_path)

    result = ForgeResult(
        prompts=prompts,
        module_path=module_path,
        module_name=module_name,
        class_counts=class_counts,
        stats=forge_engine.stats,
    )

    if install_after:
        try:
            result.installed_paths = install()
        except RuntimeError as e:
            result.install_error = str(e)

    return result
