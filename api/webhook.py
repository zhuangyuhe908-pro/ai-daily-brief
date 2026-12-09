import os
import json
import hmac
import hashlib
import base64
import urllib.request
from http.server import BaseHTTPRequestHandler

CHANNEL_ACCESS_TOKEN = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
CHANNEL_SECRET = os.environ.get("LINE_CHANNEL_SECRET", "").strip()

# 指向專案根目錄的 latest_briefs.json
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIEFS_PATH = os.path.join(BASE_DIR, "latest_briefs.json")

# 關鍵字別名對照（讓使用者直接打字也能觸發）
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


def load_briefs():
    if os.path.exists(BRIEFS_PATH):
        with open(BRIEFS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def build_quick_reply(briefs, current_key=None):
    """建立底部快捷切換按鈕"""
    items = []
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


def build_flex_message(topic_data, quick_reply=None):
    name = topic_data.get("name", "AI 晨報")
    updated_at = topic_data.get("updated_at", "")
    theme_color = (topic_data.get("color") or "#1A233A").strip()
    if not theme_color.startswith("#"):
        theme_color = f"#{theme_color}"

    brief = topic_data.get("brief", {})

    # 彈性讀取新聞清單
    items = (
        brief.get("items")
        or brief.get("news")
        or brief.get("articles")
        or brief.get("highlights")
        or []
    )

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
                        "點擊下方六格選單或快捷按鈕，即可即時查看最新晨報：\n"
                        "• 台股焦點 / 美股動向 / 股市趨勢\n"
                        "• AI 趨勢 / 科技巨頭\n\n"
                        "也可以直接輸入「台股」、「美股」、「AI」快速查詢！"
                    )
                    reply_msg = {"type": "text", "text": help_text}
                    if quick_reply:
                        reply_msg["quickReply"] = quick_reply
                    reply_line(reply_token, [reply_msg])
                else:
                    matched_key = resolve_topic_key(text, briefs)
                    if matched_key:
                        qr = build_quick_reply(briefs, current_key=matched_key)
                        flex_msg = build_flex_message(briefs[matched_key], quick_reply=qr)
                        reply_line(reply_token, [flex_msg])
                    else:
                        fallback_msg = {
                            "type": "text",
                            "text": "請點擊下方選單或快捷按鈕，選擇你想看的晨報主題 👇",
                        }
                        if quick_reply:
                            fallback_msg["quickReply"] = quick_reply
                        reply_line(reply_token, [fallback_msg])

        except Exception as e:
            print(f"Webhook Error: {e}")

        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")