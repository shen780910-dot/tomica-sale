"""Offline checks for the promotion parser and catalog writes."""
from datetime import date
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

tools = Path(__file__).resolve().parent
promo = runpy.run_path(str(tools / "promo.py"))
today = date(2026, 12, 5)
url = "https://shop.funbox.com.tw/pages/12"
lines = [
    "滿 1,212 元全館 88 折",
    "滿 2,000 元現折 200 元（碼 12FBT200）",
    "滿 5,000 元現折 500 元（碼 12FBT500）",
    "滿 1,000 元送寶可夢快龍",
]
body = """2026.12.01 &mdash; 12.12 聖誕好禮提前買，年終優惠不錯過！超值玩具優惠、滿額折扣、人氣寶可夢好禮通通有！ 01｜全館滿額優惠 單筆消費滿 NT$1,212 全館 88 折 心儀玩具一次購足，年終購物更划算！ 02｜雙12限定購物折扣碼 單筆滿 NT$2,000 現折 200 元 結帳優惠代碼 12FBT200 單筆滿 NT$5,000 現折 500 元 結帳優惠代碼 12FBT500 結帳時輸入指定優惠代碼，即可享對應滿額折抵優惠。※ 滿額折抵優惠不累折。 03｜雙12加碼滿額贈 🎁 單筆消費滿 NT$1,000 贈送寶可夢快龍一隻！ 人氣寶可夢快龍陪你歡度雙12！"""
page = (
    "<title>funbox 雙12購物節</title><main>"
    "<script>2020/01/01~01/02</script><style>全館</style>"
    f"<p>{body}</p>"
    "<p>滿<strong>ＮＴ＄１０００</strong>贈送 寶可夢快龍一隻</p>"
    "<p>※ 滿 NT$500 全館 99 折。</p></main>"
)
extract = promo["extract_lines"]
assert extract("✨ 滿 1500 元，加碼送 200 元優惠券") == ["滿 1,500 元，加碼送 200 元優惠券"]
assert promo["parse_page"](
    "<title>活動</title><main>2026.12.01 — 12.12 超值玩具優惠！</main>", url, today
) is None
expected = dict(source="funbox", title="funbox 雙12購物節", lines=lines,
                start="2026-12-01", end="2026-12-12", url=url)
for span, end in (("2026.12.01 &mdash; 12.12", 12), ("2026/12/01~12/12", 12), ("12/01–12/13", 13)):
    html = page.replace("2026.12.01 &mdash; 12.12", span)
    assert promo["parse_page"](html, url, today) == {**expected, "end": f"2026-12-{end}"}
    assert promo["parse_page"](html, url, date(2026, 12, end))
    assert promo["parse_page"](html, url, date(2026, 12, end + 1)) is None
    assert promo["parse_page"](html, url, date(2026, 11, 30)) is None
for invalid in ("", "2026/13/01~13/12"):
    assert promo["parse_page"](page.replace("2026.12.01 &mdash; 12.12", invalid), url, today) is None
print("PASS: inclusive dates, double-12 terms, double-11 coupon, empty terms, normalization and deduplication")
print(json.dumps(expected, ensure_ascii=False))

catalog = json.loads((tools.parent / "data.json").read_text(encoding="utf-8"))
with TemporaryDirectory(dir=tools.parent) as directory:
    path = Path(directory) / "data.json"
    path.write_text(json.dumps({**catalog, "extra": True}), encoding="utf-8")
    promo["write_promos"]([expected], path)
    assert json.loads(path.read_text(encoding="utf-8")) == {**catalog, "extra": True, "promos": [expected]}
    before = path.read_bytes()
    try:
        promo["write_promos"]([{**expected, "end": "2026-11-30"}], path)
    except ValueError:
        assert path.read_bytes() == before
    else:
        raise AssertionError("Accepted invalid promotion")
    fetch = runpy.run_path(str(tools / "fetch.py"))
    fetch["write_data"]({"items": catalog["items"][:1]}, path)
    assert json.loads(path.read_text(encoding="utf-8")) == {
        **catalog, "items": catalog["items"][:1], "extra": True, "promos": [expected]
    }
print(f"PASS: promo write preserved {len(catalog['items'])} items, invalid write preserved file, fetch write preserved promos")
