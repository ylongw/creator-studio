import { $, copyText, showToast } from "./api.js";
import { mediaURL } from "./library.js";
import { closePinPopover, PinCanvas } from "./pin-canvas.js";

export class CoverStudioView {
  constructor(comments) {
    this.image = $("coverImg");
    this.viewport = $("coverScrollViewport");
    this.pinCanvas = new PinCanvas({
      stageBox: $("coverStageBox"),
      mediaEl: this.image,
      pinLayer: $("coverPinLayer"),
      getIntrinsicSize: () => ({
        w: this.image.naturalWidth,
        h: this.image.naturalHeight,
      }),
      onPlacePin: pin => comments.placePin(pin),
      onSelectPin: note => comments.jump(note, false),
    });
    this.image.onload = () => {
      this.setZoom("fit");
      this.pinCanvas.setArmed(true);
    };
    this.image.onerror = () => showToast("无法加载封面");
    this.viewport.addEventListener("scroll", () => this.pinCanvas.syncBounds(), { passive: true });
    for (const button of document.querySelectorAll("[data-zoom]")) {
      button.onclick = () => this.setZoom(button.dataset.zoom);
    }
    $("covCopyLinkBtn").onclick = () => copyText(location.href, "已复制封面链接");
  }

  setZoom(mode) {
    closePinPopover();
    for (const button of document.querySelectorAll("[data-zoom]")) {
      button.setAttribute("aria-pressed", button.dataset.zoom === mode);
    }
    const factor = Number(mode);
    const img = this.image;
    const view = this.viewport;
    const old = img.getBoundingClientRect();
    const rect = view.getBoundingClientRect();
    const centerX = (rect.left + view.clientWidth / 2 - old.left) / old.width;
    const centerY = (rect.top + view.clientHeight / 2 - old.top) / old.height;
    $("coverStageBox").classList.toggle("zoom-active", Boolean(factor));
    img.style.width = factor ? Math.round(img.naturalWidth * factor) + "px" : "";
    img.style.height = factor ? Math.round(img.naturalHeight * factor) + "px" : "";
    view.scrollLeft = factor ? img.offsetLeft + img.width * centerX - view.clientWidth / 2 : 0;
    view.scrollTop = factor ? img.offsetTop + img.height * centerY - view.clientHeight / 2 : 0;
    this.pinCanvas.syncBounds();
  }

  focusNote(note) {
    if (!note.pin) return;
    const view = this.viewport;
    const img = this.image;
    view.scrollLeft = img.offsetLeft + img.width * note.pin.x_pct / 100 - view.clientWidth / 2;
    view.scrollTop = img.offsetTop + img.height * note.pin.y_pct / 100 - view.clientHeight / 2;
  }

  select(item) {
    const changed = this.item?.rel !== item.rel || this.item?.mtime !== item.mtime;
    this.item = item;
    $("covSpecText").textContent = [
      item.width && item.height ? item.width + " × " + item.height : "",
      item.aspect,
      item.size_kib ? item.size_kib + " KiB" : "",
    ].filter(Boolean).join(" · ");
    if (changed) {
      this.pinCanvas.setArmed(false);
      this.image.alt = item.name;
      this.image.src = mediaURL(item);
    }
    this.pinCanvas.syncBounds();
  }
}
