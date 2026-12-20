const $ = id => document.getElementById(id);
const api = () => window.pywebview.api;

let history = [];      // screens to go back to; each one draws itself
let working = false;
let stoppable = false;  // the running task can be cancelled
let latest = { items: [], copy: {} };  // the last status
let listed = new Map();  // albums in Downloads: "artist|title" to state
let adding = false;
let drawn = 0;          // which drawing of the screen this is
let phoneSet = false;
let selected = new Set();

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

function actions(...buttons) {
  $("actions").replaceChildren(...buttons.filter(Boolean));
}

function button(label, onclick, primary) {
  return el("button", { textContent: label, onclick, className: primary ? "primary" : "" });
}

const HINTS = {
  home: "Type a name and press Enter",
  artists: "Arrows to move  ·  Enter to open  ·  Esc to go back",
  albums: "Arrows to move  ·  Space to select  ·  Enter to download  ·  ⌘/Ctrl+Enter for all  ·  Esc to go back",
  queue: "Arrows to move  ·  Enter to fix or retry  ·  Delete to remove  ·  Esc to go back",
  list: "Arrows to move  ·  Space to select  ·  Esc to go back",
};

function screen(draw, { reset = false, replace = false } = {}) {
  if (reset) history = [];
  if (replace) history.pop();
  history.push(draw);
  redraw();
}

function redraw() {
  drawn++;
  if (latest.playing) api().stop();  // leaving the songs
  selected = new Set();
  $("content").replaceChildren();
  $("content").className = "";
  $("filter").hidden = true;
  $("more").hidden = true;
  $("more").open = false;
  say("");
  actions();
  $("back").hidden = history.length < 2;
  history.at(-1)();
}

async function updateDownloader() {
  if (working) return;
  const text = await busy("Updating the downloader...", () => api().update_downloader());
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
async function busy(message, work, canStop = false) {
  working = true;
  stoppable = canStop;
  if (canStop) actions(button("Cancel", cancel));
  $("back").hidden = true;
  $("go-discover").disabled = $("go-library").disabled = $("go-downloads").disabled = $("go-settings").disabled = true;
  $("artist").disabled = true;
  say(message);
  bar(0, 0);
  try {
    return await work();
  } catch (error) {
    say("Something went wrong: " + error.message);
  } finally {
    working = stoppable = false;
    $("back").hidden = history.length < 2;
    $("go-discover").disabled = $("go-library").disabled = $("go-downloads").disabled = $("go-settings").disabled = false;
    $("artist").disabled = false;
  }
}

const pendingItems = items => items.filter(i => ["waiting", "searching", "downloading"].includes(i.state));

// one heartbeat keeps the header, the top bar and the downloads screen current
async function heartbeat() {
  const before = latest;
  latest = await api().status();
  const { items, copy } = latest;
  const pending = pendingItems(items);
  listed = new Map(items.map(i => [`${i.artist}|${i.title}`, i.state]));
  $("go-downloads").hidden = !items.length && !copy.running;
  const left = pending.length;
  $("count").textContent = left || "\u2713";

  if (working) latest.total ? bar(latest.done, latest.total) : bar(0, 0);
  else if (copy.running) bar(copy.done, copy.total);
  else if (pending.length) bar(items.length - left, items.length);
  else $("progress").hidden = true;

  if (working && latest.text) say(latest.total ? `${latest.text}  (${latest.done}/${latest.total})` : latest.text);
  if (JSON.stringify(before) !== JSON.stringify(latest)) {
    if (history.at(-1) === queue) showQueue();
    history.at(-1).live?.();
  }
  if (before.copy.running && !copy.running && copy.result) {
    say([`Copied ${copy.result.copied} songs to the phone.`, ...copy.result.failed.slice(0, 8)].join("\n"));
  }
  markQueued();
}

const MARKS = { waiting: "↓ In the queue", searching: "↓ In the queue", downloading: "↓ Downloading",
  done: "✓ Downloaded", partial: "Some songs missing", failed: "Download failed" };

function markQueued() {
  for (const node of document.querySelectorAll("[data-ref]")) {
    const state = listed.get(node.dataset.ref);
    node.querySelector(".queued").hidden = !state;
    node.querySelector(".queued").textContent = MARKS[state] ?? "";
  }
}

// -- screens --

function home() {
  $("heading").textContent = "";
  $("hint").textContent = HINTS.home;
  $("content").append(el("div", { className: "welcome" },
    el("strong", { textContent: "What do you want to listen to?" }),
    "Search an artist, pick the albums, take them with you."));
  $("artist").focus();
}

const fans = note => note.replace(/^Deezer, /, "").replace(/\d+/, n => Number(n).toLocaleString());

function artists(found, describe = fans) {
  return () => {
    $("heading").textContent = "Which one?";
    $("hint").textContent = HINTS.artists;
    if (!found.length) return say("No artist found. Check the spelling.");
    const grid = el("div", { className: "grid artists" }, ...found.map((artist, index) =>
      el("button", { className: "card", onclick: () => openArtist(index, artist.name) },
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
    $("heading").textContent = "Discover";
    if (!found.length) say("Nothing to suggest right now.");
    actions(button("Show others", () => discover(true)));
  };
}

async function discover(replace = false) {
  if (working) return;
  const found = await busy("Finding artists you might like...", () => api().discover());
  if (!found) return;
  if (!replace) history = [home];
  screen(discovered(found), { replace });
}

async function openArtist(index, name) {
  if (working) return;
  const found = await busy(`Loading the albums of ${name}...`, () => api().albums(index));
  if (found) screen(albums(name, found));
}

function albums(name, found) {
  const draw = () => {
    $("heading").textContent = name;
    $("hint").textContent = HINTS.albums;
    if (!found.length) return say("No albums found.");
    const main = found.map((a, i) => i).filter(i => found[i].type !== "EP");
    const missing = main.filter(i => !found[i].have.length);
    const mine = drawn;
    const counts = [];  // songs per album, as they arrive

    const update = () => {
      const count = selected.size;
      const wanted = missing.filter(i => !listed.has(`${name}|${found[i].title}`));
      const asked = count ? [...selected] : wanted;
      actions(estimate(asked.map(i => counts[i])), count
        ? button(`Download ${count} selected`, () => download([...selected], true), true)
        : wanted.length
          ? button(`Download all albums (${wanted.length})`, () => download(wanted, false), true)
          : missing.length
            ? button("✓ All added. See Downloads", () => screen(queue))
            : null);
    };
    draw.live = update;
    const card = index => {
      const a = found[index];
      const size = el("small", { textContent: String(a.year) });
      size.dataset.size = index;
      const node = el("button", { className: "card" },
        image(a.cover, "art"),
        el("b", { textContent: a.title }),
        size,
        a.have.length ? el("small", { className: "have", textContent: "✓ On your " + a.have.join(" and ") }) : null,
        el("small", { className: "queued", textContent: "↓ In the queue", hidden: true }));
      node.dataset.ref = `${name}|${a.title}`;
      node.setAttribute("aria-pressed", "false");
      node.onclick = () => {
        if (working) return;
        selected.has(index) ? selected.delete(index) : selected.add(index);
        node.setAttribute("aria-pressed", selected.has(index));
        update();
      };
      node.open = () => download(selected.size ? [...selected] : [index], true);
      return node;
    };
    const eps = found.map((a, i) => i).filter(i => found[i].type === "EP");
    $("content").append(el("div", { className: "grid" }, ...main.map(card)));
    if (eps.length) $("content").append(el("h3", { textContent: "EPs" }), el("div", { className: "grid" }, ...eps.map(card)));
    if (main.length && !missing.length) say("You have all the albums.");
    update();
    markQueued();
    $("content").querySelector(".card").focus();

    (async () => {  // song counts arrive one by one
      for (let i = 0; i < found.length; i++) {
        const count = await api().album_size(i);
        const node = $("content").querySelector(`[data-size="${i}"]`);
        if (drawn !== mine || !node) return;
        if (count) node.textContent = [found[i].year, `${count} songs`].filter(Boolean).join("  ·  ");
        counts[i] = count;
        if (i === found.length - 1 && !adding) update();  // once: it would steal the focus
      }
    })();
  };
  return draw;
}

const STATES = { waiting: "Waiting", searching: "Searching", downloading: "Downloading", done: "Done", partial: "Fix", failed: "Try again" };

// adds to the queue and leaves you where you are
async function download(indices, again) {
  if (working || adding) return;
  adding = true;  // the first press counts: no second one while it is being added
  $("actions").querySelectorAll("button").forEach(b => { b.disabled = true; b.textContent = "Adding..."; });
  let added;
  try {
    added = await api().download(indices, again);
  } finally {
    adding = false;
  }
  focusable().filter(n => n.getAttribute("aria-pressed") === "true").forEach(n => n.click());
  say(added ? `Added ${added} album${added > 1 ? "s" : ""} to Downloads. Keep browsing.` : "Already in the queue.");
  $("go-downloads").hidden = false;
  $("count").classList.remove("pop");
  void $("count").offsetWidth;  // restart the animation
  $("count").classList.add("pop");
  await heartbeat();
  history.at(-1).live?.();
}

function queue() {
  $("heading").textContent = "Downloads";
  $("hint").textContent = HINTS.queue;
  showQueue();
}

function showQueue() {
  const { items, copy } = latest;
  const focused = document.activeElement?.closest?.("#content [data-id]")?.dataset.id;
  const rows = items.map(item => {
    const share = item.total ? Math.round(100 * item.done / item.total) : 0;
    const row = el("button", { className: "row" },
      image(item.cover, ""),
      el("span", { className: "what" },
        el("b", { textContent: item.title }),
        el("small", { textContent: [item.artist, item.note].filter(Boolean).join("  ·  ") }),
        item.state === "downloading" ? el("span", { className: "bar" }, el("i", { style: `width:${share}%` })) : null),
      el("span", { className: `badge ${item.state}`, textContent: item.state === "downloading" ? `${item.done}/${item.total}` : STATES[item.state] }));
    row.dataset.id = item.id;
    row.onclick = () => songs(item.id, item.title);
    row.remove_ = () => api().remove(item.id).then(heartbeat);
    return el("div", { className: "entry" }, row,
      el("button", { className: "quiet remove", textContent: "✕", title: "Remove", tabIndex: -1, onclick: row.remove_ }));
  });
  $("content").replaceChildren(el("div", { className: "list" }, ...rows));
  if (focused) $("content").querySelector(`[data-id="${focused}"]`)?.focus();

  const count = state => items.filter(i => i.state === state).length;
  const left = pendingItems(items).length;
  if (copy.running) say(`Copying to the phone: ${copy.text}` + (copy.total ? `  (${copy.done}/${copy.total})` : ""));
  else if (!items.length) say("Nothing in the queue.");
  else if (latest.blocked) say(latest.blocked);
  else say([
    left ? `${left} to go. You can keep searching.` : `${count("done")} of ${items.length} albums ready.`,
    count("partial") ? `${count("partial")} with songs missing: open to fix.` : "",
  ].filter(Boolean).join(" "));

  const ready = count("done") + count("partial") > 0;
  const stuck = !left && count("partial") + count("failed") > 0;
  actions(
    latest.blocked ? button("Try now", () => api().resume().then(heartbeat)) : null,
    stuck ? button("Update downloader", updateDownloader) : null,
    stuck ? button("Try all again", () => api().retry_all().then(heartbeat)) : null,
    copy.running ? button("Stop copying", cancel) : null,
    ready ? button("Clear finished", () => api().clear_finished().then(heartbeat)) : null,
    ready ? button("Open folder", () => api().open_folder()) : null,
    ready && phoneSet && !copy.running ? button("Copy to phone", async () => copyToPhone(await api().queued()), true) : null);
}

// measured: about 1.5 MB a song at small quality; 12 s with the pause before each one
function estimate(counts) {
  if (!counts.length || counts.some(c => !c)) return null;  // not all known yet
  const songs = counts.reduce((a, b) => a + b, 0);
  const minutes = Math.max(1, Math.round(songs * 12 / 60));
  const time = minutes < 90 ? `${minutes} min` : `${Math.round(minutes / 60)} h`;
  const mb = songs * ($("small").checked ? 1.5 : 4);
  const size = mb < 1000 ? `${Math.round(mb)} MB` : `${(mb / 1000).toFixed(1)} GB`;
  return el("small", { className: "estimate", textContent: `${songs} song${songs > 1 ? "s" : ""}  ·  about ${time}  ·  ${size}` });
}

const length = seconds => seconds ? `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")}` : "";

function pickList(rows, onpick) {
  const list = el("div", { className: "list" }, ...rows.map((row, n) =>
    el("button", { className: "row", onclick: () => onpick(n) },
      el("span", { className: "what" },
        el("b", { textContent: row.text }),
        el("small", { textContent: row.note })))));
  $("content").append(list);
  list.firstChild?.focus();
}

const SONG = { have: "Play", phone: "On your phone", missing: "Missing: find it", waiting: "Waiting" };

async function play(id) {
  try {
    await api().play(id);
  } catch (error) {
    return say("Cannot play it: " + error.message);
  }
  await heartbeat();
}

// an album of the queue: what it holds, and what can be done about each song
function songs(id, album) {
  const show = async () => {
    const focused = document.activeElement?.closest?.("#content [data-song]")?.dataset.song;
    const found = await api().songs(id);
    if (history.at(-1) !== draw) return;
    const item = latest.items.find(i => i.id === id);
    const rows = found.map((s, n) => {
      const row = el("button", { className: "row" },
        el("span", { className: "what" },
          el("b", { textContent: `${s.number}. ${s.title}` }),
          el("small", { textContent: length(s.seconds) })),
        el("span", { className: `badge ${s.state === "missing" ? "failed" : ""}`, textContent: s.id === latest.playing ? "Stop" : SONG[s.state] }));
      row.dataset.song = n;
      row.onclick = () => s.state === "have" ? play(s.id) : s.state === "missing" ? videos(id, s) : null;
      if (s.state !== "have") return row;
      row.other_ = () => videos(id, s, true);
      return el("div", { className: "entry" }, row,
        el("button", { className: "quiet side", textContent: "Wrong song?", tabIndex: -1, onclick: row.other_ }));
    });
    $("content").replaceChildren(el("div", { className: "list" }, ...rows));
    say(item?.note || (rows.length ? "" : "Still looking for the songs."));
    actions(item && !item.local && ["failed", "partial"].includes(item.state)
      ? button("Try again", () => api().retry(id).then(heartbeat), true) : null);
    $("content").querySelector(`[data-song="${focused ?? 0}"]`)?.focus();
  };
  const draw = () => {
    $("heading").textContent = album;
    $("hint").textContent = "Arrows to move  ·  Enter to play or find  ·  R if it is the wrong song  ·  Esc to go back";
    show();
  };
  draw.live = show;
  screen(draw);
}

async function videos(id, song, replacing) {
  if (working) return;
  const found = await busy(`Looking for ${song.title}...`, () => api().videos(id, song.id));
  if (!found) return;
  screen(() => {
    $("heading").textContent = song.title;
    $("hint").textContent = "Enter to download it  ·  Esc to go back";
    say(found.length ? [`The song on the album lasts ${length(song.seconds) || "an unknown time"}.`,
      replacing ? "The file you have is deleted once the new one has downloaded." : ""].join(" ") : "Nothing found.");
    pickList(found.map(v => ({ text: v.title, note: [v.channel, length(v.seconds)].filter(Boolean).join("  ·  ") })), async n => {
      await api().pick_video(id, song.id, n);
      history.pop();  // back to the songs
      await heartbeat();
      redraw();
    });
  });
}

function cancel() {
  api().cancel();
  say("Stopping after this song...");
}

// -- copying --

function ask(title) {
  const dialog = $("ask");
  $("ask-title").textContent = title;
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise(resolve => dialog.addEventListener("close", () => resolve(dialog.returnValue), { once: true }));
}

function result(verb, r) {
  say([`${verb} ${r.copied} songs.`, ...r.failed.slice(0, 8)].join("\n"));
}

async function copyToPhone(pairs) {
  if (working || !pairs.length) return;
  if (!phoneSet) return openSettings();
  const answer = await ask(`Copy ${pairs.length} album${pairs.length > 1 ? "s" : ""} to your phone`);
  if (!answer) return;
  try {
    await api().to_phone(pairs, answer === "keep");
  } catch (error) {
    return say(error.message);
  }
  if (history.at(-1) !== queue) screen(queue);
  await heartbeat();
}

// -- library --

async function openSongs({ artist, album }) {
  if (working) return;
  const id = await api().open_album(artist, album);
  if (id === null) return say("The songs of this album are not known. Search the artist to download it.");
  await heartbeat();
  songs(id, album);
}

async function library() {
  $("heading").textContent = "Library";
  $("hint").textContent = "Arrows to move  ·  Enter for the songs  ·  Space to select  ·  Esc to go back";
  $("filter").hidden = false;
  $("more").hidden = false;
  const rows = await api().library();
  if (!rows.length) return say("Nothing here yet. Search an artist to start.");
  const chosen = () => [...selected].map(i => [rows[i].artist, rows[i].album]);
  const waiting = rows.map((r, i) => i).filter(i => rows[i].computer);
  const update = () => {
    const pairs = selected.size ? chosen() : waiting.map(i => [rows[i].artist, rows[i].album]);
    actions(pairs.length
      ? button(selected.size ? `Copy ${selected.size} selected to phone` : `Copy ${pairs.length} waiting to phone`,
               () => copyToPhone(pairs), true)
      : null);
  };
  const row = index => {
    const r = rows[index];
    const node = el("button", { className: "row" },
      el("span", { className: "tick" }),
      el("span", { className: "what" }, el("b", { textContent: r.album }), el("small", { textContent: r.artist })),
      el("span", { className: "badge", textContent: [r.computer && `${r.computer} on computer`, r.phone && `${r.phone} on phone`].filter(Boolean).join("  ·  ") }));
    node.setAttribute("aria-pressed", selected.has(index));
    node.open = () => openSongs(r);
    node.onclick = () => {
      if (working) return;
      selected.has(index) ? selected.delete(index) : selected.add(index);
      node.setAttribute("aria-pressed", selected.has(index));
      update();
    };
    return el("div", { className: "entry" }, node,
      el("button", { className: "quiet side", textContent: "Songs", tabIndex: -1, onclick: node.open }));
  };
  const draw = () => {
    const wanted = $("filter").value.trim().toLowerCase();
    const shown = rows.map((r, i) => i).filter(i => `${rows[i].artist} ${rows[i].album}`.toLowerCase().includes(wanted));
    const first = shown.filter(i => rows[i].computer), rest = shown.filter(i => !rows[i].computer);
    $("content").replaceChildren();
    if (first.length) $("content").append(el("h3", { textContent: "Waiting on this computer" }), el("div", { className: "list" }, ...first.map(row)));
    if (rest.length) $("content").append(el("h3", { textContent: "On your phone" }), el("div", { className: "list" }, ...rest.map(row)));
  };
  $("filter").oninput = draw;
  draw();
  update();
  $("to-computer").onclick = async () => {
    $("more").open = false;
    if (!selected.size) return say("Select albums first (Space).");
    const done = await busy("Copying to this computer...", () => api().to_computer(chosen()), true);
    if (done) { redraw(); result("Copied", done); }
  };
}

$("sync").onclick = async () => {
  $("more").open = false;
  const text = await busy("Reading the phone...", () => api().sync());
  if (text) { redraw(); say(text); }
};
$("duplicates").onclick = async () => {
  $("more").open = false;
  const lines = await busy("Looking...", () => api().duplicates());
  if (!lines) return;
  screen(() => {
    $("heading").textContent = "Duplicates on the phone";
    $("hint").textContent = "Delete the extra ones in VLC. Esc to go back";
    say(lines.length ? lines.join("\n") : "None found.");
  });
};
$("suspects").onclick = async () => {
  $("more").open = false;
  const lines = await busy("Looking...", () => api().suspects());
  if (!lines) return;
  screen(() => {
    $("heading").textContent = "Suspect albums";
    $("hint").textContent = "Same songs under different names: download them again to check. Esc to go back";
    say(lines.length ? lines.join("\n") : "None found.");
  });
};
$("update").onclick = () => { $("more").open = false; updateDownloader(); };
$("folder").onclick = () => { $("more").open = false; api().open_folder(); };

// -- settings --

function fill(s) {
  $("library-dir").value = s.library_dir;
  $("host").value = s.phone_host;
  $("small").checked = s.small;
  $("auto-copy").checked = s.auto_copy;
  phoneSet = !!s.phone_host;
  if (!s.ffmpeg) say("ffmpeg is not installed, so downloads will fail.");
}

async function openSettings() {
  if (working) return;
  fill(await api().settings());
  $("settings").returnValue = "";
  $("settings").showModal();
}

$("settings").onclose = async () => {
  if ($("settings").returnValue !== "save") return;
  const s = await busy("Saving...", () => api().save_settings($("library-dir").value, $("host").value, $("small").checked, $("auto-copy").checked));
  if (s) { fill(s); say("Saved."); checkPhone(); }
};

// -- phone --

async function checkPhone() {
  const online = await api().phone_online();
  $("phone").hidden = online === null;
  $("phone").classList.toggle("online", !!online);
  $("phone").title = online ? "Your phone is ready" : "Phone not reachable: open VLC and turn on WiFi Sharing";
}
$("phone").onclick = async () => {
  await checkPhone();
  say($("phone").title);
};

// -- header --

$("find").onsubmit = async event => {
  event.preventDefault();
  const name = $("artist").value.trim();
  if (!name || working) return;
  const found = await busy(`Looking for ${name}...`, () => api().artists(name));
  if (found) { history = [home]; screen(artists(found)); }
};
$("home").onclick = () => { if (!working) screen(home, { reset: true }); };
$("go-discover").onclick = () => discover();
$("go-library").onclick = () => { if (!working) { history = [home]; screen(library); } };
$("go-downloads").onclick = () => { if (!working && history.at(-1) !== queue) screen(queue); };
$("go-settings").onclick = openSettings;
$("back").onclick = back;

// -- keyboard --

const focusable = () => [...$("content").querySelectorAll("button:not(:disabled):not(.remove):not(.side)")];

function move(key) {
  const all = focusable();
  if (!all.length) return false;
  const at = all.indexOf(document.activeElement);
  if (at < 0) { all[0].focus(); return true; }
  const from = all[at].getBoundingClientRect();
  let next;
  if (key === "ArrowLeft") next = all[at - 1];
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

document.addEventListener("keydown", event => {
  if (document.querySelector("dialog[open]")) return;  // dialogs handle Enter and Esc
  const typing = document.activeElement.tagName === "INPUT";
  const card = document.activeElement.closest?.("#content button");
  if (event.key === "Escape") {
    event.preventDefault();
    if ($("more").open) $("more").open = false;
    else if (working) { if (stoppable) cancel(); }
    else if (selected.size) focusable().filter(n => n.getAttribute("aria-pressed") === "true").forEach(n => n.click());
    else if (history.length > 1) back();
    else $("artist").select();
  } else if (event.key.startsWith("Arrow") && (!typing || event.key === "ArrowDown")) {
    if (move(event.key)) event.preventDefault();
  } else if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
    event.preventDefault();
    $("actions").querySelector(".primary")?.click();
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
  } else if (event.key === "/" && !typing) {
    event.preventDefault();
    $("artist").select();
  }
});
// a button also clicks when Space is released, which would undo the selection
document.addEventListener("keyup", event => {
  if (event.key === " " && document.activeElement.hasAttribute("aria-pressed")) event.preventDefault();
});

window.addEventListener("pywebviewready", async () => {
  screen(home, { reset: true });
  fill(await api().settings());
  setInterval(heartbeat, 500);
  checkPhone();
  setInterval(checkPhone, 10000);
});
