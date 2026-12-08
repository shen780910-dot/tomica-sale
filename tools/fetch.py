"""Refresh the sale catalog, keeping the last valid rows for failed sources."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hmac
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
import time
import unicodedata
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

DATA = Path(__file__).resolve().parents[1] / "data.json"
TAIPEI = timezone(timedelta(hours=8))
KEYWORDS = ("tomica", "plarail", "多美", "鐵道王國")
PCHOME = "https://ecshweb.pchome.com.tw/search/v4.3/all/results"
COUPANG = "https://api-gateway.tw.coupang.com"
COUPANG_PATH = "/v2/providers/affiliate_open_api/apis/openapi/products/search"
COUPANG_KEYWORDS = (
    "PLARAIL", "多美火車", "鐵道王國", "PLARAIL 新幹線", "PLARAIL 軌道", "PLARAIL 車站",
    "PLARAIL 平交道", "PLARAIL S", "PLARAIL J", "PLARAIL R", "PLARAIL ES", "PLARAIL 台鐵",
    "PLARAIL 湯瑪士", "PLARAIL 蒸汽火車", "PLARAIL 貨物列車", "PLARAIL 套組", "TOMICA",
    "TOMICA 小汽車", "多美小汽車", "TOMICA Premium", "Dream TOMICA", "TOMICA 迪士尼",
    "TOMICA 城鎮", "TOMICA 工程車", "TOMICA 警車", "TOMICA 消防車", "TOMICA 巴士",
    "TOMICA 卡車", "TOMICA 停車場", "TOMICA 禮盒",
)
PRODUCT_CODE = re.compile(r"(?<![a-z0-9])(?:tp|tm|tw)[0-9]{4,6}(?![a-z0-9])", re.I | re.ASCII)
ROUTE_NUMBER = re.compile(r"(?<![a-z0-9])(?:es|s|j|r)-?[0-9]{1,2}(?![a-z0-9])", re.I | re.ASCII)
GENERIC_TRAIN_WORD = re.compile(
    r"(?<![a-z0-9])(?:takara|tomy|plarail)(?![a-z0-9])"
    r"|鐵道王國|多美火車|多美|火車|列車|軌道|場景|配件|新幹線|特急|車站"
)
FUNBOX = "https://shop.funbox.com.tw"
FUNBOX_PRODUCT = re.compile(r"/products/((?:tp|tm|tw)[A-Za-z0-9_-]+)")
JSON_NUMBER = r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?"
FUNBOX_PRICES = re.compile(
    rf'"price"\s*:\s*({JSON_NUMBER}),\s*"compare_at_price"\s*:\s*({JSON_NUMBER}|null)(?![\w.+-])'
)
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
BLACKLIST = (
    "衣服", "上衣", "服飾", "童裝", "短袖", "t恤", "t-shirt", "shirt",
    "襪", "帽子", "鞋", "文具", "鉛筆", "筆袋", "原子筆", "貼紙", "筆記本",
    "著色本", "圖鑑", "收納", "置物", "展示盒", "書包", "背包", "提袋", "手提包",
    "側背包", "水壺", "餐具", "便當盒", "口罩", "毛巾", "鑰匙圈", "keychain",
    "backpack", "storage", "stationery", "pencil case", "tote bag",
    "帽t", "外套",
)


def classify(name):
    title = unicodedata.normalize("NFKC", name).casefold()
    if any(word in title for word in BLACKLIST):
        return None
    if any(word in title for word in ("plarail", "鐵道王國", "多美火車")):
        if "real class" in title:
            return "train", "Plarail Real Class"
        if "advance" in title:
            return "train", "Plarail Advance"
        return "train", "Plarail"
    if any(word in title for word in ("tomica", "多美小汽車", "多美小車")):
        for markers, series in (
            (("disney", "迪士尼", "汽車總動員"), "Disney Tomica"),
            (("premium", "精品"), "Tomica Premium"),
            (("dream", "夢幻"), "Dream Tomica"),
            (("limited vintage",), "Tomica Limited Vintage"),
        ):
            if any(word in title for word in markers):
                return "car", series
        return "car", "Tomica"
    return None


def on_sale(price, orig, allow_decimal=False):
    return (type(price) in ((int, float) if allow_decimal else (int,))
            and type(orig) is int and 0 < price < orig)


def discount(price, orig):
    return round((orig - price) / orig * 100)


def web_url(value):
    return isinstance(value, str) and value.startswith(("https://", "http://")) and bool(urlsplit(value).hostname)


def validate(data):
    if not isinstance(data, dict) or not isinstance(data.get("updated"), str):
        raise ValueError("缺少更新時間")
    stamp = data["updated"]
    if not stamp.endswith("+08:00") or "T" not in stamp or datetime.fromisoformat(stamp).utcoffset() != timedelta(hours=8):
        raise ValueError("更新時間須為 ISO 8601 +08:00")
    if not isinstance(data.get("items"), list) or not data["items"]:
        raise ValueError("商品清單為空或格式錯誤")
    if "promos" in data and not isinstance(data["promos"], list):
        raise ValueError("活動清單格式錯誤")
    seen = set()
    for item in data["items"]:
        if not isinstance(item, dict) or any(
            not isinstance(item.get(key), str) or not item[key].strip()
            for key in ("id", "type", "series", "name", "img", "source", "url")
        ):
            raise ValueError("商品文字欄位缺失或無效")
        if item["type"] not in ("car", "train") or item["source"] not in ("PChome", "funbox", "酷澎"):
            raise ValueError("商品類型或來源無效")
        if not on_sale(item.get("price"), item.get("orig"), item["source"] == "酷澎"):
            raise ValueError("商品價格無效")
        if not web_url(item["img"]) or not web_url(item["url"]):
            raise ValueError("商品網址無效")
        key = item["source"], item["id"]
        if key in seen:
            raise ValueError(f"商品重複：{key}")
        seen.add(key)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self):
        self.next_request = 0
        self.opener = build_opener(NoRedirect())

    def open(self, url, method="GET", timeout=15, headers=None, spacing=1):
        time.sleep(max(0, self.next_request - time.monotonic()))
        try:
            request = Request(url, method=method, headers={"User-Agent": UA, **(headers or {})})
            return self.opener.open(request, timeout=timeout)
        finally:
            self.next_request = time.monotonic() + spacing


def field(product, path):
    for key in path.split("."):
        product = product[key]
    return product


def image_url(prefix, path):
    if not isinstance(path, str) or not path:
        raise ValueError("缺少 PChome 圖片路徑")
    if web_url(path):
        return path
    if not web_url(prefix) or not path.startswith("/") or path.startswith("//"):
        raise ValueError("請指定已確認的 PChome 圖片前綴")
    return prefix.rstrip("/") + path


def fetch_pchome(client, args):
    items = {}
    for keyword in KEYWORDS:
        query = urlencode({"q": keyword, "page": 1, "sort": "sale/dc"}, safe="/")
        with client.open(f"{PCHOME}?{query}") as response:
            payload = json.load(response)
        products = payload["Prods"]
        if (type(payload["TotalRows"]) is not int or type(payload["TotalPage"]) is not int
                or not isinstance(products, list) or (payload["TotalRows"] > 0 and not products)):
            raise ValueError("PChome 搜尋回應格式錯誤")
        if keyword == KEYWORDS[0]:
            if not products:
                raise ValueError("tomica 首頁沒有商品可供驗證")
            if not args.price_field or not args.orig_field:
                print(json.dumps(products[0], ensure_ascii=False, indent=2), file=sys.stderr)
                raise ValueError("請根據首筆商品設定 --price-field 與 --orig-field")
            sample = products[0]
            image = image_url(args.image_prefix, sample.get("PicS") or sample.get("PicB"))
            with client.open(image, method="HEAD") as response:
                if not response.headers.get_content_type().startswith("image/"):
                    raise ValueError("PChome 圖片測試未回傳圖片")
        for product in products:
            name = product["Name"]
            category = classify(name)
            if not category:
                continue
            price = field(product, args.price_field)
            orig = field(product, args.orig_field)
            if type(price) is not int or type(orig) is not int:
                raise ValueError("PChome 價格欄位須為整數")
            if not on_sale(price, orig):
                continue
            item_id = product["Id"]
            item_type, series = category
            items[item_id] = {
                "id": item_id, "type": item_type, "series": series, "name": name,
                "img": image_url(args.image_prefix, product.get("PicS") or product.get("PicB")),
                "price": price, "orig": orig, "source": "PChome",
                "url": "https://24h.pchome.com.tw/prod/" + quote(item_id, safe=""),
            }
    return list(items.values())


class FunboxProductParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.in_json_ld = False

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.in_json_ld = dict(attrs).get("type") == "application/ld+json"

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_json_ld = False

    def handle_data(self, data):
        if self.in_json_ld:
            self.scripts.append(data)


def parse_funbox_product(html, item_id, url, catalog=None):
    parser = FunboxProductParser()
    parser.feed(html)
    parser.close()
    for script in parser.scripts:
        try:
            product = json.loads(script)
        except json.JSONDecodeError:
            continue
        if isinstance(product, dict) and product.get("@type") == "Product":
            break
    else:
        raise ValueError("商品頁缺少有效的 Product 結構化資料")

    name = product.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("商品頁缺少商品名稱")
    category = classify(name)
    prices = FUNBOX_PRICES.search(html)
    if not prices:
        # The structured offer supplies the current price on pages without a comparison price.
        if catalog is not None:
            offers = product.get("offers")
            if isinstance(offers, list):
                offers = offers[0] if offers else None
            if isinstance(offers, dict) and type(offers.get("price")) in (str, int, float):
                try:
                    price = Decimal(str(offers["price"]))
                    if price.is_finite() and price > 0 and price == price.to_integral_value():
                        catalog[item_id.lower()] = (name, int(price))
                except ArithmeticError:
                    pass
        return None

    current, comparison = prices.groups()
    price = Decimal(current)
    orig = Decimal(comparison if comparison != "null" else "0")
    if price != price.to_integral_value() or orig != orig.to_integral_value():
        raise ValueError("商品價格須為整數")
    price, orig = int(price), int(orig)
    if catalog is not None:
        catalog[item_id.lower()] = (name, max(price, orig))
    if not category or not on_sale(price, orig):
        return None

    img = product.get("image")
    if isinstance(img, list):
        img = img[0] if img else None
    if isinstance(img, str) and img.startswith("//"):
        img = "https:" + img
    if not web_url(img):
        raise ValueError("商品頁缺少有效的圖片網址")
    item_type, series = category
    return {
        "id": item_id, "type": item_type, "series": series, "name": name,
        "img": img, "price": price, "orig": orig, "source": "funbox", "url": url,
    }


def fetch_funbox(client, catalog=None):
    with client.open(f"{FUNBOX}/sitemap.xml", timeout=30) as response:
        ids = sorted(set(FUNBOX_PRODUCT.findall(response.read().decode("utf-8"))))
    if not ids:
        raise ValueError("sitemap 未找到 tp、tm 或 tw 商品")

    items = []
    skipped = errors = 0
    for item_id in ids:
        url = f"{FUNBOX}/products/{item_id}"
        try:
            with client.open(url, timeout=30) as response:
                item = parse_funbox_product(response.read().decode("utf-8"), item_id, url, catalog)
        except (OSError, HTTPException, ValueError, ArithmeticError):
            errors += 1
        else:
            if item is None:
                skipped += 1
            else:
                items.append(item)
    print(f"funbox：掃描 {len(ids)} 頁，略過 {skipped} 頁，錯誤 {errors} 頁，特價 {len(items)} 件", file=sys.stderr)
    if errors * 5 > len(ids):
        raise ValueError("商品頁錯誤超過 20%")
    return items


def read_coupang_credentials():
    try:
        lines = (Path.home() / ".config/tomica-sale/coupang.env").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError, RuntimeError):
        return None
    values = {}
    for line in lines:
        key, _, value = line.partition("=")
        if key.strip() in ("COUPANG_ACCESS_KEY", "COUPANG_SECRET_KEY"):
            values[key.strip()] = value.strip()
    access, secret = values.get("COUPANG_ACCESS_KEY"), values.get("COUPANG_SECRET_KEY")
    return (access, secret) if access and secret else None


def coupang_authorization(access, secret, query, now):
    date = now.strftime("%y%m%dT%H%M%SZ")
    message = date + "GET" + COUPANG_PATH + query
    signature = hmac.digest(secret.encode(), message.encode(), "sha256").hex()
    return f"CEA algorithm=HmacSHA256, access-key={access}, signed-date={date}, signature={signature}"


def route_numbers(name):
    return {route.upper().replace("-", "") for route in ROUTE_NUMBER.findall(name)}


def train_name_tokens(name):
    name = unicodedata.normalize("NFKC", name).casefold()
    name = GENERIC_TRAIN_WORD.sub(" ", ROUTE_NUMBER.sub(" ", name))
    tokens = {word for word in re.findall(r"[a-z0-9]{3,}", name) if not word.isdigit()}
    previous = ""
    for character in name:
        unicode_name = unicodedata.name(character, "")
        if unicodedata.category(character).startswith("L") and unicode_name.startswith(
            ("CJK ", "HIRAGANA ", "KATAKANA")
        ):
            if previous:
                tokens.add(previous + character)
            previous = character
        else:
            previous = ""
    return tokens


def fetch_coupang(client, catalog):
    queries = products_seen = matched = 0
    kept = []
    try:
        credentials = read_coupang_credentials()
        if not credentials:
            print("酷澎：缺少 API 憑證；保留既有資料", file=sys.stderr)
            return []

        routes = {}
        for item_id, (name, _) in catalog.items():
            category = classify(name)
            if category and category[0] == "train":
                for route in route_numbers(name):
                    routes.setdefault(route, []).append(item_id)

        seen = set()
        for keyword in COUPANG_KEYWORDS:
            queries += 1
            query = urlencode({"keyword": keyword, "limit": 10})
            auth = coupang_authorization(*credentials, query, datetime.now(timezone.utc))
            with client.open(f"{COUPANG}{COUPANG_PATH}?{query}", timeout=30,
                             headers={"Authorization": auth}, spacing=2) as response:
                payload = json.load(response)
            if payload["rCode"] != "0":
                raise ValueError("API 回傳錯誤")
            products = payload["data"]["productData"]
            if not isinstance(products, list):
                raise ValueError("商品清單格式錯誤")
            products_seen += len(products)
            for product in products:
                product_id = product["productId"]
                if type(product_id) not in (int, str) or not str(product_id).strip():
                    raise ValueError("商品編號格式錯誤")
                product_id = str(product_id)
                if product_id in seen:
                    continue
                seen.add(product_id)
                name = product["productName"]
                category = classify(name)
                if not category:
                    continue
                item_type, series = category
                code = PRODUCT_CODE.search(name)
                if code:
                    funbox_id = code[0].lower()
                elif item_type == "train":
                    numbers = route_numbers(name)
                    candidates = routes.get(next(iter(numbers)), []) if len(numbers) == 1 else []
                    if len(candidates) != 1:
                        continue
                    funbox_id = candidates[0]
                    if not train_name_tokens(name) & train_name_tokens(catalog[funbox_id][0]):
                        continue
                else:
                    continue
                if funbox_id not in catalog:
                    continue
                matched += 1
                funbox_name, orig = catalog[funbox_id]
                price = product["productPrice"]
                if not on_sale(price, orig, allow_decimal=True):
                    continue
                img, url = product["productImage"], product["productUrl"]
                if (not web_url(img) or not img.startswith("https://")
                        or not web_url(url) or not url.startswith("https://")):
                    continue
                hostname = urlsplit(url).hostname
                if hostname != "coupang.onelink.me" and not hostname.endswith(".coupang.com"):
                    continue
                item = {
                    "id": product_id, "type": item_type, "series": series, "name": name,
                    "img": img, "price": price, "orig": orig, "source": "酷澎", "url": url,
                }
                kept.append((item, funbox_id, funbox_name))
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        kept.clear()
        # Never log details from authenticated requests or their responses.
        raise ValueError("API 查詢失敗") from None
    finally:
        print(f"酷澎：查詢 {queries} 次，商品 {products_seen} 件，比對 {matched} 件，較便宜 {len(kept)} 件",
              file=sys.stderr)
    for item, funbox_id, funbox_name in kept:
        print(f'酷澎：{item["name"]} NT${item["price"]} ↔ {funbox_id} {funbox_name} NT${item["orig"]}',
              file=sys.stderr)
    return [item for item, _, _ in kept]


def write_data(data, path=None):
    import fcntl
    import os

    path = DATA if path is None else path
    # Lock the directory across the read, merge and replace. The data inode changes on replace.
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            previous = {}
        merged = {**previous, **data}
        validate(merged)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            try:
                json.dump(merged, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.close()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    finally:
        os.close(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--price-field", default="Price", help="已驗證的 PChome 售價欄位，可使用點號指定巢狀欄位")
    parser.add_argument("--orig-field", default="OriginPrice", help="已驗證的 PChome 原價欄位，可使用點號指定巢狀欄位")
    parser.add_argument("--image-prefix", default="https://cs-a.ecimg.tw", help="相對圖片路徑使用的 PChome 網域")
    parser.add_argument("--only", choices=("pchome", "funbox"), help="只更新指定來源（funbox 含酷澎），預設更新全部來源")
    args = parser.parse_args()
    try:
        previous = json.loads(DATA.read_text(encoding="utf-8"))
        validate(previous)
    except FileNotFoundError:
        previous = {"items": []}
    except (OSError, ValueError) as error:
        print(f"data.json：{error}", file=sys.stderr)
        return 1

    stamp = datetime.now(TAIPEI).isoformat(timespec="seconds")
    client = Client()
    failed = False
    replacements = {}
    catalog = {}
    for source, fetch in (("PChome", lambda: fetch_pchome(client, args)),
                          ("funbox", lambda: fetch_funbox(client, catalog))):
        if args.only and args.only != source.lower():
            continue
        try:
            fresh = fetch()
            if not fresh:
                raise ValueError("抓到 0 件特價商品")
            validate({"updated": stamp, "items": fresh})
        except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
            print(f"{source}：{error}；保留既有資料", file=sys.stderr)
            failed = True
        else:
            replacements[source] = fresh

    if "funbox" in replacements:
        try:
            fresh = fetch_coupang(client, catalog)
            if fresh:
                validate({"updated": stamp, "items": fresh})
                replacements["酷澎"] = fresh
        except ValueError as error:
            print(f"酷澎：{error}；保留既有資料", file=sys.stderr)
            failed = True

    items = previous["items"]
    if replacements:
        items = [item for fresh in replacements.values() for item in fresh]
        items.extend(item for item in previous["items"] if item["source"] not in replacements)
        try:
            write_data({"updated": stamp, "items": items})
        except (OSError, ValueError) as error:
            print(f"data.json：{error}；保留既有資料", file=sys.stderr)
            items = previous["items"]
            failed = True

    types = Counter(item["type"] for item in items)
    sources = Counter(item["source"] for item in items)
    print(f'汽車 {types["car"]} 件，火車 {types["train"]} 件')
    print(f'PChome {sources["PChome"]} 件，funbox {sources["funbox"]} 件，酷澎 {sources["酷澎"]} 件')
    for item in items[:3]:
        print(f'{item["id"]} | {item["name"]} | NT${item["price"]} / NT${item["orig"]} | -{discount(item["price"], item["orig"])}%')
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
