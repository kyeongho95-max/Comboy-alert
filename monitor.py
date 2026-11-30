import json
import os
import re
import time
import requests
from bs4 import BeautifulSoup

# ================= [사용자 설정 영역] =================
KEYWORDS = ["현대컴보이", "슈퍼컴보이", "컴보이", "겜보이","알라딘보이"]  # 찾을 키워드
EXCLUDE_WORDS = []                              # 제외할 단어 없음
MIN_PRICE = 0                                   # 최소 가격 (원)
MAX_PRICE = 300000                              # 최대 가격 (30만 원)
DAANGN_REGIONS = ["서울","인천", "대전", "청주"]  # 당근마켓 지역 목록                     
# =====================================================

DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
SEEN_FILE = "seen_items.json"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_seen(seen_set):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(list(seen_set)[-1500:], f, ensure_ascii=False)


def send_discord(platform, title, price_str, link):
    color_map = {
        "당근마켓": 0xFF6F0F,  # 주황
        "번개장터": 0xD80C18,  # 빨강
        "중고나라": 0x0DCC5A,  # 초록
    }
    payload = {
        "embeds": [
            {
                "title": f"[{platform}] {title}",
                "url": link,
                "description": f"**가격:** {price_str}",
                "color": color_map.get(platform, 0x5865F2),
            }
        ]
    }
    requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=10)
    time.sleep(0.5)


def parse_price(text):
    if not text:
        return None
    text = str(text)
    if "나눔" in text:
        return 0
    # '15만원', '15.5만원', '15만 5,000원' 형태 처리
    m_man = re.search(r"(\d+(?:\.\d+)?)\s*만(?:\s*(\d[\d,]*))?\s*원?", text)
    if m_man:
        total = int(float(m_man.group(1)) * 10000)
        if m_man.group(2):
            total += int(m_man.group(2).replace(",", ""))
        return total
    # '150,000원', '150,000 원' 형태 처리
    m_won = re.search(r"(\d[\d,]*)\s*원", text)
    if m_won:
        return int(m_won.group(1).replace(",", ""))
    # '150,000'처럼 콤마가 포함된 순수 가격 숫자만 있는 경우
    m_comma = re.search(r"\b(\d{1,3}(?:,\d{3})+)\b", text)
    if m_comma:
        return int(m_comma.group(1).replace(",", ""))
    return None


def is_valid_item(title, price):
    # 1. 제목에 키워드 중 하나라도 포함되어 있는지 확인 (띄어쓰기·대소문자 무시)
    normalized_title = title.replace(" ", "").lower()
    if not any(kw.replace(" ", "").lower() in normalized_title for kw in KEYWORDS):
        return False

    # 2. 제외어 확인
    if EXCLUDE_WORDS and any(word in title for word in EXCLUDE_WORDS):
        return False

    # 3. 가격 범위 확인
    if price is not None and not (MIN_PRICE <= price <= MAX_PRICE):
        return False

    return True


def fetch_bunjang(keyword):
    url = "https://api.bunjang.co.kr/api/1/find_v2.json"
    params = {"q": keyword, "order": "date", "page": 0, "n": 20}
    res = requests.get(url, params=params, headers=HEADERS, timeout=10)
    items = []

    if res.status_code == 200:
        for item in res.json().get("list", []):
            if item.get("ad"):
                continue
            pid = f"bj_{item['pid']}"
            title = item.get("name", "")
            raw_price = item.get("price")
            try:
                price = int(str(raw_price).replace(",", "")) if raw_price not in (None, "") else None
            except ValueError:
                price = parse_price(raw_price)
            link = f"https://m.bunjang.co.kr/products/{item['pid']}"
            items.append((pid, "번개장터", title, price, link))
    return items


def fetch_daangn(keyword):
    items = []
    for region in DAANGN_REGIONS:
        query = f"{region} {keyword}".strip()
        url = f"https://www.daangn.com/kr/buy-sell/?search={requests.utils.quote(query)}"
        res = requests.get(url, headers=HEADERS, timeout=10)

        if res.status_code == 200:
            res.encoding = "utf-8"
            soup = BeautifulSoup(res.content, "html.parser")
            for a in soup.select('a[href*="/kr/buy-sell/"]')[:15]:
                href = a.get("href", "")
                if not href or "search=" in href:
                    continue
                link = f"https://www.daangn.com{href}" if href.startswith("/") else href
                pid = f"dg_{href.split('?')[0]}"
                text_lines = [t.strip() for t in a.stripped_strings]
                if not text_lines:
                    continue
                title = text_lines[0]
                rest_text = " ".join(text_lines[1:])
                price = parse_price(rest_text)
                items.append((pid, "당근마켓", title, price, link))
        time.sleep(0.5)
    return items


def fetch_joongna(keyword):
    url = f"https://web.joongna.com/search/{requests.utils.quote(keyword)}?sort=RECENT_SORT"
    res = requests.get(url, headers=HEADERS, timeout=10)
    items = []

    if res.status_code != 200:
        return items

    soup = BeautifulSoup(res.text, "html.parser")

    # 1순위: Next.js 내장 JSON 데이터 파싱
    next_data = soup.find("script", id="__NEXT_DATA__")
    if next_data and next_data.string:
        try:
            data = json.loads(next_data.string)
            queries = (
                data.get("props", {})
                .get("pageProps", {})
                .get("dehydratedState", {})
                .get("queries", [])
            )
            for q in queries:
                product_list = q.get("state", {}).get("data", {}).get("data", {}).get("items", [])
                if not isinstance(product_list, list):
                    continue
                for p in product_list[:20]:
                    seq = p.get("seq")
                    if not seq:
                        continue
                    pid = f"jn_{seq}"
                    title = p.get("title", "")
                    raw_price = p.get("price")
                    try:
                        price = int(str(raw_price).replace(",", "")) if raw_price not in (None, "") else None
                    except ValueError:
                        price = parse_price(raw_price)
                    link = f"https://web.joongna.com/product/{seq}"
                    items.append((pid, "중고나라", title, price, link))
            if items:
                return items
        except Exception:
            pass

    # 2순위: HTML 링크 직접 파싱 (통합 가격 파서 적용)
    for a in soup.select('a[href*="/product/"]')[:15]:
        href = a.get("href", "")
        if not href:
            continue
        link = f"https://web.joongna.com{href}" if href.startswith("/") else href
        pid = f"jn_{href.split('?')[0].rstrip('/').split('/')[-1]}"
        text_lines = [t.strip() for t in a.stripped_strings]
        if not text_lines:
            continue
        title = text_lines[0]
        rest_text = " ".join(text_lines[1:])
        price = parse_price(rest_text)
        items.append((pid, "중고나라", title, price, link))

    return items


def main():
    seen = load_seen()

    for cycle in range(4):
        fetchers = [
            ("번개장터", fetch_bunjang),
            ("중고나라", fetch_joongna),
        ]
        if cycle == 0:
            fetchers.append(("당근마켓", fetch_daangn))

        for kw in KEYWORDS:
            all_items = []
            for name, fetcher in fetchers:
                try:
                    all_items.extend(fetcher(kw))
                except Exception as e:
                    print(f"{name} 오류 ({kw}): {e}")

            for pid, platform, title, price, link in all_items:
                if pid in seen:
                    continue
                seen.add(pid)
                if is_valid_item(title, price):
                    price_str = f"{price:,}원" if price is not None else "가격 미기재"
                    send_discord(platform, title, price_str, link)

        save_seen(seen)

        if cycle < 3:
            time.sleep(60)


if __name__ == "__main__":
    main()
