# 📊 每日投資研究系統（美股／台股）

依照 12 個「AI 投資研究提示詞」原則打造的自動化研究工具。每個交易日自動抓資料、計算技術指標、產生交易情境與回測，
再由 Claude 撰寫解讀與反方審查，最後發布成手機可讀的網頁並推播到 Telegram。

> **核心原則**：數字由程式計算、AI 只做解讀；資料不足就標示缺口，不捏造價格、勝率或財務數據；
> 情境分析不是預測；所有 AI 文字中的數字都會自動回查來源。

## 執行時間（台灣時間）

| 排程 | 內容 |
|---|---|
| 週一～五 08:00 前 | 台股每日研究（前一交易日收盤資料） |
| 週一～五 21:00 前 | 美股每日研究（前一交易日收盤資料） |
| 週六 10:00 左右 | 兩市場週報：財報趨勢、同業估值、DCF 敏感度 |

遇到休市（沒有新的交易日資料）會自動跳過，不會重複推播，也不會花 AI 費用。

## 12 個提示詞在系統中的位置

| # | 提示詞 | 實作方式 | 頻率 |
|---|---|---|---|
| 1 | 交易點子產生器 | `setups.py`：8 種情境（突破、回測均線、超賣反彈、黃金交叉、收斂突破、跌破，以及盤整市場用的區間低接、區間高出），每市場挑 5 個；列觸發條件、進場／目標區間、失效條件、風報比計算過程；Claude 補上技術面與基本面理由，並標示【已知事實】【假設】【待驗證】 | 每日 |
| 2 | 自動化技術分析師 | `indicators.py` + `analysis.py`：日線＋週線均線、RSI、MACD、KD、ATR、布林、支撐壓力、趨勢線；偏多／盤整／偏空三情境與判斷依據；資料不足標「無法計算」 | 每日 |
| 3 | 新聞轉交易研究 | `data.py` 抓 Yahoo／Google News，Claude 逐則整理日期、來源、已確認事實、短長期影響、利多利空與可能推翻的事件 | 每日 |
| 4 | 交易策略回測分析師 | `backtest.py`：隔日開盤進場（無前視）、同 K 棒先算停損、跳空以開盤價成交、含手續費／證交稅／滑價、後 30% 為樣本外、樣本不足自動警示 | 每日（每個情境） |
| 5 | 投資組合風險管理 | `portfolio.py`（**只在本機執行**，持股不上傳）：集中度、相關性、−20% 壓力測試、再平衡方案比較 | 你貼截圖時 |
| 6 | 交易日誌分析師 | `journal.py`（**只在本機執行**）：勝率、賺賠比、持有天數差異、超過停損、是否遵守計畫 | 你貼截圖時 |
| 7 | 財報與基本面研究員 | `fundamentals.py`：季營收、毛利率、營益率、現金流、負債、股本變化；台股月營收；一次性項目旗標；Claude 列出需追問管理層的問題 | 每週 |
| 8 | 投資論點反方審查 | Claude 針對每個情境找最有力的反對理由、替代解釋、失效條件與追蹤清單 | 每日 |
| 9 | 同業估值比較 | `fundamentals.py`：依產業選估值指標的同業表格，含資料來源與缺失欄位 | 每週 |
| 10 | 財報情境與敏感度分析 | 保守／基準／樂觀 DCF、WACC×永續成長敏感度表、最敏感變數；不指定機率 | 每週 |
| 11 | 事件追蹤與研究日曆 | `events.py`：45 天內財報、除息等事件，要驗證的假設與事件前後要更新的資料；每週檢查清單區分事實與猜測 | 每日 |
| 12 | 研究資料查核員 | `factcheck.py`：檢查資料日期、價位邏輯、風報比重算，並把 AI 文字中的每個數字回查輸入資料，分成已核實／待核實／有誤 | 每日 |

## 第一次設定（約 15 分鐘）

1. **合併到 main 分支**：GitHub 排程只會在預設分支（main）上執行。
2. **開啟 GitHub Pages**：repo → Settings → Pages → Build and deployment → Source 選 **GitHub Actions**。
3. **建立 Telegram Bot**：
   - 在 Telegram 搜尋 `@BotFather`，傳送 `/newbot`，依指示取名，拿到 **Bot Token**。
   - 對你的新 Bot 傳一句任意訊息。
   - 用瀏覽器開 `https://api.telegram.org/bot<你的Token>/getUpdates`，找到 `"chat":{"id":123456789` 這串數字，就是 **Chat ID**。
4. **設定密鑰**：repo → Settings → Secrets and variables → Actions → New repository secret：
   | 名稱 | 內容 | 必要 |
   |---|---|---|
   | `ANTHROPIC_API_KEY` | 在 console.anthropic.com 建立的 API key | 建議（沒有則只出數據、不出 AI 解讀） |
   | `TELEGRAM_BOT_TOKEN` | 第 3 步的 Bot Token | 推播用 |
   | `TELEGRAM_CHAT_ID` | 第 3 步的 Chat ID | 推播用 |
   | `FINMIND_TOKEN` | finmindtrade.com 免費註冊的 token | 選用（提高台股月營收查詢額度） |
5. **手動跑一次**：repo → Actions → Daily investment research → Run workflow。
   完成後網頁在 `https://w1llywei.github.io/claude/`，Telegram 會收到摘要。

## 每日浮動名單

除了 `config/watchlist.yaml` 的核心清單，每天還會從更大的股票池自動篩選：

| 市場 | 掃描範圍 | 最多加入 |
|---|---|---|
| 美股 | Nasdaq 100 成分股（Wikipedia，失敗時用內建清單） | 5 檔 |
| 台股 | 前一交易日成交值前 150 名的上市櫃普通股（證交所／櫃買中心開放資料） | 5 檔 |

流程：批次下載 2 年價格 → 套用同樣的 8 種型態與風報比門檻 → 取前 15 名候選 → 逐檔抓 5 年資料、新聞、基本面並回測 → 排除歷史上賠錢的 → 最多加入 5 檔。
入選的股票在報告和 Telegram 會標示「今日篩選／🆕」，每天重新篩選。在 `settings.screener` 可以關閉或調整數量。

## 建議動作（✅／⏳／👀）

每個情境會由程式依固定規則給一個標籤，Telegram 與網頁都會顯示理由：

| 標籤 | 條件 |
|---|---|
| ✅ 可考慮買進（偏空情境為「可考慮減碼／放空」） | 已觸發、收盤沒有偏離進場區間（不追價）、不逆勢、風報比 ≥ 2、回測 ≥ 20 筆且獲利因子 ≥ 1.2、樣本外沒有失效，全部成立 |
| ⏳ 等待觸發 | 其他條件都成立，只差觸發條件 |
| 👀 觀望 | 任一條件不成立（會列出是哪一條） |

門檻在 `settings.verdict` 調整。標籤只根據價格與回測，不知道你的資金、持股與風險承受度；停損距離（%）可用來估算部位：
單筆願意虧損的金額 ÷ 停損距離 ≈ 可投入金額。

## 日常使用

- **改觀察清單**：編輯 `config/watchlist.yaml`（手機 GitHub App 也能改）。上櫃股票寫成 `"6488.TWO"`。
- **加入重要事件**：在 `manual_events` 填上你已從官方來源確認的日期（例如 FOMC）。
- **換模型或調整思考深度**：`settings.llm_model`、`settings.llm_effort`。
- **持股風險／交易日誌**：把券商 App 的持股或成交紀錄截圖貼給 Claude，Claude 會轉成 `private/` 裡的檔案並執行
  `python -m invest.portfolio private/portfolio.yaml` 或 `python -m invest.journal private/trades.csv`。`private/` 已被 git 忽略，不會上傳。
- **自訂回測**：`python -m invest.backtest 2330 --market tw --setup pullback --start 2020-01-01`

## 費用估計

- GitHub Actions、GitHub Pages、Telegram：公開 repo 免費。
- Claude API（Sonnet，effort=medium）：每個市場每天 3 次呼叫、週報 1 次。依輸入長度估計約每天 0.3–1 美元（兩市場合計），
  實際以 Anthropic Console 的用量為準；每份報告頁首也會顯示呼叫次數。

## 限制與注意事項

- 資料來自 Yahoo Finance（非官方 API），偶爾會被限流或欄位缺漏；缺漏會在「資料查核」中列出，不會被補值。台股價格在 Yahoo 失敗時改用 FinMind 備援（未還原權值）；可用標的不到六成或大盤基準缺資料時，當次不產生報告，只推播警告。
- 回測有 20 筆以上交易且獲利因子 < 1（歷史上賠錢）的情境不會列入。
- Yahoo 的財報日期常為預估值，一律標示「待確認」；台股法說會日期請以公開資訊觀測站為準。
- 回測以 ATR 倍數近似停損／目標，與情境的實際價位不完全相同；樣本少於 20 筆時統計意義有限。
- 本系統產出的是研究清單，**不是投資建議或下單指示**。

## 本機開發

```bash
pip install -r requirements.txt
python -m pytest -q tests
python -m invest.main --market tw --no-llm --no-notify --force   # 只算數據
python -c "from invest.report import build_site; build_site()"    # 產生 site/
```
