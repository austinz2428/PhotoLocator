export const $ = (id) => document.getElementById(id);
export const calm = matchMedia("(prefers-reduced-motion: reduce)");

/** Build an element. Text always goes in as text, never as HTML. */
export function make(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c != null));
  return node;
}

export const photoUrl = (name, thumb) => `/api/photos/${encodeURIComponent(name)}${thumb ? "?thumb" : ""}`;

export const monthTaken = (ms) =>
  ms ? new Date(ms).toLocaleDateString("en-US", { month: "short", year: "numeric" }) : "";

export const details = (photo) => [photo.city, monthTaken(photo.capturedAt)].filter(Boolean).join(", ");

export const plural = (n, one) => `${n.toLocaleString("en-US")} ${one}${n === 1 ? "" : "s"}`;

const STOPPED = "The app has stopped running. Start it again, then retry.";

export async function api(path, options) {
  let response;
  try {
    response = await fetch(`/api/${path}`, options);
  } catch {
    throw new Error(STOPPED);
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

/** Run a server job, calling onEvent for each line it sends. */
export async function stream(path, options, onEvent) {
  let response;
  try {
    response = await fetch(`/api/${path}`, { method: "POST", ...options });
  } catch (error) {
    throw error.name === "AbortError" ? error : new Error(STOPPED);
  }
  if (!response.ok) throw new Error((await response.json()).error);
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = "";
  let finished = false;
  for (;;) {
    let chunk;
    try {
      chunk = await reader.read();
    } catch (error) {
      throw error.name === "AbortError" ? error : new Error(STOPPED);
    }
    if (chunk.done) break;
    const lines = (waiting + chunk.value).split("\n");
    waiting = lines.pop();
    for (const line of lines) {
      const event = JSON.parse(line);
      if (event.type === "error") throw new Error(event.message);
      if (event.type === "result" || event.type === "done") finished = true;
      onEvent(event);
    }
  }
  if (!finished) throw new Error(STOPPED);
}

export function toast(message, action) {
  const box = make("div", { className: "toast" }, make("span", { textContent: message }));
  let timer;
  const close = () => { clearTimeout(timer); box.remove(); };
  const wait = () => { clearTimeout(timer); timer = setTimeout(close, action ? 9000 : 4000); };
  if (action) {
    box.append(make("button", { type: "button", className: "button", textContent: action.label, onclick: () => { close(); action.run(); } }));
  } else box.style.paddingRight = "16px";
  for (const e of ["pointerenter", "focusin"]) box.addEventListener(e, () => clearTimeout(timer));
  for (const e of ["pointerleave", "focusout"]) box.addEventListener(e, wait);
  $("toasts").append(box);
  wait();
}
