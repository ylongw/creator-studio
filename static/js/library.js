import { $, encodeRelPath } from "./api.js";
import { icon } from "./icons.js";
import { createMiniLedgerBadges } from "./schedule-view.js";

export function mediaURL(item) {
  return "/media/" + encodeRelPath(item.rel);
}

export function routeURL(item, covers) {
  const route = covers ? "/covers" : "/";
  return item ? route + (covers ? "?c=" : "?v=") + encodeURIComponent(item.rel) : route;
}

function projectTitle(project) {
  return project.id.replace(/^\d{4}-\d\d(?:-\d\d)?[_ ]/, "").replace(/[-_]+/g, " ");
}

function resolution(item) {
  if (!item.width || !item.height) return "";
  const shortSide = Math.min(item.width, item.height);
  return shortSide === 2160 ? "4K" : shortSide + "p";
}

function aspect(item) {
  const { width, height } = item;
  if (!width || !height) return "";
  for (const [w, h] of [[16, 9], [9, 16], [3, 4], [4, 3], [1, 1]]) {
    if (width * h === height * w) return w + ":" + h;
  }
  return width + "×" + height;
}

// Add only the information needed to tell siblings apart. The path is always the identity.
export function versionLabels(items) {
  const labels = items.map(item => item.version_label || item.short_label || item.name);
  const fields = [
    item => (item.name.match(/(?:^|[_-])(v\d+)(?=[_.-])/i)?.[1] || "").toUpperCase(),
    aspect,
    resolution,
    item => item.name.match(/审阅|抖音|终版|母带|代理/)?.[0],
    item => item.name.split(".").pop().toUpperCase(),
  ];
  for (const field of fields) {
    const values = items.map(field);
    const previous = labels.slice();
    items.forEach((_, i) => {
      const value = values[i];
      if (!value || previous[i].includes(value)) return;
      if (previous.some((label, j) => label === previous[i] && values[j] !== value)) {
        labels[i] += " " + value;
      }
    });
  }
  return labels.map((label, i) => {
    const same = labels.filter(other => other === label);
    if (same.length === 1) return label;
    const position = labels.slice(0, i + 1).filter(other => other === label).length;
    return label + " · " + position;
  });
}

function addCount(el, count) {
  el.querySelector(".note-count")?.remove();
  if (!count) return;
  const badge = document.createElement("span");
  badge.className = "note-count";
  badge.append(icon("comments"), " " + count);
  badge.title = count + " 条批注";
  el.append(badge);
}

function thumbnail(cover) {
  const img = new Image();
  img.alt = "";
  img.loading = "lazy";
  img.decoding = "async";
  img.src = mediaURL(cover);
  return img;
}

export function renderProjects(projects, covers, current, remembered, ledgerView = null) {
  const list = $("leftRailList");
  const query = $("projectFilter").value.trim().toLowerCase();
  const entries = [];
  for (const project of projects) {
    const files = covers ? project.covers : project.videos;
    if (!files.length) continue;
    const labels = versionLabels(files);
    const match = files.filter((item, index) =>
      [project.id, projectTitle(project), item.name, labels[index]].some(s => s.toLowerCase().includes(query))
    );
    if (!match.length) continue;
    const target = match.find(item => item.rel === remembered.get(project.id)) || match[0];
    const row = document.createElement("a");
    row.className = "project";
    row.dataset.rel = target.rel;
    row.href = routeURL(target, covers);
    row.title = project.id;
    if (project.id === current?.id) row.setAttribute("aria-current", "true");

    const art = document.createElement("span");
    art.className = "project-thumb";
    const cover = project.covers.find(item => item.aspect === "4:3") || project.covers[0];
    art.append(cover ? thumbnail(cover) : icon("video"));

    const details = document.createElement("span");
    details.className = "project-copy";
    const title = document.createElement("strong");
    title.textContent = projectTitle(project);
    const meta = document.createElement("span");
    meta.className = "project-meta";
    meta.textContent = files.length + (covers ? " 张封面" : " 个版本");
    addCount(meta, files.reduce((sum, file) => sum + (file.notes_count || 0), 0));
    details.append(title, meta);
    const ledgerBadges = ledgerView?.getItem(project.id) && createMiniLedgerBadges(ledgerView.getItem(project.id));
    if (ledgerBadges) details.append(ledgerBadges);
    row.append(art, details);
    entries.push(row);
  }
  $("projectCount").textContent = entries.length;
  if (!entries.length) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = query ? "没有匹配的项目" : "暂无项目";
    entries.push(empty);
  }
  list.replaceChildren(...entries);
}

// Decode just the visible previews, one at a time. Release the decoder and
// network stream as soon as a small still has been drawn.
function drawPreview(target, signal) {
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "metadata";
  return new Promise(resolve => {
    const timer = setTimeout(finish, 8000);
    function finish() {
      clearTimeout(timer);
      signal.removeEventListener("abort", finish);
      video.onloadedmetadata = video.onseeked = video.onerror = null;
      video.removeAttribute("src");
      video.load();
      resolve();
    }
    signal.addEventListener("abort", finish);
    video.onerror = finish;
    video.onloadedmetadata = () => {
      // A poster at time zero can still yield a transparent canvas in Chrome.
      if (!Number.isFinite(video.duration) || video.duration <= 0) return finish();
      video.currentTime = Math.min(0.25, video.duration / 2);
    };
    video.onseeked = () => {
      if (!video.videoWidth || !video.videoHeight) return finish();
      const still = document.createElement("canvas");
      still.width = 320;
      still.height = 180;
      const ctx = still.getContext("2d");
      const scale = Math.min(still.width / video.videoWidth, still.height / video.videoHeight);
      const width = video.videoWidth * scale;
      const height = video.videoHeight * scale;
      ctx.drawImage(video, (still.width - width) / 2, (still.height - height) / 2, width, height);
      target.replaceChildren(still);
      finish();
    };
    video.src = target.dataset.src;
  });
}

let previews;
function loadPreviews(strip) {
  const controller = new AbortController();
  previews = controller;
  const queue = new Set();
  let running = false;
  const observer = new IntersectionObserver(async entries => {
    for (const entry of entries) {
      if (entry.isIntersecting) queue.add(entry.target);
      else queue.delete(entry.target);
    }
    if (running) return;
    running = true;
    for (const el of queue) {
      if (controller.signal.aborted) break;
      queue.delete(el);
      observer.unobserve(el);
      await drawPreview(el, controller.signal);
    }
    running = false;
  }, { root: strip });
  controller.signal.addEventListener("abort", () => observer.disconnect());
  for (const frame of strip.querySelectorAll(".preview")) observer.observe(frame);
}

export function renderStrip(items, current, covers, rebuild) {
  const strip = covers ? $("covQuickPills") : $("vidVersionPills");
  const labels = versionLabels(items);
  if (rebuild) {
    previews?.abort();
    strip.replaceChildren();
  }
  items.forEach((item, i) => {
    let link = strip.children[i];
    if (!link) {
      link = document.createElement("a");
      link.className = "variant";
      link.href = routeURL(item, covers);
      link.dataset.rel = item.rel;
      link.title = [item.name, item.width && item.height && item.width + "×" + item.height,
        covers ? "" : "保持时间切换版本"].filter(Boolean).join(" · ");
      const frame = document.createElement("span");
      frame.className = "preview";
      if (covers) frame.append(thumbnail(item));
      else {
        frame.dataset.src = mediaURL(item);
        frame.append(icon("video"));
      }
      const caption = document.createElement("span");
      caption.className = "variant-label";
      const label = document.createElement("span");
      label.textContent = labels[i];
      caption.append(label);
      link.append(frame, caption);
      strip.append(link);
    }
    addCount(link.lastElementChild, item.notes_count);
    if (item.rel === current.rel) link.setAttribute("aria-current", "true");
    else link.removeAttribute("aria-current");
  });
  if (rebuild && !covers) loadPreviews(strip);
  const active = strip.querySelector("[aria-current]");
  const offset = active.getBoundingClientRect().left - strip.getBoundingClientRect().left;
  if (offset < 0 || offset + active.offsetWidth > strip.clientWidth) {
    strip.scrollLeft += offset - (strip.clientWidth - active.offsetWidth) / 2;
  }
}
