import { $, calm, make, monthTaken, photoUrl, plural, stream, toast } from "./util.js";
import * as compare from "./compare.js";
import * as library from "./library.js";
import * as map from "./map.js";

const answer = $("answer"), strip = $("candidates");
let photo = null, photoLink = "", search = null, list = [], shown = null, depth = 5;

// The sign

function sign(kind, text, city = "") {
  const title = make("h2", { textContent: text });
  if (city) title.append(make("small", { textContent: city }));
  return make("div", { className: `sign ${kind}` }, title);
}

/** Shrink long street names until they sit on one line, down to a readable size. */
function fitSign() {
  const title = answer.querySelector(".sign h2");
  if (!title) return;
  for (let size = 46; size >= 26; size -= 2) {
    title.style.setProperty("--size", `${size}px`);
    if (title.offsetHeight < parseFloat(getComputedStyle(title).fontSize) * 1.5) break;
  }
}
new ResizeObserver(fitSign).observe(answer);

function say(...nodes) {
  answer.hidden = false;
  answer.replaceChildren(...nodes);
  fitSign();
}

let progressBits = null;
function sayProgress(text, done) {
  if (!progressBits?.box.isConnected) {
    const box = sign("working", "");
    const bar = make("div", { className: "lane-progress", style: "flex:1", "aria-hidden": "true" }, make("i"));
    say(box, make("div", { className: "facts" }, bar,
      make("button", { type: "button", className: "button quiet", textContent: "Stop", onclick: reset })));
    progressBits = { box, bar };
  }
  progressBits.box.firstChild.textContent = text;
  progressBits.bar.style.setProperty("--done", done);
  fitSign();
}

function button(text, onclick, kind = "") {
  return make("button", { type: "button", className: `button ${kind}`, textContent: text, onclick });
}

function coordinates({ lat, lon }) {
  const text = `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
  const box = make("button", { type: "button", className: "button coords", title: "Copy coordinates", "aria-label": `Copy coordinates ${text}` });
  box.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.5"/><path d="M10.5 3.8V3A1.5 1.5 0 0 0 9 1.5H4A1.5 1.5 0 0 0 2.5 3v5A1.5 1.5 0 0 0 4 9.5h.8"/></svg>';
  box.append(text);
  box.onclick = () => navigator.clipboard.writeText(text).then(
    () => toast("Coordinates copied"),
    () => toast(`Copying was blocked. The coordinates are ${text}`));
  return box;
}

const mapsLink = ({ lat, lon }) => make("a", {
  className: "button primary", target: "_blank", rel: "noopener", textContent: "Open in Google Maps",
  href: `https://www.google.com/maps/search/?api=1&query=${lat},${lon}`,
});

function sayResult(best) {
  const points = make("b", { className: "figure", textContent: plural(best.keypoint_matches, "point") });
  const when = monthTaken(best.capturedAt);
  const line = make("p");
  let board, act;
  if (best.confidence === "strong") {
    board = sign("strong", best.street, best.city);
    line.append(points, ` match a photo taken here${when ? ` in ${when}` : ""}.`);
    act = [mapsLink(best), coordinates(best)];
  } else if (best.confidence === "possible") {
    board = sign("possible", `Maybe ${best.street}`, best.city);
    line.append("Only ", points, " line up, so compare the photos.");
    act = [mapsLink(best), coordinates(best)];
  } else {
    board = sign("none", "No match");
    line.append(`The closest is ${best.street}, but only `, points, " line up. Collect photos from the area where this was taken, then search again.");
    act = [button("Collect photos", () => library.open(true), "primary"), button("Search again", () => locate(photo), "")];
  }
  board.classList.add("turn");
  say(board, make("div", { className: "facts" }, line, make("div", { className: "row" }, ...act)));
}

// The strip of closest photos

function drawStrip(checking = -1) {
  strip.hidden = !list.length;
  const cards = list.map((c, i) => make("button", {
    type: "button", className: `candidate ${c.lines ? "" : "waiting"}`, "aria-pressed": String(c === shown), onclick: () => choose(c),
  },
    make("img", { src: photoUrl(c.filename, true), alt: "" }),
    make("strong", { textContent: c.street, title: c.street }),
    make("span", { className: "figure", textContent: c.lines ? plural(c.keypoint_matches, "point") : i === checking ? "Comparing" : "Waiting" })));
  if (!search && list.length && list.length < library.located() && list.length >= depth) {
    cards.push(make("button", { type: "button", className: "candidate more", textContent: "Compare more", onclick: () => { depth = Math.min(50, depth + 10); locate(photo); } }));
  }
  const focused = [...strip.children].indexOf(document.activeElement);
  strip.replaceChildren(...cards);
  if (focused >= 0) strip.children[Math.min(focused, cards.length - 1)]?.focus();
}
strip.addEventListener("keydown", (e) => {
  const cards = [...strip.children], at = cards.indexOf(document.activeElement);
  const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: cards.length - 1 }[e.key];
  if (at < 0 || to === undefined) return;
  e.preventDefault();
  cards[Math.max(0, Math.min(cards.length - 1, to))].focus();
});

function choose(candidate) {
  if (search) return;
  shown = candidate;
  compare.showReference(candidate);
  map.highlight(candidate.filename);
  drawStrip();
}

// Searching

function setState(state) {
  document.body.dataset.state = state;
  $("another").hidden = state === "empty" || state === "working";
}

function reset() {
  search?.abort();
  search = null;
  list = [];
  shown = null;
  photo = null;
  answer.hidden = true;
  progressBits = null;
  setState("empty");
  compare.hidePair();
  drawStrip();
  map.clearMatches();
  map.showAll();
  $("choose").focus();
}

async function locate(file) {
  search?.abort();
  const job = search = new AbortController();
  if (file !== photo) {
    URL.revokeObjectURL(photoLink);
    photoLink = URL.createObjectURL(file);
    depth = 5;
  }
  photo = file;
  list = [];
  shown = null;
  progressBits = null;
  setState("working");
  map.clearMatches();
  compare.showQuery(photoLink);
  drawStrip();
  sayProgress("Looking for similar streets", 0);
  if (innerWidth <= 900) scrollTo({ top: 0, behavior: calm.matches ? "auto" : "smooth" });

  let done = 0;
  const check = (i) => {
    shown = list[i];
    compare.showReference(shown, { checking: true });
    drawStrip(i);
  };
  try {
    await stream(`locate?candidates=${depth}`, { body: file, signal: job.signal }, (event) => {
      if (job !== search) return;
      if (event.type === "indexing") {
        sayProgress("Preparing new photos", event.done / event.total);
      } else if (event.type === "candidates") {
        list = event.candidates;
        sayProgress(`Comparing 1 of ${list.length}`, 0);
        check(0);
      } else if (event.type === "verified") {
        list[done] = event;
        shown = event;
        compare.showReference(event);
        done++;
        drawStrip(done);
        sayProgress(done < list.length ? `Comparing ${done + 1} of ${list.length}` : "Choosing the best", done / list.length);
        // Leave the lines up for a moment before moving to the next photo.
        const next = done;
        if (next < list.length) setTimeout(() => job === search && done === next && check(next), 650);
      } else if (event.type === "result") {
        search = null;
        list = event.ranked;
        const best = shown = list[0];
        progressBits = null;
        setState("result");
        compare.showReference(best);
        sayResult(best);
        drawStrip();
        map.showMatches(list, best, choose);
        if (best.confidence === "none") map.showAll();
        else map.flyToMatch(best);
      }
    });
  } catch (error) {
    if (error.name === "AbortError" || (job !== search && search)) return;
    search = null;
    list = [];
    progressBits = null;
    setState("error");
    $("pair").classList.remove("checking");
    drawStrip();
    const empty = !library.located(), readable = await compare.queryIsReadable();
    if (search || photo !== file) return;
    if (!readable) compare.hidePair();
    const board = sign("none", !readable ? "Can't open that file" : empty ? "No reference photos" : "Search stopped");
    board.classList.add("turn");
    say(board, make("div", { className: "facts" }, make("p", { textContent: error.message }),
      !readable ? button("Choose another", () => $("query-file").click(), "primary") : empty ? button("Collect photos", () => library.open(true), "primary") : button("Try again", () => locate(photo), "primary")));
  }
}

// Getting a photo in: button, drop, paste

$("choose").onclick = $("another").onclick = () => $("query-file").click();
$("query-file").onchange = (e) => {
  const [file] = e.target.files;
  e.target.value = "";
  if (file) locate(file);
};

const takePhoto = (files) => {
  const file = [...files].find((f) => f.type.startsWith("image/"));
  if (file) locate(file);
  else toast("That isn't a picture. Use a JPG, PNG, WebP or BMP.");
};
let depthOfDrag = 0;
const hasFiles = (e) => e.dataTransfer?.types.includes("Files");
addEventListener("dragenter", (e) => { if (hasFiles(e)) { depthOfDrag++; document.body.classList.add("dragging"); } });
addEventListener("dragleave", (e) => { if (hasFiles(e) && --depthOfDrag <= 0) { depthOfDrag = 0; document.body.classList.remove("dragging"); } });
addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  depthOfDrag = 0;
  document.body.classList.remove("dragging");
  takePhoto(e.dataTransfer.files);
});
addEventListener("paste", (e) => { if (e.clipboardData?.files.length) takePhoto(e.clipboardData.files); });

document.fonts.load("500 13px Overpass").finally(() => {
  map.createMap({ place: library.place, remove: library.remove });
  library.refresh().catch((error) => toast(error.message));
});
