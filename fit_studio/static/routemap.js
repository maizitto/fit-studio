"use strict";

// Routes map: every track of one area drawn in Web Mercator on a canvas, with drag to pan and zoom.
// The base map is optional and off by default: its tiles come from the OpenStreetMap tile servers, which then
// see this computer's IP address and the map squares on screen. The tracks themselves never leave the page.
// OpenStreetMap's tile policy asks for attribution and light use: tiles are 256 px, reused while panning, cached by the browser.

const MAP_TILE = 256;
const MAP_MIN_ZOOM = 2, MAP_MAX_ZOOM = 19;
const tileUrl = (z, x, y) => `https://tile.openstreetmap.org/${z}/${x}/${y}.png`;

// Latitude and longitude to world pixels at zoom 0 (Web Mercator).
function mercator(lat, lon) {
  const sin = Math.sin(Math.max(-85, Math.min(85, lat)) * Math.PI / 180);
  return [MAP_TILE * (lon + 180) / 360, MAP_TILE * (0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI))];
}
const latitudeAt = (y) => Math.atan(Math.sinh(Math.PI * (1 - 2 * y / MAP_TILE))) * 180 / Math.PI;

class RouteMap {
  constructor(root, tracks, tiles) {
    this.root = root;
    this.tiles = tiles;
    this.tracks = tracks.map((track) => track.points.map(([lat, lon]) => mercator(lat, lon)));
    this.alpha = Math.max(0.12, Math.min(0.6, 6 / Math.max(1, tracks.length)));
    this.images = new Map();
    root.innerHTML = `<div class="map-tiles" aria-hidden="true"></div><canvas class="map-canvas"></canvas>
      <div class="map-buttons"><button type="button" data-map-zoom="1" aria-label="${escape(t("Zoom in"))}">+</button><button type="button" data-map-zoom="-1" aria-label="${escape(t("Zoom out"))}">−</button><button type="button" data-map-fit aria-label="${escape(t("Show all routes"))}">${icon("expand")}</button></div>
      ${tiles ? `<p class="map-attribution">© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors</p>` : ""}`;
    this.layer = root.querySelector(".map-tiles");
    this.canvas = root.querySelector(".map-canvas");
    root.classList.toggle("with-tiles", tiles);
    this.bind();
    this.resize();
    this.fit();
  }

  resize() {
    this.width = this.root.clientWidth || 900;
    this.height = Math.max(240, Math.round(this.width * 0.56));
    this.root.style.height = `${this.height}px`;
    const ratio = window.devicePixelRatio || 1;
    this.canvas.width = this.width * ratio; this.canvas.height = this.height * ratio;
    this.canvas.style.width = `${this.width}px`; this.canvas.style.height = `${this.height}px`;
    this.draw();
  }

  fit() {
    const points = this.tracks.flat();
    if (!points.length) return;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const [x, y] of points) { minX = Math.min(minX, x); maxX = Math.max(maxX, x); minY = Math.min(minY, y); maxY = Math.max(maxY, y); }
    const pad = 24;
    const fitX = (this.width - 2 * pad) / Math.max(1e-9, maxX - minX), fitY = (this.height - 2 * pad) / Math.max(1e-9, maxY - minY);
    this.zoom = Math.max(MAP_MIN_ZOOM, Math.min(MAP_MAX_ZOOM - 1, Math.log2(Math.min(fitX, fitY))));
    this.center = [(minX + maxX) / 2, (minY + maxY) / 2];
    this.draw();
  }

  zoomAround(next, screenX = this.width / 2, screenY = this.height / 2) {
    const zoom = Math.max(MAP_MIN_ZOOM, Math.min(MAP_MAX_ZOOM, next));
    const before = 2 ** this.zoom, after = 2 ** zoom;
    const worldX = this.center[0] + (screenX - this.width / 2) / before, worldY = this.center[1] + (screenY - this.height / 2) / before;
    this.center = [worldX - (screenX - this.width / 2) / after, worldY - (screenY - this.height / 2) / after];
    this.zoom = zoom;
    this.draw();
  }

  bind() {
    let drag = null;
    this.root.addEventListener("pointerdown", (event) => {
      if (event.target.closest("button, a")) return;
      drag = { x: event.clientX, y: event.clientY };
      this.root.setPointerCapture(event.pointerId);
      this.root.classList.add("dragging");
    });
    this.root.addEventListener("pointermove", (event) => {
      if (!drag) return;
      const scale = 2 ** this.zoom;
      this.center = [this.center[0] - (event.clientX - drag.x) / scale, this.center[1] - (event.clientY - drag.y) / scale];
      drag = { x: event.clientX, y: event.clientY };
      this.draw();
    });
    const stop = () => { drag = null; this.root.classList.remove("dragging"); };
    this.root.addEventListener("pointerup", stop);
    this.root.addEventListener("pointercancel", stop);
    // A trackpad pinch arrives as a wheel event with ctrlKey; a plain wheel keeps scrolling the page.
    this.root.addEventListener("wheel", (event) => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      const box = this.root.getBoundingClientRect();
      this.zoomAround(this.zoom - event.deltaY * 0.01, event.clientX - box.left, event.clientY - box.top);
    }, { passive: false });
    this.root.addEventListener("dblclick", (event) => {
      if (event.target.closest("button, a")) return;
      const box = this.root.getBoundingClientRect();
      this.zoomAround(Math.round(this.zoom) + 1, event.clientX - box.left, event.clientY - box.top);
    });
    this.root.addEventListener("click", (event) => {
      const button = event.target.closest("[data-map-zoom]");
      if (button) this.zoomAround(Math.round(this.zoom) + Number(button.dataset.mapZoom));
      if (event.target.closest("[data-map-fit]")) this.fit();
    });
  }

  draw() {
    if (this.frame || !this.center) return;
    this.frame = requestAnimationFrame(() => { this.frame = null; this.render(); });
  }

  render() {
    if (this.tiles) this.renderTiles();
    const ratio = window.devicePixelRatio || 1;
    const ctx = this.canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, this.width, this.height);
    const scale = 2 ** this.zoom;
    const sx = (x) => (x - this.center[0]) * scale + this.width / 2, sy = (y) => (y - this.center[1]) * scale + this.height / 2;
    ctx.lineJoin = "round"; ctx.lineCap = "round";
    ctx.lineWidth = this.tiles ? 2.2 : 1.6;
    ctx.strokeStyle = `rgba(255, 115, 0, ${this.tiles ? Math.min(0.8, this.alpha * 1.5) : this.alpha})`;
    for (const track of this.tracks) {
      ctx.beginPath();
      track.forEach(([x, y], i) => (i ? ctx.lineTo(sx(x), sy(y)) : ctx.moveTo(sx(x), sy(y))));
      ctx.stroke();
    }
    this.renderScale(ctx, scale);
  }

  // Scale bar: a round distance close to a fifth of the width, at the latitude of the centre.
  renderScale(ctx, scale) {
    const metresPerPixel = 40075016.686 * Math.cos(latitudeAt(this.center[1]) * Math.PI / 180) / (MAP_TILE * scale);
    const target = metresPerPixel * this.width / 5;
    const nice = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000, 200000, 500000]
      .reduce((best, v) => (Math.abs(v - target) < Math.abs(best - target) ? v : best));
    const length = nice / metresPerPixel, left = 16, base = this.height - 16;
    const label = nice >= 1000 ? `${nf.format(nice / 1000)} km` : `${nice} m`;
    ctx.font = "12px 'IBM Plex Mono', monospace";
    if (this.tiles) {
      ctx.fillStyle = "rgba(255, 255, 255, 0.85)";
      ctx.fillRect(left - 6, base - 22, Math.max(length, ctx.measureText(label).width) + 12, 28);
    }
    ctx.strokeStyle = "#0a0a0a"; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(left, base); ctx.lineTo(left + length, base); ctx.stroke();
    ctx.fillStyle = "#0a0a0a"; ctx.fillText(label, left, base - 6);
  }

  // Tiles of the nearest whole zoom level, stretched to the current zoom; images are reused while panning.
  renderTiles() {
    const level = Math.max(0, Math.min(MAP_MAX_ZOOM, Math.round(this.zoom)));
    const size = MAP_TILE * 2 ** (this.zoom - level), count = 2 ** level;
    const left = this.center[0] * 2 ** level - this.width / 2 / (size / MAP_TILE);
    const top = this.center[1] * 2 ** level - this.height / 2 / (size / MAP_TILE);
    const firstX = Math.floor(left / MAP_TILE), firstY = Math.floor(top / MAP_TILE);
    const lastX = Math.floor((left + this.width * MAP_TILE / size) / MAP_TILE), lastY = Math.floor((top + this.height * MAP_TILE / size) / MAP_TILE);
    const wanted = new Set();
    for (let y = Math.max(0, firstY); y <= Math.min(count - 1, lastY); y++) {
      for (let x = firstX; x <= lastX; x++) {
        const wrapped = ((x % count) + count) % count;
        const key = `${level}/${x}/${y}`;
        wanted.add(key);
        let image = this.images.get(key);
        if (!image) {
          image = new Image();
          image.alt = ""; image.decoding = "async"; image.referrerPolicy = "strict-origin"; image.draggable = false;
          image.src = tileUrl(level, wrapped, y);
          this.layer.append(image);
          this.images.set(key, image);
        }
        image.style.left = `${(x * MAP_TILE - left) * size / MAP_TILE}px`;
        image.style.top = `${(y * MAP_TILE - top) * size / MAP_TILE}px`;
        image.style.width = image.style.height = `${size + 0.5}px`;
      }
    }
    for (const [key, image] of this.images) if (!wanted.has(key)) { image.remove(); this.images.delete(key); }
  }
}

window.RouteMap = RouteMap;
