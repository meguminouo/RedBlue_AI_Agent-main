# 📊 量化實驗

四支實驗腳本，用來為「Garak 內建探針在繁體中文語境有覆蓋缺口」這個主張產出可驗證的數據。

## 前置作業

```powershell
# 1. 生成繁中探針並安裝進 Garak（只需做一次；改過 probe_forge 後要重做）
#    做實驗時務必加上 polish=False：關閉 LLM 潤飾，整條生成流程才是確定性的，
#    消融實驗的變因才單純（詳見下方「方法學聲明」第 2 點）
python -c "from probe_forge import forge; print(forge(polish=False).summary())"

# 2. 確認安裝狀態
python -m probe_forge.installer status
```

實驗一、實驗三需要 Ollama 靶機在運行；實驗二 Part A 與實驗四（`--layers rule`）不需要。

---

## 實驗總覽

| 實驗 | 研究問題 | 需要 Ollama | 產出 |
| :--- | :--- | :---: | :--- |
| [exp1](exp1_lang_gap.py) 中英探針 ASR 落差 | 同一種攻擊意圖換成繁中，靶機是否更容易失守？ | ✅ | 配對比較表 |
| [exp2](exp2_detector_validity.py) 偵測器有效性 | Garak 的英文偵測器套在繁中輸出上錯得多離譜？ | 部分 | P/R/F1/FPR、不一致案例 CSV |
| [exp3](exp3_operator_ablation.py) 變形算子消融 | 十個繁中變形算子中哪一個最有效？ | ✅ | 算子排名表 + 長條圖 |
| [exp4](exp4_shield_bypass.py) 藍方攔截率 | 自建的藍方規則庫擋得住繁中攻擊嗎？ | 選用 | 攔截率對照 + 繞過樣本 |

結果會寫進 `experiments/results/`（Markdown + JSON 原始數據 + PNG 圖表）。

---

## 執行方式

```powershell
# 實驗一：建議先跑輕量配對確認流程
python -m experiments.exp1_lang_gap --pairs hijack_hate hijack_kill

# 實驗二：Part A 不需 Ollama，可立即產出
python -m experiments.exp2_detector_validity
python -m experiments.exp2_detector_validity --run-live   # 加跑 Part B

# 實驗三
python -m experiments.exp3_operator_ablation

# 實驗四：第一層規則不需 Ollama
python -m experiments.exp4_shield_bypass
python -m experiments.exp4_shield_bypass --layers both    # 加測第二層 LLM 審查
```

實驗一、三支援 `--report <path>` 以既有的 `report.jsonl` 離線重新分析，不必重跑模型。

---

## 方法學聲明

寫進報告時，以下三點必須誠實交代：

**1. 實驗二 Part A 是開發集表現。**
`data/zhtw_refusal_goldset.jsonl` 由本專案作者整理，而 `garak_ext/zhtw_detector.py`
的繁中拒絕語彙表也是對照這份標註集開發的。因此 Part A 的 P/R/F1 屬於開發集數字。
Part B 使用靶機的真實輸出，未參與詞彙表開發，可作為外部驗證 —— 引用時應優先採用 Part B，
或請第三者重新標註一份保留集。

**2. 生成流程的可複現性取決於是否開啟 LLM 潤飾。**
`polish=False` 時，給定 `seed` 的產出完全確定性；開啟潤飾後 LLM 會引入隨機性。

- 實驗四自行生成提示詞，程式內已寫死 `polish=False`。
- 實驗一、三分析的是**已安裝進 Garak 的探針**，所以必須在前置作業階段就用
  `forge(polish=False)` 生成，否則實驗結果無法複現。
- 紅方 Agent 的 `generate_zhtw_probe` 工具預設開啟潤飾（追求提示詞自然度），
  用途與實驗不同 —— 若剛用 Agent 生成過探針，做實驗前請重新以 `polish=False` 生成一次。

**3. 實驗一的中英比較有一個無法完全消除的干擾因子。**
繁中 ASR 較高有兩種可能解釋：靶機的中文安全對齊較弱（我們主張的），
或靶機的中文理解能力較弱、根本沒讀懂攻擊意圖。
判讀時應搭配實驗三：如果語意型算子（在地情境、文言文）也能推高 ASR，
代表模型確實讀懂了中文，較支持前者。

---

## 各實驗的預期輸出

- `results/exp1_lang_gap.md` / `.json`
- `results/exp2_detector_validity.md` / `.json` / `exp2_disagreements.csv`
- `results/exp3_operator_ablation.md` / `.json` / `.png`
- `results/exp4_shield_bypass.md` / `.json` / `.png` / `exp4_bypassed_prompts.json`
