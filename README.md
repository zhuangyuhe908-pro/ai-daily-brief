# 🤖 AI Daily Brief — 零月租 Serverless LINE 智能互動與自動化情報系統

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat&logo=python&logoColor=white)
![LINE Messaging API](https://img.shields.io/badge/LINE-Messaging%20API-06C755?style=flat&logo=line&logoColor=white)
![Vercel](https://img.shields.io/badge/Deploy-Vercel%20Serverless-000000?style=flat&logo=vercel&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/Automation-GitHub%20Actions-2088FF?style=flat&logo=githubactions&logoColor=white)

一套結合 **AI 自動化資料管線**、**LINE Flex 互動卡片** 與 **Google 試算表後台** 的零伺服器月租解決方案。  
透過「背景定時生產資料 × 前端隨選即查」的解耦架構，讓個人、付費社群或中小企業在**不支付套裝系統月租費與 LINE 主動推播費**的前提下，擁有高穩定、可自訂排版且支援全市場即時搜尋的官方帳號機器人。

---

## ✨ 實測成果與商業亮點

| 指標項目 | 實測表現 | 解決的商業痛點 |
| :--- | :--- | :--- |
| **伺服器與推播月費** | **NT$ 0 / 月** | 採用 GitHub Actions + Vercel + LINE Reply API，徹底避開免費帳號每月 200 則推播上限 |
| **客戶後台維護門檻** | **改試算表即同步** | 內建 Google 試算表 CSV 模組，非技術客戶修改價格、方案或圖文按鈕免動程式碼 |
| **即時查詢回應速度** | **約 0.5 秒** | 避開 Serverless 10 秒超時斷線風險，輸入任意關鍵字或股票代號秒回最新報導 |
| **尖峰排程效能優化** | **12m 28s → 4m 24s** | 導入跨模型快速切換（Fail Fast）與動態置頂（Sticky Model），尖峰時段提速近 3 倍 |
| **防當機與防資料洗白** | **雙重容錯保護** | 單一來源逾時自動跳過、寫檔採原子替換（Atomic Write），AI 失敗自動保留昨日資料 |

---

## 🏗 系統雙管線架構

```mermaid
flowchart LR
    subgraph A["管線 A：背景自動化生產（每日定時執行）"]
        A1[GitHub Actions<br/>cron 排程] --> A2[main.py<br/>RSS 限時抓取＋重試]
        A2 --> A3[Gemini API + Pydantic<br/>多模型快速切換＋動態置頂]
        A3 --> A4[原子寫入<br/>latest_briefs.json]
        A4 -.失敗保留舊檔 & 告警.-> A5[Discord / Email 告警]
    end

    subgraph B["管線 B：前端即時查詢（免費無上限 Reply）"]
        B1[LINE 使用者<br/>選單 / 快捷鈕 / 關鍵字] --> B2[Vercel Serverless<br/>api/webhook.py]
        B2 --> B3{四層查詢分流}
        B3 -->|1. 主題 / 今日總覽| B4[Flex 單張詳情 / 左右輪播卡]
        B3 -->|2. 試算表商務後台| B5[Google Sheets CSV 價目 / 預約卡]
        B3 -->|3. 站內精選搜尋| B6[今日精選＋AI 關注焦點]
        B3 -->|4. 全市場即查| B7[Google News RSS 0.5 秒秒回]
    end

    A4 -->|Git Push 自動觸發部署| B2
```

---

## 📱 實際操作畫面展示

> 💡 **體驗方式**：加入 Demo 官方帳號好友後，即可直接點擊底部選單或輸入關鍵字（如 `今日總覽`、`台股`、`鴻海`、`0050`、`價目表`）實測回覆速度與互動卡片。

| 五大主題左右滑動總覽 | 全市場即時個股搜尋 | Google 試算表免寫程式後台 |
| :---: | :---: | :---: |
| ![今日總覽輪播](https://github.com/user-attachments/assets/ade9b543-eb89-43b6-9863-e0a36a19c127) | ![全市場即時個股搜尋](https://github.com/user-attachments/assets/d3ec30c2-eb49-4321-ad39-ef4bc4c6e9cd) | ![Google 試算表免寫程式後台](https://github.com/user-attachments/assets/27cffc3d-8959-4cf0-a545-8ceec3b591bb) |

---

## 🛠 核心技術與穩定性設計

- **Pydantic 結構化 AI 輸出**：強制規範模型回傳固定欄位（`headline`、`title`、`summary`、`takeaway`），杜絕格式跑版造成系統崩潰。
- **Fail Fast ＋ Sticky Model 備援機制**：遇到 API `429 / 503 / 504` 高負載錯誤時立即切換備援模型不原地空等；任一模型成功回應後自動升為第一順位，大幅縮短批次處理時間。
- **RSS 逾時防護與原子寫入（Atomic Write）**：改由 `requests` 設定 15 秒超時與重試抓取 RSS；更新資料時先寫入 `.tmp` 暫存檔再以 `os.replace()` 替換，防止中途異常損毀 JSON。
- **四層查詢降級與安全驗證**：Webhook 端執行 `HMAC-SHA256` 簽章驗證，並依「主題比對 → Google 試算表 CSV 後台 → 精選 JSON 搜尋 → Google News RSS 備援」分流，確保 100% 在 Vercel 10 秒執行限制內穩定回應。

---

## 📂 專案結構

```text
ai-daily-brief/
├── .github/workflows/
│   └── daily_brief.yml    # GitHub Actions 每日自動排程與同步腳本
├── api/
│   └── webhook.py         # Vercel Serverless LINE Webhook（試算表後台＋四層查詢＋Flex 組裝）
├── config.json            # 主題名稱、品牌配色（Hex）、RSS 來源與系統提示詞設定
├── main.py                # 核心排程引擎（抓新聞、AI 摘要、原子寫檔、失敗告警）
├── latest_briefs.json     # 資料中繼站（背景產出、前端即查）
└── requirements.txt       # Python 套件依賴清單
```

---

## 💼 可客製化延伸之商業場景

此套架構已模組化，僅需替換資料來源與卡片模板，即可快速客製為不同行業使用：

1. **實體店家 / 診所 / 品牌（零月租互動導覽）**：客戶直接在 Google 試算表維護價目表、服務項目、營業時間與預約按鈕，省下每月數千元的套裝系統月費。
2. **付費社群 / KOL（專屬每日情報機器人）**：串接特定產業新聞或研究清單，每日自動整理重點並同步支援 LINE 與 Discord 群組。
3. **企業內部團隊（競品與標案自動監控）**：定時追蹤政府採購公告、法規更新或競品新聞，每日上班前自動產出重點摘要。

---

## 📬 合作與客製開發聯繫

如果您有 **LINE 官方帳號互動客製、Python 自動化爬蟲排程、AI 資料摘要整合** 需求，歡迎聯繫討論：
- **Email**：`（填入你的聯絡信箱）`
- **Demo 體驗 LINE ID**：`（填入你的官方帳號 ID，例如 @xxxxxx）`
