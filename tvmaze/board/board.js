// The game board. Python decides everything that matters (is the guess right, how does it compare);
// this file draws what Python sends in `data`, handles typing and clicking, and animates only what is new.
//
// data = {
//   options: [[id, name, label], ...]   every show of the pool, most popular first (for the autocomplete)
//   preload: [url, ...]                 images of the next round, fetched early so the next round opens instantly
//   round: {
//     token, title, status ("playing" | "won" | "lost"), used (guesses made), max_guesses, message,
//     stills: [{url, x, y}], still_by_wrong: [...], zoom_by_wrong: [...],
//     guesses: [{id, name, skipped, correct, cells: [{column, text, state, symbol, note}]}],   in order; cells is empty
//                  for a skip (and for guesses of an earlier session): they become a thin bar in their slot
//     clues: [{label, text}],                                                                   the visible ones
//     answer: {name, facts, points, url, poster, share, next_label}  (only once the round is over)
//   }
// }
// The board sends one trigger, "action": {type: "guess", id | text} | {type: "skip"} | {type: "next"}.

const EASE = "cubic-bezier(0.4, 0, 0.2, 1)"; // slow in, slow out; never linear
const EASE_OVERSHOOT = "cubic-bezier(0.34, 1.56, 0.64, 1)"; // goes a little too far, then settles (follow-through)
const state = new WeakMap(); // one board state per mounted component

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// Same idea as game.normalize_title in Python: no case, no accents, no punctuation, no leading The/A/An.
function normalize(text) {
  const t = text
    .replace(/&/g, " and ")
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
  return t.replace(/^(the|a|an)\s+/, "") || t;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text; // textContent, never innerHTML: show data is not trusted markup
  return node;
}

export default function (component) {
  const { data, parentElement, setTriggerValue } = component;
  let s = state.get(parentElement);
  if (!s) {
    s = setup(parentElement);
    state.set(parentElement, s);
  }
  s.send = setTriggerValue; // a fresh function on every run
  render(s, data);
  return () => state.delete(parentElement);
}

// ----------------------------------------------------------------------------------------------
// One-time setup: find the elements and attach the event handlers (once, not on every render).
// ----------------------------------------------------------------------------------------------
function setup(root) {
  const q = (selector) => root.querySelector(selector);
  const s = {
    root, board: q(".board"), frame: q(".frame"), clues: q(".clues"), slots: q(".slots"), legend: q(".legend"),
    input: q(".input"), list: q(".suggestions"), guessBtn: q(".guess-btn"), skipBtn: q(".skip-btn"),
    message: q(".message"), answer: q(".answer"), guessbox: q(".guessbox"), counter: q(".counter"),
    title: q(".round-title"), nextBtn: q(".next-btn"), copyBtn: q(".copy-btn"),
    token: null, optionsKey: null, opts: [], guessed: new Set(), shown: { guesses: 0, clues: 0 },
    img: null, zoom: 3, status: "playing", busy: false, matches: [], active: 0, n: 0, share: "",
  };

  s.input.addEventListener("input", () => {
    s.message.textContent = "";
    s.guessBtn.disabled = s.input.value.trim() === "";
    updateSuggestions(s);
  });
  s.input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!s.matches.length) return;
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      s.active = (s.active + step + s.matches.length) % s.matches.length;
      paintActive(s);
    } else if (event.key === "Enter") {
      event.preventDefault();
      submitTyped(s);
    } else if (event.key === "Escape") {
      closeSuggestions(s);
    }
  });
  s.input.addEventListener("blur", () => setTimeout(() => closeSuggestions(s), 120));
  s.list.addEventListener("mousedown", (event) => event.preventDefault()); // keep the focus in the input
  s.list.addEventListener("click", (event) => {
    const item = event.target.closest(".option");
    if (item) guessId(s, Number(item.dataset.id));
  });
  s.guessBtn.addEventListener("click", () => submitTyped(s));
  s.skipBtn.addEventListener("click", () => act(s, { type: "skip" }));
  s.nextBtn.addEventListener("click", () => act(s, { type: "next" }));
  s.copyBtn.addEventListener("click", () => copyResult(s));
  return s;
}

function act(s, payload) {
  if (s.busy) return;
  s.busy = true;
  setTimeout(() => (s.busy = false), 1500); // safety net: never leave the board stuck
  s.n += 1;
  s.send("action", { ...payload, n: s.n });
}

function guessId(s, id) {
  closeSuggestions(s);
  s.input.value = "";
  s.guessBtn.disabled = true;
  act(s, { type: "guess", id });
}

function submitTyped(s) {
  const text = s.input.value.trim();
  if (!text) return;
  if (s.matches.length) {
    guessId(s, s.matches[s.active].id); // Enter takes the highlighted suggestion, like any search box
  } else {
    s.input.value = "";
    s.guessBtn.disabled = true;
    act(s, { type: "guess", text }); // nothing suggested: Python tries a typo-tolerant match
  }
}

// ----------------------------------------------------------------------------------------------
// Autocomplete
// ----------------------------------------------------------------------------------------------
function updateSuggestions(s) {
  const query = normalize(s.input.value);
  s.matches = [];
  if (query) {
    const hits = [];
    for (const option of s.opts) {
      if (s.guessed.has(option.id)) continue;
      // Rank 0: starts with the query, 1: a word starts with it, 2: contains it. The list is in popularity order,
      // so the position in it breaks ties and famous shows come first.
      const rank = option.norm.startsWith(query) ? 0 : option.norm.includes(" " + query) ? 1 : option.norm.includes(query) ? 2 : -1;
      if (rank >= 0) hits.push([rank, hits.length, option]);
    }
    hits.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    s.matches = hits.slice(0, 8).map((hit) => hit[2]);
  }
  s.active = 0;
  s.list.replaceChildren(
    ...s.matches.map((option, i) => {
      const item = el("li", "option");
      item.id = "opt-" + i;
      item.setAttribute("role", "option");
      item.dataset.id = option.id;
      item.append(el("span", "name", option.name), el("span", "meta", option.label.slice(option.name.length).trim()));
      return item;
    })
  );
  s.list.hidden = s.matches.length === 0;
  s.input.setAttribute("aria-expanded", String(s.matches.length > 0));
  paintActive(s);
}

function paintActive(s) {
  [...s.list.children].forEach((item, i) => item.setAttribute("aria-selected", String(i === s.active)));
  if (s.matches.length) s.input.setAttribute("aria-activedescendant", "opt-" + s.active);
  else s.input.removeAttribute("aria-activedescendant");
  const current = s.list.children[s.active];
  if (current) current.scrollIntoView({ block: "nearest" });
}

function closeSuggestions(s) {
  s.matches = [];
  s.list.replaceChildren();
  s.list.hidden = true;
  s.input.setAttribute("aria-expanded", "false");
}

// ----------------------------------------------------------------------------------------------
// Drawing a round
// ----------------------------------------------------------------------------------------------
function render(s, data) {
  const r = data.round;
  const fresh = r.token !== s.token;

  const optionsKey = data.options.length + ":" + (data.options[0] || [0])[0];
  if (optionsKey !== s.optionsKey) {
    s.optionsKey = optionsKey;
    // The autocomplete matches on the name only, not on "(2008, US)".
    s.opts = data.options.map(([id, name, label]) => ({ id, name, label, norm: normalize(name) }));
  }
  s.guessed = new Set(r.guesses.filter((g) => g.id).map((g) => g.id));
  s.busy = false;

  const animate = !fresh && !reducedMotion();
  if (fresh) reset(s, r, data);

  const wrong = r.guesses.filter((g) => !g.correct).length;
  const playing = r.status === "playing";
  s.title.textContent = r.title;
  s.counter.textContent = playing ? `Guess ${r.used + 1} of ${r.max_guesses}` : r.status === "won" ? `Solved on guess ${r.used}` : "Not solved";
  s.message.textContent = r.message || "";

  // Timeline of one update, in milliseconds. Only one thing moves at a time: input shake, then the new row,
  // then the picture, then the new clue, then the answer. `t` is where the next step starts.
  let t = 0;
  const added = r.guesses.slice(s.shown.guesses);
  added.forEach((guess, i) => {
    const isLast = i === added.length - 1;
    const slot = fillSlot(s, s.shown.guesses + i, guess);
    if (animate && isLast) {
      if (!guess.correct && !guess.skipped) {
        shake(s.guessbox.querySelector(".field"));
        t = 200;
      }
      t = flipSlot(slot, t);
    }
  });
  s.shown.guesses = r.guesses.length;
  s.legend.hidden = !r.guesses.some((g) => g.cells.length);

  s.frame.hidden = r.stills.length === 0; // a finished round reopened later may have no pictures (details unavailable)
  if (r.stills.length) {
    const stillIndex = Math.min(r.still_by_wrong[Math.min(wrong, r.still_by_wrong.length - 1)], r.stills.length - 1);
    const zoom = playing ? r.zoom_by_wrong[Math.min(wrong, r.zoom_by_wrong.length - 1)] : 1; // a finished round shows the whole picture
    t = showStill(s, r.stills[stillIndex], zoom, animate, t);
  }

  const newClues = r.clues.slice(s.shown.clues);
  newClues.forEach((clue) => {
    const item = el("li", "clue");
    item.append(el("span", "clue-label", clue.label), el("span", "clue-text", clue.text));
    s.clues.append(item);
    if (animate) {
      item.animate([{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }], { duration: 200, delay: t, easing: EASE, fill: "backwards" });
      t += 200;
    }
  });
  s.shown.clues = r.clues.length;

  // The border and the wider picture of a finished round appear when the picture has finished zooming out.
  const applyStatus = () => (s.board.dataset.status = r.status);
  if (animate && !playing) setTimeout(applyStatus, t);
  else applyStatus();

  const wasPlaying = s.status === "playing";
  s.status = r.status;
  s.guessbox.hidden = !playing;
  if (!playing) closeSuggestions(s);
  if (!playing) showAnswer(s, r, animate && wasPlaying, t);

  if (fresh && playing && !window.matchMedia("(pointer: coarse)").matches) s.input.focus({ preventScroll: true });
}

// A new round (or the first render): clear everything and draw the final state without any animation.
function reset(s, r, data) {
  s.token = r.token;
  s.slots.replaceChildren();
  // Six fixed slots from the start, so the player always sees how many tries are left.
  for (let i = 1; i <= r.max_guesses; i++) {
    const slot = el("li", "slot slot-empty");
    slot.dataset.n = i;
    slot.textContent = String(i);
    s.slots.append(slot);
  }
  s.board.dataset.status = "playing";
  s.clues.replaceChildren();
  s.frame.querySelectorAll(".still").forEach((img) => img.remove());
  s.frame.classList.remove("is-broken");
  s.img = null;
  s.shown = { guesses: 0, clues: 0 };
  s.status = "playing";
  s.answer.hidden = true;
  s.input.value = "";
  s.guessBtn.disabled = true;
  closeSuggestions(s);
  // Download this round's pictures and the next round's now, so nothing waits for the network later.
  [...r.stills.map((still) => still.url), ...(data.preload || [])].forEach((url) => (new Image().src = url));
}

// Put a guess into its slot: a full comparison row, or a thin bar for a skip (or for a guess whose details were not saved).
function fillSlot(s, index, guess) {
  const slot = s.slots.children[index];
  slot.className = "slot";
  const number = el("span", "slot-num", String(index + 1));
  if (!guess.cells.length) {
    slot.className = "slot slot-bar" + (guess.correct ? " solved" : "");
    slot.replaceChildren(number, el("span", "", guess.skipped ? "Skipped" : guess.correct ? "Solved" : "Wrong guess"));
    return slot;
  }
  const name = el("div", "slot-name");
  name.append(number, " ", guess.name);
  const tiles = el("div", "tiles");
  tiles.setAttribute("role", "list");
  for (const cell of guess.cells) {
    const tile = el("div", "tile " + cell.state);
    tile.setAttribute("role", "listitem");
    tile.setAttribute("aria-label", `${cell.column}: ${cell.text}, ${cell.note}`);
    const symbol = el("span", "tile-symbol", cell.symbol);
    symbol.setAttribute("aria-hidden", "true");
    tile.append(symbol, el("span", "tile-value", cell.text), el("span", "tile-label", cell.column));
    tiles.append(tile);
  }
  slot.replaceChildren(name, tiles);
  return slot;
}

// ----------------------------------------------------------------------------------------------
// Motion. Every animation is at most 300 ms; the whole update is only long because the steps run one after another.
// ----------------------------------------------------------------------------------------------

// The input shakes: a wrong guess should feel wrong.
function shake(node) {
  node.animate(
    [{ transform: "translateX(0)" }, { transform: "translateX(-8px)" }, { transform: "translateX(7px)" }, { transform: "translateX(-4px)" }, { transform: "translateX(0)" }],
    { duration: 200, easing: EASE }
  );
}

// The tiles of the new row flip in one after another (60 ms apart) and overshoot a little. Returns when the row is done.
function flipSlot(slot, start) {
  const tiles = [...slot.querySelectorAll(".tile")];
  slot.querySelector(".slot-name, span")?.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 150, delay: start, easing: EASE, fill: "backwards" });
  if (!tiles.length) {
    slot.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 150, delay: start, easing: EASE, fill: "backwards" });
    return start + 150;
  }
  tiles.forEach((tile, i) => {
    tile.animate(
      [
        { transform: "rotateX(90deg)", opacity: 0 },
        { transform: "rotateX(-14deg)", opacity: 1, offset: 0.75 },
        { transform: "rotateX(0deg)", opacity: 1 },
      ],
      { duration: 240, delay: start + i * 60, easing: EASE, fill: "backwards" }
    );
  });
  return start + (tiles.length - 1) * 60 + 240;
}

// Show the still at the right zoom. A different still fades in on top of the old one; the same still zooms.
function showStill(s, still, zoom, animate, start) {
  const origin = `${still.x}% ${still.y}%`;
  if (!s.img || s.img.dataset.url !== still.url) {
    const previous = s.img;
    const img = el("img", "still");
    img.alt = "A still from an episode of the show";
    img.dataset.url = still.url;
    img.src = still.url;
    img.style.transformOrigin = origin;
    img.style.transform = `scale(${zoom})`;
    img.addEventListener("error", () => s.frame.classList.add("is-broken"));
    s.frame.append(img);
    s.img = img;
    s.zoom = zoom;
    if (previous && animate) {
      const fade = img.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 200, delay: start, easing: EASE, fill: "backwards" });
      const done = () => previous.remove();
      fade.finished.then(done, done);
      return start + 200;
    }
    if (previous) previous.remove();
    return start;
  }
  if (zoom !== s.zoom) {
    if (animate) {
      s.img.animate([{ transform: `scale(${s.zoom})` }, { transform: `scale(${zoom})` }], { duration: 280, delay: start, easing: EASE, fill: "backwards" });
    }
    s.img.style.transform = `scale(${zoom})`;
    s.zoom = zoom;
    return animate ? start + 280 : start;
  }
  return start;
}

// ----------------------------------------------------------------------------------------------
// End of the round
// ----------------------------------------------------------------------------------------------
function showAnswer(s, r, animate, start) {
  const a = r.answer;
  s.share = a.share;
  s.board.querySelector(".answer-name").textContent = a.name;
  s.board.querySelector(".answer-facts").textContent = a.facts;
  s.board.querySelector(".answer-points").textContent = a.points;
  s.board.querySelector(".share").textContent = a.share;
  const link = s.board.querySelector(".answer-link");
  link.href = a.url;
  const poster = s.board.querySelector(".poster");
  poster.hidden = !a.poster;
  if (a.poster) {
    poster.src = a.poster;
    poster.alt = "Poster of " + a.name;
  }
  s.nextBtn.textContent = a.next_label;
  s.nextBtn.hidden = !a.next_label; // the daily puzzle has no next round
  s.copyBtn.textContent = "Copy result";
  s.answer.hidden = false;
  if (animate) {
    // Squash and stretch: the answer pops in slightly too big and settles.
    s.answer.animate(
      [{ opacity: 0, transform: "scale(0.92)" }, { opacity: 1, transform: "scale(1)" }],
      { duration: 300, delay: start, easing: EASE_OVERSHOOT, fill: "backwards" }
    );
  }
  // The reveal is at the top of the board: if the page is scrolled past it (the slots are below), bring it back.
  setTimeout(() => {
    if (s.board.getBoundingClientRect().top < 0) s.board.scrollIntoView({ block: "start", behavior: animate ? "smooth" : "auto" });
  }, animate ? start + 100 : 0);
}

async function copyResult(s) {
  try {
    await navigator.clipboard.writeText(s.share);
    s.copyBtn.textContent = "Copied";
  } catch {
    // Clipboard blocked (an insecure page, an old browser): select the text so Ctrl/Cmd+C works.
    const range = document.createRange();
    range.selectNodeContents(s.board.querySelector(".share"));
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    s.copyBtn.textContent = "Press Ctrl/Cmd+C";
  }
}
