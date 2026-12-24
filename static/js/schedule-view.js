import { $, apiJson, showToast } from "./api.js";
import { icon } from "./icons.js";
import { mediaURL, routeURL } from "./library.js";

const STATUS_META = {
  todo: { label: "未上传", short: "未传", tone: "todo" },
  draft: { label: "草稿箱", short: "草稿", tone: "draft" },
  scheduled: { label: "已定时", short: "定时", tone: "scheduled" },
  published: { label: "已发布", short: "已发", tone: "published" },
  skipped: { label: "不发", short: "不发", tone: "skipped" },
};

const PLATFORM_NAMES = {
  douyin: "抖音",
  bilibili: "B 站",
};

function fmtShortTime(iso) {
  if (!iso) return "";
  const clean = String(iso).trim().replace("T", " ");
  // Turn "2026-12-25 18:30" into "12-25 18:30", or "2026-12-23" into "12-23"
  return clean.replace(/^\d{4}-/, "");
}

function platformPillText(entry) {
  const st = entry?.status || "todo";
  const meta = STATUS_META[st] || STATUS_META.todo;
  if (st === "scheduled" && entry?.scheduled_at) {
    return `${meta.short} ${fmtShortTime(entry.scheduled_at)}`;
  }
  if (st === "published" && entry?.published_at) {
    return `${meta.short} ${fmtShortTime(entry.published_at)}`;
  }
  return meta.label;
}

export function createMiniLedgerBadges(ledgerItem) {
  if (!ledgerItem?.platforms) return null;
  const wrap = document.createElement("span");
  wrap.className = "rail-ledger";
  for (const [key, shortName] of [["douyin", "抖"], ["bilibili", "B"]]) {
    const p = ledgerItem.platforms[key] || { status: "todo" };
    const st = p.status || "todo";
    const meta = STATUS_META[st] || STATUS_META.todo;
    const chip = document.createElement("span");
    chip.className = `mini-plat tone-${meta.tone}`;
    chip.textContent = `${shortName}·${meta.short}`;
    chip.title = `${PLATFORM_NAMES[key]}：${platformPillText(p)}`;
    wrap.append(chip);
  }
  return wrap;
}

export class ScheduleStudioView {
  constructor({ onLedgerChange, onOpenReview }) {
    this.onLedgerChange = onLedgerChange;
    this.onOpenReview = onOpenReview;
    this.items = [];
    this.summary = null;
    this.itemMap = new Map();
    this.filter = "all";
    this.editingItem = null;
    this.submitting = false;

    this._bindControls();
  }

  _bindControls() {
    for (const btn of document.querySelectorAll("[data-sched-filter]")) {
      btn.addEventListener("click", () => {
        this.filter = btn.dataset.schedFilter;
        for (const b of document.querySelectorAll("[data-sched-filter]")) {
          b.setAttribute("aria-pressed", String(b === btn));
        }
        this.render();
      });
    }

    $("addLedgerBtn")?.addEventListener("click", () => this.openDialog(null));

    const form = $("ledgerForm");
    if (!form) return;

    for (const plat of ["douyin", "bilibili"]) {
      for (const radio of form.querySelectorAll(`input[name="${plat}_status"]`)) {
        radio.addEventListener("change", () => this._syncTimeFieldVisibility(plat));
      }
      const fillBtn = $(`${plat}NextSlotBtn`);
      fillBtn?.addEventListener("click", () => {
        const slot = this.summary?.next_slots?.[plat] || this.summary?.next_slots?.both || "";
        if (!slot) return;
        const schedRadio = form.querySelector(`input[name="${plat}_status"][value="scheduled"]`);
        if (schedRadio) schedRadio.checked = true;
        this._syncTimeFieldVisibility(plat);
        const dtInput = $(`${plat}ScheduledAt`);
        if (dtInput) {
          dtInput.value = slot.slice(0, 16);
          dtInput.setCustomValidity("");
          dtInput.removeAttribute("aria-invalid");
        }
      });

      const dtInput = $(`${plat}ScheduledAt`);
      dtInput?.addEventListener("input", () => {
        dtInput.setCustomValidity("");
        dtInput.removeAttribute("aria-invalid");
      });
      dtInput?.addEventListener("blur", () => this._validatePlatformTime(plat));
    }

    const idInput = $("ledgerProjectId");
    idInput?.addEventListener("input", () => {
      idInput.setCustomValidity("");
      idInput.removeAttribute("aria-invalid");
    });

    $("ledgerDeleteBtn")?.addEventListener("click", async () => {
      if (!this.editingItem || this.submitting) return;
      this.submitting = true;
      $("ledgerDeleteBtn").disabled = true;
      try {
        const q = new URLSearchParams({ id: this.editingItem.id });
        const data = await apiJson(`/api/ledger?${q}`, { method: "DELETE" });
        this.setData(data);
        $("ledgerDialog").close();
        showToast("已移除台账记录");
        this.onLedgerChange?.();
      } catch (err) {
        showToast("移除失败 · " + err.message);
      } finally {
        this.submitting = false;
        $("ledgerDeleteBtn").disabled = false;
      }
    });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (this.submitting) return;

      const pid = idInput.value.trim();
      if (!pid || /[\/\\]/.test(pid)) {
        idInput.setCustomValidity("请输入合法的项目标识（不含斜杠）");
        idInput.setAttribute("aria-invalid", "true");
        idInput.reportValidity();
        idInput.focus();
        return;
      }

      for (const plat of ["douyin", "bilibili"]) {
        if (!this._validatePlatformTime(plat)) {
          const dtInput = $(`${plat}ScheduledAt`);
          dtInput?.reportValidity();
          dtInput?.focus();
          return;
        }
      }

      const payload = {
        id: pid,
        title: $("ledgerProjectTitle").value.trim(),
        note: $("ledgerNote").value.trim(),
        platforms: {},
      };
      if (this.editingItem?.persisted && this.editingItem?.revision) {
        payload.expected_revision = this.editingItem.revision;
      }

      for (const plat of ["douyin", "bilibili"]) {
        const st = form.querySelector(`input[name="${plat}_status"]:checked`)?.value || "todo";
        const entry = { status: st };
        if (st === "scheduled") {
          entry.scheduled_at = $(`${plat}ScheduledAt`).value.trim();
        } else if (st === "published") {
          entry.published_at = $(`${plat}PublishedAt`).value.trim();
        }
        payload.platforms[plat] = entry;
      }

      const submitBtn = $("ledgerSaveBtn");
      this.submitting = true;
      submitBtn.disabled = true;
      try {
        const data = await apiJson("/api/ledger", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        this.setData(data);
        $("ledgerDialog").close();
        showToast("已保存排期状态");
        this.onLedgerChange?.();
      } catch (err) {
        if (err.status === 409) {
          showToast("台账已在其他设备更新，正在刷新");
          const fresh = await apiJson("/api/ledger").catch(() => null);
          if (fresh) {
            this.setData(fresh);
            this.onLedgerChange?.();
          }
          $("ledgerDialog").close();
        } else {
          showToast("保存失败 · " + err.message);
        }
      } finally {
        this.submitting = false;
        submitBtn.disabled = false;
      }
    });
  }

  _validatePlatformTime(plat) {
    const form = $("ledgerForm");
    const st = form.querySelector(`input[name="${plat}_status"]:checked`)?.value || "todo";
    const dtInput = $(`${plat}ScheduledAt`);
    if (!dtInput) return true;
    if (st === "scheduled" && !dtInput.value.trim()) {
      dtInput.setCustomValidity(`请选择${PLATFORM_NAMES[plat]}定时发布时间`);
      dtInput.setAttribute("aria-invalid", "true");
      return false;
    }
    dtInput.setCustomValidity("");
    dtInput.removeAttribute("aria-invalid");
    return true;
  }

  _syncTimeFieldVisibility(plat) {
    const form = $("ledgerForm");
    const st = form.querySelector(`input[name="${plat}_status"]:checked`)?.value || "todo";
    const schedGroup = $(`${plat}SchedWrap`);
    const pubGroup = $(`${plat}PubWrap`);
    if (schedGroup) schedGroup.hidden = st !== "scheduled";
    if (pubGroup) pubGroup.hidden = st !== "published";
    if (st !== "scheduled") {
      const dtInput = $(`${plat}ScheduledAt`);
      if (dtInput) {
        dtInput.setCustomValidity("");
        dtInput.removeAttribute("aria-invalid");
      }
    }
  }

  setData(data) {
    this.items = Array.isArray(data?.items) ? data.items : [];
    this.summary = data?.summary || null;
    this.itemMap.clear();
    for (const item of this.items) {
      this.itemMap.set(item.id, item);
    }
    this.render();
  }

  getItem(projectId) {
    return this.itemMap.get(projectId) || null;
  }

  openDialog(item, focusPlatform = "") {
    this.editingItem = item;
    const dlg = $("ledgerDialog");
    const form = $("ledgerForm");
    const idInput = $("ledgerProjectId");
    const titleInput = $("ledgerProjectTitle");
    const noteInput = $("ledgerNote");
    const delBtn = $("ledgerDeleteBtn");

    $("ledgerDialogTitle").textContent = item ? "编辑发布状态" : "登记视频项目";
    idInput.value = item ? item.id : "";
    idInput.readOnly = Boolean(item);
    idInput.setCustomValidity("");
    idInput.removeAttribute("aria-invalid");
    titleInput.value = item ? item.title : "";
    noteInput.value = item ? (item.note || "") : "";
    if (delBtn) delBtn.hidden = !(item && item.persisted && !item.in_review);

    const today = this.summary?.today || new Date().toISOString().slice(0, 10);

    for (const plat of ["douyin", "bilibili"]) {
      const pEntry = item?.platforms?.[plat] || { status: "todo", scheduled_at: "", published_at: "" };
      const st = pEntry.status || "todo";
      const radio = form.querySelector(`input[name="${plat}_status"][value="${st}"]`)
        || form.querySelector(`input[name="${plat}_status"][value="todo"]`);
      if (radio) radio.checked = true;

      const slot = this.summary?.next_slots?.[plat] || "";
      const schedInput = $(`${plat}ScheduledAt`);
      const pubInput = $(`${plat}PublishedAt`);
      const slotBtn = $(`${plat}NextSlotBtn`);

      if (schedInput) {
        schedInput.value = (pEntry.scheduled_at || slot || "").slice(0, 16);
        schedInput.setCustomValidity("");
        schedInput.removeAttribute("aria-invalid");
      }
      if (pubInput) {
        pubInput.value = (pEntry.published_at || today).slice(0, 10);
      }
      if (slotBtn) {
        slotBtn.hidden = !slot;
        slotBtn.textContent = slot ? `推荐空档 ${fmtShortTime(slot)}` : "推荐空档";
      }
      this._syncTimeFieldVisibility(plat);
    }

    dlg.showModal();
    if (!item) {
      idInput.focus();
    } else if (focusPlatform) {
      form.querySelector(`input[name="${focusPlatform}_status"]:checked`)?.focus();
    }
  }

  render() {
    const tbody = $("scheduleTableBody");
    const spec = $("scheduleSpecText");
    const alertBox = $("scheduleCollisionBar");
    if (!tbody || !spec) return;

    const sum = this.summary;
    if (sum) {
      const dyNext = fmtShortTime(sum.next_slots?.douyin || "");
      const blNext = fmtShortTime(sum.next_slots?.bilibili || "");
      const dyPub = sum.counts?.douyin?.published || 0;
      const blPub = sum.counts?.bilibili?.published || 0;
      spec.textContent =
        `${sum.total_projects} 项 · 待推进 ${sum.pending_projects}` +
        (dyNext || blNext ? ` · 下一空档 抖 ${dyNext || "-"} / B ${blNext || "-"}` : "");

      const cols = sum.collisions || [];
      if (alertBox) {
        if (cols.length) {
          alertBox.hidden = false;
          alertBox.replaceChildren(
            icon("alert"),
            " 同日多条：" +
              cols.map(c => `${PLATFORM_NAMES[c.platform] || c.platform} ${c.date} (${c.count})`).join(" · ")
          );
        } else {
          alertBox.hidden = true;
          alertBox.replaceChildren();
        }
      }
    }

    const query = ($("projectFilter")?.value || "").trim().toLowerCase();
    const filtered = this.items.filter((item) => {
      if (query) {
        const hay = `${item.id} ${item.title} ${item.note || ""}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      const dySt = item.platforms?.douyin?.status || "todo";
      const blSt = item.platforms?.bilibili?.status || "todo";
      if (this.filter === "pending") {
        return ["todo", "draft", "scheduled"].includes(dySt) || ["todo", "draft", "scheduled"].includes(blSt);
      }
      if (this.filter === "published") {
        return (dySt === "published" || dySt === "skipped") && (blSt === "published" || blSt === "skipped");
      }
      return true;
    });

    const rows = [];
    for (const item of filtered) {
      const tr = document.createElement("tr");

      // Column 1: Sticky row header <th scope="row">
      const th = document.createElement("th");
      th.scope = "row";
      const projCell = document.createElement("div");
      projCell.className = "sched-proj";

      const thumb = document.createElement("span");
      thumb.className = "sched-thumb";
      if (item.cover_rel) {
        const img = new Image();
        img.alt = "";
        img.loading = "lazy";
        img.decoding = "async";
        img.src = mediaURL({ rel: item.cover_rel });
        thumb.append(img);
      } else {
        thumb.append(icon("video"));
      }

      const textWrap = document.createElement("div");
      textWrap.className = "sched-proj-text";
      const titleRow = document.createElement("div");
      titleRow.className = "sched-proj-title";
      if (item.in_review && item.video_rel) {
        const link = document.createElement("a");
        link.href = routeURL({ rel: item.video_rel }, false);
        link.className = "sched-review-link";
        link.textContent = item.title;
        link.onclick = (e) => {
          if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
          e.preventDefault();
          this.onOpenReview?.(item.video_rel);
        };
        titleRow.append(link);
      } else {
        const strong = document.createElement("strong");
        strong.textContent = item.title;
        titleRow.append(strong);
      }

      const subRow = document.createElement("code");
      subRow.className = "sched-proj-id";
      subRow.textContent = item.id;
      textWrap.append(titleRow, subRow);
      projCell.append(thumb, textWrap);
      th.append(projCell);

      // Column 2: Douyin status pill button
      const tdDy = document.createElement("td");
      tdDy.append(this._createStatusButton(item, "douyin"));

      // Column 3: Bilibili status pill button
      const tdBl = document.createElement("td");
      tdBl.append(this._createStatusButton(item, "bilibili"));

      // Column 4: Note + Edit action
      const tdNote = document.createElement("td");
      const noteCell = document.createElement("div");
      noteCell.className = "sched-note-cell";
      const noteSpan = document.createElement("span");
      noteSpan.className = "sched-note-text";
      noteSpan.textContent = item.note || "—";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "sched-edit-btn";
      editBtn.title = "编辑排期与备注";
      editBtn.setAttribute("aria-label", `编辑 ${item.title} 排期`);
      editBtn.append(icon("edit"));
      editBtn.onclick = () => this.openDialog(item);
      noteCell.append(noteSpan, editBtn);
      tdNote.append(noteCell);

      tr.append(th, tdDy, tdBl, tdNote);
      rows.push(tr);
    }

    tbody.replaceChildren(...rows);
    $("scheduleEmpty").hidden = rows.length > 0;
  }

  _createStatusButton(item, plat) {
    const entry = item.platforms?.[plat] || { status: "todo" };
    const st = entry.status || "todo";
    const meta = STATUS_META[st] || STATUS_META.todo;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `status-pill tone-${meta.tone}`;
    btn.textContent = platformPillText(entry);
    btn.setAttribute("aria-label", `${item.title} · ${PLATFORM_NAMES[plat]}：${btn.textContent}（点击修改）`);
    btn.onclick = () => this.openDialog(item, plat);
    return btn;
  }
}
