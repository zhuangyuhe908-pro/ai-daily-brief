import csv
import io
import os
import time
import urllib.request
from typing import Dict, List, Optional

# ==========================================
# 品牌主題配色設定（預設：深藍金科技商務風，接案時可依客戶品牌微調）
# ==========================================
THEME = {
    "header_bg": "#0F172A",      # 深午夜藍（卡片頂部底色）
    "badge_bg": "#F59E0B",       # 金屬琥珀金（標籤徽章底色）
    "badge_text": "#0F172A",     # 深藍字（標籤徽章文字）
    "title_text": "#FFFFFF",     # 純白字（項目名稱）
    "price_text": "#FDE68A",     # 香檳金（價格顯示）
    "spec_text": "#B45309",      # 深琥珀棕（規格或時長）
    "body_text": "#334155",      # 深石板灰（詳細內容說明）
    "btn_bg": "#0F172A",         # 深午夜藍（底部按鈕底色）
}

# 記憶體快取（避免每次點擊都重新下載 CSV，同時確保修改後 60 秒內同步）
_CACHE: Dict[str, object] = {"timestamp": 0.0, "rows": []}
CACHE_TTL_SECONDS = 60


def fetch_sheet_rows(csv_url: Optional[str] = None) -> List[Dict[str, str]]:
    """讀取 Google 試算表發佈的 CSV，並轉為字典列表。"""
    url = (csv_url or os.environ.get("GOOGLE_SHEET_CSV_URL", "")).strip()
    if not url:
        raise ValueError("尚未設定環境變數 GOOGLE_SHEET_CSV_URL")

    now = time.time()
    if _CACHE["rows"] and (now - float(_CACHE["timestamp"])) < CACHE_TTL_SECONDS:
        return _CACHE["rows"]  # type: ignore

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        # 使用 utf-8-sig 自動去除 Google Sheets CSV 檔頭的 BOM 字元
        raw_text = resp.read().decode("utf-8-sig")

    reader = csv.DictReader(io.StringIO(raw_text))
    rows: List[Dict[str, str]] = []
    for row in reader:
        cleaned = {
            (k.strip() if k else ""): (v.strip() if v else "")
            for k, v in row.items()
        }
        # 至少要有「分類」與「項目名稱」才視為有效資料列
        if cleaned.get("分類") and cleaned.get("項目名稱"):
            rows.append(cleaned)

    _CACHE["timestamp"] = now
    _CACHE["rows"] = rows
    return rows


def get_available_categories(csv_url: Optional[str] = None) -> List[str]:
    """取得試算表內所有不重複的『分類』關鍵字列表。"""
    rows = fetch_sheet_rows(csv_url)
    seen = []
    for r in rows:
        cat = r.get("分類", "")
        if cat and cat not in seen:
            seen.append(cat)
    return seen


def _build_bubble(row: Dict[str, str]) -> Dict:
    """將單一資料列轉換為一張 LINE Flex Bubble 卡片。"""
    badge = row.get("標籤徽章", "")
    title = row.get("項目名稱", "")
    price = row.get("價格顯示", "")
    spec = row.get("規格或時長", "")
    desc = row.get("詳細內容說明", "")
    btn_label = row.get("按鈕文字", "")
    btn_action = row.get("按鈕動作", "")

    # 1. Header 區塊（標籤徽章 + 項目名稱 + 價格）
    header_contents: List[Dict] = []

    if badge:
        header_contents.append({
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {
                    "type": "box",
                    "layout": "vertical",
                    "flex": 0,
                    "backgroundColor": THEME["badge_bg"],
                    "cornerRadius": "sm",
                    "paddingAll": "2px",
                    "paddingStart": "8px",
                    "paddingEnd": "8px",
                    "contents": [
                        {
                            "type": "text",
                            "text": badge,
                            "size": "xs",
                            "weight": "bold",
                            "color": THEME["badge_text"],
                            "flex": 0,
                        }
                    ],
                }
            ],
        })

    header_contents.append({
        "type": "text",
        "text": title,
        "weight": "bold",
        "size": "lg",
        "color": THEME["title_text"],
        "wrap": True,
        "margin": "md" if badge else "none",
    })

    if price:
        header_contents.append({
            "type": "text",
            "text": price,
            "weight": "bold",
            "size": "xl",
            "color": THEME["price_text"],
            "margin": "sm",
            "wrap": True,
        })

    # 2. Body 區塊（規格時長 + 分隔線 + 詳細說明）
    body_contents: List[Dict] = []

    if spec:
        body_contents.append({
            "type": "text",
            "text": f"✦ {spec}",
            "size": "xs",
            "weight": "bold",
            "color": THEME["spec_text"],
            "wrap": True,
        })

    if spec and desc:
        body_contents.append({
            "type": "separator",
            "margin": "md",
            "color": "#E2E8F0",
        })

    if desc:
        body_contents.append({
            "type": "text",
            "text": desc,
            "size": "sm",
            "color": THEME["body_text"],
            "wrap": True,
            "lineSpacing": "4px",
            "margin": "md" if spec else "none",
        })

    # 確保 body 至少有一個元件（符合 LINE Flex 規範）
    if not body_contents:
        body_contents.append({
            "type": "text",
            "text": "歡迎點擊下方按鈕洽詢詳情",
            "size": "sm",
            "color": THEME["body_text"],
        })

    bubble: Dict = {
        "type": "bubble",
        "size": "kilo",  # kilo 尺寸可讓手機畫面露出下一張卡片邊緣，暗示可左右滑動
        "header": {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": THEME["header_bg"],
            "paddingAll": "18px",
            "contents": header_contents,
        },
        "body": {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "18px",
            "contents": body_contents,
        },
    }

    # 3. Footer 區塊（行動按鈕：自動判斷網址跳轉或關鍵字觸發）
    if btn_label and btn_action:
        is_url = btn_action.startswith(("http://", "https://", "line://", "tel:"))
        action_obj = (
            {"type": "uri", "label": btn_label[:20], "uri": btn_action}
            if is_url
            else {"type": "message", "label": btn_label[:20], "text": btn_action}
        )
        bubble["footer"] = {
            "type": "box",
            "layout": "vertical",
            "paddingAll": "12px",
            "paddingTop": "0px",
            "contents": [
                {
                    "type": "button",
                    "style": "primary",
                    "color": THEME["btn_bg"],
                    "height": "sm",
                    "action": action_obj,
                }
            ],
        }

    return bubble


def build_flex_carousel_by_category(
    category: str, csv_url: Optional[str] = None
) -> Optional[Dict]:
    """
    根據傳入的『分類』關鍵字，回傳完整的 LINE Flex Carousel 訊息字典。
    若試算表中無此分類，則回傳 None。
    """
    rows = fetch_sheet_rows(csv_url)
    matched = [r for r in rows if r.get("分類") == category.strip()]
    if not matched:
        return None

    # LINE Flex Carousel 上限為 12 張卡片
    bubbles = [_build_bubble(row) for row in matched[:12]]

    return {
        "type": "flex",
        "altText": f"【{category}】點擊查看詳細項目與方案",
        "contents": {
            "type": "carousel",
            "contents": bubbles,
        },
    }