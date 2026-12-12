# 開發與更新日誌 (Changelog)

這份文件紀錄了 MemoryAI 從專案建立到現在的所有重大版本迭代與功能演進，對應著 Git 上的提交歷史。

---

## 📅 2026-12-12 | 人物管理與一鍵報告

### 人物管理（新分頁）
- 合併／改名人物：所有相關記憶的關鍵字一起更新，舊名稱成為別名。
- 標成「不是人物」（`person_exclusions`），自動編譯不會再建檔；可復原。
- 手動編輯關係、人物檔案、別名；`profile_locked` 鎖定後自動編譯不覆蓋。
- 列出常出現但尚未建檔的關鍵字，一鍵加入或排除。

### 一鍵報告（新分頁）
- 人物關係報告、期間回顧；範圍內全部事件依時間交給 AI，重要與情緒轉折事件附原文。
- 每句附 [S#] 引用並驗證；系統計算的統計數字一併提供；報告加密儲存於 `memory_reports`，可重開、複製、下載 Markdown。

### 其他
- 深色模式下 Markdown 標題與粗體看不清楚的問題。
- 原文檢視視窗自行取得最新登入憑證。
- 新 migration：`20261212_people_and_reports.sql`。

---

## 📅 2026-12-12 | 稱謂分人：「教授」「學姐」不再被當成同一個人

- 稱謂（教授、老師、學姐、學長、主管、室友…，可用 `ROLE_TITLES` 設定）不再自動成為人物、關係圖節點或聊天檢索對象。
- 匯入日記時，AI 會優先寫本名；看不出本名時，教授寫成「教授（課名）」、學姐寫成「學姐（未確定）」，並沿用已知人物名稱。
- 儀表板新增「整理稱謂」：列出只寫稱謂的舊記憶，AI 建議是哪一位，使用者確認或改成本名後更新關鍵字、向量與圖譜，並移除混在一起的舊人物側寫。
- 把「教授（資料庫）」改成本名時，會自動記住別名（資料庫教授、資料庫的教授…），之後匯入與聊天都能對應到本人。
- 批次匯入：每一天都使用最新的登入憑證，長時間匯入不會再因憑證過期而失敗。

---

## 📅 2026-12-12 | 分支 `claude/improvements`：NotebookLM 式聊天、Neo4j 備援、資料正確性修正

### NotebookLM 式「以來源為準」聊天
- 回答中的 `[S#]` 可點開看完整原文（新 API：`GET /api/memories/{id}`）；不存在的引用編號會被自動刪除。
- 新增「來源範圍」：可指定人物與日期；範圍內所有事件依時間排序交給 AI，不只取前幾名相似結果。
- 問題中的「上個月」「8月」「去年三月」「過去兩週」等會自動轉成日期範圍。
- 追問（「那他後來呢？」）沿用上一輪的人物與主題做檢索。
- 每則回答附 3 個延伸問題；空白對話提供範例問題；對話在重新整理後保留（sessionStorage）。
- 證據上限從 8 則 / 5,600 字提高到 12 則詳細原文 + 最多 80 則時間軸摘要。

### 人物關係圖與 Neo4j
- Neo4j 沒設定或被刪除時，人物圖、人物詳情、人物對比、聊天的人物檢索自動改用 Supabase 計算。
- 圖結構 v2：移除跨使用者共用的 `Date` 節點、建立索引、只重算受影響的關鍵字次數、`:Person` 標籤、批次重建。
- 新腳本 `rebuild_graph.py`（`--check` / `--all` / `--wipe`）；`build_graph.py`、`reconcile_graph.py` 改為它的別名。
- Graph outbox 不再以明文保存人名。
- 重建說明：`docs/NEO4J_REBUILD.md`。

### 資料正確性
- **時區**：聊天與歸檔改用使用者時區（原本用伺服器 UTC，台灣早上 8 點前會記成前一天）。
- **向量**：每個事件的 embedding 只使用該事件自己的原文（原本附上整天日記，導致同一天事件幾乎無法區分）；儲存用 `RETRIEVAL_DOCUMENT`、查詢用 `RETRIEVAL_QUERY`。建議執行一次 `reembed_memories.py`。
- **1000 筆上限**：儀表板、熱力圖、人物總覽、人物檔案編譯、圖重建原本最多只讀 1000 筆記憶，現在會分頁讀完。
- **AI 輸出驗證**：情緒分數、重要度會限制在合法範圍；`exact_quote` 必須真的出現在原文，否則改存最接近的原始段落；429/5xx 自動退避重試。
- **匯入**：一天的事件一次批次寫入；新增 `content_hash` 唯一索引防止重試時重複建立事件。

### 隱私
- 「前情提要」改為加密儲存，並保留歷史版本（可還原）。
- 歸檔對話時，前情提要只在使用者確認後才更新（原本產生草稿時就被改寫）。
- 人物側寫（description / relationship）改為加密儲存；`rotate_encryption.py` 可把既有明文資料加密。
- 移除寫死在程式碼裡的本人姓名，改用 `SELF_REFERENCE_NAMES` 環境變數。
- 支援 `MultiFernet` 金鑰輪替（`ENCRYPTION_KEYS_PREVIOUS`）。
- 隱私說明改為正確描述：伺服器端加密，不是端到端加密。

### 工程品質
- `main.py`（2,178 行）拆成 `routers/`、`services/`、`schemas.py`、`app_core.py`。
- 新增 42 個 pytest 測試（含以假 Supabase 跑完整 API 流程）與 GitHub Actions CI。
- 前端 ESLint 從 24 errors 降到 0；各分頁改為 lazy load，主程式 bundle 從約 1.19 MB 降到約 600 kB。
- 儀表板不再於隱藏月度回顧時自動呼叫 AI。
- `start-dev.ps1` 一鍵啟動 API、worker 與前端；新增 `.env.example`；`.dockerignore` 排除所有 venv；Vercel 加上安全標頭。

---

## 📅 2026-08-31 | 專案架構全面升級：可靠性、安全性與可觀測性

### 核心架構重構 (Phase 3-4)

這次更新實施了系統性的專案修復，大幅提升生產環境的可靠性、安全性與維運能力。完整的技術報告請見 `docs/PROJECT_REMEDIATION_REPORT.md`。

### 🔐 安全性與設定管理 (Phase 1)

- **啟動設定驗證**：後端啟動時嚴格檢查必要環境變數 (`GEMINI_API_KEY`、`COHERE_API_KEY`、`SUPABASE_URL`、`SUPABASE_SERVICE_ROLE_KEY`、`ENCRYPTION_KEY`)，缺失時明確停止啟動，不再延後到 API 執行時才失敗。
- **加密 Fail-Closed**：`security.py` 修正為當加密金鑰缺失或無效時直接拋錯，不再 fail-open 回傳原文，徹底消除明文保存風險。
- **統一金鑰管理**：移除 `ADMIN_EMAIL` 明文例外；所有使用者的新資料一律加密，保留舊有明文資料的讀取相容性。
- **環境變數正規化**：修正 `.env` 載入順序，確保所有 AI client 初始化前正確載入設定。

### 📊 API 契約與輸入驗證 (Phase 2)

- **統一錯誤處理**：主要後端 endpoint 改用標準 HTTP status (404、409、502、503)，不再把內部例外字串直接回傳。
- **請求體驗證**：加入 Pydantic schema 驗證：
  - 聊天：限制 message 12,000 字、history 30 筆。
  - 記憶：限制 topic、summary、content、keywords、original_text 長度與數量。
  - 情緒分數限制為 0～100、重要度為 1～5。
  - 日期驗證與正規化為 `YYYY-MM-DD`、時間驗證為 `HH:MM` 或 `HH:MM:SS`、時區驗證為 IANA timezone。
  - 批次匯入單筆限制為 100,000 字。
- **前端統一 API Client** (`frontend/src/lib/api.ts`)：統一處理 HTTP status、`success` 欄位與 FastAPI `detail`。
- **部分失敗處理**：歸檔與批次匯入遇到部分失敗時，正確顯示成功/失敗數量，失敗事件保留供重試，降低重複寫入風險。

### 🗄️ 資料分頁、聚合與 Neo4j 一致性 (Phase 3)

- **記憶時光機分頁**：`/api/memories` 改用 bounded cursor pagination，首次載入 30 筆，以 opaque cursor 安全分頁，避免全量載入與解密導致記憶體爆炸 (OOM)。
- **Dashboard SQL 聚合**：新增 `get_dashboard_aggregates` RPC，將每日記憶數、平均情緒等不需解密的數值移到 PostgreSQL 聚合，大幅降低 API 延遲與記憶體使用。
- **資料庫索引優化**：新增 `memories(user_id, diary_date, diary_time, id)` 時間軸複合 index 與 user-scoped embedding filter index。
- **Neo4j 一致性同步**：
  - 新增 `graph_sync_outbox` table 與 claim/lease/retry/complete RPC，以 durable outbox pattern 取代 request-local daemon thread。
  - 新增 `backend/scripts/process_graph_outbox.py` worker，定期處理 outbox，失敗會退避重試，五次失敗後標記 failed。
  - 新增 `backend/scripts/reconcile_graph.py`，比對 Supabase memory IDs 與 Neo4j Event IDs，清除孤兒並重新同步結構化資料。
  - `graph_db.py` 新增 idempotent Event upsert、delete 與 orphan Keyword/Date cleanup。
- **Migration**：新增 `backend/database/migrations/20260831_phase3_data_consistency.sql`。

### 🚀 背景任務、部署與可觀測性 (Phase 4)

- **持久化背景任務**：
  - 新增 `background_jobs` table，支援 graph、entities、entity_profile job、progress、lease、attempts、retry 與完成狀態。
  - web process 只建立 durable job，不再啟動 daemon thread。
  - 新增 `backend/scripts/process_background_jobs.py` worker，以 database claim/lease 執行 subprocess 或 entity profile function。
- **月度摘要持久化**：月度摘要改用 Supabase `monthly_summary_cache` table，不再依賴本機 `monthly_summaries_cache.json`，支援多實例部署。
- **Health Endpoints**：
  - `/health/live` liveness probe。
  - `/health/ready` readiness probe，檢查 Supabase、Phase 3 graph outbox 與 Phase 4 background jobs table；Neo4j 不可用時回報 degraded，不阻擋核心服務。
  - 保留 `/api/health` 作為向後相容 alias。
- **Request ID**：新增 request ID middleware，接受合法 `X-Request-ID` 或自動產生，並在 response header 回傳。
- **Structured Logging** (`backend/observability.py`)：使用 Python standard library JSON formatter，request log 包含 timestamp、level、method、path、status、duration 與 request ID，不寫入 token、secret、prompt 或日記內容。
- **Docker 優化** (`backend/Dockerfile`)：
  - 使用 `python:3.11-slim` base image。
  - 建立非 root `app` user。
  - 加入 `PYTHONUNBUFFERED` 與 `HEALTHCHECK /health/live` probe。
- **Job Status API**：新增 `/api/jobs/{job_id}`，限制使用者只能查看自己的 background job 狀態。
- **Migration**：新增 `backend/database/migrations/20260831_phase4_operations.sql`。

### 文件與部署指南

- **完整修正報告**：新增 `docs/PROJECT_REMEDIATION_REPORT.md`，記錄問題分級 (P0/P1/P2)、四個階段的修正內容、雲端操作清單與驗證結果。
- **README 更新**：補充 migration 順序、worker command、health probe、staging/production secret 管理與 readiness 說明。

### 驗證

- Backend Python AST syntax check：通過 (18 個專案 Python 檔案)。
- Backend module、worker imports：通過。
- Health/request-ID smoke test：通過。
- Frontend TypeScript/build：通過 (仍有約 1,190 kB bundle size 優化建議)。
- Frontend ESLint：24 errors、2 warnings (既有專案問題，不影響 production build)。
- `git diff --check`：通過。

### 雲端部署需求

此次更新需要執行 Supabase migrations 與設定 worker scheduler，詳見 `docs/PROJECT_REMEDIATION_REPORT.md` 第三、四階段的雲端操作清單。主要包含：

1. 執行 `20260831_phase3_data_consistency.sql` 與 `20260831_phase4_operations.sql`。
2. 設定 scheduler 定期執行 `process_graph_outbox.py` 與 `process_background_jobs.py`。
3. 配置 liveness (`/health/live`) 與 readiness (`/health/ready`) probe。
4. 為 staging 與 production 分別設定獨立 secrets、resource limits 與 log retention。

---

## 📅 2026-08-04 | 人物分析、匯入與對比可靠性更新

### 人物分析與 Dashboard

- 新增人物分析共用服務：情緒趨勢、月度聚合、關鍵時刻與人物現況摘要。
- 新增人物詳情的關係生命週期、關鍵時刻與側寫新鮮度資訊。
- 新增人物對比 API 與 Dashboard 對比卡，可比較兩位人物的互動次數、平均情緒、重要度、月度趨勢與轉折事件。
- 人物對比改用完整人物歷史；聊天 RAG 仍維持 30 筆上下文限制。完整歷史會分批向 Supabase 取回，避免大量事件造成單一請求過大。
- 對比折線圖缺少月份時保持斷點，不把沒有情緒資料的月份誤算成 0 分；改用自訂圖例避免兩條線顯示同一個人，並取消過期請求避免快速切換人物時資料錯置。
- Dashboard 隱藏人物總覽卡，將人物對比放在關係溫度計之後，保留更聚焦的分析動線。

### 匯入與資料庫相容性

- 同一天日記改用 `memory_imports` 保存來源快照與雜湊：完全重複會跳過，追加內容只分析新增尾端，避免重複建立事件。
- `entities.updated_at` 新增 migration；人物詳情／對比在舊資料庫尚未執行 migration 時會 fallback 至 `created_at` 或略過側寫新鮮度，不會整頁回傳 500。
- 既有 Supabase 部署需執行 `20260804_add_memory_imports.sql`、`20260804_add_entities_updated_at.sql` 與 `20260804_add_chat_response_feedback.sql`。

### 驗證

- 後端 Python 編譯、前端 TypeScript 型別檢查、正式建置與 `git diff --check` 通過。
- ESLint 仍有既有專案問題（主要是未型別化的 `any`、舊 effect 寫法與未使用變數），不影響目前正式建置。

---

## 📅 人物關係視覺化與記憶體修復

### `ecc9a38` - `94d7300` | 人物中心關係圖與關係溫度計 (Person-Centric Visualization)

把原本「一坨看不懂」的記憶星系圖，整個換成以人為主角的兩種視覺化，讓圖表真的能讀出故事線。

- **人物中心關係圖 (`GET /api/graph/persons`)**：後端新增 `get_person_relationship_graph()`，回傳人物節點（事件數、平均情緒、平均重要度、互動起訖日期、角色檔案）與人物之間的共現連線。前端 `MemoryGraph.tsx` 整份重寫：
  - 節點半徑用 `sqrt(event_count)` 縮放，解決主要人物 460 次 vs 邊緣人物 12 次導致的視覺失衡。
  - 節點顏色改用**相對色階**（依當前資料的 min/max 正規化）。實測發現真實資料的平均分數全部擠在 58~67，用絕對 0-100 門檻上色會讓所有節點顏色一模一樣。
  - 連線粗細／亮度依共現次數正規化，選中人物的相關連線高亮。
  - 點擊節點展開右側面板：人物檔案 + 三格統計 + 互動期間 + 該人物的真實事件時間軸（每項左側色條依當筆情緒分數上色）。
- **關係溫度計 (`GET /api/dashboard/relationship_heatmap`)**：新增 `RelationshipHeatmap.tsx` 表格式熱力圖，列＝人物、欄＝月份、格子顏色＝該月平均情緒、格內數字＝該月互動次數，無互動月份用半透明底色。右側總計欄顯示總次數與整體平均。附 `sr-only` 無障礙描述與 hover tooltip。
- **統一情緒色階 (`lib/emotionColor.ts`)**：抽出共用色階模組，改為莫蘭迪冷調三段漸層（薰衣草紫 → 霧霾藍 → 灰調綠），取代原本刺眼的琥珀黃。關係圖與熱力圖共用同一套色彩語言。
- **側邊面板破版修復**：人物面板的長人名／長描述加上 `min-w-0`、`truncate`、`break-words`，中文長句不再溢出卡片。

### `94d7300` | 修復 Render 記憶體爆炸 (OOM exit 137)

- **`GET /api/memories` 排除 embedding 欄位**：原本用 `select("*")` 會把 3072 維向量一起撈出來，每筆約 39KB，900 筆就是約 35MB 的 JSON，解析成 Python 物件後遠超 Render 免費層 512MB，直接被 OOM Killer 殺掉（exit 137，前端表現為「記憶庫空白 + 後端整台掛掉」）。改成明確列出前端真正需要的欄位後，payload 降到約 1MB。
- **已知限制**：此端點仍未分頁，筆數會線性成長，長期仍需改為 `?limit=&offset=` + 前端無限捲動。已記錄在 README 待辦。

### `3e0da36` | 圖資料庫上雲與連線韌性

- **Neo4j 環境變數接上雲端**：補上 Render 端的 `NEO4J_URI` / `NEO4J_USERNAME` / `NEO4J_PASSWORD`，修好「本機正常但線上關係圖永遠空白」的問題。
- **降級不中斷 (Graceful Degradation)**：Neo4j 模組載入失敗或變數缺失時，只有圖相關 API 回報不可用，聊天／歸檔／時光機完全不受影響，不再整台後端啟動失敗。
- **AuraDB 連線自動復原**：批次匯入腳本長時間執行時，AuraDB 的路由表／連線池會失效並噴 `Unable to retrieve routing information`。現在遇到 `ServiceUnavailable` / `SessionExpired` 會重建 driver 並重試一次，長跑匯入不再中途整批失敗。

### `1a023a2` | 圖資料庫改為零明文 + 隱私善後

- **圖譜只存結構化關聯**：Neo4j 不再寫入 `topic` / `summary` / 日記原文，只保留人物名稱、日期、情緒分數、重要度與 `memory_id`，需要內容時一律回 Supabase 解密取得。讓明文風險集中在單一個加密資料源。
- **`migrate_graph_strip_content.py`**：一次性遷移腳本，清除早期版本殘留在圖節點上的內容明文。
- **Git 歷史清理**：把誤上傳到 GitHub 的日記原文與 `.env` 從所有分支的歷史中徹底移除，並補齊 `.gitignore`。

---

## 📅 近期更新 (實體防幻覺與精確擷取)

### `2fb259f` | 結構化防幻覺與原文字句精確擷取 (Verbatim Snippet Extraction)

- **結構化參與者隔離**：在所有的 AI 記憶萃取 Prompt 中加入了 `involved_people` 陣列，強迫 AI 先定義「誰真正在場」，並下達嚴格警告。徹底解決了超長日記中，將不同段落的人事物錯誤縫合的 AI 幻覺問題。
- **精確片段擷取 (Verbatim Snippet)**：導入 `exact_quote` 欄位，要求 AI 以「剪下貼上」的方式精確裁切出與單一事件對應的真實原文字句，並將其取代原本一整天份的冗長流水帳存入資料庫。大幅提升 RAG（檢索增強生成）的精準度與資料庫純淨度，更為未來無縫升級「圖資料庫 (Graph Database)」打下完美的結構化基礎。

---

## 📅 近期更新 (連續劇大腦與跨國時區)

### `64cb4a7` | 本月劇情回顧快取與防幻覺

- **跨事件記憶連結**：為了讓 AI 看懂您的日記，資料庫新增 `user_contexts` 表格永久追蹤您的「人生前情提要」。
- **歸檔全面升級**：無論是「網頁批次匯入」、「對話歸檔」還是「本地 Python 大量匯入」，AI 現在都會先讀取前情提要，寫完新回憶後再把新的發展補充進前情提要中，真正實現「無縫接軌」的懂你！
- **本月故事回顧與快取機制(暫時隱藏)**：在大腦儀表板 (Dashboard) 新增了專屬區塊，AI 會將您整個月的所有記憶片段，撰寫成一篇充滿情感的第一人稱故事小結。並加入「本地 JSON 快取機制」與「強制重新生成」功能，大幅提升載入速度並節省 API 額度。
- **防呆防斷與幻覺控制**：
  - `import_history_v2.py` 加入了時間正規表達式解析 (防多重時間報錯)、自動等待防 429 機制。
  - 在生成前情提要的 Prompt 中加入【嚴重警告】，嚴格禁止 AI 擅自竄改或替換人名，杜絕 AI 幻覺。

### `64cb4a7` | 引擎全面升級 Cohere (Command R)

- **AI 文字引擎無痛轉移**：將全站後端 (包含 `main.py` 與 `import_history_v2.py`) 的文字生成邏輯，由 Gemini API 全面替換為 **Cohere (`command-r-08-2024`)**，完美解決了 Gemini 免費版嚴苛的 `20 Requests/Day` 限制，讓大量批次匯入得以順利完成，同時保留了原本的程式碼做為註解備用。只有 Embedding 模型保留使用 Gemini。

### `4a304c2` | 跨國時區支援 (Timezone Support)

- **AI 自動捕捉時區**：現在當您在對話或日記中提到「紐西蘭時間」或位於國外，AI 會自動捕捉並填入標準時區 (如 `Pacific/Auckland`)，沒提則預設 `Asia/Taipei`。
- **時間軸視覺**：記憶時光機會在帶有國外時區的時間旁顯示小地球標籤 (🌍)，讓您的出國日記一目了然。

---

## 📅 近期優化與莫蘭迪風格

### `5c41a5d` - `6aef290` | 全面視覺升級與防呆修復

- **全面引入莫蘭迪冷調配色 (Morandi Cool Tone)**：重新設計 `--color-m-*` 系列 CSS 變數，替換原本的預設 Tailwind 顏色。
- **深色/亮色模式系統 (Dark/Light Mode)**：實作無縫切換主題功能，並將偏好記錄在 localStorage。
- **客製化圖示系統**：新增 `Icons.tsx` 來繪製專屬的 SVG 漸層圖示（大腦、軌道、雲朵等）。
- **星系圖強制夜空模式**：就算切換至亮色模式，`MemoryGraph` 也會維持深邃的暗色背景與發光節點效果。
- **修復渲染當機 (React Render Crash)**：修復在「記憶時光機」頁面切換主題時，因部分缺乏關鍵字資料而呼叫 `.toLowerCase()` 導致白畫面當機的問題。
- **批次匯入介面升級**：將 `BatchImport` 頁面的色系同步套用莫蘭迪設計系統。

### `513736a` | UX 優化 (行動端與連線偵測)

- **行動裝置 RWD 完美適配**：手機小螢幕下時光機中的「修改」與「刪除」按鈕不再消失；隱藏桌面版導覽列的「記憶對話」，將其專屬保留給手機端漢堡選單。
- **多行輸入框**：聊天輸入區塊支援多行 (`textarea`) 自動換行，提升長篇日記輸入體驗。
- **斷線提示**：新增「後端未連接」時的精美彈窗提醒機制。

### `cf3e7d4` - `80797d9` | 原始文本紀錄與批次匯入

- **原始日記文本支援**：記憶時光機現在能夠顯示並編輯經過 AI 處理的摘要，以及「原始日記文本」。並完善了加密文本的後端解密與前端傳輸邏輯。
- **批次匯入優化**：修復日期正則表達式，支援以 YYYY-MM-DD 或 YYYY/MM/DD 自動將大段落日記切割並交由 AI 批次建檔。

---

## 📅 中期優化 (核心引擎與隱私架構)

### `bb410aa` - `6d73b97` | 大腦星系圖 (Memory Graph)

- **實體節點放大與光暈效果**：將「核心人物/事物」設定為巨大的發光白矮星，加上強大的物理引力排斥設定，與一般記憶節點做出明顯的視覺區隔。

### `76da87c` | 絕對隱私加密防護

- **端到端對稱式加密**：實作應用層等級的 Fernet 加密，所有使用者的對話與事件摘要在寫入資料庫前都會轉換成亂碼，即便是資料庫擁有者也無法窺探。提供專屬的管理員豁免權功能。

### `5120930` - `ef6ad87` | 穩定性修復與 API 優化

- **解決 429 請求過載問題**：針對免費版 Gemini API 常見的 429 (Too Many Requests) 與 503 錯誤，在 Python 後端加入了退避與重試 (Retry) 機制。
- **修復 pgvector 參數**：修正向量庫檢索時的 Cosine Similarity 參數與資料庫 `id` 缺失的 Bug。

---

## 📅 基礎建設與初版釋出 (架構打底)

### `0d5071a` | 帳號系統導入

- **Supabase Auth**：實作了完整的帳號管理功能，包含登入、註冊、登出，並保護了所有的後端路由與前端頁面。

### `ace49f2` - `f8336d5` | 雲端部署準備與 RWD

- **環境變數抽離**：將 API 網址從 `localhost:8000` 改由 Vite `import.meta.env` 動態讀取，以利於 Render 等雲端平台的部署。
- **漢堡選單實作**：為手機版新增了側邊導覽列 (Hamburger Menu)。
- **Gemini Client 初始化修復**：修正了 SDK 在特定環境下的初始化錯誤。

### `9dc62c1` - `cb5956b` | MVP 完成 (初版建置)

- **完成初版架構**：打通了前端 React 到後端 FastAPI，再到 Supabase pgvector 資料庫的資料流。
- **實作核心介面**：完成【記憶儀表板】（圖表統計）、【記憶時光機】（CRUD 系統），並新增了「時間儲存欄位」，為後續的開發奠定了最堅實的基礎。
