export function installDialogLightDismissFallback(dialog) {
  if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    const inside =
      rect.top <= event.clientY &&
      event.clientY <= rect.top + rect.height &&
      rect.left <= event.clientX &&
      event.clientX <= rect.left + rect.width;
    if (!inside) dialog.close();
  });
}

export function initThemeToggle(button) {
  const meta = document.querySelector('meta[name="color-scheme"]');
  const system = matchMedia("(prefers-color-scheme: dark)");
  function apply() {
    const dark = meta.content === "dark" || (meta.content === "light dark" && system.matches);
    document.documentElement.toggleAttribute("data-dark", dark);
    button.setAttribute("aria-pressed", dark);
  }

  button.onclick = () => {
    const target = document.documentElement.hasAttribute("data-dark") ? "light" : "dark";
    const followSystem = (target === "dark") === system.matches;
    meta.content = followSystem ? "light dark" : target;
    try {
      if (followSystem) localStorage.removeItem("color-scheme");
      else localStorage.setItem("color-scheme", target);
    } catch (_) {}
    apply();
  };

  system.addEventListener("change", apply);
  window.addEventListener("storage", event => {
    if (event.key !== "color-scheme") return;
    const value = event.newValue;
    meta.content = value === "dark" || value === "light" ? value : "light dark";
    apply();
  });
  apply();
}
