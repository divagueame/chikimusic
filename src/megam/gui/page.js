const $ = id => document.getElementById(id);
const api = () => window.pywebview.api;

let history = [];      // screens to go back to; each one draws itself
let working = false;
let stoppable = false;  // the running task can be cancelled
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
  queue: "Esc to cancel or go back",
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

async function busy(message, work, onTick, canStop = false) {
  working = true;
  stoppable = canStop;
  if (canStop) actions(button("Cancel", cancel));
  document.body.classList.add("working");
  $("back").hidden = true;
  $("go-library").disabled = $("go-settings").disabled = true;
  $("artist").disabled = true;
  say(message);
  bar(0, 0);
  const tick = async () => {
    const status = await api().status();
    if (!working) return;
    if (status.total) bar(status.done, status.total); else bar(0, 0);
    if (onTick) onTick(status);
    else if (status.text) say(status.total ? `${status.text}  (${status.done}/${status.total})` : status.text);
  };
  const timer = setInterval(tick, 400);
  try {
    return await work();
  } catch (error) {
    say("Something went wrong: " + error.message);
  } finally {
    working = stoppable = false;
    clearInterval(timer);
    $("back").hidden = history.length < 2;
    $("progress").hidden = true;
    $("go-library").disabled = $("go-settings").disabled = false;
    $("artist").disabled = false;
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

function artists(found) {
  return () => {
    $("heading").textContent = "Which one?";
    $("hint").textContent = HINTS.artists;
    if (!found.length) return say("No artist found. Check the spelling.");
    const fans = note => note.replace(/^Deezer, /, "").replace(/\d+/, n => Number(n).toLocaleString());
    const grid = el("div", { className: "grid artists" }, ...found.map((artist, index) =>
      el("button", { className: "card", onclick: () => openArtist(index, artist.name) },
        image(artist.picture, "art"),
        el("b", { textContent: artist.name }),
        el("small", { textContent: fans(artist.note) }))));
    $("content").append(grid);
    grid.firstChild.focus();
  };
}

async function openArtist(index, name) {
  if (working) return;
  const found = await busy(`Loading the albums of ${name}...`, () => api().albums(index));
  if (found) screen(albums(name, found));
}

function albums(name, found) {
  return () => {
    $("heading").textContent = name;
    $("hint").textContent = HINTS.albums;
    if (!found.length) return say("No albums found.");
    const main = found.map((a, i) => i).filter(i => found[i].type !== "EP");
    const missing = main.filter(i => !found[i].have.length);
    const mine = drawn;

    const update = () => {
      const count = selected.size;
      actions(count
        ? button(`Download ${count} selected`, () => download([...selected], true), true)
        : missing.length
          ? button(`Download all albums (${missing.length})`, () => download(missing, false), true)
          : null);
    };
    const card = index => {
      const a = found[index];
      const size = el("small", { textContent: String(a.year) });
      size.dataset.size = index;
      const node = el("button", { className: "card" },
        image(a.cover, "art"),
        el("b", { textContent: a.title }),
        size,
        a.have.length ? el("small", { className: "have", textContent: "✓ On your " + a.have.join(" and ") }) : null);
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
    $("content").querySelector(".card").focus();

    (async () => {  // song counts arrive one by one
      for (let i = 0; i < found.length; i++) {
        const count = await api().album_size(i);
        const node = $("content").querySelector(`[data-size="${i}"]`);
        if (drawn !== mine || !node) return;
        if (count) node.textContent = [found[i].year, `${count} songs`].filter(Boolean).join("  ·  ");
      }
    })();
  };
}

const STATES = { waiting: "Waiting", searching: "Searching", downloading: "Downloading", done: "Done", choose: "Choose", failed: "Not downloaded" };

function drawQueue(items) {
  $("content").replaceChildren(el("div", { className: "list" }, ...items.map((item, index) => {
    const share = item.total ? Math.round(100 * item.done / item.total) : 0;
    const row = el("button", { className: "row", disabled: item.state !== "choose" || working },
      image(item.cover, ""),
      el("span", { className: "what" },
        el("b", { textContent: item.title }),
        el("small", { textContent: item.note }),
        item.state === "downloading" ? el("span", { className: "bar" }, el("i", { style: `width:${share}%` })) : null),
      el("span", { className: `badge ${item.state}`, textContent: item.state === "downloading" ? `${item.done}/${item.total}` : STATES[item.state] }));
    row.onclick = () => choose(index, item.title);
    return row;
  })));
}

async function download(indices, again) {
  if (working) return;
  screen(queue);
  await busy("Starting...", () => api().download(indices, again), status => {
    $("heading").textContent = "Downloading";
    drawQueue(status.items);
    say(status.total ? `Album ${status.done + 1} of ${status.total}` : "");
  }, true);
  screen(queue, { replace: true });
}

async function queue() {
  $("heading").textContent = "Downloads";
  $("hint").textContent = HINTS.queue;
  const mine = drawn;
  const { items } = await api().status();
  const pairs = await api().queued();
  if (working || drawn !== mine) return;  // a download is drawing this screen itself
  drawQueue(items);
  const choices = items.filter(i => i.state === "choose").length;
  const failed = items.filter(i => i.state === "failed").length;
  say([
    `${items.filter(i => i.state === "done").length} of ${items.length} albums ready.`,
    choices ? (choices > 1 ? `${choices} need your choice: open them below.` : "1 needs your choice: open it below.") : "",
    failed ? `${failed} could not be downloaded.` : "",
  ].filter(Boolean).join(" "));
  actions(
    pairs.length ? button("Open folder", () => api().open_folder()) : null,
    pairs.length && phoneSet ? button("Copy to phone", () => copyToPhone(pairs), true) : null);
  ($("actions").querySelector(".primary") || $("content").querySelector(".row:not(:disabled)"))?.focus();
}

async function choose(index, title) {
  const options = await busy("Loading...", () => api().options(index));
  if (!options) return;
  screen(() => {
    $("heading").textContent = title;
    $("hint").textContent = HINTS.list;
    say("Which of these is the album?");
    const list = el("div", { className: "list" }, ...options.map((o, n) =>
      el("button", { className: "row", onclick: () => pick(index, n) },
        el("span", { className: "what" },
          el("b", { textContent: o.title }),
          el("small", { textContent: [o.channel, `${o.tracks} songs found`].filter(Boolean).join("  ·  ") })))));
    $("content").append(list);
    list.firstChild.focus();
  });
}

async function pick(index, option) {
  history.pop();  // back to the queue
  redraw();
  await busy("Downloading...", () => api().pick(index, option), status => drawQueue(status.items), true);
  redraw();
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
  if (working) return;
  if (!phoneSet) return openSettings();
  const answer = await ask(`Copy ${pairs.length} album${pairs.length > 1 ? "s" : ""} to your phone`);
  if (!answer) return;
  const done = await busy("Connecting to the phone...", () => api().to_phone(pairs, answer === "keep"), undefined, true);
  if (done) { redraw(); result("Copied", done); }
}

// -- library --

async function library() {
  $("heading").textContent = "Library";
  $("hint").textContent = HINTS.list;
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
    node.onclick = () => {
      if (working) return;
      selected.has(index) ? selected.delete(index) : selected.add(index);
      node.setAttribute("aria-pressed", selected.has(index));
      update();
    };
    return node;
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
    const done = await busy("Copying to this computer...", () => api().to_computer(chosen()), undefined, true);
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
$("folder").onclick = () => { $("more").open = false; api().open_folder(); };

// -- settings --

function fill(s) {
  $("library-dir").value = s.library_dir;
  $("host").value = s.phone_host;
  $("small").checked = s.small;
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
  const s = await busy("Saving...", () => api().save_settings($("library-dir").value, $("host").value, $("small").checked));
  if (s) { fill(s); say("Saved."); }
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
$("go-library").onclick = () => { if (!working) { history = [home]; screen(library); } };
$("go-settings").onclick = openSettings;
$("back").onclick = back;

// -- keyboard --

const focusable = () => [...$("content").querySelectorAll("button:not(:disabled)")];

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
});
