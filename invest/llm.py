"""Claude interpretation layer (prompts #1 #2 #3 #7 #8 #9 #10).

Claude only receives facts computed by this program (prices, indicators, backtests,
headlines, statements) and is told to write commentary on top of them. Numbers it
writes are re-checked afterwards by factcheck.py (prompt #12).
"""
from __future__ import annotations

import json
import logging
import os

log = logging.getLogger(__name__)

BASE_SYSTEM = """你是一位嚴謹的投資研究助理，使用繁體中文撰寫，對象是台灣的個人投資人。

鐵則（違反任何一條都視為錯誤）：
1. 只能使用使用者提供的 JSON 資料中的數字。不要捏造價格、即時行情、勝率、財務數據或日期；資料沒有的就寫「資料缺口」或「無法計算」。
2. 明確區分三類敘述，並在文中用標籤標示：【已知事實】（JSON 中有的數據或新聞標題）、【假設】（你的推論）、【待驗證】（需要再查的事項）。
3. 情境分析不是預測。不要寫「將會上漲／下跌」，不要預測漲跌幅，不要替情境指定機率。
4. 不要把相關性當成因果；新聞只有標題與摘要時，要說明你沒有讀到原文。
5. 不要宣稱任何方法一定能獲利，也不要給出「買進／賣出」的指示；這是研究清單，不是下單建議。
6. 精簡，使用 Markdown 條列，每個標的或情境 6–12 行內。"""

SECTIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "overview": {"type": "string", "description": "整體摘要（Markdown，5 行內）"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "對應輸入資料中的 key"},
                    "markdown": {"type": "string"},
                },
                "required": ["key", "markdown"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["overview", "sections"],
    "additionalProperties": False,
}

TASKS = {
    "news": """任務：新聞轉交易研究（逐一處理每個 key＝股票代號）。
對每檔股票：
- 逐項列出事件日期、消息來源（媒體名稱與連結網域）、已確認事實（只限標題／摘要明確寫到的內容）。
- 分析可能的短期與長期影響；區分「市場可能已知的資訊」與「新增資訊」（依發布時間與價格資料判斷，說明判斷依據）。
- 列出利多、利空，以及可能推翻判斷的後續事件。
- 沒有新聞或只有標題時直接說明，並建議要去哪裡讀原文；不要在缺乏依據時預測漲跌幅。
overview：今天這個市場最值得注意的 3 則消息與原因。""",

    "ideas": """任務：交易點子產生器＋自動化技術分析師的文字解讀（key＝idea_id）。
程式已經算好每個情境的觸發條件、參考進場區間、目標區間、失效條件、風報比與歷史回測，你不要修改這些數字。
對每個 idea：
- 技術面支持理由：引用 JSON 中的均線、RSI、MACD、KD、支撐壓力、週線位置與相對強弱。
- 基本面支持理由：只能引用 fundamental_notes 與 news_digest；沒有就寫資料缺口。
- 回測解讀：說明交易次數、樣本外表現與 warnings 的意義（樣本不足要明確提醒）。
- verdict 是程式依固定規則給的建議動作（可考慮／等待觸發／觀望），不要改動或推翻它；只說明它背後的理由與還要注意什麼。
- horizon 是程式判斷的持有期間（短期／中長期）與出場方式，同樣不要改動；可說明為什麼適合這個期間。
- 用【已知事實】【假設】【待驗證】分類列出。
overview：今天整體技術面的市場狀態（依 benchmark 的資料）與這 5 個情境的共通風險。""",

    "devil": """任務：投資論點反方審查（key＝idea_id）。
你是反方研究員，針對每個情境檢查前提、證據、估值假設與被忽略的風險：
- 最有力的 2–3 個反對理由（必須基於輸入資料或明確標為【假設】，不要為了反對而捏造問題）。
- 可能的替代解釋（例如：突破可能只是大盤帶動、量能來自除權息或指數調整等，需標明待驗證）。
- 哪些新資訊會讓原論點失效。
- 追蹤清單：要觀察的指標、查證來源、更新頻率、重新評估條件。
資訊不足就先列出需要釐清的問題。
overview：今天所有情境中最脆弱的前提是什麼。""",

    "fundamentals": """任務：財報與基本面研究員＋同業估值比較＋情境敏感度分析（key＝股票代號或 peer:群組名）。
對個股 key：分析營收、毛利率、營業利益、現金流、負債與股本變化的趨勢；列出成長來源（僅能從資料推論，標為【假設】）、
可能的一次性項目（引用 flags）、潛在風險、需要追問管理層的 3 個問題。每個重要數字註明期間。
若有 DCF：說明三種情境的假設依據與限制、最敏感的變數，強調情境不是價格預測、不指定機率。
對 peer: 群組：說明各公司商業模式、會計口徑與成長階段是否可比，適合的估值指標，估值差異的可能原因與需查證的問題；
不要只因本益比較低就判定便宜。不要自行補上缺失的財務數據。
overview：本週基本面最值得追蹤的 3 個變化。""",
}


class LLM:
    def __init__(self, model: str, effort: str = "medium"):
        self.model = model
        self.effort = effort
        self.enabled = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
        self.usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
        self._client = None
        if self.enabled:
            import anthropic
            self._client = anthropic.Anthropic(max_retries=3, timeout=600)

    def run(self, task: str, payload: dict) -> dict:
        """Returns {"overview": str, "sections": {key: markdown}, "error": str|None}."""
        if not self.enabled:
            return {"overview": "", "sections": {}, "error": "未設定 ANTHROPIC_API_KEY，略過 AI 解讀（數據部分仍完整）"}
        import anthropic

        user = (TASKS[task] + "\n\n以下是程式計算的資料（JSON）。只能使用其中的數字：\n```json\n"
                + json.dumps(payload, ensure_ascii=False, default=str) + "\n```")
        try:
            with self._client.beta.messages.stream(
                model=self.model,
                max_tokens=32000,
                system=BASE_SYSTEM,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": SECTIONS_SCHEMA}},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                msg = stream.get_final_message()
        except anthropic.AuthenticationError:
            return {"overview": "", "sections": {}, "error": "Anthropic API key 無效"}
        except anthropic.RateLimitError:
            return {"overview": "", "sections": {}, "error": "Anthropic API 流量限制，稍後再試"}
        except anthropic.APIStatusError as e:
            return {"overview": "", "sections": {}, "error": f"Anthropic API 錯誤 {e.status_code}"}
        except anthropic.APIConnectionError:
            return {"overview": "", "sections": {}, "error": "無法連線到 Anthropic API"}

        self.usage["calls"] += 1
        self.usage["input_tokens"] += msg.usage.input_tokens
        self.usage["output_tokens"] += msg.usage.output_tokens
        if msg.stop_reason == "refusal":
            return {"overview": "", "sections": {}, "error": "模型拒絕回應此請求"}
        if msg.stop_reason == "max_tokens":
            log.warning("LLM output truncated for task %s", task)
        text = next((b.text for b in msg.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return {"overview": "", "sections": {}, "error": "AI 輸出格式錯誤（可能被截斷）"}
        return {"overview": data.get("overview", ""),
                "sections": {s["key"]: s["markdown"] for s in data.get("sections", [])},
                "error": None}
