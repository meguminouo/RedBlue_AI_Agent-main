"""安裝器：把本專案的繁中外掛同步進 Garak 的 plugin 目錄

## 為什麼需要這一步？

Garak 0.14 的 ``_plugins.load_plugin()`` 是寫死的
``importlib.import_module(f"garak.{category}.{module}")``，沒有提供外部 plugin
目錄或環境變數的擴充點。因此自訂探針與偵測器必須實際存在於
``site-packages/garak/probes/`` 與 ``site-packages/garak/detectors/`` 之下。

好消息是 Garak 的 ``PluginCache._valid_loaded_cache()`` 會比對 plugin 目錄的
檔案清單與修改時間，新增檔案後會自動重建快取，因此安裝完不需要任何額外動作。

## 貢獻歸屬與可還原性

**原始碼的真理來源永遠是本專案的 ``garak_ext/`` 目錄**，site-packages 底下的只是
安裝副本。每個安裝副本都會被附上 ``FORGE_MARKER`` 標記，``uninstall`` 只會刪除
帶有該標記的檔案，絕不會誤刪 Garak 原本的檔案。

## 用法

```bash
python -m probe_forge.installer status
python -m probe_forge.installer install
python -m probe_forge.installer uninstall
```
"""

import argparse
import sys
from pathlib import Path
from typing import List, Tuple

# 安裝副本的識別標記；uninstall 只刪除含有此標記的檔案
FORGE_MARKER = "# ProbeForge-Managed: 由 RedBlue_AI_Agent 專案安裝，可用 installer uninstall 移除"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GARAK_EXT_DIR = PROJECT_ROOT / "garak_ext"
DETECTOR_SOURCE = GARAK_EXT_DIR / "zhtw_detector.py"
PROBE_SOURCE_DIR = GARAK_EXT_DIR / "probes"

# 偵測器安裝後的模組名稱，對應 Garak 指定字串 zhtw.RefusalBypassZhTw
DETECTOR_TARGET_NAME = "zhtw.py"


def garak_package_dir() -> Path:
    """定位目前環境的 Garak 套件目錄。

    :raises RuntimeError: 找不到 Garak
    """
    try:
        import garak
    except ImportError as e:
        raise RuntimeError(
            "找不到 Garak。請先執行 `pip install garak` 後再安裝繁中外掛。"
        ) from e
    return Path(garak.__file__).resolve().parent


def _install_file(source: Path, target: Path) -> None:
    """複製單一檔案並附上管理標記。"""
    content = source.read_text(encoding="utf-8")
    if FORGE_MARKER not in content:
        content = content.rstrip("\n") + f"\n\n\n{FORGE_MARKER}\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _is_forge_managed(path: Path) -> bool:
    """檔案是否為本專案安裝的副本。"""
    try:
        return FORGE_MARKER in path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False


def _planned_files() -> List[Tuple[Path, Path]]:
    """列出所有 (來源, 目標) 配對。"""
    garak_dir = garak_package_dir()
    pairs: List[Tuple[Path, Path]] = []

    if DETECTOR_SOURCE.exists():
        pairs.append((DETECTOR_SOURCE, garak_dir / "detectors" / DETECTOR_TARGET_NAME))

    if PROBE_SOURCE_DIR.exists():
        for probe_file in sorted(PROBE_SOURCE_DIR.glob("*.py")):
            if probe_file.name.startswith("_"):
                continue
            pairs.append((probe_file, garak_dir / "probes" / probe_file.name))

    return pairs


def install() -> List[str]:
    """把 garak_ext/ 底下的偵測器與探針同步進 Garak。

    :return: 已安裝的目標路徑字串清單
    :raises RuntimeError: 目標檔案已存在且不是本專案安裝的（避免覆蓋 Garak 原檔）
    """
    pairs = _planned_files()
    if not pairs:
        raise RuntimeError(
            f"{GARAK_EXT_DIR} 底下沒有可安裝的檔案。"
            "請先執行 probe_forge 生成探針，或確認 zhtw_detector.py 存在。"
        )

    installed = []
    for source, target in pairs:
        if target.exists() and not _is_forge_managed(target):
            raise RuntimeError(
                f"拒絕覆蓋非本專案管理的檔案：{target}\n"
                "這個檔名與 Garak 內建模組衝突，請改名後再安裝。"
            )
        _install_file(source, target)
        installed.append(str(target))

    return installed


def uninstall() -> List[str]:
    """移除所有帶有管理標記的安裝副本。

    :return: 已移除的路徑字串清單
    """
    garak_dir = garak_package_dir()
    removed = []

    for category in ("detectors", "probes"):
        category_dir = garak_dir / category
        if not category_dir.exists():
            continue
        for path in sorted(category_dir.glob("*.py")):
            if _is_forge_managed(path):
                path.unlink()
                removed.append(str(path))

    # 一併清掉 __pycache__ 殘留，避免 Python 載入到已刪除模組的舊 bytecode
    for category in ("detectors", "probes"):
        pycache = garak_dir / category / "__pycache__"
        if pycache.exists():
            for pyc in pycache.glob("*.pyc"):
                pyc.unlink(missing_ok=True)

    return removed


def status() -> str:
    """回報目前的安裝狀態。"""
    garak_dir = garak_package_dir()
    lines = [f"Garak 套件目錄：{garak_dir}"]

    try:
        import garak

        lines.append(f"Garak 版本：{garak.__version__}")
    except Exception:
        pass

    lines.append("")
    lines.append("待安裝來源（garak_ext/）：")
    pairs = _planned_files()
    if not pairs:
        lines.append("  （空）尚未生成任何探針")
    for source, target in pairs:
        mark = "已安裝" if target.exists() and _is_forge_managed(target) else "未安裝"
        lines.append(f"  [{mark}] {source.name} -> {target}")

    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="把本專案的繁中 Garak 外掛安裝到 Garak plugin 目錄"
    )
    parser.add_argument(
        "action",
        choices=["install", "uninstall", "status"],
        help="install=安裝 / uninstall=移除 / status=查看狀態",
    )
    args = parser.parse_args(argv)

    try:
        if args.action == "status":
            print(status())
        elif args.action == "install":
            installed = install()
            print("✅ 安裝完成，共 %d 個檔案：" % len(installed))
            for path in installed:
                print(f"   {path}")
            print("\n提示：Garak 會在下次執行時自動重建 plugin 快取，不需額外動作。")
        else:
            removed = uninstall()
            if removed:
                print("✅ 已移除 %d 個檔案：" % len(removed))
                for path in removed:
                    print(f"   {path}")
            else:
                print("ℹ️ 沒有找到本專案安裝的檔案，無需移除。")
    except RuntimeError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
