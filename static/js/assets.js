import { $, apiJson, copyText } from "./api.js";
import { mediaURL } from "./library.js";

const lightbox = $("lightboxDialog");
const image = $("lightboxImg");
let sheets = [];
let position = 0;
let documentRequest;

function showSheet(index) {
  position = index;
  const sheet = sheets[position];
  image.classList.remove("zoom");
  image.src = mediaURL(sheet);
  image.alt = sheet.name;
  $("lightboxTitle").textContent = sheet.name;
  $("qcPosition").textContent = (index + 1) + " / " + sheets.length;
  $("qcPrev").disabled = index === 0;
  $("qcNext").disabled = index === sheets.length - 1;
  if (!lightbox.open) lightbox.showModal();
}

$("qcPrev").onclick = () => showSheet(position - 1);
$("qcNext").onclick = () => showSheet(position + 1);
lightbox.onkeydown = e => {
  if (e.key === "ArrowLeft") $("qcPrev").click();
  if (e.key === "ArrowRight") $("qcNext").click();
};
image.onclick = () => image.classList.toggle("zoom");

function renderGallery() {
  const gallery = $("qcGallery");
  gallery.replaceChildren();
  if (!sheets.length) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "暂无质检图";
    gallery.append(empty);
  }
  sheets.forEach((sheet, i) => {
    const button = document.createElement("button");
    button.className = "qc-card";
    button.title = sheet.name;
    const thumb = new Image();
    thumb.alt = "";
    thumb.loading = "lazy";
    thumb.decoding = "async";
    thumb.src = mediaURL(sheet);
    const label = document.createElement("span");
    label.textContent = sheet.name;
    button.append(thumb, label);
    button.onclick = () => showSheet(i);
    gallery.append(button);
  });
  gallery.scrollTop = 0;
}

const picker = $("docSelect");
const content = $("docContent");
async function readDocument() {
  documentRequest?.abort();
  const request = new AbortController();
  documentRequest = request;
  $("copyDocBtn").disabled = $("expandDocBtn").disabled = true;
  content.textContent = "加载中…";
  try {
    const data = await apiJson("/api/doc?path=" + encodeURIComponent(picker.value), { signal: request.signal });
    if (request.signal.aborted) return;
    content.textContent = data.content;
    content.scrollTop = 0;
    $("copyDocBtn").disabled = $("expandDocBtn").disabled = false;
  } catch (error) {
    if (!request.signal.aborted) content.textContent = "读取失败 · " + error.message;
  }
}

picker.onchange = readDocument;
$("copyDocBtn").onclick = () => copyText(content.textContent, "已复制文档");
$("expandDocBtn").onclick = () => {
  $("docTitle").textContent = picker.selectedOptions[0].textContent;
  $("docFull").textContent = content.textContent;
  $("docDialog").showModal();
  $("docFull").scrollTop = 0;
};

export function setAssets(item) {
  documentRequest?.abort();
  sheets = item?.qc_images || [];
  renderGallery();
  const docs = Object.entries(item?.docs || {});
  const previous = picker.selectedOptions[0]?.textContent;
  picker.replaceChildren(...docs.map(([name, path]) => new Option(name, path, false, name === previous)));
  picker.parentElement.hidden = !docs.length;
  content.textContent = docs.length ? "" : "暂无项目文档";
  if (!$("inspPanel-docs").hidden && docs.length) readDocument();
}

const tabs = Array.from(document.querySelectorAll("[data-insp]"));
export function showTab(name) {
  for (const tab of tabs) {
    const active = tab.dataset.insp === name;
    tab.setAttribute("aria-selected", active);
    tab.tabIndex = active ? 0 : -1;
    $(tab.getAttribute("aria-controls")).hidden = !active;
  }
  if (name === "docs" && picker.value && !content.textContent) readDocument();
}

for (const tab of tabs) {
  tab.onclick = () => showTab(tab.dataset.insp);
  tab.onkeydown = e => {
    const available = tabs.filter(el => !el.hidden);
    const index = available.indexOf(tab);
    const to = {
      ArrowLeft: (index + available.length - 1) % available.length,
      ArrowRight: (index + 1) % available.length,
      Home: 0,
      End: available.length - 1,
    }[e.key];
    if (to == null) return;
    e.preventDefault();
    available[to].focus();
    available[to].click();
  };
}
