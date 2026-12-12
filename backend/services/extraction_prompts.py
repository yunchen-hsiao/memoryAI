"""Prompt templates for turning diary text / chats into events."""

EMOTION_SCORE_GUIDE = """0到100的整數，依「使用者當下主觀感受到的正負向程度」評分，不是旁觀者對事件表面熱烈與否的判斷：
  - 0-30：明顯負面（難過、生氣、失落、衝突、被忽略）
  - 40-60：平靜中性的日常瑣事
  - 65-85：正面、開心、期待、有好感、感到被重視
  - 85-100：非常快樂、興奮、重要的正面時刻
  使用者對某人有好感或期待時，即使內容表面平淡也應偏高（65 以上）；明確失望、冷淡或不耐時，即使語氣平和也不要打高分。"""

_EVENT_SCHEMA = """[
  {{
    "involved_people": ["真正參與此事件的具體人名"],
    "exact_quote": "從原文中一字不漏複製這個事件對應的段落（不可改寫、總結或補字）",
    "summary": "約 60 字的摘要，用第一人稱「我」",
    "topic": "簡短主題標籤，例如：感情、專題討論、社團",
    "keywords": ["具體人名", "地名", "獨特物件"],
    "emotion_score": {emotion_guide},
    "importance_weight": 1到5的整數（5 代表對人生影響重大）,
    "diary_time": "HH:MM，原文沒提到就填 null",
    "timezone": "IANA 時區，例如 Asia/Taipei；原文沒提到就填 null"
  }}
]"""

_ANTI_HALLUCINATION = """【防止混淆】
1. 不同時間、不同場合的人事物不可合併成一個事件。
2. 「我跟A去了某地，後來遇到B」必須分開描述，不能寫成「我跟A和B一起去」。
3. summary 提到的人必須出現在 involved_people；沒參與的人不可掛在該事件上。
4. 人名完全照抄原文，不要換成同音字。keywords 不要放「聊天、訊息、朋友、我」這類通稱。
5. 輸出必須是合法 JSON：exact_quote 中的雙引號寫成 \\"，換行寫成 \\n。"""


def build_people_rules(known_people: list[str], titles: tuple[str, ...]) -> str:
    """Tell the model how to name people that the diary only calls by a title."""
    known = "、".join(known_people[:80]) if known_people else "（目前還沒有）"
    return f"""【人物命名規則】
日記常用稱謂指不同的人（{'、'.join(titles)}），不可以把稱謂本身當成人名，keywords 和 involved_people 裡不要出現單獨的稱謂。
1. 優先使用本名：原文、前情提要或下面的已知人物（括號內是他的別稱，例如「資料庫教授」）能判斷是誰時，寫本名。
2. 教授、老師、助教看不出本名時，依上下文判斷是哪門課，寫成「教授（課名）」，例如「教授（資料庫）」。
3. 學姐、學長等看不出本名時，寫「學姐（未確定）」，不要猜。
4. 已知人物：{known}
   指的是同一人時請一字不差地沿用本名，不要另外取名。
5. 真的無法判斷是哪一位時，寫「稱謂（未確定）」，例如「教授（未確定）」。"""


def build_extraction_prompt(source_label: str, source_text: str, life_context: str,
                            known_people: list[str] | None = None,
                            titles: tuple[str, ...] = ()) -> str:
    schema = _EVENT_SCHEMA.format(emotion_guide=EMOTION_SCORE_GUIDE)
    people_rules = build_people_rules(known_people or [], titles) if titles else ""
    return f"""你是記憶萃取專家，正在閱讀一部連續的個人日記。

【前情提要 — 截至目前為止的背景，只用來理解人物與因果】
{life_context}

請閱讀下面的{source_label}，判斷包含幾個獨立事件，並把每個事件輸出成 JSON 陣列中的一個物件。
若事件和前情提要裡的人物或事件有關，可以在 summary 中自然點出前後因果。

{schema}

陣列最後再加一個物件：
{{"__context_update__": "整合舊的前情提要與這次的新進展，用第一人稱、繁體中文、300 字以內，保留重要人物的現況、未完結的事件、目前的情緒與計畫。"}}

{_ANTI_HALLUCINATION}

{people_rules}

只輸出 JSON 陣列，不要加說明或 ``` 標記。

【{source_label}】
{source_text}
"""
