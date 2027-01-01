"""The page itself, in a headless Chrome, with a stand-in for the Python side."""

import html
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from megam.gui.app import page

CHROME = next(
    filter(None, [
        *(p for p in ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"] if Path(p).is_file()),
        *map(shutil.which, ("google-chrome", "chromium", "chrome")),
    ]),
    None,
)
pytestmark = pytest.mark.skipif(not CHROME, reason="needs Chrome")

FAKE = """<script>
const calls = [], out = [], note = (...what) => out.push(what.join(" "));
const wait = (ms = 700) => new Promise(done => setTimeout(done, ms));
addEventListener("error", e => note("ERROR", e.message));
addEventListener("unhandledrejection", e => note("ERROR", e.reason));
const state = { items: [], copy: { running: false }, player: null, playing: null, blocked: "", text: "" };
let opened = 0;
const album = (artist, title, computer, phone) => ({ artist, album: title, computer, phone, both: Math.min(computer, phone), computer_size: 1e6, phone_size: 1e6, missing: 0 });
const fake = {
  status: async () => structuredClone(state),
  settings: async () => ({ library_dir: "", phone_host: "p.local", small: true, auto_copy: false, remove_sent: true, ffmpeg: true, started: true,
    language: "en", lang: "en", languages: { en: "English" }, words: {}, theme: "", themes: {} }),
  phone_online: async () => true,
  library: async () => [album("Ana", "Uno", 2, 0), album("Bob", "Dos", 0, 3)],
  artists: async name => [{ name, note: "", picture: "" }],
  similar: async () => [{ name: "Other", note: "", picture: "", index: 1 }],
  albums: async () => { const at = 2 * opened++; return ["X", "Y"].map((title, n) => ({ index: at + n, title, year: 2000, type: "Album", cover: "", fans: 0, have: [] })); },
  album_size: async () => 3,
  favourite_songs: async () => [],
  strays: async () => ({ songs: 0, folders: [] }),
  open_album: async () => 1,
  songs: async () => [1, 2].map(id => ({ id, number: id, title: "Song " + id, seconds: 60, state: "have" })),
};
window.pywebview = { api: new Proxy(fake, { get: (all, key) => async (...args) => { calls.push(key + " " + JSON.stringify(args)); return all[key]?.(...args) ?? null; } }) };
addEventListener("load", async () => {
  const at = id => document.getElementById(id), one = query => document.querySelector(query);
  const press = key => document.activeElement.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  const search = async name => { at("artist").value = name; at("find").requestSubmit(); await wait(); };
  /*BEFORE*/
  dispatchEvent(new Event("pywebviewready"));
  await wait();
  try { /*STEPS*/ } catch (error) { note("ERROR", error); }
  document.title = "RESULT" + JSON.stringify(out) + "END";
});
</script>"""


@pytest.fixture
def drive(tmp_path):
    """Run JavaScript steps on the page; what they `note` comes back, page errors included."""

    def run(steps: str, before: str = "", size: str = "800,600") -> list[str]:
        script = FAKE.replace("/*BEFORE*/", before).replace("/*STEPS*/", steps)
        file = tmp_path / "page.html"
        file.write_text(page().replace("<style>", script + "<style>", 1), encoding="utf-8")
        found = None
        for attempt in range(3):  # now and then Chrome starts and says nothing at all, or hangs
            try:
                shown = subprocess.run(
                    [CHROME, "--headless=new", "--disable-gpu",
                     "--blink-settings=preferredColorScheme=1",  # light, whatever this computer is set to
                     f"--user-data-dir={tmp_path / f'chrome{attempt}'}",
                     f"--window-size={size}", "--virtual-time-budget=30000", "--dump-dom", file.as_uri()],
                    capture_output=True, encoding="utf-8", timeout=20,  # not the Windows code page
                ).stdout
            except subprocess.TimeoutExpired:
                continue
            if found := re.search(r"<title>RESULT(.*?)END</title>", shown, re.S):
                break
        assert found, "the steps did not finish"
        return json.loads(html.unescape(found[1]))

    return run


def test_each_tab_comes_back_as_it_was_left(drive):
    assert drive("""
        await search("Ana"); one(".card").click(); await wait();
        at("go-library").click(); await wait(); at("filter").value = "uno"; at("filter").oninput();
        at("phone").click(); await wait(); note(at("heading").textContent, "filter:" + at("filter").value);
        at("go-search").click(); await wait(); note(at("heading").textContent, one("nav [aria-current]").id);
        at("go-library").click(); await wait(); note(at("heading").textContent, "filter:" + at("filter").value);
    """) == ["Phone filter:", "Ana go-search", "Library filter:uno"]


def test_going_back_downloads_the_albums_on_screen(drive):
    assert drive("""
        await search("Ana"); one(".card").click(); await wait();
        at("similar").click(); await wait(); one(".card").click(); await wait();
        at("back").click(); await wait(); at("back").click(); await wait();
        one(".card").click(); one("#actions .primary").click(); await wait();
        note(at("heading").textContent, calls.findLast(c => c.startsWith("download")));
    """) == ["Ana download [[0],true]"]


def test_a_phone_slow_to_answer_neither_blocks_nor_draws_over_another_tab(drive):
    assert drive("""
        at("phone").click(); await wait(300); note(document.querySelectorAll(".column").length, "columns");
        at("go-library").click(); await wait(4000); note(at("heading").textContent, document.querySelectorAll(".column").length);
    """, "fake.phone_online = () => wait(2000).then(() => false);") == ["2 columns", "Library 0"]


def test_the_phone_screen_notices_the_phone_coming_and_going(drive):
    assert drive("""
        at("phone").click(); await wait(); note(at("ready").hidden);
        fake.phone_online = async () => false; await wait(11000); note(at("ready").hidden, at("ready").textContent);
    """) == ["true", "false Phone not reachable: open VLC and turn on WiFi Sharing"]


def test_progress_does_not_take_the_keyboard_from_the_search_box(drive):
    assert drive("""
        at("go-library").click(); await wait(); one("#content .album .card").click(); await wait();
        note(document.activeElement.dataset.song);
        at("artist").focus();
        state.copy = { running: true, to: "phone", text: "A", album: 1, albums: 1, done: 1, total: 2 }; await wait();
        note(document.activeElement.id);
    """) == ["0", "artist"]


def test_a_finished_copy_is_told_anywhere_and_leads_to_its_result(drive):
    assert drive("""
        at("phone").click(); await wait(); one(".entry .side").click(); await wait(); at("go-library").click();
        state.copy = { running: true, to: "phone", text: "A" }; await wait();
        state.copy = { running: false, to: "phone", result: { copied: 2, failed: ["three: lost"] } }; await wait();
        note(at("toast-text").textContent); at("toast").click(); await wait();
        note(at("heading").textContent, at("status").textContent.replace("\\n", " | "));
    """) == ["Copied 2 songs to the phone. Failed: 1.", "Phone Copied 2 songs to the phone. | three: lost"]


def test_a_missing_ffmpeg_is_said_at_the_start(drive):
    assert drive('note(at("status").textContent);', """
        const all = fake.settings; fake.settings = async () => ({ ...await all(), ffmpeg: false });
    """) == ["ffmpeg is not installed, so downloads will fail."]


def test_escape_empties_the_filter_first(drive):
    assert drive("""
        at("go-library").click(); await wait(); at("filter").focus(); at("filter").value = "zzz"; at("filter").oninput();
        note(document.querySelectorAll("#content .album:not([hidden])").length); press("Escape");
        note(document.querySelectorAll("#content .album:not([hidden])").length, "filter:" + at("filter").value);
    """) == ["0", "1 filter:"]


def test_an_unfinished_copy_is_offered_at_the_start(drive):
    assert drive("""
        note(at("toast-text").textContent); at("toast").click(); await wait();
        note(one(".unfinished span").textContent); one(".unfinished .primary").click(); await wait();
        note(calls.some(c => c.startsWith("resume_copy")));
    """, 'state.copy = { running: false, to: "phone", left: 3 };') == [
        "The last copy did not finish. Albums left: 3.", "The last copy did not finish. Albums left: 3.", "true"]


def test_missing_songs_are_shown_warned_about_and_found_together(drive):
    assert drive("""
        at("go-library").click(); await wait(); note(one("#content .card small:last-child").textContent);
        one("#content .album .card").click(); await wait(); note(one("#actions button").textContent);
        one("#actions button").click(); await wait(); note(calls.findLast(c => c.startsWith("find_missing")));
        at("phone").click(); await wait(); note(one(".summary.todo small").textContent);
    """, """
        const all = fake.library, songs = fake.songs;
        fake.library = async () => (await all()).map(a => ({ ...a, missing: 1 }));
        fake.songs = async () => [...await songs(), { id: 3, number: 3, title: "Lost", seconds: 1, state: "missing" }];
    """) == ["1 missing", "Find the missing songs", "find_missing [1]",
             "1 MB  ·  1 with songs missing  ·  then removed from this computer"]


def test_sending_takes_one_click_and_follows_the_setting(drive):
    steps = """
        at("phone").click(); await wait(); note(one(".summary.todo small").textContent);
        one(".summary.todo .primary").click(); await wait(); note(calls.find(c => c.startsWith("to_phone")));
    """
    assert drive(steps) == ["1 MB  ·  then removed from this computer", 'to_phone [[["Ana","Uno"]]]']
    keeping = "const all = fake.settings; fake.settings = async () => ({ ...await all(), remove_sent: false });"
    assert drive(steps, keeping)[0] == "1 MB"


def test_songs_that_cannot_be_sent_are_said_not_hidden(drive):
    assert drive("""
        at("phone").click(); await wait();
        note([...document.querySelectorAll("#content .summary:not([hidden])")].map(n => n.textContent).join(" | "));
        one(".strays button").click(); await wait(); note(calls.some(c => c.startsWith("open_folder")));
    """, """fake.library = async () => [{ ...album("Ana", "Uno", 2, 2), both: 2 }];
        fake.strays = async () => ({ songs: 3, folders: ["Future/Pluto"] });""") == [
        "3 songs on this computer belong to no known album, so they cannot be sentFuture/PlutoOpen folder", "true"]


def test_finished_downloads_lead_to_the_phone(drive):
    item = '{ id: 1, artist: "Ana", title: "Uno", cover: "", note: "", done: 1, total: 2, local: false, state: "%s" }'
    assert drive(f"""
        state.items = [{item % "downloading"}]; await wait(); note(at("toast").hidden);
        state.items = [{item % "done"}]; await wait(); note(at("toast-text").textContent);
        at("toast").click(); await wait(); note(at("heading").textContent);
    """) == ["true", "Downloads ready. Send them to your phone?", "Phone"]


def test_icons_explain_themselves_to_the_mouse_and_the_keyboard(drive):
    assert drive("""
        at("go-library").click(); await wait(); note(at("tip").hidden);
        one("#content .side").dispatchEvent(new PointerEvent("pointerover", { bubbles: true })); note(at("tip").textContent);
        one("h1").dispatchEvent(new PointerEvent("pointerover", { bubbles: true })); note(at("tip").hidden);
        at("go-settings").click(); await wait(); one("#settings .tip").focus(); note(!!at("tip").closest("dialog"));
        at("settings").close(); await wait(); at("phone").click(); await wait();
        note([...document.querySelectorAll(".tip")].every(n => n.getAttribute("aria-label")));
    """) == ["true", "Play", "true", "true", "true"]


def test_a_removed_download_can_be_brought_back_whatever_else_happens(drive):
    item = '{ id: %d, artist: "Ana", title: "%s", cover: "", note: "", done: 1, total: 2, local: false, state: "%s" }'
    assert drive(f"""
        state.items = [{item % (1, "Uno", "waiting")}, {item % (2, "Dos", "downloading")}]; await wait();
        fake.remove = async () => {{ state.items.shift(); state.removed = "Uno"; }};
        fake.undo_remove = async () => {{ state.removed = ""; }};
        at("go-downloads").click(); await wait(); note(!!one("#actions .undo")); one("#content .remove").click(); await wait();
        state.items[0].state = "done"; await wait(12000);
        note(one("#actions .undo").textContent); one("#actions .undo").click(); await wait();
        note(calls.filter(c => /remove/.test(c)).join(), !!one("#actions .undo"));
    """) == ["false", "↶ Bring back Uno", "remove [1],undo_remove [] false"]


def test_the_tabs_never_move_and_discover_starts_from_the_first_screen(drive):
    assert drive("""
        const tabs = () => [...document.querySelectorAll("nav button:not(.icon)")].filter(b => !b.hidden).map(b => b.id).join();
        note(tabs(), at("count").hidden); one(".welcome button:last-child").click(); await wait();
        note(at("heading").textContent, one("nav [aria-current]").id);
        state.items = [{ id: 1, artist: "A", title: "B", cover: "", note: "", done: 0, total: 0, local: false, state: "waiting" }];
        await wait(); note(tabs(), at("count").textContent);
    """, 'fake.discover = async () => [{ name: "New", note: "", picture: "" }];') == [
        "go-search,go-downloads,go-library,phone true", "Discover go-search", "go-search,go-downloads,go-library,phone 1"]


def test_what_the_phone_already_has_can_be_removed_not_copied_again(drive):
    assert drive("""
        at("phone").click(); await wait(); const rows = document.querySelectorAll(".column .row");
        note(one(".summary:not(.transfer)").textContent);
        rows[0].click(); note([...document.querySelectorAll("#actions button")].map(b => b.textContent).join());
        fake.remove_files = async () => { state.removed_files = "Uno"; return 2; };
        one("#actions button").click(); await wait(); note(calls.find(c => c.startsWith("remove_files")), at("status").textContent);
        one("#actions .undo").click(); await wait(); note(calls.some(c => c.startsWith("undo_remove_files")), calls.some(c => c.startsWith("to_phone")));
        document.querySelectorAll(".column")[1].querySelector(".row").click(); await wait(); note(at("heading").textContent);
    """, 'fake.library = async () => [album("Ana", "Uno", 2, 2)];') == [
        "✓ Everything on this computer is on your phone too.", "Remove 1 from computer",
        'remove_files [[["Ana","Uno"]],true] Removed 2 songs from this computer.', "true false", "Ana – Uno"]


def test_more_albums_can_be_sent_while_others_are_copied(drive):
    assert drive("""
        const texts = () => [...document.querySelectorAll("#actions button")].map(b => b.textContent.replace(/ {2}.*(?= →)/, "")).join();
        at("phone").click(); await wait(); state.copy = { running: true, to: "phone", text: "B", album: 1, albums: 1, done: 0, total: 2 }; await wait();
        note(texts()); document.querySelectorAll(".column .row")[0].click(); note(texts());
        [...document.querySelectorAll("#actions button")].at(-1).click(); await wait();
        note(calls.find(c => c.startsWith("to_phone")), texts());
        state.copy = { ...state.copy, to: "computer" }; await wait(); document.querySelectorAll(".column .row")[0].click(); note(texts());
    """, 'fake.library = async () => [album("Ana", "Uno", 2, 0)];') == [
        "Stop copying", "Stop copying,Copy 1 to phone →", 'to_phone [[["Ana","Uno"]]] Stop copying', "Stop copying"]


def test_incomplete_albums_are_listed_by_how_much_they_lack(drive):
    assert drive("""
        const titles = () => [...document.querySelectorAll("#content .row b")].map(b => b.textContent).join();
        const press = n => document.querySelectorAll(".chips button")[n].click();
        at("go-library").click(); await wait(); note(one(".summary span").firstChild.textContent);
        one(".summary button").click(); await wait();
        note([...document.querySelectorAll(".chips button")].map(b => b.textContent).join(" | ")); note(titles());
        note(one("#content .row small").textContent);
        press(3); note(titles()); press(1); note(titles());
        fake.find_all_missing = async pairs => pairs.length;
        one("#actions .primary").click(); await wait(); note(calls.find(c => c.startsWith("find_all")));
        press(0); document.querySelectorAll("#content .row")[1].click();
        note([...document.querySelectorAll("#actions button")].map(b => b.textContent).join());
        press(3); note(document.querySelectorAll("#content .row[aria-pressed=true]").length);
    """, """fake.library = async () => [["Most", 0, 2, 8, 10], ["Whole", 3, 0, 0, 3], ["Few", 0, 9, 1, 10], ["Half", 1, 0, 1, 2]]
        .map(([title, computer, phone, missing, songs]) => ({ ...album("Ana", title, computer, phone), missing, songs }));""") == [
        "3 albums have songs missing", "All (3) | Up to 25% missing (1) | 25–50% missing (1) | Over 50% missing (1)",
        "Few,Half,Most", "Ana  ·  1 of 10 songs missing  ·  10%", "Most", "Few",
        'find_all_missing [[["Ana","Few"]]]', "Remove 1 from computer,Find missing songs (1)", "0"]


def test_incomplete_albums_follow_the_downloads_and_forget_what_is_gone(drive):
    item = '{ id: 1, artist: "Ana", title: "Few", cover: "", note: "", done: 0, total: 1, local: true, state: "%s" }'
    assert drive(f"""
        const titles = () => [...document.querySelectorAll("#content .row")].map(r => r.querySelector("b").textContent + (r.getAttribute("aria-pressed") === "true" ? "*" : "")).join();
        at("go-library").click(); await wait(); one(".summary button").click(); await wait();
        document.querySelectorAll("#content .row")[1].click();
        state.items = [{item % "downloading"}]; await wait(); note(titles());
        rows = rows.slice(1); state.items = [{item % "done"}]; await wait(); note(titles());
        rows = []; fake.remove_files = async () => {{ state.removed_files = "Half"; return 1; }};
        [...document.querySelectorAll("#actions button")].find(b => b.textContent.startsWith("Remove")).click(); await wait();
        state.items = []; await wait(); note([...document.querySelectorAll("#actions button")].map(b => b.textContent).join());
    """, """let rows = [["Few", 1, 10], ["Half", 1, 2]].map(([title, missing, songs]) => ({ ...album("Ana", title, 1, 0), missing, songs }));
        fake.library = async () => rows;""") == ["Few,Half*", "Half*", "↶ Bring back Half"]


def test_an_album_hidden_by_the_filter_is_not_removed(drive):
    assert drive("""
        at("phone").click(); await wait(); one(".column .row").click(); note(at("actions").textContent);
        at("filter").value = "zzz"; at("filter").oninput(); note(at("actions").textContent);
    """, 'fake.library = async () => [album("Ana", "Uno", 2, 2)];') == ["Remove 1 from computer", ""]


def test_the_library_sums_up_each_device_and_completes_all_albums_at_once(drive):
    assert drive("""
        at("go-library").click(); await wait();
        note([...document.querySelectorAll(".device")].map(d => d.textContent).join(" | "));
        note(one(".summary small").textContent);
        fake.find_all_missing = async pairs => { state.items = pairs.map(([artist, title], id) => (
            { id, artist, title, cover: "", note: "", done: 0, total: 0, local: true, state: "waiting" })); return pairs.length; };
        one(".summary .primary").click(); await wait(); note(calls.find(c => c.startsWith("find_all")), at("heading").textContent);
        at("go-library").click(); await wait(); note(!!one(".summary .primary"));
        at("go-downloads").click(); await wait(); one("#actions button").click(); await wait(); note(calls.some(c => c.startsWith("stop_all")));
    """, """fake.library = async () => [["Ana", "Uno", 2, 0, 1], ["Ana", "Dos", 1, 4, 0], ["Bob", "Tres", 0, 9, 2]]
        .map(([artist, title, computer, phone, missing]) => ({ ...album(artist, title, computer, phone), missing, songs: 11, computer_total: 2e6, phone_size: 3e6 }));""") == [
        "💻 On this computer1 artist  ·  2 albums  ·  3 songs  ·  4 MB | 📱 On your phone2 artists  ·  2 albums  ·  13 songs  ·  6 MB",
        "3 songs  ·  about 1 min  ·  5 MB",
        'find_all_missing [[["Ana","Uno"],["Bob","Tres"]]] Downloads', "false", "true"]


def test_missing_songs_are_fixed_on_one_screen(drive):
    assert drive("""
        const labels = root => [...root.querySelectorAll("button:not(.row)")].map(b => b.ariaLabel ?? b.textContent).join();
        at("go-library").click(); await wait(); one("#content .album .card").click(); await wait();
        const entries = () => [...document.querySelectorAll("#content .entry")];
        note(at("status").textContent);
        for (const e of entries()) note([...e.querySelectorAll(".row b, .row small, .time")].map(n => n.textContent).filter(Boolean).join(" / ") + " | " + labels(e));
        note(at("heading").textContent, labels(at("actions")));
        entries()[0].querySelector(".choices button").click(); one("#actions .primary").click(); await wait();
        document.querySelector("#actions button").click(); await wait();
        note(calls.filter(c => /listen|pick|without/.test(c)).join(" "));
        entries()[0].querySelectorAll(".choices button")[2].click(); await wait();
        note([...one("#content .wanted").querySelectorAll("b, .what small, .time")].map(n => n.textContent).join(" / "));
        note([...document.querySelectorAll("#content .row b")].map(b => b.textContent).join(), labels(one("#content .list")));
        [...document.querySelectorAll("#content .list > button")].at(-1).click(); note(document.querySelectorAll("#content .row").length, document.activeElement.querySelector("b").textContent);
        document.activeElement.click(); await wait(); note(calls.findLast(c => c.startsWith("pick")));
    """, """fake.library = async () => [{ ...album("Ana", "Uno", 2, 0), missing: 2, songs: 4 }];
        fake.songs = async () => [{ id: 1, number: 1, title: "Here", seconds: 60, state: "have" },
          { id: 2, number: 2, title: "Good", seconds: 60, state: "missing", found: { title: "Good live", channel: "Ana", seconds: 72, number: 3, own: true, versions: ["live"] } },
          { id: 3, number: 3, title: "Bad", seconds: 60, state: "missing", found: null },
          { id: 4, number: 4, title: "Out", seconds: 60, state: "unwanted" }];
        fake.videos = async () => [{ title: "Good live", channel: "Ana", seconds: 72, number: 3, likely: true }, { title: "Bah", channel: "", seconds: 9, number: 0, likely: false }];""") == [
        "Songs to fix: 2. Use the video found, choose another, or do without the song.",
        "Looking for / Good / Ana  ·  Uno / 1:00 / Found / Good live / Channel: Ana / ✓ The artist's own channel"
        " / ⚠\ufe0e 0:12 longer / ⚠\ufe0e Another version: live / 1:12 | ▶\ufe0e Listen,Use this one,Other videos,Do without it",
        "Looking for / Bad / Ana  ·  Uno / 1:00 / Found / Nothing good found. | Other videos,Do without it",
        "1. Here / 1:00 | Add to playlist,Add to favourites,Wrong song?","4. Out / 1:00 | Look for it again",
        "Ana – Uno Do without the rest (1),Try again,Use the suggestions (1)",
        "listen [1,2,3] pick_video [1,2,3] do_without [1,[3],true]",
        "Good / Ana  ·  Uno / 1:00",
        "Good live ▶\ufe0e Listen,Use this one,Show the others (1)", "2 Bah", "pick_video [1,2,0]"]


def test_downloads_lead_through_the_albums_to_fix(drive):
    item = '{ id: %d, artist: "Ana", title: "%s", cover: "", note: "", error: "", done: 1, total: 2, local: false, state: "%s" }'
    assert drive(f"""
        const press = async text => {{ [...at("actions").children].find(b => b.textContent === text).click(); await wait(); note(at("heading").textContent, at("actions").textContent); }};
        state.items = [{item % (1, "Uno", "done")}, {item % (2, "Dos", "partial")}, {item % (3, "Tres", "partial")}]; await wait();
        at("go-downloads").click(); await wait(); note(one("#actions .primary").textContent);
        await press("Albums to fix (2) →");
        note(at("status").textContent);
        await press("Next album to fix (1) →");
        note(one("#actions .primary").textContent);
        state.items[2].state = "waiting"; await wait(); note(one("#actions .primary").textContent);
        state.items[1].state = "done"; await wait(); note(at("actions").textContent);
        at("back").click(); await wait(); note(at("heading").textContent);
    """, """fake.songs = async id => [{ id: 1, number: 1, title: "Lost", seconds: 60, state: state.items[id - 1].state === "partial" ? "missing" : "waiting", ...(id === 2 ? { found: null } : {}) }];""") == [
        "Albums to fix (2) →",
        "Ana – Dos Do without the rest (1)Try againNext album to fix (1) →",
        "Songs to fix: 1. Use the video found, choose another, or do without the song.",
        "Ana – Tres Find the missing songsNext album to fix (1) →", "Find the missing songs",
        "Next album to fix (1) →", "", "Downloads"]


def test_the_music_folder_is_opened_from_settings_only(drive):
    assert drive("""
        state.items = [{ id: 1, artist: "Ana", title: "Uno", cover: "", note: "", done: 2, total: 2, local: false, state: "done" }]; await wait();
        at("go-downloads").click(); await wait(); note(at("actions").textContent);
        at("go-settings").click(); await wait(); at("folder").click(); await wait();
        note(calls.at(-1).startsWith("open_folder") || calls.some(c => c.startsWith("open_folder")), at("settings").open);
    """) == ["Clear finished", "true true"]


def test_a_newer_version_is_told_on_the_first_screen(drive):
    assert drive("""
        note(calls.includes("look_for_update []"), at("update-notice").hidden);
        state.version = "0.1.1"; state.update = "0.1.2"; await wait();
        note(at("update-notice").hidden, one("#update-notice span").firstChild.textContent);
        one("#update-notice button").click(); note(calls.includes("open_update []"));
    """) == ["true true", "false ChikiMusic 0.1.2 is available", "true"]


def test_the_app_updates_itself_with_one_click(drive):
    assert drive("""
        const said = () => note(one("#update-notice small").textContent, "/", one("#update-notice button").hidden ? "" : one("#update-notice button").textContent);
        state.version = "0.3.0"; state.update = "0.4.0"; await wait(); said();
        one("#update-notice button").click(); note(calls.includes("update []"));
        state.updating = { done: 21e6, total: 86e6, ready: false, error: "" }; await wait(); said();
        state.updating = { done: 86e6, total: 86e6, ready: true, error: "" }; await wait(); said();
        one("#update-notice button").click(); note(calls.includes("restart []"));
        state.updating = { done: 0, total: 0, ready: false, error: "no network" }; await wait(); said();
        one("#update-notice button").click(); note(calls.includes("open_update []"));
    """, "const all = fake.settings; fake.settings = async () => ({ ...await all(), updates_itself: true });") == [
        "You have 0.3.0. ChikiMusic downloads it, closes and opens again by itself. / Update", "true",
        "Downloading: 21 of 86 MB / ",
        "It is ready. ChikiMusic closes and opens again as the new version. / Restart now", "true",
        "The update did not work: no network. You can download it yourself. / Download", "true"]


def test_new_albums_of_your_artists_are_one_click_from_the_start(drive):
    assert drive("""
        note(calls.includes("look_for_new []"), at("new-albums").textContent);
        state.new = 2; await wait(); note(at("new-albums").textContent, document.activeElement.id);
        at("new-albums").click(); await wait(); note(at("heading").textContent, at("similar").hidden, at("actions").textContent);
        const cards = [...document.querySelectorAll("#content .card")];
        note(cards.map(c => [...c.children].slice(1).filter(n => !n.hidden).map(n => n.textContent).join(" / ")).join(" | "));
        cards[1].click(); note(at("actions").textContent); one("#actions .primary").click(); await wait();
        note(calls.findLast(c => c.startsWith("download")));
        state.items = [{ id: 1, artist: "Bob", title: "Ep", cover: "", note: "", done: 0, total: 0, local: false, state: "waiting" }]; await wait();
        note(cards.map(c => c.querySelector(".queued").hidden));
    """, """state.new = 0; fake.download = async () => 1;
        const row = (index, artist, title, type, unseen) => ({ index, artist, title, type, unseen, year: 2026, released: "2026-09-18", cover: "", fans: 9, have: [] });
        fake.new_albums = async () => [row(4, "Ana", "Uno", "Album", true), row(5, "Bob", "Ep", "EP", false)];""") == [
        "true ✦ New from your artists", "✦ New from your artists (2) artist",
        "New from your artists true ",
        "Uno / Ana / Sep 18, 2026  ·  3 songs / New | Ep / Bob / Sep 18, 2026  ·  3 songs",
        "3 songs  ·  about 1 min  ·  5 MBDownload 1 selected", "download [[5],true]", "true,false"]


def test_the_media_keys_do_what_the_buttons_do(drive):
    assert drive("""
        const media = navigator.mediaSession, pauses = () => calls.filter(c => c.startsWith("pause")).length;
        await wait(); note(media.playbackState, media.metadata.title, media.metadata.artist);
        keys.play(); await wait(); note(pauses());  // already playing
        keys.pause(); await wait(); note(pauses(), media.playbackState);
        keys.pause(); await wait(); note(pauses());
        keys.play(); await wait(); note(pauses(), media.playbackState);
        keys.nexttrack(); await wait(); note(calls.findLast(c => c.startsWith("skip")));
    """, """const keys = {}; navigator.mediaSession.setActionHandler = (key, action) => { keys[key] = action; };
        state.player = { title: "One", artist: "Ana", album: "Uno", seconds: 60, elapsed: 5, paused: false, mode: "all", volume: 70 };
        fake.cover = async () => "";
        fake.pause = async () => { state.player.paused = !state.player.paused; };""") == [
        "playing One Ana", "0", "1 paused", "1", "2 playing", "skip [1]"]


def test_the_play_bar_has_a_mode_button_and_a_volume(drive):
    assert drive("""
        await wait(); note(at("mode").ariaLabel, at("volume").value, at("mute").ariaLabel);
        at("mode").click(); await wait(); note(at("mode").ariaLabel);
        at("mute").click(); await wait(); note(at("volume").value, at("mute").ariaLabel, at("waves").hasAttribute("hidden"));
        at("mute").click(); await wait(); note(at("volume").value);
        at("volume").focus(); press("ArrowDown"); note(document.activeElement.id);
        at("volume").click(); note(at("sheet").classList.contains("open"));
    """, """state.player = { title: "One", artist: "Ana", album: "Uno", seconds: 60, elapsed: 5, paused: false, mode: "all", volume: 70 };
        fake.cover = async () => "";
        fake.change_mode = async () => { state.player.mode = "one"; };
        fake.set_volume = async volume => { state.player.volume = volume; };""") == [
        "Repeat all 70 Mute", "Repeat one", "0 Unmute true", "70", "volume", "false"]


def test_space_pauses_except_while_typing_or_selecting(drive):
    assert drive("""
        const paused = () => calls.filter(c => c.startsWith("pause")).length;
        await wait(); at("artist").focus(); press(" "); note(paused());
        at("go-library").click(); await wait(); at("go-library").focus(); press(" "); note(paused());
        at("volume").focus(); press(" "); note(paused());
        await search("Ana"); one(".card").click(); await wait();
        one(".card").focus(); press(" "); note(paused(), one(".card").getAttribute("aria-pressed"));
    """, """state.player = { title: "One", artist: "Ana", album: "Uno", seconds: 60, elapsed: 5, paused: false, mode: "all", volume: 70 };
        fake.cover = async () => "";""") == ["0", "1", "2", "2 true"]

def test_the_cover_in_the_bar_opens_now_playing_and_esc_leaves_it(drive):
    assert drive("""
        const full = () => document.body.classList.contains("full"), rows = () => [...at("sheet-list").querySelectorAll(".row")];
        await wait(); at("now-art").click(); await wait();
        note(full(), at("full").hidden, one("header").inert, rows().length, at("sheet-title").textContent);
        note(rows()[1].className, rows()[1].querySelector(".state").ariaLabel, rows()[0].querySelector(".state"));
        note(document.activeElement === rows()[1]);
        const first = rows()[0]; state.player.elapsed = 9; await wait(); note(rows()[0] === first);
        state.player.paused = true; await wait(); note(rows()[1].className, rows()[1].querySelector(".state").ariaLabel);
        at("player").click(); note(full());
        press("Escape"); note(full(), at("full").hidden, one("header").inert, at("sheet").classList.contains("open"),
            document.activeElement.id, at("sheet-list").style.gridTemplateRows + "|");
    """, """state.playing = 2; state.player = { title: "Two", artist: "Ana", album: "Uno", seconds: 60, elapsed: 5, paused: false, mode: "all", volume: 70 };
        fake.cover = async () => "";
        fake.playlist = async () => ({ album: "Uno", songs: [1, 2, 3].map(id => ({ id, title: "Song " + id, seconds: 60 })) });""") == [
        "true false true 3 Uno", "row now playing Playing ", "true", "true", "row now Paused", "true",
        "false true false false now-art |"]


def test_the_custom_theme_is_shown_while_chosen_and_dropped_on_cancel(drive):
    assert drive("""
        const style = document.documentElement.style, shown = name => style.getPropertyValue(name);
        at("go-settings").click(); await wait(); note(at("customize").hidden);
        // without frames to draw, a dialog says late that it closed: its handler is called by hand
        const closed = at("settings").onclose;
        at("settings").onclose = null;
        // choosing it is enough: the panel opens by itself
        const choose = async () => { at("theme").value = "custom"; at("theme").onchange(); await closed(); await wait(); };
        await choose(); note(at("settings").open, at("look").hidden, document.activeElement.id, shown("--accent"));
        at("look-accent").value = "#ffe14d"; at("look-accent").oninput();
        note(at("look-adjusted").hidden);
        at("appearance").click(); note(shown("color-scheme"), at("look-adjusted").hidden);
        press("Escape"); note(at("look").hidden, "[" + shown("--accent") + "]", calls.find(c => c.startsWith("save_settings")).includes('"custom"'));
        at("go-settings").click(); await wait(); await choose();
        at("look-save").click(); await wait(); note(calls.find(c => c.startsWith("save_look")), at("look").hidden, shown("--accent"));
    """, """let saved = "";
        const all = fake.settings; fake.settings = async () => ({ ...await all(), theme: saved, themes: { "": "Violet", custom: "Custom" } });
        fake.save_settings = async (...args) => { saved = args[5]; return fake.settings(); };
        fake.save_look = async () => { saved = "custom"; return fake.settings(); };""") == [
        "true", "false false look-accent #8b5cf6", "false", "dark true",
        "true [] false", 'save_look ["#8b5cf6","#ec4899",3,70,null] true #8b5cf6']


def test_light_or_dark_is_chosen_in_settings_and_kept_only_by_save(drive):
    assert drive("""
        const box = at("appearance"), scheme = () => "[" + document.documentElement.style.colorScheme + "]";
        const kept = () => calls.filter(c => c.startsWith("set_appearance")).join(" ");
        const closed = at("settings").onclose;  // called by hand, as in the custom theme's test
        at("settings").onclose = null;
        const flip = async button => { at("go-settings").click(); await wait();
            box.click(); note(scheme(), box.textContent.slice(-5)); at("settings").close(button); await closed(); await wait(); };
        await flip(""); note(scheme(), box.textContent.slice(-5), "|" + kept());
        await flip("save"); note(scheme(), kept());
        await flip("save"); note(scheme(), kept());  // the computer's again: it is followed
        at("go-settings").click(); await wait(); at("theme").value = "paper"; at("theme").onchange();
        note(box.disabled, scheme());
    """, """let look = "";
        const all = fake.settings; fake.settings = async () => ({ ...await all(), appearance: look, themes: { "": "Violet", paper: "Paper" } });
        fake.set_appearance = async value => { look = value; };
        fake.save_settings = async () => fake.settings();""") == [
        "[dark]  Dark", "[] Light |", "[dark]  Dark", '[dark] set_appearance ["dark"]',
        "[] Light", '[] set_appearance ["dark"] set_appearance [""]', "true []"]


def test_the_colours_follow_the_cover_of_what_is_playing(drive):
    assert drive("""
        const accent = () => document.documentElement.style.getPropertyValue("--accent");
        const play = async album => { state.player = album && { ...song, album }; await wait(1500); };
        await play("Red"); const red = accent(); note(red);
        await play("Grey"); note("[" + accent() + "]");
        await play("Red"); note(accent() === red);
        await play(null); note("[" + accent() + "]");
        await play("Red"); at("go-settings").click(); await wait();
        at("theme").value = ""; at("theme").onchange(); note("[" + accent() + "]");
        at("theme").value = "cover"; at("theme").onchange(); note(accent() === red);
    """, """const song = { title: "One", artist: "Ana", seconds: 60, elapsed: 5, paused: false, mode: "all", volume: 70 };
        const square = colour => { const canvas = Object.assign(document.createElement("canvas"), { width: 8, height: 8 });
            const draw = canvas.getContext("2d"); draw.fillStyle = colour; draw.fillRect(0, 0, 8, 8); return canvas.toDataURL(); };
        fake.cover = async (artist, album) => square(album === "Red" ? "#e5383b" : "#777777");
        const all = fake.settings; fake.settings = async () => ({ ...await all(), theme: "cover", themes: { "": "Violet", cover: "From the cover" } });""") == [
        "#e5383b", "[]", "true", "[]", "[]", "true"]


def test_a_background_picture_is_chosen_previewed_and_removed(drive):
    assert drive("""
        const wall = at("wallpaper"), shown = () => !wall.hidden && document.body.classList.contains("pictured");
        const sent = () => calls.findLast(c => c.startsWith("save_look"));
        const open = async () => { at("go-settings").click(); await wait(); at("customize").click(); await closed(); await wait(); };
        const closed = at("settings").onclose;
        at("settings").onclose = null;
        await open(); note(shown(), at("look-blur").disabled, at("look-remove").hidden);
        const choose = file => at("look-file").onchange({ target: { files: [file], value: "" } });
        await choose(new Blob(["not a picture"])); note(at("look-unreadable").hidden, shown());
        const canvas = Object.assign(document.createElement("canvas"), { width: 3000, height: 1500 });
        // not toBlob, which may never answer without frames to draw
        const photo = await (await fetch(canvas.toDataURL())).blob();
        await choose(photo);
        note(shown(), at("look-unreadable").hidden, at("look-blur").disabled, wall.style.filter, at("veil").style.opacity);
        at("look-blur").value = 0; at("look-blur").oninput(); note("[" + wall.style.filter + "]");
        const size = new Image();
        await new Promise(done => { size.onload = done; size.src = wall.style.backgroundImage.slice(5, -2); });
        note(size.width, size.height);
        press("Escape"); note(shown());
        await open(); await choose(photo);
        at("look-save").click(); await wait(); note(sent().includes('3,70,"data:image/jpeg;base64,'));
        await open(); note(shown()); at("look-remove").click(); note(shown());
        at("look-save").click(); await wait(); note(sent().endsWith(',3,70,""]'), shown());
    """, """let look = { picture: "" };
        const all = fake.settings; fake.settings = async () => ({ ...await all(), theme: "custom", themes: { custom: "Custom" }, look });
        fake.save_settings = async () => fake.settings();
        fake.save_look = async (...args) => { if (args[4] !== null) look = { picture: args[4] }; return fake.settings(); };""") == [
        "false true true", "false false", "true true false blur(3px) 0.7", "[]", "2560 1280", "false",
        "true", "true", "false", "true false"]


WIDE = "1536,700"
SHELF = """fake.library = async () => [album("Ana", "Uno", 2, 0), album("Ana", "Dos", 2, 0), album("Bob", "Tres", 2, 0)];
    fake.cover = async () => ""; fake.artist_picture = async () => "";
    fake.open_album = async (artist, title) => ["Uno", "Dos", "Tres"].indexOf(title) + 1;
    fake.songs = async id => [1, 2].map(n => ({ id: id * 10 + n, number: n, title: `Song ${id}.${n}`, seconds: 60, state: n === 1 ? "have" : "missing" }));
    fake.play = async id => { state.playing = id;
        state.player = { title: "Song", artist: "Bob", album: "Tres", seconds: 60, elapsed: 1, paused: false, mode: "all", volume: 70 }; };"""


COLUMN = SHELF + """
    const plain = fake.settings; fake.settings = async () => ({ ...await plain(), side_column: true });"""


def test_on_a_wide_window_the_songs_and_the_player_are_beside_the_albums(drive):
    assert drive("""
        const side = () => [at("side").hidden, at("side-title").textContent, at("player").parentElement.id || "body"].join(" ");
        const songs = () => [...document.querySelectorAll("#side-songs b")].map(b => b.textContent).join();
        at("go-library").click(); await wait(); note(side()); note(songs()); note(at("side-idle").hidden);
        document.querySelectorAll(".album .card")[1].click(); await wait(); note(at("heading").textContent, songs());
        document.querySelectorAll(".album .play")[2].click(); await wait(); note(side()); note(at("side-idle").hidden);
        note(document.querySelector("#side-songs .row").className);
        document.querySelector(".album .card").click(); await wait(); note(songs());
        at("now-what").click(); await wait(); note(songs(), at("sheet").classList.contains("open"));
        at("go-downloads").click(); await wait(); note(side());
        at("go-library").click(); await wait(); at("side-details").click(); await wait(); note(at("heading").textContent, side());
    """, COLUMN, WIDE) == [
        "false Uno side-player", "Song 1.1,Song 1.2", "false", "Library Song 2.1,Song 2.2",
        "false Tres side-player", "true", "row now playing", "Song 1.1,Song 1.2", "Song 3.1,Song 3.2 false",
        "true Tres body", "Bob – Tres true Tres body"]


LIKES = COLUMN + """
    const beside = fake.settings; fake.settings = async () => ({ ...await beside(), favourites: true });
    let liked = [];
    const all = fake.songs;
    fake.songs = async id => (await all(id)).map(s => ({ ...s, liked: liked.includes(s.id) }));
    fake.like_song = async id => { liked = liked.includes(id) ? liked.filter(i => i !== id) : [id, ...liked]; };
    fake.favourite_songs = async () => liked.map((id, n) => ({ id, number: n + 1, title: "Liked " + id, artist: "Ana", seconds: 60, state: "have", liked: true }));
    fake.like_album = async () => true;
    const sounds = fake.play;
    fake.play = async (id, favourites) => { await sounds(id); state.player.favourites = favourites; };"""


def test_hearts_make_the_favourites_and_keep_albums_on_top(drive):
    assert drive("""
        const albums = () => [...document.querySelectorAll(".album:not([hidden]) .card b")].map(b => b.textContent).join();
        const songs = () => [...document.querySelectorAll("#side-songs b")].map(b => b.firstChild.textContent).join();
        at("go-library").click(); await wait(); note(albums());
        one("#side-songs .heart").click(); await wait(); note(albums(), one("#side-songs .heart").classList.contains("on"));
        document.querySelectorAll(".album .heart")[2].click(); await wait(); note(albums());
        one(".card.favourites").click(); await wait(); note(at("side-title").textContent, songs());
        one("#side-songs .row").click(); await wait(); note(calls.findLast(c => c.startsWith("play ")));
        at("filter").value = "uno"; at("filter").oninput(); note(albums()); at("filter").value = ""; at("filter").oninput();
        one("#side-songs .heart").click(); await wait(); note(albums(), at("side-title").textContent);
    """, LIKES, WIDE) == [
        "Uno,Dos,Tres", "Favourites,Uno,Dos,Tres true", "Favourites,Tres,Uno,Dos", "Favourites Liked 11",
        "play [11,true]", "Uno", "Tres,Uno,Dos Tres"]  # the last heart gone, so is the card


def test_a_narrow_window_lists_the_favourites_on_their_own_screen(drive):
    assert drive("""
        at("go-library").click(); await wait(); one(".card.favourites").click(); await wait();
        note(at("heading").textContent, [...document.querySelectorAll("#content .row b")].map(b => b.firstChild.textContent).join());
        one("#content .heart").click(); await wait(); note(document.querySelectorAll("#content .row").length);
    """, LIKES + "liked = [11, 21];") == ["Favourites Liked 11,Liked 21", "1"]


def test_a_narrow_window_keeps_the_play_bar_below(drive):
    assert drive("""
        at("go-library").click(); await wait(); note(at("side").hidden, at("player").parentElement.tagName);
    """, SHELF) == ["true BODY"]


def test_an_artist_shows_only_their_albums(drive):
    assert drive("""
        const shown = () => [...document.querySelectorAll(".album:not([hidden]) b")].map(b => b.textContent).join();
        const names = () => [...document.querySelectorAll("#artists button > span:last-child")].map(n => n.textContent).join();
        at("go-library").click(); await wait(); note(names()); note(shown());
        document.querySelectorAll("#artists button")[2].click(); note(shown());
        at("filter").value = "uno"; at("filter").oninput(); note("[" + shown() + "]", document.querySelector("#content .empty").hidden);
        document.querySelector("#artists button").click(); note(shown());
        // without frames to draw, Chrome may never say what is on screen: a face is shown by hand
        await document.querySelectorAll("#artists .face")[1].show();
        note(calls.some(c => c.startsWith("artist_picture")));
    """, SHELF, WIDE) == ["All,Ana,Bob", "Uno,Dos,Tres", "Tres", "[] false", "Uno", "true"]


def test_space_presses_a_button_while_the_song_is_only_ready(drive):
    assert drive("""
        const played = () => calls.filter(c => c.startsWith("pause")).length;
        await wait(); at("go-library").focus(); press(" "); note(played());
        document.activeElement.blur(); press(" "); note(played());
        state.player.waiting = false; await wait(); at("go-library").focus(); press(" "); note(played());
    """, """state.player = { title: "One", artist: "Ana", album: "Uno", seconds: 60, elapsed: 5, paused: true, waiting: true, mode: "all", volume: 70 };
        fake.cover = async () => "";""") == ["0", "1", "2"]


def test_hearts_and_the_column_are_off_until_chosen(drive):
    assert drive("""
        const seen = node => getComputedStyle(node).display !== "none";
        at("go-library").click(); await wait();
        note(at("side").hidden, seen(at("now-heart")), [...document.querySelectorAll(".heart")].some(seen), one(".card.favourites"));
        one(".album .card").click(); await wait(); note(at("heading").textContent);
        const closed = at("settings").onclose;  // called by hand, as in the custom theme's test
        at("settings").onclose = null;
        at("go-settings").click(); await wait(); note(at("favourites").checked, at("side-column").checked);
        at("favourites").checked = at("side-column").checked = true;
        at("settings").close("save"); await closed(); await wait();
        note(calls.findLast(c => c.startsWith("save_settings")).endsWith("true,true,true,false]"));
        at("go-library").click(); await wait(); note(at("side").hidden, seen(one(".album .heart")), !!one(".card.favourites"));
    """, LIKES + """liked = [11]; let on = false;
        fake.settings = async () => ({ ...await plain(), favourites: on, side_column: on });
        fake.save_settings = async (...args) => { on = args[7] && args[8]; return fake.settings(); };""", WIDE) == [
        "true false false ", "Ana – Uno", "false false", "true", "false true true"]


LISTS = SHELF + """
    const bare = fake.settings; fake.settings = async () => ({ ...await bare(), playlists: true });
    let lists = [{ id: 1, name: "Road", colour: 0, songs: [11, 21, 31] }];
    const row = (id, n) => ({ id, number: n + 1, title: "T" + id, artist: "Ana", seconds: 60, state: "have", liked: false });
    const find = id => lists.find(l => l.id === id);
    fake.playlists = async () => lists.map(l => ({ id: l.id, name: l.name, colour: l.colour, count: l.songs.length, seconds: 60 * l.songs.length }));
    fake.playlist_songs = async id => find(id).songs.map(row);
    fake.create_playlist = async (name, songs) => { lists.push({ id: lists.length + 1, name, colour: 1, songs: [...songs] }); return lists.length; };
    fake.rename_playlist = async (id, name) => { find(id).name = name; };
    fake.delete_playlist = async id => { lists = lists.filter(l => l.id !== id); };
    fake.add_to_playlist = async (id, songs) => { find(id).songs.push(...songs); };
    fake.remove_from_playlist = async (id, song) => { find(id).songs = find(id).songs.filter(s => s !== song); };
    fake.move_in_playlist = async (id, song, before) => { const songs = find(id).songs.filter(s => s !== song);
        songs.splice(before === null ? songs.length : songs.indexOf(before), 0, song); find(id).songs = songs; };
    const titles = () => [...document.querySelectorAll("#content .track:not(.ghost) b")].map(b => b.textContent).join();
    const names = () => [...document.querySelectorAll(".lists b")].map(b => b.textContent).join();
    const button = (box, text) => [...document.querySelectorAll(box + " button")].find(b => b.textContent.includes(text));
    const ASKED = "dialog:not(#settings)";
    const answer = name => { if (name !== undefined) one(ASKED + " input").value = name;
        one(ASKED + " form").requestSubmit(one(ASKED + " button[value=yes]")); };"""


def test_playlists_are_off_until_chosen(drive):
    assert drive("""
        const seen = node => !!node && getComputedStyle(node).display !== "none";
        note(at("go-playlists").hidden);
        at("go-library").click(); await wait(); note(seen(one(".album .add")));
    """, SHELF) == ["true", "false"]


def test_a_playlist_is_made_renamed_played_and_deleted(drive):
    assert drive("""
        at("go-playlists").click(); await wait(); note(names(), titles());
        one(".track .what").click(); await wait(); note(calls.findLast(c => c.startsWith("play ")));
        button(".lists", "New playlist").click(); answer("  Calm  "); await wait(); note(names(), "[" + titles() + "]");
        button(".head", "Rename").click(); answer("Slow"); await wait(); note(names());
        button(".head", "Delete").click(); button(ASKED, "Cancel").click(); await wait(); note(names());
        button(".head", "Delete").click(); one(ASKED + " .danger").click(); await wait(); note(names(), titles());
    """, LISTS) == ["Road,New playlist T11,T21,T31", "play [11,false,1]", "Road,Calm,New playlist []",
                    "Road,Slow,New playlist", "Road,Slow,New playlist", "Road,New playlist T11,T21,T31"]


def test_songs_of_a_playlist_are_moved_with_the_arrows_and_removed(drive):
    assert drive("""
        const grip = n => document.querySelectorAll(".grip")[n];
        const key = async (node, name) => { node.focus(); press(name); await wait(); };
        at("go-playlists").click(); await wait();
        await key(grip(0), "ArrowDown"); note(titles(), document.activeElement.dataset.key);
        await key(grip(2), "ArrowUp"); note(titles());
        await key(grip(2), "ArrowDown"); note(titles());
        one(".track .drop").click(); await wait(); note(titles(), one(".lists small").textContent);
        await key(one(".track .what"), "Delete"); note(titles());
    """, LISTS) == ["T21,T11,T31 grip-11", "T21,T31,T11", "T21,T31,T11", "T31,T11 2 songs", "T11"]


def test_a_song_is_dragged_to_another_place(drive):
    assert drive("""
        at("go-playlists").click(); await wait();
        const rows = document.querySelectorAll(".track");
        const spot = (node, by) => { const r = node.getBoundingClientRect(); return { bubbles: true, clientX: r.left + 20, clientY: r.top + by }; };
        const from = spot(rows[2], 10), to = spot(rows[0], 5);
        rows[2].querySelector(".grip").dispatchEvent(new PointerEvent("pointerdown", from));
        dispatchEvent(new PointerEvent("pointermove", to)); await wait();
        note(titles(), !!one(".track.ghost"));
        dispatchEvent(new PointerEvent("pointerup", to)); await wait(1500);
        note(titles(), !!one(".track.ghost"), calls.findLast(c => c.startsWith("move_in_playlist")));
    """, LISTS) == ["T31,T11,T21 true", "T31,T11,T21 false move_in_playlist [1,31,11]"]


def test_the_plus_puts_songs_and_albums_in_a_playlist(drive):
    assert drive("""
        at("go-library").click(); await wait();
        one(".album .add").click(); await wait(); note(one("#menu small").textContent, document.activeElement.textContent);
        press("ArrowDown"); note(document.activeElement.textContent); press("Escape");
        note(!!at("menu"), document.activeElement.classList.contains("add"));
        one(".album .add").click(); await wait(); one("#menu button").click(); await wait();
        note(calls.findLast(c => c.startsWith("add_to_playlist")), !!at("menu"));
        one("#side-songs .add").click(); await wait(); button("#menu", "New playlist").click();
        answer("Fresh"); await wait();
        note(calls.findLast(c => c.startsWith("create_playlist")), at("heading").textContent);
    """, LISTS + """const plain = fake.settings; fake.settings = async () => ({ ...await plain(), side_column: true });""", WIDE) == [
        "Add \u201cUno\u201d to Road3", "+ New playlist\u2026", "false true",
        "add_to_playlist [1,[11]] false", 'create_playlist ["Fresh",[11]] Library']


def test_the_play_bar_switches_between_the_three_views(drive):
    assert drive("""
        const view = name => one(`#views [data-view="${name}"]`);
        const now = () => [at("side").hidden ? "bar" : "column", document.body.classList.contains("full"),
            one("#views [aria-pressed=true]").dataset.view].join(" ");
        note(view("column").hidden);
        at("go-library").click(); await wait(); view("column").click(); await wait(); one(".album .play").click(); await wait();
        view("full").click(); await wait(); note(now());
        view("column").click(); await wait(); note(now());
        view("bar").click(); await wait(); note(now(), calls.filter(c => c.startsWith("set_side_column")).join());
    """, SHELF + """fake.playlist = async () => ({ album: "Uno", songs: [{ id: 11, title: "Song", seconds: 60 }] });""", WIDE) == ["true", "column true full", "column false column",
                          "bar false bar set_side_column [true],set_side_column [false]"]


def test_an_album_has_its_cover_and_plays_from_there(drive):
    assert drive("""
        at("go-library").click(); await wait(); one(".album .card").click(); await wait();
        note(at("content").className, one("#about h2").textContent, one("#about small").textContent,
            one("#about h2 + small + small").textContent);
        one("#about .primary").click(); await wait(); note(calls.findLast(c => c.startsWith("play ")));
        at("back").click(); await wait(); note(at("content").className, !!at("about"));
    """, SHELF) == ["album-page Uno Ana 2 songs  \u00b7  2 min", "play [11,false]", " false"]


def test_the_filter_does_not_mind_accents(drive):
    steps = """
        at("go-library").click(); await wait(); at("filter").value = "rosalia"; at("filter").oninput();
        note([...document.querySelectorAll(".album:not([hidden]) .card b")].map(b => b.textContent).join());
        note([...document.querySelectorAll("#artists button")].slice(1).map(b => b.textContent).join());
        document.querySelectorAll("#artists button")[2].click(); at("filter").value = ""; at("filter").oninput();
        note([...document.querySelectorAll(".album:not([hidden]) .card b")].map(b => b.textContent).join());
    """
    rows = """fake.library = async () => [album("Rosal\u00eda", "Lux", 2, 0), album("ROSALIA", "Motomami", 2, 0), album("Bob", "Dos", 3, 0)];"""
    assert drive(steps, rows) == ["Lux,Motomami", "BBob,RRosal\u00eda", "Lux,Motomami"]  # one artist, however spelled


def test_a_late_answer_does_not_bring_back_the_past_nor_repeat_the_news(drive):
    assert drive("""
        const done = { running: false, to: "phone", result: { copied: 3, failed: [] } };
        state.copy = { running: true, to: "phone", text: "", done: 0, total: 0 }; await wait();
        let toasts = 0; new MutationObserver(() => toasts++).observe(at("toast"), { childList: true, characterData: true, subtree: true });
        const slow = fake.status; let n = 0;
        fake.status = async () => { const now = await slow(); await wait(n++ % 2 ? 50 : 900); return now; };
        state.copy = done; await wait(2500);
        note(toasts);
    """) == ["1"]


def test_a_length_never_shows_sixty_seconds(drive):
    assert drive("note([length(119.6), length(59.7), length(61.2), length(0)].join())") == ["2:00,1:00,1:01,"]


def test_a_window_left_open_goes_on_looking_for_what_is_new(drive):
    assert drive("""
        const looks = () => calls.filter(c => c.startsWith("look_for")).length;
        note(looks()); every.filter(([, ms]) => ms >= 60000).forEach(([act]) => act()); note(looks());
    """, "window.every = []; const real = setInterval; window.setInterval = (act, ms) => { every.push([act, ms]); return real(act, ms); };") == ["3", "6"]


def test_play_on_an_album_goes_on_with_its_paused_first_song(drive):
    assert drive("""
        const plays = () => calls.filter(c => c.startsWith("play [")).length;
        fake.open_album = async () => 7;
        fake.songs = async () => [{ id: 5, number: 1, title: "One", seconds: 9, state: "have" }];
        const player = { id: 5, title: "One", artist: "Ana", album: "Uno", seconds: 9, elapsed: 1, mode: "all", volume: 50, favourites: false };
        state.playing = 5; state.player = { ...player, paused: false }; await wait();
        await playAlbum({ artist: "Ana", album: "Uno" }); note(plays());
        state.player = { ...player, paused: true }; await wait();
        await playAlbum({ artist: "Ana", album: "Uno" }); note(plays());
    """) == ["0", "1"]


def test_a_double_click_counts_once(drive):
    assert drive("""
        const twice = node => { const { left, top } = node.getBoundingClientRect();
          [1, 2].forEach(detail => document.elementFromPoint(left + 5, top + 5).dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, detail }))); };
        fake.songs = async () => [{ id: 5, number: 1, title: "One", seconds: 9, state: "have" }];
        songs(7, { artist: "Ana", album: "Uno" }); await wait();
        twice(one("#content .row")); await wait();
        note(calls.filter(c => c.startsWith("play [")).length);
        fake.videos = async () => [{ number: 0, title: "V", channel: "C", seconds: 9, likely: true }];
        videos(7, { id: 5, title: "One", seconds: 9 }, { artist: "Ana", album: "Uno" }, true); await wait();
        twice(one("#content .entry .row")); await wait();
        note(calls.filter(c => c.startsWith("pick_video [")).length, at("heading").textContent);
        const gone = []; fake.remove = async id => { gone.push(id); state.items = state.items.filter(i => i.id !== id); };
        state.items = [1, 2, 3].map(id => ({ id, artist: "A", title: "T" + id, state: "done", note: "", done: 1, total: 1, cover: "" }));
        at("go-downloads").click(); await wait();
        for (const detail of [1, 2]) { one("#content .remove").dispatchEvent(new MouseEvent("click", { bubbles: true, detail })); await wait(); }
        note(gone.join());  // taking several away in a row is meant
    """) == ["1", "1 Ana \u2013 Uno", "1,2"]


def test_send_pressed_twice_sends_once(drive):
    assert drive("""
        at("phone").click(); await wait(); one("#content .column .row").click();
        const send = one("#actions .primary"); note(send.textContent);
        for (const detail of [1, 2]) send.dispatchEvent(new MouseEvent("click", { bubbles: true, detail }));
        await wait(); note(calls.filter(c => c.startsWith("to_phone")).length);
    """)[1:] == ["1"]


def test_a_screen_that_cannot_load_says_why(drive):
    assert drive("""
        at("go-library").click(); await wait(); note(at("status").textContent);
        fake.library = async () => [album("Ana", "Uno", 1, 0)];
        at("go-library").click(); await wait(); note(at("status").textContent, document.querySelectorAll(".album .card").length);
    """, "fake.library = async () => { throw new Error('the disk is asleep'); };") == ["Something went wrong: the disk is asleep", " 1"]


def test_play_beside_the_library_pressed_twice_plays(drive):
    assert drive("""
        for (const detail of [1, 2]) at("side-play").dispatchEvent(new MouseEvent("click", { bubbles: true, detail }));
        await wait(); note(calls.filter(c => c.startsWith("play [")).length);
    """, "const all = fake.settings; fake.settings = async () => ({ ...await all(), side_column: true });"
         "addEventListener('pywebviewready', () => setTimeout(() => document.getElementById('go-library').click(), 100));", "1200,800") == ["1"]


def test_the_filter_is_beside_the_title_and_covers_leave_no_hole(drive):
    steps = """
        const beside = () => { const f = at("filter").getBoundingClientRect(), h = at("heading").getBoundingClientRect(); return f.top < h.bottom && f.left > h.right; };
        for (const id of ["go-library", "phone"]) { at(id).click(); await wait(); note(id, beside()); }
        screen(incomplete); await wait(); note("incomplete", beside());
        state.items = [{ id: 1, artist: "Ana", title: "Uno", state: "partial", note: "", done: 1, total: 2, cover: "", local: true }];
        at("go-downloads").click(); await wait(); note(one("#content .row .art-box").textContent, calls.includes('cover ["Ana","Uno"]'));
    """
    before = "fake.library = async () => [{ ...album('Ana', 'Uno', 2, 1), missing: 1, songs: 3 }];"
    assert drive(steps, before) == ["go-library true", "phone true", "incomplete true", "U true"]


def test_a_cover_that_cannot_be_loaded_leaves_no_hole(drive):
    steps = """
        state.items = [{ id: 1, artist: "Ana", title: "Uno", state: "waiting", note: "", done: 0, total: 0, cover: "data:image/png;base64,xx", local: false }];
        at("go-downloads").click(); await wait(); await wait(); note(one("#content .row .art-box")?.textContent);
    """
    assert drive(steps) == ["U"]


def test_an_empty_app_offers_only_what_can_be_used(drive):
    steps = """
        note(at("new-albums").hidden);
        at("go-library").click(); await wait(); note(at("filter").hidden);
        at("phone").click(); await wait(); note(at("filter").hidden, at("content").textContent.split("Set up your phone in").length - 1);
    """
    before = "const usual = fake.settings; fake.library = async () => []; fake.settings = async () => ({ ...await usual(), started: %s, phone_host: '' });"
    assert drive(steps, before % "false") == ["true", "true", "true 1"]
    assert drive('note(at("new-albums").hidden);', before % "true") == ["false"]
    first = """
        state.items = [{ id: 1, artist: "Ana", title: "Uno", state: "done", note: "", done: 1, total: 1, cover: "", local: false }];
        at("go-downloads").click(); await wait(2500); at("go-search").click(); await wait(); note(at("new-albums").hidden);
    """
    assert drive(first, before % "false") == ["false"]


def test_a_number_in_the_name_of_an_album_is_not_a_count_of_fans(drive):
    steps = """
        fake.artists = async () => [{ name: "Her", note: "1989 (Deluxe)", picture: "" }, { name: "Him", note: "Deezer, 13414 fans", picture: "" }];
        at("artist").value = "x"; at("find").requestSubmit(); await wait();
        note([...document.querySelectorAll(".card small")].map(s => s.textContent).join("|"));
    """
    assert drive(steps) == ["1989 (Deluxe)|13,414 fans"]


def test_the_folder_chosen_is_written_in_the_settings(drive):
    steps = """
        at("go-settings").click(); await wait(); const before = at("library-dir").value;
        fake.choose_folder = async () => ""; at("choose-folder").click(); await wait(); note(at("library-dir").value === before);
        fake.choose_folder = async () => "/Volumes/Disk/Music"; at("choose-folder").click(); await wait(); note(at("library-dir").value);
    """
    assert drive(steps) == ["true", "/Volumes/Disk/Music"]


def test_adding_that_fails_is_said_and_can_be_tried_again(drive):
    steps = """
        await search("A"); one("#content .card").click(); await wait();
        fake.download = async () => { throw new Error("disk"); };
        [...document.querySelectorAll("#actions button")].at(-1).click(); await wait();
        note(at("status").textContent); note([...document.querySelectorAll("#actions button")].at(-1).disabled);
    """
    assert drive(steps) == ["Something went wrong: disk", "false"]


def test_the_album_searched_for_comes_first(drive):
    steps = """
        fake.albums = async () => ["X", "Y", "Z"].map((title, index) => ({ index, title, year: 2000, type: "Album", cover: "", fans: index ? 0 : 9, have: [], wanted: title === "Z" }));
        await search("z"); one("#content .card").click(); await wait();
        note([...document.querySelectorAll("#content .card b")].map(b => b.textContent).join());
    """
    assert drive(steps) == ["Z,X,Y"]


def test_nothing_fails_in_silence(drive):
    steps = """
        fake.open_folder = async () => { throw new Error("no such folder"); };
        at("go-settings").click(); await wait(); at("folder").click(); await wait(); note(at("status").textContent);
    """
    assert drive(steps)[-1] == "Something went wrong: no such folder"


def test_settings_that_are_refused_are_not_shown_as_if_kept(drive):
    steps = """
        fake.save_settings = async () => { throw new Error("no such folder"); };
        at("go-settings").click(); await wait(); at("remove-sent").click(); at("library-dir").value = "x";
        const closed = at("settings").onclose;  // called by hand, as in the custom theme's test
        at("settings").onclose = null; at("settings").close("save"); await closed(); await wait();
        note(at("status").textContent, at("remove-sent").checked, at("library-dir").value === "");
        note(calls.some(c => c.startsWith("set_appearance")));
    """
    assert drive(steps) == ["Something went wrong: no such folder true true", "false"]


def test_a_button_whose_work_failed_can_be_pressed_again(drive):
    steps = """
        fake.library = async () => [{ ...album("Ana", "Uno", 2, 0), missing: 1, songs: 3 }];
        fake.find_all_missing = async () => { throw new Error("busy disk"); };
        at("go-library").click(); await wait();
        const all = [...document.querySelectorAll("#content .summary button")].at(-1);
        all.click(); note(all.disabled); await wait(); note(all.disabled, at("status").textContent);
    """
    assert drive(steps)[0] == "true" and drive(steps)[-1] == "false Something went wrong: busy disk"
