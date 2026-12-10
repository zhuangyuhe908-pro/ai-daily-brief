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

# 指向專案根目錄的 latest_briefs.json
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIEFS_PATH = os.path.join(BASE_DIR, "latest_briefs.json")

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

            # 支援同一格用逗號或斜線填寫多組同義關鍵字（例如：價目表,價格,費用）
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
                if event.get("type") != "message":
                    continue
                msg = event.get("message", {})
                if msg.get("type") != "text":
                    continue

                reply_token = event.get("replyToken")
                text = msg.get("text", "").strip()
                quick_reply = build_quick_reply(briefs)

                if text == "使用說明":
                    help_text = (
                        "📌 AI 晨報助手使用說明\n\n"
                        "1️⃣ 點擊選單或快捷按鈕查看主題：\n"
                        "• 今日總覽（左右滑動一次看五大主題）\n"
                        "• 台股焦點 / 美股動向 / 股市趨勢\n"
                        "• AI 趨勢 / 科技巨頭\n\n"
                        "2️⃣ 輸入任意個股或關鍵字即時搜尋：\n"
                        "例如輸入「仁寶」、「鴻海」、「2330」、「輝達」，會優先比對今日晨報，找不到則自動抓取 Google News 最新報導！"
                    )
                    reply_msg = {"type": "text", "text": help_text}
                    if quick_reply:
                        reply_msg["quickReply"] = quick_reply
                    reply_line(reply_token, [reply_msg])

                elif text in OVERVIEW_KEYWORDS:
                    qr = build_quick_reply(briefs, current_key="OVERVIEW")
                    carousel_msg = build_overview_carousel(briefs, quick_reply=qr)
                    reply_line(reply_token, [carousel_msg])

                else:
                    matched_key = resolve_topic_key(text, briefs)
                    if matched_key:
                        qr = build_quick_reply(briefs, current_key=matched_key)
                        flex_msg = build_flex_message(briefs[matched_key], quick_reply=qr)
                        reply_line(reply_token, [flex_msg])
                    else:
                        # 優先比對 Google 試算表後台，再比對今日晨報，最後抓 Google News RSS
                        reply_card = search_google_sheet(text, quick_reply=quick_reply)
                        if not reply_card:
                            reply_card = search_news_in_briefs(text, briefs, quick_reply=quick_reply)
                        if not reply_card:
                            reply_card = search_google_news_rss(text, quick_reply=quick_reply)

                        if reply_card:
                            reply_line(reply_token, [reply_card])
                        else:
                            fallback_msg = {
                                "type": "text",
                                "text": f"目前查無「{text}」的相關資訊，請換個關鍵字試試，或點擊下方主題按鈕 👇",
                            }
                            if quick_reply:
                                fallback_msg["quickReply"] = quick_reply
                            reply_line(reply_token, [fallback_msg])

        except Exception as e:
            print(f"Webhook Error: {e}")

        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")