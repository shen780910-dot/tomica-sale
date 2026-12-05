"""Offline self-test, including when Python runs in isolated mode."""
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO, StringIO
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from unittest.mock import patch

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
assert classify("TOMICA帽T-車&LOGO 紅色S") is None
assert classify("TOMICA賽車防風外套-黑/XL") is None
assert classify("TOMICA 電動車庫-白") == ("car", "Tomica")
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
print("通過：篩選規則、折扣計算及資料驗證")


def product_page(name="PLARAIL Real Class 電車", variant='"compare_at_price":1995.0'):
    schema = {
        "@type": "Product", "name": name, "image": "//cdn.example.invalid/toy.jpeg?sha=a&b=c",
        "offers": [{"price": "2295.0"}],
    }
    later = ', {"price":799,"compare_at_price":999}' if variant == '"compare_at_price":1995.0' else ""
    return f'''<script>const currency = {{"name":"新台幣 (TWD)"}};</script>
    <script type="application/ld+json">{{"@type":"BreadcrumbList"}}</script>
    <script type="application/ld+json">{json.dumps(schema)}</script>
    <script>const variants = [{{"price":1699.0,
        {variant or '"available":true'}}}{later}];</script>'''


class FakeClient:
    def __init__(self, pages, pchome_price=75):
        self.pages = pages
        self.pchome_price = pchome_price
        self.requests = []

    def open(self, url, method="GET", timeout=15):
        self.requests.append((url, timeout))
        if url.startswith(code["FUNBOX"] + "/"):
            page = self.pages[url]
            assert method == "GET"
            if isinstance(page, Exception):
                raise page
            return BytesIO(page.encode())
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


sitemap_url = code["FUNBOX"] + "/sitemap.xml"
product_url = code["FUNBOX"] + "/products/"


def sitemap(*ids):
    return "<urlset>" + "".join(f"<url><loc>{product_url}{key}</loc></url>" for key in ids) + "</urlset>"


train = product_page()
regular = product_page(variant=None)
train_item = {
    "id": "tp99742", "type": "train", "series": "Plarail Real Class",
    "name": "PLARAIL Real Class 電車", "img": "https://cdn.example.invalid/toy.jpeg?sha=a&b=c",
    "price": 1699, "orig": 1995, "source": "funbox",
    "url": product_url + "tp99742",
}
pages = {
    sitemap_url: sitemap("tp99742", "tm-car", "tw20957", "tv123", "toy-car", "tp99742"),
    product_url + "tp99742": train,
    product_url + "tm-car": product_page("Tomica Premium 跑車"),
    product_url + "tw20957": product_page("TOMICA 電動車庫-白"),
}
fetch_funbox = code["fetch_funbox"]
client = FakeClient(pages)
with redirect_stderr(StringIO()):
    items = fetch_funbox(client)
assert [entry["id"] for entry in items] == ["tm-car", "tp99742", "tw20957"]
car_item, actual_train, scene_item = items
assert actual_train == train_item
assert (car_item["id"], car_item["type"], car_item["series"]) == ("tm-car", "car", "Tomica Premium")
assert scene_item["type"] == "car"
assert client.requests == [(url, 30) for url in (
    sitemap_url, product_url + "tm-car", product_url + "tp99742", product_url + "tw20957",
)]

for failed_page in (IncompleteRead(b""), "<script type='application/ld+json'>無效</script>"):
    errors = StringIO()
    with redirect_stderr(errors):
        assert fetch_funbox(FakeClient({
            sitemap_url: sitemap("tp99742", "tp-null", "tp-missing", "tp-lower", "tp-error"),
            product_url + "tp99742": train,
            product_url + "tp-null": product_page(variant='"compare_at_price":null'),
            product_url + "tp-missing": regular,
            product_url + "tp-lower": product_page(variant='"compare_at_price":1500'),
            product_url + "tp-error": failed_page,
        })) == [train_item]
    assert errors.getvalue() == "funbox：掃描 5 頁，略過 3 頁，錯誤 1 頁，特價 1 件\n"
print("通過：funbox 商品頁、商品編號篩選、價格及單頁錯誤")

main = code["main"]
old_funbox = {**train_item, "id": "old-funbox"}
previous = {**data, "items": [item, old_funbox], "promos": [{"name": "保留活動"}]}
new_pchome = {**item, "id": "new-pchome", "url": "https://24h.pchome.com.tw/prod/new-pchome"}
with TemporaryDirectory() as directory:
    path = Path(directory) / "data.json"
    train_pages = {sitemap_url: sitemap("tp99742"), product_url + "tp99742": train}
    for fake, only, status, expected, reason in (
        (FakeClient({sitemap_url: OSError("連線失敗")}), [], 1,
         [new_pchome, old_funbox], "funbox：連線失敗"),
        (FakeClient({sitemap_url: sitemap("tv123")}), ["--only", "funbox"], 1,
         previous["items"], "funbox：sitemap 未找到 tp、tm 或 tw 商品"),
        (FakeClient({**train_pages, product_url + "tp99742": regular}), [], 1,
         [new_pchome, old_funbox], "funbox：抓到 0 件特價商品"),
        (FakeClient({**train_pages, sitemap_url: sitemap("tp99742", "tp-error"),
                     product_url + "tp-error": OSError("連線失敗")}), [], 1,
         [new_pchome, old_funbox], "funbox：商品頁錯誤超過 20%"),
        (FakeClient(train_pages, 100), [], 1, [train_item, item], "PChome：抓到 0 件特價商品"),
        (FakeClient(train_pages), [], 0, [new_pchome, train_item], ""),
        (FakeClient({}), ["--only", "pchome"], 0, [new_pchome, old_funbox], ""),
        (FakeClient(train_pages), ["--only", "funbox"], 0, [train_item, item], ""),
        (FakeClient({sitemap_url: sitemap()}, 100), [], 1,
         previous["items"], "funbox：sitemap 未找到 tp、tm 或 tw 商品"),
    ):
        path.write_text(json.dumps(previous), encoding="utf-8")
        errors = StringIO()
        with patch.dict(main.__globals__, {"DATA": path, "Client": lambda: fake}), \
                patch("sys.argv", ["fetch.py", *only]), redirect_stderr(errors), redirect_stdout(StringIO()):
            assert main() == status
        if reason:
            assert reason + "；保留既有資料" in errors.getvalue()
        if only == ["--only", "pchome"]:
            assert errors.getvalue() == ""
            assert all(not url.startswith(code["FUNBOX"]) for url, _ in fake.requests)
        if only == ["--only", "funbox"]:
            assert all(url.startswith(code["FUNBOX"]) for url, _ in fake.requests)
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["items"] == expected
        assert saved["promos"] == previous["promos"]
        if expected == previous["items"]:
            assert saved == previous
print("通過：來源獨立更新及失敗時保留既有資料")
