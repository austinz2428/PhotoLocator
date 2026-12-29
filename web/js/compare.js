import { $, calm, details, photoUrl } from "./util.js";

const GAP = 34;
const MOST_LINES = 110;
const stage = $("stage"), pair = $("pair"), canvas = $("lines");
const queryImage = $("query-image"), referenceImage = $("reference-image");
let shown = null, drawnAt = 0, frame = 0, pointer = null, visible = true;
let top = null, bottom = null;

/** The two photos stacked or side by side, whichever shows them larger. */
function layout() {
  const W = stage.clientWidth, H = stage.clientHeight;
  if (pair.hidden || H < 80) return;
  const arrange = (stacked) => {
    const width = stacked ? W - 24 : (W - GAP - 24) / 2;
    const height = stacked ? (H - GAP - 24) / 2 : H - 24;
    const [a, b] = [queryImage, referenceImage].map((image) => {
      const ratio = image.naturalWidth / image.naturalHeight || 16 / 9;
      const w = Math.min(width, height * ratio);
      return { w, h: w / ratio };
    });
    if (stacked) {
      a.y = (H - a.h - b.h - GAP) / 2;
      b.y = a.y + a.h + GAP;
      for (const r of [a, b]) r.x = (W - r.w) / 2;
    } else {
      a.x = (W - a.w - b.w - GAP) / 2;
      b.x = a.x + a.w + GAP;
      for (const r of [a, b]) r.y = (H - r.h) / 2;
    }
    return { a, b, area: a.w * a.h + b.w * b.h };
  };
  const over = arrange(true), beside = arrange(false);
  ({ a: top, b: bottom } = over.area >= beside.area ? over : beside);
  for (const [figure, r] of [[$("query-figure"), top], [$("reference-figure"), bottom]]) {
    figure.style.cssText = `left:${r.x}px;top:${r.y}px;width:${r.w}px;height:${r.h}px`;
  }
  const scale = devicePixelRatio || 1;
  canvas.width = stage.clientWidth * scale;
  canvas.height = stage.clientHeight * scale;
  paint();
}

function paint() {
  cancelAnimationFrame(frame);
  frame = requestAnimationFrame((now) => {
    const g = canvas.getContext("2d"), scale = devicePixelRatio || 1;
    g.setTransform(scale, 0, 0, scale, 0, 0);
    g.clearRect(0, 0, canvas.width, canvas.height);
    if (!shown?.lines || !visible || !top) return;
    const lines = shown.lines.slice(0, MOST_LINES);
    const weak = shown.confidence === "none";
    const elapsed = calm.matches ? Infinity : now - drawnAt;
    const ends = lines.map(([a, b, c, d]) => [top.x + a * top.w, top.y + b * top.h, bottom.x + c * bottom.w, bottom.y + d * bottom.h]);
    const near = pointer ? ends.map(([a, b, c, d]) => Math.min(Math.hypot(a - pointer.x, b - pointer.y), Math.hypot(c - pointer.x, d - pointer.y)) < 34) : null;
    const picked = near?.some(Boolean);
    let busy = false;
    ends.forEach(([x0, y0, x1, y1], i) => {
      const t = Math.min(1, Math.max(0, (elapsed - i * 5) / 380));
      if (t < 1) busy = true;
      if (!t) return;
      const reach = 1 - (1 - t) ** 3, bright = picked && near[i];
      g.globalAlpha = picked ? (bright ? 1 : .1) : weak ? .5 : .62;
      g.strokeStyle = g.fillStyle = weak ? "#dfe6e4" : "#f5be1c";
      g.lineWidth = bright ? 2 : 1.1;
      g.beginPath();
      g.moveTo(x0, y0);
      g.lineTo(x0 + (x1 - x0) * reach, y0 + (y1 - y0) * reach);
      g.stroke();
      g.globalAlpha = picked && !bright ? .25 : 1;
      for (const [x, y] of reach > .97 ? [[x0, y0], [x1, y1]] : [[x0, y0]]) {
        g.beginPath();
        g.arc(x, y, bright ? 4 : 2.3, 0, 7);
        g.fill();
      }
    });
    if (busy) paint();
  });
}

export function showQuery(url) {
  pair.hidden = false;
  $("road").hidden = true;
  $("reference-figure").hidden = true;
  $("lines-toggle").hidden = true;
  shown = null;
  queryImage.src = url;
  layout();
}

export function showReference(candidate, { checking = false } = {}) {
  const changed = shown?.filename !== candidate.filename;
  pair.classList.toggle("checking", checking);
  shown = candidate;
  drawnAt = performance.now();
  if (changed || $("reference-figure").hidden) {
    $("reference-figure").hidden = false;
    referenceImage.src = photoUrl(candidate.filename);
    referenceImage.alt = `Reference photo of ${candidate.street}`;
    referenceImage.classList.remove("arrive");
    void referenceImage.offsetWidth;
    referenceImage.classList.add("arrive");
    $("reference-caption").textContent = [candidate.street, details(candidate)].filter(Boolean).join(", ");
  }
  $("lines-toggle").hidden = !candidate.lines?.length;
  layout();
}

export function hidePair() {
  pair.hidden = true;
  pair.classList.remove("checking");
  $("road").hidden = false;
  shown = null;
}

/** False when the browser could not open the photo either. */
export const queryIsReadable = () => queryImage.decode().then(() => true, () => false);

queryImage.onload = layout;
referenceImage.onload = () => { drawnAt = performance.now(); layout(); };
new ResizeObserver(layout).observe(stage);
pair.addEventListener("pointermove", (e) => {
  const box = stage.getBoundingClientRect();
  pointer = { x: e.clientX - box.left, y: e.clientY - box.top };
  paint();
});
pair.addEventListener("pointerleave", () => { pointer = null; paint(); });
$("lines-toggle").onclick = () => {
  visible = !visible;
  drawnAt = performance.now();
  $("lines-toggle").setAttribute("aria-pressed", visible);
  paint();
};
