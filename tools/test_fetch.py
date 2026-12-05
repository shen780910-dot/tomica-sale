"""Offline self-test, including when Python runs in isolated mode."""
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from io import BytesIO, StringIO
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import quote

code = runpy.run_path(str(Path(__file__).with_name("fetch.py")))
classify = code["classify"]
discount = code["discount"]
on_sale = code["on_sale"]
validate = code["validate"]

assert classify("ＴＯＭＩＣＡ No.10 跑車") == ("car", "Tomica")
assert classify("Tomica Premium Ferrari") == ("car", "Tomica Premium")
assert classify("Disney Tomica 米奇") == ("car", "Disney Tomica")
assert classify("PLARAIL Real Class 電車") == ("train", "Plarail Real Class")
assert classify("鐵道王國 新幹線") == ("train", "Plarail")
assert classify("多美火車 站場景") == ("train", "Plarail")
assert classify("LEGO 警車") is None
for word in code["BLACKLIST"]:
    assert classify(f"Tomica {word}") is None
    assert classify(f"Plarail {word}") is None
assert on_sale(75, 100)
assert not on_sale(100, 100)
assert not on_sale(125, 100)
assert not on_sale(0, 100)
assert not on_sale(True, 100)
assert discount(75, 100) == 25
assert discount(87, 100) == 13
assert discount(7, 8) == 12
assert discount(1699, 1995) == 15

item = {
    "id": "fake1", "type": "car", "series": "Tomica", "name": "Tomica 跑車",
    "img": "https://example.invalid/image.jpg", "price": 75, "orig": 100,
    "source": "PChome", "url": "https://example.invalid/product",
}
data = {"updated": "2026-12-05T12:00:00+08:00", "items": [item]}
validate(data)
for invalid in (
    {**data, "updated": "2026-12-05T12:00:00Z"},
    {**data, "items": []},
    {**data, "items": [item, item]},
    {**data, "items": [{**item, "url": "javascript:void(0)"}]},
    {**data, "items": [{**item, "type": "plane"}]},
    {**data, "items": [{**item, "orig": 75}]},
    {**data, "items": [{**item, "name": ""}]},
):
    try:
        validate(invalid)
    except ValueError:
        pass
    else:
        raise AssertionError(f"Accepted invalid data: {invalid}")
print("PASS: filter rules, discount calculation, schema validation")


def card(item_id, name, price="1,699", orig="1,995"):
    original = f"<del>NT${orig}</del>" if orig is not None else ""
    return f"""
    <div class="product">
      <a class="productClick img-flex" href="/products/{item_id}"
         data-category="XCPLTT" data-name="{name}" data-price="2295.0">
        <img class="img-lazy" src="loading.svg" data-src="//cdn.example.invalid/toy.jpeg?sha=a&amp;b=c">
      </a>
      <div class="product_price"><span class="price">NT${price}</span>{original}</div>
    </div>
    """


class FakeClient:
    def __init__(self, pages, pchome_price=75):
        self.pages = pages
        self.pchome_price = pchome_price
        self.requests = []

    def open(self, url, method="GET", timeout=15):
        if url.startswith(code["FUNBOX"] + "/"):
            self.requests.append((url, timeout))
            return BytesIO(self.pages.get(url, "<p>沒有商品</p>").encode())
        if url.startswith(code["PCHOME"] + "?"):
            return BytesIO(json.dumps({"TotalRows": 1, "TotalPage": 1, "Prods": [{
                "Id": "new-pchome", "Name": "Tomica 跑車", "PicS": item["img"],
                "Price": self.pchome_price, "OriginPrice": 100,
            }]}).encode())
        assert method == "HEAD" and url == item["img"], (method, url)
        response = BytesIO()
        response.headers = Message()
        response.headers["Content-Type"] = "image/jpeg"
        return response


def search(keyword, page):
    return f'{code["FUNBOX"]}/search?q={quote(keyword)}&page={page}'


def collection(page):
    return f'{code["FUNBOX"]}/collections/tomica-%E5%B0%8F%E6%B1%BD%E8%BB%8A?page={page}'


train = card("tp99742", "PLARAIL Real Class 電車")
car = card("toy-car", "Tomica Premium 跑車")
regular = card("regular", "PLARAIL 火車", orig=None)
equal_price = card("same-price", "PLARAIL 火車", price="1995")
unclassified = card("other", "LEGO 警車")
client = FakeClient({
    search("PLARAIL", 1): train + regular + equal_price + unclassified,
    search("PLARAIL", 3): card("after-empty", "PLARAIL 火車"),
    search("多美火車", 1): train,
    collection(1): train + regular,
    collection(2): car,
    collection(3): regular + car,
    collection(4): card("after-repeat", "Tomica 警車"),
})
fetch_funbox = code["fetch_funbox"]
train_item, car_item = fetch_funbox(client)
assert train_item == {
    "id": "tp99742", "type": "train", "series": "Plarail Real Class",
    "name": "PLARAIL Real Class 電車", "img": "https://cdn.example.invalid/toy.jpeg?sha=a&b=c",
    "price": 1699, "orig": 1995, "source": "funbox",
    "url": "https://shop.funbox.com.tw/products/tp99742",
}
assert (car_item["id"], car_item["type"], car_item["series"]) == ("toy-car", "car", "Tomica Premium")
assert client.requests == [
    (search("PLARAIL", 1), 30), (search("PLARAIL", 2), 30),
    (search("多美火車", 1), 30), (search("多美火車", 2), 30),
    *((collection(page), 15) for page in range(1, 4)),
]
limit_client = FakeClient({
    **{search("PLARAIL", page): train for page in range(1, 17)},
    **{collection(page): card(f"regular-{page}", "Tomica 跑車", orig=None) for page in range(1, 42)},
})
assert fetch_funbox(limit_client) == [train_item]
assert limit_client.requests == [
    *((search("PLARAIL", page), 30) for page in range(1, 16)),
    (search("多美火車", 1), 30),
    *((collection(page), 15) for page in range(1, 41)),
]
print("PASS: funbox sale parsing, pagination, deduplication, image URL")

main = code["main"]
old_funbox = {**train_item, "id": "old-funbox"}
previous = {**data, "items": [item, old_funbox], "promos": [{"name": "保留活動"}]}
new_pchome = {**item, "id": "new-pchome", "url": "https://24h.pchome.com.tw/prod/new-pchome"}
with TemporaryDirectory() as directory:
    path = Path(directory) / "data.json"
    for fake, status, expected, reason in (
        (FakeClient({}), 1, [new_pchome, old_funbox], "funbox：搜尋結果解析到 0 張商品卡片"),
        (FakeClient({search("PLARAIL", 1): regular}), 1, [new_pchome, old_funbox], "funbox：抓到 0 件特價商品"),
        (FakeClient({search("PLARAIL", 1): train}, 100), 1, [train_item, item], "PChome：抓到 0 件特價商品"),
        (FakeClient({search("PLARAIL", 1): train}), 0, [new_pchome, train_item], ""),
        (FakeClient({}, 100), 1, previous["items"], "funbox：搜尋結果解析到 0 張商品卡片"),
    ):
        path.write_text(json.dumps(previous), encoding="utf-8")
        errors = StringIO()
        with patch.dict(main.__globals__, {"DATA": path, "Client": lambda: fake}), \
                patch("sys.argv", ["fetch.py"]), redirect_stderr(errors), redirect_stdout(StringIO()):
            assert main() == status
        if reason:
            assert reason + "；保留既有資料" in errors.getvalue()
        else:
            assert errors.getvalue() == ""
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["items"] == expected
        assert saved["promos"] == previous["promos"]
        if expected == previous["items"]:
            assert saved == previous
print("PASS: independent source replacement and fallback")
