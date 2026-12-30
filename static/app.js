const STATUS_LABEL = {
  lead: "潜在客户",
  following: "跟进中",
  won: "已成交",
  lost: "已流失",
};

const state = {
  view: "all",
  customers: [],
  stats: null,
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
  drawer: document.getElementById("drawer"),
  backdrop: document.getElementById("drawerBackdrop"),
  form: document.getElementById("customerForm"),
  formError: document.getElementById("formError"),
  deleteBtn: document.getElementById("deleteBtn"),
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

function today() {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${month}-${day}`;
}

function visibleCustomers() {
  const current = today();
  if (state.view === "today") {
    return state.customers.filter((item) => item.next_follow_up === current);
  }
  if (state.view === "overdue") {
    return state.customers.filter(
      (item) =>
        item.next_follow_up &&
        item.next_follow_up < current &&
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
        <td>${escapeHtml(item.next_follow_up || "—")}</td>
        <td>${escapeHtml(item.tags || "—")}</td>
        <td class="row-actions">
          <button class="ghost-btn" data-edit="${item.id}">编辑</button>
        </td>
      </tr>`;
    })
    .join("");
  els.empty.hidden = rows.length > 0;
}

function setView(view) {
  state.view = view;
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === view);
  });
  if (view === "today") {
    els.pageTitle.textContent = "今日跟进";
    els.pageHint.textContent = "下次跟进日期为今天的客户。";
  } else if (view === "overdue") {
    els.pageTitle.textContent = "逾期待跟进";
    els.pageHint.textContent = "跟进日期已过、仍处于潜在或跟进中的客户。";
  } else {
    els.pageTitle.textContent = "全部客户";
    els.pageHint.textContent = "搜索、筛选并维护客户档案。";
  }
  renderTable();
}

async function refresh() {
  const params = new URLSearchParams();
  if (els.search.value.trim()) params.set("q", els.search.value.trim());
  if (els.statusFilter.value) params.set("status", els.statusFilter.value);
  if (els.tagFilter.value.trim()) params.set("tag", els.tagFilter.value.trim());
  const [list, stats] = await Promise.all([
    api(`/api/customers?${params.toString()}`),
    api("/api/stats"),
  ]);
  state.customers = list.customers;
  state.stats = stats;
  renderStats();
  renderTable();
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
  document.getElementById("nextFollowUp").value = customer?.next_follow_up || "";
  document.getElementById("notes").value = customer?.notes || "";
  els.deleteBtn.hidden = !customer;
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

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => setView(btn.dataset.view));
});

document.getElementById("addBtn").addEventListener("click", () => openDrawer(null));
document.getElementById("closeDrawer").addEventListener("click", closeDrawer);
els.backdrop.addEventListener("click", closeDrawer);

els.rows.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-edit]");
  if (!button) return;
  const customer = await api(`/api/customers/${button.dataset.edit}`);
  openDrawer(customer);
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
  const text = await file.text();
  try {
    const result = await api("/api/import.csv", {
      method: "POST",
      headers: { "Content-Type": "text/csv; charset=utf-8" },
      body: text,
    });
    const extra = result.errors.length ? `，${result.errors.length} 行失败` : "";
    showToast(`已导入 ${result.created} 位客户${extra}`);
    await refresh();
  } catch (error) {
    showToast(error.message);
  }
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
