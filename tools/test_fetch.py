"""Offline self-test, including when Python runs in isolated mode."""
import runpy
from pathlib import Path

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
