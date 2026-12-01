# JasMind 規格書

版本：1.0（2026-12-01）

## 1. 產品目標

使用者在 iPhone 上隨手記下想法、點子、心情，不需要分類。需要整理時，由家中 Windows 電腦上的 AI 理解語意、歸納主題、找出關聯，逐步累積成個人知識庫。

核心理念：使用者只負責寫，AI 負責理解與整理。

## 2. 已確定的決策

| 項目 | 決定 |
|---|---|
| App 技術 | 原生 SwiftUI + SwiftData，iOS 17 以上，只支援 iPhone |
| 專案產生 | XcodeGen（`ios/project.yml`），CI 上產生 `.xcodeproj` |
| Bundle ID | `net.marekshen.jasmind` |
| Team ID | `58WP69C6GL` |
| 原始碼 | https://github.com/Marekshen/JasMind （public，任何 token 都不能進 repo） |
| 發佈 | 只用 TestFlight，不上架 |
| 使用者 | 家人各自使用，資料完全隔離（目前兩人） |
| 後端 | Windows 電腦，Python 3 + FastAPI + SQLite；向量以 BLOB 存在 SQLite，用 numpy 計算相似度（個人筆記量級不需要向量資料庫） |
| 對外連線 | Cloudflare Tunnel + Cloudflare Access Service Token |
| AI | Ollama（本機）與 Claude Code CLI（`claude -p`，使用訂閱額度，不用付費 API）。每個工作可以設定由哪一個執行 |

硬體：Ryzen 7 8700G（Radeon 780M 內顯，無獨顯），RAM 31 GB。Ollama 預期以 CPU 執行。

## 3. 設計原則

1. 原始想法只能由使用者修改或刪除，AI 永遠不能覆蓋或刪除。
2. 原始想法與 AI 產出分開保存，AI 產出可以隨時重新產生。
3. AI 的推論在介面上必須明確標示為 AI，不能看起來像使用者寫的。
4. 每一筆 AI 產出都記錄來源筆記 ID、模型名稱、prompt 版本。
5. AI 失敗不影響原始資料，也不影響 App 的記錄功能。
6. 增量處理：只分析新增或變動的筆記，只重寫成員有變動的主題。
7. 手機是原始筆記的主資料。電腦離線時 App 完全可用。
8. 使用者不需要理解任何技術細節。設定以掃描 QR code 完成。

## 4. 系統架構

```
iPhone (SwiftUI + SwiftData)
  │  HTTPS，帶 CF-Access-Client-Id / Secret + 裝置 token
  ▼
Cloudflare Access ── 擋掉沒有 Service Token 的請求
  ▼
Cloudflare Tunnel（獨立 tunnel `jasmind`，工作排程器「JasMind Tunnel」登入時啟動）
  ▼
JasMind Server（FastAPI，127.0.0.1:8765，工作排程器「JasMind Server」登入時啟動）
  ├─ SQLite（data/jasmind.db）
  ├─ 工作佇列（整理、匯入）
  ├─ Ollama（127.0.0.1:11434）
  └─ Claude Code CLI（claude -p --output-format json）
```

後端只監聽 127.0.0.1，對外一律經過 Tunnel。後端不提供任何執行 shell 或任意指令的能力；呼叫 Claude CLI 時固定參數、不開放工具權限（`--allowedTools` 為空），筆記內容只透過 stdin 傳入。

## 5. 資料模型

### 5.1 手機端（SwiftData）

`Note`

| 欄位 | 型別 | 說明 |
|---|---|---|
| id | UUID | 手機產生，全域唯一 |
| text | String | 原始內容 |
| createdAt | Date | 建立時間 |
| updatedAt | Date | 最後修改時間 |
| deletedAt | Date? | 軟刪除，同步後由伺服器傳播刪除 |
| needsSync | Bool | 本機有尚未上傳的變更 |
| source | String | `app`、`share`、`widget`、`shortcut`、`obsidian` |

AI 結果在手機上是唯讀快取（P3 加入）：`Theme`、`NoteInsight`，每次同步整批覆寫，不需要遷移。

### 5.2 伺服器端（SQLite）

```sql
users(id TEXT PK, name TEXT, created_at)
devices(id TEXT PK, user_id FK, name, token_hash TEXT, created_at, last_seen_at, revoked_at)

notes(id TEXT PK, user_id FK, text, created_at, updated_at, deleted_at,
      source, content_hash, server_seq INTEGER)          -- 原始想法，AI 不寫入

note_analysis(note_id FK, content_hash, model, prompt_version,
              kind TEXT,            -- idea / mood / todo / question / other
              gist TEXT,            -- 一句話重點
              entities JSON, mood JSON, created_at,
              PRIMARY KEY(note_id, prompt_version))

note_vectors(note_id, content_hash, model, dim, embedding BLOB)  -- 正規化後的 float32
note_related(note_id, related_id, score)                 -- 每則筆記最相近的 3 則

themes(id TEXT PK, user_id FK, title, summary, status,   -- active / merged / archived
       model, prompt_version, member_hash, updated_at)
theme_members(theme_id FK, note_id FK, score REAL, assigned_by)  -- assigned_by: ai / user
theme_links(from_theme, to_theme, relation, note_ids JSON, model)
insights(id PK, user_id, theme_id NULL, kind,            -- duplicate / contradiction / open_question / extension / merge_suggestion
         text, note_ids JSON, model, prompt_version, created_at, dismissed_at)

runs(id PK, user_id, kind, status, started_at, finished_at,
     notes_processed, themes_changed, error TEXT, log TEXT)
settings(key PK, value JSON)                             -- 每個 AI 工作用哪個引擎
```

規則：
- `notes` 的每次寫入都遞增全域 `server_seq`，同步用它做游標。
- `note_analysis`、`note_vectors` 用 `content_hash` 判斷是否需要重算。
- 所有查詢都必須帶 `user_id`，由裝置 token 決定，不接受 client 傳入的 user_id。
- 每晚 03:00 把 `jasmind.db` 以 SQLite backup API 複製到 `backups/`，保留 30 份。

## 6. 認證與配對

兩層認證：
1. **Cloudflare Access Service Token**：全家共用一組，擋住所有外部掃描。
2. **裝置 token**：每支手機一組，綁定一個使用者。伺服器只存 SHA-256 雜湊，可以單獨撤銷。

配對流程：
1. 在電腦執行 `jasmind pair --user <名字> --device <裝置名>`。
2. 伺服器產生裝置 token，把 QR code 存成暫存圖檔並打開，按 Enter 後刪除。內容為：
   ```json
   {"v":1,"url":"https://jasmind.marekshen.net","cfId":"...","cfSecret":"...","token":"..."}
   ```
3. 手機在設定頁掃描，資料存進 Keychain，不存 UserDefaults。
4. 配對 QR code 只顯示在本機，不寫進任何檔案或 log。

### Cloudflare 設定步驟（P2 執行）

1. Zero Trust 控制台 → Access → Service Auth → Service Tokens → Create，名稱 `jasmind-app`，記下 Client ID 與 Client Secret（Secret 只顯示一次）。
2. Access → Applications → Add → Self-hosted，網域 `jasmind.marekshen.net`。
3. Policy：Action 選 Service Auth，Include 選 `jasmind-app`。
4. `cloudflared tunnel create jasmind`，設定檔 `%USERPROFILE%\.cloudflared\jasmind.yml` 把 `jasmind.marekshen.net` 指到 `http://127.0.0.1:8765`。DNS 的 CNAME 指向 `<tunnel id>.cfargotunnel.com`。
5. `server/scripts/install-tasks.ps1` 註冊兩個工作排程（伺服器、tunnel），登入時以無視窗方式啟動，結束後自動重啟。記錄檔在 `server/data/logs/`。
6. Service Token 存在 `server/data/cloudflare.env`（不進 git），`jasmind pair` 會讀取並放進 QR code。

## 7. 同步協定

手機為主，伺服器為副本，以 `updatedAt` 較新者為準（last-write-wins）。同一使用者通常只有一支手機，衝突極少。

```
POST /v1/sync
Request:  { "since": <server_seq 游標>, "changes": [Note...] }   // needsSync 的筆記
Response: { "cursor": <新游標>, "accepted": [id...], "changes": [Note...] }  // 其他裝置或匯入的變更
```

- 手機在以下時機同步：App 回到前景、新增或修改後 3 秒、手動下拉更新。
- 失敗就保留 `needsSync`，下次再試，不提示錯誤，只在設定頁顯示最後同步時間。
- 伺服器收到 `deletedAt` 的筆記時保留紀錄，並把它從主題移除。

## 8. API

所有路徑都需要 Access header 加上 `Authorization: Bearer <裝置 token>`。

| 方法 | 路徑 | 用途 |
|---|---|---|
| GET | /v1/me | 使用者名稱、伺服器版本、AI 引擎狀態 |
| POST | /v1/sync | 筆記同步 |
| POST | /v1/organize | 啟動整理，回傳 run_id；已有在跑的就回傳那一個 |
| GET | /v1/runs/{id} | 整理進度 |
| GET | /v1/knowledge?since= | 主題、成員、關聯、洞察（完整快照或差異） |
| POST | /v1/themes/{id}/feedback | 使用者把筆記移出主題、改主題名稱、隱藏洞察 |
| POST | /v1/ask | 問答（P4） |

## 9. AI 整理流程

每個步驟都可以獨立重跑，任何一步失敗只記錄在 `runs`，不影響其他步驟。

| 步驟 | 內容 | 預設引擎 | 觸發 |
|---|---|---|---|
| 1. 向量化 | 每筆筆記產生 embedding | Ollama `bge-m3` | content_hash 變動 |
| 2. 單筆萃取 | kind、gist、entities、mood，輸出 JSON | Ollama `qwen3:30b-a3b` | content_hash 或 prompt_version 變動 |
| 3. 歸入主題 | 新筆記與既有主題中心做相似度比對，超過門檻就歸入；剩下的用階層式分群（average linkage、cosine 距離，門檻與歸入相同），3 則以上的群組成為新主題 | 演算法 | 有新筆記 |
| 4. 主題撰寫 | 主題名稱與摘要，引用來源筆記 ID | Claude | member_hash 變動 |
| 5. 關聯與洞察 | 主題間關聯、重複、矛盾、未決問題、延伸思考、合併建議 | Claude | 有主題變動 |

- 心情類（kind = mood）不進主題，只用於時間軸與心情趨勢。
- 主題 ID 是穩定的。主題只會被合併或封存，不會因為重新分群就消失。
- 使用者在手機上把筆記移出主題，紀錄為 `assigned_by = user`，之後 AI 不會再把它放回去。
- 所有 prompt 放在 `server/prompts/*.md`，檔名帶版本號。輸出用 JSON Schema 驗證，不合格就重試一次，再失敗就記錄錯誤並跳過。
- 引擎設定：`settings.engines = {"embed":"ollama","extract":"ollama","theme":"claude","insight":"claude","ask":"claude"}`。`extract` 可以改成 `claude`；改成「全部 Claude」時，向量化仍然用 Ollama，因為 Claude 沒有 embedding。
- Claude 呼叫：`claude -p --output-format json --model sonnet`，一次送一個主題的筆記，避免超出 context。同時最多執行 1 個，額度用完時把該步驟標成「延後」，下次再跑。
- 觸發：手機按「整理」，或每天 02:00 自動執行。

## 10. Obsidian

- 匯入：`jasmind import-obsidian --user <名字> <vault 路徑>`。每個 `.md` 檔是一筆筆記，`source = obsidian`，id 由「vault 相對路徑」做 UUIDv5，重複匯入不會產生重複。日期優先取 frontmatter 的 `created`，沒有就用檔案修改時間。
- 匯出：每次整理後把主題寫成 `<vault>/JasMind/<主題>.md`，內容為摘要與 `[[來源筆記]]` 連結。這個資料夾由 JasMind 管理，每次整個覆寫，vault 其他地方不碰。
- 只對設定了 vault 路徑的使用者啟用。

## 11. 手機介面

| 畫面 | 內容 |
|---|---|
| 首頁 | 開啟後游標就在輸入框。上方是依日期分組的筆記列表（新的在上），可以搜尋。左滑刪除，點一下進入編輯 |
| 筆記 | 編輯內容、建立與修改時間、所屬主題（P3）、相關筆記（P3） |
| 知識庫（P3） | 主題列表 → 主題摘要 → 原始筆記；洞察卡片；尚未整理的筆記 |
| 心情（P4） | 時間軸與趨勢 |
| 問答（P4） | 對自己的知識庫提問，回答附上來源筆記 |
| 設定 | 掃描配對、使用者名稱、最後同步時間、伺服器狀態、立即整理 |

快速入口（P1）：
- Share Extension：從其他 App 分享文字或網址進來。
- App Intents：Siri 或捷徑「用 JasMind 記一下」，也可以綁在動作按鈕上。
- Widget：桌面與鎖定畫面，點一下直接開啟輸入框。
- Widget 和 Extension 透過 App Group `group.net.marekshen.jasmind` 共用 SwiftData 資料庫。

## 12. 隱私

- 伺服器上的資料管理者看得到所有使用者的內容。這件事要讓家人知道。
- 筆記內容會送到 Claude（Anthropic）處理；選擇「全部 Ollama」時資料不會離開家裡的電腦。設定頁要顯示目前的引擎。
- App 沒有追蹤，也沒有第三方 SDK。

## 13. 專案結構

```
docs/SPEC.md
ios/
  project.yml
  ExportOptions.plist
  JasMind/            App 原始碼
  JasMindTests/       單元測試
server/               P2 開始
  jasmind/            FastAPI app、同步、AI 流程
  prompts/
  tests/
.github/workflows/build.yml
```

## 14. CI

- 每次 push：macOS runner 產生專案、在模擬器上跑單元測試（repo 為 public，macOS 分鐘數免費）。
- commit 訊息含 `[ios]`、tag `v*`、或手動觸發：不簽署 archive → 匯出時用 API Key 簽署 → `altool` 上傳 TestFlight。
- build 號 = `github.run_number`。
- 需要的 GitHub Secrets：`ASC_KEY_ID`、`ASC_ISSUER_ID`、`ASC_KEY_P8`（API Key 角色為 Admin）。

## 15. 階段與驗收

### P0 手機筆記（本機）
- 新增、編輯、軟刪除、搜尋、依日期分組。
- 開啟 App 游標就在輸入框，送出後清空並保持焦點。
- 驗收：單元測試通過，TestFlight 安裝後可以離線使用。

### P1 快速入口
- Share Extension、App Intents（記一下）、Widget、App Group 共用資料庫。
- 驗收：從 Safari 分享、Siri、鎖定畫面三種方式都能新增筆記。

### P2 後端與同步
- FastAPI、SQLite、配對指令與 QR code、Keychain、同步協定、工作排程常駐、Cloudflare Tunnel 與 Access、每晚備份。
- 驗收：兩支手機各自配對，資料互不可見；電腦關機時手機照常記錄，開機後自動補同步。

### P3 AI 整理
- 安裝 `bge-m3`、`qwen3:30b-a3b`，實測速度後決定 `extract` 引擎。
- 步驟 1 至 5、整理按鈕與每晚自動整理、知識庫畫面、主題回饋。
- 驗收：新增 10 筆筆記後再整理，只處理這 10 筆與受影響的主題；每個主題都能點回原始筆記。

### P4 延伸
- Obsidian 匯入與匯出、問答（向量檢索 + Claude）、心情趨勢。

## 16. 電腦端操作

所有指令在 `server` 資料夾執行（`jasmind.cmd` 會使用 `.venv`）：

| 指令 | 用途 |
|---|---|
| `jasmind pair --user 爸爸 --device iPhone` | 建立使用者（不存在時）與裝置，顯示配對 QR code |
| `jasmind users` | 列出使用者、裝置、筆記數、最後連線 |
| `jasmind revoke <裝置 id 前幾碼>` | 撤銷裝置 |
| `jasmind organize --user 爸爸` | 在終端機直接跑一次整理並顯示記錄 |
| `jasmind engine` / `jasmind engine extract claude` / `jasmind engine all claude` | 查看或切換各步驟的 AI 引擎 |
| `jasmind backup` | 立即備份 |

開發：`.venv\Scripts\python -m pytest tests`。
