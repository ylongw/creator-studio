import { initThemeToggle, installDialogLightDismissFallback } from "./a11y.js";
import { $, apiJson, copyText, showToast } from "./api.js";
import { setAssets } from "./assets.js";
import { CommentsPanel } from "./comments-panel.js";
import { CoverStudioView } from "./cover-view.js";
import { icon, installIcons } from "./icons.js";
import { mediaURL, renderProjects, renderStrip, routeURL } from "./library.js";
import { closePinPopover, isPinPopoverOpen } from "./pin-canvas.js";
import { ScheduleStudioView } from "./schedule-view.js";
import { VideoStudioView } from "./video-view.js";

installIcons();
initThemeToggle($("themeToggleBtn"));
for (const dialog of document.querySelectorAll("dialog[closedby]")) installDialogLightDismissFallback(dialog);

const shell = $("studioShell");
const drawer = $("projectDrawer");
const narrow = matchMedia("(max-width: 1150px)");
const remembered = { video: new Map(), covers: new Map() };
let projects = [];
let info;
let project;
let selected;
let covers = false;
let mode = "video";

function showInspector(open) {
  shell.classList.toggle("right-collapsed", !open);
  $("rightRailToggle").setAttribute("aria-expanded", open);
  if (open && $("rightRail").getBoundingClientRect().top >= innerHeight) {
    $("rightRail").scrollIntoView({ block: "nearest" });
  }
}

const comments = new CommentsPanel({
  reveal: () => showInspector(true),
  onCountChange: () => {
    renderList();
    if (selected) renderStrip(files(project), selected, covers, false);
  },
});
const videoView = new VideoStudioView(comments);
const coverView = new CoverStudioView(comments);
const scheduleView = new ScheduleStudioView({
  onLedgerChange: () => renderList(),
  onOpenReview: (videoRel) => selectMedia("video", videoRel),
});

function files(group) {
  return covers ? group.covers : group.videos;
}

function renderList() {
  renderProjects(projects, covers, mode === "schedule" ? null : project, covers ? remembered.covers : remembered.video, scheduleView);
  if (mode === "schedule") scheduleView.render();
}

function syncDrawer() {
  if (!narrow.matches && drawer.open) drawer.close();
  if (!drawer.open && drawer.contains($("leftRail"))) shell.prepend($("leftRail"));
  const open = narrow.matches ? drawer.open : !shell.classList.contains("left-collapsed");
  $("leftRailToggle").setAttribute("aria-expanded", open);
}

function toggleProjects() {
  if (narrow.matches) {
    drawer.append($("leftRail"));
    drawer.showModal();
    $("leftRailList").querySelector("[aria-current]")?.scrollIntoView({ block: "nearest" });
  } else shell.classList.toggle("left-collapsed");
  syncDrawer();
}

$("leftRailToggle").onclick = toggleProjects;
$("leftRailClose").onclick = () => drawer.close();
drawer.onclose = syncDrawer;
narrow.addEventListener("change", syncDrawer);
syncDrawer();
$("rightRailToggle").onclick = () => showInspector(shell.classList.contains("right-collapsed"));
$("projectFilter").oninput = renderList;

function selectMedia(nextModeOrCovers, path, { push = true, refresh = false } = {}) {
  const nextMode = typeof nextModeOrCovers === "boolean"
    ? (nextModeOrCovers ? "covers" : "video")
    : nextModeOrCovers;
  closePinPopover();
  if (drawer.open) drawer.close();

  if (nextMode === "schedule") {
    const routeChanged = mode !== "schedule";
    mode = "schedule";
    videoView.deactivate();
    if (routeChanged) $("projectFilter").value = "";
    shell.classList.add("schedule-mode");
    const url = "/schedule";
    if (push && location.pathname + location.search !== url) history.pushState(null, "", url);
    else if (!push) history.replaceState(null, "", url);
    for (const link of document.querySelectorAll(".page-nav a")) {
      if (link.dataset.route === "schedule") link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    $("videoPage").hidden = true;
    $("coverPage").hidden = true;
    $("schedulePage").hidden = false;
    $("workspaceStatus").hidden = true;
    document.title = "发布排期 · Creator Studio";
    renderList();
    scheduleView.render();
    return;
  }

  shell.classList.remove("schedule-mode");
  const nextCovers = nextMode === "covers";
  const routeChanged = nextMode !== mode;
  mode = nextMode;
  covers = nextCovers;
  if (covers) videoView.deactivate();
  if (routeChanged) $("projectFilter").value = "";
  const source = covers ? remembered.covers : remembered.video;
  const explicit = path && projects.find(group => files(group).some(file => file.rel === path));
  const related = projects.find(group => group.id === project?.id && files(group).length);
  const group = explicit || related || projects.find(group => files(group).length);
  const list = group ? files(group) : [];
  const wanted = explicit ? path : source.get(group?.id);
  const item = list.find(file => file.rel === wanted) || list[0];
  const sameGroup = !routeChanged && group?.id === project?.id;
  project = group;
  selected = item;
  if (item) source.set(project.id, item.rel);

  const url = routeURL(item, covers);
  if (push && location.pathname + location.search !== url) history.pushState(null, "", url);
  else if (!push) history.replaceState(null, "", url);
  for (const link of document.querySelectorAll(".page-nav a")) {
    if (link.dataset.route === mode) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }

  const view = covers ? coverView : videoView;
  $("schedulePage").hidden = true;
  $("videoPage").hidden = covers || !item;
  $("coverPage").hidden = !covers || !item;
  $("workspaceStatus").hidden = Boolean(item);
  $("workspaceStatus").textContent = covers ? "暂无封面" : "暂无视频";
  document.title = (item?.name || (covers ? "封面" : "视频")) + " · Creator Studio";
  if (item) {
    const title = covers ? $("covTitle") : $("vidTitle");
    title.title = item.rel;
    title.textContent = item.name;
    const download = covers ? $("covDownloadLink") : $("vidDownloadLink");
    download.href = mediaURL(item) + "?download=1";
    download.download = item.name;
    view.select(item, sameGroup);
  } else videoView.deactivate();
  comments.select(view, group, item);
  setAssets(covers ? null : item);
  renderList();
  if (item) renderStrip(list, item, covers, !sameGroup || refresh);
  if (!$("projectFilter").value && !sameGroup && !narrow.matches) {
    $("leftRailList").querySelector("[aria-current]")?.scrollIntoView({ block: "nearest" });
  }
}

function loadLocation(refresh = false) {
  const query = new URLSearchParams(location.search);
  if (location.pathname.startsWith("/schedule")) {
    selectMedia("schedule", null, { push: false, refresh });
    return;
  }
  const showCovers = location.pathname.startsWith("/covers") || query.has("c");
  selectMedia(showCovers ? "covers" : "video", query.get(showCovers ? "c" : "v"), { push: false, refresh });
}

window.addEventListener("popstate", () => {
  for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
  loadLocation();
});
document.addEventListener("click", event => {
  const link = event.target.closest("a[data-route], a[data-rel]");
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  if (link.dataset.route) {
    const next = link.dataset.route;
    if (next !== mode) selectMedia(next);
  } else if (mode === "schedule" || link.dataset.rel !== selected?.rel) {
    selectMedia(covers ? "covers" : "video", link.dataset.rel);
  } else if (drawer.open) drawer.close();
});

$("helpBtn").onclick = () => $("helpDialog").showModal();
$("shareBtn").onclick = () => {
  if (!info) return;
  const addresses = $("addressList");
  addresses.replaceChildren();
  const rows = [];
  const currentSharePath = mode === "schedule" ? "/schedule" : routeURL(selected, covers);
  if (location.origin && location.origin !== "null") {
    rows.push({ label: location.protocol === "https:" ? "当前域名" : "当前地址", url: location.origin + currentSharePath });
  }
  const endpoints = [{ ip: info.local_hostname, kind: "bonjour" }, ...info.addresses];
  for (const address of endpoints) {
    const host = address.ip.includes(":") ? "[" + address.ip + "]" : address.ip;
    const origin = "http://" + host + ":" + info.port;
    const url = origin + currentSharePath;
    if (!rows.some(item => item.url === url)) {
      rows.push({ label: { bonjour: "Bonjour", tailscale: "Tailscale" }[address.kind] || "局域网", url });
    }
  }
  for (const item of rows) {
    const row = document.createElement("li");
    row.className = "address-row";
    const label = document.createElement("div");
    label.textContent = item.label;
    const text = document.createElement("code");
    text.textContent = decodeURI(item.url);
    const button = document.createElement("button");
    button.append(icon("copy"));
    button.title = "复制地址";
    button.setAttribute("aria-label", "复制 " + item.label + " 地址");
    button.onclick = () => copyText(item.url, "已复制访问地址");
    label.append(text);
    row.append(label, button);
    addresses.append(row);
  }
  $("shareDialog").showModal();
};

document.addEventListener("keydown", event => {
  if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
  if (document.querySelector("dialog[open]")) return;
  const key = event.key.toLowerCase();
  if (key === "escape") {
    if (isPinPopoverOpen()) closePinPopover();
    else if (videoView.pinMode) videoView.setPinMode(false);
    else if (comments.draft?.pin) comments.clearPin();
    return;
  }
  if (event.target.closest("input,textarea,select,[contenteditable]")) return;
  if (key === "[") return toggleProjects();
  if (key === "]") return $("rightRailToggle").click();
  if (key === "r") return $("refreshBtn").click();
  if (key === "?") return $("helpBtn").click();
  if (mode !== "video" || !selected) return;
  if (key === "c") videoView.setPinMode(!videoView.pinMode);
  else if (key === "m") comments.lockTime();
  else if (key === "," || key === ".") videoView.stepFrame(key === "," ? -1 : 1);
  else if (key === "arrowright" || key === "arrowleft") {
    videoView.seekDelta((key === "arrowright" ? 1 : -1) * (event.shiftKey ? 5 : 1));
  } else if (event.code === "Space" && !event.target.closest("button,a")) videoView.togglePlay();
  else return;
  event.preventDefault();
});

async function boot(refresh = false) {
  $("refreshBtn").disabled = true;
  try {
    const [network, data, ledgerData] = await Promise.all([
      apiJson("/api/info"),
      apiJson(refresh ? "/api/projects?refresh=1" : "/api/projects"),
      apiJson("/api/ledger"),
    ]);
    info = network;
    videoView.setProxyEnabled(network.proxy_enabled !== false);
    projects = data.projects;
    scheduleView.setData(ledgerData);
    loadLocation(refresh);
    if (refresh) showToast("已刷新项目");
  } catch (error) {
    if (!selected) $("workspaceStatus").textContent = "加载失败";
    showToast("加载失败 · " + error.message);
    console.error(error);
  } finally {
    $("refreshBtn").disabled = false;
  }
}

$("refreshBtn").onclick = () => boot(true);
boot();
