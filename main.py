import json
import os
import sys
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
ALERT_DISCORD_WEBHOOK = os.getenv("ALERT_DISCORD_WEBHOOK", "").strip()

# 將回應最穩定的模型放第一順位，大幅縮短雲端排程耗時
FALLBACK_MODELS = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
]

REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def load_config(path: str = "config.json") -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json_atomically(filepath: str, data: dict) -> None:
    """原子寫入：先寫入暫存檔再替換正式檔，防止中途異常把 JSON 寫壞"""
    tmp_path = f"{filepath}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, filepath)


def generate_with_retry(client, model, contents, config=None, max_retries=2, delay=20):
    """針對 429 頻率限制、5xx 伺服器忙碌與網路逾時做重試；其他錯誤立即交給下一個備援模型"""
    for attempt in range(1, max_retries + 1):
        try:
            return client.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
        except errors.APIError as e:
            status_code = getattr(e, "code", None)
            is_retryable = status_code in (429, 500, 502, 503, 504) or isinstance(e, errors.ServerError)
            print(f"  [第 {attempt} 次失敗] {model} API 錯誤（狀態碼 {status_code}）：{e}")
            if is_retryable and attempt < max_retries:
                print(f"  ⏳ 等待 {delay} 秒後重試...")
                time.sleep(delay)
            else:
                raise
        except Exception as e:
            err_msg = str(e).lower()
            is_timeout = "timeout" in err_msg or "timed out" in err_msg or "connection" in err_msg
            print(f"  [第 {attempt} 次失敗] {model} 連線異常：{e}")
            if is_timeout and attempt < max_retries:
                print(f"  ⏳ 等待 {delay} 秒後重試...")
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


def fetch_news(
    feed_urls: list[str],
    limit_per_feed: int = 8,
    timeout: int = 15,
    retries: int = 2,
) -> tuple[str, dict[str, str]]:
    """使用 requests 設定 15 秒逾時與重試抓取 RSS，避免單一網站卡死整支程式"""
    articles = []
    link_map: dict[str, str] = {}
    seen_titles = set()
    idx = 1

    for url in feed_urls:
        feed = None
        for attempt in range(1, retries + 1):
            try:
                resp = requests.get(url, headers=REQUEST_HEADERS, timeout=timeout)
                resp.raise_for_status()
                feed = feedparser.parse(resp.content)
                break
            except Exception as e:
                print(f"  [警告] 讀取 RSS 第 {attempt} 次失敗 ({url})：{e}")
                if attempt < retries:
                    time.sleep(3)

        if not feed or not getattr(feed, "entries", None):
            continue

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
    prompt = (
        f"以下是今日蒐集到的「{topic_name}」相關新聞清單，"
        f"請從中挑選 3 到 5 則最重要、不重複的消息並整理成結構化晨報，"
        f"務必填入正確的 news_id：\n\n{raw_news}"
    )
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
            if not brief.items:
                raise ValueError("AI 回傳的新聞清單為空")
            for item in brief.items:
                item.url = link_map.get(item.news_id, "")
            print(f"  ✅ {model_name} 生成成功（共 {len(brief.items)} 則）")
            return brief
        except Exception as e:
            last_error = e
            print(f"  -> {model_name} 暫時無法使用，切換下一個備援模型...")
    raise last_error


def send_to_line(topic_name: str, brief: DailyBrief, color: str = "#1e293b"):
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
    user_id = os.getenv("LINE_USER_ID")
    if not token or not user_id:
        print(f"⚠️ 未設定 LINE 金鑰，跳過 LINE 推播（{topic_name}）")
        return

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

    try:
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
    except Exception as e:
        print(f"❌ LINE 推播發生連線錯誤：{e}")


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

    try:
        res = requests.post(webhook_url, json=payload, timeout=15)
        if res.status_code in (200, 204):
            print(f"[成功] 已推播「{topic_name}」至 Discord！")
        else:
            print(f"[失敗] 推播「{topic_name}」錯誤（狀態碼 {res.status_code}）：{res.text}")
    except Exception as e:
        print(f"[失敗] Discord 推播連線異常（不影響 JSON 存檔）：{e}")


def send_failure_alert(failed_topics: list[str], tw_time: str) -> None:
    """若有主題更新失敗，且已設定 ALERT_DISCORD_WEBHOOK，則主動發送告警通知"""
    if not ALERT_DISCORD_WEBHOOK or not failed_topics:
        return

    payload = {
        "username": "AI 晨報監控告警",
        "embeds": [
            {
                "title": "⚠️ AI 晨報排程部分/全部失敗",
                "description": (
                    f"執行時間：{tw_time}\n"
                    f"以下主題本次更新失敗（已自動保留前次舊資料）：\n"
                    + "\n".join(f"• {name}" for name in failed_topics)
                ),
                "color": 0xDC2626,
            }
        ],
    }
    try:
        requests.post(ALERT_DISCORD_WEBHOOK, json=payload, timeout=10)
        print("🚨 已發送失敗告警通知至 Discord。")
    except Exception as e:
        print(f"[警告] 告警通知發送失敗：{e}")


def main():
    if not GEMINI_API_KEY:
        print("[錯誤] 讀不到 GEMINI_API_KEY，請檢查 .env 或 GitHub Secrets 設定。")
        sys.exit(1)

    config = load_config()
    client = genai.Client(
        api_key=GEMINI_API_KEY,
        http_options=types.HttpOptions(timeout=60_000),
    )

    tw_time = datetime.now(timezone(timedelta(hours=8))).strftime("%Y/%m/%d %H:%M")

    # 讀取現有資料，若部分主題異常則自動保留前次內容，避免資料被洗白
    saved_briefs = {}
    if os.path.exists("latest_briefs.json"):
        try:
            with open("latest_briefs.json", "r", encoding="utf-8") as f:
                saved_briefs = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            print(f"[警告] 舊的 latest_briefs.json 格式異常，將重新建立：{e}")
            saved_briefs = {}

    topics = config.get("topics", [])
    success_topics: list[str] = []
    failed_topics: list[str] = []

    for idx, topic in enumerate(topics, start=1):
        topic_name = topic["name"]
        print(f"\n[{idx}/{len(topics)}] 正在處理：{topic_name}...")

        raw_news, link_map = fetch_news(topic["feeds"])
        if not raw_news:
            print(f"[跳過] {topic_name} 沒有抓到任何新聞，保留前次資料。")
            failed_topics.append(f"{topic_name}（RSS 無資料）")
            continue

        color_int = int(topic["color"].lstrip("#"), 16)
        try:
            brief = generate_brief(
                client,
                topic_name,
                topic["system_instruction"],
                raw_news,
                link_map,
            )
        except Exception as e:
            print(f"[跳過] {topic_name} 所有模型皆失敗（保留前次資料）：{e}")
            failed_topics.append(f"{topic_name}（AI 生成失敗）")
            continue

        # 1. 更新資料庫字典（僅於有效產出時覆蓋）
        keyword = topic.get("keyword", topic_name)
        saved_briefs[keyword] = {
            "name": topic_name,
            "color": topic["color"],
            "updated_at": tw_time,
            "brief": brief.model_dump() if hasattr(brief, "model_dump") else brief,
        }
        success_topics.append(topic_name)

        # 2. 有設定 Discord Webhook 才推播
        webhook_env = topic.get("webhook_env", "").strip()
        webhook_url = os.getenv(webhook_env, "").strip() if webhook_env else ""
        if webhook_url:
            send_to_discord(webhook_url, topic_name, color_int, topic["footer"], brief)
        else:
            print(f"[略過 Discord] {topic_name} 未設定 Webhook，僅存檔給 LINE 點選。")

        # 3. 維持全手動零推播模式（不消耗 LINE 免費推播額度）
        # send_to_line(topic_name, brief, topic["color"])

        # 最後一個主題跑完不需多等 15 秒
        if idx < len(topics):
            print("⏳ 冷卻 15 秒，避開免費版 RPM 頻率限制...")
            time.sleep(15)

    # 只有在至少有資料可寫時，以原子寫入更新 JSON
    if saved_briefs:
        save_json_atomically("latest_briefs.json", saved_briefs)
        print(f"\n✅ 已安全寫入 latest_briefs.json（共 {len(saved_briefs)} 份主題）")

    # 印出本次執行總結
    print("=" * 45)
    print(f"📊 執行總結（{tw_time}）")
    print(f"  成功：{len(success_topics)} 個主題")
    print(f"  失敗：{len(failed_topics)} 個主題")
    if failed_topics:
        print(f"  失敗清單：{', '.join(failed_topics)}")
    print("=" * 45)

    if failed_topics:
        send_failure_alert(failed_topics, tw_time)

    # 若全部主題皆失敗，回傳非零狀態碼讓 GitHub Actions 標紅並自動寄信通知
    if topics and len(success_topics) == 0:
        print("❌ 本次全部主題皆更新失敗，觸發排程錯誤警報。")
        sys.exit(1)


if __name__ == "__main__":
    main()