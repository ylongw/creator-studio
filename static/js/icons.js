// One line weight and view box for static and dynamically created controls.
const paths = {
  left: "M9 4v16 M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z",
  right: "M15 4v16 M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z",
  video: "M4 5h16a1.5 1.5 0 0 1 1.5 1.5v11A1.5 1.5 0 0 1 20 19H4a1.5 1.5 0 0 1-1.5-1.5v-11A1.5 1.5 0 0 1 4 5ZM10 9l5 3-5 3Z",
  image: "M6 3h12q3 0 3 3v12q0 3-3 3H6q-3 0-3-3V6q0-3 3-3ZM3 17l5-5 4 4 5-6 4 5M10 8a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0Z",
  devices: "M11 16H4q-2 0-2-2V6q0-2 2-2h14q2 0 2 2M10 16v4m-4 0h6m4-11h5q1 0 1 1v10q0 1-1 1h-5q-1 0-1-1V10q0-1 1-1Zm2 9.5h1",
  keyboard: "M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2ZM6 9h.1m3.9 0h.1m3.9 0h.1m3.9 0h.1M6 12h.1m3.9 0h.1m3.9 0h.1m3.9 0h.1M8 15.5h8",
  moon: "M20.9 13.1A9 9 0 0 1 10.9 3 9 9 0 1 0 20.9 13.1Z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19m0-14-1.5 1.5m-11 11L5 19",
  refresh: "M20 9a8.5 8.5 0 1 0-.5 7M20 4v5h-5",
  search: "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0ZM15.5 15.5 21 21",
  close: "M6 6l12 12M18 6 6 18",
  swap: "M3 8h17l-4-4M21 16H4l4 4",
  download: "M12 3v12m-5-5 5 5 5-5M4 15v4q0 1 1 1h14q1 0 1-1v-4",
  back5: "M8 2 4 6l4 4M4 6h9a8 8 0 1 1-8 10M15.1 10.5h-4l-.4 3.1c5.7-2.1 5.6 6.7-.2 3.5",
  forward5: "M16 2l4 4-4 4m4-4h-9a8 8 0 1 0 8 10M13.1 10.5h-4l-.4 3.1c5.7-2.1 5.6 6.7-.2 3.5",
  prev: "M5.5 5v14M18 5 8 12l10 7Z",
  next: "M18.5 5v14M6 5l10 7-10 7Z",
  play: "M6.5 4.8q0-1.4 1.3-.7l12.1 7.1q1.4.8 0 1.6L7.8 19.9q-1.3.7-1.3-.7Z",
  pause: "M6 5h3v14H6zM15 5h3v14h-3z",
  pin: "M19.5 10c0 5-7.5 11.5-7.5 11.5S4.5 15 4.5 10a7.5 7.5 0 0 1 15 0ZM15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
  pins: "M2 12s3.4-7 10-7 10 7 10 7-3.4 7-10 7S2 12 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
  link: "M10 14l4-4m-4-3 3-3a5 5 0 1 1 7 7l-3 3m-3 3-3 3a5 5 0 1 1-7-7l3-3",
  fit: "M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5",
  copy: "M9 9h10q2 0 2 2v8q0 2-2 2H9q-2 0-2-2v-8q0-2 2-2ZM3 15V5q0-2 2-2h10q2 0 2 2",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3.5 2",
  send: "M12 20V4M5 11l7-7 7 7",
  expand: "M14 4h6v6m0-6-7 7m-9 3v6h6m-6 0 7-7",
  chevronLeft: "m15 5-7 7 7 7",
  chevronRight: "m9 5 7 7-7 7",
  trash: "M3 6h18m-13 0V4q0-1 1-1h6q1 0 1 1v2M5 6l1 13q.1 2 2 2h8q1.9 0 2-2l1-13M10 10v7m4-7v7",
  edit: "m4 16 12-12q1.5-1.5 3 0l1 1q1.5 1.5 0 3L8 20l-5 1Zm10-10 4 4",
  resolve: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM8 12l3 3 5-6",
  comments: "M7 18l-4 3V7q0-3 3-3h12q3 0 3 3v8q0 3-3 3ZM8 9h8m-8 4h5",
  calendar: "M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM8 3v4m8-4v4M3 10h18",
  plus: "M12 5v14M5 12h14",
  alert: "M12 9v4m0 4h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z",
};

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  return svg;
}

export function installIcons() {
  for (const el of document.querySelectorAll("[data-icon]")) el.prepend(icon(el.dataset.icon));
}
