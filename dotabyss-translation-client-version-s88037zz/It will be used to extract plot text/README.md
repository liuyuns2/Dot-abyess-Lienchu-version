# 提取劇情文本的工具鏈

官方改版後，**劇情文本（novels）**要從官方 CDN 的 Unity bundle 下載解包才拿得到——
不像 UI／系統文字可以從 masterdata 直接讀。這個資料夾放的就是那套工具。

> 這是「A 產線」。另一條「B 產線」（UI／系統文字）見上層的 `HANDOVER.md`。
> **兩條都做完才算一次完整更新。**

## ⚠️ 使用限制（2026-09-21 新增，請先讀完）

**這套工具鏈只有一個用途：抽取官方劇情原文，翻成繁體中文回饋給玩家。**

2026-09-21 起官方在 API 前面掛了 WAF，會**認 TLS 指紋擋掉腳本流量**（症狀見
`官方更新交接手冊.md` §8）。`tools/DotAbyss.py` 裡的 `TlsAdapter` 就是為了讓抽取
流程在改版後還跑得動而繞過那道偵測的。這段程式碼有明確邊界：

**不得**用於——

- 工作室、代練、刷帳號、自動化遊玩、機器人農場
- 任何形式的商業營利或轉售
- 高頻／大量請求官方伺服器
- 繞過付費、轉蛋、體力或任何遊戲內限制

官方那道 WAF **本來就是為了擋工作室**而設的。這裡繞過它，是為了在改版後仍能取得
劇情原文來翻譯：一次官方改版只跑一輪、純讀取、不碰任何遊戲內行為。挪作上述用途，
等於坐實官方要擋的那件事，也背離這個專案存在的理由。

請求量請維持在「一次改版跑一輪」的量級：不要反覆重跑、不要調高 `DotAbyss.py` 的
`MAX_THREADS`（預設 16）去壓官方。

## 檔案

| 項目 | 說明 |
|---|---|
| **本檔** | 環境安裝、一鍵指令、參數覆寫、產出導覽 —— **先讀這份** |
| `官方更新交接手冊.md` | 接在本檔後面：每一步在做什麼、產出結構、驗證指令、常見錯誤、交付檢查表 |
| `tools/OfficialNovelUpdate.ps1` | 一鍵入口，依序跑完所有階段 |
| 工作區 `watch/check_update.py` | **跑之前先問這個**：官方更新上線了沒（不在本 repo；`watch/watch_update.py` 輪詢到更新到齊為止） |
| `tools/*.py` | 各階段工具（抓 catalog、下載、解包、套翻譯記憶、驗證…） |
| `tools/manual/` | 素材抽取，不在更新流程裡，要用時手動跑（見下表） |

### `tools/manual/` 素材抽取

| 工具 | 用途 |
|---|---|
| `ExtractStand.py <bundle 資料夾>` | 從 bundle 抽立繪；讀同層 `assets.json`，輸出到同層 `Stand/`。Windows 要先設 `PYTHONUTF8=1` |
| `ExtractSpine.py <bundle 資料夾>` | 從 bundle 抽 Spine 動畫；同上，輸出到同層 `Spine/` |
| `OrganizeStandImages.py` | 依圖片清單 CSV 整理抽出來的立繪 PNG |
| `CollectStandPngsByName.py` | 依檔名把立繪類 PNG 收到同一個資料夾 |
| `ComposeNovelCharaStands.py` | 把劇情立繪圖集（身體＋表情）拼成可看的 PNG |
| `PrepareR18NovelVoiceManifest.py` | 從 `assets.json` 列出 R18 劇情語音 bundle 清單 |
| `PrepareR18NovelBgvManifest.py` | 同上，列 R18 劇情 BGV bundle |
| `ExtractR18NovelVoiceAcb.py` | 依上面的清單從已下載的 bundle 抽出 ACB 音檔 |

## 快速開始

首次使用先建 Python 環境（在 `tools/` 裡）：

```powershell
Set-Location "<這個資料夾>\tools"
py -3.12 -m venv .venv
& ".\.venv\Scripts\python.exe" -m pip install requests msgpack pycryptodome rich UnityPy
# 驗證裝好了（少任何一個之後會在中途才炸）
& ".\.venv\Scripts\python.exe" -c "import requests,msgpack,Crypto,rich,UnityPy; print('Python dependencies OK')"
```

之後每次官方更新只要：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
Set-Location "<這個資料夾>\tools"
.\OfficialNovelUpdate.ps1
```

**路徑全部自動推導，clone 下來直接能跑，不用改腳本。**
執行時會先印出推導結果，確認無誤再讓它跑：

```
工具目錄   : ...\It will be used to extract plot text\tools
本 repo    : ...\Dot-abyess-Lienchu-version
輸出根     : ...\dotabyss-output      ← 在 repo 外，不會污染版控
額外記憶庫 : （無 -X-，僅用本 repo 的 novels 當翻譯記憶）
```

推導規則以**本腳本的位置**為基準，不依賴外層目錄叫什麼名字。

### 關於「翻譯記憶」

腳本會拿既有翻譯自動填好能沿用的句子，只留真正的新句子給你翻。來源：

| 來源 | 說明 |
|---|---|
| `<本 repo>\...\novels` | 一定會用 |
| `<本 repo>\...\novels_untranslated_only` | 一定會用 |
| `<同層>\-X-\novels` | **選用**。這是原作者的另一個獨立 repo，接手者通常沒有；偵測不到就自動略過，不影響執行 |

若你手上也有 `-X-` 那個 repo，把它跟本 repo 放在同一層即可自動被認出。

### 需要覆寫時

```powershell
.\OfficialNovelUpdate.ps1 -UpdateDate "2026-08-06"        # 補跑指定日期
.\OfficialNovelUpdate.ps1 -BaseDir "X:\輸出"               # 換輸出位置
.\OfficialNovelUpdate.ps1 -RepoRoot "X:\含-X-的那層"        # 指定額外記憶庫
.\OfficialNovelUpdate.ps1 -PythonExe "C:\Python312\python.exe"
```

## 這裡「沒有」什麼

為了不把 repo 撐大，以下**刻意不收**，需要時自行取得或由腳本產生：

- `MasterData.json`（約 30MB，每次改版都不同，跑腳本會自動抓最新的）
- `assets.json`、`catalog_1.bin`（下載產物，數百 MB）
- Unity 安裝檔、build log 等與劇情提取無關的檔案

## 跑完之後

產出在 `<BaseDir>\output\official_update_<日期>\`，重點看：

| 項目 | 意義 |
|---|---|
| `pending_novels\` | **要翻的東西**（只補空 value，別動日文 key） |
| `pending_novels_with_name\` | 對照用：每句的說話者（`name`／`jp`／`zh`），照劇情順序；譯文仍填在 `pending_novels` |
| `new_folders_only\` | 全新劇情資料夾 |
| `empty_translations\*.html` | 空值報告，可視化 |
| `l2d_changes.txt` | 相對上一版新增／移除的 L2D |

翻完 → 驗證（手冊第 5 節）→ 同步回 repo（手冊第 6 節）→
**再回上層 `HANDOVER.md` 第 3 節重建分包＋更新 manifest，push 後跑 `verify_cdn.py`**。

> 這最後一步最容易漏：本工具鏈**不會動 manifest、也不驗 CDN**，
> 漏了的話劇情進了 repo，玩家還是拿不到。
