import json
import os
import re
import time
import requests
from bs4 import BeautifulSoup

# ================= [사용자 설정 영역] =================
KEYWORDS = [
    "현대컴보이", "슈퍼컴보이", "컴보이",
    "핸디겜보이", "미니컴보이", "겜보이",
    "알라딘보이", "재믹스", "껨보이",
]
EXCLUDE_WORDS = []                              # 제외할 단어 없음
MIN_PRICE = 0                                   # 최소 가격 (원)
MAX_PRICE = 500000                              # 최대 가격 (50만 원)
# 1분마다 아래 지역을 1개씩 번갈아 검색 (8분이면 전체 1바퀴 완료)
DAANGN_REGIONS = ["", "서울", "경기", "인천", "부산", "대구", "대전", "청주"]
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
        json.dump(list(seen_set)[-3000:], f, ensure_ascii=False)


def send_discord(platform, title, price_str, link, img_url=None):
    color_map = {
        "당근마켓": 0xFF6F0F,  # 주황
        "번개장터": 0xD80C18,  # 빨강
        "중고나라": 0x0DCC5A,  # 초록
    }
    embed = {
        "title": f"[{platform}] {title}",
        "url": link,
        "description": f"**가격:** {price_str}",
        "color": color_map.get(platform, 0x5865F2),
    }
    # 사진이 너무 크게 보이면 아래 "image"를 "thumbnail"로 변경
    if img_url and img_url.startswith("http"):
        embed["image"] = {"url": img_url}

    try:
        res = requests.post(DISCORD_WEBHOOK_URL, json={"embeds": [embed]}, timeout=10)
        if res.status_code == 429:
            retry_after = res.json().get("retry_after", 2)
            time.sleep(retry_after)
            res = requests.post(DISCORD_WEBHOOK_URL, json={"embeds": [embed]}, timeout=10)
        time.sleep(0.5)
        return res.status_code in (200, 204)
    except Exception as e:
        print(f"디스코드 전송 오류: {e}")
        return False


def parse_price(text):
    if not text:
        return None
    text = str(text)
    if "나눔" in text:
        return 0
    m_man = re.search(r"(\d+(?:\.\d+)?)\s*만(?:\s*(\d[\d,]*))?\s*원?", text)
    if m_man:
        total = int(float(m_man.group(1)) * 10000)
        if m_man.group(2):
            total += int(m_man.group(2).replace(",", ""))
        return total
    m_won = re.search(r"(\d[\d,]*)\s*원", text)
    if m_won:
        return int(m_won.group(1).replace(",", ""))
    m_comma = re.search(r"\b(\d{1,3}(?:,\d{3})+)\b", text)
    if m_comma:
        return int(m_comma.group(1).replace(",", ""))
    return None


def is_valid_item(title, price):
    normalized_title = title.replace(" ", "").lower()
    if not any(kw.replace(" ", "").lower() in normalized_title for kw in KEYWORDS):
        return False
    if EXCLUDE_WORDS and any(word in title for word in EXCLUDE_WORDS):
        return False
    if price is not None and not (MIN_PRICE <= price <= MAX_PRICE):
        return False
    return True


def fetch_bunjang(keyword):
    url = "https://api.bunjang.co.kr/api/1/find_v2.json"
    params = {"q": keyword, "order": "date", "page": 0, "n": 100}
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
            img_url = item.get("product_image")
            items.append((pid, "번개장터", title, price, link, img_url))
    return items


def fetch_daangn(keyword, region=""):
    items = []
    query = f"{region} {keyword}".strip()
    url = f"https://www.daangn.com/kr/buy-sell/?search={requests.utils.quote(query)}"
    res = requests.get(url, headers=HEADERS, timeout=10)

    if res.status_code == 200:
        res.encoding = "utf-8"
        soup = BeautifulSoup(res.content, "html.parser")
        for a in soup.select('a[href*="/kr/buy-sell/"]'):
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
            img_tag = a.find("img")
            img_url = img_tag.get("src") if img_tag else None
            items.append((pid, "당근마켓", title, price, link, img_url))
    time.sleep(0.5)
    return items


def fetch_joongna(keyword):
    url = f"https://web.joongna.com/search/{requests.utils.quote(keyword)}?sort=RECENT_SORT"
    res = requests.get(url, headers=HEADERS, timeout=10)
    items = []

    if res.status_code != 200:
        return items

    res.encoding = "utf-8"
    soup = BeautifulSoup(res.content, "html.parser")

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
                for p in product_list:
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
                    img_url = p.get("url") or p.get("imageUrl") or p.get("thumbUrl")
                    items.append((pid, "중고나라", title, price, link, img_url))
            if items:
                return items
        except Exception:
            pass

    for a in soup.select('a[href*="/product/"]'):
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
        img_tag = a.find("img")
        img_url = img_tag.get("src") if img_tag else None
        items.append((pid, "중고나라", title, price, link, img_url))

    return items


def main():
    seen = load_seen()
    start_time = time.time()
    cycle = 0

    while time.time() - start_time < 45 * 60:
        # 이번 사이클에 검색할 당근마켓 지역 1개 선택 (순환)
        current_region = DAANGN_REGIONS[cycle % len(DAANGN_REGIONS)]

        for kw in KEYWORDS:
            all_items = []
            try:
                all_items.extend(fetch_bunjang(kw))
            except Exception as e:
                print(f"번개장터 오류 ({kw}): {e}")

            try:
                all_items.extend(fetch_joongna(kw))
            except Exception as e:
                print(f"중고나라 오류 ({kw}): {e}")

            try:
                all_items.extend(fetch_daangn(kw, current_region))
            except Exception as e:
                print(f"당근마켓 오류 ({current_region} {kw}): {e}")

            for pid, platform, title, price, link, img_url in all_items:
                if pid in seen:
                    continue
                if is_valid_item(title, price):
                    price_str = f"{price:,}원" if price is not None else "가격 미기재"
                    # 디스코드 전송이 실제로 성공했을 때만 확인 목록에 추가
                    if send_discord(platform, title, price_str, link, img_url):
                        seen.add(pid)
                else:
                    seen.add(pid)

        save_seen(seen)
        cycle += 1

        if time.time() - start_time < 44 * 60:
            time.sleep(60)
        else:
            break


if __name__ == "__main__":
    main()
