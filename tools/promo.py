"""Refresh current funbox campaigns from the shop sitemap."""
from datetime import date, datetime
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
import re
import runpy
import sys
import unicodedata
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree

# Isolated mode excludes the script directory from the import path.
catalog = runpy.run_path(str(Path(__file__).with_name("fetch.py")))
SHOP = "https://shop.funbox.com.tw/"
KEYWORDS = ("購物節", "限時", "優惠", "活動", "週年慶", "雙11", "雙12", "年終", "慶", "折")
MAX_REQUESTS = 30
DATE_RANGE = re.compile(
    r"(?<![\d/.])(?:(\d{4})[./])?(\d{1,2})[./](\d{1,2})"
    r"\s*[-—–~～至]\s*(?:(\d{4})[./])?(\d{1,2})[./](\d{1,2})(?![\d/.])"
)
AMOUNT = r"[0-9]+(?:,[0-9]{3})*"
TERM = re.compile(
    rf"滿\s*(?:NT\s*\$\s*)?(?P<minimum>{AMOUNT})\s*(?:元\s*)?"
    rf"(?:全館\s*(?P<rate>[0-9]+(?:\.[0-9]+)?)\s*折"
    rf"|現折\s*(?P<discount>{AMOUNT})\s*元"
    r"[^。!?;|滿]{0,24}?(?:優惠代碼|折扣碼)\s*:?\s*(?P<code>[A-Za-z0-9]+)"
    r"|贈(?:送)?\s*(?P<gift>[\w -]{1,16}?)\s*一\s*[隻份個]"
    rf"|,?\s*加碼送\s*(?P<coupon>{AMOUNT})\s*元\s*優惠券)"
)
NOTE = re.compile(r"※[^\n。!?;]*")


class PageText(HTMLParser):
    blocks = {"p", "br", "li", "div", "section", "h1", "h2", "h3", "h4", "tr", "td", "hr"}
    excluded = {"script", "style", "header", "footer", "nav", "noscript", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = []
        self.text = []
        self.main = []
        self.in_main = False
        self.in_title = False
        self.skipped = []

    def append(self, value):
        self.text.append(value)
        if self.in_main:
            self.main.append(value)

    def handle_starttag(self, tag, attrs):
        if tag in self.excluded:
            self.skipped.append(tag)
        if self.skipped:
            return
        if tag == "title":
            self.in_title = True
        elif tag == "main":
            self.in_main = True
        elif tag in self.blocks:
            self.append("\n")

    def handle_endtag(self, tag):
        if self.skipped:
            if tag == self.skipped[-1]:
                self.skipped.pop()
            return
        if tag == "title":
            self.in_title = False
        elif tag == "main":
            self.in_main = False
        elif tag in self.blocks:
            self.append("\n")

    def handle_data(self, data):
        if self.skipped:
            return
        if self.in_title:
            self.title.append(data)
        else:
            self.append(data.strip("\r\n") if data.strip() else " ")


def active_period(text, today):
    for match in DATE_RANGE.finditer(unicodedata.normalize("NFKC", text)):
        year, month, day, end_year, end_month, end_day = match.groups()
        try:
            start = date(int(year or today.year), int(month), int(day))
            end = date(int(end_year or start.year), int(end_month), int(end_day))
            if year and not end_year and end.month < start.month:
                end = end.replace(year=start.year + 1)
        except ValueError:
            continue
        if start <= today <= end:
            return start.isoformat(), end.isoformat()
    return None


def extract_lines(text):
    text = NOTE.sub("。", unicodedata.normalize("NFKC", text))
    text = " ".join(text.split())
    lines = []
    for match in TERM.finditer(text):
        minimum, rate, discount, code, gift, coupon = match.groups()
        minimum = f"{int(minimum.replace(',', '')):,}"
        if rate:
            benefit = f"全館 {rate} 折"
        elif discount:
            benefit = f"現折 {int(discount.replace(',', '')):,} 元（碼 {code}）"
        elif gift:
            benefit = f"送{gift.strip()}"
        else:
            benefit = f"，加碼送 {int(coupon.replace(',', '')):,} 元優惠券"
        line = f"滿 {minimum} 元{benefit}"
        if len(line) <= 40 and line not in lines:
            lines.append(line)
        if len(lines) == 6:
            break
    return lines


def parse_page(html, url, today):
    page = PageText()
    page.feed(html)
    page.close()
    title = " ".join("".join(page.title).split())
    text = "".join(page.main or page.text).strip()
    if not title and not text:
        raise ValueError("頁面缺少標題與內文")
    period = active_period(text, today)
    if period is None:
        return None
    lines = extract_lines(text)
    if not lines:
        return None
    return {
        "source": "funbox", "title": title or unquote(urlsplit(url).path.rsplit("/", 1)[-1]),
        "lines": lines, "start": period[0], "end": period[1], "url": url,
    }


def write_promos(promos, path=None):
    for promo in promos:
        if (promo["source"] != "funbox" or not isinstance(promo["title"], str)
                or not promo["title"].strip() or not isinstance(promo["url"], str)
                or not promo["url"].startswith(SHOP) or not isinstance(promo["lines"], list)
                or not 1 <= len(promo["lines"]) <= 6
                or any(not isinstance(line, str) or not 0 < len(line) <= 40 for line in promo["lines"])):
            raise ValueError("活動欄位格式錯誤")
        start, end = (date.fromisoformat(promo[key]) for key in ("start", "end"))
        if start > end:
            raise ValueError("活動日期順序錯誤")
    catalog["write_data"]({"promos": promos}, path)


def candidate_urls(xml):
    root = ElementTree.fromstring(xml)
    locations = root.findall("{*}url/{*}loc")
    if root.tag.rsplit("}", 1)[-1] != "urlset" or not locations:
        raise ValueError("sitemap 缺少網址清單")
    urls = []
    for loc in locations:
        url = (loc.text or "").strip()
        if url.startswith(SHOP + "pages/") and any(word in unquote(url) for word in KEYWORDS):
            urls.append(quote(url, safe=":/%?=&+"))
    return sorted(dict.fromkeys(urls), key=lambda url: "雙12" not in unquote(url))


def main():
    client = catalog["Client"]()
    today = datetime.now(catalog["TAIPEI"]).date()
    promos = []
    pages = 0
    url = SHOP + "sitemap.xml"
    try:
        with client.open(url) as response:
            urls = candidate_urls(response.read())
        for url in urls[:MAX_REQUESTS - 1]:
            with client.open(url) as response:
                html = response.read().decode(response.headers.get_content_charset() or "utf-8")
            pages += 1
            promo = parse_page(html, url, today)
            if promo:
                promos.append(promo)
            else:
                print(f"略過（無進行中日期區間或可用條文）：{unquote(url)}")
        write_promos(promos)
    except (OSError, ValueError, LookupError, HTTPException, ElementTree.ParseError) as error:
        print(f"funbox：{unquote(url)}：{error}；已取得 {pages} 頁，保留既有活動", file=sys.stderr)
        return 1
    print(f"funbox：已取得 {pages} 頁（候選 {len(urls)} 頁），進行中活動 {len(promos)} 則")
    print(json.dumps(promos, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
