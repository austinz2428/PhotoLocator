import { $, calm, details, make, photoUrl } from "./util.js";

const FONT = ["Overpass"];
const LAND = "#e3e8e2";
const road = (id, classes, min, stops, color) => ({
  id, type: "line", source: "osm", "source-layer": "transportation", minzoom: min,
  filter: ["in", ["get", "class"], ["literal", classes]],
  layout: { "line-cap": "round", "line-join": "round" },
  paint: { "line-color": color, "line-width": ["interpolate", ["exponential", 1.5], ["zoom"], ...stops] },
});
const roadName = (id, classes, min, size) => ({
  id, type: "symbol", source: "osm", "source-layer": "transportation_name", minzoom: min,
  filter: ["in", ["get", "class"], ["literal", classes]],
  layout: { "symbol-placement": "line", "text-field": ["coalesce", ["get", "name:en"], ["get", "name"]], "text-font": FONT, "text-size": size, "symbol-spacing": 320 },
  paint: { "text-color": "#3f4b4d", "text-halo-color": "#fff", "text-halo-width": 1.6 },
});

const style = {
  version: 8,
  sources: {
    osm: {
      type: "vector", url: "https://tiles.openfreemap.org/planet",
      attribution: '<a href="https://openfreemap.org">OpenFreeMap</a> © OpenMapTiles, data from <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>. Photos from <a href="https://www.mapillary.com">Mapillary</a>',
    },
    library: { type: "geojson", data: { type: "FeatureCollection", features: [] } },
  },
  layers: [
    { id: "land", type: "background", paint: { "background-color": LAND } },
    { id: "wood", type: "fill", source: "osm", "source-layer": "landcover", filter: ["in", ["get", "class"], ["literal", ["wood", "grass"]]], paint: { "fill-color": "#cbd9c6", "fill-opacity": .6 } },
    { id: "park", type: "fill", source: "osm", "source-layer": "park", paint: { "fill-color": "#c5d7c0" } },
    { id: "water", type: "fill", source: "osm", "source-layer": "water", paint: { "fill-color": "#aec6d0" } },
    { id: "stream", type: "line", source: "osm", "source-layer": "waterway", paint: { "line-color": "#aec6d0", "line-width": 1.2 } },
    { id: "building", type: "fill", source: "osm", "source-layer": "building", minzoom: 14, paint: { "fill-color": "#d2d9d3" } },
    road("small-edge", ["minor", "service"], 13, [13, 1.5, 18, 15], "#cbd3cd"),
    road("main-edge", ["primary", "secondary", "tertiary", "trunk"], 9, [9, 1.6, 13, 5.5, 18, 28], "#b9c3be"),
    road("small", ["minor", "service"], 11, [11, .4, 13, 1, 18, 12], "#fafbfa"),
    road("main", ["primary", "secondary", "tertiary", "trunk"], 8, [8, .6, 13, 3.6, 18, 24], "#fff"),
    road("motorway-edge", ["motorway"], 6, [6, 1.2, 13, 7, 18, 32], "#8c999a"),
    road("motorway", ["motorway"], 6, [6, .6, 13, 4.6, 18, 27], "#c3cccc"),
    { id: "border", type: "line", source: "osm", "source-layer": "boundary", filter: ["<=", ["coalesce", ["get", "admin_level"], 99], 6], paint: { "line-color": "#93a09e", "line-width": 1, "line-dasharray": [4, 3] } },
    roadName("small-name", ["minor"], 15, 12),
    roadName("main-name", ["primary", "secondary", "tertiary", "trunk", "motorway"], 12, 13),
    {
      id: "place", type: "symbol", source: "osm", "source-layer": "place", maxzoom: 15,
      filter: ["in", ["get", "class"], ["literal", ["city", "town", "village"]]],
      layout: { "text-field": ["coalesce", ["get", "name:en"], ["get", "name"]], "text-font": FONT, "text-size": ["match", ["get", "class"], "city", 19, "town", 16, 13], "text-max-width": 8 },
      paint: { "text-color": "#1b2324", "text-halo-color": LAND, "text-halo-width": 2 },
    },
    { id: "library", type: "circle", source: "library", paint: { "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, 5, 15, 8], "circle-color": "#006b4a", "circle-stroke-color": "#fff", "circle-stroke-width": 2.5 } },
  ],
};

let map, popup, photos = [], markers = [], actions = {}, placing = null, spread = "";

export function createMap(handlers) {
  actions = handlers;
  try {
    map = new maplibregl.Map({
      container: "map", style, center: [-83.15, 42.57], zoom: 10.5, attributionControl: { compact: false },
      dragRotate: false, pitchWithRotate: false, touchPitch: false, fadeDuration: calm.matches ? 0 : 200,
    });
  } catch {
    note("This browser can't draw the map. Coordinates and matches still work.");
    return;
  }
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
  map.on("error", ({ sourceId }) => sourceId === "osm" && note("Streets can't load without internet. Matching still works."));
  map.on("data", (e) => e.sourceId === "osm" && e.tile && note(""));
  map.on("load", draw);
  map.on("click", "library", (e) => !placing && openCard(photos.find((p) => p.filename === e.features[0].properties.filename)));
  map.on("mouseenter", "library", () => { map.getCanvas().style.cursor = "pointer"; });
  map.on("mouseleave", "library", () => { map.getCanvas().style.cursor = ""; });
  map.on("click", (e) => placing && map.easeTo({ center: e.lngLat, duration: calm.matches ? 0 : 300 }));
  map.on("movestart", () => $("placing").classList.add("moving"));
  map.on("moveend", () => $("placing").classList.remove("moving"));
}

function note(text) {
  $("map-note").textContent = text;
  $("map-note").hidden = !text;
}

function draw() {
  map?.getSource("library")?.setData({
    type: "FeatureCollection",
    features: photos.filter((p) => p.lat != null).map((p) => ({
      type: "Feature", properties: { filename: p.filename }, geometry: { type: "Point", coordinates: [p.lon, p.lat] },
    })),
  });
}

export function setPhotos(next) {
  photos = next;
  if (!map) return;
  draw();
  if (popup && !photos.some((p) => p.filename === popup.filename)) popup.remove();
  // Only re-frame when the set of places changed and nothing else is being looked at.
  const key = photos.map((p) => `${p.lat},${p.lon}`).join();
  if (key !== spread && !markers.length && !placing) showAll();
  spread = key;
}

const covered = () => ($("library").classList.contains("open") && innerWidth > 900 ? Math.min(400, $("map").clientWidth * .6) : 0);

export const framePhotos = () => { if (!markers.length && !placing && !popup?.isOpen()) showAll(); };

export function showAll() {
  const points = photos.filter((p) => p.lat != null);
  if (!map || !points.length) return;
  const bounds = new maplibregl.LngLatBounds();
  for (const p of points) bounds.extend([p.lon, p.lat]);
  map.fitBounds(bounds, { padding: { top: 70, bottom: 70, left: 70, right: 70 + covered() }, maxZoom: 14, animate: !calm.matches, duration: 600 });
}

function goTo(photo, zoom, duration) {
  if (!map) return;
  const view = { center: [photo.lon, photo.lat], zoom, offset: [-covered() / 2, 30] };
  if (calm.matches) map.jumpTo(view);
  else map.flyTo({ ...view, duration });
}

export function openCard(photo, travel) {
  if (!map || !photo || photo.lat == null) return;
  popup?.remove();
  const card = make("div", { className: "card" },
    make("img", { src: photoUrl(photo.filename, true), alt: "" }),
    make("h3", { textContent: photo.street }),
    make("p", { textContent: details(photo) }),
    make("div", { className: "row" },
      make("button", { type: "button", className: "button quiet", textContent: "Move pin", onclick: () => actions.place(photo) }),
      make("button", { type: "button", className: "button quiet", textContent: "Remove", onclick: () => actions.remove(photo) })));
  popup = new maplibregl.Popup({ closeButton: false, maxWidth: "none", offset: 13, focusAfterOpen: false })
    .setLngLat([photo.lon, photo.lat]).setDOMContent(card).addTo(map);
  popup.filename = photo.filename;
  if (travel) goTo(photo, Math.max(map.getZoom(), 14.5), 700);
}

export function clearMatches() {
  for (const marker of markers) marker.remove();
  markers = [];
}

/** Put the compared photos on the map. The winner gets the street sign. */
export function showMatches(ranked, shown, select) {
  clearMatches();
  popup?.remove();
  if (!map) return;
  const best = ranked[0];
  [...ranked].reverse().forEach((c) => {
    const won = c === best && c.confidence && c.confidence !== "none";
    const element = make("button", { type: "button", className: `blade ${won ? `best ${c.confidence}` : ""} ${c === shown ? "shown" : ""}`, onclick: (e) => { e.stopPropagation(); select(c); } },
      make("span", { textContent: won ? c.street : String(ranked.indexOf(c) + 1) }));
    element.dataset.name = c.filename;
    const marker = new maplibregl.Marker({ element, anchor: "bottom", offset: [0, -7] }).setLngLat([c.lon, c.lat]).addTo(map);
    element.setAttribute("aria-label", `Show ${c.street}`);
    element.style.zIndex = won ? 2 : 1;
    markers.push(marker);
  });
}

export function highlight(filename) {
  for (const m of markers) m.getElement().classList.toggle("shown", m.getElement().dataset.name === filename);
}

export const flyToMatch = (match) => goTo(match, 15.4, 1500);

export function startPlacing(photo) {
  if (!map) return Promise.resolve(null);
  popup?.remove();
  $("placing-image").src = photoUrl(photo.filename, true);
  $("placing").hidden = false;
  if (photo.lat != null) map.jumpTo({ center: [photo.lon, photo.lat], zoom: Math.max(map.getZoom(), 15) });
  $("placing-save").focus();
  placing?.(null);
  return new Promise((resolve) => {
    const finish = (value) => {
      if (placing !== finish) return;
      placing = null;
      $("placing").hidden = true;
      removeEventListener("keydown", onKey);
      resolve(value);
    };
    const onKey = (e) => e.key === "Escape" && finish(null);
    placing = finish;
    addEventListener("keydown", onKey);
    $("placing-save").onclick = () => { const { lat, lng } = map.getCenter().wrap(); finish({ lat, lon: lng }); };
    $("placing-cancel").onclick = () => finish(null);
  });
}
