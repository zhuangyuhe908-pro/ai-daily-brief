import json
import os
import time
from datetime import datetime, timezone, timedelta

import feedparser
import requests
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()

FALLBACK_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-4-hydrogen",
]


def load_config(path: str = "config.json") -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def generate_with_retry(client, model, contents, config=None, max_retries=3, delay=20):
    for attempt in range(1, max_retries + 1):
        try:
            return client.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
        except errors.ServerError as e:
            print(f"第 {attempt} 次呼叫失敗（伺服器忙碌）：{e}")
            if attempt < max_retries:
                print(f"等待 {delay} 秒後重試...")
                time.sleep(delay)
            else:
                raise


class NewsItem(BaseModel):
    news_id: str = Field(description="對應新聞清單中的編號，例如 N1、N2")
    title: str = Field(description="精簡有力的繁體中文標題（25字內）")
    summary: str = Field(description="客觀重點摘要，盡量保留具體公司名或數據（80字內）")
    takeaway: str = Field(description="一句話點出值得關注的產業或市場焦點（45字內）")
    url: str = ""


class DailyBrief(BaseModel):
    headline: str = Field(description="今日一句話核心主軸（30字內）")
    items: list[NewsItem] = Field(description="精選重點新聞清單（3到5則）")


def fetch_news(feed_urls: list[str], limit_per_feed: int = 8) -> tuple[str, dict[str, str]]:
    articles = []
    link_map: dict[str, str] = {}
    seen_titles = set()
    idx = 1
    for url in feed_urls:
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:limit_per_feed]:
                title = getattr(entry, "title", "").strip()
                link = getattr(entry, "link", "").strip()
                if title and title not in seen_titles:
                    seen_titles.add(title)
                    news_id = f"N{idx}"
                    link_map[news_id] = link
                    articles.append(f"[{news_id}] 標題：{title}")
                    idx += 1
        except Exception as e:
            print(f"[警告] 讀取 RSS 失敗 ({url})：{e}")
    return "\n".join(articles), link_map


def generate_brief(
    client: genai.Client,
    topic_name: str,
    system_instruction: str,
    raw_news: str,
    link_map: dict[str, str],
) -> DailyBrief:
    prompt = f"以下是今日蒐集到的「{topic_name}」相關新聞清單，請從中挑選 3 到 5 則最重要、不重複的消息並整理成結構化晨報，務必填入正確的 news_id：\n\n{raw_news}"
    last_error = None
    for model_name in FALLBACK_MODELS:
        try:
            print(f"  -> 嘗試呼叫 {model_name}...")
            response = generate_with_retry(
                client=client,
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    response_mime_type="application/json",
                    response_schema=DailyBrief,
                    temperature=0.3,
                ),
            )
            brief = DailyBrief.model_validate_json(response.text)
            for item in brief.items:
                item.url = link_map.get(item.news_id, "")
            return brief
        except Exception as e:
            last_error = e
            print(f"  -> {model_name} 暫時無法使用（{e}），切換下一個...")
    raise last_error
def send_to_line(topic_name: str, brief: DailyBrief, color: str = "#1e293b"):
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
    user_id = os.getenv("LINE_USER_ID")
    if not token or not user_id:
        print(f"⚠️ 未設定 LINE 金鑰，跳過 LINE 推播（{topic_name}）")
        return

    # 確保主題色是標準 #RRGGBB 格式
    theme_color = color.strip() if color else "#1e293b"
    if not theme_color.startswith("#"):
        theme_color = f"#{theme_color}"

    tw_now = datetime.now(timezone(timedelta(hours=8)))
    date_str = tw_now.strftime("%Y/%m/%d")

    body_contents = []
    news_list = getattr(brief, "items", None) or getattr(brief, "news", None) or []

    for idx, item in enumerate(news_list, 1):
        title = getattr(item, "title", "") or "無標題"
        desc = getattr(item, "summary", "") or getattr(item, "content", "")
        takeaway = getattr(item, "takeaway", "")
        url = (getattr(item, "url", "") or getattr(item, "link", "")).strip()

        item_box = {
            "type": "box",
            "layout": "vertical",
            "spacing": "xs",
            "contents": [
                {
                    "type": "text",
                    "text": f"{idx}. {title}",
                    "weight": "bold",
                    "size": "sm",
                    "color": "#111111",
                    "wrap": True,
                }
            ],
        }

        if desc:
            item_box["contents"].append(
                {
                    "type": "text",
                    "text": desc,
                    "size": "xs",
                    "color": "#555555",
                    "wrap": True,
                }
            )

        # 加上「關注焦點」淺灰底色區塊
        if takeaway:
            item_box["contents"].append(
                {
                    "type": "box",
                    "layout": "vertical",
                    "backgroundColor": "#f1f5f9",
                    "cornerRadius": "md",
                    "paddingAll": "sm",
                    "margin": "xs",
                    "contents": [
                        {
                            "type": "text",
                            "text": f"💡 關注焦點：{takeaway}",
                            "size": "xs",
                            "color": "#334155",
                            "weight": "bold",
                            "wrap": True,
                        }
                    ],
                }
            )

        if url.startswith("http") and len(url) <= 1000:
            item_box["contents"].append(
                {
                    "type": "text",
                    "text": "🔗 閱讀原文",
                    "size": "xs",
                    "color": "#1a73e8",
                    "margin": "xs",
                    "action": {
                        "type": "uri",
                        "label": "閱讀原文",
                        "uri": url,
                    },
                }
            )

        body_contents.append(item_box)
        if idx < len(news_list):
            body_contents.append({"type": "separator", "margin": "md"})

    if not body_contents:
        body_contents.append({"type": "text", "text": "今日無新情報", "size": "sm"})

    flex_bubble = {
        "type": "bubble",
        "size": "giga",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": theme_color,
            "contents": [
                {
                    "type": "text",
                    "text": f"📌 {topic_name}",
                    "weight": "bold",
                    "size": "md",
                    "color": "#ffffff",
                    "wrap": True,
                },
                {
                    "type": "text",
                    "text": date_str,
                    "size": "xs",
                    "color": "#e2e8f0",
                    "margin": "xs",
                },
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "md",
            "contents": body_contents,
        },
    }

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    payload = {
        "to": user_id,
        "messages": [
            {
                "type": "flex",
                "altText": f"【{topic_name}】{date_str} 晨報已送達",
                "contents": flex_bubble,
            }
        ],
    }

    resp = requests.post(
        "https://api.line.me/v2/bot/message/push",
        headers=headers,
        json=payload,
        timeout=15,
    )
    if resp.status_code == 200:
        print(f"✅ 已成功推播「{topic_name}」卡片至 LINE！")
    else:
        print(f"❌ LINE 推播失敗 ({resp.status_code}): {resp.text}")
def send_to_discord(webhook_url: str, topic_name: str, color: int, footer: str, brief: DailyBrief):
    tw_now = datetime.now(timezone(timedelta(hours=8)))
    date_str = tw_now.strftime("%Y/%m/%d")

    fields = []
    for idx, item in enumerate(brief.items, start=1):
        safe_url = item.url.strip() if item.url and len(item.url.strip()) <= 900 else ""
        link_line = f"\n[閱讀原文]({safe_url})" if safe_url.startswith("http") else ""
        value = f"{item.summary}\n> 💡 **關注焦點：** {item.takeaway}{link_line}"
        fields.append({
            "name": f"{idx}. {item.title[:240]}",
            "value": value[:1000],
            "inline": False,
        })

    payload = {
        "username": topic_name,
        "embeds": [
            {
                "title": f"📰 {topic_name} | {date_str}",
                "description": f"**今日主軸：** {brief.headline}",
                "color": color,
                "fields": fields,
                "footer": {"text": footer},
                "timestamp": tw_now.isoformat(),
            }
        ],
    }

    res = requests.post(webhook_url, json=payload, timeout=15)
    if res.status_code in (200, 204):
        print(f"[成功] 已推播「{topic_name}」至 Discord！")
    else:
        print(f"[失敗] 推播「{topic_name}」錯誤（狀態碼 {res.status_code}）：{res.text}")


def main():
    from datetime import datetime, timezone, timedelta

    if not GEMINI_API_KEY:
        print("[錯誤] 讀不到 GEMINI_API_KEY，請檢查 .env 格式並記得按 Ctrl+S 存檔。")
        return

    config = load_config()
    client = genai.Client(api_key=GEMINI_API_KEY)
    client = genai.Client(
        api_key=GEMINI_API_KEY,
        http_options=types.HttpOptions(timeout=60_000),
    )

    # 記錄台灣時間，準備把 5 份晨報存進字典
    tw_time = datetime.now(timezone(timedelta(hours=8))).strftime("%Y/%m/%d %H:%M")
    # 先讀取舊資料，避免某主題塞車被跳過時，把原本的資料洗掉
    if os.path.exists("latest_briefs.json"):
        with open("latest_briefs.json", "r", encoding="utf-8") as f:
            try:
                saved_briefs = json.load(f)
            except json.JSONDecodeError:
                saved_briefs = {}
    else:
        saved_briefs = {}

    for topic in config["topics"]:
        print(f"\n正在處理：{topic['name']}...")

        raw_news, link_map = fetch_news(topic["feeds"])
        if not raw_news:
            print(f"[警告] {topic['name']} 沒有抓到新聞。")
            continue

        color_int = int(topic["color"].lstrip("#"), 16)
        try:
            brief = generate_brief(client, topic["name"], topic["system_instruction"], raw_news, link_map)
        except Exception as e:
            print(f"[跳過] {topic['name']} 生成失敗（伺服器忙碌）：{e}")
            continue

        # 1. 存入資料庫字典（以關鍵字當作索引，之後 LINE 按鈕點選就能秒回）
        keyword = topic.get("keyword", topic["name"])
        saved_briefs[keyword] = {
            "name": topic["name"],
            "color": topic["color"],
            "updated_at": tw_time,
            "brief": brief.model_dump() if hasattr(brief, "model_dump") else brief
        }

        # 2. 有設定 Discord Webhook 才推播（留空就只存檔，不洗版）
        webhook_env = topic.get("webhook_env", "").strip()
        webhook_url = os.getenv(webhook_env, "").strip() if webhook_env else ""
        if webhook_url:
            send_to_discord(webhook_url, topic["name"], color_int, topic["footer"], brief)
        else:
            print(f"[略過 Discord] {topic['name']} 未設定 Webhook，僅存檔給 LINE 點選。")

        # 3. 如果要早上 7 點主動推播到 LINE，把下面這行的 # 拿掉
        # send_to_line(topic["name"], brief, topic["color"])

        # 每個主題跑完停 15 秒，避開免費版每分鐘 5 次 (RPM) 限制
        print("⏳ 休息 15 秒再處理下一個主題...")
        time.sleep(15)

    # 全部跑完後，存成 latest_briefs.json
    with open("latest_briefs.json", "w", encoding="utf-8") as f:
        json.dump(saved_briefs, f, ensure_ascii=False, indent=2)
    print(f"\n✅ 已成功將 {len(saved_briefs)} 份晨報存入 latest_briefs.json！")

if __name__ == "__main__":
    main()