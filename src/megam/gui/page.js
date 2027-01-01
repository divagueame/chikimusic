const $ = id => document.getElementById(id);
const api = () => window.pywebview.api;

let history = [];      // screens to go back to; each one draws itself
let working = false;
let latest = { items: [], copy: {} };  // the last status
let listed = new Map();  // albums in Downloads: "artist|title" to state
let adding = false;
let drawn = 0;          // which drawing of the screen this is
let phoneSet = false;
let started = true;  // there is music, here or on the phone
let ffmpeg = true;
let selfUpdating = false;  // the packaged app, where it may be replaced
let selected = new Set();

let words = {};  // the chosen language; the English text is the key
const t = (text, values = {}) => (words[text] ?? text).replace(/\{(\w+)\}/g, (all, name) => values[name] ?? all);

// the page's own texts: elements marked data-t, and the attributes below
function translatePage() {
  for (const node of document.querySelectorAll("[data-t]")) {
    node.english ??= node.innerHTML.replace(/\s+/g, " ").trim();
    node.innerHTML = t(node.english);  // our own texts only
  }
  for (const name of ["title", "placeholder", "aria-label"]) {
    for (const node of document.querySelectorAll(`[${name}]:not([data-live])`)) {
      node.english ??= {};
      node.english[name] ??= node.getAttribute(name);
      node.setAttribute(name, t(node.english[name]));
    }
  }
}

// Names come from YouTube and the catalogues: they are only ever set as text.
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(Boolean));
  return node;
}

const image = (url, cls) => url
  ? el("img", { src: url, className: cls, alt: "", loading: "lazy" })
  : el("span", { className: cls });

const say = text => { $("status").textContent = text; };
// what no one expected to fail is still said
addEventListener("unhandledrejection", ({ reason }) => say(t("Something went wrong: {error}", { error: reason?.message ?? reason })));

// a square with the album's initial until its cover arrives; asked for once
const covers = new Map();
function art(artist, album) {
  const box = el("span", { className: "art-box", textContent: [...album][0]?.toUpperCase() ?? "" });
  box.show = async () => {
    const key = `${artist}|${album}`;
    if (!covers.has(key)) covers.set(key, api().cover(artist, album));
    const url = await covers.get(key);
    if (url) box.replaceChildren(image(url, ""));
    else covers.delete(key);  // it may turn up after a download
    return url;
  };
  return box;
}
// the library can be long: only what is on screen asks
const seenCovers = new IntersectionObserver(entries => {
  for (const entry of entries.filter(e => e.isIntersecting)) {
    seenCovers.unobserve(entry.target);
    entry.target.show();
  }
});

function actions(...buttons) {
  $("actions").replaceChildren(...buttons.filter(Boolean));
}

function button(label, onclick, primary) {
  const press = async event => {
    try {
      await onclick(event);
    } catch (error) {
      node.disabled = false;  // to try again
      throw error;
    }
  };
  const node = el("button", { textContent: label, onclick: press, className: primary ? "primary" : "" });
  return node;
}

// small words for an icon: its label, shown on hover and on focus, and read aloud
const mark = (symbol, tip) => el("span", { className: "tip", role: "img", textContent: symbol, ariaLabel: tip });
const iconButton = (symbol, tip, onclick, className = "side") =>
  el("button", { className: `quiet tip ${className}`, textContent: symbol, ariaLabel: tip, tabIndex: -1, onclick });
const tip = document.body.appendChild(el("div", { id: "tip", role: "tooltip", hidden: true }));
function showTip({ target }) {
  const on = target.closest?.(".tip");
  tip.hidden = !on;
  if (!on) return;
  (on.closest("dialog") ?? document.body).append(tip);  // a dialog covers all that is outside it
  tip.textContent = on.ariaLabel.replaceAll("  \u00b7  ", "\n");
  const { left, width, top, bottom } = on.getBoundingClientRect();
  tip.style.left = `${Math.max(8, Math.min(left + width / 2 - tip.offsetWidth / 2, innerWidth - tip.offsetWidth - 8))}px`;
  tip.style.top = `${bottom + 6 + tip.offsetHeight > innerHeight ? top - tip.offsetHeight - 6 : bottom + 6}px`;
}
document.addEventListener("pointerover", showTip);
document.addEventListener("focusin", showTip);
document.documentElement.addEventListener("pointerleave", () => { tip.hidden = true; });

// the second click of a double one: it would pause the song just played, or press what has taken that place
document.addEventListener("click", event => {
  if (event.detail > 1 && event.target.closest("#content, #actions, #sheet-list, #side-songs, #side-play") && !event.target.closest(".heart, .remove")) event.stopPropagation();
}, true);

// Each tab keeps its own screens, scroll and filter.
const ROOTS = { search: () => home, library: () => library, playlists: () => playlistsScreen, downloads: () => queue,
  phone: () => phoneScreen };
const tabs = {};  // what the tabs out of sight left behind
let tab = "search";

function showTab(kind) {
  if (kind === tab) return;
  const main = document.querySelector("main");
  tabs[tab] = { history, scroll: main.scrollTop, filter: $("filter").value };
  const left = tabs[kind] ?? { history: [ROOTS[kind]()], scroll: 0, filter: "" };
  tab = kind;
  history = left.history;
  $("filter").value = left.filter;
  closeSheet();
  const drawing = redraw();
  const mine = drawn;
  Promise.resolve(drawing).then(() => { if (drawn === mine) main.scrollTop = left.scroll; });
}

// a tab shows what it showed last; pressed again, its first screen
function openTab(kind) {
  if (working) return;
  if (kind === tab) screen(ROOTS[kind](), { reset: true });
  else showTab(kind);
}

function markTab() {
  const buttons = { search: "go-search", library: "go-library", playlists: "go-playlists", downloads: "go-downloads",
    phone: "phone" };
  for (const node of document.querySelectorAll("header nav button")) {
    if (node.id === buttons[tab]) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
}

function screen(draw, { reset = false, replace = false } = {}) {
  closeSheet();
  if (reset) history = [];
  if (replace) history.pop();
  history.push(draw);
  redraw();
}

function redraw() {
  drawn++;
  selected = new Set();
  closeMenu();
  $("content").replaceChildren();
  $("content").className = "";
  $("info").hidden = tip.hidden = true;
  $("filter").hidden = true;
  $("filter").oninput = null;  // the last screen's, until this one has its rows
  $("more").hidden = true;
  $("more").open = false;
  $("similar").hidden = true;
  say("");
  actions();
  $("back").hidden = history.length < 2;
  markTab();
  dock();
  const mine = drawn;
  return Promise.resolve(history.at(-1)()).catch(error => {  // or it would only stay empty
    if (drawn === mine) say(t("Something went wrong: {error}", { error: error.message }));
  });
}

async function updateDownloader() {
  if (working) return;
  const text = await busy(t("Updating the downloader..."), () => api().update_downloader());
  if (text) say(text);
}

function back() {
  if (working || history.length < 2) return;
  history.pop();
  redraw();
}

// -- progress --

function bar(done, total) {
  $("progress").hidden = false;
  $("progress").className = total ? "" : "unknown";
  $("progress").firstChild.style.width = total ? `${Math.round(100 * done / total)}%` : "";
}

// a lookup the screen waits for; downloads and copies to the phone do not use this
async function busy(message, work) {
  working = true;
  $("back").hidden = true;
  const tabButtons = ["go-search", "go-library", "go-playlists", "go-downloads", "go-settings"].map($);
  tabButtons.forEach(node => { node.disabled = true; });
  $("artist").disabled = true;
  say(message);
  bar(0, 0);
  try {
    return await work();
  } catch (error) {
    say(t("Something went wrong: {error}", { error: error.message }));
  } finally {
    working = false;
    $("back").hidden = history.length < 2;
    tabButtons.forEach(node => { node.disabled = false; });
    $("artist").disabled = false;
  }
}

const PENDING = ["waiting", "searching", "downloading"];
const pendingItems = items => items.filter(i => PENDING.includes(i.state));
const coming = r => PENDING.includes(listed.get(`${r.artist}|${r.album}`));  // a Library album still in the queue

// for comparing: rosalia finds ROSALÍA
const plain = text => text.normalize("NFD").replace(/(\p{Script=Latin})\p{M}+/gu, "$1").toLowerCase();

// one heartbeat keeps the header, the top bar and the downloads screen current
let asked = 0, answered = 0;
async function heartbeat() {
  const mine = ++asked, now = await api().status();
  if (mine < answered) return;  // a later one was faster
  answered = mine;
  const before = latest;
  latest = now;
  showPlayer(latest.player);
  tellSystem(latest.player);
  const { items, copy } = latest;
  const pending = pendingItems(items);
  started ||= items.some(i => ["done", "partial"].includes(i.state));  // the first album
  listed = new Map(items.map(i => [`${i.artist}|${i.title}`, i.state]));
  $("count").hidden = !items.length;
  $("phone").classList.toggle("copying", !!copy.running);
  const left = pending.length;
  const broken = items.some(i => ["partial", "failed"].includes(i.state));
  $("count").textContent = left || (broken ? "!" : "\u2713");
  $("go-downloads").title = broken ? t("Some albums need fixing") : "";

  if (working) latest.total ? bar(latest.done, latest.total) : bar(0, 0);
  else if (pending.length) bar(items.length - left, items.length);
  else $("progress").hidden = true;

  if (working && latest.text) say(latest.total ? `${latest.text}  (${latest.done}/${latest.total})` : latest.text);
  const seen = state => JSON.stringify({ ...state, player: state.player?.paused });  // not every second
  if (before.copy.left === undefined && copy.left && !copy.running) toast(unfinished(copy));
  if (seen(before) !== seen(latest)) {
    if (history.at(-1) === queue) showQueue();
    history.at(-1).live?.();
    if (sheetOpen()) showSheet();
  }
  // said wherever the user is, unless the Phone screen is in sight
  if (before.copy.running && !copy.running && copy.result && history.at(-1) !== phoneScreen) {
    const failed = copy.result.failed.length;
    toast([copied(copy), failed ? t("Failed: {n}.", { n: failed }) : ""].filter(Boolean).join(" "));
  }
  // the phone screen says how it went, and shows what is there now
  if (before.copy.running && !copy.running && !working && history.at(-1) === phoneScreen) redraw();
  if (pendingItems(before.items).length && !pending.length && phoneSet && !$("auto-copy").checked
      && items.some(i => ["done", "partial"].includes(i.state))) {
    if (history.at(-1) !== phoneScreen) toast(t("Downloads ready. Send them to your phone?"));
    else if (!selected.size && !working) redraw();
  }
  markQueued();
}

let toastTimer;
const unfinished = copy => t("The last copy did not finish. Albums left: {n}.", { n: copy.left });
function toast(text) {
  $("toast-text").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 10000);
}
$("toast").onclick = () => {
  if (working) return;
  $("toast").hidden = true;
  showTab("phone");
  screen(phoneScreen, { reset: true });
};

const MARKS = { waiting: "↓ In the queue", searching: "↓ In the queue", downloading: "↓ Downloading",
  done: "✓ Downloaded", partial: "Some songs missing", failed: "Download failed" };

function markQueued() {
  for (const node of document.querySelectorAll("[data-ref]")) {
    const state = listed.get(node.dataset.ref);
    node.querySelector(".queued").hidden = !state;
    node.querySelector(".queued").textContent = t(MARKS[state] ?? "");
  }
}

// -- the play bar --

let playingAlbum;  // whose cover the bar shows
let loud = 100;  // the volume to come back to after muting
const LOOP = "M17 3l3 3-3 3M4 11V9a3 3 0 0 1 3-3h13M7 21l-3-3 3-3M20 13v2a3 3 0 0 1-3 3H4";
const PLAY = "M8 5l11 7-11 7z", PAUSE = "M7 5h3.5v14H7zM13.5 5H17v14h-3.5z";
const MODES = {
  all: () => [t("Repeat all"), LOOP],
  one: () => [t("Repeat one"), `${LOOP}M11 10.500l1.500-1v5`],
  shuffle: () => [t("Shuffle"), "M3 7h4l10 10h4M3 17h4l3-3m4-4 3-3h4M18 4l3 3-3 3M18 14l3 3-3 3"],
};

function showVolume(volume) {
  if (volume) loud = volume;
  if (!$("volume").matches(":active")) $("volume").value = volume;  // not under the finger
  $("waves").toggleAttribute("hidden", !volume);
  $("mute").ariaLabel = volume ? t("Mute") : t("Unmute");
}

// -- favourites, for who chose them in Settings --

let hearts = false;

const HEART = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 20s-8-4.9-8-11a4.4 4.4 0 0 1 8-2.5A4.4 4.4 0 0 1 20 9c0 6.1-8 11-8 11z"/></svg>';
const FAVOURITES = { artist: "", album: "", favourites: true };  // chosen like an album, in the Library

function setHeart(node, on) {
  node.classList.toggle("on", !!on);
  node.ariaLabel = on ? t("Remove from favourites") : t("Add to favourites");
}

// -- playlists, for who chose them in Settings --

let listsOn = false;
let openList = null;  // on the Playlists screen: its number, or "favourites"
let carrying = false;  // a song is in the hand: the screen is left alone
let listsShown, listsAsked = 0;  // what the screen was drawn from, and the last time it was asked for

// one for each list, none near the purple and pink of the favourites
const COLOURS = ["#0d9488", "#ea580c", "#2563eb", "#16a34a", "#b45309", "#dc2626"];
const PLUS = "M12 5v14M5 12h14", CROSS = "M6 6l12 12M18 6L6 18";
const icon = d => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg>`;
const NOTES = icon("M4 5h12v2H4zM4 10h12v2H4zM4 15h8v2H4zM18 10v6.3a2.6 2.6 0 1 0 1.5 2.4V13h3v-3z");
const GRIP = icon("M8 5h3v3H8zM13 5h3v3h-3zM8 10.5h3v3H8zM13 10.5h3v3h-3zM8 16h3v3H8zM13 16h3v3h-3z");
const songCount = n => t(n === 1 ? "{n} song" : "{n} songs", { n });

// `songs` says which, once asked: an album's are looked up only then
function addButton(name, songs) {
  const node = el("button", { className: "quiet add side tip", innerHTML: icon(PLUS), ariaLabel: t("Add to playlist"),
    onclick: () => openMenu(node, name, songs) });
  return node;
}

const albumSongs = async ({ artist, album }) => {
  const id = await api().open_album(artist, album);
  return id === null ? [] : (await api().songs(id)).filter(s => s.state === "have").map(s => s.id);
};

function closeMenu() {
  $("menu")?.remove();
}

function tinted(node, list) {
  if (list.fixed) node.classList.add("favourite");
  else node.style.setProperty("--list", COLOURS[list.colour % COLOURS.length]);
  return node;
}

async function openMenu(anchor, name, songs) {
  const at = anchor.getBoundingClientRect();  // the list under it may be drawn again meanwhile
  tip.hidden = true;
  closeMenu();
  const ids = await songs();
  if (!ids.length) return say(t("No song of this album can be played."));
  const lists = await api().playlists();
  closeMenu();
  const leave = () => { closeMenu(); if (anchor.isConnected) anchor.focus(); };
  const item = (props, ...children) => el("button", { role: "menuitem", ...props }, ...children);
  const box = el("div", { id: "menu", role: "menu" }, el("small", { textContent: t("Add \u201c{name}\u201d to", { name }) }),
    ...lists.map(list => tinted(item({ onclick: async () => {
      leave();
      await api().add_to_playlist(list.id, ids);
      await heartbeat();
    } }, el("i", { className: "dot" }), el("span", { textContent: list.name }), el("small", { textContent: list.count })), list)),
    item({ className: "new", textContent: t("+ New playlist\u2026"), onclick: () => { leave(); namePlaylist(null, ids); } }));
  box.onkeydown = event => {
    event.stopPropagation();  // the keys of the page are not for here
    const items = [...box.querySelectorAll("button")], by = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    if (event.key === "Escape") leave();
    else if (by) items.at((items.indexOf(document.activeElement) + by) % items.length).focus();
    else return;
    event.preventDefault();
  };
  box.addEventListener("focusout", ({ relatedTarget }) => { if (relatedTarget && !box.contains(relatedTarget)) closeMenu(); });
  document.body.append(box);
  box.style.left = `${Math.max(8, Math.min(at.right - box.offsetWidth, innerWidth - box.offsetWidth - 8))}px`;
  box.style.top = `${Math.max(8, at.bottom + box.offsetHeight + 8 > innerHeight ? at.top - box.offsetHeight - 4 : at.bottom + 4)}px`;
  box.querySelector("button").focus();
}
addEventListener("pointerdown", event => { if (!event.target.closest?.("#menu, .add")) closeMenu(); });
addEventListener("scroll", event => { if (event.target !== $("menu")) closeMenu(); }, true);
addEventListener("resize", closeMenu);

// a question over the page; `done` only on yes
function question(title, body, yes, done, className = "primary") {
  const leave = () => { box.close(); box.remove(); };
  const send = event => { event.preventDefault(); leave(); done(); };
  const box = el("dialog", {}, el("form", { onsubmit: send }, el("h2", { textContent: title }), body,
    el("div", {},
      el("button", { type: "button", textContent: t("Cancel"), onclick: leave }),  // or Enter would press it
      el("button", { value: "yes", className, textContent: yes }))));
  box.onclose = () => box.remove();  // Esc
  document.body.append(box);
  box.showModal();
}

async function listsChanged() {
  await heartbeat();  // the list playing may be this one
  if (sheetOpen()) await showSheet();
  if (history.at(-1) === playlistsScreen) await showPlaylists();
}

// a new list with these songs, or a new name for `list`
function namePlaylist(list, songs = []) {
  const input = el("input", { value: list?.name ?? "", maxLength: 60, required: true, autofocus: true });
  question(list ? t("Rename playlist") : t("New playlist"), el("label", {}, t("Name"), input), list ? t("Save") : t("Create"), async () => {
    const name = input.value.trim();
    if (!name) return;
    if (list) await api().rename_playlist(list.id, name);
    else openList = await api().create_playlist(name, songs);
    await listsChanged();
  });
}

const deletePlaylist = list => question(t("Delete \u201c{name}\u201d?", { name: list.name }),
  el("p", { textContent: t("The songs stay on this computer. Only the list is deleted.") }), t("Delete"), async () => {
    await api().delete_playlist(list.id);
    openList = null;
    await listsChanged();
  }, "danger");

function playlistsScreen() {
  $("heading").textContent = t("Playlists");
  listsShown = "";
  return showPlaylists();  // the tab's scroll comes back once it is drawn
}
playlistsScreen.live = showPlaylists;

const listTile = list => el("span", { className: "tile", innerHTML: list.fixed ? HEART : NOTES });

// the lists on the left, the songs of the one open on the right
async function showPlaylists() {
  if (carrying) return;
  const asked = ++listsAsked;
  const [lists, favourites] = await Promise.all([api().playlists(), hearts ? api().favourite_songs() : []]);
  const all = [...(hearts ? [{ id: "favourites", name: t("Favourites"), fixed: true, count: favourites.length,
    seconds: favourites.reduce((sum, s) => sum + (s.seconds || 0), 0) }] : []), ...lists];
  const open = all.find(l => l.id === openList) ?? all[0];
  const songs = !open ? [] : open.fixed ? favourites : await api().playlist_songs(open.id);
  if (asked !== listsAsked || carrying || history.at(-1) !== playlistsScreen) return;
  openList = open?.id ?? null;
  const drawing = JSON.stringify([all, openList, songs, latest.playing, t("Play")]);
  if (drawing === listsShown) return;
  listsShown = drawing;

  const focused = $("content").contains(document.activeElement) && document.activeElement.dataset.key;
  const side = el("div", { className: "lists" },
    ...all.map(list => {
      const node = tinted(el("button", { onclick: () => { openList = list.id; showPlaylists(); } }, listTile(list),
        el("span", { className: "what" }, el("b", { textContent: list.name }), el("small", { textContent: songCount(list.count) }))), list);
      node.dataset.key = `list-${list.id}`;
      if (list === open) node.setAttribute("aria-current", "true");
      return node;
    }),
    el("button", { className: "new", onclick: () => namePlaylist() }, el("span", { className: "tile", innerHTML: icon(PLUS) }),
      el("span", { className: "what" }, el("b", { textContent: t("New playlist") }))));
  $("content").className = "playlists";
  $("content").replaceChildren(side, open ? listPanel(open, songs)
    : el("p", { className: "empty", textContent: t("No songs yet. Use + on a song or an album in the Library.") }));
  if (focused) $("content").querySelector(`[data-key="${focused}"]`)?.focus();
}

function listPanel(list, songs) {
  const action = (key, props) => {
    const node = el("button", props);
    node.dataset.key = key;
    return node;
  };
  const head = el("div", { className: "head" }, listTile(list),
    el("div", { className: "what" }, el("h2", { textContent: list.name }),
      el("small", { textContent: [songCount(list.count), length(list.seconds)].filter(Boolean).join("  \u00b7  ") })),
    songs.length ? action("play", { className: "go", textContent: `\u25b6\ufe0e ${t("Play")}`, onclick: () => playList(list, songs[0]) }) : null,
    list.fixed ? null : action("rename", { textContent: t("Rename"), onclick: () => namePlaylist(list) }),
    list.fixed ? null : action("delete", { className: "quiet", textContent: t("Delete"), onclick: () => deletePlaylist(list) }));
  const tracks = el("div", { className: "tracks" });
  tracks.append(...songs.map((s, n) => songTrack(list, songs, n, tracks)));
  return tinted(el("div", {}, head, songs.length ? tracks
    : el("p", { className: "empty", textContent: t("No songs yet. Use + on a song or an album in the Library.") })), list);
}

const playSong = (list, s) => list.fixed ? play(s.id, true) : play(s.id, false, list.id);

async function playList(list, first) {
  const player = latest.player, same = list.fixed ? player?.favourites : player?.playlist === list.id;
  if (first.id !== latest.playing || player?.paused || !same) await playSong(list, first);
}

function songTrack(list, songs, n, tracks) {
  const s = songs[n];
  const row = el("div", { className: `track${s.id === latest.playing ? " now" : ""}` });
  const main = el("button", { className: "what", onclick: () => playSong(list, s) },
    el("span", { className: "number", textContent: n + 1 }),
    el("span", { className: "names" }, el("b", { textContent: s.title }), el("small", { textContent: s.artist })),
    el("small", { textContent: length(s.seconds) }));
  main.dataset.key = `song-${s.id}`;
  row.song = s;
  const like = heart(s.liked, () => likeSong(s.id));
  like.dataset.key = like.dataset.heart = s.id;
  if (list.fixed) {
    row.append(main, like);
    return row;
  }
  const move = async before => {
    await api().move_in_playlist(list.id, s.id, before);
    await listsChanged();
  };
  const grip = el("button", { className: "grip side", innerHTML: GRIP, title: t("Drag to move"),
    ariaLabel: t("Move {name}: drag, or use the up and down arrows", { name: s.title }) });
  grip.dataset.key = `grip-${s.id}`;
  grip.onpointerdown = event => liftRow(event, row, tracks, move);
  grip.onkeydown = event => {
    const by = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    if (!by) return;
    event.preventDefault();
    event.stopPropagation();
    if (songs[n + by]) move(by < 0 ? songs[n - 1].id : songs[n + 2]?.id ?? null);
  };
  main.remove_ = async () => {  // Delete on the song, as in Downloads
    await api().remove_from_playlist(list.id, s.id);
    await listsChanged();
  };
  const drop = el("button", { className: "quiet drop side tip", innerHTML: icon(CROSS), ariaLabel: t("Remove from playlist"),
    onclick: main.remove_ });
  drop.dataset.key = `drop-${s.id}`;
  row.append(grip, main, like, drop);
  return row;
}

// how much the row in the hand leans: degrees at most, and how quickly it gets there
const TILT = { most: 10, per: .45 };
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const within = (value, most) => Math.max(-most, Math.min(most, value));

// A copy of the row is lifted and follows the pointer; the row itself stays in the list as the gap.
function liftRow(event, row, tracks, move) {
  if (event.button || carrying) return;
  event.preventDefault();
  carrying = true;
  closeMenu();
  const main = document.querySelector("main");
  const from = row.getBoundingClientRect();
  const was = row.nextElementSibling;
  const ghost = row.cloneNode(true);
  ghost.classList.add("ghost");
  ghost.setAttribute("aria-hidden", "true");
  Object.assign(ghost.style, { left: `${from.left}px`, top: `${from.top}px`, width: `${from.width}px`, height: `${from.height}px` });
  tracks.after(ghost);
  row.classList.add("gap");
  document.body.classList.add("carrying");  // and `main` is what rows are measured from

  let x = event.clientX, y = event.clientY;
  const start = { x, y };
  const pos = { x: 0, y: 0, lift: 0 };  // where the copy is: it trails the pointer a little
  let frame;
  const follow = () => {
    const to = { x: within((x - start.x) * .25, 60), y: y - start.y };
    const still = calm.matches, ease = still ? 1 : .28;
    pos.x += (to.x - pos.x) * ease;
    pos.y += (to.y - pos.y) * ease;
    pos.lift += (1 - pos.lift) * ease;
    const lagY = still ? 0 : to.y - pos.y, lagX = still ? 0 : to.x - pos.x, lift = still ? 0 : pos.lift;
    ghost.style.transform = `perspective(900px) translate3d(${pos.x}px, ${pos.y}px, 0) `
      + `rotateX(${within(-lagY * TILT.per, TILT.most) + lift * 4}deg) rotateY(${within(lagX * TILT.per, TILT.most / 3)}deg) `
      + `rotateZ(${lift * -.6 + within(lagY * TILT.per * .05, 2)}deg) scale(${1 + lift * .035})`;
    frame = requestAnimationFrame(follow);
  };

  // the others slide to make room: from where they were to where they are now
  const place = () => {
    const others = [...tracks.children].filter(n => n !== row);
    // offsetTop, so a row still sliding does not change where it belongs
    const next = others.find(n => y < n.offsetTop - main.scrollTop + main.getBoundingClientRect().top + n.offsetHeight / 2) ?? null;
    if (row.nextElementSibling === next) return;
    const before = new Map(others.map(n => [n, n.getBoundingClientRect().top]));
    tracks.insertBefore(row, next);
    [...tracks.children].forEach((n, i) => { n.querySelector(".number").textContent = i + 1; });
    ghost.querySelector(".number").textContent = row.querySelector(".number").textContent;
    if (calm.matches) return;
    for (const node of others) {
      const by = before.get(node) - node.getBoundingClientRect().top;
      if (by) node.animate([{ transform: `translateY(${by}px)` }, { transform: "none" }], { duration: 220, easing: "cubic-bezier(.2, .8, .3, 1)" });
    }
  };

  const scrolling = setInterval(() => {
    const box = main.getBoundingClientRect();
    const by = y < box.top + 50 ? -10 : y > box.bottom - 50 ? 10 : 0;
    if (by) { main.scrollTop += by; place(); }
  }, 30);
  const follows = e => { x = e.clientX; y = e.clientY; place(); };
  const end = async e => {
    clearInterval(scrolling);
    cancelAnimationFrame(frame);
    removeEventListener("pointermove", follows);
    removeEventListener("pointerup", end);
    removeEventListener("pointercancel", end);
    const kept = e.type === "pointerup" && row.isConnected && row.nextElementSibling !== was;
    if (!calm.matches && row.isConnected) {  // it comes down into its place, with a small settle
      const land = row.getBoundingClientRect();
      ghost.classList.add("landing");
      const settle = ghost.animate([{ transform: ghost.style.transform },
        { transform: `perspective(900px) translate3d(0, ${land.top - from.top}px, 0) rotateX(0deg) rotateY(0deg) rotateZ(0deg) scale(1)` }],
        { duration: 260, easing: "cubic-bezier(.3, 1.35, .5, 1)", fill: "forwards" });
      // a window that draws no frames never finishes it: the move is kept all the same
      await Promise.race([settle.finished, new Promise(done => setTimeout(done, 400))]);
    }
    document.body.classList.remove("carrying");
    carrying = false;
    listsShown = "";  // the rows have moved: drawn again, moved or not
    if (kept) await move(row.nextElementSibling?.song.id ?? null);
    else if (history.at(-1) === playlistsScreen) await showPlaylists();
  };
  addEventListener("pointermove", follows);
  addEventListener("pointerup", end);
  addEventListener("pointercancel", end);
  follow();
}

// `side`: the arrow keys pass it by, Tab reaches it
function heart(on, onclick) {
  const node = el("button", { className: "quiet heart side tip", innerHTML: HEART, onclick });
  setHeart(node, on);
  return node;
}

async function likeSong(id) {
  await api().like_song(id);
  await heartbeat();
  await history.at(-1).live?.();
  if (sheetOpen()) await showSheet();
}

function songHeart(id, on) {
  const node = heart(on, () => likeSong(id));
  node.dataset.heart = id;
  return node;
}

// a redrawn list gives the keyboard back to the heart that had it
function heldHeart(box) {
  const id = box.contains(document.activeElement) && document.activeElement.dataset.heart;
  return () => id && box.querySelector(`[data-heart="${id}"]`)?.focus();
}

// and the + that puts it in a playlist
const withHeart = (row, s) => el("div", { className: "song" }, row, addButton(s.title, async () => [s.id]), songHeart(s.id, s.liked));

// a song of the column beside the Library, or of the favourites
function songRow(s, n, favourites, absent) {
  const now = s.id === latest.playing, here = s.state === "have", paused = !!latest.player?.paused;
  const row = el("button", { className: `row${now ? " now" : ""}${now && !paused ? " playing" : ""}${here ? "" : " absent"}`,
    onclick: () => here ? play(s.id, favourites) : absent() },
    el("span", { className: "number", textContent: s.number }),
    el("span", { className: "what" },
      el("b", { textContent: s.title }, favourites ? el("span", { className: "by", textContent: `  \u00b7  ${s.artist}` }) : null),
      el("small", { textContent: length(s.seconds) })),
    now ? stateMark(paused) : here ? null : s.state === "phone" ? mark(ICONS.phone[0], t(ICONS.phone[1]))
      : el("span", { className: "badge", textContent: t(SONG[s.state] ?? "Missing") }));
  row.dataset.song = n;
  return here ? withHeart(row, s) : row;
}

// where the window is too narrow for the column, the favourites have a screen of their own
function favouritesScreen() {
  if (!hearts) { history.pop(); return redraw(); }  // turned off since
  $("heading").textContent = t("Favourites");
  showFavourites();
}
favouritesScreen.live = showFavourites;

async function showFavourites() {
  const songs = await api().favourite_songs();
  if (history.at(-1) !== favouritesScreen) return;
  const refocus = heldHeart($("content"));
  const focused = document.activeElement?.closest?.("#content [data-song]")?.dataset.song;
  $("content").replaceChildren(el("div", { className: "list" }, ...songs.map((s, n) => songRow(s, n, true))));
  if (focused) $("content").querySelector(`[data-song="${focused}"]`)?.focus();
  refocus();
}

$("now-heart").onclick = () => latest.player && likeSong(latest.player.id);

function showPlayer(now) {
  $("player").hidden = !now;
  $("side-idle").hidden = !!now;
  if (!now) { playingAlbum = null; followCover(""); closeSheet(); return; }
  const album = `${now.artist}|${now.album}`;
  if (album !== playingAlbum) {
    playingAlbum = album;
    const [shown] = ["now-art", "sheet-art"].map(id => {
      const box = art(now.artist, now.album);
      $(id).replaceChildren(box);
      return box.show();
    });
    shown.then(url => { if (album === playingAlbum) followCover(url); });  // a late answer is for an old one
  }
  $("sheet-artist").textContent = now.artist;
  $("now-title").textContent = now.title;
  $("now-artist").textContent = now.artist;
  $("now-album").textContent = `  \u00b7  ${now.album}`;  // seen on the whole window only
  $("pause-icon").setAttribute("d", now.paused ? PLAY : PAUSE);
  const [mode, icon] = MODES[now.mode]();
  $("mode").ariaLabel = mode;
  $("mode-icon").setAttribute("d", icon);
  showVolume(now.volume);
  setHeart($("now-heart"), now.liked);
  $("now-bar").value = now.seconds ? Math.min(1, now.elapsed / now.seconds) : 0;
  $("now-time").textContent = [length(now.elapsed) || "0:00", length(now.seconds)].filter(Boolean).join(" / ");
}

const playerDoes = action => action().then(heartbeat);
// the words shown over the button change with it
const pressed = (event, action) => playerDoes(action).then(() => { if (!tip.hidden) showTip(event); });
$("mode").onclick = event => pressed(event, () => api().change_mode());
$("mute").onclick = event => pressed(event, () => api().set_volume(+$("volume").value ? 0 : loud));
$("volume").oninput = () => { const volume = +$("volume").value; showVolume(volume); api().set_volume(volume, false); };
$("volume").onchange = () => playerDoes(() => api().set_volume(+$("volume").value));
$("pause").onclick = () => playerDoes(() => api().pause());
$("previous").onclick = () => playerDoes(() => api().skip(-1));
$("next").onclick = () => playerDoes(() => api().skip(1));
$("close-player").onclick = () => playerDoes(() => api().stop());

// Where the sound is made by the page, the computer's media keys would act on it behind our back:
// they go through the same calls as the buttons, and the system is told what is playing.
let toldSystem;  // the song it knows

async function tellSystem(now) {
  const media = navigator.mediaSession;
  if (!media) return;
  media.playbackState = !now ? "none" : now.paused ? "paused" : "playing";
  const song = now ? `${now.artist}|${now.album}|${now.title}` : "";
  if (song === toldSystem) return;
  toldSystem = song;
  if (!now) return;
  const keys = {
    play: () => latest.player?.paused && api().pause(),
    pause: () => latest.player && !latest.player.paused && api().pause(),
    previoustrack: () => api().skip(-1),
    nexttrack: () => api().skip(1),
    stop: () => api().stop(),
  };
  for (const [key, action] of Object.entries(keys)) media.setActionHandler(key, () => playerDoes(async () => action()));
  const cover = await api().cover(now.artist, now.album);
  if (song !== toldSystem) return;  // another one plays by now
  media.metadata = new MediaMetadata({ title: now.title, artist: now.artist, album: now.album,
    artwork: cover ? [{ src: cover }] : [] });
}

$("now-bar").onclick = event => playerDoes(() => api().seek(event.offsetX / event.target.clientWidth));

// the songs of what is playing: a sheet over the screen, opened by a click anywhere else on the bar
const sheetOpen = () => $("sheet").classList.contains("open");

// beside the song playing: three bars that move, or two still ones when it is paused
function stateMark(paused) {
  const mark = el("span", { className: "state", role: "img", ariaLabel: t(paused ? "Paused" : "Playing") });
  const bars = (paused ? [3, 9.5] : [1, 6.25, 11.5]).map(x => `<rect x="${x}" y="2" width="3.5" height="12"/>`);
  mark.innerHTML = `<svg viewBox="0 0 16 16" aria-hidden="true">${bars.join("")}</svg>`;
  return mark;
}

let shownSongs;  // what the list was drawn from: redrawn only on a change, or the bars would start over

async function showSheet(first = false) {
  const list = await api().playlist();
  if (!sheetOpen()) return;
  const focused = document.activeElement?.closest?.("#sheet [data-song]")?.dataset.song;
  if (!list.songs.length) return closeSheet();
  const paused = !!latest.player?.paused;
  const drawing = JSON.stringify([list, latest.playing, paused, t("Playing")]);
  if (drawing !== shownSongs) {
    shownSongs = drawing;
    $("sheet-title").textContent = list.album;
    const refocus = heldHeart($("sheet-list"));
    $("sheet-list").replaceChildren(...list.songs.map((s, n) => {
      const now = s.id === latest.playing;
      const row = el("button", { className: `row${now ? " now" : ""}${now && !paused ? " playing" : ""}`,
        onclick: () => play(s.id, list.favourites, list.playlist ?? undefined) },
        el("span", { className: "number", textContent: n + 1 }),
        el("span", { className: "what" },
          el("b", { textContent: s.title }),
          el("small", { textContent: [list.favourites || list.mixed ? s.artist : "", length(s.seconds)].filter(Boolean).join("  \u00b7  ") })),
        ...(now ? [stateMark(paused)] : []));
      row.dataset.song = n;
      return withHeart(row, s);
    }));
    fitSongs();
    if (focused) $("sheet-list").querySelector(`[data-song="${focused}"]`)?.focus();
    refocus();
  }
  if (first) {
    fitSongs();
    ($("sheet-list").querySelector(".now") ?? $("sheet-list").querySelector(".row"))?.focus();
  }
}

const isFull = () => document.body.classList.contains("full");

// on the whole window: two columns when there is room, the first filled before the second,
// and one line for each song only when the album would not fit otherwise
function fitSongs() {
  const list = $("sheet-list"), rows = list.children;
  list.classList.remove("compact");
  list.style.gridTemplateRows = list.style.gridTemplateColumns = "";
  if (!isFull() || !rows.length) return;
  const columns = list.clientWidth >= 430 ? 2 : 1;
  const holds = () => {
    const gap = parseFloat(getComputedStyle(list).rowGap);
    return Math.max(1, Math.floor((list.clientHeight - 8 + gap) / (rows[0].offsetHeight + gap)));
  };
  let fits = holds();
  if (rows.length > fits * columns) { list.classList.add("compact"); fits = holds(); }
  const deep = Math.max(Math.min(fits, rows.length), Math.ceil(rows.length / columns));
  const used = Math.ceil(rows.length / deep);
  list.style.gridTemplateRows = `repeat(${deep}, auto)`;
  list.style.gridTemplateColumns = used > 1 ? `repeat(${used}, minmax(0, 1fr))` : "minmax(0, 40rem)";
}
addEventListener("resize", fitSongs);

// the cover in the bar gives what is playing the whole window
function openFull() {
  if (working) return;
  closeSheet();
  document.body.classList.add("full");
  $("full").hidden = false;
  document.querySelector("header").inert = true;
  $("side-of").inert = true;
  $("now-art").disabled = true;  // there it is only the picture
  $("now-what").tabIndex = -1;
  tip.hidden = true;
  openSheet();
  markViews();
}

// -- the switch in the play bar: the bar alone, the column beside the Library, the whole window --

function markViews() {
  const now = isFull() ? "full" : docked() ? "column" : "bar";
  for (const node of $("views").children) node.setAttribute("aria-pressed", node.dataset.view === now);
  const [bar, beside] = $("views").children;
  // on a narrow window the title needs the room: only the way to the whole window stays
  bar.hidden = narrow.matches && now !== "full";
  beside.hidden = history.at(-1) !== library || narrow.matches || bare;
}

async function showView(view) {
  if (view === "full") return isFull() ? undefined : openFull();
  if (isFull()) closeSheet();
  const on = view === "column";
  if (history.at(-1) !== library || on === column) return;  // the column is the Library's
  column = $("side-column").checked = on;
  closeSheet();
  tip.hidden = true;
  dock();
  choose(chosen);
  library.live?.();
  $("views").querySelector(`[data-view="${view}"]`).focus();  // the bar has moved, and the focus with it
  await api().set_side_column(on);
}
for (const node of $("views").children) node.onclick = () => showView(node.dataset.view);

function leaveFull() {
  document.body.classList.remove("full");
  $("full").hidden = true;
  document.querySelector("header").inert = false;
  $("side-of").inert = false;
  $("now-art").disabled = false;
  $("now-what").tabIndex = 0;
  fitSongs();
  $("now-art").focus();
  tip.hidden = true;
  markViews();
}

function openSheet() {
  if (working || sheetOpen()) return;
  $("sheet").classList.add("open");
  document.querySelector("main").inert = true;
  $("actions").hidden = true;
  setTimeout(() => showSheet(true), 50);  // focus needs it visible
}

function closeSheet() {
  if (!sheetOpen()) return;
  const full = isFull();
  $("sheet").classList.toggle("instant", full);  // or the sheet would be seen sliding away after it
  $("sheet").classList.remove("open");
  document.querySelector("main").inert = false;
  $("actions").hidden = false;
  if (full) leaveFull();
  $("sheet").offsetHeight;  // the change is applied before the slide comes back
  $("sheet").classList.remove("instant");
}

// the songs of what is playing: beside the Library they are there already, so its album is chosen
function showPlaying() {
  if (!docked()) return openSheet();
  followed = undefined;
  library.live?.();
}
$("player").onclick = event => {
  if (isFull() || event.target.closest("button, progress, input, #views")) return;
  if (sheetOpen()) closeSheet();
  else if (!docked() || event.target.closest("#now-what")) showPlaying();
};
$("now-art").onclick = openFull;
$("full-close").onclick = closeSheet;
$("now-what").onkeydown = event => { if (event.key === "Enter") { event.preventDefault(); showPlaying(); } };
$("sheet-close").onclick = closeSheet;
document.querySelector("header").addEventListener("click", closeSheet);

// -- screens --

function home() {
  $("heading").textContent = "";
  if (!ffmpeg) say(t("ffmpeg is not installed, so downloads will fail."));
  $("content").append(el("div", { id: "update-notice", className: "summary todo", hidden: true },
    el("span", {}), button("", () => 0, true)));
  $("content").append(el("div", { className: "welcome" },
    el("strong", { textContent: t("What do you want to listen to?") }),
    t("Search an artist, pick the albums, take them with you."),
    el("button", { id: "new-albums", onclick: newAlbums }),
    button(t("✦ Discover new artists"), () => discover())));
  home.live();
  $("artist").focus();
}

home.live = () => {
  const notice = $("update-notice");
  notice.hidden = !latest.update;
  const now = latest.updating, mb = bytes => Math.round(bytes / 1e6);
  const [text, label, act] = now?.error ? [t("The update did not work: {error}. You can download it yourself.", { error: now.error }), "Download", () => api().open_update()]
    : now?.ready ? [t("It is ready. ChikiMusic closes and opens again as the new version."), "Restart now", () => api().restart()]
    : now ? [now.total && now.done < now.total ? t("Downloading: {done} of {total} MB", { done: mb(now.done), total: mb(now.total) }) : t("Getting it ready...")]
    : selfUpdating ? [t("You have {version}. ChikiMusic downloads it, closes and opens again by itself.", { version: latest.version }), "Update", () => api().update()]
    : [t("You have {version}. The download page opens in your browser.", { version: latest.version }), "Download", () => api().open_update()];
  notice.firstChild.replaceChildren(t("ChikiMusic {version} is available", { version: latest.update }), el("small", { textContent: text }));
  notice.lastChild.hidden = !label;
  if (label) Object.assign(notice.lastChild, { textContent: t(label), onclick: act });
  $("new-albums").hidden = !started;  // without music there are no artists of yours
  $("new-albums").textContent = `\u2726 ${t("New from your artists")}${latest.new ? ` (${latest.new})` : ""}`;
};

// what the artists of the Library released lately
async function newAlbums() {
  if (working) return;
  const found = await busy(t("Looking for new albums..."), () => api().new_albums());
  if (found) screen(albums(t("New from your artists"), found));
}

const fans = note => note.replace(/^Deezer, (\d+)/, (_, n) => Number(n).toLocaleString(document.documentElement.lang));

function artists(found, describe = fans) {
  return () => {
    $("heading").textContent = t("Which one?");
    if (!found.length) return say(t("No artist found. Check the spelling."));
    const grid = el("div", { className: "grid artists" }, ...found.map((artist, index) =>
      el("button", { className: "card", onclick: () => openArtist(artist.index ?? index, artist.name) },
        image(artist.picture, "art"),
        el("b", { textContent: artist.name }),
        el("small", { textContent: describe(artist.note) }))));
    $("content").append(grid);
    grid.firstChild?.focus();
  };
}

function discovered(found) {
  const draw = artists(found, note => note);
  return () => {
    draw();
    $("heading").textContent = t("Discover");
    if (!found.length) say(t("Nothing to suggest right now."));
    actions(button(t("Show others"), () => discover(true)));
  };
}

async function discover(replace = false) {
  if (working) return;
  showTab("search");
  const found = await busy(t("Finding artists you might like..."), () => api().discover());
  if (!found) return;
  if (!replace) history = [home];
  screen(discovered(found), { replace });
}

async function openArtist(index, name) {
  if (working) return;
  const found = await busy(t("Loading the albums of {name}...", { name }), () => api().albums(index));
  if (found) screen(albums(name, found, index));
}

// from an artist to others like them, and on from there
async function similar(index, name) {
  if (working) return;
  const found = await busy(t("Finding artists like {name}...", { name }), () => api().similar(index));
  if (!found) return;
  const draw = artists(found);
  screen(() => {
    draw();
    $("heading").textContent = t("Like {name}", { name });
    if (!found.length) say(t("No similar artists found."));
  });
}

// of one artist, or without `index` the new ones of several
function albums(name, found, index) {
  const several = index === undefined;
  const ref = a => `${several ? a.artist : name}|${a.title}`;
  const day = a => several ? new Date(a.released).toLocaleDateString(document.documentElement.lang, { dateStyle: "medium", timeZone: "UTC" }) : a.year;
  const draw = () => {
    $("heading").textContent = name;
    $("similar").hidden = several;
    $("similar").textContent = t("✦ More like {name}", { name });
    $("similar").onclick = () => similar(index, name);
    if (!found.length) return say(t(several ? "Your artists released nothing new in the last year." : "No albums found."));
    if (several) say(t("Albums of the last year by the artists you have. Click the ones you want."));
    const main = found.map((a, i) => i).filter(i => found[i].type !== "EP");
    const best = several ? undefined : main.reduce((top, i) => found[i].fans > (found[top]?.fans || 0) ? i : top, undefined);
    if (best !== undefined) main.unshift(...main.splice(main.indexOf(best), 1));  // the best known first
    main.sort((a, b) => !!found[b].wanted - !!found[a].wanted);  // before it, the one typed in the search
    const missing = main.filter(i => !found[i].have.length);
    const mine = drawn;
    const counts = [];  // songs per album, as they arrive
    const number = i => found[i].index;  // what the other side calls it

    const update = () => {
      const count = selected.size;
      const wanted = missing.filter(i => !listed.has(ref(found[i])));
      const asked = count ? [...selected] : wanted;
      actions(several && !count ? null : estimate(asked.map(i => counts[i])), count
        ? button(t("Download {n} selected", { n: count }), () => download([...selected].map(number), true), true)
        : several ? null : wanted.length
          ? button(t("Download all albums ({n})", { n: wanted.length }), () => download(wanted.map(number), false), true)
          : missing.length
            ? button(t("✓ All added. See Downloads"), () => openTab("downloads"))
            : null);
    };
    draw.live = update;
    const card = index => {
      const a = found[index];
      const size = el("small", { textContent: String(day(a)) });
      size.dataset.size = index;
      const node = el("button", { className: "card" },
        image(a.cover, "art"),
        el("b", { textContent: a.title }),
        several ? el("small", { textContent: a.artist }) : null,
        size,
        a.unseen ? el("small", { className: "best", textContent: t("New") }) : null,
        index === best ? el("small", { className: "best", textContent: t("★ Most popular") }) : null,
        a.have.length ? el("small", { className: "have" }, "\u2713 ",
          a.have.includes("computer") ? mark("\ud83d\udcbb", t("On this computer")) : null,
          a.have.includes("phone") ? mark("\ud83d\udcf1", t("On your phone")) : null) : null,
        el("small", { className: "queued", textContent: "", hidden: true }));
      node.dataset.ref = ref(a);
      node.setAttribute("aria-pressed", "false");
      node.onclick = () => {
        if (working) return;
        selected.has(index) ? selected.delete(index) : selected.add(index);
        node.setAttribute("aria-pressed", selected.has(index));
        update();
      };
      node.open = () => download((selected.size ? [...selected] : [index]).map(number), true);
      return node;
    };
    const eps = found.map((a, i) => i).filter(i => found[i].type === "EP");
    $("content").append(el("div", { className: "grid" }, ...main.map(card)));
    if (eps.length) $("content").append(el("h3", { textContent: "EPs" }), el("div", { className: "grid" }, ...eps.map(card)));
    if (!several && main.length && !missing.length) say(t("You have all the albums."));
    update();
    markQueued();
    $("content").querySelector(".card").focus();

    (async () => {  // song counts arrive one by one
      for (let i = 0; i < found.length; i++) {
        const count = await api().album_size(found[i].index);
        const node = $("content").querySelector(`[data-size="${i}"]`);
        if (drawn !== mine || !node) return;
        if (count) node.textContent = [day(found[i]), t(count > 1 ? "{n} songs" : "{n} song", { n: count })].filter(Boolean).join("  ·  ");
        counts[i] = count;
        if (i === found.length - 1 && !adding) update();  // once: it would steal the focus
      }
    })();
  };
  return draw;
}

const STATES = { waiting: "Waiting", searching: "Searching", downloading: "Downloading", done: "\u2713", partial: "Fix", failed: "Try again" };

// adds to the queue and leaves you where you are
async function download(numbers, again) {
  if (working || adding) return;
  adding = true;  // the first press counts: no second one while it is being added
  const mine = drawn;
  $("actions").querySelectorAll("button").forEach(b => { b.disabled = true; b.textContent = t("Adding..."); });
  let added;
  try {
    added = await api().download(numbers, again);
  } catch (error) {
    adding = false;
    history.at(-1).live?.();  // the buttons again
    return say(t("Something went wrong: {error}", { error: error.message }));
  } finally {
    adding = false;
  }
  if (drawn === mine) {  // not if another tab is shown by now
    focusable().filter(n => n.getAttribute("aria-pressed") === "true").forEach(n => n.click());
    say(!added ? t("Already in the queue.")
      : t(added > 1 ? "Added {n} albums to Downloads. Keep browsing." : "Added {n} album to Downloads. Keep browsing.", { n: added }));
  }
  $("count").hidden = false;
  $("count").classList.remove("pop");
  void $("count").offsetWidth;  // restart the animation
  $("count").classList.add("pop");
  await heartbeat();
  history.at(-1).live?.();
}

function queue() {
  $("heading").textContent = t("Downloads");
  showQueue();
}

function showQueue() {
  const { items } = latest;
  const focused = document.activeElement?.closest?.("#content [data-id]")?.dataset.id;
  const rows = items.map(item => {
    const share = item.total ? Math.round(100 * item.done / item.total) : 0;
    const initial = () => {
      const box = art(item.artist, item.title);
      box.show();
      return box;
    };
    const picture = item.cover ? image(item.cover, "") : initial();  // one of the Library has no address
    if (item.cover) picture.onerror = () => picture.replaceWith(initial());  // no internet, say
    const row = el("button", { className: "row" },
      picture,
      el("span", { className: "what" },
        el("b", { textContent: item.title }),
        el("small", { textContent: [item.artist, item.note].filter(Boolean).join("  ·  ") }),
        item.state === "downloading" ? el("span", { className: "bar" }, el("i", { style: `width:${share}%` }))
          : item.state === "searching" ? el("span", { className: "bar busy" }, el("i")) : null),
      el("span", { className: `badge ${item.state}`, textContent: item.state === "downloading" ? `${item.done}/${item.total}` : t(STATES[item.state]) }));
    row.dataset.id = item.id;
    row.onclick = () => songs(item.id, { artist: item.artist, album: item.title });
    row.remove_ = () => api().remove(item.id).then(heartbeat);
    return el("div", { className: "entry" }, row,
      iconButton("✕", t("Remove"), row.remove_, "remove"));
  });
  $("content").replaceChildren(el("div", { className: "list" }, ...rows));
  if (focused) $("content").querySelector(`[data-id="${focused}"]`)?.focus();

  const count = state => items.filter(i => i.state === state).length;
  const left = pendingItems(items).length;
  if (!items.length) say(t("Nothing in the queue."));
  else if (latest.blocked) say(latest.blocked);
  else say([
    left ? t("{n} to go. You can keep searching.", { n: left }) : t("{done} of {all} albums ready.", { done: count("done"), all: items.length }),
  ].filter(Boolean).join(" "));

  const ready = count("done") + count("partial") > 0;
  const stuck = !left && count("partial") + count("failed") > 0;
  actions(
    bringBack(latest.removed, () => api().undo_remove().then(heartbeat)),
    left > 1 ? button(t("Stop all"), () => api().stop_all().then(heartbeat)) : null,
    latest.blocked ? button(t("Try now"), () => api().resume().then(heartbeat)) : null,
    stuck ? button(t("Update downloader"), updateDownloader) : null,
    stuck ? button(t("Try all again"), () => api().retry_all().then(heartbeat)) : null,
    ready ? button(t("Clear finished"), () => api().clear_finished().then(heartbeat)) : null,
    fixNext("Albums to fix ({n}) \u2192"));
}

// leads to an album whose songs need the user: the first one, or the next after this one
function fixNext(label, id, primary = true) {
  const { items } = latest, at = items.findIndex(i => i.id === id);
  const broken = [...items.slice(at + 1), ...items.slice(0, Math.max(at, 0))].filter(i => i.state === "partial");
  return broken.length ? button(t(label, { n: broken.length }), () => songs(broken[0].id, { artist: broken[0].artist, album: broken[0].title }, at >= 0), primary) : null;
}

const megabytes = bytes => bytes < 1e9 ? `${Math.max(1, Math.round(bytes / 1e6))} MB` : `${(bytes / 1e9).toFixed(1)} GB`;

// measured: about 1.5 MB a song at small quality; 12 s with the pause before each one
function estimate(counts) {
  if (!counts.length || counts.some(c => !c)) return null;  // not all known yet
  const songs = counts.reduce((a, b) => a + b, 0);
  const minutes = Math.max(1, Math.round(songs * 12 / 60));
  const time = minutes < 90 ? `${minutes} min` : `${Math.round(minutes / 60)} h`;
  const mb = songs * ($("small").checked ? 1.5 : 4);
  const size = megabytes(mb * 1e6);
  return el("small", { className: "estimate", textContent: [t(songs > 1 ? "{n} songs" : "{n} song", { n: songs }), t("about {time}", { time }), size].join("  ·  ") });
}

const length = seconds => {
  const whole = Math.round(seconds || 0);  // first, or 59.7 would be 0:60
  return whole ? `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}` : "";
};

// what is wanted, or a video for it, on one line of a comparison
const line = (label, title, detail, seconds, ...marks) => [
  el("small", { className: "label", textContent: label }),
  el("span", { className: "what" }, el("b", { textContent: title }), el("small", { textContent: detail }),
    marks.length ? el("span", { className: "marks" }, ...marks) : null),
  el("span", { className: "time", textContent: length(seconds) })];
const wanted = (song, { artist, album }) => line(t("Looking for"), song.title, `${artist}  \u00b7  ${album}`, song.seconds);
const offered = (video, song) => line(t("Found"), video.title, t("Channel: {name}", { name: video.channel || "?" }), video.seconds, ...marks(video, song));

// what speaks for a video, and against it
function marks(video, song) {
  const off = Math.round(video.seconds - song.seconds), timed = video.seconds && song.seconds;
  const mark = (good, text) => el("small", { className: good ? "good" : "bad", textContent: `${good ? "\u2713" : "\u26a0\ufe0e"} ${text}` });
  return [
    video.own ? mark(true, t("The artist's own channel")) : null,
    timed ? Math.abs(off) <= 2 ? mark(true, t("Same length"))
      : mark(false, t(off > 0 ? "{time} longer" : "{time} shorter", { time: length(Math.abs(off)) })) : null,
    ...(video.versions ?? []).map(name => mark(false, t("Another version: {name}", { name }))),
  ].filter(Boolean);
}
const listen = (id, song, video) => button(`\u25b6\ufe0e ${t("Listen")}`, () => api().listen(id, song.id, video.number));

const ICONS = { have: ["\u25b6\ufe0e", "Play"], phone: ["\ud83d\udcf1", "On your phone"] };
const SONG = { waiting: "Waiting", unwanted: "Left out", missing: "Missing" };

async function play(id, favourites, playlist) {
  try {
    await (playlist === undefined ? api().play(id, !!favourites) : api().play(id, false, playlist));
  } catch (error) {
    return say(t("Cannot play it: {error}", { error: error.message }));
  }
  await heartbeat();
}

// an album of the queue: what it holds, and what can be done about each song
function songs(id, of, replace = false) {
  const cover = art(of.artist, of.album);  // one for the screen's life, or it would blink at each change

  // the cover, and what can be done with the whole album
  const about = found => {
    cover.show();
    const here = found.filter(s => s.state === "have");
    const seconds = found.reduce((sum, s) => sum + (s.seconds || 0), 0);
    const play = el("button", { className: "primary side", textContent: `\u25b6\ufe0e ${t("Play")}`, onclick: () => playFirst(found) });
    const add = addButton(of.album, async () => here.map(s => s.id));
    play.dataset.about = "play";
    add.dataset.about = "add";
    return el("div", { id: "about" }, cover,
      el("h2", { textContent: of.album }),
      el("small", { textContent: of.artist }),
      found.length ? el("small", { textContent: [songCount(found.length),
        seconds ? `${Math.max(1, Math.round(seconds / 60))} min` : ""].filter(Boolean).join("  \u00b7  ") }) : null,
      here.length ? el("div", { className: "buttons" }, play, add) : null);
  };

  const show = async (first = false) => {
    const found = await api().songs(id);
    if (history.at(-1) !== draw) return;
    const refocus = heldHeart($("content"));
    const focused = document.activeElement?.closest?.("#content [data-song]")?.dataset.song;
    const item = latest.items.find(i => i.id === id), pending = item && pendingItems([item]).length;
    const without = (list, yes = true) => api().do_without(id, list.map(s => s.id), yes).then(heartbeat).then(() => history.at(-1) === draw && show());
    const use = async list => {
      for (const s of list) await api().pick_video(id, s.id, s.found.number);
      await heartbeat();
      if (history.at(-1) === draw) show();
    };
    // what the user has to decide comes first
    const missing = found.filter(s => s.state === "missing"), todo = pending ? [] : missing.filter(s => s.found !== undefined);
    const rows = [...missing, ...found.filter(s => s.state !== "missing")].map((s, n) => {
      const row = s.state === "missing" ? el("button", { className: "row compare" }, ...wanted(s, of),
        ...(s.found ? offered(s.found, s) : s.found === null ? line(t("Found"), t("Nothing good found."), "", 0) : []))
        : el("button", { className: "row" },
        el("span", { className: "what" },
          el("b", { textContent: `${s.number}. ${s.title}` }),
          el("small", { textContent: length(s.seconds) })),
        s.id !== latest.playing && ICONS[s.state] ? mark(ICONS[s.state][0], t(ICONS[s.state][1]))
          : el("span", { className: "badge", textContent: s.id === latest.playing ? t(latest.player?.paused ? "Paused" : "Playing") : t(SONG[s.state]) }));
      row.dataset.song = n;
      row.onclick = () => s.state === "have" ? play(s.id) : ["missing", "unwanted"].includes(s.state) ? videos(id, s, of) : null;
      if (s.state === "unwanted") return el("div", { className: "entry" }, row,
        iconButton("\u21b6", t("Look for it again"), () => without([s], false)));
      if (s.state === "missing") return el("div", { className: "entry todo" }, row,
        el("div", { className: "choices" },
          s.found ? listen(id, s, s.found) : null,
          s.found ? button(t("Use this one"), () => use([s])) : null,
          button(t("Other videos"), () => videos(id, s, of)),
          button(t("Do without it"), () => without([s]))));
      if (s.state !== "have") return row;
      row.other_ = () => videos(id, s, of, true);
      return el("div", { className: "entry" }, row,
        addButton(s.title, async () => [s.id]), songHeart(s.id, s.liked), iconButton("\u21c4", t("Wrong song?"), row.other_));
    });
    const held = $("content").contains(document.activeElement) && document.activeElement.dataset.about;
    $("content").className = "album-page";
    $("content").replaceChildren(about(found), el("div", { className: "list" }, ...rows));
    if (held) $("content").querySelector(`[data-about="${held}"]`)?.focus();
    say(todo.length ? [t("Songs to fix: {n}. Use the video found, choose another, or do without the song.", { n: todo.length }),
      item?.error ? t("(download failed: {error})", { error: item.error }) : ""].filter(Boolean).join(" ")
      : item?.note || (rows.length ? "" : t("Still looking for the songs.")));
    const local = !item || item.local || item.state === "done";
    const again = todo.length || item?.state === "failed" ? "Try again" : "Find the missing songs";
    const good = found.filter(s => s.found), bad = found.filter(s => s.found === null);
    actions(
      !pending && bad.length ? button(t("Do without the rest ({n})", { n: bad.length }), () => without(bad)) : null,
      !local && ["failed", "partial"].includes(item.state) ? button(t(again), () => api().retry(id).then(heartbeat), !todo.length)
        : local && !pending && missing.length ? button(t(again), () => api().find_missing(id).then(heartbeat), !todo.length) : null,
      !pending && good.length ? button(t("Use the suggestions ({n})", { n: good.length }), () => use(good), true) : null,
      item ? fixNext("Next album to fix ({n}) \u2192", id, pending || !missing.length) : null);
    if (first || focused) $("content").querySelector(`[data-song="${focused ?? 0}"]`)?.focus();
    refocus();
  };
  const draw = () => {
    $("heading").textContent = `${of.artist} \u2013 ${of.album}`;
    show(true);
  };
  draw.live = show;
  screen(draw, { replace });
}

async function videos(id, song, of, replacing) {
  if (working) return;
  const found = await busy(t("Looking for {name}...", { name: song.title }), () => api().videos(id, song.id));
  if (!found) return;
  screen(() => {
    $("heading").textContent = song.title;
    const good = found.filter(v => v.likely), others = found.filter(v => !v.likely);
    say([good.length ? "" : t("Nothing good found."),
      replacing ? t("The file you have is deleted once the new one has downloaded.") : ""].filter(Boolean).join(" "));
    const pick = async n => {
      const trail = history;  // another tab may be shown by the time this ends
      await api().pick_video(id, song.id, n);
      trail.pop();  // back to the songs
      await heartbeat();
      if (history === trail) redraw();
    };
    const row = v => el("div", { className: "entry" },
      el("button", { className: "row compare", onclick: () => pick(v.number) }, ...offered(v, song)),
      listen(id, song, v), button(t("Use this one"), () => pick(v.number)));
    const list = el("div", { className: "list" }, ...good.map(row));
    if (others.length) list.append(button(t("Show the others ({n})", { n: others.length }), event => {
      event.target.replaceWith(...others.map(row));
      (list.querySelectorAll(".row")[good.length]).focus();
    }));
    $("content").append(el("div", { className: "compare wanted" }, ...wanted(song, of)), list);
    list.querySelector("button")?.focus();
  });
}

function cancel() {
  api().cancel();
  say(t("Stopping after this song..."));
}

// -- copying --

const copied = ({ to, result }) => t(to === "phone" ? "Copied {n} songs to the phone." : "Copied {n} songs to this computer.", { n: result.copied });

async function copyToPhone(pairs) {
  if (working || !pairs.length) return;
  if (!phoneSet) return openSettings();
  await startCopy(() => api().to_phone(pairs));
}

// either way; the Phone screen shows how it goes
async function startCopy(start) {
  try {
    await start();
  } catch (error) {
    return say(error.message);
  }
  await heartbeat();
  showTab("phone");
  screen(phoneScreen, { reset: true });
}

// -- library --

async function openSongs({ artist, album }) {
  if (working) return;
  const mine = drawn;
  const id = await api().open_album(artist, album);
  if (drawn !== mine) return;
  if (id === null) return say(t("The songs of this album are not known. Search the artist to download it."));
  await heartbeat();
  if (drawn === mine) songs(id, { artist, album });
}

async function playAlbum({ artist, album, favourites }) {
  const id = favourites ? null : await api().open_album(artist, album);
  await playFirst(favourites ? await api().favourite_songs() : id === null ? [] : await api().songs(id), favourites);
}

// from the first of these songs that is here
async function playFirst(songs, favourites) {
  const first = songs.find(s => s.state === "have");
  if (!first) return say(t("No song of this album can be played."));
  // the same song may be playing as part of the other list
  const other = !!latest.player?.favourites !== !!favourites || latest.player?.playlist != null;
  if (first.id !== latest.playing || latest.player?.paused || other) await play(first.id, favourites);
}

async function toComputer(pairs) {
  if (!working) await startCopy(() => api().to_computer(pairs));
}

// what each side says about the other
const onPhone = r => r.both < r.computer ? t("{n} of {all} on phone", { n: r.both, all: r.computer }) : t("On your phone");

const about = (r, songs) => [r.artist, t(songs > 1 ? "{n} songs" : "{n} song", { n: songs }),
  r.missing ? t("{n} missing", { n: r.missing }) : ""].filter(Boolean).join("  ·  ");

const pair = r => [r.artist, r.album];

// taking albums off this computer, and back; both draw the screen again
async function removeFiles(rows, sent = false) {
  const buttons = [...$("actions").querySelectorAll("button")];
  buttons.forEach(b => { b.disabled = true; });  // the first press counts
  const mine = drawn;
  let gone;
  try {
    gone = await api().remove_files(rows.map(pair), sent);
  } catch (error) {
    buttons.forEach(b => { b.disabled = false; });
    return drawn === mine ? say(error.message) : undefined;
  }
  if (drawn !== mine) return heartbeat();
  await heartbeat();
  await redraw();
  say(t("Removed {n} songs from this computer.", { n: gone }));
}
function bringBack(name, undo) {
  if (!name) return null;
  const node = button(t("↶ Bring back {name}", { name }), undo);
  node.className = "undo";
  return node;
}
const bringFilesBack = () => bringBack(latest.removed_files, async () => {
  try {
    await api().undo_remove_files();
  } catch (error) {
    return say(error.message);
  }
  await heartbeat();
  await redraw();
});

// how much of an album is missing: over, and up to, this share
const SHARES = [["All ({n})", 0, 1], ["Up to 25% missing ({n})", 0, .25], ["25\u201350% missing ({n})", .25, .5], ["Over 50% missing ({n})", .5, 1]];
let share = 0;  // the one chosen

// albums that lack songs, wherever the rest of them is: to complete, or to remove
async function incomplete() {
  $("heading").textContent = t("Incomplete albums");
  $("filter").hidden = false;
  incomplete.live = null;  // the last visit's
  const mine = drawn;
  const load = async () => (await api().library()).filter(r => r.missing).sort((a, b) => a.missing / a.songs - b.missing / b.songs);
  let rows = await load();
  if (drawn !== mine) return;
  if (!rows.length) { actions(bringFilesBack()); return say(t("No album has songs missing.")); }
  if (rows.some(r => r.phone)) say(t("To remove an album from the phone, delete it in VLC and then read the phone again."));
  const within = ([, over, upTo]) => r => r.missing / r.songs > over && r.missing / r.songs <= upTo;
  const name = r => `${r.artist}|${r.album}`;
  let shown = [], awaited = 0;
  const update = () => {
    const chosen = selected.size ? [...selected] : shown;
    const lacking = chosen.filter(r => !coming(r));
    const here = [...selected].filter(r => r.computer);
    actions(
      bringFilesBack(),
      lacking.length ? estimate([lacking.reduce((sum, r) => sum + r.missing, 0)]) : null,
      here.length ? button(t("Remove {n} from computer", { n: here.length }), () => removeFiles(here)) : null,
      lacking.length ? button(t("Find missing songs ({n})", { n: lacking.length }), async event => {
        event.target.disabled = true;  // the first press counts
        const added = await api().find_all_missing(lacking.map(pair));
        await heartbeat();
        if (drawn !== mine) return;
        draw();
        say(t(added > 1 ? "Added {n} albums to Downloads. Keep browsing." : "Added {n} album to Downloads. Keep browsing.", { n: added }));
      }, true) : null);
  };
  const row = r => {
    const picture = art(r.artist, r.album);
    seenCovers.observe(picture);
    const node = el("button", { className: "row" },
      el("span", { className: "tick" }),
      picture,
      el("span", { className: "what" },
        el("b", { textContent: r.album }),
        el("small", { textContent: [r.artist, t("{n} of {all} songs missing", { n: r.missing, all: r.songs }), `${Math.round(100 * r.missing / r.songs)}%`].join("  \u00b7  ") }),
        el("small", { className: "queued", hidden: true })),
      r.computer ? mark("\ud83d\udcbb", t("On this computer")) : null,
      r.phone ? mark("\ud83d\udcf1", t("On your phone")) : null);
    node.dataset.ref = name(r);
    node.setAttribute("aria-pressed", selected.has(r));
    node.open = () => openSongs(r);
    node.onclick = () => {
      selected.has(r) ? selected.delete(r) : selected.add(r);
      node.setAttribute("aria-pressed", selected.has(r));
      update();
    };
    return el("div", { className: "entry" }, node, iconButton("\u266b", t("Songs"), node.open));
  };
  const list = el("div", { className: "list" });
  const chips = SHARES.map((range, n) => button("", () => { share = n; draw(); }));
  const draw = (kept = new Set()) => {
    const wanted = plain($("filter").value.trim());
    shown = rows.filter(within(SHARES[share])).filter(r => plain(`${r.artist} ${r.album}`).includes(wanted));
    selected = new Set(shown.filter(r => kept.has(name(r))));  // nothing out of sight is ever removed
    awaited = rows.filter(coming).length;
    chips.forEach((chip, n) => { chip.textContent = t(SHARES[n][0], { n: rows.filter(within(SHARES[n])).length }); });
    chips.forEach((chip, n) => n === share ? chip.setAttribute("aria-current", "true") : chip.removeAttribute("aria-current"));
    seenCovers.disconnect();
    list.replaceChildren(...(shown.length ? shown.map(row) : [el("p", { className: "empty", textContent: t("Nothing matches.") })]));
    markQueued();
    update();
  };
  incomplete.live = async () => {
    const before = awaited;
    awaited = rows.filter(coming).length;
    if (awaited >= before) return update();
    const fresh = await load();  // a download ended: it may be complete now
    if (drawn !== mine) return;
    rows = fresh;
    const focused = document.activeElement?.dataset.ref;
    draw(new Set([...selected].map(name)));
    if (focused) [...list.querySelectorAll(".row")].find(n => n.dataset.ref === focused)?.focus();
  };
  $("content").replaceChildren(el("div", { className: "chips" }, ...chips), list);
  $("filter").oninput = () => draw();
  draw();
}

// what a device holds, in one line
function device(title, rows, place, size) {
  const some = rows.filter(r => r[place]), total = field => some.reduce((sum, r) => sum + r[field], 0);
  const count = (n, one, many) => t(n === 1 ? one : many, { n: n.toLocaleString(document.documentElement.lang) });
  return el("div", { className: "device" }, el("b", { textContent: title }),
    el("small", { textContent: [
      count(new Set(some.map(r => r.artist)).size, "{n} artist", "{n} artists"), count(some.length, "{n} album", "{n} albums"),
      count(total(place), "{n} song", "{n} songs"), some.length ? megabytes(total(size)) : ""].filter(Boolean).join("  \u00b7  ") }));
}

// -- beside the Library, on a wide window: what plays, and the songs of the album chosen --

const narrow = matchMedia("(max-width: 860px)");  // no room for a column: the play bar stays below
let column = false;  // chosen in Settings
const docked = () => !$("side").hidden;
let chosen;        // the album whose songs are beside the Library
let followed;      // the album playing that was chosen already
let onlyArtist = "";  // whose albums the Library shows; empty for all
let bare = false;  // a Library with nothing to play has no column
let sideSongs;     // what the column's list was drawn from

const sameAlbum = (a, b) => !!a && !!b && a.artist === b.artist && a.album === b.album;

// the play bar is one: it moves into the column, and back below the screen
function dock() {
  const on = history.at(-1) === library && column && !narrow.matches && !bare;
  $("stage").classList.toggle("library", history.at(-1) === library);
  $("stage").classList.toggle("filtered", [library, incomplete, phoneScreen].includes(history.at(-1)));
  $("stage").classList.toggle("split", on);
  $("side").hidden = !on;
  if (on) $("side-player").append($("player"));
  else if ($("player").parentElement === $("side-player")) $("stage").after($("player"));
  markViews();
}

narrow.onchange = () => {
  if (!isFull()) closeSheet();
  dock();
  choose(chosen);
};

function choose(album) {
  chosen = album;
  for (const node of document.querySelectorAll(".album")) {
    node.firstChild.toggleAttribute("aria-current", docked() && sameAlbum(node.album, album));
  }
  showSide();
}

async function showSide() {
  const album = chosen;
  if (!docked() || !album) return;
  if (!sameAlbum($("side-of").album, album)) {
    $("side-of").album = album;
    if (album.favourites) {
      $("side-art").replaceChildren(el("span", { className: "art-box", innerHTML: HEART }));
    } else {
      const box = art(album.artist, album.album);
      $("side-art").replaceChildren(box);
      box.show();
    }
    $("side-album").textContent = $("side-title").textContent = album.favourites ? t("Favourites") : album.album;
    $("side-artist").textContent = album.artist;
    $("side-songs").replaceChildren();
    sideSongs = "";
  }
  const id = album.favourites ? null : await api().open_album(album.artist, album.album);
  const songs = album.favourites ? await api().favourite_songs() : id === null ? [] : await api().songs(id);
  if (!sameAlbum(chosen, album)) return;  // another one was chosen meanwhile
  const paused = !!latest.player?.paused;
  const drawing = JSON.stringify([songs, latest.playing, paused, t("Playing")]);
  if (drawing === sideSongs) return;
  sideSongs = drawing;
  const focused = document.activeElement?.closest?.("#side-songs [data-song]")?.dataset.song;
  const rows = songs.map((s, n) => songRow(s, n, album.favourites, () => openSongs(album)));
  const refocus = heldHeart($("side-songs"));
  $("side-songs").replaceChildren(...(rows.length ? rows
    : [el("p", { className: "empty", textContent: t("The songs of this album are not known. Search the artist to download it.") })]));
  if (focused) $("side-songs").querySelector(`[data-song="${focused}"]`)?.focus();
  refocus();
}

$("side-play").onclick = () => chosen && playAlbum(chosen);
$("side-details").onclick = () => chosen && openSongs(chosen);

// a round photo, or a cover of one of their albums when there is none
function face(artist, album) {
  const box = el("span", { className: "face", textContent: [...artist][0].toUpperCase() });
  box.show = async () => {
    const url = await api().artist_picture(artist) || await api().cover(artist, album);
    if (url) box.replaceChildren(image(url, ""));
  };
  return box;
}

// what each device holds, the artists, and the albums on this computer to play
async function library() {
  $("heading").textContent = t("Library");
  $("filter").hidden = false;
  $("more").hidden = false;
  $("duplicates").hidden = true;
  $("suspects").hidden = false;
  library.live = null;  // the last visit's
  const mine = drawn;
  const all = await api().library();
  if (drawn !== mine) return;
  started ||= all.length > 0;
  const rows = all.filter(r => r.computer), lacking = all.filter(r => r.missing), left = lacking.filter(r => !coming(r));
  bare = !rows.length;
  dock();
  const devices = all.length ? el("div", { className: "devices" },
    device("\ud83d\udcbb " + t("On this computer"), all, "computer", "computer_total"),
    phoneSet || all.some(r => r.phone) ? device("\ud83d\udcf1 " + t("On your phone"), all, "phone", "phone_size") : null) : "";
  const summary = lacking.length ? el("div", { className: "summary" },
    el("span", {}, t(lacking.length > 1 ? "{n} albums have songs missing" : "{n} album has songs missing", { n: lacking.length }),
      left.length ? estimate([left.reduce((sum, r) => sum + r.missing, 0)]) : null),
    button(t("Show them"), () => screen(incomplete)),
    left.length ? button(t("Complete all"), async event => {
      event.target.disabled = true;  // the first press counts
      await api().find_all_missing(left.map(pair));
      await heartbeat();
      if (drawn === mine) openTab("downloads");  // to follow it, or stop it
    }, true) : null) : "";
  $("content").replaceChildren(devices, summary);
  $("filter").hidden = !rows.length;
  if (!rows.length) return say(t("Nothing here yet. Search an artist to start."));
  seenCovers.disconnect();
  // built once, then only shown and hidden
  const cards = rows.map(r => {
    const picture = art(r.artist, r.album);
    seenCovers.observe(picture);
    const card = el("button", { className: "card", onclick: () => !docked() ? openSongs(r) : choose(r) },
      picture,
      el("b", { textContent: r.album }),
      el("small", { textContent: r.artist }),
      r.missing ? el("small", { textContent: t("{n} missing", { n: r.missing }) }) : null);
    const start = el("button", { className: "play tip side", ariaLabel: t("Play"), tabIndex: -1,
      onclick: () => { choose(r); playAlbum(r); } });
    start.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${PLAY}"/></svg>`;
    const like = heart(r.liked, async () => {
      r.liked = await api().like_album(r.artist, r.album);
      setHeart(like, r.liked);
      arrange();
    });
    const node = el("div", { className: "album" }, card, start, addButton(r.album, () => albumSongs(r)), like);
    node.album = r;
    return node;
  });
  const names = [...new Map([...rows].reverse().map(r => [plain(r.artist), r.artist])).values()].sort((a, b) => a.localeCompare(b));  // however it is spelled
  if (!names.includes(onlyArtist)) onlyArtist = "";
  const who = (name, picture, label) => {
    const node = el("button", { onclick: () => { onlyArtist = name; draw(); } }, picture, el("span", { textContent: label }));
    node.artist = name;
    return node;
  };
  const people = names.map(name => {
    const picture = face(name, rows.find(r => r.artist === name).album);
    seenCovers.observe(picture);
    return who(name, picture, name);
  });
  const artists = el("div", { id: "artists", role: "group", ariaLabel: t("Artists") },
    who("", el("span", { className: "face", textContent: rows.length }), t("All")), ...people);
  artists.onwheel = event => {  // a mouse wheel only goes up and down
    if (artists.scrollWidth <= artists.clientWidth || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
    event.preventDefault();
    artists.scrollLeft += event.deltaY;
  };
  // the favourite songs come first, as one more album, while there are any
  const count = el("small");
  const favourite = el("div", { className: "album" },
    el("button", { className: "card favourites",
      onclick: () => !docked() ? screen(favouritesScreen) : choose(FAVOURITES) },
      el("span", { className: "art-box", innerHTML: HEART }), el("b", { textContent: t("Favourites") }), count),
    el("button", { className: "play tip side", ariaLabel: t("Play"), tabIndex: -1,
      innerHTML: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${PLAY}"/></svg>`,
      onclick: () => { choose(FAVOURITES); playAlbum(FAVOURITES); } }));
  favourite.album = FAVOURITES;
  let liked = 0;  // favourite songs on this computer
  const grid = el("div", { className: "grid" }, ...cards);
  const nothing = el("p", { className: "empty", textContent: t("Nothing matches.") });
  const draw = () => {
    const wanted = plain($("filter").value.trim());
    for (const node of cards) {
      const r = node.album;
      node.hidden = !(plain(`${r.artist} ${r.album}`).includes(wanted) && (!onlyArtist || plain(r.artist) === plain(onlyArtist)));
    }
    favourite.hidden = !!wanted || !!onlyArtist;
    for (const node of artists.children) node.setAttribute("aria-pressed", node.artist === onlyArtist);
    nothing.hidden = cards.some(node => !node.hidden);
  };
  // the favourite albums go before the others, each group in the Library's order
  const arrange = () => {
    // without a favourite song its card is not there at all
    const order = [...(liked ? [favourite] : []), ...cards.filter(n => n.album.liked), ...cards.filter(n => !n.album.liked)];
    if (!liked) favourite.remove();
    if (order.every((node, i) => grid.children[i] === node)) return;
    const focused = document.activeElement;  // moving a card would lose it
    grid.append(...order);
    if (grid.contains(focused)) focused.focus();
  };
  const tally = async () => {
    liked = hearts ? (await api().favourite_songs()).length : 0;
    count.textContent = t(liked > 1 ? "{n} songs" : "{n} song", { n: liked });
    arrange();
    draw();
  };
  // the album playing is chosen when it changes; after that the choice is the user's
  const follow = () => {
    const player = latest.player;
    const now = player && (player.favourites ? FAVOURITES : { artist: player.artist, album: player.album });
    const key = now ? `${now.artist}|${now.album}|${!!now.favourites}` : "";
    if (key !== followed) {
      followed = key;
      chosen = now?.favourites ? FAVOURITES : rows.find(r => sameAlbum(r, now)) ?? chosen;
    }
    choose(chosen?.favourites && liked ? FAVOURITES : rows.find(r => sameAlbum(r, chosen))
      ?? rows.find(r => r.liked) ?? rows[0]);  // else the first one on screen
  };
  arrange();
  $("content").replaceChildren(devices, summary, artists, grid, nothing);
  $("filter").oninput = draw;
  draw();
  await tally();
  if (drawn !== mine) return;
  library.live = async () => { await tally(); if (drawn === mine) follow(); };
  follow();
}

// moving music to the iPhone, apart from playing it
async function phoneScreen() {
  $("heading").textContent = t("Phone");
  $("toast").hidden = true;  // this screen says it all
  $("info").hidden = false;
  $("info").ariaLabel = t("Send albums to your iPhone through VLC, a free app. Keep VLC open on the phone while sending.");
  $("filter").hidden = false;
  $("more").hidden = false;
  $("duplicates").hidden = false;
  $("suspects").hidden = true;
  const last = latest.copy;
  if (last.result) say([copied(last), ...last.result.failed.slice(0, 8)].join("\n"));
  const mine = drawn;
  const [rows, strays] = await Promise.all([api().library(), api().strays()]);
  if (drawn !== mine) return;
  $("filter").hidden = !rows.length;
  const waiting = rows.filter(r => r.computer && r.both < r.computer);
  const after = () => $("remove-sent").checked ? t("then removed from this computer") : "";
  // a button's text with how much it would move
  const weigh = (text, list, field) => {
    const bytes = list.reduce((sum, r) => sum + (r[field] || 0), 0);
    return bytes ? `${text.replace(/ →$/, "")}  ·  ${megabytes(bytes)}${text.endsWith("→") ? " →" : ""}` : text;
  };
  const matches = r => plain(`${r.artist} ${r.album}`).includes(plain($("filter").value.trim()));
  const picked = side => [...selected].filter(k => k[0] === side).map(k => rows[k.slice(1)]);
  const update = () => {
    // what the phone has already can only leave the computer
    const { running, to } = latest.copy;  // more can follow the copy that runs
    const up = running && to !== "phone" ? [] : picked("c").filter(r => r.both < r.computer);
    const down = running && to !== "computer" ? [] : picked("p");
    const sent = running ? [] : picked("c").filter(r => r.both >= r.computer && matches(r));  // nothing out of sight is removed
    actions(
      running ? button(t("Stop copying"), cancel) : bringFilesBack(),
      up.length ? el("small", { className: "estimate", textContent: after() }) : null,
      down.length ? button(weigh(t("\u2190 Copy {n} to computer", { n: down.length }), down, "phone_size"), () => toComputer(down.map(pair)), !up.length) : null,
      sent.length ? button(t("Remove {n} from computer", { n: sent.length }), () => removeFiles(sent, true)) : null,
      up.length ? button(weigh(t("Copy {n} to phone \u2192", { n: up.length }), up, "computer_size"), () => copyToPhone(up.map(pair)), true) : null);
  };
  // the question this screen answers first: what has not reached the phone yet?
  const summary = () => {
    if (!phoneSet) return el("div", { className: "summary" },
      el("span", { textContent: t("Set up your phone in \u2699 Settings.") }),
      button(t("Set up your phone"), openSettings, true));
    if (!rows.some(r => r.computer)) return null;
    if (latest.copy.running || (latest.copy.left && latest.copy.to === "phone")) return null;
    if (!waiting.length) return strays.songs ? null : el("div", { className: "summary" },
      el("span", { textContent: t("\u2713 Everything on this computer is on your phone too.") }));
    const bytes = waiting.reduce((sum, r) => sum + r.computer_size, 0), lacking = waiting.filter(r => r.missing).length;
    return el("div", { className: "summary todo" },
      el("span", {}, t(waiting.length > 1 ? "{n} albums are not on your phone yet" : "{n} album is not on your phone yet", { n: waiting.length }),
        el("small", { textContent: [bytes ? megabytes(bytes) : "", lacking ? t("{n} with songs missing", { n: lacking }) : "", after()].filter(Boolean).join("  \u00b7  ") })),
      button(t("Send to phone \u2192"), () => copyToPhone(waiting.map(pair)), true));
  };
  const left = () => !strays.songs ? null : el("div", { className: "summary strays" },
    el("span", {}, t(strays.songs > 1 ? "{n} songs on this computer belong to no known album, so they cannot be sent"
      : "{n} song on this computer belongs to no known album, so it cannot be sent", { n: strays.songs }),
      el("small", { textContent: strays.folders.slice(0, 3).join("  \u00b7  ") + (strays.folders.length > 3 ? "  \u2026" : "") })),
    button(t("Open folder"), () => api().open_folder()));
  const cutShort = () => !latest.copy.left || latest.copy.running ? null : el("div", { className: "summary todo unfinished" },
    el("span", { textContent: unfinished(latest.copy) }),
    button(t("Forget it"), async () => { await api().forget_copy(); await heartbeat(); redraw(); }),
    button(t("Continue"), () => startCopy(() => api().resume_copy()), true));
  // built once and only updated, so the spinner keeps turning
  const albumsDone = el("b"), current = el("small"), fill = el("i");
  const transfer = el("div", { className: "summary transfer", role: "status" },
    el("span", { className: "spinner" }),
    el("span", {}, albumsDone, current, el("span", { className: "bar live" }, fill)));
  let copying = latest.copy.running;
  const showCopy = () => {
    const { running, text, album = 1, albums, done, total } = latest.copy;
    transfer.hidden = !running;
    if (running) {
      albumsDone.textContent = albums ? t("{done} of {all} albums copied", { done: album - 1, all: albums }) : "";
      current.textContent = total ? `${text}  \u00b7  ${t("Song {n} of {all}", { n: done + 1, all: total })}` : text;
      fill.style.width = `${albums ? 100 * (album - 1 + (total ? done / total : 0)) / albums : 0}%`;
    }
  };
  phoneScreen.live = () => {
    showCopy();
    if (copying === latest.copy.running) return;
    copying = latest.copy.running;
    if (copying) say("");
    draw();
    update();
  };
  const intro = phoneSet ? el("p", { id: "ready", hidden: true }) : null;
  const row = (side, index) => {
    const r = rows[index], key = side + index, mine = side === "c";
    const songs = mine ? r.computer : r.phone;
    const idle = !mine && r.both >= r.phone;  // nothing to copy back
    const picture = art(r.artist, r.album);
    seenCovers.observe(picture);
    const node = el("button", { className: `row${mine && r.both < r.computer ? " waiting" : ""}` },
      idle ? null : el("span", { className: "tick" }),
      picture,
      el("span", { className: "what" },
        el("b", { textContent: r.album }),
        el("small", { textContent: about(r, songs) })),
      mine ? r.both ? mark(r.both < r.computer ? `${r.both}/${r.computer} \ud83d\udcf1` : "\ud83d\udcf1", onPhone(r)) : null
        : r.computer ? mark("\ud83d\udcbb", t("On this computer")) : null);
    if (!idle) node.setAttribute("aria-pressed", selected.has(key));
    node.open = () => openSongs(r);
    node.onclick = idle ? node.open : () => {
      if (working) return;
      selected.has(key) ? selected.delete(key) : selected.add(key);
      node.setAttribute("aria-pressed", selected.has(key));
      update();
    };
    return el("div", { className: "entry" }, node,
      iconButton("\u266b", t("Songs"), node.open));
  };
  const column = (title, side, field, wanted, empty, extra) => {
    const late = i => side === "c" && rows[i].both < rows[i].computer ? 0 : 1;  // the waiting ones first
    const shown = rows.map((r, i) => i).filter(i => rows[i][field] && plain(`${rows[i].artist} ${rows[i].album}`).includes(wanted))
      .sort((a, b) => late(a) - late(b));
    return el("section", { className: "column" },
      el("div", { className: "column-head" }, el("h3", { textContent: `${title} (${shown.length})` }), extra),
      shown.length ? el("div", { className: "list" }, ...shown.map(i => row(side, i)))
        : el("p", { className: "empty", textContent: wanted ? t("Nothing matches.") : empty }));
  };
  const draw = () => {
    const wanted = plain($("filter").value.trim());
    seenCovers.disconnect();
    showCopy();
    $("content").replaceChildren(...[intro, transfer, cutShort(), summary(), left(), el("div", { className: "columns" },
      column("\ud83d\udcbb " + t("On this computer"), "c", "computer", wanted, t("Nothing waiting here.")),
      column("\ud83d\udcf1 " + t("On your phone"), "p", "phone", wanted,
        phoneSet ? t("Press \u21bb to read the phone.") : "",  // the summary says it
        phoneSet ? el("button", { className: "quiet icon tip", textContent: "\u21bb", ariaLabel: t("Read the phone again"), onclick: syncPhone }) : null))].filter(Boolean));
  };
  $("filter").oninput = () => { draw(); update(); };
  draw();
  update();
  showReady();
  checkPhone();  // slow when it is off, so nothing waits for it
}

async function syncPhone() {
  const text = await busy(t("Reading the phone..."), () => api().sync());
  if (text) { redraw(); say(text); }
}
$("duplicates").onclick = async () => {
  $("more").open = false;
  const lines = await busy(t("Looking..."), () => api().duplicates());
  if (!lines) return;
  screen(() => {
    $("heading").textContent = t("Duplicates on the phone");
    say(lines.length ? [t("Delete the extra ones in VLC."), ...lines].join("\n") : t("None found."));
  });
};
$("suspects").onclick = async () => {
  $("more").open = false;
  const lines = await busy(t("Looking..."), () => api().suspects());
  if (!lines) return;
  screen(() => {
    $("heading").textContent = t("Suspect albums");
    say(lines.length ? [t("Same songs under different names: download them again to check."), ...lines].join("\n") : t("None found."));
  });
};
$("update").onclick = () => { $("more").open = false; updateDownloader(); };
$("folder").onclick = () => api().open_folder();
$("choose-folder").onclick = async () => {
  const chosen = await api().choose_folder();
  if (chosen) $("library-dir").value = chosen;  // kept by Save, like the rest
};

// -- settings --

function fill(s) {
  $("library-dir").value = s.library_dir;
  $("host").value = s.phone_host;
  $("small").checked = s.small;
  $("auto-copy").checked = s.auto_copy;
  $("remove-sent").checked = s.remove_sent;
  $("favourites").checked = hearts = !!s.favourites;
  document.body.classList.toggle("hearts", hearts);
  $("playlists").checked = listsOn = !!s.playlists;
  $("go-playlists").hidden = !listsOn;
  document.body.classList.toggle("lists-on", listsOn);
  $("side-column").checked = column = !!s.side_column;
  phoneSet = !!s.phone_host;
  started = s.started;
  words = s.words;
  document.documentElement.lang = s.lang;
  $("language").replaceChildren(el("option", { value: "", textContent: t("Automatic") }),
    ...Object.entries(s.languages).map(([value, textContent]) => el("option", { value, textContent })));
  $("language").value = s.language;
  $("theme").replaceChildren(...Object.entries(s.themes).map(([value, textContent]) => el("option", { value, textContent })));
  $("theme").value = theme = s.theme;
  appearance = s.appearance ?? "";
  look = { accent: s.look?.accent || "#8b5cf6", accent2: s.look?.accent2 || "#ec4899",
    blur:s.look?.blur ?? 3, veil: s.look?.veil ?? 70, picture: s.look?.picture ?? "" };
  paint(theme);
  translatePage();
  ffmpeg = s.ffmpeg;
  selfUpdating = !!s.updates_itself;
}

let theme = "";  // the saved one: the dialog shows others while choosing
let look;        // the saved colours and picture of the custom theme
const paint = (name, chosen = look) => {
  document.documentElement.dataset.theme = name;
  $("customize").hidden = name !== "custom";
  colour(name === "custom" ? chosen : name === "cover" ? coverLook : null);
  backdrop(name === "custom" ? chosen : null);
};
$("theme").onchange = () => {
  paint($("theme").value);
  if ($("theme").value === "custom") $("customize").click();  // its colours are chosen right away
};
$("customize").onclick = () => $("settings").close("customize");

// -- the custom theme: two colours and a picture are chosen, the rest follows --

const rgb = hex => [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16));
const mix = (hex, other, part) => "#" + rgb(hex).map((v, i) => Math.round(v + (rgb(other)[i] - v) * part).toString(16).padStart(2, "0")).join("");
const light = hex => rgb(hex).map(v => v / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
  .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
const contrast = (a, b) => (Math.max(light(a), light(b)) + .05) / (Math.min(light(a), light(b)) + .05);
const darkComputer = matchMedia("(prefers-color-scheme: dark)");

// towards black or white until it can be read on the background
function readable(hex, background) {
  const towards = light(background) > .5 ? "#000000" : "#ffffff";
  let part = 0;
  while (part < 1 && contrast(mix(hex, towards, part), background) < 3) part = Math.min(part + .05, 1);
  return mix(hex, towards, part);
}

// -- light or dark: the computer's, until Settings says otherwise --

let appearance = "";  // "light", "dark", or empty to follow the computer
const isDark = () => appearance ? appearance === "dark" : darkComputer.matches;

function showScheme() {
  const paper = document.documentElement.dataset.theme === "paper";  // it is always light
  document.documentElement.style.colorScheme = paper ? "" : appearance;
  $("appearance").disabled = paper;
  $("appearance").textContent = !paper && isDark() ? `\ud83c\udf19 ${t("Dark")}` : `\u2600\ufe0f ${t("Light")}`;  // how it is now
}

// after light or dark changes, what is on screen is worked out again
const repaint = () => $("look").hidden ? paint(document.documentElement.dataset.theme) : preview();
darkComputer.onchange = repaint;

$("appearance").onclick = () => {  // shown at once, kept by Save
  const wanted = isDark() ? "light" : "dark";
  appearance = (wanted === "dark") === darkComputer.matches ? "" : wanted;  // back to the computer's: follow it again
  repaint();
};

const COLOURED = ["--bg", "--card", "--line", "--accent", "--accent2", "--on-accent"];

// with no colours, the page's own are back; with them, says whether they had to be adjusted
function colour(chosen) {
  showScheme();
  const style = document.documentElement.style;
  if (!chosen) return COLOURED.forEach(name => style.removeProperty(name));
  const dark = isDark();
  const background = mix(dark ? "#101016" : "#f7f7fa", chosen.accent, .05);
  const first = readable(chosen.accent, background), second = readable(chosen.accent2, background);
  const worst = text => Math.min(contrast(text, first), contrast(text, second));
  const deeper = chosen.deeper ?? 0;  // how much more of the colour cards and lines take
  const values = [background,
    mix(dark ? "#1a1a23" : "#ffffff", first, (dark ? .06 : .02) + deeper / 2),
    mix(dark ? "#2a2a36" : "#e6e6ee", first, .12 + deeper),
    first, second, worst("#ffffff") >= 3 ? "#ffffff" : "#17171f"];  // white, as in the other themes, while it reads
  COLOURED.forEach((name, i) => style.setProperty(name, values[i]));
  return first !== chosen.accent.toLowerCase() || second !== chosen.accent2.toLowerCase();
}

// -- the theme from the cover: its two colours are those of what is playing --

const loaded = async url => {
  const picture = new Image();
  await new Promise((done, failed) => { picture.onload = done; picture.onerror = failed; picture.src = url; });
  return picture;
};

// the two colours that stand out in a picture, or none when it is grey
async function coloursOf(url) {
  const size = 48;  // small is enough to tell them, and quick
  const draw = el("canvas", { width: size, height: size }).getContext("2d");
  draw.drawImage(await loaded(url), 0, 0, size, size);
  const data = draw.getImageData(0, 0, size, size).data;
  const hues = Array.from({ length: 24 }, (_, at) => ({ at, weight: 0, sum: [0, 0, 0] }));
  for (let i = 0; i < data.length; i += 4) {
    const pixel = [...data.subarray(i, i + 3)];
    const [r, g, b] = pixel;
    const most = Math.max(...pixel), spread = most - Math.min(...pixel);
    if (spread < 40 || most < 60) continue;  // greys and near black say nothing
    const hue = most === r ? (g - b) / spread : most === g ? 2 + (b - r) / spread : 4 + (r - g) / spread;
    const found = hues[Math.floor(((hue + 6) % 6) * 4) % 24];
    const weight = spread / 255 * (most / 255) ** 2;  // vivid and bright ones count more than a large dark field
    found.weight += weight;
    pixel.forEach((v, n) => found.sum[n] += v * weight);
  }
  const ranked = hues.filter(h => h.weight > size * size * .002).sort((a, b) => b.weight - a.weight);
  if (!ranked.length) return null;
  const hex = h => "#" + h.sum.map(v => Math.round(v / h.weight).toString(16).padStart(2, "0")).join("");
  const apart = h => Math.min(Math.abs(h.at - ranked[0].at), 24 - Math.abs(h.at - ranked[0].at)) >= 3;
  const first = hex(ranked[0]), second = ranked.find(apart);
  return [first, second ? hex(second) : mix(first, "#ffffff", .25)];
}

let coverLook = null;  // none leaves the violet: nothing playing, no cover, or a grey one

// kept up to date with any theme, so it is there as soon as this one is chosen
async function followCover(url) {
  const playing = playingAlbum;
  $("full-wash").style.backgroundImage = url ? `url("${url}")` : "";
  const found = url ? await coloursOf(url).catch(() => null) : null;
  if (playing !== playingAlbum) return;  // another one plays by now
  coverLook = found && { accent: found[0], accent2: found[1], deeper: .05 };
  if (document.documentElement.dataset.theme === "cover") colour(coverLook);
}

// with no picture, the plain background is back
function backdrop(chosen) {
  const url = chosen?.picture || "";
  const wall = $("wallpaper");
  wall.hidden = $("veil").hidden = !url;
  document.body.classList.toggle("pictured", !!url);
  wall.style.backgroundImage = url && `url("${url}")`;
  wall.style.filter = url && chosen.blur ? `blur(${chosen.blur}px)` : "";
  wall.style.inset = url ? `-${chosen.blur * 2}px` : "";  // no pale edges around a blurred picture
  $("veil").style.opacity = url ? chosen.veil / 100 : "";
}

let picture = "";  // the one in the panel, saved or not

const chosenLook = () => ({ accent: $("look-accent").value, accent2: $("look-accent2").value,
  blur:+$("look-blur").value, veil: +$("look-veil").value, picture });
const preview = () => {
  const chosen = chosenLook();
  $("look-adjusted").hidden = !colour(chosen);
  backdrop(chosen);
  $("look-remove").hidden = !picture;
  $("look-blur").disabled = $("look-veil").disabled = !picture;
};
$("look-accent").oninput = $("look-accent2").oninput = preview;
$("look-blur").oninput = $("look-veil").oninput = preview;

// no larger than a screen needs; done here, so Python only has to keep it
async function shrink(file) {
  const url = URL.createObjectURL(file);
  const bitmap = await loaded(url).finally(() => URL.revokeObjectURL(url));
  const scale = Math.min(1, 2560 / Math.max(bitmap.width, bitmap.height));
  const canvas = el("canvas", { width: Math.round(bitmap.width * scale), height: Math.round(bitmap.height * scale) });
  const draw = canvas.getContext("2d");
  draw.fillStyle = getComputedStyle(document.body).backgroundColor;  // what shows where it is see-through
  draw.fillRect(0, 0, canvas.width, canvas.height);
  draw.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/jpeg", .85);
}

$("look-choose").onclick = () => $("look-file").click();
$("look-file").onchange = async event => {
  const file = event.target.files[0];
  event.target.value = "";  // the same file can be chosen again
  if (!file) return;
  $("look-unreadable").hidden = true;
  try {
    picture = await shrink(file);
  } catch {
    $("look-unreadable").hidden = false;
  }
  if (!$("look").hidden) preview();
};
$("look-remove").onclick = () => { picture = ""; preview(); $("look-choose").focus(); };

function openLook() {
  $("look-accent").value = look.accent;
  $("look-accent2").value = look.accent2;
  $("look-blur").value = look.blur;
  $("look-veil").value = look.veil;
  picture = look.picture;
  $("look-unreadable").hidden = true;
  $("look").hidden = false;
  document.documentElement.dataset.theme = "custom";  // the saved one comes back on Cancel
  preview();
  $("look-accent").focus();
}

function closeLook() {
  $("look").hidden = true;
  paint(theme);
  $("go-settings").focus();
}
$("look-cancel").onclick = closeLook;
$("look-save").onclick = async () => {
  const { accent, accent2, blur, veil } = chosenLook();
  const changed = picture === look.picture ? null : picture;  // it is large: only sent when new
  const s = await busy(t("Saving..."), () => api().save_look(accent, accent2, blur, veil, changed));
  if (s) { fill(s); closeLook(); say(t("Saved.")); }
};

async function openSettings() {
  if (working) return;
  if (!$("look").hidden) closeLook();
  fill(await api().settings());
  $("settings").returnValue = "";
  $("settings").showModal();
}

$("settings").onclose = async () => {
  const chosen = $("settings").returnValue;  // customize saves too, then opens the colours
  if (chosen !== "save" && chosen !== "customize") {
    paint(theme);
    return fill(await api().settings());  // other parts read the boxes
  }
  const kept = chosen === "customize" ? theme : $("theme").value;  // the custom one is kept by its own Save
  const shade = appearance;
  const s = await busy(t("Saving..."), async () => {
    const saved = await api().save_settings($("library-dir").value, $("host").value, $("small").checked, $("auto-copy").checked, $("language").value, kept, $("remove-sent").checked, $("favourites").checked, $("side-column").checked, $("playlists").checked);
    await api().set_appearance(shade);
    return { ...saved, appearance: shade };
  });
  if (!s) { paint(theme); return fill(await api().settings()); }  // refused: what was there still counts
  fill(s);
  if (!listsOn && tab === "playlists") showTab("library");  // turned off from its own screen
  else redraw();
  say(t("Saved.")); checkPhone();
  if (chosen === "customize") openLook();
};

// -- phone --

async function checkPhone() {
  const online = await api().phone_online();
  $("phone").classList.toggle("online", !!online);
  $("phone").title = readiness();
  showReady();
}
const readiness = () => t($("phone").classList.contains("online") ? "Your phone is ready" : "Phone not reachable: open VLC and turn on WiFi Sharing");
function showReady() {
  if (!$("ready")) return;
  $("ready").hidden = $("phone").classList.contains("online");  // then its dot is enough
  $("ready").textContent = readiness();
}
$("phone").onclick = () => openTab("phone");

// -- header --

$("find").onsubmit = async event => {
  event.preventDefault();
  const name = $("artist").value.trim();
  if (!name || working) return;
  showTab("search");
  const found = await busy(t("Looking for {name}...", { name }), () => api().artists(name));
  if (found) { history = [home]; screen(artists(found)); }
};
$("home").onclick = () => { if (!working) { showTab("search"); screen(home, { reset: true }); } };
$("go-search").onclick = () => openTab("search");
$("go-library").onclick = () => openTab("library");
$("go-downloads").onclick = () => openTab("downloads");
$("go-playlists").onclick = () => openTab("playlists");
$("go-settings").onclick = openSettings;
$("back").onclick = back;

// -- keyboard --

// the list the arrows move in
const area = () => sheetOpen() ? "sheet-list" : document.activeElement?.closest?.("#side-songs") ? "side-songs" : "content";
const focusable = () => [...$(area()).querySelectorAll("button:not(:disabled):not(.remove):not(.side)")]
  .filter(node => !node.closest("[hidden]"));

function move(key) {
  const all = focusable();
  if (!all.length) return false;
  const at = all.indexOf(document.activeElement);
  if (at < 0) { all[0].focus(); return true; }
  const from = all[at].getBoundingClientRect();
  let next;
  const column = all[at].closest(".column");
  if (column && (key === "ArrowLeft" || key === "ArrowRight")) {  // across to the other side
    const other = $("content").querySelectorAll(".column")[key === "ArrowRight" ? 1 : 0];
    const far = n => Math.abs(n.getBoundingClientRect().top - from.top);
    next = other === column ? undefined : [...other.querySelectorAll(".row")].sort((a, b) => far(a) - far(b))[0];
  }
  else if (isFull() && (key === "ArrowLeft" || key === "ArrowRight")) {  // the songs run down their columns
    const side = key === "ArrowRight" ? 1 : -1;
    const far = n => { const box = n.getBoundingClientRect(); return Math.abs(box.top - from.top) * 1000 + Math.abs(box.left - from.left); };
    next = all.filter(n => (n.getBoundingClientRect().left - from.left) * side > 4).sort((a, b) => far(a) - far(b))[0];
  }
  else if (key === "ArrowLeft") next = all[at - 1];
  else if (key === "ArrowRight") next = all[at + 1];
  else {  // the nearest one in the next line above or below
    const down = key === "ArrowDown";
    const beyond = all.map(n => [n, n.getBoundingClientRect()])
      .filter(([, box]) => down ? box.top > from.top + 4 : box.top < from.top - 4);
    const gap = box => Math.abs(box.top - from.top) * 1000 + Math.abs(box.left - from.left);
    next = beyond.sort((a, b) => gap(a[1]) - gap(b[1]))[0]?.[0];
    if (!next && !down) ($("filter").hidden ? $("artist") : $("filter")).focus();
  }
  if (next) { next.focus(); next.scrollIntoView({ block: "nearest" }); }
  return true;
}

// a song only ready since the start leaves Space to the button in focus
const spaceIsForMusic = () => !latest.player?.waiting || document.activeElement === document.body;
let spacePauses = false;  // the Space now held down was taken for the music

document.addEventListener("keydown", event => {
  spacePauses = false;
  if (document.querySelector("dialog[open]")) return;  // dialogs handle Enter and Esc
  if (document.activeElement.tagName === "SELECT" && event.key !== "Escape") return;  // it has its own keys
  if (document.activeElement.type === "range" && event.key.startsWith("Arrow")) return;  // so does a slider
  const typing = document.activeElement.tagName === "INPUT";
  const card = document.activeElement.closest?.("#content button, #sheet-list button");
  if (event.key === "Escape") {
    event.preventDefault();
    if (!$("look").hidden) closeLook();
    else if (sheetOpen()) closeSheet();
    else if ($("more").open) $("more").open = false;
    else if (working) return;
    else if (!$("filter").hidden && $("filter").value) { $("filter").value = ""; $("filter").oninput?.(); }
    else if (selected.size) focusable().filter(n => n.getAttribute("aria-pressed") === "true").forEach(n => n.click());
    else if (history.length > 1) back();
    else $("artist").select();
  } else if (event.key.startsWith("Arrow") && (!typing || event.key === "ArrowDown")) {
    if (move(event.key)) event.preventDefault();
  } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    if (!sheetOpen()) ($("actions").querySelector(".primary") ?? $("content").querySelector(".summary .primary"))?.click();
  } else if ((event.key === "Delete" || event.key === "Backspace") && card?.remove_) {
    event.preventDefault();
    card.remove_();
  } else if (event.key.toLowerCase() === "r" && !typing && !event.metaKey && !event.ctrlKey && card?.other_) {
    event.preventDefault();
    card.other_();
  } else if (event.key === "Enter" && card?.open) {
    event.preventDefault();
    card.open();
  } else if (event.key === " " && card?.hasAttribute("aria-pressed")) {
    event.preventDefault();
    card.click();
  } else if ((event.key.toLowerCase() === "p" && !typing || event.key === " " && spaceIsForMusic() && (!typing || document.activeElement.type === "range"))
      && !event.metaKey && !event.ctrlKey && latest.player) {
    event.preventDefault();
    spacePauses = event.key === " ";
    if (!event.repeat) playerDoes(() => api().pause());  // held down, it still counts once
  } else if (event.key === "/" && !typing) {
    event.preventDefault();
    $("artist").select();
  }
});
// a button also clicks when Space is released, which would undo the selection, or press it besides pausing
document.addEventListener("keyup", event => {
  if (event.key === " " && (spacePauses || document.activeElement.hasAttribute("aria-pressed"))) event.preventDefault();
});

window.addEventListener("pywebviewready", async () => {
  fill(await api().settings());
  screen(home, { reset: true });
  setInterval(heartbeat, 500);
  const look = () => { api().look_for_new(); api().look_for_update(); api().look_for_covers(); };  // each once a day at most
  look();
  setInterval(look, 3600000);  // the window may stay open for days
  checkPhone();
  setInterval(checkPhone, 10000);
});
