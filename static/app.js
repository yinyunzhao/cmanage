const STATUS_LABEL = {
  lead: "潜在客户",
  following: "跟进中",
  won: "已成交",
  lost: "已流失",
};

const ACTION_LABEL = {
  新增客户: "新增客户",
  更新客户: "更新客户",
  删除客户: "删除客户",
  导入客户: "导入客户",
  导出客户: "导出客户",
  新增跟进记录: "新增跟进记录",
  生成联系清单: "生成联系清单",
  复制联系信息: "复制联系信息",
};

const state = {
  view: "all",
  customers: [],
  stats: null,
  contacts: [],
  logs: [],
};

const els = {
  pageTitle: document.getElementById("pageTitle"),
  pageHint: document.getElementById("pageHint"),
  stats: document.getElementById("stats"),
  sideStats: document.getElementById("sideStats"),
  rows: document.getElementById("customerRows"),
  empty: document.getElementById("emptyState"),
  search: document.getElementById("searchInput"),
  statusFilter: document.getElementById("statusFilter"),
  tagFilter: document.getElementById("tagFilter"),
  filters: document.getElementById("filters"),
  customerPanel: document.getElementById("customerPanel"),
  contactPanel: document.getElementById("contactPanel"),
  logPanel: document.getElementById("logPanel"),
  drawer: document.getElementById("drawer"),
  backdrop: document.getElementById("drawerBackdrop"),
  form: document.getElementById("customerForm"),
  formError: document.getElementById("formError"),
  deleteBtn: document.getElementById("deleteBtn"),
  followBox: document.getElementById("followBox"),
  followList: document.getElementById("followList"),
  toast: document.getElementById("toast"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function showToast(message) {
  els.toast.hidden = false;
  els.toast.textContent = message;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => {
    els.toast.hidden = true;
  }, 2400);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const isJson = (response.headers.get("content-type") || "").includes("application/json");
  const payload = isJson ? await response.json() : null;
  if (!response.ok) {
    throw new Error((payload && payload.error) || "请求失败");
  }
  return payload;
}

function formatTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value).replace("T", " ");
  const pad = (num) => String(num).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function today() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

function nowStamp() {
  const now = new Date();
  const hours = String(now.getHours()).padStart(2, "0");
  const minutes = String(now.getMinutes()).padStart(2, "0");
  return `${today()}T${hours}:${minutes}`;
}

function followDate(value) {
  return (value || "").slice(0, 10);
}

function isOverdue(value) {
  if (!value) return false;
  if (value.length === 10) return value < today();
  return value < nowStamp();
}

function filterParams() {
  const params = new URLSearchParams();
  if (els.search.value.trim()) params.set("q", els.search.value.trim());
  if (els.statusFilter.value) params.set("status", els.statusFilter.value);
  if (els.tagFilter.value.trim()) params.set("tag", els.tagFilter.value.trim());
  return params;
}

function visibleCustomers() {
  const current = today();
  if (state.view === "today") {
    return state.customers.filter((item) => followDate(item.next_follow_up) === current);
  }
  if (state.view === "overdue") {
    return state.customers.filter(
      (item) =>
        isOverdue(item.next_follow_up) &&
        (item.status === "lead" || item.status === "following")
    );
  }
  return state.customers;
}

function renderStats() {
  const stats = state.stats || {
    total: 0, lead: 0, following: 0, won: 0, lost: 0, due_today: 0, overdue: 0,
  };
  els.stats.innerHTML = [
    ["全部客户", stats.total],
    ["跟进中", stats.following],
    ["今日跟进", stats.due_today],
    ["逾期待跟进", stats.overdue],
  ]
    .map(
      ([label, value]) =>
        `<article class="stat-card"><span>${label}</span><strong>${value}</strong></article>`
    )
    .join("");
  els.sideStats.innerHTML = [
    ["潜在客户", stats.lead],
    ["已成交", stats.won],
    ["已流失", stats.lost],
  ]
    .map(
      ([label, value]) =>
        `<div class="side-stat"><span>${label}</span><strong>${value}</strong></div>`
    )
    .join("");
}

function renderTable() {
  const rows = visibleCustomers();
  els.rows.innerHTML = rows
    .map((item) => {
      const contact = [item.phone, item.wechat, item.email].filter(Boolean).join(" · ") || "未填写";
      return `<tr>
        <td>
          <div class="customer-name">${escapeHtml(item.name)}</div>
          <div class="sub">${escapeHtml(item.title || "未填写职位")}</div>
        </td>
        <td>${escapeHtml(contact)}</td>
        <td>${escapeHtml(item.company || "—")}</td>
        <td><span class="badge ${escapeHtml(item.status)}">${STATUS_LABEL[item.status] || item.status}</span></td>
        <td>${escapeHtml((item.next_follow_up || "—").replace("T", " "))}</td>
        <td>${escapeHtml(item.tags || "—")}</td>
        <td class="row-actions">
          <button class="ghost-btn" data-copy="${item.id}">复制信息</button>
          <button class="ghost-btn" data-edit="${item.id}">编辑</button>
        </td>
      </tr>`;
    })
    .join("");
  els.empty.hidden = rows.length > 0;
}

function renderContacts() {
  if (!state.contacts.length) {
    els.contactPanel.innerHTML = `<div class="empty">当前筛选结果里没有可生成的联系清单。</div>`;
    return;
  }
  els.contactPanel.innerHTML = state.contacts
    .map(
      (item) => `<article class="contact-card">
        <header>
          <strong>${escapeHtml(item.name)}</strong>
          <button class="ghost-btn" data-copy-contact="${item.id}">复制信息</button>
        </header>
        <p class="sub">备注：${escapeHtml(item.notes || "无")}</p>
        <label>建议联系话术
          <textarea data-script="${item.id}" rows="3">${escapeHtml(item.script)}</textarea>
        </label>
      </article>`
    )
    .join("");
}

function renderLogs() {
  if (!state.logs.length) {
    els.logPanel.innerHTML = `<div class="empty">还没有操作日志。</div>`;
    return;
  }
  els.logPanel.innerHTML = state.logs
    .map(
      (item) => `<article class="log-item">
        <strong>${escapeHtml(ACTION_LABEL[item.action] || item.action)}</strong>
        <span>${escapeHtml(item.detail || "")}</span>
        <time>${escapeHtml(formatTime(item.created_at))}</time>
      </article>`
    )
    .join("");
}

function setView(view) {
  state.view = view;
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  const showCustomers = view === "all" || view === "today" || view === "overdue";
  els.customerPanel.hidden = !showCustomers;
  els.contactPanel.hidden = view !== "contacts";
  els.logPanel.hidden = view !== "logs";
  els.filters.hidden = view === "logs";
  if (view === "today") {
    els.pageTitle.textContent = "今日跟进";
    els.pageHint.textContent = "下次跟进日期为今天的客户。";
  } else if (view === "overdue") {
    els.pageTitle.textContent = "逾期待跟进";
    els.pageHint.textContent = "跟进时间已过、仍处于潜在或跟进中的客户。";
  } else if (view === "contacts") {
    els.pageTitle.textContent = "联系清单";
    els.pageHint.textContent = "根据当前筛选结果生成姓名、备注和建议话术。复制后请手动联系。";
  } else if (view === "logs") {
    els.pageTitle.textContent = "操作日志";
    els.pageHint.textContent = "记录本机上的新增、导入、导出、复制和跟进操作。";
  } else {
    els.pageTitle.textContent = "全部客户";
    els.pageHint.textContent = "搜索、筛选并维护客户档案。";
  }
  refresh().catch((error) => showToast(error.message));
}

async function refresh() {
  const params = filterParams();
  const stats = await api("/api/stats");
  state.stats = stats;
  renderStats();
  if (state.view === "logs") {
    const payload = await api("/api/logs");
    state.logs = payload.logs;
    renderLogs();
    return;
  }
  if (state.view === "contacts") {
    const payload = await api(`/api/contact-list?${params.toString()}`);
    state.contacts = payload.items;
    renderContacts();
    return;
  }
  const list = await api(`/api/customers?${params.toString()}`);
  state.customers = list.customers;
  renderTable();
}

function toDateTimeLocal(value) {
  if (!value) return "";
  if (value.length === 10) return `${value}T09:00`;
  return value.slice(0, 16);
}

function renderFollowUps(items) {
  if (!items.length) {
    els.followList.innerHTML = `<p class="sub">还没有跟进记录。</p>`;
    return;
  }
  els.followList.innerHTML = items
    .map(
      (item) => `<article class="follow-item">
        <p>${escapeHtml(item.content)}</p>
        <time>${escapeHtml(formatTime(item.created_at))}</time>
      </article>`
    )
    .join("");
}

function openDrawer(customer) {
  els.form.reset();
  els.formError.hidden = true;
  document.getElementById("drawerTitle").textContent = customer ? "编辑客户" : "新增客户";
  document.getElementById("customerId").value = customer ? customer.id : "";
  document.getElementById("name").value = customer?.name || "";
  document.getElementById("phone").value = customer?.phone || "";
  document.getElementById("wechat").value = customer?.wechat || "";
  document.getElementById("email").value = customer?.email || "";
  document.getElementById("company").value = customer?.company || "";
  document.getElementById("title").value = customer?.title || "";
  document.getElementById("address").value = customer?.address || "";
  document.getElementById("status").value = customer?.status || "lead";
  document.getElementById("source").value = customer?.source || "manual";
  document.getElementById("tags").value = customer?.tags || "";
  document.getElementById("nextFollowUp").value = toDateTimeLocal(customer?.next_follow_up || "");
  document.getElementById("notes").value = customer?.notes || "";
  document.getElementById("followContent").value = "";
  els.deleteBtn.hidden = !customer;
  els.followBox.hidden = !customer;
  if (customer) renderFollowUps(customer.follow_ups || []);
  els.drawer.hidden = false;
  els.backdrop.hidden = false;
  document.getElementById("name").focus();
}

function closeDrawer() {
  els.drawer.hidden = true;
  els.backdrop.hidden = true;
}

function formPayload() {
  return {
    name: document.getElementById("name").value,
    phone: document.getElementById("phone").value,
    wechat: document.getElementById("wechat").value,
    email: document.getElementById("email").value,
    company: document.getElementById("company").value,
    title: document.getElementById("title").value,
    address: document.getElementById("address").value,
    status: document.getElementById("status").value,
    source: document.getElementById("source").value,
    tags: document.getElementById("tags").value,
    next_follow_up: document.getElementById("nextFollowUp").value,
    notes: document.getElementById("notes").value,
  };
}

async function copyText(text, name) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (error) {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  await api("/api/copy-log", { method: "POST", body: JSON.stringify({ name }) });
  showToast("已复制，请手动到微信或其他通讯工具中使用");
}

function customerCopyText(customer) {
  const scriptNode = document.querySelector(`[data-script="${customer.id}"]`);
  const script = scriptNode ? scriptNode.value : "";
  return [
    `姓名：${customer.name || ""}`,
    `电话：${customer.phone || "未填写"}`,
    `微信：${customer.wechat || "未填写"}`,
    `备注：${customer.notes || "无"}`,
    script ? `建议话术：${script}` : "",
  ]
    .filter(Boolean)
    .join("\n");
}

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => setView(btn.dataset.view));
});

document.getElementById("addBtn").addEventListener("click", () => openDrawer(null));
document.getElementById("closeDrawer").addEventListener("click", closeDrawer);
els.backdrop.addEventListener("click", closeDrawer);

els.rows.addEventListener("click", async (event) => {
  const copyBtn = event.target.closest("[data-copy]");
  if (copyBtn) {
    const customer = await api(`/api/customers/${copyBtn.dataset.copy}`);
    await copyText(customerCopyText(customer), customer.name);
    return;
  }
  const button = event.target.closest("[data-edit]");
  if (!button) return;
  const customer = await api(`/api/customers/${button.dataset.edit}`);
  openDrawer(customer);
});

els.contactPanel.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy-contact]");
  if (!button) return;
  const item = state.contacts.find((entry) => String(entry.id) === button.dataset.copyContact);
  if (!item) return;
  const scriptNode = document.querySelector(`[data-script="${item.id}"]`);
  const script = scriptNode ? scriptNode.value : item.script;
  const text = [
    `姓名：${item.name || ""}`,
    `电话：${item.phone || "未填写"}`,
    `微信：${item.wechat || "未填写"}`,
    `备注：${item.notes || "无"}`,
    `建议话术：${script}`,
  ].join("\n");
  await copyText(text, item.name);
});

els.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  els.formError.hidden = true;
  const id = document.getElementById("customerId").value;
  try {
    if (id) {
      await api(`/api/customers/${id}`, { method: "PUT", body: JSON.stringify(formPayload()) });
      showToast("客户资料已更新");
    } else {
      await api("/api/customers", { method: "POST", body: JSON.stringify(formPayload()) });
      showToast("客户已新增");
    }
    closeDrawer();
    await refresh();
  } catch (error) {
    els.formError.hidden = false;
    els.formError.textContent = error.message;
  }
});

document.getElementById("addFollowBtn").addEventListener("click", async () => {
  const id = document.getElementById("customerId").value;
  const content = document.getElementById("followContent").value;
  if (!id) return;
  try {
    await api(`/api/customers/${id}/follow-ups`, {
      method: "POST",
      body: JSON.stringify({ content }),
    });
    document.getElementById("followContent").value = "";
    const customer = await api(`/api/customers/${id}`);
    renderFollowUps(customer.follow_ups || []);
    showToast("跟进记录已保存");
  } catch (error) {
    els.formError.hidden = false;
    els.formError.textContent = error.message;
  }
});

els.deleteBtn.addEventListener("click", async () => {
  const id = document.getElementById("customerId").value;
  if (!id || !confirm("确定删除这位客户吗？")) return;
  await api(`/api/customers/${id}`, { method: "DELETE" });
  closeDrawer();
  showToast("客户已删除");
  await refresh();
});

document.getElementById("importFile").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file) return;
  try {
    const buffer = await file.arrayBuffer();
    const result = await api(`/api/import?filename=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: buffer,
    });
    const extra = result.errors.length ? `，${result.errors.length} 行失败` : "";
    showToast(`已导入 ${result.created} 位客户${extra}`);
    await refresh();
  } catch (error) {
    showToast(error.message);
  }
});

document.getElementById("exportBtn").addEventListener("click", () => {
  const params = filterParams();
  showToast("正在导出当前筛选结果");
  window.location.href = `/api/export.csv?${params.toString()}`;
});

let searchTimer;
function scheduleRefresh() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    refresh().catch((error) => showToast(error.message));
  }, 180);
}

els.search.addEventListener("input", scheduleRefresh);
els.statusFilter.addEventListener("change", () => refresh().catch((error) => showToast(error.message)));
els.tagFilter.addEventListener("input", scheduleRefresh);

refresh().catch((error) => showToast(error.message));
