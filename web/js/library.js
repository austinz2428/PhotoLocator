import { $, api, details, make, photoUrl, plural, stream, toast } from "./util.js";
import * as map from "./map.js";

const panel = $("library"), toggle = $("library-toggle");
let photos = [], collecting = null;

export const located = () => photos.filter((p) => p.lat != null).length;

export async function refresh() {
  update((await api("library")).photos);
}

function update(next) {
  photos = next;
  $("library-count").textContent = located();
  // Photos that still need a location come first: they can't be matched until then.
  const order = [...photos].sort((a, b) => (a.lat != null) - (b.lat != null) || a.street.localeCompare(b.street));
  $("photos").replaceChildren(...(order.length ? order.map(row) : [
    make("li", { className: "nothing", textContent: "Nothing to compare against yet. Collect street photos from a city, or add your own." }),
  ]));
  map.setPhotos(photos);
}

function row(photo) {
  const placed = photo.lat != null;
  return make("li", { className: placed ? "" : "unplaced" },
    make("button", { type: "button", className: "go", onclick: () => (placed ? show(photo) : place(photo)) },
      make("img", { src: photoUrl(photo.filename, true), alt: "", loading: "lazy" }),
      make("span", { style: "min-width:0" },
        make("strong", { textContent: photo.street, title: photo.street }),
        make("small", { textContent: placed ? details(photo) : "Place on the map" }))),
    make("button", {
      type: "button", className: "icon-button", "aria-label": `Remove ${photo.street}`,
      onclick: (e) => remove(photo, e.currentTarget.closest("li")),
    }, trash()));
}

function trash() {
  const box = document.createElement("template");
  box.innerHTML = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 4h11M6 4V2.2h4V4M4 4l.6 9.8h6.8L12 4M6.7 7v4M9.3 7v4" stroke-width="1.5"/></svg>';
  return box.content.firstChild;
}

function show(photo) {
  if (innerWidth <= 900) {
    open(false);
    $("map").scrollIntoView({ block: "center" });
  }
  map.openCard(photo, true);
}

export async function remove(photo, item) {
  item?.classList.add("leaving");
  const path = `photos/${encodeURIComponent(photo.filename)}`;
  try {
    const { photos: left } = await api(path, { method: "DELETE" });
    update(left);
    toast(`Removed ${photo.street}`, {
      label: "Undo",
      run: () => api(`${path}/restore`, { method: "POST" }).then((r) => update(r.photos), (e) => toast(e.message)),
    });
  } catch (error) {
    item?.classList.remove("leaving");
    toast(error.message);
  }
}

export async function place(photo) {
  const wasOpen = panel.classList.contains("open");
  open(false, false);
  if (innerWidth <= 900) $("map").scrollIntoView({ block: "center" });
  const spot = await map.startPlacing(photo);
  if (spot) {
    // Show the pin straight away; the street name follows from the server.
    update(photos.map((p) => (p.filename === photo.filename ? { ...p, ...spot } : p)));
    try {
      const saved = await api(`photos/${encodeURIComponent(photo.filename)}`, { method: "PUT", body: JSON.stringify(spot) });
      toast(`Placed on ${saved.street}`);
    } catch (error) {
      toast(error.message);
    }
    await refresh().catch((e) => toast(e.message));
  }
  if (wasOpen) open(true);
}

export function open(on, returnFocus = true) {
  panel.classList.toggle("open", on);
  panel.inert = !on;
  toggle.setAttribute("aria-expanded", on);
  if (on) map.framePhotos();
  if (on) $("place").focus({ preventScroll: true });
  else if (returnFocus && (panel.contains(document.activeElement) || document.activeElement === document.body)) toggle.focus();
}

toggle.onclick = () => open(!panel.classList.contains("open"));
$("library-close").onclick = () => { open(false); toggle.focus(); };
addEventListener("keydown", (e) => {
  if (e.key === "Escape" && panel.classList.contains("open")) { open(false); toggle.focus(); }
});

// Collecting

const countInput = $("count");
const setCount = (n) => { countInput.value = Math.min(100, Math.max(1, Math.round(n) || 10)); };
for (const button of document.querySelectorAll("[data-step]")) {
  button.onclick = () => {
    const now = Number(countInput.value) || 10, step = Number(button.dataset.step);
    setCount(now === 1 && step > 0 ? 5 : now + step);
  };
}
countInput.onchange = () => setCount(Number(countInput.value));
countInput.onkeydown = (e) => {
  const step = { ArrowUp: 1, ArrowDown: -1 }[e.key];
  if (step) { e.preventDefault(); setCount(Number(countInput.value) + step); }
};
$("place").value = localStorage.getItem("place") ?? "";

function problem(text = "") {
  $("library-problem").textContent = text;
  $("library-problem").hidden = !text;
}

$("collect").onsubmit = async (e) => {
  e.preventDefault();
  setCount(Number(countInput.value));
  const place = $("place").value.trim(), count = Number(countInput.value);
  if (!place) return $("place").focus();
  localStorage.setItem("place", place);
  problem();
  let found = 0;
  const say = (text) => {
    $("collecting-text").textContent = text;
    $("collecting-bar").style.setProperty("--done", found / count);
    $("library-label").textContent = `Collecting ${found} of ${count}`;
    $("library-count").hidden = true;
  };
  collecting = new AbortController();
  $("collect").hidden = true;
  $("collecting").hidden = false;
  say(`Looking for street photos in ${place}`);
  $("collect-stop").focus();
  try {
    await stream("collect", { body: JSON.stringify({ place, count }), signal: collecting.signal }, (event) => {
      if (event.type === "photo") {
        found++;
        say(`${found} of ${count} collected, latest from ${event.street}`);
        refresh().catch(() => {});
      } else if (event.type === "indexing") {
        say(`Preparing photos for matching, ${event.done} of ${event.total}`);
      } else if (event.type === "done") {
        if (!event.found) problem(`No new street photos were found in ${place}. Mapillary may be busy, or have little coverage there. Try again or pick another city.`);
        else toast(`Collected ${plural(event.found, "photo")} in ${place}`);
      }
    });
  } catch (error) {
    if (error.name !== "AbortError") problem(error.message);
    else if (found) toast(`Stopped. Kept ${plural(found, "photo")}.`);
  }
  collecting = null;
  const wasInside = panel.contains(document.activeElement);
  $("collect").hidden = false;
  if (wasInside) $("place").focus();
  $("collecting").hidden = true;
  $("library-label").textContent = "Reference photos";
  $("library-count").hidden = false;
  await refresh().catch((e) => problem(e.message));
};
$("collect-stop").onclick = () => collecting?.abort();

// Your own photos

$("add-own").onclick = () => $("own-files").click();
$("own-files").onchange = async (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  problem();
  $("add-own").disabled = true;
  const added = [], failed = [];
  for (const [i, file] of files.entries()) {
    $("add-own").textContent = files.length > 1 ? `Adding ${i + 1} of ${files.length}` : "Adding photo";
    try {
      added.push(await api(`photos?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file }));
    } catch (error) {
      failed.push(`${file.name}: ${error.message}`);
    }
  }
  $("add-own").disabled = false;
  $("add-own").textContent = "Add your own photos";
  if (failed.length) problem(failed.join(" "));
  await refresh().catch((error) => problem(error.message));
  const unplaced = added.filter((p) => p.lat == null);
  if (added.length === 1 && unplaced.length) place(unplaced[0]);
  else if (added.length) toast(`Added ${plural(added.length, "photo")}${unplaced.length ? `. ${unplaced.length} still ${unplaced.length === 1 ? "needs" : "need"} a place on the map.` : ""}`);
};
