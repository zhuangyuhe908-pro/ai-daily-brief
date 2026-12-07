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
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-4-neon",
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
            print(f"  -> {model_name} 暫時無法使用，切換下一個...")
            last_error = e
    raise last_error

def send_to_line(topic_name: str, brief: DailyBrief):
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
    user_id = os.getenv("LINE_USER_ID")
    if not token or not user_id:
        print(f"⚠️ 未設定 LINE 金鑰，跳過 LINE 推播（{topic_name}）")
        return

    # 組合純文字訊息內容
    lines = [f"【{topic_name}】", ""]
    if hasattr(brief, "summary") and brief.summary:
        lines.append(f"📌 重點總結：\n{brief.summary}\n")

    # 自動抓出新聞清單欄位（相容 items / news / articles 等命名）
    news_list = getattr(brief, "items", None) or getattr(brief, "news", None) or []
    for idx, item in enumerate(news_list, 1):
        title = getattr(item, "title", "")
        desc = getattr(item, "summary", "") or getattr(item, "content", "")
        url = getattr(item, "url", "") or getattr(item, "link", "")
        lines.append(f"{idx}. {title}")
        if desc:
            lines.append(f"   {desc}")
        lines.append("")

    text_message = "\n".join(lines).strip()
    # LINE 單則純文字上限為 5000 字，保險起見做個截斷
    if len(text_message) > 4900:
        text_message = text_message[:4900] + "\n...(內容過長已截斷)"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    payload = {
        "to": user_id,
        "messages": [{"type": "text", "text": text_message}],
    }

    resp = requests.post(
        "https://api.line.me/v2/bot/message/push",
        headers=headers,
        json=payload,
        timeout=15,
    )
    if resp.status_code == 200:
        print(f"✅ 已成功推播「{topic_name}」至 LINE！")
    else:
        print(f"❌ LINE 推播失敗 ({resp.status_code}): {resp.text}")
def send_to_discord(webhook_url: str, topic_name: str, color: int, footer: str, brief: DailyBrief):
    tw_now = datetime.now(timezone(timedelta(hours=8)))
    date_str = tw_now.strftime("%Y/%m/%d")

    fields = []
    for idx, item in enumerate(brief.items, start=1):
        safe_url = item.url.strip() if item.url and len(item.url.strip()) <= 900 else ""
        link_line = f"\n[閱讀原文]({safe_url})" if safe_url.startswith("http") else ""
        value = f"{item.summary}\n**關注焦點：** {item.takeaway}{link_line}"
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
    if not GEMINI_API_KEY:
        print("[錯誤] 讀不到 GEMINI_API_KEY，請檢查 .env 格式並記得按 Ctrl+S 存檔。")
        return

    config = load_config()
    client = genai.Client(api_key=GEMINI_API_KEY)

    for topic in config["topics"]:
        print(f"\n正在處理：{topic['name']}...")
        webhook_url = os.getenv(topic["webhook_env"], "").strip()
        if not webhook_url:
            print(f"[跳過] 未設定 {topic['name']} 的 Discord Webhook（{topic['webhook_env']}）。")
            continue

        raw_news, link_map = fetch_news(topic["feeds"])
        if not raw_news:
            print(f"[警告] {topic['name']} 沒有抓到新聞。")
            continue

        color_int = int(topic["color"].lstrip("#"), 16)
        brief = generate_brief(client, topic["name"], topic["system_instruction"], raw_news, link_map)
        send_to_discord(webhook_url, topic["name"], color_int, topic["footer"], brief)
        send_to_line(topic["name"], brief)


if __name__ == "__main__":
    main()