"use strict";

const search = document.querySelector("#search");
const sort = document.querySelector("#sort");
const status = document.querySelector("#status");
const products = document.querySelector("#products");
const updated = document.querySelector("#updated");
const tabs = document.querySelectorAll(".tabs button");
const money = new Intl.NumberFormat("zh-TW", { style: "currency", currency: "TWD", maximumFractionDigits: 2 });
const state = { type: "car", series: "", source: "" };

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

function discount(item) {
  const percent = (item.orig - item.price) / item.orig * 100;
  const whole = Math.floor(percent);
  // Match Python's round() for percentages exactly halfway between integers.
  return percent - whole === 0.5 && whole % 2 === 0 ? whole : Math.round(percent);
}

function card(item) {
  const link = node("a", "", "card");
  link.href = safeUrl(item.url);
  link.target = "_blank";
  link.rel = "noopener";
  const image = node("img");
  image.alt = "";
  image.loading = "lazy";
  const imageUrl = safeUrl(item.img);
  if (imageUrl) image.src = imageUrl;
  const body = node("div", "", "card-body");
  const prices = node("p", "", "prices");
  prices.append(node("strong", money.format(item.price)), node("del", money.format(item.orig)));
  body.append(node("h2", item.name), node("p", `${item.series} · ${item.source}`, "meta"), prices);
  link.append(image, node("span", `-${discount(item)}%`, "discount"), body);
  return link;
}

async function load() {
  const response = await fetch("data.json", { cache: "no-cache" });
  if (!response.ok) throw new Error(response.status);
  const data = await response.json();
  const items = data.items.filter(item => safeUrl(item.url));
  updated.textContent = `最後更新：${data.updated}`;
  if (!items.some(item => item.type === state.type) && items.some(item => item.type === "train")) {
    state.type = "train";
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
      });
      return button;
    }));
  }

  function renderResults() {
    const query = search.value.normalize("NFKC").trim().toLowerCase();
    const visible = items.filter(item => item.type === state.type
      && (!state.series || item.series === state.series)
      && (!state.source || item.source === state.source)
      && item.name.normalize("NFKC").toLowerCase().includes(query));
    const comparators = {
      discount: (a, b) => discount(b) - discount(a),
      asc: (a, b) => a.price - b.price,
      desc: (a, b) => b.price - a.price
    };
    visible.sort(comparators[sort.value]);
    status.textContent = visible.length ? `共 ${visible.length} 件商品` : "找不到符合條件的商品";
    products.replaceChildren(...visible.map(card));
  }

  function renderTab() {
    const itemsForType = items.filter(item => item.type === state.type);
    for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.type === state.type));
    chips("series", itemsForType);
    chips("source", itemsForType);
    renderResults();
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => {
      if (state.type === tab.dataset.type) return;
      state.type = tab.dataset.type;
      state.series = "";
      renderTab();
    });
  }
  search.addEventListener("input", renderResults);
  sort.addEventListener("change", renderResults);
  renderTab();
}

load().catch(() => {
  updated.textContent = "最後更新：無法取得";
  status.textContent = "無法載入商品資料，請重新整理。";
});
