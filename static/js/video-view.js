import { $, apiJson, fmtTime, showToast } from "./api.js";
import { mediaURL } from "./library.js";
import { closePinPopover, PinCanvas } from "./pin-canvas.js";

function frameRate(item) {
  const [num, den = 1] = String(item.fps).split("/").map(Number);
  return num > 0 && den > 0 ? num / den : 0;
}

export class VideoStudioView {
  constructor(comments) {
    this.player = $("player");
    this.comments = comments;
    this.pinCanvas = new PinCanvas({
      stageBox: $("videoStageBox"),
      mediaEl: this.player,
      pinLayer: $("videoPinLayer"),
      isVideo: true,
      getIntrinsicSize: () => ({
        w: this.item?.width || this.player.videoWidth,
        h: this.item?.height || this.player.videoHeight,
      }),
      onPlacePin: pin => {
        this.setPinMode(false);
        comments.placePin(pin);
      },
      onSelectPin: note => comments.jump(note, false),
    });
    const player = this.player;
    player.addEventListener("loadedmetadata", () => {
      if (!this.item) return;
      $("timeDur").textContent = fmtTime(player.duration);
      player.playbackRate = Number($("speedSelect").value);
      this.pinCanvas.syncBounds();
      const resume = this.resume;
      this.resume = null;
      if (resume?.time) player.currentTime = Math.min(resume.time, player.duration);
      if (resume?.play) player.play().catch(() => this.syncPlayback());
      this.syncTime();
    });
    player.addEventListener("error", () => {
      if (this.useProxy) {
        this.useProxy = false;
        this.loadSource();
        showToast("代理不可用，已切回原画");
      } else $("videoError").hidden = false;
    });
    player.addEventListener("resize", () => this.pinCanvas.syncBounds());
    player.addEventListener("timeupdate", () => this.syncTime());
    player.addEventListener("seeked", () => this.syncTime());
    player.addEventListener("play", () => {
      closePinPopover();
      this.setPinMode(false);
      this.syncPlayback();
    });
    player.addEventListener("pause", () => this.syncPlayback());
    player.addEventListener("ratechange", () => {
      if (player.readyState && !this.resume) $("speedSelect").value = String(player.playbackRate);
    });

    $("playPauseBtn").onclick = () => this.togglePlay();
    for (const button of document.querySelectorAll("[data-seek]")) {
      button.onclick = () => this.seekDelta(Number(button.dataset.seek));
    }
    for (const button of document.querySelectorAll("[data-frame]")) {
      button.onclick = () => this.stepFrame(Number(button.dataset.frame));
    }
    $("speedSelect").onchange = e => {
      player.defaultPlaybackRate = player.playbackRate = Number(e.target.value);
    };
    $("pinModeBtn").onclick = () => this.setPinMode(!this.pinMode);
    $("showAllPinsBtn").onclick = () => {
      this.pinCanvas.showAllPins = !this.pinCanvas.showAllPins;
      $("showAllPinsBtn").setAttribute("aria-pressed", this.pinCanvas.showAllPins);
      this.pinCanvas.syncTimeVisibility(this.time);
    };
    this.proxyEnabled = true;
    $("proxyToggleBtn").onclick = () => this.toggleProxy();
  }

  setProxyEnabled(enabled) {
    this.proxyEnabled = Boolean(enabled);
    if (!this.proxyEnabled) {
      this.cancelProxy();
      this.useProxy = false;
    }
    this.updateQuality();
  }

  get time() {
    return this.resume?.time ?? this.player.currentTime;
  }

  syncTime() {
    if (!this.item) return;
    $("timeNow").textContent = fmtTime(this.time);
    this.pinCanvas.syncTimeVisibility(this.time);
    if (this.comments.view === this) this.comments.syncTime();
  }

  syncPlayback() {
    const play = this.player.paused;
    $("playPauseBtn").setAttribute("aria-label", play ? "播放" : "暂停");
    $("playPauseBtn").querySelector("[data-icon=play]").hidden = !play;
    $("playPauseBtn").querySelector("[data-icon=pause]").hidden = play;
  }

  togglePlay() {
    if (this.player.paused) {
      this.setPinMode(false);
      this.player.play().catch(error => {
        if (error.name !== "AbortError") showToast("无法播放视频");
      });
    } else this.player.pause();
  }

  seekDelta(delta) {
    const time = Math.max(0, Math.min(this.player.duration || this.item.duration_s || Infinity, this.time + delta));
    if (this.resume) this.resume.time = time;
    else this.player.currentTime = time;
    this.syncTime();
  }

  async stepFrame(dir) {
    this.pause();
    const item = this.item;
    // The scanner can return a new file before ffprobe finishes in the background.
    if (!frameRate(item)) {
      try {
        const { projects } = await apiJson("/api/projects");
        if (item !== this.item || this.comments.view !== this) return;
        const latest = projects.flatMap(group => group.videos).find(file => file.rel === item.rel);
        if (latest?.fps) {
          item.fps = latest.fps;
          this.renderSpec(item);
        }
      } catch (error) {
        showToast("读取帧率失败 · " + error.message);
        return;
      }
    }
    const fps = frameRate(item);
    if (fps) this.seekDelta(dir / fps);
    else showToast("尚未取得视频帧率");
  }

  pause() {
    if (this.resume) this.resume.play = false;
    this.player.pause();
  }

  focusNote(note) {
    this.pause();
    this.seekDelta((Number(note.time_s) || 0) - this.time);
  }

  setPinMode(enabled) {
    if (enabled) this.pause();
    this.pinMode = enabled;
    // Expose the entire paused frame, including pixels underneath the native controls.
    this.player.controls = !enabled;
    this.pinCanvas.setArmed(enabled);
    $("pinModeBtn").setAttribute("aria-pressed", enabled);
    this.pinCanvas.syncBounds();
  }

  deactivate() {
    this.pause();
    this.setPinMode(false);
    this.cancelProxy();
  }

  select(item, preserveTime) {
    const changed = item.rel !== this.item?.rel || item.mtime !== this.item?.mtime;
    this.item = item;
    this.renderSpec(item);
    if (changed) {
      this.cancelProxy();
      this.setPinMode(false);
      this.useProxy = Boolean(this.useProxy && item.proxy_ready);
      this.loadSource(preserveTime);
    }
    this.pinCanvas.syncBounds();
  }

  renderSpec(item) {
    const fps = frameRate(item);
    $("vidSpecText").textContent = [
      item.width && item.height ? item.width + " × " + item.height : "",
      fps ? Number(fps.toFixed(2)) + " fps" : "",
      item.size_mib ? item.size_mib + " MiB" : "",
      item.loudness,
    ].filter(Boolean).join(" · ");
  }

  loadSource(preserveTime = true) {
    this.resume = {
      time: preserveTime ? this.time : 0,
      play: preserveTime && (this.resume?.play ?? !this.player.paused),
    };
    this.player.src = mediaURL(this.item) + (this.useProxy ? "?proxy=1" : "");
    $("videoError").hidden = true;
    $("timeDur").textContent = fmtTime(this.item.duration_s);
    this.syncPlayback();
    this.syncTime();
    this.updateQuality();
  }

  updateQuality() {
    const btn = $("proxyToggleBtn");
    btn.hidden = !this.proxyEnabled;
    btn.setAttribute("aria-pressed", Boolean(this.useProxy));
    btn.disabled = !this.proxyEnabled || Boolean(this.proxyRequest);
    $("qualityLabel").textContent = this.proxyRequest ? "转码中…" : this.useProxy ? "1080p" : "原画";
  }

  cancelProxy() {
    clearTimeout(this.proxyTimer);
    this.proxyRequest?.abort();
    this.proxyRequest = null;
    this.updateQuality();
  }

  toggleProxy() {
    if (!this.proxyEnabled) return;
    if (this.useProxy) {
      this.useProxy = false;
      this.loadSource();
      return;
    }
    this.proxyRequest = new AbortController();
    this.updateQuality();
    this.requestProxy(this.proxyRequest.signal, true);
  }

  async requestProxy(signal, start = false) {
    const path = this.item.rel;
    try {
      const status = start
        ? await apiJson("/api/proxy", {
            signal, method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path }),
          })
        : await apiJson("/api/proxy?path=" + encodeURIComponent(path), { signal });
      if (signal.aborted) return;
      if (status.status === "running" || status.status === "queued") {
        this.proxyTimer = setTimeout(() => this.requestProxy(signal), 1500);
        return;
      }
      if (status.status !== "ready") throw new Error(status.error || "代理不可用");
      this.proxyRequest = null;
      this.useProxy = this.item.proxy_ready = true;
      this.loadSource();
    } catch (error) {
      if (signal.aborted) return;
      this.cancelProxy();
      showToast("转码失败 · " + error.message);
    }
  }
}
