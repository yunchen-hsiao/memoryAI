# MemoryAI (心靈伴侶 / 專屬大腦)

這是一個結合了 **RAG (檢索增強生成)**、**Graph RAG (圖譜檢索)** 與 **情感分析** 的全端 AI 專屬助理應用。
有別於市面上聊完就忘的 AI 聊天機器人，MemoryAI 能夠將你的對話、日記與情感波動「固化」為長期記憶，並透過向量資料庫與圖資料庫隨時回想。它不僅是你的傾聽者，更是最了解你的人際關係與歷史軌跡的「高階專屬幕僚」。

👉 **[查看開發與更新日誌 (Changelog)](CHANGELOG.md)**｜**[Neo4j 重建說明](docs/NEO4J_REBUILD.md)**

---

## 核心功能介紹

### 1. 亦師亦友的 AI 幕僚（NotebookLM 式「以來源為準」聊天）

搭載 Cohere (Command-R) 與 Google Gemini 雙引擎。回答過去發生的事時，只能根據你的記憶，而且每一句都要標註來源：

1. **每句都有出處**：回答中的 `[S1]`、`[S2]` 可以點開，直接看到那天的原文、摘要與日期。AI 引用了不存在的編號時，系統會自動刪掉。
2. **選擇來源範圍**：在輸入框上方的「來源範圍」可以只選某幾個人物、某段日期。設定範圍後，範圍內的**所有**事件會依時間排好交給 AI，不只是最相似的幾則，適合問「我和小明這半年怎麼了」。
3. **自動判斷時間**：問題裡有「上個月」「8月」「去年三月」「過去兩週」時，會自動套用日期範圍。
4. **追問不失憶**：「那他後來呢？」這種追問會沿用上一句提到的人物與主題去檢索。
5. **圖譜 + 向量混合檢索**：提到人物時先找這個人的事件（Neo4j，或 Neo4j 不可用時改用 Supabase 計算），再合併語意相似的事件，並過濾掉「其實是別人的事件」。
6. **延伸問題**：每次回答後提供 3 個可以繼續問、而且記憶裡有答案的問題。

### 2. 記憶歸檔系統

RAG 系統的最強殺手鐧。當你跟 AI 聊完天、抱怨完之後，只需點擊「歸檔對話」，AI 就會自動將落落長的對話切分為多個「獨立事件」，自動提取摘要、下標籤、給予情緒分數，並在你確認後永久存入向量資料庫，同時同步一份結構化關聯到圖資料庫。AI 提議的「前情提要」更新也會顯示在預覽裡，**只有按下確定歸檔後才會儲存**，舊版本會保留在歷史紀錄中。

每個事件的「原文片段」一定是你真正寫過的文字：AI 沒有逐字引用時，系統會自動對回最接近的原始段落。

批次匯入同一天的日記時，系統會保存來源快照與內容雜湊：完全相同的內容會跳過；如果同一天是在原內容後追加新段落，系統只分析新增尾端，避免重複建立舊事件。

### 3. 情感紀錄儀表板

透過精美的視覺化圖表，讓你一眼看穿自己的內心狀態：

- **情緒波動折線圖**：追蹤你近期的情緒起伏。
- **主題頻率長條圖**：分析你最常思考或煩惱的事情。

### 4. 人物中心關係圖 (Person Relationship Graph)

以「人」為主角的力導向關係圖，取代原本難以解讀的記憶星系圖：

- **節點大小** ＝ 該人物出現的事件數（用平方根縮放，避免主要人物把其他人壓成一個點）。
- **節點顏色** ＝ 該人物的平均情緒分數，採 **相對色階**（依當前資料的 min/max 正規化）。因為真實資料的平均分數常擠在很窄的區間（例如 58~67），絕對門檻會讓所有人看起來一樣。
- **連線粗細／亮度** ＝ 兩人共同出現的次數，選中人物的相關連線會高亮。
- **點擊節點** 會展開右側面板：人物檔案、互動次數／平均情緒／平均重要度三格統計、互動起訖期間，以及該人物的真實事件時間軸（每一項左側色條依當筆事件的情緒分數上色）。

### 5. 關係溫度計 (人物 × 月份情緒熱力圖)

表格式熱力圖：列＝人物、欄＝月份。

- 格子顏色 ＝ 該人物該月的平均情緒分數，格內數字 ＝ 該月互動次數。
- 沒有互動的月份用半透明底色表示，一眼就能看出某段關係是什麼時候開始熱起來、什麼時候冷掉。
- 右側總計欄顯示總互動次數與整體平均分數。
- 含 `sr-only` 無障礙描述與 hover tooltip，螢幕閱讀器也能取得完整數據。

### 6. 人物對比分析

人物對比卡位於關係溫度計之後，可選兩位核心人物並排比較：

- 完整互動次數、平均情緒與平均重要度。
- 使用完整人物歷史建立月度情緒趨勢，而非只取最近 30 筆事件。
- 月份沒有可用情緒分數時保持空白，不會誤當成 0 分；圖例會與兩位人物正確對應。
- 關鍵時刻會列出情緒變化較大的事件，協助比較兩段關係的差異。

### 7. 核心人物網

系統會自動在背景分析你的日記與對話，抓取出常出現的「人物」，建立專屬的角色看板。系統懂得過濾掉無關的地名或專案，只把真正重要的人際關係實體化，讓 AI 更懂你的人際網絡。

### 8. 稱謂分人（教授、學姐…）

日記常用「教授」「學姐」稱呼不同的人。這些稱謂不會再被當成同一個人：
- **新匯入的日記**：AI 會優先寫本名；看不出本名時，教授寫成「教授（課名）」，學姐寫成「學姐（未確定）」。
- **舊資料**：儀表板的「整理稱謂」會列出只寫「教授」的記憶，由 AI 建議是哪一位，你確認或改成本名後套用。把「教授（資料庫）」改成本名時，系統會記住「資料庫教授＝本名」，之後匯入和聊天都會用到。
- 稱謂清單可用 `ROLE_TITLES` 環境變數調整。

### 9. 人物管理（「人物」分頁）

- 合併同一個人的不同寫法（例如「小宸」→「鄭旭宸」），被合併的名字會自動變成別名；輸入新名字就是改名。改名和合併會更新所有相關記憶。
- 把誤判的地點、課程、專案標成「不是人物」，之後不會再被建檔；也可以復原。
- 手動編輯關係、人物檔案與別名；勾選「鎖定」後，重新編譯不會覆蓋你寫的內容。
- 列出常出現但還不是人物的關鍵字，一鍵加入或排除；也能從這裡開「整理稱謂」。

### 10. 一鍵報告（「報告」分頁）

- **人物關係報告**：選一個人（可加期間），AI 讀完他的所有事件，整理出總結、時間線、轉折點、互動模式、你的感受變化與尚未知道的事。
- **期間回顧**：選一段時間（這個月、上個月、今年…），整理重點、事件時間線、主要人物與情緒變化。
- 報告每一句都附 [S#] 引用，可點開原文；統計數字由系統計算。報告加密儲存，可隨時重開、複製或下載成 Markdown。

### 11. 記憶時光機

完整的 CRUD 介面，讓你隨時搜尋、回顧、手動新增或編輯過去的記憶碎片。所有的記憶都會被轉化為高維度向量，成為 AI 思考的養分。

### 12. 伺服器端應用層加密

日記原文、摘要、關鍵字、前情提要、人物側寫與匯入快照，在寫入資料庫前都會用 Fernet 加密，直接看資料庫只會看到亂碼。
解密金鑰只在後端伺服器上，所以這**不是端到端加密**：能存取後端的人仍可解密，聊天時內容也會送到 Cohere / Gemini 處理。
人名（`entities.name`、Neo4j 的 Keyword）以明文保存，因為人物比對需要它。支援金鑰輪替（`ENCRYPTION_KEYS_PREVIOUS` + `scripts/rotate_encryption.py`）。

---

## 技術架構

這個專案採用了現代化的前後端分離架構，結合了 Serverless 資料庫與最強大的開源套件：

### 前端 (Frontend)

- **核心框架**: React 18 + Vite (TypeScript)
- **UI & 樣式**: Tailwind CSS
- **圖表視覺化**: Recharts (響應式動態圖表)
- **關係圖**: react-force-graph-2d (Canvas 力導向圖)
- **Markdown 渲染**: React-Markdown + Remark-GFM
- **圖示庫**: Lucide React + 自製 SVG 漸層圖示

### 後端 (Backend)

- **核心框架**: FastAPI (Python) - 提供極速的非同步 API 介面。
- **文字生成模型**: Cohere SDK (`command-r-08-2024`) - 負責聊天、情緒分析、事件萃取、實體建模。
- **向量生成模型**: Google GenAI SDK (`gemini-embedding-001`) - 負責將繁體中文記憶轉化為 3072 維的 Embedding 向量。

### 資料庫 (Database)

- **Supabase (PostgreSQL)** — 真實來源 (Source of Truth)
  - 利用 `pgvector` 擴充套件，進行餘弦相似度 (Cosine Similarity) 語意搜尋。
  - 儲存關聯式資料（事件、日期、情緒分數）與加密後的非結構化文字。
- **Neo4j AuraDB** — 關係索引層
  - Schema (v2)：`(:User)-[:EXPERIENCED]->(:Event {date, emotion_score, importance_weight})-[:MENTIONS]->(:Keyword)`；已確認的人物另有 `:Person` 標籤。
  - 只作為「誰跟什麼事有關」的索引，不存任何日記內容；隨時可用 `scripts/rebuild_graph.py` 從 Supabase 重建。
  - **選用**：沒設定或連不上時，所有人物相關功能自動改用 Supabase 計算（回應中的 `graph_source` 會標示來源）。

---

## 如何運行

### 1. 環境變數

```powershell
copy backend\.env.example backend\.env      # 填入金鑰
copy frontend\.env.example frontend\.env
```

重點：
- `ENCRYPTION_KEY` 必須沿用原本那把，換掉會讓既有加密資料無法解密。
- `SELF_REFERENCE_NAMES` 填你自己的名字／暱稱（逗號分隔），它們不會被當成「其他人物」。這取代了原本寫死在程式碼裡的名字。
- `NEO4J_*` 可以留空：人物關係圖會直接用 Supabase 計算。要恢復 Neo4j 請看 [docs/NEO4J_REBUILD.md](docs/NEO4J_REBUILD.md)。
- `SUPABASE_SERVICE_ROLE_KEY` 只能放在 backend，不可放進任何 `VITE_*` 變數。

### 2. 資料庫 migration（Supabase SQL Editor，依序執行一次）

`backend/database/migrations/` 下的：`20260804_add_memory_imports.sql`、`20260804_add_entities_updated_at.sql`、`20260804_add_chat_response_feedback.sql`、`20260831_phase3_data_consistency.sql`、`20260831_phase4_operations.sql`、`20261212_context_history_dedupe.sql`、**`20261212_people_and_reports.sql`（人物管理與報告）**。
沒執行最新這個 migration 也能運作，只是不會保留前情提要歷史、也少了資料庫層級的重複匯入保護。

### 3. 一鍵啟動（Windows）

```powershell
.\start-dev.ps1
```

會開三個視窗：後端 API（:8000）、背景任務 worker、前端（:5173）。第一次執行會自動建立 venv 並安裝套件。
手動啟動的話：

```powershell
cd backend; .\venv\Scripts\activate; pip install -r requirements-dev.txt
uvicorn main:app --reload --port 8000          # 視窗 1
python scripts\dev_worker.py                    # 視窗 2：沒有它，「編譯核心人物網」只會排隊不會執行
cd frontend; npm install; npm run dev            # 視窗 3
```

### 4. 測試

```powershell
cd backend; python -m pytest -q
cd frontend; npm run lint; npm run build
```

GitHub Actions（`.github/workflows/ci.yml`）會在每次 push 時自動跑這些檢查。

### 5. 維運腳本 (backend/scripts)

| 腳本 | 用途 |
| --- | --- |
| `dev_worker.py` | 本機開發用：每 5 秒處理一次 Neo4j 同步與背景任務 |
| `rebuild_graph.py` | 從 Supabase 重建 Neo4j（`--check` 測連線、`--all` 全部使用者、`--wipe` 先清空） |
| `build_entities.py <user_id>` | 重新編譯所有核心人物檔案 |
| `import_history_v2.py <user_id> <日記檔>` | 批次匯入日記文字檔（與網頁匯入共用同一套流程） |
| `reembed_memories.py` | 換 embedding 模型或格式後重算所有向量（本次修改了向量文字格式，建議跑一次） |
| `rotate_encryption.py` | 把舊的明文前情提要／人物側寫加密；換金鑰後重新加密全部資料 |
| `process_graph_outbox.py` / `process_background_jobs.py` | 正式環境用排程器各自執行 |
| `build_graph.py` / `reconcile_graph.py` | 舊名稱，現在等同 `rebuild_graph.py` |
| `model_search.py` | 列出目前 API Key 可用的模型 |

## 系統架構亮點

1. **Human-in-the-Loop (人機協作)**：記憶歸檔時，AI 只做草稿，最終由人類確認修改後再寫入資料庫，確保資料污染率降到最低。
2. **自動錯誤重試 (Retry Mechanism)**：針對免費版 API 常見的 429 (Rate Limit) 或 503 暫時不可用錯誤，後端已實作自動退避與重試機制；Neo4j 連線中斷也會自動重建連線重試，確保系統高可用性。
3. **RWD 響應式設計**：完美支援手機與電腦瀏覽，無論是通勤時快速歸檔對話，或是坐在電腦前查看深度儀表板，都能獲得最佳體驗。
4. **隱私防護**：結合 Supabase Auth JWT 身分驗證與後端應用層加密；圖資料庫刻意只存結構化關聯，日記內容只存在加密的 Supabase 欄位中。
5. **結構化防幻覺與精確擷取 (Verbatim Snippet)**：處理超長日記時，透過 `involved_people` 強制人物隔離，並要求 AI 原文裁切 `exact_quote`；後端會驗證引文確實存在於原文，不在就改存最接近的真實段落，降低 RAG 常見的「實體混淆幻覺」。
6. **雙資料庫分工 (Vector + Graph)**：向量庫負責「語意上像不像」，圖資料庫負責「事實上有沒有關聯」。人物明確時走圖譜精準命中，語意模糊時走向量廣泛召回，兩者互補。
7. **降級不中斷 (Graceful Degradation)**：Neo4j 沒設定、被刪除或連線失敗時，人物圖、人物分析與聊天的人物檢索會自動改用 Supabase 計算，畫面不會空白。

---

## 已知限制與待辦

- **人物判定**仍依賴 AI 判斷加上「出現至少 2 次」的門檻，少數地名或專案名可能被誤判為人物。可在「人物」分頁修正（合併、改名、標成非人物）。
- **向量檢索**：`vector(3072)` 超過 pgvector ANN 索引的 2000 維上限，目前是 user-scoped 全量比對。單一使用者記憶達數萬筆時需要改用 `halfvec` 或較低維度的 embedding。
- **人名是明文**（`entities.name`、Neo4j）。若要連人名一起保護，需要改成 HMAC 盲索引。
- **月度故事回顧**已實作但隱藏（`Dashboard.tsx` 的 `SHOW_MONTHLY_REVIEW`），等 AI 額度策略確定後再開放。
- 尚未有每位使用者的每日 AI 呼叫上限（rate limit）。

## API 錯誤與輸入驗證

Backend API 會在 server-side 驗證輸入資料，包括聊天長度與歷史筆數、記憶內容長度、關鍵字數量、情緒分數（0-100）、重要度（1-5）、日期、時間與 IANA 時區。前端不可取代這些驗證。

API 錯誤會使用適當的 HTTP status，例如 400（輸入錯誤）、404（資料不存在）、409（背景任務重複）、502（AI 回應無法解析）、503（Neo4j 暫時不可用）與 500（伺服器錯誤）。前端透過統一 API client 檢查 HTTP status 與錯誤 payload；批次匯入或對話歸檔部分失敗時，不會再誤顯示全數成功，也不會清除尚未完成的內容。

目前第二階段尚未加入 Redis/資料庫 rate limit、每日 AI quota、cursor pagination 或 Neo4j outbox；這些項目列在 `docs/PROJECT_REMEDIATION_REPORT.md` 的後續階段。

## 第三階段：分頁、聚合與 Neo4j 一致性

第三階段新增：

- `GET /api/memories` 使用 bounded cursor pagination，預設每頁 30 筆、上限 100 筆，回傳 `next_cursor` 與 `has_more`。
- MemoryTimeline 改為分頁載入與「載入更多」，不再初次載入全部記憶。
- Dashboard 的日期情緒趨勢、紀錄天數與平均分數可使用 PostgreSQL aggregate RPC；加密的 keywords、summary 相關人物分析仍保留有限制的相容路徑。
- `backend/database/migrations/20260831_phase3_data_consistency.sql` 新增時間軸複合 index、3072 維 embedding 的 user-scoped filter index、dashboard aggregate RPC 與 Neo4j graph sync outbox。Supabase 目前不支援對 `vector(3072)` 建立 HNSW/IVFFlat ANN index，因此 migration 不會建立 HNSW。
- Memory create/update/delete 與日記匯入會先建立 durable graph outbox job；`backend/scripts/process_graph_outbox.py` 負責 claim、retry 與處理 Neo4j upsert/delete。
- `backend/scripts/reconcile_graph.py` 可依使用者比對 Supabase memories 與 Neo4j Event，清除 orphan Event 並重建結構化關係。

部署第三階段 backend 前，必須先在 Supabase 執行該 migration。部署後需配置排程或 worker 定期執行：

```text
python scripts/process_graph_outbox.py 25
```

既有資料切換新流程後，需由維運人員依使用者執行一次 graph reconciliation。Worker 只需要既有 backend 的 Supabase service-role、Neo4j 與加密設定，不需要把任何 service-role key 放進 frontend，也不強制新增 Redis。

## 第四階段：背景任務、部署與可觀測性

第四階段新增：

- `GET /health/live`：只檢查 API process 是否存活，供容器 liveness probe 使用。
- `GET /health/ready`：檢查 Supabase、Phase 3 graph outbox 與 Phase 4 background jobs table；Neo4j 目前以 degraded 狀態回報，不阻擋核心 API readiness。
- API middleware 會產生或傳遞 `X-Request-ID`，並在 response header 回傳相同 ID。
- Backend 使用標準 library 輸出 JSON structured logs，包含 timestamp、level、method、path、status、duration 與 request ID；不記錄 token、secret、prompt 或日記內容。
- `background_jobs` 與 `monthly_summary_cache` 改由 Supabase 持久化，不再依賴 web process 的 daemon thread 或本機 JSON cache。
- `backend/scripts/process_background_jobs.py` 負責執行 graph、entities、entity profile jobs；`backend/scripts/process_graph_outbox.py` 仍負責 Phase 3 Neo4j sync jobs。
- `GET /api/jobs/{job_id}` 提供使用者查詢自己背景任務的狀態與進度。
- Backend Dockerfile 改為固定 Python base image、非 root `app` user、`HEALTHCHECK` 與 unbuffered logging。

### 第四階段 migration 與 worker

Phase 4 migration：

```text
backend/database/migrations/20260831_phase4_operations.sql
```

必須先執行 Phase 3 修正版 migration，再執行 Phase 4 migration。部署後至少設定兩個獨立 scheduler/worker command：

```text
python scripts/process_graph_outbox.py 25
python scripts/process_background_jobs.py 5
```

兩個 worker 都不可在 web request process 內以 daemon thread 執行。Production/staging 必須使用各自獨立的 Supabase、Neo4j、Gemini、Cohere、`ENCRYPTION_KEY` 與 service-role secrets；service-role key 只放 backend/worker，不可放進 frontend。

### Health probe

```text
Liveness:  GET /health/live
Readiness: GET /health/ready
```

若 readiness 回傳 `503`，通常表示 Phase 3/Phase 4 migration 尚未執行，或 Supabase 無法連線；此時平台不應將該 instance 導入流量。
