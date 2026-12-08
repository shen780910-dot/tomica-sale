"use strict";

const search = document.querySelector("#search");
const clearSearch = document.querySelector("#clear-search");
const sort = document.querySelector("#sort");
const status = document.querySelector("#status");
const products = document.querySelector("#products");
const updated = document.querySelector("#updated");
const promotion = document.querySelector("#promotion");
const tabs = document.querySelectorAll(".segments button");
const money = value => `NT$${value.toLocaleString("zh-TW", { maximumFractionDigits: 0 })}`;
const state = { type: "car", series: "", source: "" };
const typeName = { car: "汽車", train: "火車" };
let items = [];
let promos = [];
let loaded = false;

function node(tag, text = "", className = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  element.className = className;
  return element;
}

function safeUrl(value) {
  try {
    const url = new URL(value);
    return ["https:", "http:"].includes(url.protocol) ? url.href : "";
  } catch {
    return "";
  }
}

function externalLink(url, text, className = "") {
  const link = node("a", text, className);
  link.href = safeUrl(url);
  link.target = "_blank";
  link.rel = "noopener";
  return link;
}

function action(text, handler) {
  const button = node("button", text, "action");
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

function discount(item) {
  const percent = (item.orig - item.price) / item.orig * 100;
  const whole = Math.floor(percent);
  // Match Python's round() for percentages exactly halfway between integers.
  return percent - whole === 0.5 && whole % 2 === 0 ? whole : Math.round(percent);
}

function card(item) {
  const link = externalLink(item.url, "", "card");
  const media = node("div", "", "card-media");
  const image = node("img");
  image.alt = "";
  image.loading = "lazy";
  const imageUrl = safeUrl(item.img);
  if (imageUrl) {
    image.addEventListener("error", () => image.remove(), { once: true });
    image.src = imageUrl;
    media.append(image);
  }
  const body = node("div", "", "card-body");
  const prices = node("p", "", "prices");
  const price = node("strong");
  const original = node("del");
  const isCoupang = item.source === "酷澎";
  price.append(node("span", "特價 ", "visually-hidden"),
    node("span", isCoupang ? `NT$${item.price.toLocaleString("zh-TW")}` : money(item.price)));
  if (!isCoupang) original.append(node("span", "原價 ", "visually-hidden"));
  original.append(node("span", money(item.orig)));
  const listPrice = isCoupang ? node("small", "funbox定價 ") : original;
  if (isCoupang) listPrice.append(original);
  prices.append(price, listPrice, node("span", `-${discount(item)}%`, "discount"));
  const name = node("h2", item.name);
  name.title = item.name;
  body.append(prices, name, node("p", `${item.series} · ${item.source}`, "meta"));
  link.append(media, body, node("span", "另開新分頁", "visually-hidden"));
  return link;
}

function taipeiParts(date) {
  const format = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23"
  });
  return Object.fromEntries(format.formatToParts(date).map(({ type, value }) => [type, value]));
}

function renderUpdated(stamp) {
  const date = new Date(stamp);
  if (!Number.isFinite(date.getTime())) {
    updated.textContent = "更新時間無法取得";
    return;
  }
  const { month, day, hour, minute } = taipeiParts(date);
  const time = node("time", `${Number(month)}/${Number(day)} ${hour}:${minute} 更新`);
  time.dateTime = stamp;
  updated.replaceChildren(time);
  if (Date.now() - date.getTime() > 48 * 60 * 60 * 1000) {
    updated.append(node("span", "資料可能已過期", "stale"));
  }
}

function promotionHeading(promo, compact, secondary = false) {
  const heading = node("div", "", secondary ? "promo-heading promo-secondary" : "promo-heading");
  const title = node(secondary ? "span" : "strong", promo.title);
  if (compact) title.title = promo.title;
  const shortDate = value => value.slice(5).replace("-", "/");
  const link = externalLink(promo.url, "活動頁 →");
  link.setAttribute("aria-label", "活動頁（另開新分頁）");
  heading.append(title, node("span", `${shortDate(promo.start)}–${shortDate(promo.end)}`), link);
  return heading;
}

function renderPromotion() {
  const { year, month, day } = taipeiParts(new Date());
  const today = `${year}-${month}-${day}`;
  const [promo, secondary] = promos.filter(p => p && p.source === "funbox"
      && typeof p.title === "string" && Array.isArray(p.lines) && p.lines.length > 0
      && /^\d{4}-\d{2}-\d{2}$/.test(p.start) && /^\d{4}-\d{2}-\d{2}$/.test(p.end)
      && p.start <= today && today <= p.end
      && safeUrl(p.url).startsWith("https://shop.funbox.com.tw/"))
    .sort((a, b) => b.lines.length - a.lines.length || b.end.localeCompare(a.end));
  promotion.replaceChildren();
  if (!promo) return;
  const compact = state.source === "PChome" || state.source === "酷澎";
  const banner = node("aside", "", compact ? "promo promo-compact" : "promo");
  banner.setAttribute("role", "region");
  banner.setAttribute("aria-label", "funbox 活動");
  banner.append(promotionHeading(promo, compact));
  if (!compact) {
    const terms = promo.lines.slice(0, 2).join("；");
    if (terms) banner.append(node("p", terms));
    banner.append(node("p", "折扣於結帳時計算，不含在卡片價格內"));
    if (secondary) banner.append(promotionHeading(secondary, false, true));
  }
  promotion.append(banner);
}

function chips(field, itemsForType) {
  const container = document.getElementById(field);
  const values = [...new Set(itemsForType.map(item => item[field]))].sort((a, b) => a.localeCompare(b, "zh-TW"));
  if (!values.includes(state[field])) state[field] = "";
  container.replaceChildren(...["", ...values].map(value => {
    const button = node("button", value || "全部");
    button.type = "button";
    button.setAttribute("aria-pressed", String(value === state[field]));
    button.addEventListener("click", () => {
      state[field] = value;
      for (const chip of container.children) chip.setAttribute("aria-pressed", String(chip === button));
      renderResults();
      if (field === "source") renderPromotion();
    });
    return button;
  }));
}

function switchType(type) {
  if (!loaded || type === state.type) return;
  state.type = type;
  state.series = "";
  renderTab();
}

function renderEmpty(query, matching) {
  const empty = node("div", "", "notice");
  const other = state.type === "car" ? "train" : "car";
  const count = query ? matching.filter(item => item.type === other).length : 0;
  if (count) {
    empty.append(node("p", `${typeName[state.type]}分頁沒有『${search.value.trim()}』，另一分頁有 ${count} 筆 →`));
    empty.append(action(`看${typeName[other]}`, () => {
      state.source = "";
      switchType(other);
      document.querySelector(`.segments [data-type="${other}"]`).focus();
    }));
  } else {
    empty.append(node("p", "找不到符合搜尋與篩選條件的商品。"));
  }
  empty.append(action("清除搜尋與篩選", () => {
    search.value = "";
    state.series = "";
    state.source = "";
    renderTab();
    search.focus();
  }));
  products.replaceChildren(empty);
}

function renderResults() {
  clearSearch.hidden = !search.value;
  if (!loaded) return;
  const query = search.value.normalize("NFKC").trim().toLowerCase();
  const matching = items.filter(item => item.name.normalize("NFKC").toLowerCase().includes(query));
  const visible = matching.filter(item => item.type === state.type
    && (!state.series || item.series === state.series)
    && (!state.source || item.source === state.source));
  const comparators = {
    discount: (a, b) => discount(b) - discount(a),
    asc: (a, b) => a.price - b.price,
    desc: (a, b) => b.price - a.price
  };
  visible.sort(comparators[sort.value]);
  status.textContent = `共 ${visible.length} 件商品`;
  if (visible.length) products.replaceChildren(...visible.map(card));
  else renderEmpty(query, matching);
}

function renderTab() {
  const itemsForType = items.filter(item => item.type === state.type);
  for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.type === state.type));
  chips("series", itemsForType);
  chips("source", itemsForType);
  renderPromotion();
  renderResults();
}

async function load(restoreFocus = false) {
  loaded = false;
  status.textContent = "載入商品中…";
  updated.textContent = "更新時間載入中";
  products.replaceChildren();
  try {
    const response = await fetch("data.json", { cache: "no-cache" });
    if (!response.ok) throw new Error(response.status);
    const data = await response.json();
    items = data.items.filter(item => safeUrl(item.url));
    promos = Array.isArray(data.promos) ? data.promos : [];
    renderUpdated(data.updated);
    if (!items.some(item => item.type === state.type) && items.some(item => item.type === "train")) {
      state.type = "train";
    }
    loaded = true;
    renderTab();
    if (restoreFocus) search.focus();
  } catch {
    loaded = false;
    updated.textContent = "更新時間無法取得";
    status.textContent = "無法載入商品資料";
    const error = node("div", "", "notice notice-error");
    const retry = action("重新載入", () => load(true));
    error.append(node("p", "商品資料載入失敗，請重試。"), retry);
    products.replaceChildren(error);
    if (restoreFocus) retry.focus();
  }
}

for (const tab of tabs) tab.addEventListener("click", () => switchType(tab.dataset.type));
search.addEventListener("input", renderResults);
sort.addEventListener("change", renderResults);
clearSearch.addEventListener("click", () => {
  search.value = "";
  renderResults();
  search.focus();
});
load();
