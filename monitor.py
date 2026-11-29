import json
import os
import time
import requests
from bs4 import BeautifulSoup

# ================= [사용자 설정 영역] =================
KEYWORDS = ["현대컴보이", "슈퍼컴보이", "컴보이"]  # 찾을 키워드
EXCLUDE_WORDS = []                              # 제외할 단어 없음
MIN_PRICE = 0                                   # 최소 가격 (원)
MAX_PRICE = 300000                              # 최대 가격 (30만 원)
DAANGN_REGION = "서울"                           # 당근마켓 지역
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


def is_valid_item(title, price):
    if EXCLUDE_WORDS and any(word in title for word in EXCLUDE_WORDS):
        return False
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
            price = int(item.get("price", 0))
            link = f"https://m.bunjang.co.kr/products/{item['pid']}"
            items.append((pid, "번개장터", title, price, link))
    return items


def fetch_daangn(keyword):
    query = f"{DAANGN_REGION} {keyword}".strip()
    url = f"https://www.daangn.com/kr/buy-sell/?search={requests.utils.quote(query)}"
    res = requests.get(url, headers=HEADERS, timeout=10)
    items = []

    if res.status_code == 200:
        soup = BeautifulSoup(res.text, "html.parser")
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
            price = None
            for line in text_lines:
                if "원" in line:
                    digits = "".join(filter(str.isdigit, line))
                    if digits:
                        price = int(digits)
                        break
            items.append((pid, "당근마켓", title, price, link))
    return items


def fetch_joongna(keyword):
    url = f"https://web.joongna.com/search/{requests.utils.quote(keyword)}?sort=RECENT_SORT"
    res = requests.get(url, headers=HEADERS, timeout=10)
    items = []

    if res.status_code != 200:
        return items

    soup = BeautifulSoup(res.text, "html.parser")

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
                    price = p.get("price")
                    price = int(price) if price is not None else None
                    link = f"https://web.joongna.com/product/{seq}"
                    items.append((pid, "중고나라", title, price, link))
            if items:
                return items
        except Exception:
            pass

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
        price = None
        for line in text_lines:
            if "원" in line:
                digits = "".join(filter(str.isdigit, line))
                if digits:
                    price = int(digits)
                    break
        items.append((pid, "중고나라", title, price, link))

    return items


def main():
    seen = load_seen()

    # 5분 실행 주기 동안 1분 간격으로 총 4회 반복 (0분, 1분, 2분, 3분)
    for cycle in range(4):
        fetchers = [
            ("번개장터", fetch_bunjang),
            ("중고나라", fetch_joongna),
        ]
        # 당근마켓은 5분마다(첫 번째 사이클에만) 조회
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

        # 마지막 사이클이 아니면 60초 대기 후 번개장터·중고나라만 재조회
        if cycle < 3:
            time.sleep(60)


if __name__ == "__main__":
    main()
