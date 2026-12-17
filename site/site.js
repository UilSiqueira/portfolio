// The landing page: draws content.js in the chosen language and track. Every value goes
// through textContent or an attribute, never through innerHTML.
import * as C from "./content.js";

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const state = {
  lang: (params.get("lang") || localStorage.getItem("lang") || navigator.language || "pt")
    .startsWith("pt") ? "pt" : "en",
  track: C.trackFromPath(location.pathname),
  config: {},
  revealed: false,
};
const tr = (key, vars) => C.tr(state.lang, key, vars);

function el(tag, attrs = {}, parent = null, text = null) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== null) node.textContent = text;
  if (parent) parent.appendChild(node);
  return node;
}

function drawTracks() {
  const box = $("tracks");
  box.replaceChildren();
  for (const track of C.TRACKS) {
    const projects = C.visible(C.PROJECTS, state.track).filter((p) => p.track === track);
    if (!projects.length) continue;
    const section = el("section", { class: "track", id: track, "aria-labelledby": `${track}-title` }, box);
    el("h2", { id: `${track}-title` }, section, tr(`tracks.${track}.name`));
    el("p", { class: "muted" }, section, tr(`tracks.${track}.lead`));
    const grid = el("div", { class: "cards" }, section);
    for (const project of projects) drawCard(grid, project);
  }
}

function drawCard(grid, project) {
  const key = `projects.${project.id}`;
  const card = el("article", { class: "card", id: `project-${project.id}` }, grid);
  el("span", { class: `badge ${project.status}` }, card, tr(`status.${project.status}`));
  el("h3", {}, card, tr(`${key}.title`));
  el("p", {}, card, tr(`${key}.summary`));
  const facts = el("ul", { class: "facts" }, card);
  for (const fact of tr(`${key}.facts`)) el("li", {}, facts, fact);
  const note = tr(`${key}.note`);
  if (note) el("p", { class: "note" }, card, note);
  const row = el("div", { class: "links" }, card);
  for (const link of project.links) {
    const href = C.linkHref(link, state.lang, state.config);
    if (href === null) {
      el("span", { class: "pending", title: tr("chatPending") }, row, tr(`links.${link.key}`));
      continue;
    }
    const outside = !link.demo;
    el("a", { href, class: link.primary ? "button primary" : "button",
      ...(outside ? { target: "_blank", rel: "noopener" } : {}) }, row, tr(`links.${link.key}`));
  }
}

function drawPractices() {
  const box = $("practices");
  box.replaceChildren();
  for (const practice of C.PRACTICES) {
    const item = el("a", { class: "practice", href: practice.href, target: "_blank", rel: "noopener" }, box);
    el("strong", {}, item, tr(`practices.${practice.id}.title`));
    el("span", {}, item, tr(`practices.${practice.id}.text`, { adrs: C.ADRS }));
  }
}

function drawFilter() {
  for (const link of document.querySelectorAll("[data-track]")) {
    const track = link.dataset.track;
    if (track !== "all") link.textContent = tr(`tracks.${track}.name`);
    if (track === state.track) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}

/** The address shows only after a click: it is not in the HTML, which keeps most address
 * harvesters away. */
function drawContact() {
  const box = $("contact");
  box.replaceChildren();
  const address = C.contactAddress(state.config);
  if (!address) return;
  box.appendChild(document.createTextNode(`${tr("contact")}: `));
  if (!state.revealed) {
    const button = el("button", { type: "button", class: "reveal" }, box, tr("showEmail"));
    button.addEventListener("click", () => {
      state.revealed = true;
      drawContact();
      $("contact").querySelector("a")?.focus();
    });
    return;
  }
  el("a", { href: `mailto:${address}` }, box, address);
}

function draw() {
  document.documentElement.lang = state.lang === "pt" ? "pt-BR" : "en";
  document.title = tr("title");
  for (const node of document.querySelectorAll("[data-i18n]")) node.textContent = tr(node.dataset.i18n);
  $("lang").textContent = tr("lang");
  $("source").href = `${C.REPO}/tree/main/site`;
  drawFilter();
  drawTracks();
  drawPractices();
  drawContact();
}

// The filter changes the view without a reload; the address follows, so it can be shared.
document.querySelector(".filter").addEventListener("click", (event) => {
  const link = event.target.closest("[data-track]");
  if (!link) return;
  event.preventDefault();
  state.track = link.dataset.track;
  history.pushState(null, "", `${link.getAttribute("href")}${location.search}`);
  draw();
});
window.addEventListener("popstate", () => {
  state.track = C.trackFromPath(location.pathname);
  draw();
});
$("lang").addEventListener("click", () => {
  state.lang = state.lang === "pt" ? "en" : "pt";
  localStorage.setItem("lang", state.lang);
  draw();
});

draw();
// Written by the deploy (infra/site): the chat's address and the public contact. Without
// it (a local preview) the page still works; the chat link waits.
fetch("/config.json", { cache: "no-store" })
  .then((answer) => (answer.ok ? answer.json() : {}))
  .catch(() => ({}))
  .then((config) => {
    state.config = config && typeof config === "object" ? config : {};
    draw();
  });
