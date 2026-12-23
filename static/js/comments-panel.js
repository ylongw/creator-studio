import { $, apiJson, copyText, detectDeviceLabel, fmtTime, formatPinFull, noteTime, showToast } from "./api.js";
import { showTab } from "./assets.js";
import { icon } from "./icons.js";
import { closePinPopover, openPinPopover, setPopoverActions } from "./pin-canvas.js";

const input = $("noteInput");
const list = $("notesList");
const confirmDelete = $("deleteDialog");

function action(name, label, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.title = label;
  button.setAttribute("aria-label", label);
  button.append(icon(name));
  button.onclick = onClick;
  return button;
}

function submitShortcut(e) {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.isComposing) {
    e.preventDefault();
    e.target.form.requestSubmit();
  }
}

export class CommentsPanel {
  constructor({ reveal, onCountChange }) {
    this.reveal = reveal;
    this.onCountChange = onCountChange;
    this.drafts = new Map();
    this.pending = new Map();
    this.notes = [];
    $("pinTimeBtn").onclick = () => this.lockTime();
    $("clearDraftPinBtn").onclick = () => this.clearPin();
    $("copyNotesBtn").onclick = () => this.copyAllForAI();
    input.onfocus = () => {
      if (!this.isVideo) return;
      if (this.draft.time == null) this.draft.time = this.view.time;
      if ($("pauseOnFocus").checked) this.view.pause();
      this.syncTime();
    };
    input.oninput = () => {
      this.draft.text = input.value;
      if (this.isVideo && this.draft.time == null) this.draft.time = this.view.time;
      $("submitNoteBtn").disabled = !input.value.trim();
    };
    input.onblur = () => {
      if (!this.draft.text && !this.draft.pin) this.draft.time = null;
    };
    input.onkeydown = submitShortcut;
    $("noteForm").onsubmit = e => {
      e.preventDefault();
      if (!this.item || !input.value.trim()) return;
      const body = { text: input.value.trim(), device: detectDeviceLabel() };
      if (this.isVideo) body.time_s = this.draft.time ?? this.view.time;
      if (this.draft.pin) body.pin = this.draft.pin;
      this.save("POST", body);
    };
    setPopoverActions({
      onFocusList: id => {
        this.showNotes();
        this.highlight(id, true);
      },
      onDelete: id => this.remove(id),
    });
  }

  showNotes() {
    this.reveal();
    showTab("notes");
  }

  async select(view, project, item) {
    this.request?.abort();
    const request = new AbortController();
    this.request = request;
    this.view = view;
    this.isVideo = view.pinCanvas.isVideo;
    this.item = item;
    this.project = project;
    this.activeId = null;
    this.notes = [];
    this.draft = this.drafts.get(item?.rel) || {};
    if (item) this.drafts.set(item.rel, this.draft);
    $("pinTimeBtn").hidden = $("pauseOnFocusWrap").hidden = !this.isVideo;
    $("inspTab-qc").hidden = $("inspTab-docs").hidden = !this.isVideo;
    if (!this.isVideo) showTab("notes");
    this.render(item ? "加载中…" : "暂无批注");
    if (!item) return;
    // On returning to a file, read after any write still in flight for that file.
    await this.pending.get(item.rel)?.catch(() => {});
    if (request.signal.aborted) return;
    try {
      const result = await apiJson("/api/notes?path=" + encodeURIComponent(item.rel), { signal: request.signal });
      if (request.signal.aborted) return;
      this.applyNotes(result.notes);
    } catch (error) {
      if (!request.signal.aborted) this.render("读取失败 · " + error.message);
    }
  }

  applyNotes(notes) {
    this.notes = notes;
    if (this.item.notes_count !== notes.length) {
      this.item.notes_count = notes.length;
      this.onCountChange();
    }
    this.render();
  }

  syncTime() {
    if (this.isVideo) $("pinnedTime").textContent = fmtTime(this.draft.time ?? this.view.time);
  }

  lockTime() {
    if (!this.isVideo || !this.item) return;
    this.draft.time = this.view.time;
    if (this.draft.pin) this.renderPins();
    this.syncTime();
    this.focusInput();
  }

  focusInput() {
    this.showNotes();
    input.focus({ preventScroll: true });
    if (input.getBoundingClientRect().bottom > innerHeight) input.scrollIntoView({ block: "nearest" });
  }

  placePin(pin) {
    if (!this.item || this.pending.has(this.item.rel)) return;
    this.draft.pin = pin;
    if (this.isVideo) this.draft.time = this.view.time;
    this.updateComposer();
    this.renderPins();
    this.focusInput();
  }

  clearPin() {
    this.draft.pin = null;
    this.updateComposer();
    this.renderPins();
  }

  updateComposer() {
    const busy = this.pending.has(this.item?.rel);
    input.disabled = !this.item;
    input.readOnly = busy;
    input.value = this.draft.text || "";
    $("submitNoteBtn").disabled = busy || !input.value.trim();
    $("pinTimeBtn").disabled = busy || !this.item;
    $("clearDraftPinBtn").disabled = busy;
    const pin = this.draft.pin;
    $("clearDraftPinBtn").hidden = !pin;
    if (pin) $("draftPinText").textContent = pin.px_x + ", " + pin.px_y;
    this.syncTime();
  }

  renderPins() {
    this.view.pinCanvas.setData({
      notes: this.notes,
      draftPin: this.draft.pin,
      draftTime: this.draft.time,
      activeNoteId: this.activeId,
      currentTime: this.view.time,
    });
  }

  highlight(id, scroll) {
    this.activeId = id;
    this.view.pinCanvas.activeNoteId = id;
    this.view.pinCanvas.syncTimeVisibility(this.view.time);
    for (const row of list.children) {
      const active = row.dataset.noteId === id;
      row.classList.toggle("active-note", active);
      if (active && scroll) row.scrollIntoView({ block: "nearest" });
    }
  }

  jump(note, fromList = true) {
    this.view.focusNote(note);
    this.highlight(note.id, !fromList);
    if (!fromList || !note.pin) return;
    const entry = this.view.pinCanvas.pulsePin(note.id);
    if (entry) openPinPopover(note, entry.idx, entry.el, { showTime: this.isVideo });
  }

  render(message = "暂无批注") {
    this.updateComposer();
    this.renderPins();
    const count = this.notes.length;
    $("notesBadge").textContent = count || "";
    $("topbarNotesBadge").hidden = !count;
    $("topbarNotesBadge").textContent = count;
    $("copyNotesBtn").disabled = !count;
    list.replaceChildren();
    if (!count) {
      const empty = document.createElement("li");
      empty.className = "empty";
      empty.append(icon("comments"), message);
      list.append(empty);
    }
    this.notes.forEach((note, i) => {
      const row = document.createElement("li");
      row.className = "note-card";
      row.dataset.noteId = note.id;
      row.classList.toggle("resolved", Boolean(note.resolved));
      row.classList.toggle("active-note", note.id === this.activeId);
      const header = document.createElement("div");
      header.className = "note-head";
      const jump = document.createElement("button");
      jump.className = "note-jump-btn";
      jump.title = [note.created_at, note.device, note.pin && formatPinFull(note.pin)].filter(Boolean).join(" · ");
      jump.onclick = () => this.jump(note);
      if (note.pin) {
        const number = document.createElement("span");
        number.className = "pin-num-pill";
        number.textContent = i + 1;
        jump.append(number);
      }
      const anchor = document.createElement("code");
      if (this.isVideo) anchor.textContent = noteTime(note);
      else anchor.textContent = note.pin ? note.pin.px_x + ", " + note.pin.px_y : "整图";
      jump.append(anchor);

      const resolve = action("resolve", note.resolved ? "重新打开" : "标为已解决", () =>
        this.save("PATCH", { id: note.id, resolved: !note.resolved, expected_revision: note.revision }));
      resolve.setAttribute("aria-pressed", Boolean(note.resolved));
      const edit = action("edit", "编辑批注", () => this.edit(row, note));
      const remove = action("trash", "删除批注", () => this.remove(note.id));
      remove.className = "danger";
      header.append(jump, resolve, edit, remove);
      const text = document.createElement("p");
      text.className = "note-text";
      text.textContent = note.text;
      row.append(header, text);
      list.append(row);
    });
  }

  edit(row, note) {
    if (row.querySelector("form")) return;
    const form = document.createElement("form");
    const field = document.createElement("textarea");
    field.setAttribute("aria-label", "编辑批注");
    field.value = note.text;
    field.rows = 3;
    field.required = true;
    field.maxLength = 1500;
    const buttons = document.createElement("div");
    buttons.className = "edit-actions";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.textContent = "取消";
    const submit = document.createElement("button");
    submit.className = "primary";
    submit.textContent = "保存";
    buttons.append(cancel, submit);
    form.append(field, buttons);
    const text = row.querySelector("p");
    text.replaceWith(form);
    cancel.onclick = () => form.replaceWith(text);
    field.onkeydown = e => {
      if (e.key === "Escape") cancel.click();
      else submitShortcut(e);
    };
    form.onsubmit = e => {
      e.preventDefault();
      if (field.value.trim()) {
        this.save("PATCH", { id: note.id, text: field.value.trim(), expected_revision: note.revision });
      }
    };
    field.focus();
  }

  remove(id) {
    const note = this.notes.find(n => n.id === id);
    if (!note) return;
    $("deleteText").textContent = note.text;
    confirmDelete.returnValue = "";
    confirmDelete.onclose = () => {
      if (confirmDelete.returnValue === "delete" && this.notes.includes(note)) this.save("DELETE", { id });
    };
    confirmDelete.showModal();
  }

  async save(method, fields) {
    const item = this.item;
    const path = item.rel;
    if (this.pending.has(path)) return;
    this.request.abort();
    closePinPopover();
    const params = new URLSearchParams({ path, id: fields.id });
    const write = method === "DELETE"
      ? apiJson("/api/notes?" + params, { method })
      : apiJson("/api/notes", {
          method, headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ path, ...fields }),
        });
    this.pending.set(path, write);
    this.updateComposer();
    try {
      const result = await write;
      if (method === "POST") this.drafts.delete(path);
      if (this.item?.rel !== path) {
        item.notes_count = result.notes.length;
        this.onCountChange();
        return;
      }
      if (method === "POST") {
        this.draft = {};
        this.drafts.set(path, this.draft);
      }
      this.activeId = result.note?.id;
      this.applyNotes(result.notes);
      if (this.activeId) this.highlight(this.activeId, true);
    } catch (error) {
      if (error.status === 409) {
        showToast("批注已被其他设备更新，已自动刷新");
        if (this.item?.rel === path) {
          if (Array.isArray(error.data?.notes)) this.applyNotes(error.data.notes);
          else {
            apiJson("/api/notes?path=" + encodeURIComponent(path))
              .then(res => { if (this.item?.rel === path) this.applyNotes(res.notes); })
              .catch(() => {});
          }
        }
      } else {
        showToast("保存失败 · " + error.message);
      }
    } finally {
      this.pending.delete(path);
      if (this.item?.rel === path) this.updateComposer();
    }
  }

  copyAllForAI() {
    const item = this.item;
    const label = item.version_label || item.short_label;
    const kind = this.isVideo ? "视频审片反馈" : "封面审阅反馈";
    const size = item.width && item.height ? " · " + item.width + "×" + item.height : "";
    const header = kind + "（" + this.project.id + " / " + label + " · " + item.name + size + "）";
    const lines = this.notes.map((note, i) => {
      const tc = this.isVideo ? "[" + noteTime(note) + "]" : "";
      return [(i + 1) + ".", note.resolved ? "[已解决]" : "", tc, formatPinFull(note.pin), note.text]
        .filter(Boolean).join(" ");
    });
    copyText([header, ...lines].join("\n"), "已复制全部批注");
  }
}
