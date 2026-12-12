# 重建 Neo4j 人物關係圖

## 先說結論

- **資料沒有遺失。** 所有記憶都在 Supabase；Neo4j 只是可以隨時重建的「關係索引」。
- **現在不設定 Neo4j 也能看人物關係圖。** 這個分支加入了自動備援：Neo4j 沒設定、被刪除或連不上時，
  人物關係圖、人物詳情、人物對比與聊天的人物檢索，都會改用 Supabase 資料即時計算（API 回應裡的
  `graph_source` 會顯示 `supabase`）。
- 想恢復 Neo4j（例如作品集要展示 Graph RAG），照下面步驟做，大約 10 分鐘。

## 為什麼會被刪掉

AuraDB Free 在 72 小時沒有活動後會自動暫停；暫停超過 30 天沒有恢復，instance 會被永久刪除，
刪除後無法救回。這是免費方案的政策，不是程式的問題。

## 重建步驟

1. 登入 <https://console.neo4j.io> → **New Instance** → 選 **AuraDB Free**。
2. 建立時會跳出 credentials，**立刻按下載**（`.txt` 檔）。密碼只顯示這一次。
3. 打開 `backend/.env`，把三個值換成新的：

   ```env
   NEO4J_URI=neo4j+s://xxxxxxxx.databases.neo4j.io
   NEO4J_USERNAME=neo4j
   NEO4J_PASSWORD=下載檔裡的密碼
   ```

4. 等 Aura 主控台顯示 instance 為 **Running**（約 1–3 分鐘），然後在 `backend` 資料夾：

   ```powershell
   .\venv\Scripts\activate
   python scripts\rebuild_graph.py --check     # 只測連線
   python scripts\rebuild_graph.py --all       # 從 Supabase 重建所有使用者的圖
   ```

5. 重新啟動後端（`uvicorn`），重新整理網頁。人物關係圖的資料來源會變回 `neo4j`。

之後新增、修改、刪除記憶時，後端會把同步任務放進 `graph_sync_outbox`；本機開發時
`scripts\dev_worker.py`（`start-dev.ps1` 會自動開）會處理它們。

## 避免再次被刪

- 每 3 天內至少讓它有一次活動。`python scripts\rebuild_graph.py --check` 就算一次活動，
  可以用 Windows 工作排程器每天跑一次。
- 或者乾脆不用 Neo4j：以個人日記的資料量，Supabase 備援計算就夠快了。

## 這次對圖資料庫結構的修改（v2）

| 項目 | 舊版 (v1) | 新版 (v2) | 原因 |
| --- | --- | --- | --- |
| 日期 | 全域共用的 `(:Date)` 節點，所有使用者共用 | 存成 `Event.date` 屬性；重建時刪除舊 Date 節點 | 不同使用者的資料不應透過共用節點相連；沒有查詢用到它 |
| 索引 | 只有在手動跑 `build_graph.py` 時才建立 | 每次重建都會建立 constraints 與 `Event(user_id)`、`Event(user_id, date)`、`Keyword(user_id)` 索引 | 新 instance 沒有索引時，每次 `MERGE` 都要掃全表 |
| 次數更新 | 每寫一筆事件就重算該使用者**全部** Keyword 的 `mention_count` | 只重算這次受影響的 Keyword | 原本重建 N 筆事件是 O(N²) |
| 關鍵字長度 | 只收 2–6 字（英文名、較長的名字會被丟掉） | 1–20 字，自己的名字與通稱在寫入前過濾 | 減少漏掉的人物 |
| 人物標記 | 無法分辨人物和地點 | 已編譯成「核心人物」的 Keyword 會加上 `:Person` 標籤 | 在 Neo4j Browser 查詢時可直接 `MATCH (p:Person)` |
| 同步佇列 | outbox 的 payload 存明文 keywords（人名） | outbox 只存 memory_id，worker 執行時再從 Supabase 讀取解密 | 資料庫裡不再多一份明文人名 |
| 批次重建 | 一筆一筆寫入，且最多只讀到 1000 筆記憶 | 每 200 筆一次 `UNWIND` 批次寫入，分頁讀取全部記憶 | Supabase 預設單次只回傳 1000 列；舊腳本會靜悄悄少讀 |
| 讀取 | Neo4j 失敗就回傳 503 | 失敗時自動改用 Supabase，5 分鐘後再試 Neo4j | 人物頁面不會因為 Neo4j 掛掉而整頁空白 |

圖模型：

```
(:User {id})-[:EXPERIENCED]->(:Event {id, user_id, date, emotion_score, importance_weight})
(:Event)-[:MENTIONS]->(:Keyword {user_id, name, mention_count})
(:Keyword:Person)   ← 已確認是人物的 Keyword
```

Neo4j 裡只有結構（人名、日期、分數、memory_id），沒有日記內容。人名是明文，
這點和 Supabase 的 `entities.name` 相同。

> 注意：v2 的 Cypher 在本次修改時沒有辦法連到真正的 Neo4j 執行（開發環境無法連線），
> 是依語法與邏輯檢查。第一次執行 `rebuild_graph.py` 如果出現 Cypher 錯誤，請把錯誤訊息貼給我。
