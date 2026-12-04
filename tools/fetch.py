"""Refresh the sale catalog, keeping the last valid rows for failed sources."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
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
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
BLACKLIST = (
    "衣服", "上衣", "服飾", "童裝", "短袖", "t恤", "t-shirt", "shirt",
    "襪", "帽子", "鞋", "文具", "鉛筆", "筆袋", "原子筆", "貼紙", "筆記本",
    "著色本", "圖鑑", "收納", "置物", "展示盒", "書包", "背包", "提袋", "手提包",
    "側背包", "水壺", "餐具", "便當盒", "口罩", "毛巾", "鑰匙圈", "keychain",
    "backpack", "storage", "stationery", "pencil case", "tote bag",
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


def on_sale(price, orig):
    return type(price) is int and type(orig) is int and 0 < price < orig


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
        if item["type"] not in ("car", "train") or item["source"] not in ("PChome", "funbox"):
            raise ValueError("商品類型或來源無效")
        if not on_sale(item.get("price"), item.get("orig")):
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

    def open(self, url, method="GET"):
        time.sleep(max(0, self.next_request - time.monotonic()))
        try:
            return self.opener.open(Request(url, method=method, headers={"User-Agent": UA}), timeout=15)
        finally:
            self.next_request = time.monotonic() + 1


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
    args = parser.parse_args()
    try:
        previous = json.loads(DATA.read_text(encoding="utf-8"))
        validate(previous)
    except FileNotFoundError:
        previous = {"items": []}
    except (OSError, ValueError) as error:
        print(f"data.json：{error}", file=sys.stderr)
        return 1

    print("funbox：未支援自動抓取，保留既有資料", file=sys.stderr)
    stamp = datetime.now(TAIPEI).isoformat(timespec="seconds")
    try:
        fresh = fetch_pchome(Client(), args)
        if fresh:
            validate({"updated": stamp, "items": fresh})
        items = fresh + [item for item in previous["items"] if item["source"] != "PChome"]
        write_data({"updated": stamp, "items": items})
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"PChome：{error}；保留既有資料", file=sys.stderr)
        items = previous["items"]
        failed = True
    else:
        failed = False

    types = Counter(item["type"] for item in items)
    sources = Counter(item["source"] for item in items)
    print(f'汽車 {types["car"]} 件，火車 {types["train"]} 件')
    print(f'PChome {sources["PChome"]} 件，funbox {sources["funbox"]} 件')
    for item in items[:3]:
        print(f'{item["id"]} | {item["name"]} | NT${item["price"]} / NT${item["orig"]} | -{discount(item["price"], item["orig"])}%')
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
