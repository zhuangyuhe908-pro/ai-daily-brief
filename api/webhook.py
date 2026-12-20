from api.sheet_flex import build_flex_carousel_by_category
import os
import csv
import io
import json
import hmac
import hashlib
import base64
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import timezone, timedelta
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler

CHANNEL_ACCESS_TOKEN = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
CHANNEL_SECRET = os.environ.get("LINE_CHANNEL_SECRET", "").strip()
GOOGLE_SHEET_CSV_URL = os.environ.get("GOOGLE_SHEET_CSV_URL", "").strip()
CONTACT_URL = os.environ.get("CONTACT_URL", "https://line.me/ti/p/6-Gf9TN8pz").strip()

# 指向專案根目錄的 latest_briefs.json
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIEFS_PATH = os.path.join(BASE_DIR, "latest_briefs.json")

# 試算表分類別名對照（左邊：按鈕或客人輸入；右邊：對應 Google 試算表 A 欄「分類」）
SHEET_KEYWORD_MAP = {
    "店家價目表": "價目表",
    "價目表": "價目表",
    "價目表Demo": "價目表",
    "預約須知": "預約須知",
}

# 關鍵字別名對照（直接打簡稱也能觸發對應主題）
KEYWORD_ALIASES = {
    "台股": "台股焦點",
    "大盤": "台股焦點",
    "美股": "美股動向",
    "趨勢": "股市趨勢",
    "股市": "股市趨勢",
    "ai": "AI 趨勢",
    "AI": "AI 趨勢",
    "科技": "科技巨頭",
    "巨頭": "科技巨頭",
}

# 總覽觸發詞（含同音錯字容錯）
OVERVIEW_KEYWORDS = {"今日總覽", "總覽", "全部", "懶人包", "晨報總覽", "今日縱覽", "縱覽"}


def load_briefs():
    if os.path.exists(BRIEFS_PATH):
        with open(BRIEFS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def normalize_color(raw_color, default="#1A233A"):
    color = (raw_color or "").strip()
    if not color:
        return default
    if not color.startswith("#"):
        color = f"#{color}"
    if len(color) == 7 and all(c in "0123456789abcdefABCDEF" for c in color[1:]):
        return color
    return default


def build_quick_reply(briefs, current_key=None, include_overview=True):
    """建立底部快捷切換按鈕（LINE 限制單顆 label 最多 20 字、最多 13 顆）"""
    items = []
    if include_overview and current_key != "OVERVIEW":
        items.append({
            "type": "action",
            "action": {
                "type": "message",
                "label": "📊 今日總覽",
                "text": "今日總覽",
            },
        })

    for key in briefs.keys():
        if key == current_key:
            continue
        items.append({
            "type": "action",
            "action": {
                "type": "message",
                "label": key[:20],
                "text": key,
            },
        })
    if not items:
        return None
    return {"items": items[:13]}


def reply_line(reply_token, messages):
    url = "https://api.line.me/v2/bot/message/reply"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {CHANNEL_ACCESS_TOKEN}",
    }
    payload = json.dumps({"replyToken": reply_token, "messages": messages}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as res:
        return res.read()


def extract_items(brief):
    return (
        brief.get("items")
        or brief.get("news")
        or brief.get("articles")
        or brief.get("highlights")
        or []
    )


def build_flex_message(topic_data, quick_reply=None):
    """建立單一主題完整晨報卡片"""
    name = topic_data.get("name", "AI 晨報")
    updated_at = topic_data.get("updated_at", "")
    theme_color = normalize_color(topic_data.get("color"))
    brief = topic_data.get("brief", {})
    items = extract_items(brief)

    body_contents = []
    headline = brief.get("headline") or brief.get("overview") or brief.get("summary")
    if headline:
        body_contents.append({
            "type": "text",
            "text": f"📣 {headline}",
            "wrap": True,
            "size": "sm",
            "weight": "bold",
            "color": "#1E293B",
            "margin": "sm",
        })

    for idx, item in enumerate(items[:5], start=1):
        if not isinstance(item, dict):
            continue
        title = item.get("title") or item.get("headline") or f"重點 {idx}"
        summary = item.get("summary") or item.get("content") or ""
        focus = (
            item.get("takeaway")
            or item.get("focus")
            or item.get("impact")
            or item.get("insight")
            or ""
        )
        url = item.get("url") or item.get("link") or ""

        if body_contents:
            body_contents.append({"type": "separator", "margin": "md"})

        body_contents.append({
            "type": "text",
            "text": f"{idx}. {title}",
            "weight": "bold",
            "size": "sm",
            "wrap": True,
            "margin": "md",
            "color": "#111111",
        })
        if summary:
            body_contents.append({
                "type": "text",
                "text": str(summary),
                "size": "xs",
                "wrap": True,
                "margin": "xs",
                "color": "#555555",
            })
        if focus:
            body_contents.append({
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#F1F5F9",
                "cornerRadius": "md",
                "paddingAll": "sm",
                "margin": "xs",
                "contents": [
                    {
                        "type": "text",
                        "text": f"💡 關注焦點：{focus}",
                        "size": "xs",
                        "wrap": True,
                        "weight": "bold",
                        "color": "#1E56A0",
                    }
                ],
            })
        if url and str(url).startswith("http"):
            body_contents.append({
                "type": "text",
                "text": "🔗 閱讀原文",
                "size": "xs",
                "color": "#0066CC",
                "margin": "xs",
                "action": {"type": "uri", "label": "閱讀原文", "uri": str(url)},
            })

    if not body_contents:
        body_contents.append({
            "type": "text",
            "text": "目前尚無此主題的最新資料，請稍後再試。",
            "wrap": True,
            "size": "sm",
        })

    bubble = {
        "type": "bubble",
        "size": "mega",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": theme_color,
            "contents": [
                {"type": "text", "text": name, "weight": "bold", "size": "lg", "color": "#FFFFFF"},
                {"type": "text", "text": f"更新時間：{updated_at}", "size": "xxs", "color": "#E2E8F0", "margin": "xs"},
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "contents": body_contents,
        },
    }

    msg = {
        "type": "flex",
        "altText": f"{name}（{updated_at}）",
        "contents": bubble,
    }
    if quick_reply:
        msg["quickReply"] = quick_reply
    return msg


def build_overview_carousel(briefs, quick_reply=None):
    """建立五大主題左右滑動總覽輪播卡片"""
    bubbles = []
    for key, topic_data in list(briefs.items())[:10]:
        name = topic_data.get("name", key)
        updated_at = topic_data.get("updated_at", "")
        theme_color = normalize_color(topic_data.get("color"))
        brief = topic_data.get("brief", {})
        headline = brief.get("headline") or brief.get("overview") or "今日重點整理"
        items = extract_items(brief)

        body_contents = [
            {
                "type": "text",
                "text": f"📣 {headline}",
                "weight": "bold",
                "size": "sm",
                "wrap": True,
                "color": "#1E293B",
            },
            {"type": "separator", "margin": "md"},
        ]

        for idx, item in enumerate(items[:3], start=1):
            if not isinstance(item, dict):
                continue
            title = item.get("title") or item.get("headline") or ""
            if title:
                body_contents.append({
                    "type": "text",
                    "text": f"{idx}. {title}",
                    "size": "xs",
                    "wrap": True,
                    "margin": "sm",
                    "color": "#334155",
                })

        bubbles.append({
            "type": "bubble",
            "size": "kilo",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": theme_color,
                "contents": [
                    {"type": "text", "text": name, "weight": "bold", "size": "md", "color": "#FFFFFF"},
                    {"type": "text", "text": updated_at, "size": "xxs", "color": "#E2E8F0", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "contents": body_contents,
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "secondary",
                        "height": "sm",
                        "action": {
                            "type": "message",
                            "label": "查看完整解析 👉",
                            "text": key,
                        },
                    }
                ],
            },
        })

    msg = {
        "type": "flex",
        "altText": "📊 今日 AI 與股市晨報總覽",
        "contents": {
            "type": "carousel",
            "contents": bubbles,
        },
    }
    if quick_reply:
        msg["quickReply"] = quick_reply
    return msg


def _build_sheet_bubble(row_data, bubble_size="mega"):
    """將單列 Google 試算表資料組裝成商務 Flex 卡片"""
    keyword = row_data["keyword"]
    title = row_data["title"] or keyword
    subtitle = row_data["subtitle"]
    desc = row_data["desc"]
    btn_text = row_data["btn_text"] or "查看詳情"
    btn_url = row_data["btn_url"]
    theme_color = normalize_color(row_data["color"], default="#0F766E")

    body_contents = []
    if subtitle:
        body_contents.append({
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#F1F5F9",
            "cornerRadius": "md",
            "paddingAll": "sm",
            "contents": [
                {
                    "type": "text",
                    "text": subtitle,
                    "weight": "bold",
                    "size": "sm",
                    "color": theme_color,
                    "wrap": True,
                }
            ],
        })

    if desc:
        body_contents.append({
            "type": "text",
            "text": desc,
            "size": "sm",
            "color": "#334155",
            "wrap": True,
            "margin": "md" if subtitle else "none",
        })

    if not body_contents:
        body_contents.append({
            "type": "text",
            "text": title,
            "size": "sm",
            "color": "#334155",
            "wrap": True,
        })

    bubble = {
        "type": "bubble",
        "size": bubble_size,
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": theme_color,
            "contents": [
                {
                    "type": "text",
                    "text": f"📌 {keyword}",
                    "size": "xxs",
                    "color": "#E2E8F0",
                },
                {
                    "type": "text",
                    "text": title,
                    "weight": "bold",
                    "size": "lg" if bubble_size == "mega" else "md",
                    "color": "#FFFFFF",
                    "wrap": True,
                    "margin": "xs",
                },
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "contents": body_contents,
        },
    }

    if btn_url.startswith(("http://", "https://")) and len(btn_url) <= 1000:
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": theme_color,
                    "height": "sm",
                    "action": {
                        "type": "uri",
                        "label": btn_text[:20],
                        "uri": btn_url,
                    },
                }
            ],
        }

    return bubble


def search_google_sheet(query, quick_reply=None):
    """即時讀取客戶 Google 試算表 CSV，命中關鍵字即組裝商務 Flex 卡片"""
    if not GOOGLE_SHEET_CSV_URL:
        return None

    try:
        req = urllib.request.Request(
            GOOGLE_SHEET_CSV_URL,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=4) as res:
            csv_text = res.read().decode("utf-8-sig", errors="replace")

        reader = csv.DictReader(io.StringIO(csv_text))
        q_clean = query.strip().lower()
        matched_rows = []

        for raw_row in reader:
            row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items()}
            kw_field = row.get("關鍵字", "")
            if not kw_field:
                continue

            aliases = [
                k.strip().lower()
                for k in kw_field.replace("，", ",").replace("/", ",").split(",")
                if k.strip()
            ]
            if q_clean in aliases:
                matched_rows.append({
                    "keyword": kw_field.replace("，", ",").replace("/", ",").split(",")[0].strip(),
                    "title": row.get("標題", ""),
                    "subtitle": row.get("副標題", ""),
                    "desc": row.get("內容說明", ""),
                    "btn_text": row.get("按鈕文字", ""),
                    "btn_url": row.get("連結網址", ""),
                    "color": row.get("卡片色碼", ""),
                })

        if not matched_rows:
            return None

        if len(matched_rows) == 1:
            contents = _build_sheet_bubble(matched_rows[0], bubble_size="mega")
            alt_text = f"{matched_rows[0]['keyword']}：{matched_rows[0]['title']}"
        else:
            bubbles = [_build_sheet_bubble(r, bubble_size="kilo") for r in matched_rows[:10]]
            contents = {"type": "carousel", "contents": bubbles}
            alt_text = f"{matched_rows[0]['keyword']}（共 {len(bubbles)} 項方案）"

        msg = {
            "type": "flex",
            "altText": alt_text[:400],
            "contents": contents,
        }
        if quick_reply:
            msg["quickReply"] = quick_reply
        return msg

    except Exception as e:
        print(f"Google Sheet CSV Error: {e}")
        return None


def search_news_in_briefs(query, briefs, quick_reply=None):
    """優先從今日晨報 JSON 搜尋相關新聞（附 AI 關注焦點）"""
    q_lower = query.lower()
    matched_items = []

    for key, topic_data in briefs.items():
        topic_name = topic_data.get("name", key)
        brief = topic_data.get("brief", {})
        for item in extract_items(brief):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or item.get("headline") or "")
            summary = str(item.get("summary") or item.get("content") or "")
            focus = str(item.get("takeaway") or item.get("focus") or item.get("insight") or "")
            haystack = f"{title} {summary} {focus}".lower()
            if q_lower in haystack:
                matched_items.append({
                    "topic_name": topic_name,
                    "title": title,
                    "summary": summary,
                    "focus": focus,
                    "url": item.get("url") or item.get("link") or "",
                })

    if not matched_items:
        return None

    body_contents = []
    for idx, item in enumerate(matched_items[:5], start=1):
        if body_contents:
            body_contents.append({"type": "separator", "margin": "md"})

        body_contents.append({
            "type": "text",
            "text": f"【{item['topic_name']}】",
            "size": "xxs",
            "weight": "bold",
            "color": "#0284C7",
            "margin": "md" if idx > 1 else "none",
        })
        body_contents.append({
            "type": "text",
            "text": f"{idx}. {item['title']}",
            "weight": "bold",
            "size": "sm",
            "wrap": True,
            "margin": "xs",
            "color": "#111111",
        })
        if item["summary"]:
            body_contents.append({
                "type": "text",
                "text": item["summary"],
                "size": "xs",
                "wrap": True,
                "margin": "xs",
                "color": "#555555",
            })
        if item["focus"]:
            body_contents.append({
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#F1F5F9",
                "cornerRadius": "md",
                "paddingAll": "sm",
                "margin": "xs",
                "contents": [
                    {
                        "type": "text",
                        "text": f"💡 關注焦點：{item['focus']}",
                        "size": "xs",
                        "wrap": True,
                        "weight": "bold",
                        "color": "#1E56A0",
                    }
                ],
            })
        if item["url"] and str(item["url"]).startswith("http"):
            body_contents.append({
                "type": "text",
                "text": "🔗 閱讀原文",
                "size": "xs",
                "color": "#0066CC",
                "margin": "xs",
                "action": {"type": "uri", "label": "閱讀原文", "uri": str(item["url"])},
            })

    msg = {
        "type": "flex",
        "altText": f"🔍 晨報精選搜尋：{query}（共 {len(matched_items)} 則）",
        "contents": {
            "type": "bubble",
            "size": "mega",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#0F172A",
                "contents": [
                    {"type": "text", "text": f"🔍 晨報搜尋：{query}", "weight": "bold", "size": "lg", "color": "#FFFFFF"},
                    {"type": "text", "text": f"今日精選晨報共收錄 {len(matched_items)} 則相關報導", "size": "xxs", "color": "#CBD5E1", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "contents": body_contents,
            },
        },
    }
    if quick_reply:
        msg["quickReply"] = quick_reply
    return msg


def search_google_news_rss(query, quick_reply=None):
    """即時向 Google News RSS 搜尋全市場個股與關鍵字新聞（限時 5 秒確保穩定）"""
    search_term = f"{query} 股票" if query.isdigit() else query
    encoded = urllib.parse.quote(search_term)
    rss_url = f"https://news.google.com/rss/search?q={encoded}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"

    try:
        req = urllib.request.Request(
            rss_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=5) as res:
            xml_data = res.read()

        root = ET.fromstring(xml_data)
        rss_items = root.findall(".//item")[:5]
        if not rss_items:
            return None

        tw_tz = timezone(timedelta(hours=8))
        body_contents = []

        for idx, item_el in enumerate(rss_items, start=1):
            title_raw = (item_el.findtext("title") or "").strip()
            link = (item_el.findtext("link") or "").strip()
            pub_raw = (item_el.findtext("pubDate") or "").strip()
            source_el = item_el.find("source")
            source_name = (source_el.text or "").strip() if source_el is not None else ""

            if not title_raw:
                continue

            if source_name and title_raw.endswith(f" - {source_name}"):
                title = title_raw[: -(len(source_name) + 3)].strip()
            elif not source_name and " - " in title_raw:
                title, source_name = title_raw.rsplit(" - ", 1)
            else:
                title = title_raw

            pub_str = ""
            if pub_raw:
                try:
                    dt = parsedate_to_datetime(pub_raw).astimezone(tw_tz)
                    pub_str = dt.strftime("%m/%d %H:%M")
                except Exception:
                    pub_str = ""

            meta_parts = [p for p in (source_name, pub_str) if p]
            meta_text = " · ".join(meta_parts) if meta_parts else "Google News 即時"

            if body_contents:
                body_contents.append({"type": "separator", "margin": "md"})

            body_contents.append({
                "type": "text",
                "text": meta_text,
                "size": "xxs",
                "weight": "bold",
                "color": "#0F766E",
                "margin": "md" if idx > 1 else "none",
            })
            body_contents.append({
                "type": "text",
                "text": f"{idx}. {title}",
                "weight": "bold",
                "size": "sm",
                "wrap": True,
                "margin": "xs",
                "color": "#111111",
            })
            if link.startswith("http"):
                body_contents.append({
                    "type": "text",
                    "text": "🔗 閱讀原文",
                    "size": "xs",
                    "color": "#0066CC",
                    "margin": "xs",
                    "action": {"type": "uri", "label": "閱讀原文", "uri": link},
                })

        if not body_contents:
            return None

        msg = {
            "type": "flex",
            "altText": f"🌐 即時新聞搜尋：{query}",
            "contents": {
                "type": "bubble",
                "size": "mega",
                "header": {
                    "type": "box",
                    "layout": "vertical",
                    "backgroundColor": "#0F766E",
                    "contents": [
                        {"type": "text", "text": f"🌐 即時新聞：{query}", "weight": "bold", "size": "lg", "color": "#FFFFFF"},
                        {"type": "text", "text": "來源：Google News 最新報導（前 5 則）", "size": "xxs", "color": "#CCFBF1", "margin": "xs"},
                    ],
                },
                "body": {
                    "type": "box",
                    "layout": "vertical",
                    "contents": body_contents,
                },
            },
        }
        if quick_reply:
            msg["quickReply"] = quick_reply
        return msg

    except Exception as e:
        print(f"Google News RSS Error: {e}")
        return None


def resolve_topic_key(text, briefs):
    """精準比對 + 別名對應 + 模糊包含"""
    if text in briefs:
        return text
    mapped = KEYWORD_ALIASES.get(text) or KEYWORD_ALIASES.get(text.lower())
    if mapped and mapped in briefs:
        return mapped
    for key in briefs.keys():
        if text in key or key in text:
            return key
    return None


# ==========================================
# 商業接案展示專用 Flex 卡片模組
# ==========================================
def build_business_quick_reply():
    """商業展示專用的底部快捷切換按鈕（避免出現股市主題）"""
    return {
        "items": [
            {
                "type": "action",
                "action": {"type": "message", "label": "📋 店家價目表", "text": "店家價目表"},
            },
            {
                "type": "action",
                "action": {"type": "message", "label": "💼 建置方案與報價", "text": "建置方案與報價"},
            },
            {
                "type": "action",
                "action": {"type": "message", "label": "📊 試算表後台實測", "text": "試算表後台實測"},
            },
            {
                "type": "action",
                "action": {"type": "message", "label": "💰 省錢效益對比", "text": "省錢效益對比"},
            },
            {
                "type": "action",
                "action": {"type": "message", "label": "📩 免費架構諮詢", "text": "免費架構諮詢"},
            },
            {
                "type": "action",
                "action": {"type": "message", "label": "📰 AI 晨報範例", "text": "今日總覽"},
            },
        ]
    }


def build_demo_pricelist_carousel(quick_reply=None):
    bubbles = [
        {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#1E293B",
                "paddingAll": "16px",
                "contents": [
                    {"type": "text", "text": "DEMO 示範工作室", "color": "#F59E0B", "size": "xs", "weight": "bold"},
                    {"type": "text", "text": "✨ 2026 熱門服務價目表", "color": "#FFFFFF", "size": "lg", "weight": "bold", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "md",
                "contents": [
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "contents": [
                            {"type": "text", "text": "基礎深層護理", "size": "sm", "color": "#334155", "flex": 3},
                            {"type": "text", "text": "NT$ 1,200", "size": "sm", "weight": "bold", "color": "#0F172A", "align": "end", "flex": 2},
                        ],
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "contents": [
                            {"type": "text", "text": "客製化造型設計", "size": "sm", "color": "#334155", "flex": 3},
                            {"type": "text", "text": "NT$ 1,680", "size": "sm", "weight": "bold", "color": "#0F172A", "align": "end", "flex": 2},
                        ],
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "contents": [
                            {"type": "text", "text": "全方位頂級保養", "size": "sm", "color": "#334155", "flex": 3},
                            {"type": "text", "text": "NT$ 2,400", "size": "sm", "weight": "bold", "color": "#0F172A", "align": "end", "flex": 2},
                        ],
                    },
                    {"type": "separator", "margin": "md"},
                    {
                        "type": "text",
                        "text": "💡 開發者提示：以上項目與價格皆串接 Google 試算表，老闆改表格即同步更新！",
                        "size": "xs",
                        "color": "#64748B",
                        "wrap": True,
                        "margin": "md",
                    },
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": "#0F172A",
                        "action": {"type": "message", "label": "👉 體驗建置報價方案", "text": "建置方案與報價"},
                    }
                ],
            },
        },
        {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#7C2D12",
                "paddingAll": "16px",
                "contents": [
                    {"type": "text", "text": "LIMITED OFFER", "color": "#FDBA74", "size": "xs", "weight": "bold"},
                    {"type": "text", "text": "🔥 新客首次體驗 85 折", "color": "#FFFFFF", "size": "lg", "weight": "bold", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "md",
                "contents": [
                    {"type": "text", "text": "【雙效經典體驗套組】", "weight": "bold", "size": "md", "color": "#0F172A"},
                    {"type": "text", "text": "包含完整諮詢評估＋深層基礎護理＋居家保養建議，原價 NT$ 2,000，新客限定優惠價 NT$ 1,700。", "size": "sm", "color": "#475569", "wrap": True},
                    {"type": "separator", "margin": "md"},
                    {"type": "text", "text": "📌 檔期活動可隨時在試算表切換上下架，不用重寫程式。", "size": "xs", "color": "#64748B", "wrap": True, "margin": "md"},
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": "#B45309",
                        "action": {"type": "message", "label": "📊 看試算表後台原理", "text": "試算表後台實測"},
                    }
                ],
            },
        },
        {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#0F172A",
                "paddingAll": "16px",
                "contents": [
                    {"type": "text", "text": "STORE INFO", "color": "#F59E0B", "size": "xs", "weight": "bold"},
                    {"type": "text", "text": "📍 門市營業與預約資訊", "color": "#FFFFFF", "size": "lg", "weight": "bold", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {"type": "text", "text": "營業時間：週二至週日 11:00 - 20:30", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "公休日：每週一固定公休", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "預約方式：採全預約制（支援一鍵自動登記）", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "separator", "margin": "md"},
                    {"type": "text", "text": "✨ 客戶點擊查詢全程走 Reply API，完全不扣每月 200 則免費群發額度。", "size": "xs", "color": "#64748B", "wrap": True, "margin": "md"},
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": "#15803D",
                        "action": {"type": "message", "label": "📩 我也想做一套", "text": "免費架構諮詢"},
                    }
                ],
            },
        },
    ]
    msg = {
        "type": "flex",
        "altText": "📋 示範店家價目表（可左右滑動查看 3 張互動卡片）",
        "contents": {"type": "carousel", "contents": bubbles},
    }
    if quick_reply:
        msg["quickReply"] = quick_reply
    return msg


def build_pricing_carousel(quick_reply=None):
    bubbles = [
        {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#1E293B",
                "paddingAll": "16px",
                "contents": [
                    {"type": "text", "text": "方案一｜基礎版（入門引流）", "color": "#94A3B8", "size": "xs", "weight": "bold"},
                    {"type": "text", "text": "試營運 NT$ 2,500", "color": "#FFFFFF", "size": "xl", "weight": "bold", "margin": "xs"},
                    {"type": "text", "text": "正式定價 NT$ 3,500～4,500｜約 2～3 工作天", "color": "#F59E0B", "size": "xs", "margin": "xs", "wrap": True},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {"type": "text", "text": "適合：個人美甲／美睫師、小型工作室", "size": "xs", "weight": "bold", "color": "#0F172A", "wrap": True},
                    {"type": "separator", "margin": "sm"},
                    {"type": "text", "text": "✓ 套用現有 8 欄 Google 試算表母版", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "✓ 最多 2 個分類（合計 12 筆內）", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "✓ 品牌配色微調與圖文改表教學", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "✓ 上線後 7 天內免費排除串接異常", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "※ 不含六宮格圖文選單設計", "size": "xs", "color": "#64748B", "wrap": True, "margin": "xs"},
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": "#0F172A",
                        "action": {"type": "message", "label": "諮詢基礎版方案", "text": "諮詢基礎版方案"},
                    }
                ],
            },
        },
        {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#0F172A",
                "paddingAll": "16px",
                "contents": [
                    {"type": "text", "text": "⭐ 最多店選｜標準版", "color": "#F59E0B", "size": "xs", "weight": "bold"},
                    {"type": "text", "text": "試營運 NT$ 5,200", "color": "#FFFFFF", "size": "xl", "weight": "bold", "margin": "xs"},
                    {"type": "text", "text": "正式定價 NT$ 6,800～8,800｜約 4～7 工作天", "color": "#38BDF8", "size": "xs", "margin": "xs", "wrap": True},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {"type": "text", "text": "適合：想一次做齊官方帳號門面的店家", "size": "xs", "weight": "bold", "color": "#0F172A", "wrap": True},
                    {"type": "separator", "margin": "sm"},
                    {"type": "text", "text": "✓ 最多 5 個分類（合計約 30 筆）", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "✓ 含 1 組六宮格選單並連動試算表", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "✓ 加入好友歡迎詞與 Webhook 上線", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "✓ 圖文教學＋14 天內免費小修正", "size": "sm", "color": "#334155", "wrap": True},
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": "#D97706",
                        "action": {"type": "message", "label": "諮詢標準版方案", "text": "諮詢標準版方案"},
                    }
                ],
            },
        },
        {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#334155",
                "paddingAll": "16px",
                "contents": [
                    {"type": "text", "text": "方案三｜進階客製版", "color": "#E2E8F0", "size": "xs", "weight": "bold"},
                    {"type": "text", "text": "試營運 NT$ 9,800 起", "color": "#FFFFFF", "size": "xl", "weight": "bold", "margin": "xs"},
                    {"type": "text", "text": "正式定價 NT$ 12,800 起｜約 10～14 工作天起", "color": "#F59E0B", "size": "xs", "margin": "xs", "wrap": True},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {"type": "text", "text": "適合：多分店、需串接外部預約表單", "size": "xs", "weight": "bold", "color": "#0F172A", "wrap": True},
                    {"type": "separator", "margin": "sm"},
                    {"type": "text", "text": "✓ 6 個分類以上或跨分類導流規劃", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "✓ 客製選單視覺（可視需求分頁切換）", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "✓ 串接表單／地圖／預約連結導流", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "✓ 約 30 分鐘線上說明＋30 天異常排除", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": "※ 不含自動排班、金流與 AI 自由對話", "size": "xs", "color": "#64748B", "wrap": True, "margin": "xs"},
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": "#0F172A",
                        "action": {"type": "message", "label": "預約免費需求評估", "text": "預約免費需求評估"},
                    }
                ],
            },
        },
    ]
    msg = {
        "type": "flex",
        "altText": "💼 建置方案與報價（試營運 NT$ 2,500 起・一次買斷免平台月費）",
        "contents": {"type": "carousel", "contents": bubbles},
    }
    if quick_reply:
        msg["quickReply"] = quick_reply
    return msg


def build_cost_comparison_flex(quick_reply=None):
    bubble = {
        "type": "bubble",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#0F172A",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "3 年長期營運成本試算", "color": "#F59E0B", "size": "xs", "weight": "bold"},
                {"type": "text", "text": "💰 套裝月租 vs. 買斷建置", "color": "#FFFFFF", "size": "lg", "weight": "bold", "margin": "xs"},
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "md",
            "contents": [
                {
                    "type": "box",
                    "layout": "vertical",
                    "backgroundColor": "#FEF2F2",
                    "cornerRadius": "8px",
                    "paddingAll": "12px",
                    "contents": [
                        {"type": "text", "text": "❌ 市面套裝行銷系統（月租制）", "weight": "bold", "size": "sm", "color": "#991B1B"},
                        {"type": "text", "text": "常見每月 NT$ 1,500 ～ 3,000 元\n3 年累計支出：NT$ 54,000 ～ 108,000 元\n（停繳月租系統通常即停用）", "size": "xs", "color": "#7F1D1D", "wrap": True, "margin": "xs"},
                    ],
                },
                {
                    "type": "box",
                    "layout": "vertical",
                    "backgroundColor": "#F0FDF4",
                    "cornerRadius": "8px",
                    "paddingAll": "12px",
                    "contents": [
                        {"type": "text", "text": "✅ 試算表連動系統（一次買斷建置）", "weight": "bold", "size": "sm", "color": "#166534"},
                        {"type": "text", "text": "試營運 NT$ 2,500 起，免第三方平台月費\n3 年可省下數萬元軟體訂閱支出\n（不含 LINE 超額群發費；高流量主機費另計）", "size": "xs", "color": "#14532D", "wrap": True, "margin": "xs"},
                    ],
                },
            ],
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#0F172A",
                    "action": {"type": "message", "label": "查看完整建置方案", "text": "建置方案與報價"},
                }
            ],
        },
    }
    msg = {
        "type": "flex",
        "altText": "💰 省錢效益對比：套裝月租 vs. 一次買斷建置",
        "contents": bubble,
    }
    if quick_reply:
        msg["quickReply"] = quick_reply
    return msg


def build_sheets_demo_flex(quick_reply=None):
    bubble = {
        "type": "bubble",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#1E293B",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "NO-CODE CMS BACKEND", "color": "#F59E0B", "size": "xs", "weight": "bold"},
                {"type": "text", "text": "📊 像改 Excel 一樣管理價目表", "color": "#FFFFFF", "size": "lg", "weight": "bold", "margin": "xs"},
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "contents": [
                {"type": "text", "text": "交付後您完全不需要懂任何程式碼：", "weight": "bold", "size": "sm", "color": "#0F172A", "wrap": True},
                {"type": "text", "text": "1️⃣ 打開專屬 Google 試算表修改價格、公休日或優惠文案。", "size": "sm", "color": "#334155", "wrap": True},
                {"type": "text", "text": "2️⃣ 存檔後約 1～2 分鐘自動同步，客人查詢即顯示新版卡片。", "size": "sm", "color": "#334155", "wrap": True},
                {"type": "text", "text": "3️⃣ 支援多人共同編輯權限，店內小編也能輕鬆維護。", "size": "sm", "color": "#334155", "wrap": True},
            ],
        },
        "footer": {
            "type": "box",
            "layout": "vertical",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#0F172A",
                    "action": {"type": "message", "label": "📋 立即看實際呈現卡片", "text": "店家價目表"},
                }
            ],
        },
    }
    msg = {
        "type": "flex",
        "altText": "📊 Google 試算表免寫程式後台說明",
        "contents": bubble,
    }
    if quick_reply:
        msg["quickReply"] = quick_reply
    return msg


def build_consult_flex(quick_reply=None, plan=None):
    plan_configs = {
        "basic": {
            "badge": "BASIC PLAN｜試營運 NT$ 2,500",
            "title": "📋 基礎版方案諮詢",
            "header_bg": "#1E293B",
            "summary": "正式定價 NT$ 3,500～4,500｜含最多 2 個分類（12 筆內）、套用母版＋品牌配色微調、圖文教學與 7 天異常排除（不含六宮格；約 2～3 工作天）。",
            "cta": "💬 點擊下方綠色按鈕私訊「想做基礎版」＋「店名／服務項目」，確認後為您排程！",
        },
        "standard": {
            "badge": "STANDARD PLAN｜試營運 NT$ 5,200",
            "title": "⭐ 標準版方案諮詢",
            "header_bg": "#7C2D12",
            "summary": "正式定價 NT$ 6,800～8,800｜含最多 5 個分類（約 30 筆）、1 組六宮格圖文選單連動試算表、歡迎詞、圖文教學與 14 天小修正（約 4～7 工作天）。",
            "cta": "💬 點擊下方綠色按鈕私訊「想做標準版」＋「店名／預計分類」，為您規劃專屬門面！",
        },
        "custom": {
            "badge": "CUSTOM PLAN｜試營運 NT$ 9,800 起",
            "title": "⚙️ 進階客製版評估",
            "header_bg": "#334155",
            "summary": "正式定價 NT$ 12,800 起｜適合多分店、6 個分類以上或需串接外部預約表單／地圖導流，含約 30 分鐘線上說明與 30 天異常排除。",
            "cta": "💬 點擊下方綠色按鈕私訊您的「產業類型」與「想串接的流程」，為您提供正式報價！",
        },
    }
    cfg = plan_configs.get(plan, {
        "badge": "PROJECT ONBOARDING",
        "title": "📩 免費架構評估與合作流程",
        "header_bg": "#0F172A",
        "summary": "試營運價 NT$ 2,500 起（一次買斷・免第三方平台月費）。註：不含自動排班、金流與 AI 自由對話；LINE 超額群發費由店家負擔。",
        "cta": "💬 點擊下方綠色按鈕私訊您的「店名／產業」與「最常被問的項目數」，為您建議最適方案！",
    })

    bubble = {
        "type": "bubble",
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": cfg["header_bg"],
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": cfg["badge"], "color": "#F59E0B", "size": "xs", "weight": "bold"},
                {"type": "text", "text": cfg["title"], "color": "#FFFFFF", "size": "lg", "weight": "bold", "margin": "xs", "wrap": True},
            ],
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "spacing": "sm",
            "contents": [
                {"type": "text", "text": cfg["summary"], "size": "xs", "color": "#1E293B", "weight": "bold", "wrap": True},
                {"type": "separator", "margin": "sm"},
                {"type": "text", "text": "Step 1｜免費需求溝通與報價確認", "weight": "bold", "size": "sm", "color": "#0F172A", "wrap": True},
                {"type": "text", "text": "Step 2｜確認報價、付訂金並收齊素材後開工", "size": "sm", "color": "#334155", "wrap": True},
                {"type": "text", "text": "Step 3｜串接 Google 試算表與測試驗收", "size": "sm", "color": "#334155", "wrap": True},
                {"type": "text", "text": "Step 4｜確認尾款並交付試算表與操作教學", "size": "sm", "color": "#334155", "wrap": True},
                {"type": "separator", "margin": "md"},
                {"type": "text", "text": cfg["cta"], "size": "xs", "color": "#B45309", "weight": "bold", "wrap": True, "margin": "md"},
            ],
        },
    }

    if CONTACT_URL.startswith(("http://", "https://")):
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#15803D",
                    "action": {
                        "type": "uri",
                        "label": "💬 一鍵私訊專人免費評估",
                        "uri": CONTACT_URL,
                    },
                }
            ],
        }

    msg = {
        "type": "flex",
        "altText": cfg["title"],
        "contents": bubble,
    }
    if quick_reply:
        msg["quickReply"] = quick_reply
    return msg


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write("AI Daily Brief Webhook is running!".encode("utf-8"))

    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length)

        # 驗證 LINE 簽章
        if CHANNEL_SECRET:
            signature = self.headers.get("X-Line-Signature", "")
            mac = hmac.new(CHANNEL_SECRET.encode("utf-8"), body, hashlib.sha256).digest()
            expected = base64.b64encode(mac).decode("utf-8")
            if not hmac.compare_digest(signature, expected):
                self.send_response(403)
                self.end_headers()
                self.wfile.write(b"Invalid signature")
                return

        try:
            payload = json.loads(body.decode("utf-8"))
            events = payload.get("events", [])
            briefs = load_briefs()

            for event in events:
                reply_token = event.get("replyToken")

                if event.get("type") == "follow":
                    welcome_msg = {
                        "type": "text",
                        "text": (
                            "歡迎體驗「免平台月費」LINE 官方帳號 Demo 系統！👋\n\n"
                            "您可以直接點擊下方六宮格選單或快捷按鈕實測：\n\n"
                            "📋 店家價目表：體驗 Google 試算表即時連動卡片\n"
                            "💼 建置方案與報價：查看試營運方案（NT$ 2,500 起）\n"
                            "💰 省錢效益對比：試算 3 年省下的套裝月租費\n"
                            "🤖 AI 關鍵字秒查：直接輸入任何詞彙（如「美業趨勢」或「台積電」），體驗即時檢索！"
                        ),
                        "quickReply": {
                            "items": [
                                {
                                    "type": "action",
                                    "action": {"type": "message", "label": "📋 店家價目表", "text": "店家價目表"},
                                },
                                {
                                    "type": "action",
                                    "action": {"type": "message", "label": "💼 建置方案與報價", "text": "建置方案與報價"},
                                },
                                {
                                    "type": "action",
                                    "action": {"type": "message", "label": "💰 省錢效益對比", "text": "省錢效益對比"},
                                },
                                {
                                    "type": "action",
                                    "action": {"type": "message", "label": "📰 AI 每日晨報", "text": "今日總覽"},
                                },
                            ]
                        },
                    }
                    reply_line(reply_token, [welcome_msg])
                    continue

                if event.get("type") != "message":
                    continue
                msg = event.get("message", {})
                if msg.get("type") != "text":
                    continue

                text = msg.get("text", "").strip()
                quick_reply = build_quick_reply(briefs)
                biz_quick_reply = build_business_quick_reply()

                # 1. 優先讀取 8 欄 Google 試算表後台（支援別名對應，如點「店家價目表」直讀試算表「價目表」分類）
                if GOOGLE_SHEET_CSV_URL:
                    try:
                        sheet_category = SHEET_KEYWORD_MAP.get(text, text)
                        sheet_flex_msg = build_flex_carousel_by_category(sheet_category)
                        if sheet_flex_msg:
                            sheet_flex_msg["quickReply"] = biz_quick_reply
                            reply_line(reply_token, [sheet_flex_msg])
                            continue
                    except Exception as e:
                        print(f"Sheet Flex Error: {e}")

                # 2. 商業接案 Demo 內建指令與方案卡片
                if text in ["價目表", "店家價目表", "價目表Demo", "營業時間"]:
                    reply_line(reply_token, [build_demo_pricelist_carousel(quick_reply=biz_quick_reply)])
                elif text in ["接案", "報價", "建置方案", "建置方案與報價", "方案與報價"]:
                    reply_line(reply_token, [build_pricing_carousel(quick_reply=biz_quick_reply)])
                elif text in ["省錢對比", "省錢效益對比", "費用對比", "月租對比"]:
                    reply_line(reply_token, [build_cost_comparison_flex(quick_reply=biz_quick_reply)])
                elif text in ["試算表後台", "試算表後台實測", "Google試算表", "試算表"]:
                    reply_line(reply_token, [build_sheets_demo_flex(quick_reply=biz_quick_reply)])
                elif text == "諮詢基礎版方案":
                    reply_line(reply_token, [build_consult_flex(quick_reply=biz_quick_reply, plan="basic")])
                elif text in ["諮詢標準版方案", "諮詢 AI 進階版"]:
                    reply_line(reply_token, [build_consult_flex(quick_reply=biz_quick_reply, plan="standard")])
                elif text == "預約免費需求評估":
                    reply_line(reply_token, [build_consult_flex(quick_reply=biz_quick_reply, plan="custom")])
                elif text in ["免費諮詢", "免費架構諮詢", "我要諮詢", "預約諮詢"]:
                    reply_line(reply_token, [build_consult_flex(quick_reply=biz_quick_reply)])
                elif text == "AI 關鍵字秒查":
                    guide_msg = {
                        "type": "text",
                        "text": (
                            "🤖 全網關鍵字 0.5 秒即時檢索已啟動！\n\n"
                            "請直接在下方輸入框輸入「任意關鍵字」，系統會自動比對資料庫與全網最新新聞並回傳摘要卡片：\n"
                            "• 產業詞彙範例：美業趨勢、餐飲開店、AI 工具\n"
                            "• 企業動態範例：台積電、鴻海、輝達\n\n"
                            "（或點選下方快捷按鈕查看今日 AI 晨報總覽）"
                        ),
                        "quickReply": biz_quick_reply,
                    }
                    reply_line(reply_token, [guide_msg])
                elif text == "使用說明":
                    help_text = (
                        "📖 Demo 系統功能導覽\n\n"
                        "1️⃣ 點擊下方六宮格選單，可直接查看「店家價目表」、「建置方案與報價」與「省錢效益對比」。\n"
                        "2️⃣ 輸入「今日總覽」可查看每日 AI 自動彙整的 5 大焦點輪播。\n"
                        "3️⃣ 輸入任意關鍵字（如「美業趨勢」、「鴻海」），系統將在 0.5 秒內即時搜尋並生成摘要卡片。"
                    )
                    reply_msg = {
                        "type": "text",
                        "text": help_text,
                        "quickReply": biz_quick_reply,
                    }
                    reply_line(reply_token, [reply_msg])
                elif text in OVERVIEW_KEYWORDS:
                    carousel_msg = build_overview_carousel(briefs, quick_reply=biz_quick_reply)
                    reply_line(reply_token, [carousel_msg])
                else:
                    matched_key = resolve_topic_key(text, briefs)
                    if matched_key:
                        flex_msg = build_flex_message(briefs[matched_key], quick_reply=biz_quick_reply)
                        reply_line(reply_token, [flex_msg])
                    else:
                        # 優先比對舊版 Google 試算表結構，再比對今日晨報，最後抓 Google News RSS
                        reply_card = search_google_sheet(text, quick_reply=biz_quick_reply)
                        if not reply_card:
                            reply_card = search_news_in_briefs(text, briefs, quick_reply=biz_quick_reply)
                        if not reply_card:
                            reply_card = search_google_news_rss(text, quick_reply=biz_quick_reply)

                        if reply_card:
                            reply_line(reply_token, [reply_card])
                        else:
                            fallback_msg = {
                                "type": "text",
                                "text": f"目前查無「{text}」的相關資訊，請換個關鍵字試試，或點擊下方六宮格選單查看價目表與報價方案 👇",
                                "quickReply": biz_quick_reply,
                            }
                            reply_line(reply_token, [fallback_msg])

        except Exception as e:
            print(f"Webhook Error: {e}")

        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")