"use strict";

const $ = id => document.getElementById(id);
const root = document.documentElement;
const api = () => window.pywebview.api;
const state = {
  language: "he", size: 18, textSize: 0, consent: "unasked", book: null, page: null, view: null, selected: null,
  editor: null, zoom: 1, share: 46, busy: false, epoch: 0, refresh: false,
  bookRefresh: false, importing: false, updatedAt: 0, dropped: false, stripIndex: 0,
  overCap: new Map(),
  stripPages: [], dirtyCards: new Set(),
  reviewAll: false,
  savedPage: null, finishRevision: null, track: new Map(), libraryBooks: [],
  selectingLines: false, framing: false, kindLines: new Set(),
};
const kinds = ["text", "heading", "verse", "footnote", "page_number", "running_head", "caption"];
const problems = new Set([
  "book_missing", "edit_denied", "edit_full", "edit_partial",
  "bad_change", "bad_key", "bug", "cut_changed", "cut_elsewhere", "cut_other_text", "cut_turn", "cut_typed", "disk_full", "typed_finished", "typed_file_open", "typed_other_file", "cloud_unavailable", "docx_extension", "txt_extension", "encrypted", "key_access", "laying", "line_changed", "newer_page", "file_missing", "file_open", "no_pages", "no_such_place",
  "word_changed", "word_gone", "not_read_yet", "not_supported", "page_open", "read_first", "rights_question", "stale_choice", "stale_page", "undo_changed", "unreadable", "unread_places",
]);
const services = ["gemini", "claude"];
const pageStateMark = {new: "○", reading: "…", ready: "●", open: "◐", done: "✓"};
let lookedSave = Promise.resolve();
let queuedVisits = null;
let visitTimer;
let advancing = false;
let tokenRows, pageTokens;
let tokensById = new Map();
let tokenLines = new Map();
const wordNodes = new Map(), lineNodes = new Map();
let selectedNode, focusableWord, wordBadge;
let trackShape = "", trackActive = null;

function t(key, values = {}) {
  const value = STRINGS[state.language][key] ?? STRINGS[state.language].bug;
  return value.replace(/\{(\w+)\}/g, (_, name) => values[name] ?? "");
}

function el(tag, text = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

// A <bdi> takes its direction from its first letter. Text with none, such as "125)", "²)" or "(3", would fall back to
// left-to-right and show its brackets the wrong way round on a Hebrew page. Only a left-to-right letter makes it so.
const LTR_LETTER = /(?![\p{Script=Hebrew}\p{Script=Arabic}\p{Script=Syriac}\p{Script=Thaana}])\p{L}/u;
function textDir(text) {
  return LTR_LETTER.test(text ?? "") ? "auto" : "rtl";
}

function bidiText(node, text) {
  node.textContent = text;
  node.dir = textDir(text);
  return node;
}

function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const symbol = document.createElementNS(ns, "svg");
  symbol.classList.add("ico");
  if (["back", "forward", "undo"].includes(name)) symbol.classList.add("flip");
  symbol.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#icon-" + name);
  symbol.append(use);
  return symbol;
}

function button(text, handler, className = "") {
  const node = el("button", text, className);
  node.type = "button";
  node.onclick = handler;
  return node;
}

function translate() {
  root.lang = state.language;
  root.dir = state.language === "he" ? "rtl" : "ltr";
  document.title = state.book ? `⁨${state.book.title}⁩ · ${t("app")}` : t("app");
  for (const [data, attr] of [["t", null], ["title", "title"], ["label", "aria-label"], ["alt", "alt"]]) {
    for (const node of document.querySelectorAll(`[data-${data}]`)) {
      const text = t(node.dataset[data]);
      if (attr) node.setAttribute(attr, text);
      else node.textContent = text;
      if (data === "title") node.setAttribute("aria-label", text);
    }
  }
  const pageIndex = state.book?.pages.findIndex(page => page.id === state.page) ?? -1;
  if (pageIndex >= 0) $("image").alt = t("scanOfPage", {number: pageIndex + 1});
  contributeLabel();
  if (state.size) applyTextSize(state.size);
  $("language").lang = $("book-language").lang = state.language === "he" ? "en" : "he";
  for (const [id, bulk] of [["line-kind-buttons", false], ["bulk-kind-buttons", true]]) {
    $(id).replaceChildren(...kinds.map((kind, index) => {
      const action = button(t(kind), () => act(() => setLineKinds(kind, bulk ? state.kindLines : [state.editor.id])));
      action.dataset.kind = kind;
      action.setAttribute("aria-keyshortcuts", `Alt+${index + 1}`);
      return action;
    }));
  }
}

function status(key, values) {
  const target = document.querySelector("dialog[open] .dialog-status") ?? $("status");
  showMessage(target, key, values);
}

// An unexpected failure: its code, and the details (version, system, where it failed; nothing of the book) to copy and send.
function showFailure(error) {
  const target = document.querySelector("dialog[open] .dialog-status") ?? $("status");
  showMessage(target, "exportFailed", {code: error.code}, "warning");
  const box = el("textarea", error.details);
  box.readOnly = true;
  box.rows = 6;
  box.className = "failure-details";
  box.dir = "ltr";
  const copy = button(t("copyDetails"), async () => {
    box.select();
    let copied = false;
    try {
      await navigator.clipboard.writeText(error.details);
      copied = true;
    } catch {
      copied = document.execCommand?.("copy") === true;
    }
    if (copied) copy.textContent = t("detailsCopied");
  });
  copy.className = "failure-copy";
  target.append(copy, box);
}

function showMessage(target, key, values, sign = problems.has(key) ? "warning" : null) {
  const text = key ? t(key, values) : "";
  const warning = sign === "warning";
  target.classList.toggle("problem", warning);
  target.setAttribute("role", warning ? "alert" : "status");
  target.replaceChildren();
  if (sign) target.append(icon(sign));
  if (text) target.append(el("span", text));
}

async function request(name, ...args) {
  const result = await api()[name](...args);
  if (result?.error) throw Object.assign(new Error(result.error), {reason: result.reason, code: result.code, details: result.details, file: result.file});
  return result;
}

const call = (name, ...args) => request("call", name, ...args);

async function act(work) {
  if (state.busy) return;
  state.busy = true;
  state.epoch += 1;
  status();
  try {
    await work();
  } catch (error) {
    if (error.details) showFailure(error);
    else status(error.message);
  } finally {
    state.busy = false;
  }
}

function lines() {
  return state.view?.text?.lines ?? [];
}

function tokens() {
  const rows = state.view?.text?.lines;
  if (rows !== tokenRows || !pageTokens) {
    tokenRows = rows;
    pageTokens = (rows ?? []).flatMap(line => line.tokens).filter(token => !settledEmpty(token));
    tokensById = new Map(pageTokens.map(token => [token.id, token]));
    tokenLines = new Map((rows ?? []).flatMap(line => line.tokens.map(token => [token.id, line])));
  }
  return pageTokens;
}

function tokenById(id) {
  tokens();
  return tokensById.get(id);
}

function currentToken() {
  return tokenById(state.selected);
}

function wordNode(id) {
  return wordNodes.get(id);
}

function lineNode(id) {
  return lineNodes.get(id);
}

function savedTime() {
  return new Date().toLocaleTimeString(state.language === "he" ? "he-IL" : "en-GB", {hour: "2-digit", minute: "2-digit"});
}

function drawStats(view, previous) {
  // "N to check" is the page's places still to check: a button to the next one, so the number is never a riddle.
  const stats = view.text && view.stats;
  const box = $("page-stats");
  if (!stats) {
    box.replaceChildren();
  } else {
    const left = stats.left ? el("button", t("pageStatsLeft", stats), "quiet-button stats-left") : t("pageStatsLeft", stats);
    if (stats.left) {
      left.type = "button";
      left.title = t("pageStatsLeftHelp");
      left.onclick = () => act(() => moveNext(false));
    }
    box.replaceChildren(t("pageStatsBase", stats), " · ", left, " · ", t("pageStatsUnflagged", stats));
  }
  const before = previous?.text?.revision;
  if (previous?.page?.id === view.page?.id && before != null && view.text?.revision != null && view.text.revision !== before) {
    $("autosave").textContent = t("autosaved", {time: savedTime()});
  }
}

// The book was edited on two computers: this page, or another one, also has the text of the other computer.
function drawOtherText(view) {
  const pages = new Set(state.book.other_texts ?? []);
  if (view.other_text) pages.add(state.page);
  else pages.delete(state.page);
  state.book.other_texts = Array.from(pages);
  $("other-text").hidden = !pages.size;
  $("other-text-show").hidden = $("other-text-keep").hidden = !view.other_text;
  if (!pages.size) return;
  const numbers = state.book.pages.flatMap((page, index) => pages.has(page.id) ? [index + 1] : []);
  $("other-text-note").textContent = view.other_text ? t("otherTextHere") : t("otherTextPages", {pages: numbers.join(", ")});
}

// A page was cut or joined here, and then a correction of the page as it was came from another computer. It is shown, never put in.
function drawLateText() {
  const late = state.book.late_texts?.[0];
  $("late-text").hidden = !late;
  if (!late) return;
  const numbers = state.book.pages.flatMap((page, index) => late.now.includes(page.id) ? [index + 1] : []);
  $("late-text-note").textContent = t("lateTextHere", {page: numbers.join(", ")});
}

async function showLateText() {
  const late = state.book.late_texts[0];
  const view = await call("late_text", late.page, late.mark);
  $("late-text-lines").replaceChildren(...view.lines.map(words => {
    const row = el("p");
    words.forEach((word, n) => row.append(n ? " " : "", word.missing ? el("mark", word.text) : word.text));
    return row;
  }), ...(view.notes.length ? [el("p", t("lateTextNotes")), ...view.notes.map(note => el("p", note))] : []));
  $("late-text-settle").onclick = () => act(async () => {
    state.book = await call("settle_late_text", late.page, late.mark);
    $("late-text-dialog").close();
    drawLateText();
  });
  $("late-text-dialog").showModal();
}

function updatePageStatus(view) {
  const previous = state.view;
  state.view = view;
  drawStats(view, previous);
  const strong = view.review_groups?.strong.length ?? 0;
  const soft = view.review_groups?.soft.length ?? 0;
  const families = view.reader_family_count;
  const oneReader = Boolean(view.text) && families === 1;
  if (!oneReader) state.reviewAll = false;
  drawWaiting(view);
  $("undo").disabled = !view.undo && !view.undo_cut;
  $("redo").disabled = !view.redo;
  $("note").disabled = $("next").disabled = !view.text;
  if (view.second_pass) state.book.second_pass = view.second_pass;
  const again = state.book.second_pass?.length;
  const label = $("done").querySelector("span");
  label.dataset.t = again ? "reviewedAgain" : "done";
  label.textContent = t(label.dataset.t);
  $("done").disabled = !view.text || (again ? !state.book.second_pass.includes(state.page) : view.page.state === "done");
  $("page-print").value = view.page.print ?? state.book.print;
  $("page-print").disabled = view.page.state === "done";
  const twoPages = mayBeTwoPages(view.page);
  const splitLabel = $("split").querySelector("span");
  splitLabel.dataset.t = twoPages ? "splitTwoPages" : "splitScan";
  splitLabel.textContent = t(splitLabel.dataset.t);
  $("split").classList.toggle("suggested", twoPages);
  const asked = twoPages ? onePageAnswers(state.book.pages, view.page) : 0;
  $("two-pages").hidden = !twoPages || asked >= ONE_PAGE_ANSWERS;
  $("two-pages-last").hidden = asked !== ONE_PAGE_ANSWERS - 1;
  drawReviewStatus();
  const index = state.book.pages.findIndex(page => page.id === state.page);
  if (index >= 0) state.book.pages[index] = {...view.page, strong, soft, compared: view.compared, reader_family_count: families};
  drawSavedPage();
  $("comparison-lost").hidden = !view.comparison_lost;
  if (Boolean(previous?.comparison_lost) !== Boolean(view.comparison_lost)) drawReviewBanner();
  drawOtherText(view);
  drawLateText();
  state.dirtyCards.delete(state.page);
  drawStrip();

  for (const place of view.review?.places ?? []) state.track.set(place.token, place.kind);
}

function signHint(text) {
  const names = {"־": "maqaf", "–": "enDash", "—": "emDash", "-": "hyphen"};
  return [...new Set(text.match(/[־–—-]/gu) ?? [])].map(sign =>
    `⁦${sign} U+${sign.codePointAt(0).toString(16).toUpperCase().padStart(4, "0")}⁩ ${t(names[sign])}`
  ).join(" · ");
}

function paintSup(node, token) {
  // The letters the proofreader marked as superscript are shown raised, so that the mark can be seen and checked.
  if (!token.text || !token.sup?.length) return;
  node.textContent = "";
  let end = 0;
  const add = (from, to, raised) => {
    if (to <= from) return;
    const part = document.createElement(raised ? "sup" : "span");
    part.textContent = token.text.slice(from, to);
    node.append(part);
  };
  for (const [start, stop] of token.sup) {
    add(end, start, false);
    add(start, stop, true);
    end = stop;
  }
  add(end, token.text.length, false);
}

function paintMarks(node, token) {
  // Typed marks are shown as they will print: **bold** (inside one word; stars across words stay visible), ^{12} raised,
  // [^1] a raised footnote marker. Digits stay inside the word's own isolate, so they stay attached in right-to-left text.
  if (!token.text || token.sup?.length || !/\*\*.+\*\*|\^\{[^{}\s]+\}|\[\^[^\[\]\s]+\]/u.test(token.text)) return;
  node.textContent = "";
  const pattern = /\*\*(.+?)\*\*|\^\{([^{}\s]+)\}|\[\^([^\[\]\s]+)\]/gu;
  let end = 0;
  const add = (text, tag) => {
    if (!text) return;
    const part = document.createElement(tag);
    part.textContent = text;
    node.append(part);
  };
  for (const match of token.text.matchAll(pattern)) {
    add(token.text.slice(end, match.index), "span");
    if (match[1] !== undefined) add(match[1], "strong");
    else if (match[2] !== undefined) add(match[2], "sup");
    else add(match[3], "sup");
    end = match.index + match[0].length;
  }
  add(token.text.slice(end), "span");
}

function paintWord(word, token, noted) {
  const unread = isUnread(token);
  const label = token.text || t(unread ? "unread_line" : "missingWord");
  word.classList.toggle("soft", token.mark === "soft");
  word.classList.toggle("strong", token.mark === "strong");
  word.classList.toggle("unread", unread);
  word.classList.toggle("chosen", token.settled_by === "word" && token.choices?.[0]?.text !== token.text);
  word.classList.toggle("has-note", noted);
  bidiText(word.querySelector("bdi"), unread ? label : token.text || "□");
  paintSup(word.querySelector("bdi"), token);
  paintMarks(word.querySelector("bdi"), token);
  word.setAttribute("aria-label", token.mark ? `${label} · ${t(token.mark)}` : label);
  const tip = [token.mark && token.why && t(token.why), signHint(token.text)].filter(Boolean).join(" · ");
  if (tip) word.title = tip;
  else word.removeAttribute("title");
}

function compareLabel() {
  const button = $("compare-reference");
  button.hidden = false;
  button.querySelector("span").textContent = t(state.book?.reference ? "compareReference" : "compareLoad");
}

// The first body line of a page has the page before to go on from, whatever stands over it here.
function opensParagraph(view, list, index) {
  const line = list[index];
  if (view.continuation?.line === line.id) return !view.continuation.joins;
  return index ? line.paragraph !== list[index - 1].paragraph : ["text", "verse"].includes(line.kind);
}

// Each word is a separate button. Isolating the letters within a button
// doesn't put the buttons of an English line in reading order.
function wordDirection(words, line) {
  const latin = line.tokens.every(token => settledEmpty(token) || /^[A-Za-z][A-Za-z.,'’-]*$/.test(token.text));
  words.dir = latin ? "ltr" : "rtl";
}

function drawPage(view) {
  compareLabel();
  const active = document.activeElement;
  const focusedWord = active.dataset.token;
  const focusedLine = active.dataset.line;
  const focusedContinuation = active.dataset.continuation;
  updatePageStatus(view);
  const list = lines().filter(line => !line.tokens.length || !line.tokens.every(settledEmpty));
  $("lines").classList.toggle("pointed", (view.page.print ?? state.book.print) === "pointed" ||
    list.some(line => line.kind === "verse" && line.tokens.some(token => /[ְ-ּׁׂ]/.test(token.text))));
  const columns = columnStarts(list);
  $("first-line").hidden = !view.line_edits || list.length > 0;
  wordNodes.clear();
  lineNodes.clear();
  renderRows(list.map((line, index) => {
    const row = el("div", "", `line line-${line.kind}`);
    row.dataset.row = line.id;
    if (line.frame) {
      row.classList.add("framed");
      row.classList.toggle("frame-centred", line.frame_align === "center");
      row.classList.toggle("frame-end", line.frame_align === "end");
      row.classList.toggle("frame-first", list[index - 1]?.frame !== line.frame);
      row.classList.toggle("frame-last", list[index + 1]?.frame !== line.frame);
    }
    if (columns.has(line.id)) row.append(el("p", t(columns.get(line.id)), "column-label"));
    if (line.by === "user" && line.tokens.every(token => token.by === "user")) row.classList.add("added-line");
    row.classList.toggle("paragraph", opensParagraph(view, list, index));
    const inPicture = view.in_picture?.includes(line.id);
    if (inPicture) {
      row.classList.add("in-picture");
      row.title = t("inPictureHelp");
    }
    const number = button(String(index + 1), event => {
      if (state.selectingLines) toggleKindLine(line.id);
      else act(() => openLine(line.id, event.detail === 0));
    }, "line-number");
    number.dataset.line = line.id;
    lineNodes.set(line.id, number);
    if (inPicture || !["text", "verse"].includes(line.kind)) {
      number.dataset.kindLabel = t(inPicture ? "inPicture" : line.kind);
    }
    number.title = t("line", {number: index + 1});
    number.setAttribute("aria-label", t("lineWithKind", {number: index + 1, kind: t(line.kind)}));
    const words = el("div", "", "words");
    wordDirection(words, line);
    for (const token of line.tokens) {
      if (settledEmpty(token)) continue;
      const word = button("", null, "word");
      word.dataset.token = token.id;
      word.tabIndex = -1;
      wordNodes.set(token.id, word);
      word.append(el("bdi"));
      paintWord(word, token, view.text?.notes.some(note => note.token === token.id) ?? false);
      if (words.childNodes.length) words.append(" ");
      words.append(word);
    }
    if (view.line_edits && view.continuation?.line === line.id) {
      const label = el("label", "", "page-continuation");
      const control = el("input");
      control.type = "checkbox";
      control.dataset.continuation = line.id;
      control.checked = view.continuation.joins;
      control.disabled = !view.continuation.enabled;
      control.onchange = () => act(() => changeText({do: "paragraph", line: line.id, start: !control.checked}));
      label.append(control, el("span", t("continuesPreviousPage")));
      row.append(label);
    }
    row.append(number, words);
    return row;
  }));
  if (state.selected && !currentToken()) state.selected = null;
  drawDifferences();
  drawKindSelection();
  paintSelection();
  if (focusedContinuation) {
    ($("lines").querySelector(".page-continuation input") ?? $("text")).focus({preventScroll: true});
  } else if (focusedWord || focusedLine) {
    (wordNode(focusedWord) ?? lineNode(focusedLine) ?? $("text")).focus({preventScroll: true});
  }
  if (state.editor?.mode === "line") paintParagraph();
  if (state.editor?.mode === "word") updateEditorInput();
  positionEditor();
  drawReaderStatus();
  drawReaderButton();
  drawPictures();
  scheduleFit(true);
  if ($("readers-dialog").open) drawReaders();
}

function drawReviewStatus() {
  const view = state.view;
  const unread = new Set((view.review?.places ?? []).filter(place => place.kind === "unread_line").map(place => place.line)).size;
  const unseen = view.review?.unseen ?? 0;
  const reviewStatus = $("page-review-status");
  reviewStatus.hidden = !unread && !unseen;
  reviewStatus.textContent = unread ? t("unreadLinesLeft", {count: unread}) : unseen ? t("unseenWords", {count: unseen}) : "";
}

function paintSelection() {
  const chosen = wordNode(state.selected);
  const first = chosen ?? wordNodes.values().next().value;
  selectedNode?.classList.remove("selected");
  if (focusableWord !== first && focusableWord) focusableWord.tabIndex = -1;
  chosen?.classList.add("selected");
  if (first) first.tabIndex = 0;
  selectedNode = chosen;
  focusableWord = first;
  const token = currentToken();
  const repeated = new Set(sameWords(state.selected).map(word => word.id));
  for (const [id, node] of wordNodes) node.classList.toggle("same-word", repeated.has(id));
  const hint = $("reading-hint");
  hint.hidden = !state.view?.text;
  hint.textContent = hint.hidden ? "" : t(isUnread(token) ? "unreadLineHint" : token?.mark ? "markedWordHint"
    : state.view.review.places.length ? "startCheckingHint" : "editWordHint");
  wordBadge?.remove();
  if (chosen && state.editor) {
    wordBadge = el("span", "", "word-box box");
    wordBadge.setAttribute("aria-hidden", "true");
    paintBox(wordBadge, reviewTag());
    chosen.append(wordBadge);
  }
  drawPrimary();
  markScan();
}

function columnStarts(rows) {
  const columns = new Map();
  const boxed = rows.filter(row => row.box && ["text", "verse"].includes(row.kind));
  const side = row => row.box[0] >= .5 ? "rightColumn" : row.box[2] <= .5 ? "leftColumn" : "";
  const right = boxed.filter(row => side(row) === "rightColumn");
  const left = boxed.filter(row => side(row) === "leftColumn");
  if (right.length >= 2 && left.length >= 2 && boxed.indexOf(right.at(-1)) < boxed.indexOf(left[0])
      && left[0].box[1] < right.at(-1).box[1]) {
    columns.set(right[0].id, "rightColumn");
    columns.set(left[0].id, "leftColumn");
  }
  return columns;
}

// The words of each run after its first: a run is counted once, where it starts.
function runFollowers() {
  return new Map((state.view?.runs ?? []).flatMap(ids => ids.slice(1).map(id => [id, ids[0]])));
}

function trackedPlaces() {
  const follow = runFollowers();
  const pending = new Map((state.view?.review?.places ?? []).map(place => [place.token, place.kind]));
  return tokens().filter(token => state.track.has(token.id) && !follow.has(token.id)).map(token => ({
    token: token.id, kind: pending.get(token.id) ?? state.track.get(token.id), done: !pending.has(token.id),
  }));
}

function reviewTag() {
  if (differencesShown()) {
    const found = differences(), at = found.findIndex(({token}) => token.id === state.selected);
    return at >= 0 ? `${at + 1}/${found.length}` : "";
  }
  const places = trackedPlaces(), chosen = runFollowers().get(state.selected) ?? state.selected;
  const index = places.findIndex(place => place.token === chosen);
  if (state.editor?.mode === "addLine") return "+";
  const line = editorLine();
  if (state.editor?.mode === "line" && line) return t("line", {number: lines().indexOf(line) + 1});
  return index >= 0 ? `${index + 1}/${places.length}` : "";
}

function drawPrimary() {
  if (differencesShown()) {
    drawDifferencePrimary();
    return;
  }
  const view = state.view;
  const again = state.book?.second_pass;
  const finished = view?.page.state === "done" && !again?.includes(state.page);
  const waiting = !view?.text && !view?.blank;
  const follow = runFollowers();
  const pending = (view?.review?.places ?? []).filter(place => !follow.has(place.token));
  const places = trackedPlaces();
  const index = places.findIndex(place => place.token === (follow.get(state.selected) ?? state.selected));
  const band = Boolean(state.editor);
  const starting = !waiting && !finished && !band && (pending.length > 0 || state.reviewAll);
  const marks = $("marks");
  const name = view?.blank ? "blankCandidateShort" : waiting ? "readingTitle" : finished ? "pageIsDone" :
    band && index >= 0 ? "placeOf" : pending.length === 1 ? "placeLeft1" :
      pending.length ? "placesLeft" : places.length ? "allChecked" :
        view?.reader_family_count === 1 ? "compareWholePage" : "noPlaces";
  marks.textContent = t(name, {count: pending.length || places.length, number: index + 1, total: places.length});
  if (state.savedMoment || finished || name === "allChecked") {
    marks.prepend(icon("check"));
    if (state.savedMoment) marks.lastChild.textContent = t("savedMoment", state.savedMoment);
  }
  if (again?.length && !band && !pending.length) {
    marks.textContent = t("secondProgress", {count: state.book.pages.length - again.length, total: state.book.pages.length});
  }
  marks.classList.toggle("review-complete", Boolean(state.savedMoment || finished || !waiting && !pending.length && places.length));
  const track = $("place-track");
  track.hidden = finished || waiting || !places.length;
  track.classList.toggle("many", places.length > 30);
  const shape = places.map(place => (place.kind === "soft" ? 0 : 1) + (place.done ? 2 : 0)).join("");
  if (shape !== trackShape) {
    trackShape = shape;
    track.replaceChildren(...places.map(place => el("i", "", [
      place.kind === "soft" ? "" : "strong", place.done ? "checked" : "",
    ].join(" "))));
  }
  trackActive?.classList.remove("current");
  trackActive = band ? track.children[index] : null;
  trackActive?.classList.add("current");
  $("next").hidden = !starting;
  $("next-label").textContent = t(state.reviewAll ? "nextWord" : "firstShort");
  $("next").classList.toggle("primary", starting);
  const finishPrimary = !waiting && !finished && !band && !starting;
  $("done").classList.toggle("primary", finishPrimary);
  $("done").querySelector("kbd").hidden = !finishPrimary;
}

function paintWordsOnScan() {
  const image = $("image");
  const frame = $("image-frame");
  if (!image.naturalWidth) return;
  const rows = lines().filter(line => line.box && ["text", "verse"].includes(line.kind));
  const box = rows.length ? [
    Math.min(...rows.map(line => line.box[0])), Math.max(...rows.map(line => line.box[2])),
  ] : [0, 1];
  const printedShare = Math.max(.55, box[1] - box[0]);
  const width = Math.min($("scan").clientWidth / printedShare, image.naturalWidth * .6);
  frame.style.width = `${width * state.zoom}px`;
  $("image-tail").src = image.src;
  drawScanBand();
  paintWordPictures();
  const fitted = `${state.page} ${Math.round(width)}`;
  if (fitted !== paintWordsOnScan.fitted || state.zoom === 1) showLineStarts(box[1]);
  paintWordsOnScan.fitted = fitted;
  if (bandOffset === null) markScan(true);
}

// An image wider than its pane keeps the place of the page before. The lines begin at the right: that side has to show.
function showLineStarts(right) {
  const scan = $("scan"), frame = $("image-frame").getBoundingClientRect(), pane = scan.getBoundingClientRect();
  if (frame.width <= scan.clientWidth) return;
  const edge = Math.min(frame.right, frame.left + right * frame.width + 8);
  scan.scrollLeft += edge - (pane.left + scan.clientLeft + scan.clientWidth);
}

// A run is framed as far as its first line goes.
function onScan(token) {
  const run = token && differencesShown() && differenceOf(token.id)?.run;
  if (!run) return token;
  const boxes = run.filter(word => word.line === run[0].line).map(word => word.token.box);
  if (boxes.some(box => !box)) return token;
  const edge = (side, pick) => pick(...boxes.map(box => box[side]));
  return {...token, box: [edge(0, Math.min), edge(1, Math.min), edge(2, Math.max), edge(3, Math.max)]};
}

function markScan(scroll = false) {
  const token = onScan(currentToken());
  const box = state.editor ? bandBox() ?? token?.box
    : (differencesShown() && token && moveBox(token.id)) || token?.box || (differencesShown() ? tokenLines.get(token?.id)?.box : null);
  const mark = $("scan-mark");
  const row = $("scan-row");
  const image = $("image");
  const lineBox = state.editor && !$("editor").classList.contains("page-note") ? editorLine()?.box : null;
  row.hidden = !lineBox || image.naturalWidth === 0;
  if (!row.hidden) {
    const height = image.getBoundingClientRect().height;
    row.style.top = `${lineBox[1] * height}px`;
    row.style.height = `${(lineBox[3] - lineBox[1]) * height}px`;
  }
  mark.hidden = !box || image.naturalWidth === 0;
  if (mark.hidden) return;
  const [x0, y0, x1, y1] = box;
  const height = image.getBoundingClientRect().height;
  const cut = $("scan-top").offsetHeight;
  const gap = $("scan-band").hidden ? 0 : $("scan-band").offsetHeight;
  mark.style.left = `calc(${x0 * 100}% - 3px)`;
  mark.style.top = `${y0 * height - 3 + (y0 * height >= cut ? gap : 0)}px`;
  mark.style.width = `calc(${(x1 - x0) * 100}% + 6px)`;
  mark.style.height = `${(y1 - y0) * height + 6}px`;
  const tag = reviewTag();
  if (mark.dataset.tag !== tag) {
    paintBox(mark, tag);
    mark.dataset.tag = tag;
  }
  if (scroll && bandOffset === null) mark.scrollIntoView({block: "nearest", inline: "nearest"});
}

let positionSave = Promise.resolve();

function rememberPosition() {
  const {book, page, selected, copyExplained} = state;
  positionSave = positionSave.then(() => request("remember", book.id, page, selected, Boolean(copyExplained)))
    .catch(error => status(error.message));
  return positionSave;
}

let preparedPage = null;

async function prepareNextPage(page, book) {
  const index = book.pages.findIndex(item => item.id === page);
  const next = book.pages[index + 1];
  if (state.book !== book || state.page !== page || !next || !["ready", "open", "done"].includes(next.state)) return;
  try {
    const result = await call("peek", next.id);
    if (!result || state.book !== book || state.page !== page) return;
    const {scan, ...view} = result;
    const image = new Image();
    image.src = scan;
    await image.decode();
    if (state.book === book && state.page === page) preparedPage = {book, view, image};
  } catch {
    // Opening the page can still prepare the scan if this read was interrupted.
  }
}

function presentScan(prepared) {
  if (prepared) {
    const previous = $("image");
    for (const name of previous.getAttributeNames()) {
      if (name !== "src") prepared.setAttribute(name, previous.getAttribute(name));
    }
    previous.replaceWith(prepared);
  }
  $("image-frame").hidden = false;
  $("scan-status").hidden = true;
  paintWordsOnScan();
  if (!state.editor && !currentToken()) $("scan").scrollTop = imageRestingScroll();
}

function scanProblem(key) {
  $("image-frame").hidden = true;
  $("scan-status").hidden = false;
  $("scan-status").textContent = t(key);
}

function loadScan(source) {
  const image = $("image");
  const {book, page} = state;
  const finished = loaded => {
    image.onload = image.onerror = null;
    if (state.book !== book || state.page !== page) return;
    if (loaded) presentScan();
    else scanProblem("unreadable");
  };
  // WebView2 can defer decode even when the image has already loaded.
  image.onload = () => finished(true);
  image.onerror = () => finished(false);
  image.src = source;
  if (image.complete) finished(image.naturalWidth > 0);
}

async function showPage(page, selected = null, showChoices = true) {
  $("copy-hint").hidden = true;
  const visits = takeVisits();
  const warm = preparedPage?.book === state.book && preparedPage?.view.page.id === page ? preparedPage : null;
  preparedPage = null;
  const previous = {page: state.page, view: state.view, selected: state.selected,
    image: $("image"), textScroll: $("text").scrollTop, scanScroll: $("scan").scrollTop};
  previous.image.onload = previous.image.onerror = null;
  closeEditor(false);
  state.page = page;
  state.track.clear();
  state.selected = selected;
  $("reader-status").hidden = $("reading-left-out").hidden = true;
  state.reviewAll = false;
  state.selectingLines = false;
  state.kindLines.clear();
  $("text").scrollTop = 0;
  $("image-frame").hidden = true;
  $("scan-status").hidden = false;
  $("scan-status").textContent = t("pendingScan");
  const opened = call("show", page, true, true, Boolean(warm));
  if (warm) {
    drawPage(warm.view);
    presentScan(warm.image);
  }
  try {
    const result = await opened;
    if (!result.unchanged) {
      const {scan: prepared, ...view} = result;
      const scan = prepared ? Promise.resolve(prepared) : request("scan", page);
      drawPage(view);
      await scan.then(loadScan, error => scanProblem(error.message));
    }
  } catch (error) {
    if (warm && previous.view) {
      state.page = previous.page;
      state.selected = previous.selected;
      state.track.clear();
      drawPage(previous.view);
      presentScan(previous.image);
      $("text").scrollTop = previous.textScroll;
      $("scan").scrollTop = previous.scanScroll;
    }
    throw error;
  }
  revealPage(state.book.pages.findIndex(item => item.id === page));
  if (differencesShown()) startDifferences(selected);
  else if (currentToken()) selectWord(selected, showChoices);
  else rememberPosition();
  saveVisits(visits);
  const book = state.book;
  setTimeout(() => prepareNextPage(page, book), 0);
}

function showBookTitle(title) {
  const heading = $("title");
  heading.textContent = title;
  heading.title = title;
  document.title = `⁨${title}⁩ · ${t("app")}`;
}

async function openBook(book, fresh = false) {
  rememberMatch(null);
  state.copyExplained = Boolean(book.copy_explained);
  libraryRequest++; // A late list must never replace this view or steal focus.
  preparedPage = null;
  state.book = book;
  state.savedPage = state.savedMoment = null;
  state.laying = null;
  state.typedLoading = book.review?.state === "reading" ? {step: 0, done: 0, total: book.review.pages} : null;
  $("typed-again-report").hidden = true;
  state.fullText = Boolean(book.second_pass?.length);
  state.otherWord = null;
  state.overCap.clear();
  state.dirtyCards = new Set(book.pages.filter(page => page.counted === false).map(page => page.id));  // poll() asks for the ones in view
  state.stripIndex = 0;
  state.refresh = state.bookRefresh = false;
  showBookTitle(book.title);
  drawReviewBanner();
  $("welcome").hidden = true;
  $("book").hidden = false;
  $("book-start").hidden = $("book-places").hidden = $("book-actions").hidden = false;
  $("book-actions").append($("book-menu"));
  $("welcome-actions").hidden = true;
  document.body.classList.add("book-open");
  const position = book.position ?? {page: book.pages[0].id, token: null};
  await showPage(position.page, position.token, false);
  $("autosave").textContent = "";
  if (book.resumed) status("resumedAt", {number: book.pages.findIndex(page => page.id === position.page) + 1});
  if (!state.selected) focusText();
  // Only a new comparison starts at the first difference. Reopened books keep their saved place.
  state.startReview = fresh && book.review?.state === "reading";
  if (fresh && book.review?.state === "laid") await startReview();
}

async function startReview() {
  state.startReview = false;
  if (state.page !== state.book.pages[0].id || state.selected || state.editor || state.fullText ||
      document.querySelector("dialog[open]") || state.book.typed_match?.look) return;
  const compared = state.book.pages.filter(page => page.compared);  // a cover or a blank page before the text has nothing to compare
  const first = compared.find(page => page.strong + page.soft) ?? compared[0];
  if (first && first.id !== state.page) await showPage(first.id);
  else if (differencesShown()) startDifferences();
}

// Until the typed file lies over the pages, the text side says what is happening and how far it is. What was read from the scan so
// far is not shown there: it is easily taken for the typed text. The steps only go forward.
const TYPED_STEPS = ["typedStepRead", "typedStepMatch", "typedStepMark"];

function typedStep(before, review, laying) {
  const reading = !laying && review.read < review.pages;
  const found = reading ? {step: 0, done: review.read, total: review.pages}
    : laying?.pages ? {step: 2, done: laying.read, total: laying.pages} : {step: 1, done: 0, total: 0};
  if (found.step < before.step) return before;
  return found.step === before.step && found.total === before.total && found.done < before.done ? before : found;
}

function drawTypedLoading() {
  const review = state.book?.review;
  if (state.typedLoading && review?.state === "reading") state.typedLoading = typedStep(state.typedLoading, review, state.laying);
  if (!review || review.state === "failed") state.typedLoading = null;
  const now = state.typedLoading;
  document.body.classList.toggle("typed-loading", Boolean(now));
  $("typed-loading").hidden = !now;
  if (!now) return;
  $("typed-loading-steps").replaceChildren(...TYPED_STEPS.map((name, step) => {
    const row = el("li", "", step === now.step ? "now" : "");
    row.append(icon(step < now.step ? "check" : step === now.step ? "spinner" : "info"), el("span", t(name)));
    if (step !== now.step) return row;
    const counted = now.done > 0;
    if (now.total) row.append(el("span", t("typedStepPages", now), "quiet"));
    const bar = el("div", "", "reader-progress");
    bar.classList.toggle("uncounted", !counted);
    bar.setAttribute("role", "progressbar");
    bar.setAttribute("aria-label", t(name));
    if (counted) {
      bar.setAttribute("aria-valuemin", "0");
      bar.setAttribute("aria-valuemax", now.total);
      bar.setAttribute("aria-valuenow", now.done);
    }
    const full = el("i");
    if (counted) full.style.inlineSize = `${100 * now.done / now.total}%`;
    bar.append(full);
    row.append(bar);
    return row;
  }));
  const said = t(TYPED_STEPS[now.step]);  // a screen reader hears of each step once, not of every page
  if ($("typed-loading-now").textContent !== said) $("typed-loading-now").textContent = said;
}

// The comparison is on the page: the text side can show it.
function endTypedLoading() {
  if (!state.typedLoading || state.book?.review?.state !== "laid") return;
  state.typedLoading = null;
  drawReviewBanner();
  if (differencesShown() && !state.selected) startDifferences();
  else focusText();
}

// A book opened for review says what the typed file is doing: waiting for the pages to be read, laid over, or not laid.
function drawReviewBanner() {
  drawTypedLoading();
  const review = state.book?.review;
  const banner = $("review-banner");
  $("transcription-file").disabled = Boolean(state.laying);
  const match = state.book?.typed_match;
  $("menu-typed-pages").hidden = !match || Boolean(match.waits);
  const waits = match?.waits;
  banner.hidden = Boolean(state.typedLoading) || !review && !state.laying && !match?.look && !waits;
  if (state.laying) {
    for (const place of [banner, $("transcription-progress")])
      showMessage(place, state.laying.pages ? "typedLaying" : "typedMatching", state.laying);
    return;
  }
  if (waits && (!review || review.state === "laid")) {
    const asks = !state.book.reading_all && waits.read < waits.pages;
    showMessage(banner, waits.read >= waits.pages ? "typedMatching" : asks ? "typedWaitsForYou" : "typedWaits", waits);
    if (asks) {
      const read = el("button", t("readAll"), "quiet-button");
      read.type = "button";
      read.onclick = () => act(async () => {
        await call("read_all", true);
        state.book = await call("book_view");
        drawReviewBanner();
      });
      banner.append(read);
    }
    return;
  }
  if (match?.look && (!review || review.state === "laid")) {
    showMessage(banner, null, {}, "warning");
    banner.append(el("span", typedMatchText(match)));
    const look = el("button", t("typedPagesLook"), "quiet-button");
    look.type = "button";
    look.onclick = () => act(showTypedPages);
    banner.append(look);
    return;
  }
  if (!review) return;
  if (differencesShown() || (review.state === "laid" && state.view?.comparison_lost)) {
    banner.hidden = true;  // the list or the page warning says what to do
    return;
  }
  const key = {reading: "reviewReading", laid: "reviewLaid", failed: "reviewFailed"}[review.state] ?? "reviewLaid";
  showMessage(banner, key, {read: review.read, pages: review.pages, error: review.error ? t(review.error) : ""},
              review.state === "failed" ? "warning" : "info");
  if (match && review.state === "laid") banner.append(el("span", t(TYPED_HOW[match.how])));
}

const TYPED_HOW = {breaks: "typedHowBreaks", marks: "typedHowMarks", text: "typedHowText"};

// How the typed file was cut to the images, in a sentence or two: what was used, and what does not fit.
function typedMatchText(match) {
  const say = [];
  if (match.how === "text") {
    if (match.few) say.push(t("typedFewParts", {parts: match.few, images: match.images}));
    say.push(t("typedHowText"));
    const unsure = match.unsure ?? [];
    if (unsure.length === 1) say.push(t("typedUnsureOne", {image: unsure[0]}));
    else if (unsure.length) say.push(t(unsure.length > 8 ? "typedUnsureMany" : "typedUnsure",
                                       {images: unsure.slice(0, 8).join(", "), more: unsure.length - 8}));
  } else if (match.parts !== match.images) {
    say.push(t(match.how === "marks" ? "typedMarksDiffer" : "typedBreaksDiffer", {parts: match.parts, images: match.images}));
  } else {
    say.push(t(TYPED_HOW[match.how]));
    if (match.look) say.push(t("typedDoubt"));
  }
  if (match.empty) say.push(t("typedEmptyImages", {count: match.empty}));
  if (match.left) say.push(t("typedLeftParts", {count: match.left}));
  return say.join(" ");
}

function pairFile(slot, name) {
  $(slot + "-name").textContent = name;
  const picker = $("pair-" + slot);
  picker.dataset.t = name ? "replaceFile" : slot === "scan" ? "pickPdf" : "pickWord";
  picker.textContent = t(picker.dataset.t);
}

// Not in act(): a long PDF takes a while, and the library and its books work meanwhile. Whoever opened another book by then
// stays in it, and is told that the new one is in the library.
async function chooseFile(source = "files", fresh = true) {
  if (state.busy || state.importing) return;
  libraryOpening++;
  state.importing = true;
  status();
  $("import-problem").hidden = true;
  const progress = $("opening-book"), adding = ["welcome-open", "open-folder", "open-review", "open-review-folder"];
  adding.push("pair-scan", "pair-typed", "pair-compare");
  const slot = {"pick-scan": "scan", "pick-typed": "typed"}[source];
  $("library-opening").hidden = Boolean(slot);
  for (const id of adding) $(id).disabled = true;
  const review = slot || source === "pair" ? source : {review: "files", "review-folder": "folder"}[source];
  progress.textContent = t(review && source !== "pair" ? "reviewChooseBoth" : "openingBook");
  try {
    const book = review ? await request("new_review", review) : await request("new_book", source);
    while (state.busy) await new Promise(resolve => setTimeout(resolve, 50));
    if (slot) {
      if (book) pairFile(slot, book.name);
      return;
    }
    if (source === "pair" && book) {
      pairFile("scan", "");
      pairFile("typed", "");
    }
    if (book?.added) {
      status("bookAdded", {title: book.added});
      if (!state.book) loadLibrary();
    } else if (book && !state.book) await act(() => openBook(book, fresh));
  } catch (error) {
    showMessage($("import-problem"), error.message, {}, "warning");
    $("import-problem").hidden = false;
    if (state.book) status(error.message);
  } finally {
    state.importing = false;
    $("library-opening").hidden = true;
    for (const id of adding) $(id).disabled = false;
    $("pair-compare").disabled = !$("scan-name").textContent || !$("typed-name").textContent;
    progress.textContent = "";
  }
}

// The book the library was opened from, so that the person can go back to it.
function paintLibraryBack() {
  const back = state.cameFrom && state.libraryBooks.find(book => book.id === state.cameFrom.id);
  $("library-back").hidden = !back;
  if (back) $("library-back-label").textContent = t("backToBook", {title: `\u2068${back.title}\u2069`});
}

function askRemove(books) {
  $("remove-text").textContent = books.length === 1
    ? t("removeOneText", {title: `\u2068${books[0].title}\u2069`}) : t("removeAllText", {count: books.length});
  $("remove-dialog").querySelector(".dialog-status").textContent = "";
  $("remove-confirm").onclick = () => act(async () => {
    try {
      await request("delete_books", books.map(book => book.id));
      $("remove-dialog").close();
      if (books.some(book => book.id === state.cameFrom?.id)) state.cameFrom = null;
    } finally {
      loadLibrary();  // also after a failure: some of the books may be gone. Not awaited: a library still coming from iCloud must not hold the actions
    }
  });
  $("remove-dialog").showModal();
}
$("remove-cancel").onclick = () => $("remove-dialog").close();
$("remove-all-books").onclick = () => askRemove(state.libraryBooks);
$("library-back").onclick = () => openFromLibrary(state.cameFrom.id);

async function showLibrary() {
  if (state.book?.folder) state.cameFrom = {id: state.book.folder};
  preparedPage = null;
  await saveVisits(takeVisits());
  closeEditor(false);
  $("book").hidden = true;
  $("book-start").hidden = $("book-places").hidden = $("book-actions").hidden = true;
  $("welcome-actions").hidden = false;
  $("welcome-actions").append($("book-menu"));
  document.body.classList.remove("book-open");
  $("welcome").hidden = false;
  rememberMatch(null);
  state.book = state.view = state.page = null;
  document.title = t("app");
  state.refresh = state.bookRefresh = false;
  loadLibrary();
}

// Open a book from the library. While iCloud brings its files back the window only asks how far it got, outside the
// action guard, so every other button keeps working; another open, or opening a file, ends the wait. Only the open itself,
// with every file here, is an action.
let libraryOpening = 0;
let downloadingBook = null;  // {id, ticket, done, total}: the book whose files are coming from iCloud, shown on its row
const libraryRows = new Map();

// The row of the book being downloaded says so, and why it does not open yet; the rest of the screen works as always.
function markDownloading() {
  for (const [id, {row, action, label}] of libraryRows) {
    const waiting = downloadingBook?.id === id;
    row.classList.toggle("downloading", waiting);
    action.setAttribute("aria-busy", String(waiting));
    action.textContent = waiting ? t("bookDownloading") : label;
    action.title = waiting ? t(downloadingBook.total ? "bookCloudFiles" : "bookCloud", downloadingBook) : "";
  }
}

async function openFromLibrary(id) {
  const ticket = ++libraryOpening;
  try {
    return await downloadThenOpen(id, ticket);
  } finally {
    if (downloadingBook?.ticket === ticket) {  // only the request that marked the row clears it
      downloadingBook = null;
      markDownloading();
    }
  }
}

async function downloadThenOpen(id, ticket) {
  try {
    for (let download = await request("book_download", id); download.loading; download = await request("book_download", id)) {
      if (ticket !== libraryOpening || state.book) return;
      downloadingBook = {id, ticket, done: download.total - download.left, total: download.total};
      markDownloading();
      status(download.total ? "bookCloudFiles" : "bookCloud", downloadingBook);
      await new Promise(resolve => setTimeout(resolve, 500));
    }
  } catch (error) {
    if (ticket === libraryOpening && !state.book)
      status(error.file ? "cloudFileFailed" : error.message, {file: `\u2068${error.file}\u2069`});
    return;
  }
  while (state.busy) await new Promise(resolve => setTimeout(resolve, 50));  // act() would drop the open without a word
  if (ticket !== libraryOpening || state.book) return;
  await act(async () => {
    const book = await request("open_book", id);
    if (book.loading) status("bookCloud");  // evicted again in the meantime: the next click picks it up
    else await openBook(book);
  });
}

let libraryRequest = 0;
let libraryMessage = "";
let libraryMissing = "";  // the folder the person chose for the books, when it is not there

function libraryStatus(key, retry = false) {
  libraryMessage = key;
  const note = $("library-status");
  note.hidden = !key;
  note.textContent = key ? t(key, {folder: `\u2068${libraryMissing}\u2069`}) : "";
  $("library-retry").hidden = !retry;
  $("no-books").hidden = !!key || !!state.libraryBooks.length;
  $("no-books-folder").hidden = $("no-books").hidden;
}

async function loadLibrary(preview = false) {
  const id = ++libraryRequest;
  const start = Date.now();
  libraryStatus("libraryLoading");
  let refresh = true;
  let shown = -1;
  try {
    while (id === libraryRequest) {
      const result = await request("library", refresh);
      refresh = false;
      if (id !== libraryRequest || state.book) return;
      if (result.missing) {
        libraryMissing = result.missing;
        libraryStatus("libraryMissing", true);
        drawLibrary([], false);
        return;
      }
      if (!result.loading) {
        libraryStatus("");
        drawLibrary(result, document.activeElement === document.body);
        if (preview && result.length && !state.importing) {
          await openFromLibrary(result[0].id);
        }
        return;
      }
      const slow = Date.now() - start >= 20000;
      const message = slow ? "librarySlow" : result.cloud ? "libraryCloud" : "libraryLoading";
      if (message !== libraryMessage) libraryStatus(message, slow);
      if (result.books.length !== shown) {
        shown = result.books.length;
        drawLibrary(result.books, false);
      }
      // Keep checking the same worker after a timeout so a late download
      // appears on its own. Retry never creates a second blocked reader.
      await new Promise(resolve => setTimeout(resolve, slow ? 2000 : 300));
    }
  } catch (error) {
    if (id === libraryRequest) libraryStatus("unreadable", true);
  }
}

// An empty library says which folder it looked in: books kept in another one are not lost.
async function paintBooksFolder() {
  try {
    const folder = await request("library_folder", "show");
    $("no-books-folder").textContent = t("noBooksFolder", {folder: `\u2068${folder.path}\u2069`});
  } catch (error) {
    $("no-books-folder").textContent = "";
  }
}

function drawLibrary(books, focus = true) {
  state.libraryBooks = books;
  libraryRows.clear();
  const empty = !libraryMessage && !books.length;
  $("welcome").classList.toggle("empty-library", empty);
  $("no-books").hidden = $("no-books-folder").hidden = !empty;
  if (empty) paintBooksFolder();
  $("remove-all-books").hidden = books.length < 2;
  paintLibraryBack();
  const continueBook = books.find(book => book.started && book.done !== null && book.done < book.total);
  const date = new Intl.DateTimeFormat(state.language === "he" ? "he-IL" : "en", {dateStyle: "medium"});
  const rows = books.map(book => {
    const row = el("li", "", "library-book");
    const group = el("div");
    const completed = book.total > 0 && book.done === book.total;
    const open = () => openFromLibrary(book.id);
    const title = button("", open, "library-title quiet-button");
    title.append(bidiText(el("bdi"), book.title));
    const meta = el("div", "", "book-meta");
    const key = book.done === null ? "bookCount" : completed ? "bookComplete" : book.started ? "bookProgress" : "bookNew";
    const summary = el("span", t(key, {n: book.page, t: book.total, d: book.done}));
    if (completed) {
      summary.prepend(icon("check"));
      summary.classList.add("book-complete");
    }
    meta.append(summary);
    const opened = Date.parse(book.opened);
    if (Number.isFinite(opened)) meta.append(el("span", t("lastOpened", {when: date.format(opened)})));
    group.append(title, meta);
    const action = button(t(completed || book.done === null ? "openBook" : book.started ? "continueBook" : "startBook",
      {n: book.page}), open, book === continueBook ? "primary" : "");
    const progress = el("div", "", "library-progress");
    const bar = el("i");
    bar.style.width = `${book.total ? book.done / book.total * 100 : 0}%`;
    progress.hidden = book.done === null;
    progress.setAttribute("aria-hidden", "true");
    progress.append(bar);
    const remove = button(t("removeBook"), () => askRemove([book]), "quiet-button remove-book");
    row.dataset.book = book.id;
    row.append(group, action, remove, progress);
    libraryRows.set(book.id, {row, action, label: action.textContent});
    return row;
  });
  $("books").replaceChildren(...rows);
  markDownloading();
  if (focus) ($("books").querySelector(".primary") ?? $("books").querySelector(".library-title") ?? $("pair-scan")).focus();
}

function showBookDetails() {
  closeEditor(false);
  const book = state.book;
  const form = $("book-form");
  const title = $("book-title-input");
  title.value = book.donation_title;
  title.placeholder = book.donation_title ? "" : book.title;
  title.required = Boolean(book.donation_title);
  $("book-title-label").textContent = t(title.required ? "bookTitle" : "bookTitleOptional");
  form.elements.public_domain.value = book.public_domain;
  $("scan-from").value = book.scan_from;
  form.elements.print.value = book.print;
  $("instructions").value = book.instructions;
  $("instructions-field").hidden = !book.instructions && !book.families.some(family => family !== "heocr");  // only the services read them
  $("book-dialog").showModal();
}

function pageStatus(page) {
  if (comparedOnly(page)) return t("comparedOnly");
  return t(({open: "inReview", done: "pageFinished"})[page.state] ?? page.state);
}

function drawStrip() {
  if (!state.book) return;
  drawRights();
  const pages = state.book.pages;
  const active = pages.findIndex(page => page.id === state.page);
  if (active >= 0) $("image").alt = t("scanOfPage", {number: active + 1});
  const completed = pages.filter(page => page.state === "done").length;
  $("menu-second-pass").hidden = Boolean(state.book.second_pass?.length) || completed !== pages.length;
  const position = t("position", {number: active + 1, total: pages.length});
  $("position").textContent = position;
  $("find-book").setAttribute("aria-label", `${position} · ${t("findBook")}`);
  $("done-count").textContent = t("completedPages", {count: completed});
  const progress = $("book-progress");
  progress.style.setProperty("--complete", `${completed / pages.length * 100}%`);
  progress.style.setProperty("--current", `${Math.max(0, active) / pages.length * 100}%`);
  $("previous-page").disabled = active <= 0;
  $("next-page").disabled = active >= pages.length - 1;
  if (!$("find-dialog").open) {
    state.stripPages = [];
    return;
  }
  const first = Math.max(0, Math.min(state.stripIndex - 5, pages.length - 11));
  const visible = pages.slice(first, first + 11);
  const focused = document.activeElement.dataset.pageIndex;
  state.stripPages = visible.map(page => page.id);
  $("page-summary").textContent = t("nearbySummary", {count: completed, total: pages.length});
  $("page-strip").replaceChildren(...visible.map((page, offset) => {
    const index = first + offset;
    const label = t("pageShort", {number: index + 1});
    const marks = page.strong + page.soft;
    const finished = page.state === "done" && !state.book.second_pass?.includes(page.id);
    const count = page.counted === false || comparedOnly(page) || (finished && !marks) ? ""
      : t(page.reader_family_count === 1 && !marks ? "compareWholePage" : "pageMarks", {count: marks});
    const summary = pageStatus(page);
    const item = button("", () => {
      $("find-dialog").close();
      gotoPage(index);
    }, "page-item");
    const row = el("li");
    const mark = el("span", pageStateMark[page.state] ?? "○", "page-icon");
    mark.setAttribute("aria-hidden", "true");
    item.append(el("span", label, "page-number"), mark, el("span", summary), el("span", count, "quiet"));
    item.dataset.pageIndex = index;
    item.tabIndex = index === state.stripIndex ? 0 : -1;
    if (index === active) item.setAttribute("aria-current", "page");
    row.append(item);
    return row;
  }));
  if (focused !== undefined) {
    ($("page-strip").querySelector(`[data-page-index="${focused}"]`) ?? $("jump-number")).focus({preventScroll: true});
  }
}

function revealPage(index, focus = false) {
  if (index < 0 || index >= state.book.pages.length) return;
  state.stripIndex = index;
  drawStrip();
  if (focus) $("page-strip").querySelector(`[data-page-index="${index}"]`)?.focus({preventScroll: true});
}

function gotoPage(index, token = null) {
  const page = state.book?.pages[index];
  if (page) return act(async () => {
    if (token) state.fullText = true;  // a word that was looked for may stand anywhere on the page
    await showPage(page.id, token, false);
    if (!state.selected) focusText();
  });
}

function nearbyPage(offset) {
  gotoPage(state.book.pages.findIndex(page => page.id === state.page) + offset);
}

function sourcePages() {
  return state.book.pages.filter(page => page.source_index === state.view.page.source_index);
}

function updateCut() {
  $("cut-line").style.left = `${$("cut-slider").value}%`;
}

async function drawSpread() {
  const source = $("source-scan");
  source.querySelectorAll("img").forEach(image => image.remove());
  const pages = sourcePages();
  const cut = pages.find(page => page.side === "left")?.crop[2] ?? .5;
  $("cut-slider").value = Math.round(cut * 100);
  updateCut();
  const tiles = await Promise.all(pages.map(async page => {
    const image = new Image();
    image.alt = "";
    image.src = await request("scan", page.id);
    await image.decode();
    const [x0, y0, x1, y1] = page.crop;
    image.style.left = `${x0 * 100}%`;
    image.style.top = `${y0 * 100}%`;
    image.style.width = `${(x1 - x0) * 100}%`;
    image.style.height = `${(y1 - y0) * 100}%`;
    return {image, aspect: image.naturalWidth / (x1 - x0) / (image.naturalHeight / (y1 - y0))};
  }));
  source.dataset.aspect = tiles[0].aspect;
  fitSpread();
  source.append(...tiles.map(tile => tile.image));
}

function fitSpread() {
  const source = $("source-scan");
  const preview = $("split-preview");
  const aspect = Number(source.dataset.aspect);
  if (!aspect || !preview.clientHeight) return;
  const width = Math.min(preview.clientWidth, preview.clientHeight * aspect);
  source.style.width = `${width}px`;
  source.style.height = `${width / aspect}px`;
}

async function showSplit() {
  closeEditor(false);
  $("split-status").textContent = "";
  $("split-book-name").textContent = state.book.title;
  $("split-dialog").showModal();
  await drawSpread();
  $("cut-slider").focus();
}

async function setCut(at, rotate = false) {
  await saveVisits(takeVisits());
  preparedPage = null;
  const page = state.view.page;
  const rotation = rotate ? (page.rotation + 90) % 360 : page.rotation;
  const ids = await call("set_split", page.source_index, at, rotation);
  state.book = await call("book_view");
  await showPage(ids[0]);
  if (rotate) await drawSpread();
  else $("split-dialog").close();
}

// "This is one page": a scan that is whole already keeps its reading and its draft, and is not asked about again.
async function keepWhole() {
  if (state.view.page.side !== "whole") await setCut(null);
  await call("keep_whole", state.page);
  state.view.page.one_page = true;
  updatePageStatus(state.view);
  $("split-dialog").close();
}

function costLabel(amount) {
  return new Intl.NumberFormat(state.language, {style: "currency", currency: "USD", maximumFractionDigits: 4}).format(amount);
}

function drawWaiting(view) {
  const box = $("reading-page");
  box.hidden = Boolean(view.text) && !view.blank;
  $("text").classList.toggle("waiting", !box.hidden);
  $("confirm-blank").hidden = !view.blank;
  if (box.hidden) return;
  const noDraft = !view.busy.length && (view.readings.length > 0 || view.page.state !== "reading");
  $("text-status").textContent = t(view.blank ? "blankCandidate" : noDraft ? "noDraft" : "readingTitle");
  $("reading-pending").hidden = noDraft;
  const rows = new Map(state.book.readers.map(reader => [reader.id, reader]));
  for (const service of services) {
    if (!rows.has(service)) rows.set(service, {id: service, family: service, paid: true, ready: "readerUnavailable"});
  }
  const results = new Map(view.readings.map(reading => [reading.reader, reading]));
  $("waiting-readers").replaceChildren(...[...rows.values()].map(reader => {
    const result = results.get(reader.id);
    const reading = view.busy.includes(reader.id);
    const mark = result?.status === "ok" ? "check" : reading ? "spinner" : "info";
    const row = el("li");
    row.append(icon(mark), bidiText(el("bdi"), t(reader.id)),
      ...(reading ? progressParts(reader.id) : [el("span", readerMessage(reader, result, reading), "quiet")]));
    return row;
  }));
}

// The words and the bar of a reader at work. New progress changes them in place: nothing is drawn again, and no screen
// reader hears of every line.
function progressParts(reader) {
  const words = el("span", "", "quiet reader-stage");
  const bar = el("div", "", "reader-progress");
  bar.append(el("i"));
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-label", t("readerProgress", {reader: t(reader)}));
  bar.setAttribute("aria-valuemin", "0");
  for (const part of [words, bar]) {
    part.dataset.progressOf = reader;
    showProgress(part, state.view.progress?.[reader]);
  }
  return [words, bar];
}

function showProgress(part, progress) {
  const {key, values, full} = readerStage(progress);
  const words = t(key, values);
  if (!part.classList.contains("reader-progress")) {
    part.textContent = words;
    return;
  }
  part.classList.toggle("uncounted", full === null);
  part.firstChild.style.inlineSize = full === null ? "" : `${100 * full}%`;
  part.setAttribute("aria-valuetext", words);
  if (full === null) {
    part.removeAttribute("aria-valuenow");
    part.removeAttribute("aria-valuemax");
  } else {
    part.setAttribute("aria-valuemax", progress.lines);
    part.setAttribute("aria-valuenow", progress.line);
  }
}

function takeProgress(event) {
  if (event.page !== state.view?.page.id || !state.view.busy.includes(event.reader)) return;
  (state.view.progress ??= {})[event.reader] = event;
  for (const part of document.querySelectorAll("[data-progress-of]")) {
    if (part.dataset.progressOf === event.reader) showProgress(part, event);
  }
}

function successfulReadings(view) {
  return view?.readings.filter(result => result.status === "ok").length ?? 0;
}

function drawReaderStatus() {
  const view = state.view;
  const result = readerNotice(state.book, view, state.overCap.get(state.page));
  const line = $("reader-status");
  const action = $("notice-action");
  const notice = $("notice-message");
  $("reading-left-out").hidden = !view?.reading_left_out;
  const count = tokens().filter(token => token.mark).length;
  const single = view?.text && view.reader_family_count === 1;
  const readings = successfulReadings(view);
  // Keep the reader action beside the page warning, without a second request to read the page.
  const lost = view?.comparison_lost;
  $("review-lost").hidden = !lost || !single || !!result || !tokens().length;
  const key = result?.key ?? (single && !lost ? readings > 1 ? "sameFamilyReview" :
    count ? "oneReaderMarks" : "oneReaderNoMarks" : null);
  const reader = result?.reader ? `\u2068${t(result.reader)}\u2069` : "";
  // Keep the source and the review button, without telling someone to read a finished page again.
  const finished = view?.page?.state === "done" && !state.book.second_pass?.includes(state.page);
  const label = key && !result && !count && finished ? (readings > 1 ? "sameFamilyShort" : "oneReaderShort") : key;
  const text = label ? t(label, {count, reader, readings}) : "";
  const busy = key === "noticeReading";
  const problem = result && !busy;
  if (notice.textContent !== text) notice.replaceChildren(icon(busy ? "spinner" : problem ? "warning" : "info"), el("span", text));
  notice.classList.toggle("warning", Boolean(problem));
  $("notice-progress").replaceChildren(...(busy ? [progressParts(result.reader)[1]] : []));
  line.title = text;
  line.hidden = !text || !view?.text;
  $("review-page").hidden = !single || !problem || !tokens().length;
  action.hidden = !problem && (!single || !tokens().length);
  action.textContent = t(problem ? "readers" : "reviewPage");
  action.onclick = problem ? () => act(showReaders) : reviewFromStart;
}

function readerMessage(reader, reading, busy) {
  if (busy) return t("readerBusy");
  if (state.overCap.get(state.page)?.has(reader.id)) return t("over_cap");
  if (reading?.status === "ok") return t(["model_fallback", "split_output_limit"].includes(reading.reason) ? reading.reason : "readerOk");
  if (reading?.status === "empty") return t("readerEmpty");
  if (reading) {
    const others = state.view.readings.some(item => item.reader !== reader.id && item.status === "ok")
      || state.view.busy.some(id => id !== reader.id);
    return `${t(reading.reason || reading.status)}${others ? " " + t("readerMore") : ""}`;
  }
  if (reader.paid && !state.book.families.includes(reader.family)) return t("readerOff");
  return t(reader.ready || "readerWaiting");
}

function drawReaderButton() {
  if (!state.book || !state.view) return;
  const active = state.book.readers.filter(reader => !reader.ready &&
    (!reader.paid || state.book.families.includes(reader.family)));
  const reading = state.view.busy.length > 0;
  const good = successfulReadings(state.view);
  const key = reading ? "readersSome" : good === 1 ? "oneReaderShort" : good ? "readersAll" : "readers";
  const label = t(key, {a: good, n: reading ? Math.max(good, active.length) : good});
  const button = $("readers");
  button.querySelector("use").setAttribute("href", reading ? "#icon-spinner" : "#icon-readers");
  button.classList.toggle("working-reader", reading);
  $("reader-button-label").textContent = label;
  button.title = t("readers") === label ? label : `${t("readers")} · ${label}`;
  button.setAttribute("aria-label", button.title);
}

function drawReaders() {
  const {view, book} = state;
  if (!view || !book) return;
  const current = document.activeElement.dataset.readerControl;
  const perReader = new Map(view.readings.map(reading => [reading.reader, reading]));
  const rows = new Map(book.readers.map(reader => [reader.id, reader]));
  for (const id of services) {
    if (!rows.has(id)) rows.set(id, {id, family: id, paid: true, ready: "readerUnavailable"});
  }
  for (const [id, reading] of perReader) {
    if (!rows.has(id)) rows.set(id, {id, family: reading.family, paid: false});
  }
  $("readers-page").textContent = `${t("onThisPage")} · ${t("pageShort", {
    number: book.pages.findIndex(page => page.id === state.page) + 1,
  })}`;
  $("reader-results").replaceChildren(...Array.from(rows.values(), reader => {
    const id = reader.id;
    const title = t(id);
    const reading = perReader.get(id);
    const busy = view.busy.includes(id);
    const enabled = !reader.paid || book.families.includes(reader.family);
    const row = el("div", "", "reader-row");
    const about = el("div", "", "reader-name");
    about.append(el("strong", title), el("span", t(reader.paid ? "cloud" : "local"), "quiet"));
    const success = reading?.status === "ok";
    const problem = !busy && (reading ? ["failed", "refused"].includes(reading.status) :
      enabled && Boolean(reader.ready || state.overCap.get(state.page)?.has(id)));
    const label = el("p", "", `reader-summary${success ? " success" : problem ? " problem-text" : ""}`);
    const [stage, bar] = busy ? progressParts(id) : [];
    label.append(icon(busy ? "spinner" : success ? "check" : problem ? "warning" : "info"),
      stage ?? el("span", readerMessage(reader, reading, busy)));
    const controls = el("div", "", "reader-buttons");
    if (id !== "gemini-pasted") {
      const toggle = el("label", "", "reader-toggle");
      const input = el("input");
      input.type = "checkbox";
      input.setAttribute("role", "switch");
      input.checked = enabled;
      input.dataset.readerControl = `enable-${id}`;
      input.disabled = !reader.paid || reader.ready === "readerUnavailable";
      input.setAttribute("aria-label", t("readerEnabled", {reader: title}));
      input.onchange = () => act(async () => {
        const families = new Set(state.book.families);
        const turnedOff = !input.checked && families.has(reader.family);
        if (input.checked) families.add(reader.family);
        else families.delete(reader.family);
        const changes = {families: Array.from(families)};
        if (input.checked && state.book.public_domain !== "yes") {
          if (!await askRights(state.book.public_domain, [reader.family])) return drawReaders();
          changes.rights_ok = true;
        }
        await setReaderBook(changes);
        if (turnedOff && $("readers-dialog").open) status("noticeOff", {reader: title});
      });
      const rail = el("span", "", "switch-rail");
      rail.setAttribute("aria-hidden", "true");
      toggle.append(input, rail);
      controls.append(toggle);
    }
    if (id !== "gemini-pasted" && enabled && !reader.ready && !busy && view.page.state !== "done") {
      const retry = button("", () => act(async () => {
        state.overCap.get(state.page)?.delete(id);
        await call("read_again", state.page, id);
        drawPage(await call("page_view", state.page));
        status("readerQueued");
      }), "icon-button");
      retry.append(icon("retry"));
      retry.title = t("readerRetryNamed", {reader: title});
      retry.setAttribute("aria-label", retry.title);
      retry.dataset.readerControl = `retry-${id}`;
      controls.append(retry);
    }
    row.append(about, label, controls, ...(bar ? [bar] : []));
    return row;
  }));
  $("spent").textContent = t("spent", {cost: costLabel(book.spent_usd)});
  $("cap-label").textContent = costLabel(book.cap_usd);
  const meter = $("spent-meter");
  meter.setAttribute("aria-valuemax", String(Math.max(book.cap_usd, .01)));
  meter.setAttribute("aria-valuenow", String(Math.min(book.spent_usd, book.cap_usd)));
  meter.setAttribute("aria-valuetext", $("spent").textContent);
  meter.firstElementChild.style.width = `${book.cap_usd ? Math.min(100, book.spent_usd / book.cap_usd * 100) : 0}%`;

  const whole = $("whole-book-progress");
  whole.hidden = !book.reading_all;
  if (!whole.hidden) {
    const read = book.pages.filter(page => ["ready", "open", "done"].includes(page.state)).length;
    $("whole-book-label").textContent = t("wholeBookRunning", {n: read, t: book.pages.length});
    whole.querySelector("i").style.width = `${read / book.pages.length * 100}%`;
  }
  $("read-all").replaceChildren(icon(book.reading_all ? "stop" : "play"),
    document.createTextNode(t(book.reading_all ? "stopAll" : "readAll")));
  drawReaderButton();
  if (current) {
    ($("reader-results").querySelector(`[data-reader-control="${current}"]:not(:disabled)`) ?? $("read-all")).focus({preventScroll: true});
  }
}

// Pages of a book not known to be in the public domain go to an outside service only after this question.
function askRights(domain, services) {
  const dialog = $("rights-dialog"), names = {services: services.map(id => t(id)).join(t("listAnd"))};
  $("rights-title").textContent = t("rightsTitle", names);
  $("rights-question").textContent = t(domain === "no" ? "rightsQuestionNo" : "rightsQuestionUnknown", names);
  dialog.returnValue = "cancel";
  return new Promise(resolve => {
    dialog.onclose = () => resolve(dialog.returnValue === "send");
    dialog.showModal();
  });
}

function drawRights() {
  const domain = state.book.public_domain;
  $("book-rights").replaceChildren(icon(domain === "yes" ? "check" : "info"),
    el("span", t({yes: "rightsYes", no: "rightsNo"}[domain] ?? "rightsUnknown")));
}

async function setReaderBook(changes) {
  state.book = await call("set_book", changes);
  state.overCap.clear();
  drawReaderStatus();
  drawReaders();
}

function keyForm(service) {
  const form = el("form", "", "key-form");
  const label = el("label", t("keyLabel", {reader: t(service)}));
  const input = el("input");
  input.id = `key-${service}`;
  input.type = "password";
  input.autocomplete = "off";
  input.spellcheck = false;
  input.dir = "ltr";
  label.htmlFor = input.id;
  const output = el("p", "", "quiet");
  output.setAttribute("role", "status");
  const check = button(t("key_check"), () => changeKey("check"));
  const forget = button(t("key_forget"), () => changeKey("forget"));
  const save = el("button", t("key_save"));
  save.type = "submit";
  const fields = el("div", "", "inline-form");
  fields.append(input, save, check, forget);
  form.append(label, fields, output);

  function display(result) {
    check.disabled = forget.disabled = !result.stored;
    check.hidden = forget.hidden = !result.stored;
    input.placeholder = result.stored ? "••••••••••••••••" : "";
    const code = result.result || (result.stored ? "keyStored" : "no_key");
    const safe = ["keyStored", "keyValid"].includes(code);
    output.replaceChildren(icon(safe ? "private" : "info"), document.createTextNode(t(code)));
    output.classList.toggle("success", safe);
  }
  function changeKey(action) {
    return act(async () => {
      // Read and clear the password field before calling the native bridge.
      const value = action === "save" ? input.value : null;
      input.value = "";
      const result = await request("key", service, action, value);
      display(result);
      await call("show", state.page); // wake the Session if a reader just became ready
      state.book = await call("book_view");
      drawReaders();
    });
  }
  form.onsubmit = event => {
    event.preventDefault();
    changeKey("save");
  };
  check.disabled = forget.disabled = true;
  request("key", service, "status").then(display).catch(error => { output.textContent = t(error.message); });
  return form;
}

async function showReaders() {
  closeEditor(false);
  state.book = await call("book_view");
  $("cap").value = Number(state.book.cap_usd).toFixed(2);
  $("gemini-with-paste").checked = state.book.api_despite_paste;
  $("readers-dialog").querySelector(".dialog-status").textContent = "";
  $("key-panel").open = false;
  $("key-forms").replaceChildren();
  drawReaders();
  $("readers-dialog").showModal();
}

function showPaste() {
  $("readers-dialog").close();
  $("paste-form").reset();
  $("paste-report").hidden = true;
  $("paste-dialog").querySelector(".dialog-status").textContent = "";
  $("paste-dialog").showModal();
}

function pasteReport(report, box = $("paste-report")) {
  const pageNames = ids => ids.map(id => state.book.pages.findIndex(page => page.id === id) + 1).filter(Boolean).join(", ");
  const matched = report.pages.length ? t("pasteMatched", {count: report.pages.length, pages: pageNames(report.pages)}) : t("pasteNoMatch");
  const result = el("p", "", report.pages.length ? "success" : "");
  result.append(icon(report.pages.length ? "check" : "info"), document.createTextNode(matched));
  box.replaceChildren(result);
  if (report.unsure.length) {
    const line = el("p");
    line.append(icon("info"), document.createTextNode(t("pasteUnsure", {pages: pageNames(report.unsure)})));
    box.append(line);
  }
  if (report.left.length) {
    const details = el("details");
    const list = el("ul");
    for (const part of report.left) {
      const item = el("li", part);
      item.dir = "auto";
      list.append(item);
    }
    const label = el("summary");
    label.append(icon("warning"), document.createTextNode(t("pasteLeft", {count: report.left.length})));
    details.append(label, list);
    box.append(details);
  }
  box.hidden = false;
}

function showReference() {
  $("book-menu").open = false;
  closeEditor(false);
  $("reference-report").hidden = true;
  $("reference-dialog").querySelector(".dialog-status").textContent = "";
  $("reference-dialog").showModal();
  return drawReferenceDiff();
}

function referenceWords(words) {
  const row = el("bdi", "", "ref-words");
  row.dir = "rtl";
  words.forEach(([word, flag], index) => {
    if (index) row.append(" ");
    row.append(flag ? el("span", word, "ref-" + flag) : word);
  });
  return row;
}

async function drawReferenceDiff() {
  const section = $("reference-page");
  section.hidden = !state.book?.reference || !state.page;
  if (section.hidden) return;
  const index = state.book.pages.findIndex(page => page.id === state.page);
  $("reference-page-title").textContent = t("referencePage", {page: index + 1});
  const result = await call("reference_diff", state.page);
  const lettersOnly = $("reference-letters").checked;
  const shown = result.lines.filter(line => !lettersOnly || line.major);
  $("reference-summary").textContent = !result.reference ? t("referenceNoPart")
    : shown.length ? t("referenceSummary", {count: shown.length, compared: result.compared}) : t("referenceSame");
  // Numbered as on the page: lines with only settled-empty words are not drawn there.
  const drawn = lines().filter(line => !line.tokens.length || !line.tokens.every(settledEmpty));
  const numbers = new Map(drawn.map((line, at) => [line.id, at + 1]));
  $("reference-lines").replaceChildren(...shown.map(line => {
    const item = el("li");
    const number = button(String(numbers.get(line.line) ?? "·"), () => {
      $("reference-dialog").close();
      act(() => openLine(line.line));
    }, "line-number");
    number.setAttribute("aria-label", t("line", {number: numbers.get(line.line) ?? ""}));
    const mine = el("div", "", "ref-row");
    mine.append(el("span", t("pageText"), "ref-label"), referenceWords(line.text));
    const theirs = el("div", "", "ref-row");
    theirs.append(el("span", t("referenceText"), "ref-label"), referenceWords(line.reference));
    item.append(number, mine, theirs);
    return item;
  }));
}

function pasteTarget() {
  return $("paste-form").elements.scope.value === "page" ? state.page : null;
}

// Ask only when requested. On reopening a book, zeros in the nearby strip may still mean "not counted".
function unfinishedPages(book) {
  const again = new Set(book.second_pass);
  const pending = book.pages.filter(page => again.size ? again.has(page.id) : page.state !== "done");
  const marks = page => page.strong + page.soft;
  const most = pending.filter(page => page.counted !== false && marks(page) > 0)
    .sort((a, b) => marks(b) - marks(a)).slice(0, 5);
  return {first: pending[0], most};
}

let pageListRequest = 0;
async function listNotes() {
  const requestId = ++pageListRequest;
  const list = $("page-list");
  const {id, pages} = state.book;
  const live = () => requestId === pageListRequest && $("find-dialog").open && id === state.book?.id;
  const links = [];
  list.replaceChildren(t("findingNotes"));
  try {
    for (let start = 0; start < pages.length; start += 20) {
      const batch = pages.slice(start, start + 20).map(page => page.id);
      const notes = await request("page_summaries", batch, id);
      if (!live()) return;
      for (const {page, token, preview} of notes) {
        const number = start + batch.indexOf(page) + 1;
        const link = button(t("pageShort", {number}), () => {
          if (!live() || state.busy) return;
          const index = state.book.pages.findIndex(item => item.id === page);
          if (index < 0) return;
          $("find-dialog").close();
          gotoPage(index, token);
        }, "note-link");
        link.append(" · ", bidiText(el("bdi"), preview));
        links.push(link);
      }
    }
    list.replaceChildren(...(links.length ? links : [t("noNotes")]));
    if (document.activeElement === $("with-notes")) links[0]?.focus();
  } catch (error) {
    if (live()) list.replaceChildren(t(error.message));
  }
}

async function listUnfinished() {
  const requestId = ++pageListRequest;
  const list = $("page-list");
  const live = () => requestId === pageListRequest && $("find-dialog").open;
  list.replaceChildren(t("countingPages"));
  try {
    const book = await call("book_view");
    if (!live() || book.id !== state.book?.id) return;
    const {first, most} = unfinishedPages(book);
    if (!first) {
      list.replaceChildren(t("noUnfinished"));
      return;
    }
    const jump = (page, key) => {
      const number = book.pages.indexOf(page) + 1;
      return button(t(key, {number, count: page.strong + page.soft}), () => {
        const index = state.book.pages.findIndex(item => item.id === page.id);
        if (index < 0 || state.busy) return;
        $("find-dialog").close();
        gotoPage(index);
      });
    };
    const earliest = jump(first, "firstUnfinished");
    list.replaceChildren(earliest);
    if (most.length) list.append(el("span", t("mostMarks")), ...most.map(page => jump(page, "markedPage")));
    if (document.activeElement === $("unfinished")) earliest.focus();
  } catch (error) {
    if (live()) list.replaceChildren(t(error.message));
  }
}

function showFind() {
  if (keepUnsavedEdit()) return;
  closeEditor(false);
  pageListRequest++;
  $("page-list").replaceChildren();
  $("unfinished").hidden = state.book.pages.length < 2;
  $("jump-number").max = state.book.pages.length;
  $("jump-number").value = state.book.pages.findIndex(page => page.id === state.page) + 1;
  const selected = currentToken()?.text ?? "";
  $("find-text").value = targetWord(selected) || selected;
  $("find-scope").value = "page";
  rememberMatch(null);
  $("find-replacement").value = "";
  currentFind = null;
  $("replace-all").disabled = true;
  $("find-report").textContent = "";
  $("find-coverage").textContent = "";
  $("more-results").hidden = true;
  $("find-results").replaceChildren();
  $("find-dialog").showModal();
  revealPage(state.book.pages.findIndex(page => page.id === state.page));
  $("find-text").focus();
  $("find-text").select();
  $("find-dialog").scrollTop = 0;
}

function findScope() {
  return $("find-scope").value === "page" ? state.page : null;
}

let lastMatch = null;
function rememberMatch(match) {
  lastMatch = match;
  $("menu-next-match").hidden = !match;
}

function nextMatch() {
  if (!lastMatch || keepUnsavedEdit()) return;
  return act(async () => {
    const {query, scope, page, token} = lastMatch;
    if (state.correction) await state.correction;
    const match = await request("search", query, scope, true, 0, [page, token]);
    if (keepUnsavedEdit()) return;
    if (!match.token) {
      rememberMatch(null);
      status("noMoreMatches");
      return;
    }
    state.fullText = true;
    await showPage(match.page, match.token, false);
    rememberMatch({query, scope, page: match.page, token: match.token});
  });
}

let currentFind = null;
function updateReplaceControls() {
  const enabled = !state.replacing && currentFind && currentFind.count > 0 && currentFind.query === $("find-text").value.trim()
    && currentFind.scope === findScope() && Boolean($("find-replacement").value.trim());
  $("replace-all").disabled = !enabled;
  for (const button of $("find-results").querySelectorAll(".replace-match")) button.disabled = !enabled;
}

async function runFind(append = false) {
  const offset = append ? $("find-results").childElementCount : 0;
  $("more-results").hidden = true;
  $("find-coverage").textContent = "";
  currentFind = null;
  updateReplaceControls();
  if (!append) $("find-results").replaceChildren();
  $("find-report").textContent = t("searching");
  try {
    const query = $("find-text").value.trim();
    if (!query) return;
    const scope = findScope();
    if (state.correction) await state.correction;
    const report = await request("search", query, scope, true, offset);
    if (query !== $("find-text").value.trim() || scope !== findScope()) return;
    currentFind = {query, scope, count: report.total};
    const shown = offset + report.matches.length;
    $("more-results").hidden = shown >= report.total;
    if (!scope) $("find-coverage").textContent = t("findCoverage", report);
    const key = !report.total ? "searchEmpty" : report.total > shown ? "wordSearchPartial" : "wordSearchFound";
    $("find-report").textContent = t(key, {count: report.total, shown});
    if (report.total > 1) $("find-report").append(" ", t("nextMatchHint"));
    const numbers = new Map(state.book.pages.map((page, index) => [page.id, index]));
    $("find-results").append(...report.matches.map(match => {
      const row = el("li");
      const index = numbers.get(match.page);
      const result = button(t("pageShort", {number: index + 1}), () => {
        $("find-dialog").close();
        rememberMatch({query, scope, page: match.page, token: match.token});
        gotoPage(index, match.token);
      });
      result.append(bidiText(el("bdi"), match.line));
      row.append(result);
      row.append(button(t("replaceWord"), () => act(async () => {
        const text = $("find-replacement").value.trim();
        if (!text || query !== $("find-text").value.trim() || scope !== findScope()) return;
        await call("edit", match.page, {do: "replace_word", token: match.token, occurrence: match.occurrence, query, text});
        if (match.page === state.page) drawPage(await call("page_view", state.page));
        await runFind();
      }), "replace-match"));
      return row;
    }));
    updateReplaceControls();
  } catch (error) {
    $("find-report").textContent = t(error.message);
  }
}

async function showPasteReport(report) {
  if (!report) return;
  drawPage(await call("page_view", state.page));
  state.bookRefresh = true;
  pasteReport(report);
}

function figure(count, label) {
  const item = el("li");
  item.append(el("strong", count), el("span", t(label)));
  return item;
}

function exportCounts(undone, strong) {
  $("export-counts").replaceChildren(figure(undone, "unfinishedFigure"), figure(strong, "strongFigure"));
}

async function startSecondPass() {
  if (keepUnsavedEdit()) return;
  state.book.second_pass = await call("start_second_pass");
  $("book-complete-dialog").close();
  state.fullText = true;
  state.savedPage = state.savedMoment = null;
  await showPage(state.book.pages[0].id);
  focusText();
}

async function showBookComplete(second = false) {
  $("start-second-pass").hidden = second;
  const title = $("book-complete-title").querySelector("span");
  title.dataset.t = second ? "secondDone" : "bookDoneTitle";
  title.textContent = t(title.dataset.t);
  const {pages, donated} = await call("completion");
  $("complete-counts").replaceChildren(figure(pages, "pages"), figure(donated, "donatedFigure"));
  $("book-complete-summary").textContent = t("bookDoneBody", {pages, title: `\u2068${state.book.title}\u2069`});
  $("book-complete-dialog").showModal();
  $("finished-word").focus();
}

function showKeyboardHelp() {
  const shortcuts = [
    ["Enter", "helpEnter"], ["Tab / Shift+Tab", "helpTab"], ["1–4", "helpChoice"],
    [t("helpTypeKey"), "helpType"], ["F2", "helpFocus"], ["← / →", "helpArrows"], ["↑ / ↓", "helpPages"], ["Esc", "helpEscape"],
    ["⌘/Ctrl+Z", "helpUndo"], ["⌘/Ctrl+Y, ⌘/Ctrl+Shift+Z", "helpRedo"], ["⌘/Ctrl+− / +", "helpSize"], ["⌘/Ctrl+F", "helpFind"],
    ["⌘/Ctrl+Enter", "helpFinish"], ["1–3, ↑ / ↓", "helpDifferences"], ["F4 / Alt+L", "helpLine"], ["Alt+1–7", "helpKind"], ["Alt+X", "helpUnread"],
    ["Alt+↑ / ↓", "helpInsert"], ["Alt+Enter", "helpSplit"], ["Alt+J", "helpJoin"],
    ["Shift+Enter", "helpNewline"], ["Home / End", "helpHome"],
  ];
  $("shortcuts").replaceChildren(...shortcuts.flatMap(([keys, label]) => {
    const term = el("dt");
    term.append(el("kbd", keys));
    return [term, el("dd", t(label))];
  }));
  $("kind-shortcuts").replaceChildren(...kinds.map((kind, index) => {
    const item = el("li");
    item.append(el("kbd", `Alt+${index + 1}`), el("span", t(kind)));
    return item;
  }));
  $("guide").hidden = state.language !== "he";  // the guide is in Hebrew only
  $("keyboard-dialog").showModal();
  $("close-key-help").focus();
}

function drawUnread() {
  const typed = $("export-kind").value === "typed";
  const unread = typed ? "" : unreadPages(state.book.pages, $("export-first").valueAsNumber || 1,
                                          $("export-last").valueAsNumber || state.book.pages.length);
  $("export-unread").hidden = !unread;
  $("export-unread-pages").textContent = t(state.book.reading_all ? "exportUnreadRunning" : "exportUnread", {pages: `\u2068${unread}\u2069`});
  $("export-read-all").hidden = state.book.reading_all;
}

// A page without a comparison contributes no differences, but must be reported separately.
function comparisonCounts(pages) {
  let left = 0, skipped = 0, done = 0, pending = false;
  for (const page of pages) {
    if (page.state === "done") done++;
    if (page.counted === false) pending = true;
    else if (!page.compared) skipped++;
    else left += page.strong + page.soft;
  }
  return {left, skipped, done, pending};
}

function showCopySummary(book) {
  const {left, skipped: unmatched, done, pending} = comparisonCounts(book.pages);
  const untyped = pageNumbers(book.pages, page => page.untyped);
  const skipped = unmatched - book.pages.filter(page => page.untyped && page.counted !== false && !page.compared).length;
  const match = book.typed_match;
  const summary = $("pair-summary");
  summary.replaceChildren();
  if (pending || match?.waits) summary.append(el("p", t("countPending"), "problem"));
  else {
    if (untyped) {
      summary.append(el("p", t("untypedPages", {pages: `\u2068${untyped}\u2069`}), "problem"));
      if (state.reviewFile !== "ben-yehuda") summary.append(el("p", t("untypedCopy")));
    }
    if (skipped) summary.append(el("p", t("notCompared", {n: skipped}), "problem"));
    if (match?.left) summary.append(el("p", t("unusedParts", {n: match.left}), "problem"));
    if (unmatched < book.pages.length) summary.append(el("strong", t(left ? "bookDiffLeft" : "noDiffLeft", {n: left})));
  }
  summary.append(el("p", t("wholePages", {n: done, total: book.pages.length}), "quiet"),
                 el("p", t(state.reviewFile === "ben-yehuda" ? "exportKindTypedRebuilt" : "copyNote")));
}

async function showExport() {
  closeEditor(false);
  state.book = await call("book_view");
  const pages = state.book.pages;
  exportCounts(pages.filter(page => page.state !== "done").length,
               pages.reduce((sum, page) => sum + page.strong, 0));
  showMessage($("export-result"), state.exporting ? "exportSaving" : null);
  showMessage($("export-ready"), "saveWordReady", {}, "check");
  $("close-export").classList.remove("primary");
  $("export-path").hidden = $("reveal-export").hidden = true;
  $("export-dialog").querySelector(".dialog-status").textContent = "";
  const typed = $("export-kind-typed");
  typed.hidden = typed.disabled = !state.book.typed_file;
  typed.textContent = t(state.reviewFile === "ben-yehuda" ? "exportKindTypedRebuilt" : "exportKindTyped");
  $("export-kind").value = state.book.typed_file ? "typed" : "ready";
  $("more-save").hidden = !state.book.typed_file;
  $("save-format").hidden = state.book.typed_file;
  $("export-first").max = $("export-last").max = pages.length;
  $("export-first").value = 1;
  $("export-last").value = pages.length;
  showExportKind();
  drawUnread();
  $("export-dialog").showModal();
}

function isUnread(token) {
  return token?.why === "unread_line" && !token.text && Boolean(token.mark);
}

function settledEmpty(token) {
  if (token.text || token.mark) return false;
  // Beside a typed file: what was read here is typed too, in the word before it or elsewhere on the page.
  if (token.by !== "user") return token.choices?.[0]?.text === "" && token.choices[0].readers?.[0] === "transcript";
  return token.why === "unread_line" || token.settled_by === "page" || token.settled_by === "deleted";
}

function selectWord(id, showEditor = true, remember = true) {
  if (state.typedLoading) return;  // the text it stands in is not shown
  if (differencesShown()) {
    selectDifference(id, remember);
    return;
  }
  const token = tokenById(id);
  if (!token) return;
  closeEditor(false);
  state.selected = id;
  paintSelection();
  const node = wordNode(id);
  node.focus({preventScroll: true});
  node.scrollIntoView({block: "nearest", inline: "nearest"});
  markScan(true);
  if (showEditor && isUnread(token)) {
    const line = lines().find(row => row.tokens.some(word => word.id === id));
    openEditor({mode: "unread_line", id: line.id, token: id, text: ""});
    $("editor-input").focus();
  } else if (showEditor) {
    openEditor({mode: "word", id, choices: token.choices, text: token.text, reason: token.mark && token.why});
  }
  if (remember) rememberPosition();
}

// A correction may still be waiting for lookedSave before it even reaches Python.
async function trackCorrection(saving) {
  state.correction = saving;
  try {
    return await saving;
  } finally {
    if (state.correction === saving) state.correction = null;
  }
}

function changeText(change) {
  if (state.editor?.mode === "word" && ["choose", "type"].includes(change.do)) {
    return changeWord(change);
  }
  return trackCorrection(saveChange(change));
}

async function saveChange(change) {
  await saveVisits(takeVisits());
  try {
    drawPage(await call("edit", state.page, change));
  } catch (error) {
    if (error.message === "undo_changed") drawPage(await call("page_view", state.page));
    throw error;
  }
}

// The steps on the page first, and then the cut that made it.
async function undo() {
  if (state.view.undo || !state.view.undo_cut) return changeText({do: "undo"});
  await saveVisits(takeVisits());
  preparedPage = null;
  const ids = await call("undo_split", state.page);
  state.book = await call("book_view");
  await showPage(ids[0]);
}

function takeVisits() {
  clearTimeout(visitTimer);
  const visits = queuedVisits;
  queuedVisits = null;
  return visits;
}

function saveVisits(batch) {
  if (!batch) return lookedSave;
  const {page, revision, tokens: ids} = batch;
  lookedSave = lookedSave.then(async () => {
    const view = state.view;
    const seen = await call("looked", page, [...ids], revision, true);
    if (page !== state.page || view !== state.view || view.text?.revision !== revision) return;
    if (seen.looked_revision === null) {
      drawPage(seen);
    } else {
      // This revision changes visit bookkeeping alone, so the pending confirmation still applies.
      if (state.finishRevision === revision) state.finishRevision = seen.looked_revision;
      state.view = {...view, text: {...view.text, revision: seen.looked_revision}, review: seen.review};
      if (queuedVisits?.page === page && queuedVisits.revision === revision) {
        queuedVisits.revision = seen.looked_revision;
      }
      drawReviewStatus();
    }
  }).catch(error => status(error.message));
  return lookedSave;
}

function reportLooked(token) {
  if (state.page !== state.view?.page.id || !state.view.review?.places.some(place => place.token === token && !place.looked)) return;
  const {page, view} = state;
  if (queuedVisits && (queuedVisits.page !== page || queuedVisits.revision !== view.text.revision)) {
    saveVisits(takeVisits());
  }
  queuedVisits ??= {page, revision: view.text.revision, tokens: new Set()};
  queuedVisits.tokens.add(token);
  scheduleVisits();
}

function scheduleVisits() {
  clearTimeout(visitTimer);
  if (!advancing && queuedVisits) visitTimer = setTimeout(() => saveVisits(takeVisits()), 650);
}

function drawConfirmation(result) {
  const {patch, ...view} = result;
  const text = {...state.view.text, revision: patch.revision};
  let changedText = false;
  for (const update of patch.words) {
    const token = tokenById(update.id);
    changedText ||= token.text !== update.text;
    Object.assign(token, update);
    const word = wordNode(update.id);
    if (word) paintWord(word, token, text.notes.some(note => note.token === token.id));
    const line = tokenLines.get(update.id);
    if (word && line && changedText) wordDirection(word.parentElement, line);
    if (line?.by === "user") {
      lineNode(line.id)?.closest(".line")?.classList.toggle("added-line", line.tokens.every(item => item.by === "user"));
    }
  }
  updatePageStatus({...view, text});
  const paragraph = $("lines").querySelector(".page-continuation input");
  if (paragraph && view.continuation) {
    paragraph.checked = view.continuation.joins;
    paragraph.disabled = !view.continuation.enabled;
    paragraph.closest(".line").classList.toggle("paragraph", !view.continuation.joins);
  }
  drawReaderStatus();
  drawReaderButton();
  if (changedText) scheduleFit(true);
  drawDifferences();
}

function changeWord(change) {
  return trackCorrection(saveWord(change));
}

async function saveWord(change) {
  const batch = takeVisits();
  const linesBefore = state.view.text.lines;
  await lookedSave;
  if (state.view.text.lines !== linesBefore) throw new Error("stale_choice");
  const revision = state.view.text.revision;
  try {
    const result = await call("edit", state.page, {...change, revision,
      visits: batch?.page === state.page ? [...batch.tokens] : []}, true);
    if (result.patch) drawConfirmation(result);
    else drawPage(result);  // a book filter can change which marks are shown beyond the word that changed
    if (queuedVisits?.page === state.page && queuedVisits.revision === revision) {
      queuedVisits.revision = state.view.text.revision;
    }
  } catch (error) {
    if (error.reason === "stale_page") throw new Error("stale_choice");
    if (error.message !== "stale_choice") saveVisits(batch);
    throw error;
  }
}

function nextWordAfter(token, skip = new Set()) {
  const order = tokens();
  const current = order.findIndex(word => word.id === token?.id);
  if (state.reviewAll) return order[current + 1];
  const pending = new Set(state.view.review.places.map(place => place.token));
  const remains = word => pending.has(word.id) && word.id !== token?.id && !skip.has(word.id);
  return order.slice(current + 1).find(remains) ?? order.find(remains);
}

function goToReviewWord(word, remember = true) {
  if (word) selectWord(word.id, !state.reviewAll || isUnread(word), remember);
  else if (state.reviewAll) status("reviewEnd");
  else {
    closeEditor(false);
    status("noMore");
    $("done").focus();
  }
}

async function advanceAfterWord(change) {
  const word = currentToken();
  const editor = state.editor;
  const field = $("editor-input");
  const input = field.value;
  const wasTyping = document.activeElement === field;
  const repeating = word.choices?.some(choice => choice.text === (change.choice_text ?? word.text));
  const peers = repeating && state.view.repeated_places?.find(group => group.includes(word.id));
  const preview = nextWordAfter(word, new Set(peers || []));
  advancing = true;
  field.readOnly = true;
  try {
    const saving = changeWord(change);
    if (preview) goToReviewWord(preview, false);
    await saving;
    const target = nextWordAfter(word);
    if (preview && target?.id === state.selected) rememberPosition();
    else goToReviewWord(target);
  } catch (error) {
    if (preview) {
      takeVisits();
      selectWord(word.id, false, false);
      openEditor(editor);
      field.value = input;
      updateEditorInput();
      if (wasTyping) field.focus({preventScroll: true});
    }
    throw error;
  } finally {
    field.readOnly = false;
    advancing = false;
    scheduleVisits();
  }
}

async function moveNext(confirm) {
  if (state.typedLoading) return;
  if (differencesShown()) {
    await nextDifference();
    return;
  }
  const token = currentToken();
  if (confirm && token?.mark && !isUnread(token)) {
    try {
      await advanceAfterWord({do: "confirm", token: token.id});
    } catch (error) {
      if (error.message !== "stale_choice") throw error;
      drawPage(await call("page_view", state.page, true));
      status("stale_choice");
    }
  } else {
    goToReviewWord(nextWordAfter(token));
  }
}

function splitPoints(line) {
  return line?.tokens.filter(word => word.text).slice(0, -1) ?? [];
}

function openLine(id, focusText = false) {
  const index = lines().findIndex(line => line.id === id);
  if (index < 0) return;
  const line = lines()[index];
  return call("line_choices", state.page, id).then(choices => {
    const firstBox = line.tokens.find(token => token.box);
    if (firstBox && !line.tokens.some(token => token.id === state.selected)) {
      state.selected = firstBox.id;
      paintSelection();
      markScan(true);
    }
    openEditor({mode: "line", id, number: index + 1, choices, text: line.tokens.map(word => word.text).filter(Boolean).join(" ")});
    drawCurrentKind(line.kind);
    paintParagraph();
    $("join-next").disabled = index === lines().length - 1;
    const points = splitPoints(line);
    $("split-after").replaceChildren(...points.map(word => new Option(word.text, word.id)));
    if (points.some(word => word.id === state.selected)) $("split-after").value = state.selected;
    $("split-line").disabled = $("split-after").options.length === 0;
    const focus = focusText ? $("editor-input") : lineNode(id);
    focus?.focus({preventScroll: true});
  });
}

function paintParagraph() {
  const list = lines();
  const index = list.findIndex(line => line.id === state.editor.id);
  if (index < 0) return;
  const line = list[index];
  const field = $("paragraph");
  field.closest("label").hidden = state.view.continuation?.line === line.id;
  field.checked = index > 0 && line.paragraph !== list[index - 1].paragraph;
}

function insertLine(line, where) {
  closeEditor(false);
  openEditor({mode: "addLine", id: line, where, text: ""});
  $("editor-input").focus();
}

async function reshapeLine(change) {
  await changeText(change);
  const current = lines().findIndex(line => line.id === change.line);
  const edited = change.do === "insert_line"
    ? change.line === null ? 0 : current + (change.where === "above" ? -1 : 1)
    : current;
  closeEditor(false);
  (lineNode(lines()[edited]?.id) ?? $("text")).focus();
}

function drawCurrentKind(kind) {
  for (const control of $("line-kind-buttons").children) {
    control.setAttribute("aria-pressed", String(control.dataset.kind === kind));
  }
  const topic = {verse: "verse", footnote: "footnotes", caption: "pictures"}[kind];
  $("kind-help").hidden = !topic;
  if (topic) $("kind-help").dataset.help = topic;
}

function drawKindSelection() {
  const list = lines();
  const ids = new Set(list.map(line => line.id));
  for (const id of state.kindLines) if (!ids.has(id)) state.kindLines.delete(id);
  $("select-lines").disabled = !list.length;
  $("select-lines").setAttribute("aria-pressed", String(state.selectingLines));
  $("bulk-kinds").hidden = !state.selectingLines;
  const count = state.kindLines.size;
  if (state.selectingLines) {
    $("selected-lines").textContent = t(count > 1 || count && !state.framing ? "linesSelected" : state.framing ? "framePick" : "selectLinesHint", {count});
    for (const button of $("bulk-kind-buttons").children) button.disabled = !count;
    const selected = list.filter(line => state.kindLines.has(line.id));
    const adjacent = count && list.indexOf(selected[count - 1]) - list.indexOf(selected[0]) + 1 === count;
    const allowed = adjacent && selected.every(line => ["text", "verse", "heading", "caption"].includes(line.kind)
      && !state.view.in_picture?.includes(line.id));
    $("frame-add").disabled = $("frame-align").disabled = !allowed;
    $("frame-clear").disabled = !adjacent || !selected.some(line => line.frame);
    if (count && !allowed) $("selected-lines").textContent = t("frameConsecutive");
    // A frame that is there shows its side. For a new one the app goes by the print.
    const sides = new Set(selected.map(line => line.frame ? line.frame_align || "start" : "print"));
    if (count) $("frame-align").value = sides.size === 1 ? [...sides][0] : "print";
  }
  for (const number of $("lines").querySelectorAll(".line-number")) {
    if (state.selectingLines) number.setAttribute("aria-pressed", String(state.kindLines.has(number.dataset.line)));
    else number.removeAttribute("aria-pressed");
  }
}

function toggleKindLine(id) {
  if (state.kindLines.has(id)) state.kindLines.delete(id);
  else state.kindLines.add(id);
  drawKindSelection();
}

async function setLineKinds(kind, ids) {
  await changeText({do: "kind", lines: Array.from(ids), kind});
  if (state.editor?.mode === "line") drawCurrentKind(lines().find(line => line.id === state.editor.id)?.kind);
}

function openNote(token = null, existing = null) {
  openEditor({mode: "note", id: token, text: existing?.text ?? "", noteId: existing?.id});
  $("editor-input").focus();
}

function differenceFlags(text, other) {
  // Compare grapheme clusters, keeping the consonant and its points together.
  const parts = word => Array.from(segments.segment(word.normalize("NFD")), item => item.segment);
  const a = parts(text), b = parts(other);
  let head = 0;
  let tail = 0;
  while (head < Math.min(a.length, b.length) && a[head] === b[head]) head += 1;
  while (tail < Math.min(a.length, b.length) - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail += 1;
  return a.map((part, index) => [part, index >= head && index < a.length - tail]);
}

const segments = new Intl.Segmenter("he", {granularity: "grapheme"});

// Beside a typed transcription the two sides are the typed text and the print (as HeOCR read it).
function readerLabel(id, choices) {
  if (!choices.some(choice => choice.readers.includes("transcript"))) return id;
  return id === "transcript" ? "typedChoice" : id === "settled" ? "settledChoice" : id.startsWith("heocr") ? "printChoice" : id;
}

function drawChoices(choices) {
  $("choices").replaceChildren(...choices.map((choice, index) => {
    const option = button("", () => act(() => chooseEditor(index)), "choice");
    option.setAttribute("aria-keyshortcuts", String(index + 1));
    const number = el("kbd", String(index + 1));
    const reading = el("bdi", "", "reading");
    reading.dir = textDir(choice.text);
    if (!choice.text) reading.textContent = t("missingWord");
    const hint = signHint(choice.text);
    if (hint) option.title = hint;
    const peers = choices.filter(peer => peer.text !== choice.text);
    const parts = Array.from(segments.segment(choice.text), item => item.segment);
    const flags = peers.map(peer => differenceFlags(choice.text, peer.text));
    parts.forEach((part, at) => {
      if (flags.some(row => row[at][1])) reading.append(el("span", part, "difference"));
      else reading.append(part);
    });
    const names = el("span", choice.readers.map(id => t(readerLabel(id, choices))).join(" · "), "reader-names");
    option.append(number, reading, names);
    if (state.editor.mode === "word" && choice.text === state.editor.text) {
      option.classList.add("current-reading");
      option.append(el("span", t("currentReading"), "current-label"));
    }
    return option;
  }));
}

async function showRelatedWord(editor) {
  const page = state.page;
  const revision = state.view.text.revision;
  const field = $("editor-input");
  const option = $("related-word");
  const isCurrent = () => state.editor === editor && state.page === page && state.view.text?.revision === revision;
  let suggestion;
  try {
    suggestion = await call("related_word", page, editor.id, revision);
  } catch {
    return; // The regular editor is still available if a suggestion cannot be loaded.
  }
  if (!suggestion || !isCurrent() || field.value !== editor.text) return;
  option.replaceChildren(t("relatedWord") + ": ", bidiText(el("bdi"), suggestion));
  option.hidden = false;
  option.onclick = () => {
    if (!isCurrent() || field.value !== editor.text) return;
    field.value = suggestion;
    field.dir = textDir(suggestion);
    option.hidden = true;
    field.focus();
    updateEditorInput();
  };
}

function openEditor(editor) {
  if (pictures.on) setPictureMode(false);  // the editor opens a gap in the scan
  state.editor = editor;
  $("related-word").hidden = true;
  const {mode, id, number, choices, text, reason} = editor;
  const marked = mode === "word" && Boolean(currentToken()?.mark);
  $("editor").dataset.mode = mode;
  $("editor-title").textContent = t(mode === "note" ? id ? "wordNote" : "pageNote" :
    mode === "addLine" ? "newLine" : mode, {number});
  $("editor").setAttribute("aria-label", t(["word", "note"].includes(mode) ? "wordBand" : "lineBand"));
  $("editor").removeAttribute("aria-labelledby");
  $("editor-label").textContent = t({word: "wordText", note: "noteText"}[mode] ?? "lineText");
  const index = lines().indexOf(editorLine());
  $("editor-title").classList.toggle("strong", marked && currentToken()?.mark === "strong" || mode === "unread_line");
  if (marked || mode === "unread_line") {
    $("editor-title").textContent = [reviewTag(), t(mode === "unread_line" ? "strong" : currentToken().mark)].filter(Boolean).join(" · ");
  }
  $("editor-reason").textContent = mode === "unread_line" ? t("unreadBand") :
    mode === "addLine" && index >= 0 ? t(editor.where === "above" ? "newAbove" : "newBelow", {number: index + 1}) :
      reason ? t(reason) : mode === "word" ? t("editWordHint") : mode === "line" ? t("lineHint") : "";
  const field = $("editor-input");
  field.rows = mode === "note" ? 3 : 1;
  field.value = text;
  field.dir = textDir(text);
  if (mode === "word" && currentToken()?.by !== "user" && text) showRelatedWord(editor);
  const lineReadings = $("line-readings");
  lineReadings.hidden = mode !== "line" || !choices?.length;
  lineReadings.open = false;
  if (mode === "line") lineReadings.append($("choices"));
  else $("editor-content").prepend($("choices"));
  drawChoices(mode === "word" && !marked ? [] : choices ?? []);
  $("line-options").hidden = mode !== "line";
  $("dismiss-unread").hidden = mode !== "unread_line" &&
    !state.view.review.places.some(place => place.token === id && place.kind === "empty_ink");
  $("line-structure").hidden = mode !== "line" || !state.view.line_edits;
  $("line-structure").open = false;
  $("word-note").hidden = $("remove-word").hidden = $("edit-line").hidden = $("word-sup").hidden = mode !== "word";
  $("delete-line").hidden = mode !== "line";
  $("editor-next").hidden = !marked && mode !== "unread_line";
  $("editor-shortcuts").hidden = !marked;
  const notes = (state.view.text?.notes ?? []).filter(note => note.token === (id ?? null));
  $("notes").replaceChildren(...notes.map(note => {
    const row = el("li");
    const text = bidiText(el("bdi"), note.text);
    row.append(text, button(t("editNote"), () => openNote(note.token, note)),
      button(t("deleteNote"), () => act(async () => {
        await changeText({do: "unnote", note: note.id});
        openNote(note.token);
      })));
    return row;
  }));
  $("editor").hidden = false;
  $("editor-content").scrollTop = 0;
  updateEditorInput();
  paintSelection();
  positionEditor(true);
  $("live").textContent = [marked ? $("marks").textContent : $("editor-title").textContent,
    marked ? t(currentToken().mark) : "", $("editor-reason").textContent].filter(Boolean).join(". ");
}

function closeEditor(focus = true) {
  if (!state.editor) return;
  const anchor = editorAnchor();
  if (state.editor.mode === "word") restoreWord(state.editor.id);
  state.editor = null;
  tellUnsaved();
  $("editor").hidden = true;
  drawScanBand();
  paintSelection();
  for (const line of $("lines").querySelectorAll(".working")) line.classList.remove("working");
  if (focus) (anchor ?? $("text")).focus({preventScroll: true});
}

// Text typed in the editor and not saved yet. It shows in the page as it is typed, so leaving it must never drop it in silence:
// the editor stays open until the person saves it (Enter) or cancels it (Escape, or the close button).
function unsavedEdit() {
  return otherWordUnsaved() || Boolean(state.editor) && $("editor-input").value !== state.editor.text;
}

// The app has to know before the window is closed: it can't ask the page then.
let unsavedTold = false;
let unsavedSent = Promise.resolve();
function tellUnsaved() {
  const now = unsavedEdit();
  if (now === unsavedTold) return;
  unsavedTold = now;
  unsavedSent = unsavedSent.then(() => request("unsaved", now)).catch(() => {});  // in order
}

function keepUnsavedEdit() {
  if (!unsavedEdit()) return false;
  status(state.otherWord?.gone ? "typedWordGone" : "unsavedEdit");
  (otherWordUnsaved() ? $("difference-input") : $("editor-input")).focus({preventScroll: true});
  return true;
}

// Buttons outside the editor lead away from it, except these: how the page looks, and the two that ask by themselves.
const staysBeside = "#zoom-out, #zoom-in, #zoom-fit, #text-smaller, #text-larger, #size-menu *, #book-menu > summary, #done, #find-book, dialog *, .difference-card.current button";
const leavesEditor = "#edit-line, #word-note, #insert-above, #insert-below, #join-next, #split-line, #editor-next, #notes button";

function guardUnsavedEdit(event) {
  const control = unsavedEdit() && event.target.closest?.("button, summary, a");
  if (!control || control.matches($("editor").contains(control) ? `:not(${leavesEditor})` : staysBeside)) return;
  event.preventDefault();
  event.stopPropagation();
  keepUnsavedEdit();
}
document.addEventListener("click", guardUnsavedEdit, true);  // before the button's own handler

function restoreWord(id) {
  const token = tokenById(id);
  const word = wordNode(id);
  if (!word || !token) return;
  bidiText(word.querySelector("bdi"), token.text || "□");
  paintSup(word.querySelector("bdi"), token);
  word.classList.remove("typing");
}

function updateEditorInput() {
  const editor = state.editor;
  $("editor-input").dir = textDir($("editor-input").value);
  if (!editor) return;
  tellUnsaved();
  const typed = $("editor-input").value;
  const hint = signHint(typed);
  $("sign-hint").textContent = hint;
  $("sign-hint").hidden = !hint;
  if (typed !== editor.text) $("related-word").hidden = true;
  const marked = editor.mode === "word" && Boolean(currentToken()?.mark);
  const known = editor.choices?.some(choice => choice.text === typed.trim());
  const finish = marked ? (known ? "confirmNext" : "saveNext") :
    editor.mode === "unread_line" ? "saveNext" : "save";
  $("editor-save-label").textContent = t(finish);
  const same = editor.mode === "word" ? sameWords(editor.id) : [];
  const fixAll = $("fix-all");
  fixAll.hidden = !same.length || !typed.trim() || (typed.trim() === editor.text && same.every(token => token.text === editor.text));
  if (!fixAll.hidden) fixAll.textContent = t("fixAll", {count: sameWordCount(editor.id)});
  if (editor.mode === "word") {
    const word = wordNode(editor.id);
    if (word) {
      bidiText(word.querySelector("bdi"), typed || "□");
      if (typed === editor.text) paintSup(word.querySelector("bdi"), tokenById(editor.id) ?? {});
      word.classList.toggle("typing", typed !== editor.text);
    }
  }
}

function wordParts(text, compounds = false) {
  const part = /[\p{L}\p{N}](?:[\p{L}\p{N}\p{M}_]|[׳״’'"](?=[\p{L}\p{N}]))*/gu;
  const pattern = compounds ? new RegExp(`${part.source}(?:[־-]${part.source})*`, "gu") : part;
  return text.match(pattern) ?? [];
}

function wordKey(text) {
  return text.normalize("NFKD").replace(/[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]/g, "").toLowerCase();
}

function targetWord(text) {
  if (/^[־–—-]$/u.test(text)) return text;
  const words = wordParts(text, true);
  return words.length === 1 ? words[0] : "";
}

function occurrences(text, target) {
  if (/^[־–—-]$/u.test(target)) return text.split(target).length - 1;
  const key = wordKey(target);
  return wordParts(text, /[־-]/u.test(target)).filter(word => wordKey(word) === key).length;
}

function sameWords(id) {
  const target = id && targetWord(tokenById(id)?.text ?? "");
  return target ? tokens().filter(token => token.id !== id && occurrences(token.text, target)) : [];
}

function sameWordCount(id) {
  const target = targetWord(tokenById(id)?.text ?? "");
  return 1 + sameWords(id).reduce((count, token) => count + occurrences(token.text, target), 0);
}

async function fixEverywhere() {
  const editor = state.editor;
  const typed = $("editor-input").value.trim();
  if (editor?.mode !== "word" || !typed || $("fix-all").hidden) return;
  const count = sameWordCount(editor.id);
  const marked = Boolean(currentToken()?.mark);
  await changeText({do: "type_all", token: editor.id, text: typed});
  closeEditor();
  if (marked) await moveNext(false);
  status("fixedAll", {count});
}

async function removeWord() {
  const editor = state.editor;
  if (editor?.mode !== "word") return;
  const marked = Boolean(currentToken()?.mark);
  await changeText({do: "delete", token: editor.id});
  closeEditor();
  if (marked) await moveNext(false);
}

async function deleteLine() {
  const editor = state.editor;
  if (editor?.mode !== "line") return;
  await changeText({do: "delete_line", line: editor.id});
  closeEditor();
  status("deletedLine");
}

async function chooseEditor(index) {
  const {mode, id, choices} = state.editor;
  const chosen = choices?.[index];
  if (!chosen) return;
  if (mode !== "word") {
    if (mode === "line") {
      await changeText({do: "line", line: id, text: chosen.text, use_reading: true});
      closeEditor();
      return;
    }
    await saveEditor(chosen.text);
    return;
  }
  try {
    await advanceAfterWord({do: "choose", token: id, choice_text: chosen.text});
  } catch (error) {
    if (error.message !== "stale_choice") throw error;
    drawPage(await call("page_view", state.page));
    if (state.editor?.id === id) {
      const word = currentToken();
      state.editor.choices = (word?.choices ?? []).slice(0, 4);
      drawChoices(state.editor.choices);
      $("editor-input").focus({preventScroll: true});
      updateEditorInput();
    }
    status("stale_choice");
    return;
  }
}

async function saveEditor(text) {
  const editor = state.editor;
  if (!editor) return;
  const {mode, id} = editor;
  if (mode === "addLine") {
    if (text.trim()) await reshapeLine({do: "insert_line", line: id, where: editor.where, text});
    return;
  }
  if (["note", "unread_line"].includes(mode) && !text.trim()) return;
  if (mode === "word" && !tokenById(id)) {
    status("word_gone");
    return;
  }
  const marked = mode === "word" && Boolean(currentToken()?.mark);
  if (marked && text.trim() === editor.text && currentToken()?.text === editor.text) {
    await moveNext(true);
    return;
  }
  const change = mode === "note" && editor.noteId ? {do: "edit_note", note: editor.noteId, text}
    : mode === "line" || mode === "unread_line" ? {do: "line", line: id, text, was: editor.text}
    : {do: mode === "note" ? "note" : "type", token: id, text};
  try {
    await changeText(change);
  } catch (error) {
    if (mode === "word" && error.message === "stale_choice") {
      // Reload the revision but never replay the edit over another window's correction.
      const view = await call("page_view", state.page);
      if (state.editor !== editor) return;
      drawPage(view);
      $("autosave").textContent = "";
      const word = tokenById(id);
      editor.choices = word?.choices?.slice(0, 4) ?? [];
      drawChoices(editor.choices);
      if (word) editor.text = word.text;
      updateEditorInput();
      $("editor-input").focus({preventScroll: true});
      if (word) status("word_changed", {word: `\u2068${word.text}\u2069`});
      else status("word_gone");
      return;
    }
    if (error.message !== "line_changed") throw error;
    drawPage(await call("page_view", state.page));  // the line as it is now, above what was typed
    const line = lines().find(line => line.id === id);
    if (state.editor === editor && line) editor.text = line.tokens.map(word => word.text).filter(Boolean).join(" ");
    status("line_changed");
    return;
  }
  closeEditor();
  if (mode === "unread_line") {
    const first = lines().find(line => line.id === id)?.tokens[0];
    if (first) selectWord(first.id, false);
  }
  if (marked || mode === "unread_line") await moveNext(false);
  if (mode === "note") {
    status("noteSaved");
    if (id) selectWord(id);
  }
}

async function dismissUnread() {
  const editor = state.editor;
  if (!editor || $("dismiss-unread").hidden) return;
  await changeText({do: "remove", token: editor.token ?? editor.id});
  closeEditor();
  await moveNext(false);
}

function drawSavedPage() {
  const pages = state.book.pages;
  const index = pages.findIndex(page => page.id === state.savedPage && page.state === "done");
  $("page-saved").hidden = index < 0;
  if (index < 0) return;
  const allRead = pages.every(page => page.state === "done");
  $("page-saved-text").textContent = t(allRead ? "allPagesRead" : "pageSaved", {number: index + 1});
  $("back-to-saved").hidden = state.page === state.savedPage;
  $("export-finished").hidden = !allRead;
}

async function finishPage(confirmed = false, blank = false) {
  if (state.typedLoading) return;
  if (state.book.second_pass?.length && differencesShown()) return;
  await saveVisits(takeVisits());
  const input = $(otherWordUnsaved() ? "difference-input" : "editor-input");
  if (unsavedEdit()) {
    status(state.otherWord?.gone ? "typedWordGone" : "saveCorrectionFirst");
    input.focus({preventScroll: true});
    return;
  }
  const view = state.view;
  const review = view.review.places;
  const first = review.find(place => place.kind === "unread_line") ?? review.find(place => place.required);
  if (first) {
    selectWord(first.token);
    return;
  }
  if (!confirmed && view.review_groups.strong.length) {
    closeEditor(false);
    state.finishRevision = view.text.revision;
    $("finish-question").textContent = t("finishQuestion", {count: view.review_groups.strong.length});
    $("finish-remaining").textContent = t("finishRemaining", {soft: view.review_groups.soft.length, unseen: view.review.unseen});
    $("finish-soft").hidden = !view.review_groups.soft.length;
    const dialog = $("finish-dialog");
    dialog.returnValue = "cancel";
    dialog.showModal();
    return;
  }
  try {
    if (state.book.second_pass?.length) {
      const pending = await call("review_again", state.page, confirmed ? state.finishRevision : view.text.revision);
      state.book.second_pass = pending;
      closeEditor(false);
      if (!pending.length) {
        drawPage(await call("page_view", state.page));
        await showBookComplete(true);
        return;
      }
      const left = new Set(pending);
      const pages = state.book.pages;
      const index = pages.findIndex(page => page.id === state.page);
      const next = pages.slice(index + 1).find(page => left.has(page.id)) ?? pages.find(page => left.has(page.id));
      await showPage(next.id);
      focusText();
      return;
    }
    const change = blank ? {do: "read_page", blank: true}
      : {do: "read_page", revision: confirmed ? state.finishRevision : view.text.revision};
    await changeText(change);
  } catch (error) {
    if (!["stale_page", "unread_places"].includes(error.reason)) throw error;
    drawPage(await call("page_view", state.page));
    status(error.reason);
    return;
  }
  closeEditor(false);
  state.savedPage = state.page;
  const pages = state.book.pages;
  const index = pages.findIndex(page => page.id === state.page);
  const next = pages.slice(index + 1).find(page => page.state !== "done") ?? pages.find(page => page.state !== "done");
  if (next) {
    const moment = {number: index + 1, done: pages.filter(page => page.state === "done").length, total: pages.length};
    state.savedMoment = moment;
    setTimeout(() => {
      if (state.savedMoment !== moment) return;
      state.savedMoment = null;
      if (state.view) drawPrimary();
    }, 2600);
    await showPage(next.id);
    focusText();
  } else {
    drawSavedPage();
    $("export-finished").focus();
    await showBookComplete();
  }
}

function setShare(value) {
  state.share = Math.round(Math.max(28, Math.min(72, Number.isFinite(value) ? value : 46)));
  $("divider").setAttribute("aria-valuenow", state.share);
  root.style.setProperty("--scan-share", `${state.share}%`);
  paintWordsOnScan();
  positionEditor();
}

const textSteps = [14, 16, 18, 20, 22, 24, 26, 28, 32, 36];
let fitFrame = 0;

function applyTextSize(size) {
  state.size = size;
  root.style.setProperty("--text-size", `${size}pt`);
  $("size-value").textContent = size;
  $("size-summary").setAttribute("aria-label", t("currentTextSize", {size, mode: t(state.textSize ? "fixedSize" : "fitShort")}));
  $("text-smaller").disabled = size <= 14;
  $("text-larger").disabled = size >= 36;
}

let fitPage = null;

function scheduleFit(keepSize = false) {
  if (state.textSize || fitFrame) return;
  fitFrame = requestAnimationFrame(() => {
    fitFrame = 0;
    if (state.textSize || !$("text").clientHeight) return;
    const rows = [...$("lines").querySelectorAll(".line")];
    if (!rows.length) return;
    const reuse = keepSize === true && fitPage?.page === state.page && fitPage.book === state.book;
    fitPage = {page: state.page, book: state.book};
    for (const row of rows) row.classList.remove("long");
    if (!reuse) applyTextSize(18);
    const fits = words => words.scrollWidth <= words.clientWidth;
    const words = rows.map(row => row.querySelector(".words"));
    const printed = words.filter(fits);
    const fitting = new Set(printed);
    rows.forEach((row, index) => row.classList.toggle("long", !fitting.has(words[index])));
    if (reuse) { positionEditor(true); return; }
    let size = 18;
    let upper = printed.length ? 24 : 18;
    while (size < upper) {
      const probe = Math.ceil((size + upper) / 2);
      applyTextSize(probe);
      if (printed.every(fits)) size = probe;
      else upper = probe - 1;
    }
    applyTextSize(size);
    positionEditor(true);
  });
}

function setSize(value) {
  state.textSize = value ? Math.max(14, Math.min(36, value)) : 0;
  $("lines").classList.toggle("text-fit", !state.textSize);
  $("text-fit").setAttribute("aria-pressed", String(!state.textSize));
  for (const step of $("text-steps").querySelectorAll("button")) {
    step.setAttribute("aria-pressed", String(Number(step.textContent) === state.textSize));
  }
  applyTextSize(state.textSize || 18);
  scheduleFit();
  positionEditor(true);
}

function setFace(face) {
  root.dataset.face = face === "noto" ? "noto" : "frank";
  for (const button of $("size-menu").querySelectorAll("[data-face]")) {
    button.setAttribute("aria-pressed", String(button.dataset.face === root.dataset.face));
  }
  scheduleFit();
  positionEditor(true);
}

function saveSize(size) {
  return act(async () => {
    setSize((await request("preference", "text_size", size)).text_size);
    drawSettings();
  });
}

function changeSize(amount) {
  const size = Math.max(14, Math.min(36, state.size + amount));
  if (size !== state.size) saveSize(size);
}

function consentSummary() {
  const current = $("consent-current");
  current.hidden = state.consent === "unasked";
  current.textContent = current.hidden ? "" : t(state.consent === "yes" ? "consentCurrentYes" : "consentCurrentNo");
}

function showConsent() {
  closeEditor(false);
  const dialog = $("consent-dialog");
  dialog.querySelector(".dialog-status").textContent = "";
  const first = state.consent === "unasked";
  $("consent-foot").hidden = $("consent-lockup").hidden = !first;
  $("donation-offer").hidden = true;
  dialog.classList.toggle("first-start", first);
  consentSummary();
  $("contribute-status").hidden = true;
  if (!first) drawContribute();
  dialog.showModal();
  $("consent-title").focus();
}

const PENDING_REASONS = {queued: "pendingQueued", finished: "pendingFinished", refused: "pendingRefused",
  consent: "pendingConsent"};

// The Contribute buttons say how much was sent and how much waits, and the tooltip says whether sending is on.
function contributeLabel() {
  const info = state.donation;
  const waiting = info ? info.waiting + info.finished : 0;
  const parts = [t("contribute"), info?.sent && t("contributeSent", {count: info.sent}),
    waiting && t(state.consent === "yes" ? "contributeWaiting" : "contributeWaitingConsent", {count: waiting})]
    .filter(Boolean);
  const tip = [t(state.consent === "yes" ? "consentCurrentYes" : state.consent === "no" ? "consentCurrentNo" : "contributeHelp"),
    t("contributeHelp")].filter((text, index, all) => all.indexOf(text) === index).join(" · ");
  for (const id of ["contribute", "book-contribute"]) {
    const button = $(id);
    button.querySelector("span").textContent = parts.join(" · ");
    button.title = tip;
    button.setAttribute("aria-label", `${parts.join(" · ")}. ${tip}`);
  }
}

async function refreshContribute() {
  try {
    state.donation = await request("donation_status");
  } catch {
    return;
  }
  contributeLabel();
}

async function drawContribute() {
  // What was sent, and each page still waiting with why: the counts in Settings, made findable.
  let info;
  try {
    info = await request("donation_pages");
  } catch {
    return;
  }
  const pages = info.pages ?? [];
  const when = info.last_sent && new Date(info.last_sent).toLocaleString(state.language === "he" ? "he-IL" : "en-GB",
    {dateStyle: "medium", timeStyle: "short"});
  $("contribute-line").textContent = [t("donationStatus", {sent: info.sent, waiting: info.waiting}),
    when && t("donationLastSent", {when}), state.consent === "yes" && !pages.length && t("donationAllSent")]
    .filter(Boolean).join(" · ");
  $("contribute-pages-title").hidden = !pages.length;
  $("contribute-pages").replaceChildren(...pages.map(page => {
    const item = el("li", t("donationPage", {title: page.title, number: page.number}) + " — ");
    item.append(el("span", t(PENDING_REASONS[page.reason] ?? "pendingFinished"), "why"));
    if (page.reason === "refused" && state.consent === "yes") {
      const retry = el("button", t("retryPage"), "quiet-button");
      retry.type = "button";
      retry.onclick = () => act(async () => {
        await request("retry_donation", page.book, page.page);
        await drawContribute();
        refreshContribute();
      });
      item.append(" ", retry);
    }
    return item;
  }));
  $("contribute-send").hidden = state.consent !== "yes" || !pages.some(page => page.reason !== "refused");
  $("contribute-status").hidden = false;
}

function sendNow() {
  act(async () => {
    await request("send_finished");
    await drawContribute();
    refreshContribute();
    drawSettings();
  });
}

function chooseConsent(choice) {
  act(async () => {
    const first = state.consent === "unasked";
    state.consent = (await request("preference", "consent", choice)).consent;
    state.offerAfterSave = false;
    $("donation-offer").hidden = true;
    consentSummary();
    refreshContribute();
    drawSettings();
    if (first || choice === "no") $("consent-dialog").close();
    else drawContribute();
    // Pages finished before the yes were never queued: offer them once, with one confirmation.
    if (state.consent === "yes") offerFinished(await drawDonation());
  });
}

async function drawDonation() {
  let info;
  try {
    info = await request("donation_status");
  } catch {
    return null;
  }
  const line = $("donation-status");
  line.hidden = !info.sent && !info.waiting;
  const when = info.last_sent && new Date(info.last_sent).toLocaleString(state.language === "he" ? "he-IL" : "en-GB",
    {dateStyle: "medium", timeStyle: "short"});
  line.textContent = [t("donationStatus", {sent: info.sent, waiting: info.waiting}),
    when && t("donationLastSent", {when})].filter(Boolean).join(" · ");
  const send = $("send-finished");
  send.hidden = state.consent !== "yes" || !info.finished;
  send.textContent = t("sendFinished", {count: info.finished});
  return info;
}

function offerFinished(info) {
  if (state.consent !== "yes" || !info?.finished) return;
  $("send-finished-question").textContent = t("sendFinishedQuestion", {count: info.finished});
  const dialog = $("send-finished-dialog");
  dialog.returnValue = "cancel";
  dialog.showModal();
}

function drawSettings() {
  const yes = state.consent === "yes";
  $("settings-choice").replaceChildren(icon(yes ? "donate" : "info"),
    el("strong", t(yes ? "consentCurrentYes" : "consentCurrentNo")));
  $("settings-donate").setAttribute("aria-pressed", String(yes));
  $("settings-decline").setAttribute("aria-pressed", String(state.consent === "no"));
  $("app-version").textContent = `${t("app")} ${APP_VERSION}`;
  drawDonation();
  $("settings-updates").checked = state.updates === "yes";
  drawLibraryFolder();
  const custom = $("settings-custom");
  const field = custom.querySelector("input");
  custom.hidden = [0, 18, 20, 24, 28].includes(state.textSize);
  field.value = custom.hidden ? "" : String(state.textSize);
  custom.querySelector("span").textContent = field.value;
  for (const [id, value] of [["settings-face", root.dataset.face], ["settings-size", String(state.textSize)],
    ["settings-language", state.language], ["settings-review-file", state.reviewFile], ["settings-review-list", state.reviewList],
    ["settings-review-small", state.reviewSmall], ["settings-review-niqqud", state.reviewNiqqud]]) {
    for (const radio of $(id).querySelectorAll("input")) radio.checked = radio.value === value;
  }
}

async function drawLibraryFolder(action = "show") {
  const folder = await request("library_folder", action);
  if (!folder) return;
  $("library-path").textContent = folder.path;
  $("library-default").hidden = folder.default;
  if (action !== "show" && !state.book) loadLibrary();
}
$("library-choose").onclick = () => act(() => drawLibraryFolder("choose"));
$("library-default").onclick = () => act(() => drawLibraryFolder("default"));

let settingsOpener;

function showSettings() {
  settingsOpener = document.activeElement;
  closeEditor(false);
  drawSettings();
  $("settings-dialog").showModal();
}

async function changeLanguage(language) {
  closeEditor(false);
  state.language = (await request("preference", "language", language)).language;
  translate();
  if (state.view) {
    drawPage(state.view);
    revealPage(state.stripIndex);
  } else {
    libraryStatus(libraryMessage, !$("library-retry").hidden);
    drawLibrary(state.libraryBooks, false);
  }
  drawSettings();
}

function scanWord(x, y) {
  const rect = $("image").getBoundingClientRect();
  const fx = (x - rect.left) / rect.width;
  const gap = $("scan-band");
  if (!gap.hidden) {
    if (y >= gap.getBoundingClientRect().top && y < gap.getBoundingClientRect().bottom) return;
    if (y >= gap.getBoundingClientRect().bottom) y -= gap.offsetHeight;
  }
  const fy = (y - rect.top) / rect.height;
  const hit = tokens().filter(token => token.box).map(token => {
    const [x0, y0, x1, y1] = token.box;
    const dx = Math.max(x0 - fx, 0, fx - x1) * rect.width;
    const dy = Math.max(y0 - fy, 0, fy - y1) * rect.height;
    return {token, distance: Math.hypot(dx, dy), area: (x1 - x0) * (y1 - y0)};
  }).sort((a, b) => a.distance - b.distance || a.area - b.area)[0];
  if (hit?.distance <= 12 && !keepUnsavedEdit()) selectWord(hit.token.id);
}

// ⌘/Ctrl with a letter, by the key's place: with a Hebrew layout on, Ctrl+Z gives event.key "ז".
function shortcut(event, letter) {
  return (event.ctrlKey || event.metaKey) && !event.altKey
    && (event.code === `Key${letter.toUpperCase()}` || event.key.toLowerCase() === letter);
}

function zoom(factor) {
  state.zoom = factor === 0 ? 1 : Math.max(.5, Math.min(4, state.zoom * factor));
  paintWordsOnScan();
}

function stepWord(node, direction) {
  const all = tokens();
  const index = all.findIndex(word => word.id === node.dataset.token);
  const token = all[index + direction];
  if (token) selectWord(token.id, false);
}

// ⌘/Ctrl+Y or ⌘/Ctrl+Shift+Z, by the key's place too: with a Hebrew layout on, the letters are ט and ז.
function isRedo(event) {
  return shortcut(event, "y") && !event.shiftKey || shortcut(event, "z") && event.shiftKey;
}

function keyboard(event) {
  if (!state.page || event.isComposing || document.querySelector("dialog[open]")) return;
  const node = event.target;
  const editor = state.editor;
  if (editor && !$("dismiss-unread").hidden && event.altKey && event.code === "KeyX") {
    event.preventDefault();
    act(dismissUnread);
    return;
  }
  if (event.key === "Escape" && editor) {
    event.preventDefault();
    closeEditor();
    return;
  }
  if ((event.ctrlKey || event.metaKey) && !event.altKey && ["-", "+", "="].includes(event.key)
      && ($("text-pane").contains(node) || $("editor").contains(node))) {
    event.preventDefault();
    changeSize(event.key === "-" ? -2 : 2);
    return;
  }
  if ((event.ctrlKey || event.metaKey) && !event.altKey && !event.shiftKey && event.key === "Enter") {
    event.preventDefault();
    if (!$("done").disabled && !$("done").hidden) act(finishPage);
    return;
  }
  if (node === $("editor-input") && editor && event.key === "Enter" && !event.altKey &&
      (!event.shiftKey || editor.mode !== "note")) {
    event.preventDefault();
    if (!state.busy) act(() => saveEditor(node.value));
    return;
  }
  if (!state.busy && lastMatch && !event.shiftKey && shortcut(event, "g")) {
    event.preventDefault();
    nextMatch();
    return;
  }
  if (!state.busy && shortcut(event, "f")) {
    event.preventDefault();
    showFind();
    return;
  }
  if (node.matches("input, textarea, select, [contenteditable]") || state.busy) return;
  if (isRedo(event)) {  // before undo, which ⌘/Ctrl+Shift+Z would reach too
    event.preventDefault();
    if (state.view?.redo) act(() => changeText({do: "redo"}));
    return;
  }
  if (differencesShown() && differenceKey(event)) return;
  const word = node.closest(".word");
  const line = node.closest(".line-number");
  const place = word || line || node === $("text") || editor && $("editor").contains(node);
  const key = event.key;
  const row = line?.dataset.line ?? (word && lines().find(item => item.tokens.some(token => token.id === word.dataset.token))?.id);
  const index = lines().findIndex(item => item.id === row);
  const kind = event.altKey && !event.ctrlKey && !event.metaKey && /^Digit[1-7]$/.test(event.code)
    ? kinds[Number(event.code.at(-1)) - 1] : null;
  let handler;
  if (kind && place) {
    const id = row ?? (editor?.mode === "line" ? editor.id : null);
    if (state.selectingLines && state.kindLines.size) handler = () => act(() => setLineKinds(kind, state.kindLines));
    else if (id) handler = () => act(() => setLineKinds(kind, [id]));
  } else if (state.view?.line_edits && event.altKey && !event.ctrlKey && !event.metaKey
      && ["ArrowUp", "ArrowDown"].includes(key) && (row || node === $("text") && !lines().length)) {
    handler = () => insertLine(row || null, key === "ArrowUp" ? "above" : "below");
  } else if (state.view?.line_edits && event.altKey && key === "Enter" && word
      && splitPoints(lines()[index]).some(token => token.id === word.dataset.token)) {
    handler = () => act(() => reshapeLine({do: "split_line", line: row, after: word.dataset.token}));
  } else if (state.view?.line_edits && event.altKey && event.code === "KeyJ" && row && index < lines().length - 1) {
    handler = () => act(() => reshapeLine({do: "join_line", line: row}));
  } else if (shortcut(event, "z") && (state.view?.undo || state.view?.undo_cut)) {
    handler = () => act(undo);
  } else if (word && !event.altKey && key === "Enter") {
    handler = () => {
      if (editor?.mode === "word" && editor.id === word.dataset.token) {
        return act(() => saveEditor($("editor-input").value));
      }
      selectWord(word.dataset.token);
    };
  } else if (word && key === "Tab" && !event.shiftKey && editor && currentToken()?.mark) {
    handler = () => act(() => moveNext(false));
  } else if (place && editor?.choices?.[Number(key) - 1] && /^[1-4]$/.test(key)) {
    handler = () => act(() => chooseEditor(Number(key) - 1));
  } else if (place && key === "F2" && editor) {
    handler = () => $("editor-input").focus();
  } else if (word && (key === "F4" || event.altKey && event.code === "KeyL")) {
    handler = () => act(() => openLine(lines().find(line => line.tokens.some(token => token.id === word.dataset.token)).id, true));
  } else if (word && ["ArrowRight", "ArrowLeft"].includes(key)) {
    const forward = word.parentElement.dir === "ltr" ? "ArrowRight" : "ArrowLeft";
    handler = () => stepWord(word, key === forward ? 1 : -1);
  } else if ((word || line && editor?.mode === "line") && !event.altKey && !event.ctrlKey && !event.metaKey && key.length === 1 && key !== " ") {
    handler = () => {
      if (word && (editor?.mode !== "word" || editor.id !== word.dataset.token)) selectWord(word.dataset.token);
      $("editor-input").value = key;
      updateEditorInput();
      $("editor-input").focus();
    };
  } else if (node === $("text") && key === "Enter") {
    handler = () => act(() => state.view.text && !state.view.review.places.length && !state.reviewAll &&
      !$("done").disabled ? finishPage() : moveNext(false));
  }
  // With text typed in the editor, only what keeps or saves it: this word's Enter, a choice, the line's kind, back to the field.
  const keeps = kind || key === "F2" || editor?.choices?.[Number(key) - 1]
    || key === "Enter" && !event.altKey && editor?.mode === "word" && editor.id === word?.dataset.token;
  if (handler) {
    event.preventDefault();
    if (!keeps && keepUnsavedEdit()) return;
    handler();
  }
}

const bookMenu = $("book-menu");
$("welcome-actions").append(bookMenu);  // the window opens on the library, which has the menu too; it moves with the screen
const menuToggle = bookMenu.querySelector("summary");
bookMenu.addEventListener("click", event => {
  if (!event.target.closest("button")) return;
  bookMenu.open = false;
  menuToggle.focus();
}, {capture: true});
bookMenu.addEventListener("keydown", event => {
  if (event.key !== "Escape" || !bookMenu.open) return;
  event.preventDefault();
  bookMenu.open = false;
  menuToggle.focus();
});
document.addEventListener("click", event => {
  if (bookMenu.open && !bookMenu.contains(event.target)) bookMenu.open = false;
});

$("library-retry").onclick = () => loadLibrary();
$("pair-scan").onclick = () => chooseFile("pick-scan");
$("pair-typed").onclick = () => chooseFile("pick-typed");
$("pair-compare").onclick = () => chooseFile("pair");
$("welcome-open").onclick = () => chooseFile();
$("open-folder").onclick = () => chooseFile("folder");
$("open-review").onclick = () => chooseFile("review");
$("open-review-folder").onclick = () => chooseFile("review-folder");
$("library").onclick = () => act(showLibrary);
$("menu-next-match").onclick = nextMatch;
$("edit-book-title").onclick = $("book-details").onclick = showBookDetails;
$("readers").onclick = $("menu-readers").onclick = () => act(showReaders);
$("guide-open").onclick = () => act(() => request("open_updates", "guide"));
$("close-key-help").onclick = $("close-key-help-footer").onclick = () => $("keyboard-dialog").close();
$("start-second-pass").onclick = $("menu-second-pass").onclick = () => act(startSecondPass);
$("close-book-complete").onclick = () => $("book-complete-dialog").close();
$("finished-library").onclick = () => {
  $("book-complete-dialog").close();
  act(showLibrary);
};
$("finished-word").onclick = () => {
  $("book-complete-dialog").close();
  act(showExport);
};
$("reveal-export").onclick = () => act(() => request("reveal_export"));
$("export").onclick = () => act(showExport);
$("copy-save").onclick = () => act(showExport);
$("close-export").onclick = $("dismiss-export").onclick = () => $("export-dialog").close();
// The pages to export: null for all, else [first, last]; a range that is not a range is told to the person.
function exportRange() {
  const count = state.book.pages.length;
  const first = $("export-first").valueAsNumber, last = $("export-last").valueAsNumber;
  if (!Number.isInteger(first) || !Number.isInteger(last) || first < 1 || last > count || first > last) throw new Error("exportRangeBad");
  return first === 1 && last === count ? [null, null] : [first, last];
}

function showExportKind() {
  const kind = $("export-kind").value;
  const copy = kind === "typed";
  $("export-title").textContent = t(copy ? "saveCopy" : "exportDocument");
  $("save-label").textContent = t(copy ? "saveCopy" : "chooseWordFile");
  $("pair-summary").hidden = !copy;
  $("export-counts").hidden = copy;
  $("export-ready").hidden = copy || state.book.pages.some(page => page.state !== "done");
  if (copy) showCopySummary(state.book);
  $("layout-option").hidden = kind === "by" || kind === "textby" || kind === "typed";
  $("pictures-option").hidden = !["by", "textby"].includes(kind) && !(kind === "typed" && state.reviewFile === "ben-yehuda");
  const cut = $("export-pictures").querySelector("[value=picture]");
  cut.hidden = cut.disabled = kind === "textby";  // a text file holds no pictures
  $("export-pictures").value = kind === "textby" && state.byPictures === "picture" ? "mark" : state.byPictures;
  $("marks-option").hidden = !["text", "textby"].includes(kind);
  $("export-range").hidden = kind === "typed";  // the typed file is given back whole
  const hint = {ready: "exportHintReady", by: "exportHintBy", text: "exportHintText", textby: "exportHintText"}[kind];
  const from = $("export-first").valueAsNumber || 1, to = $("export-last").valueAsNumber || state.book.pages.length;
  const notes = notesLeftOut(state.book.pages, kind, $("export-layout").checked, from, to);
  $("export-kind-hint").textContent = [hint && t(hint), notes && t("exportNotesOut", {n: notes})].filter(Boolean).join(" ");
  $("export-help").hidden = !["by", "textby"].includes(kind);
  drawUnread();
}

// The proofreader's own notes are comments in the Word file with the printed layout. No other file has them.
function notesLeftOut(pages, kind, layout, from, to) {
  if (kind === "ready" && layout) return 0;
  const chosen = kind === "typed" ? pages : pages.slice(from - 1, to);
  return chosen.reduce((sum, page) => sum + (page.notes ?? 0), 0);
}
$("more-save").onclick = () => {
  $("more-save").hidden = true;
  $("save-format").hidden = false;
  $("export-kind").focus();
};
$("export-kind").onchange = showExportKind;
$("export-pictures").onchange = event => act(async () => {
  state.byPictures = (await request("preference", "by_pictures", event.target.value)).by_pictures;
});
$("export-first").oninput = $("export-last").oninput = $("export-layout").onchange = showExportKind;
$("export-read-all").onclick = () => act(async () => {
  await call("read_all", true);
  state.book = await call("book_view");
  $("export-dialog").close();
  status("readAllOn");
});

// A long book takes a while to save. The window is not held meanwhile: this one can be closed, and the work goes on.
async function saveExport() {
  if (state.busy || state.exporting) return;
  state.exporting = $("save-export").disabled = true;
  status();
  showMessage($("export-result"), "exportSaving");
  $("export-progress").value = 0;
  $("cancel-export").disabled = false;
  $("export-running").hidden = false;
  let saved = null;
  try {
    const whole = $("export-kind").value === "typed" || exportRange()[0] === null;
    saved = await writeExport();
    if (saved && whole && state.offerAfterSave) offerDonation();
    if (!saved) $("export-result").textContent = "";  // no place was chosen
  } catch (error) {
    $("export-result").textContent = "";
    if (error.details) showFailure(error);
    else status(error.message);
  } finally {
    state.exporting = $("save-export").disabled = false;
    $("export-running").hidden = true;
  }
  if (saved && !$("export-dialog").open) status("exportSavedAt", {path: `\u2068${saved.path}\u2069`});
}

// A non-modal invitation, never a consent choice. If saving finished in the background,
// show it in the main window without interrupting the current page.
function offerDonation() {
  state.offerAfterSave = false;
  const offer = $("donation-offer");
  if ($("export-dialog").open) {
    $("export-path").after(offer);
    $("export-dialog").addEventListener("close", () => { offer.hidden = true; }, {once: true});
  }
  offer.hidden = false;
  request("consent_seen").catch(() => {});  // a preference write cannot undo a successful save
}

async function writeExport() {
  const kind = $("export-kind").value;
  if (kind === "typed") {
    const result = await request("export_typed");
    if (!result) return null;
    $("export-counts").hidden = $("export-ready").hidden = true;
    $("close-export").classList.add("primary");
    showMessage($("export-result"), "typedSaved", {rows: result.rows}, "check");
    if (result.unwritten) $("export-result").append(el("span", " " + t("typedNumbersLeft", {count: result.unwritten})));
    $("pair-summary").hidden = true;
    const paths = $("export-path");
    paths.replaceChildren();
    for (const [label, path] of [["copyLabel", result.path], ["listLabel", result.changes]]) {
      if (!path) continue;
      const name = bidiText(el("bdi"), path.split(/[\\/]/).pop());
      name.title = path;
      paths.append(el("strong", t(label)), name);
    }
    if (result.untyped) paths.append(el("p", t("untypedSaved", {pages: `\u2068${result.untyped}\u2069`})));
    $("export-path").hidden = $("reveal-export").hidden = !result.path;
    $("close-export").focus();
    return result;
  }
  const [first, last] = exportRange();
  const result = kind === "text" || kind === "textby"
    ? await request("export_text", $("text-marks").checked, $("export-layout").checked, first, last, kind === "textby")
    : await request("export_word", $("export-layout").checked, kind === "by", first, last);
  if (!result) return null;
  if (kind === "text") {
    showMessage($("export-result"), "textSaved", {}, "check");
    $("export-path").textContent = result.path ?? "";
    $("export-path").hidden = $("reveal-export").hidden = !result.path;
  } else {
    exportCounts(result.undone.length, result.strong);
    $("export-counts").hidden = $("export-ready").hidden = true;
    $("close-export").classList.add("primary");
    showMessage($("export-result"), "exportSaved", {}, "check");
    $("export-path").textContent = result.path ?? "";
    $("export-path").hidden = $("reveal-export").hidden = !result.path;
    $("close-export").focus();
  }
  return result;
}
$("save-export").onclick = saveExport;
$("cancel-export").onclick = () => {
  $("cancel-export").disabled = true;
  request("cancel_export").catch(error => status(error.message));
};
$("close-readers").onclick = $("close-reader-footer").onclick = () => $("readers-dialog").close();
$("readers-dialog").onclose = () => $("key-forms").replaceChildren();
$("key-panel").ontoggle = () => {
  if ($("key-panel").open && !$("key-forms").hasChildNodes()) {
    $("key-forms").append(...services.map(keyForm));
  }
};
$("cap-form").onsubmit = event => {
  event.preventDefault();
  act(() => setReaderBook({cap_usd: $("cap").valueAsNumber}));
};
$("gemini-with-paste").onchange = event => act(() => setReaderBook({api_despite_paste: event.target.checked}));
$("read-all").onclick = () => act(async () => {
  const enabled = !state.book.reading_all;
  await call("read_all", enabled);
  state.book = await call("book_view");
  drawReaders();
  status(enabled ? "readAllOn" : "readAllOff");
});
$("open-paste").onclick = $("menu-paste").onclick = showPaste;
$("menu-reference").onclick = $("compare-reference").onclick = () => act(showReference);
$("menu-transcription").onclick = () => {
  $("book-menu").open = false;
  closeEditor(false);
  $("transcription-report").hidden = true;
  $("transcription-dialog").showModal();
};
$("close-transcription").onclick = () => $("transcription-dialog").close();
$("transcription-file").onclick = async () => {
  if (state.busy || state.laying) return;
  // Not in act(): over a long book this takes a while. The person may close the dialog and go on; the banner says how far it is.
  const id = state.book.id, choose = $("transcription-file");
  choose.disabled = true;
  showMessage($("transcription-progress"));
  let report;
  try {
    report = await request("import_transcription", $("transcription-integrity").checked);
  } catch (error) {
    if (state.book?.id === id) status(error.message);
  }
  choose.disabled = false;
  if (report) showMessage($("transcription-progress"));
  if (report && state.book?.id === id) await laidOver(report).catch(error => status(error.message));
};
async function showTypedPages() {
  const table = await request("match_typed", "", "");
  if (!table) return;
  drawTypedPages(table);
  if (!$("typed-pages-dialog").open) $("typed-pages-dialog").showModal();
}

function drawTypedPages(table) {
  $("typed-pages-say").textContent = typedMatchText(table);
  const byParts = table.how !== "text";
  $("typed-pages-help").textContent = t(byParts ? "typedPagesHelp" : "typedPagesHelpText");
  $("typed-pages-help").hidden = !byParts && !table.rows.some(row => row.pick);
  showMessage($("typed-pages-status"));
  $("typed-pages-ways").replaceChildren(...[...table.ways, "text"].filter(way => way !== table.how).map(way => {
    const button = el("button", t({breaks: "typedUseBreaks", marks: "typedUseMarks", text: "typedUseText"}[way]));
    button.type = "button";
    button.onclick = () => matchTyped(way);
    return button;
  }));
  $("typed-pages-rows").replaceChildren(...table.rows.map((row, index) => {
    const line = el("tr", "", !row.typed ? "no-text" : row.unsure ? "unsure" : "");
    const image = el("td"), go = el("button", String(index + 1), "quiet-button"), move = el("td", "", "typed-move");
    go.type = "button";
    go.title = t("typedPagesGo", {page: index + 1});
    go.setAttribute("aria-label", go.title);
    go.onclick = () => { $("typed-pages-dialog").close(); act(() => showPage(row.page)); };
    image.append(go);
    const typed = el("td", row.typed || t("typedNoText")), read = el("td", row.read || t("typedNotRead"), row.read ? "" : "quiet");
    typed.dir = read.dir = "auto";
    if (row.unsure) typed.append(el("span", t("typedUnsureRow"), "typed-unsure"));
    if (row.pick) {
      const pick = el("button", t("typedPick"));
      pick.type = "button";
      pick.title = t("typedPickTitle", {page: index + 1});
      pick.setAttribute("aria-label", pick.title);
      pick.setAttribute("aria-expanded", "false");
      pick.onclick = () => pickTypedStart(row, index, line, pick);
      move.append(pick);
    }
    if (byParts) for (const [way, label, sign] of [["later", "typedLater", "+1"], ["earlier", "typedEarlier", "−1"]]) {
      const button = el("button", sign);
      button.type = "button";
      button.dir = "ltr";
      button.title = t(label, {page: index + 1});
      button.setAttribute("aria-label", button.title);
      button.onclick = () => matchTyped(way, row.page, index);
      move.append(button);
    }
    line.append(image, typed, read, move);
    return line;
  }));
  const left = $("typed-pages-left");
  left.hidden = !table.left_out.length;
  left.replaceChildren(el("p", t("typedLeftList")), el("ul"));
  for (const words of table.left_out) {
    const item = el("li", words + "…");
    item.dir = "auto";
    left.lastChild.append(item);
  }
}

// Under the image's row: the typed words around its start, and a click on one says that the image's text starts there.
async function pickTypedStart(row, index, line, pick, at = -1) {
  const open = $("typed-pages-rows").querySelector(".typed-pick"), same = open?.previousElementSibling === line;
  if (open && same && at < 0) {
    open.remove();
    pick.setAttribute("aria-expanded", "false");
    return;
  }
  const id = state.book.id;
  let around;
  try {
    around = await request("match_typed", "around", row.page, at);
  } catch (error) {
    if (state.book?.id === id) showMessage($("typed-pages-status"), error.message, {}, "warning");
    return;
  }
  if (!around || state.book?.id !== id || !line.isConnected) return;
  $("typed-pages-rows").querySelector(".typed-pick")?.remove();
  for (const other of $("typed-pages-rows").querySelectorAll("[aria-expanded]")) other.setAttribute("aria-expanded", String(other === pick));
  const panel = el("tr", "", "typed-pick"), cell = el("td"), words = el("p", "", "typed-words");
  cell.colSpan = 4;
  words.dir = "auto";
  const action = (label, run) => {
    const button = el("button", t(label));
    button.type = "button";
    button.onclick = run;
    return button;
  };
  for (const [place, word] of around.words) {
    const button = el("button", word, "typed-word");
    button.type = "button";
    if (place === around.start) button.setAttribute("aria-current", "true");
    button.onclick = () => matchTyped("start", row.page, index, place);
    words.append(button, " ");
  }
  const actions = el("div", "", "reader-actions"), all = around.words;
  if (around.before) actions.append(action("typedWordsBefore", () => pickTypedStart(row, index, line, pick, all[0][0])));
  if (around.after) actions.append(action("typedWordsAfter", () => pickTypedStart(row, index, line, pick, all.at(-1)[0])));
  if (around.start !== null) actions.append(action("typedNoTextHere", () => matchTyped("none", row.page, index)));
  cell.append(el("p", t("typedPickHelp", {page: index + 1}), "quiet"), words, actions);
  panel.append(cell);
  line.after(panel);
  (words.querySelector("[aria-current]") ?? words.querySelector("button"))?.focus();
}

async function matchTyped(way, page = "", index = null, at = -1) {
  if (state.busy || state.laying) return;
  const id = state.book.id, buttons = [...$("typed-pages-dialog").querySelectorAll("button:not(#close-typed-pages)")];
  closeEditor(false);
  for (const button of buttons) button.disabled = true;
  showMessage($("typed-pages-status"), "typedMoving");
  try {
    const table = await request("match_typed", way, page, at);
    if (state.book?.id !== id || !table) return;
    const view = await call("book_view");
    if (state.book?.id !== id) return;
    state.book = view;
    state.refresh = true;  // poll() draws the page again
    drawReviewBanner();
    drawTypedPages(table);
    if (index !== null) $("typed-pages-rows").rows[index]?.querySelector(way === "earlier" ? ".typed-move button:last-child" : ".typed-move button")?.focus();
    if (way === "right") $("typed-pages-dialog").close();
  } catch (error) {
    if (state.book?.id === id) showMessage($("typed-pages-status"), error.message, {}, "warning");
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}
$("close-typed-pages").onclick = () => $("typed-pages-dialog").close();
$("typed-pages-right").onclick = () => matchTyped("right");
$("menu-typed-pages").onclick = () => {
  $("book-menu").open = false;
  act(showTypedPages);
};

// A page still to be read can be matched later. One that was read and is empty, such as a cover, has nothing to wait for.
function pagesWithoutText(report) {
  const notes = [];
  if (report.unread?.length && !report.match?.waits) notes.push(t("referenceUnread", {count: report.unread.length}));
  if (report.blank?.length) {
    notes.push(t("referenceBlank", {pages: report.blank.map(id => state.book.pages.findIndex(page => page.id === id) + 1).join(", ")}));
  }
  return notes.map(note => {
    const line = el("p");
    line.append(icon("info"), document.createTextNode(note));
    return line;
  });
}

async function laidOver(report) {
  const book = state.book.id;
  const view = await call("book_view");
  if (state.book?.id !== book) return;
  state.book = view;
  drawReviewBanner();
  const box = $("transcription-report");
  pasteReport(report, box);
  const line = el("p");
  line.append(icon("info"), document.createTextNode(t("transcriptionSuspects", {count: report.suspects})));
  box.append(line);
  if (report.changed) {
    const again = el("p");
    again.append(icon("warning"), document.createTextNode(t("transcriptionChanged", {count: report.changed})));
    box.append(again);
  }
  box.append(...pagesWithoutText(report));
  if (!$("transcription-dialog").open) status("transcriptionSuspects", {count: report.suspects});
  state.refresh = true;  // poll() draws the page again
}
$("close-reference").onclick = () => $("reference-dialog").close();
$("reference-letters").onchange = () => act(drawReferenceDiff);
$("reference-file").onclick = async () => {
  if (state.busy) return;
  // Not in act(): over a long book this takes a while, and the other buttons go on working.
  const id = state.book.id, choose = $("reference-file");
  let report;
  choose.disabled = true;
  try {
    report = await request("import_reference");
  } catch (error) {
    if (state.book?.id === id) status(error.message);
  }
  choose.disabled = false;
  if (report && state.book?.id === id) await compared(report).catch(error => status(error.message));
};
async function compared(report) {
  state.book = await call("book_view");
  compareLabel();
  pasteReport(report, $("reference-report"));
  $("reference-report").append(...pagesWithoutText(report));
  await drawReferenceDiff();
}
$("close-paste").onclick = () => $("paste-dialog").close();
$("paste-word").onclick = () => act(async () => showPasteReport(await request("paste_word", pasteTarget())));
$("paste-form").onsubmit = event => {
  event.preventDefault();
  act(async () => {
    const text = $("pasted-text").value;
    if (!text.trim()) return $("pasted-text").focus();
    await showPasteReport(await call("paste", text, pasteTarget()));
  });
};
$("cancel-book").onclick = () => $("book-dialog").close();
$("book-form").onsubmit = event => {
  event.preventDefault();
  act(async () => {
    const changes = {
      public_domain: event.target.elements.public_domain.value, scan_from: $("scan-from").value,
      print: event.target.elements.print.value, instructions: $("instructions").value,
    };
    const title = $("book-title-input").value.trim();
    if (title && title !== state.book.donation_title) changes.title = title;
    const services = state.book.families.filter(family => family !== "heocr");
    if (services.length && changes.public_domain !== "yes" && changes.public_domain !== state.book.public_domain) {
      if (await askRights(changes.public_domain, services)) changes.rights_ok = true;
      else changes.families = ["heocr"];
    }
    state.book = await call("set_book", changes);
    showBookTitle(state.book.title);
    $("book-dialog").close();
    drawStrip();
  });
};
$("book-rights").onclick = () => showBookDetails();
$("previous-page").onclick = () => nearbyPage(-1);
$("next-page").onclick = () => nearbyPage(1);
$('page-print').onchange = () => act(async () => {
  const page = state.page;
  const view = await call("set_page_print", page, $("page-print").value);
  if (state.page === page) drawPage(view);
});
$("find-book").onclick = showFind;
$("unfinished").onclick = listUnfinished;
$("with-notes").onclick = listNotes;
$("find-dialog").addEventListener("close", () => {
  if (!$("find-dialog").open) $("page-list").replaceChildren();
});
$("close-find").onclick = () => $("find-dialog").close();
$("jump-form").onsubmit = event => {
  event.preventDefault();
  const index = $("jump-number").valueAsNumber - 1;
  if (Number.isInteger(index) && state.book.pages[index]) {
    $("find-dialog").close();
    gotoPage(index);
  }
};
$("find-form").onsubmit = event => {
  event.preventDefault();
  act(runFind);
};
$("find-text").oninput = () => {
  $("more-results").hidden = true;
  updateReplaceControls();
};
$("more-results").onclick = () => act(() => runFind(true));
$("find-scope").onchange = () => { if ($("find-text").value.trim()) act(runFind); };
$("find-replacement").oninput = updateReplaceControls;
$("replace-all").onclick = async () => {
  const query = $("find-text").value.trim(), replacement = $("find-replacement").value.trim();
  if (!query || !replacement || state.busy || state.replacing) return;
  // Not in act(): in a long book this takes a while, and the other buttons go on working.
  const id = state.book.id;
  state.replacing = $("replace-all").disabled = true;
  if (findScope() === null) $("find-report").textContent = t("replacingWords");
  let result;
  try {
    result = await call("replace_words", query, replacement, findScope());
  } catch (error) {
    $("find-report").textContent = "";
    if (state.book?.id === id) status(error.message);
  }
  state.replacing = false;
  updateReplaceControls();
  if (!result || state.book?.id !== id) return;
  if (result.pages.includes(state.page)) state.refresh = true;  // poll() draws the page again, not over an open editor
  if ($("find-text").value.trim() === query) await act(runFind);
  $("find-report").textContent = t("replacedWords", {count: result.count});
};
$("page-strip").onkeydown = event => {
  const index = Number(event.target.dataset.pageIndex);
  if (!Number.isInteger(index) || !["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
  event.preventDefault();
  const direction = root.dir === "rtl" ? -1 : 1;
  revealPage({ArrowLeft: index - direction, ArrowRight: index + direction, ArrowUp: index - 1, ArrowDown: index + 1, Home: 0, End: state.book.pages.length - 1}[event.key], true);
};
$("split").onclick = () => act(showSplit);
$("cancel-split").onclick = () => $("split-dialog").close();
$("cut-slider").oninput = updateCut;
$("turn").onclick = () => act(() => setCut(sourcePages().find(page => page.side === "left")?.crop[2] ?? null, true));
$("keep-whole").onclick = () => act(keepWhole);
$("two-pages-cut").onclick = () => act(showSplit);
$("two-pages-one").onclick = () => act(keepWhole);
$("apply-cut").onclick = () => act(() => setCut(Number($("cut-slider").value) / 100));
const sourceScan = $("source-scan");
function dragCut(event) {
  const rect = sourceScan.getBoundingClientRect();
  $("cut-slider").value = Math.round(100 * (event.clientX - rect.left) / rect.width);
  updateCut();
}
sourceScan.onpointerdown = event => {
  sourceScan.setPointerCapture(event.pointerId);
  dragCut(event);
};
sourceScan.onpointermove = event => {
  if (sourceScan.hasPointerCapture(event.pointerId)) dragCut(event);
};
$("text-smaller").onclick = () => changeSize(-2);
$("text-fit").onclick = () => saveSize(0);
for (const step of textSteps) $("text-steps").append(button(String(step), () => saveSize(step)));
$("size-menu").addEventListener("keydown", event => {
  if (event.key !== "Escape" || !$("size-menu").open) return;
  event.stopPropagation();
  $("size-menu").open = false;
  $("size-summary").focus();
});
document.addEventListener("click", event => {
  if (!$("size-menu").contains(event.target)) $("size-menu").open = false;
});
for (const face of $("size-menu").querySelectorAll("[data-face]")) {
  face.onclick = () => act(async () => setFace((await request("preference", "text_face", face.dataset.face)).text_face));
}
$("text-larger").onclick = () => changeSize(2);
$("settings").onclick = $("book-settings").onclick = showSettings;
$("close-settings").onclick = $("close-settings-footer").onclick = () => $("settings-dialog").close();
$("settings-donate").onclick = () => chooseConsent("yes");
$("settings-decline").onclick = () => chooseConsent("no");
$("send-finished").onclick = () => act(async () => offerFinished(await drawDonation()));
$("send-finished-dialog").querySelector("form").onsubmit = event => {
  if (event.submitter?.value !== "send") return;
  event.preventDefault();
  if (state.busy) return;
  $("send-finished-dialog").close("send");
  act(async () => {
    const result = await request("send_finished");
    await drawDonation();
    status("sentQueued", {count: result.queued});
  });
};
$("settings-face").onchange = event => act(async () => {
  setFace((await request("preference", "text_face", event.target.value)).text_face);
  drawSettings();
});
$("settings-size").onchange = event => saveSize(Number(event.target.value));
$("settings-review-file").onchange = event => act(async () => {
  state.reviewFile = (await request("preference", "review_file", event.target.value)).review_file;
  drawSettings();
});
$("settings-review-small").onchange = event => act(async () => {
  state.reviewSmall = (await request("preference", "review_small", event.target.value)).review_small;
  drawSettings();
});
$("settings-review-niqqud").onchange = event => act(async () => {
  state.reviewNiqqud = (await request("preference", "review_niqqud", event.target.value)).review_niqqud;
  drawSettings();
});
$("settings-review-list").onchange = event => act(async () => {
  state.reviewList = (await request("preference", "review_list", event.target.value)).review_list;
  drawSettings();
});
$("settings-language").onchange = event => act(() => changeLanguage(event.target.value));
$("consent-yes").onclick = () => chooseConsent("yes");
$("consent-no").onclick = () => chooseConsent("no");
$("close-consent").onclick = () => $("consent-dialog").close();
$("contribute").onclick = $("book-contribute").onclick = showConsent;
$("contribute-send").onclick = sendNow;
$("offer-details").onclick = showConsent;
$("dismiss-offer").onclick = () => { $("donation-offer").hidden = true; };
$("language").onclick = $("book-language").onclick = () => act(() => changeLanguage(state.language === "he" ? "en" : "he"));
$("undo").onclick = () => act(undo);
$("late-text-show").onclick = () => act(showLateText);
$("late-text-close").onclick = () => $("late-text-dialog").close();
$("other-text-show").onclick = () => act(() => changeText({do: "other_text"}));
$("other-text-keep").onclick = () => act(async () => drawPage(await call("keep_text", state.page)));
$("redo").onclick = () => act(() => changeText({do: "redo"}));
$("note").onclick = () => openNote();
function reviewFromStart() {
  const first = tokens()[0];
  if (!first) return;
  state.reviewAll = true;
  selectWord(first.id, isUnread(first));
}
$("review-page").onclick = reviewFromStart;
$("review-lost").onclick = reviewFromStart;
$("show-full-text").onclick = () => showFullText(true);

// The person corrected the typed file in Word, beside this window, and saved it: read it again and say what that settled.
async function loadTypedAgain() {
  if (state.busy || state.laying || keepUnsavedEdit()) return;
  // Not in act(): over a long book this takes a while, and the person may go on reading; the banner says how far it is.
  const id = state.book.id, again = $("load-typed-again"), said = $("typed-again-report");
  again.disabled = true;
  said.hidden = true;
  try {
    const report = await request("load_typed_again");
    if (!report || state.book?.id !== id) return;
    if (!report.same) {
      const view = await call("book_view");
      if (state.book?.id !== id) return;
      state.book = view;
      state.refresh = true;  // poll() draws the page again
      drawReviewBanner();
    }
    sayTypedAgain(report);
  } catch (error) {
    if (state.book?.id !== id) return;
    showMessage(said, error.message, {}, "warning");
    said.hidden = false;
  } finally {
    again.disabled = false;
  }
}

function sayTypedAgain(report) {
  const said = $("typed-again-report");
  const parts = report.same ? [t("typedAgainSame")] : [
    t(report.corrected === 1 ? "typedAgainOne" : report.corrected ? "typedAgainMany" : "typedAgainNone", {count: report.corrected}),
    t(report.left === 1 ? "typedAgainLeftOne" : report.left ? "typedAgainLeft" : "typedAgainLeftNone", {count: report.left}),
    ...(report.changed ? [t("transcriptionChanged", {count: report.changed})] : [])];
  showMessage(said, null, {}, "info");
  said.append(el("span", parts.join(" ")));
  said.hidden = false;
}
$("load-typed-again").onclick = loadTypedAgain;
$("show-differences").onclick = () => showFullText(false);
$("next").onclick = $("editor-next").onclick = () => act(() => moveNext(false));
$("confirm-blank").onclick = () => act(() => finishPage(false, true));
$("done").onclick = () => act(finishPage).then(() => setTimeout(refreshContribute, 1500));
const finishDialog = $("finish-dialog");
finishDialog.querySelector("form").onsubmit = event => {
  const answer = event.submitter?.value;
  if (answer !== "finish" && answer !== "soft") return;
  event.preventDefault();
  if (state.busy) return;
  finishDialog.close(answer);
  if (answer === "finish") act(() => finishPage(true));
  else act(() => changeText({do: "confirm_rest"}));
};
$("export-finished").onclick = () => act(showExport);
$("lines").addEventListener("click", event => {
  const word = event.target.closest(".word");
  if (!state.busy && word && !window.getSelection()?.toString()) selectWord(word.dataset.token);
});
$("editor-input").addEventListener("input", updateEditorInput);
$("back-to-saved").onclick = () => act(async () => {
  await showPage(state.savedPage);
  $("undo").focus();
});
$("lines").addEventListener("focusin", event => {
  const word = event.target.closest(".word");
  if (word) reportLooked(word.dataset.token);
});
$("close-editor").onclick = () => closeEditor();
$("dismiss-unread").onclick = () => act(dismissUnread);
$("fix-all").onclick = () => act(fixEverywhere);
$("remove-word").onclick = () => act(removeWord);
$("delete-line").onclick = () => act(deleteLine);
$("edit-line").onclick = () => act(() => {
  const id = state.editor?.id;
  const line = lines().find(row => row.tokens.some(token => token.id === id));
  return line ? openLine(line.id, true) : undefined;
});
$("show-history").onclick = () => act(showHistory);
$("close-history").onclick = () => $("history-dialog").close();
$("updates-yes").onclick = () => act(() => setUpdates("yes"));
$("updates-no").onclick = () => act(() => setUpdates("no"));
$("settings-updates").onchange = event => act(() => setUpdates(event.target.checked ? "yes" : "no"));
$("update-open").onclick = () => act(() => request("open_updates", "release"));
$("update-dismiss").onclick = () => { $("update-banner").hidden = true; state.updateClosed = state.updateShown; };
$("releases-page").onclick = () => act(() => request("open_updates", "releases"));
const reportForm = $("report-form"), reportText = $("report-message"), reportEmail = $("report-email");
const reportSend = $("report-send"), reportAlternative = $("report-alternative"), reportResult = $("report-result");
let reportPending = false;

function updateReport() {
  reportSend.disabled = reportPending || !reportText.value.trim();
  $("report-copy-body").textContent = (reportText.value.trim() || t("reportWhat")) + "\n" + $("report-details").textContent;
}

$("report-open").onclick = () => {
  if (reportForm.hidden && !reportResult.dataset.unseen) {
    reportForm.hidden = reportAlternative.hidden = false;
    reportResult.textContent = "";
  }
  delete reportResult.dataset.unseen;
  $("report-address").textContent = REPORT_INFO.address;
  $("report-details").textContent = t("reportDetails", REPORT_INFO);
  $("report-feedback").textContent = "";
  updateReport();
  $("report-dialog").showModal();
};
$("report-close").onclick = () => $("report-dialog").close();
reportText.oninput = updateReport;
reportForm.onsubmit = async event => {
  event.preventDefault();
  if (reportPending || reportForm.hidden || !reportText.value.trim()) return;
  reportPending = reportSend.disabled = reportText.readOnly = reportEmail.readOnly = true;
  reportSend.textContent = t("reportSending");
  reportResult.textContent = "";
  let number;
  try {
    number = await request("send_report", reportText.value, reportEmail.value);
  } catch {
    // A lost response does not mean the report was lost. Never retry automatically.
  } finally {
    reportPending = reportSend.disabled = reportText.readOnly = reportEmail.readOnly = false;
    reportSend.textContent = t("reportSend");
  }
  if (number) {
    reportForm.reset();
    updateReport();
    reportForm.hidden = reportAlternative.hidden = true;
    reportAlternative.open = false;
    reportResult.textContent = t("reportSent", {number: "\u2066" + number + "\u2069"});
    if ($("report-dialog").open) $("report-close").focus();
    else reportResult.dataset.unseen = "1";
  } else {
    reportResult.textContent = t("reportFailed");
    reportAlternative.open = true;
    if ($("report-dialog").open) reportResult.scrollIntoView({block: "nearest"});
  }
};
for (const how of ["mail", "gmail", "page", "privacy"]) {
  $("report-" + how).onclick = async () => {
    const status = $("report-feedback");
    status.textContent = how === "mail" ? t("reportHint") : "";
    try { await request("report_problem", how); }
    catch { if (how !== "mail") status.textContent = t("creditLinkFailed"); }
  };
}
for (const field of ["address", "text"]) {
  $("report-copy-" + field).onclick = async () => {
    const node = $(field === "address" ? "report-address" : "report-copy-body");
    let copied = false;
    try {
      await navigator.clipboard.writeText(node.textContent);
      copied = true;
    } catch {
      window.getSelection().selectAllChildren(node);
      try { copied = document.execCommand?.("copy") === true; }
      catch { /* The text stays selected for manual copy. */ }
    }
    $("report-feedback").textContent = t(copied ? "detailsCopied" : "reportManual");
  };
}
$("word-note").onclick = () => openNote(state.editor.id);
$("word-sup").onclick = async () => {
  const editor = state.editor;
  const token = editor?.mode === "word" ? currentToken() : null;
  if (!token || !token.text) return;
  const field = $("editor-input");
  if (field.value !== token.text) {  // the marked letters are counted in the saved word: save a typed change first
    status("supSaveFirst");
    return;
  }
  let {selectionStart: start, selectionEnd: end} = field;
  if (start === end) [start, end] = [0, token.text.length];  // no letters picked: the whole word
  await changeText({do: "superscript", token: token.id, start, end});
  field.focus({preventScroll: true});
};
function typeMark(before, after, whole) {
  // Put a typed mark around the letters picked in the edit box (or the whole box), or at the cursor; save with Enter.
  const field = $("editor-input");
  let {selectionStart: start, selectionEnd: end, value} = field;
  if (whole && start === end) [start, end] = [0, value.length];
  field.value = value.slice(0, start) + before + value.slice(start, end) + after + value.slice(end);
  const at = end + before.length + (start === end ? 0 : after.length);
  field.setSelectionRange(start === end ? start + before.length : at, start === end ? start + before.length : at);
  field.focus({preventScroll: true});
}
$("mark-bold").onclick = () => typeMark("**", "**", true);
$("mark-raised").onclick = () => typeMark("^{", "}", false);
$("mark-note").onclick = () => typeMark("[^", "]", false);
$("editor-form").onsubmit = event => {
  event.preventDefault();
  act(() => saveEditor($("editor-input").value));
};
$("select-lines").onclick = () => {
  closeEditor(false);
  state.framing = false;
  state.selectingLines = !state.selectingLines;
  state.kindLines.clear();
  drawKindSelection();
  if (state.selectingLines) $("lines").querySelector(".line-number")?.focus();
};
// From a line of the boxed text, where the person already is, to choosing the other lines.
$("frame-start").onclick = () => {
  const id = state.editor.id;
  closeEditor(false);
  state.selectingLines = state.framing = true;
  state.kindLines.clear();
  state.kindLines.add(id);
  drawKindSelection();
  $("lines").querySelector(`.line-number[data-line="${CSS.escape(id)}"]`)?.focus();
};
$("frame-add").onclick = () => act(() => changeText({do: "frame", lines: [...state.kindLines], align: $("frame-align").value}));
$("frame-clear").onclick = () => act(() => changeText({do: "frame", lines: [...state.kindLines], align: ""}));
$("paragraph").onchange = event => act(() => {
  const line = state.editor.id;
  return changeText({do: "paragraph", line, start: event.target.checked});
});
$("first-line").onclick = () => insertLine(null, "below");
$("insert-above").onclick = () => insertLine(state.editor.id, "above");
$("insert-below").onclick = () => insertLine(state.editor.id, "below");
$("join-next").onclick = () => act(() => reshapeLine({do: "join_line", line: state.editor.id}));
$("split-line").onclick = () => act(() => reshapeLine(
  {do: "split_line", line: state.editor.id, after: $("split-after").value}));
for (const scroller of [$("text"), $("scan")]) {
  scroller.addEventListener("scroll", () => syncBandScroll(scroller), {passive: true});
}
new ResizeObserver(() => { if (state.editor) drawScanBand(); }).observe($("editor"));
$("zoom-out").onclick = () => zoom(.8);
$("zoom-in").onclick = () => zoom(1.25);
$("zoom-fit").onclick = () => zoom(0);

const divider = $("divider");
const moveDivider = event => setShare(100 * (event.clientX - $("spread").getBoundingClientRect().left) / $("spread").clientWidth);
let shareSave = Promise.resolve();
function saveShare() {
  const share = state.share;
  shareSave = shareSave.then(() => request("preference", "scan_share", share)).catch(error => status(error.message));
}
divider.onpointerdown = event => {
  divider.setPointerCapture(event.pointerId);
  moveDivider(event);
};
divider.onpointermove = event => {
  if (divider.hasPointerCapture(event.pointerId)) moveDivider(event);
};
divider.onlostpointercapture = saveShare;
const dividerKeys = {ArrowLeft: -2, ArrowRight: 2, Home: -50, End: 50};
divider.onkeydown = event => {
  if (!Object.hasOwn(dividerKeys, event.key)) return;
  event.preventDefault();
  setShare(state.share + dividerKeys[event.key]);
};
divider.onkeyup = event => {
  if (Object.hasOwn(dividerKeys, event.key)) saveShare();
};

const frame = $("image-frame");
startPictures();
let drag;
frame.onpointerdown = event => {
  if (event.button !== 0 || event.target.closest("#scan-band")) return;
  drag = {x: event.clientX, y: event.clientY, left: $("scan").scrollLeft, top: $("scan").scrollTop, moved: false};
  frame.setPointerCapture(event.pointerId);
};
frame.onpointermove = event => {
  if (!drag) return;
  const dx = event.clientX - drag.x;
  const dy = event.clientY - drag.y;
  drag.moved ||= Math.hypot(dx, dy) > 5;
  if (drag.moved) {
    frame.classList.add("dragging");
    $("scan").scrollTo(drag.left - dx, drag.top - dy);
  }
};
frame.onpointerup = event => {
  if (!state.busy && drag && !drag.moved) scanWord(event.clientX, event.clientY);
  drag = null;
  frame.classList.remove("dragging");
};
frame.onpointercancel = () => {
  drag = null;
  frame.classList.remove("dragging");
};

async function poll() {
  try {
    tellUnsaved();
    if (!state.busy) {
      const epoch = state.epoch;
      const bookId = state.book?.id;
      const page = state.page;
      const events = await request("updates");
      const written = events.find(event => event.name === "export_progress");
      if (written) $("export-progress").value = written.percent;
      const progress = events.find(event => event.name === "import_progress");
      if (state.importing && progress) $("opening-book").textContent = t("openingFile", {pages: progress.count});
      if (events.some(event => event.name === "close_refused")) {
        status(unsavedEdit() ? "closeUnsaved" : "closeNow");  // closeNow: it was being saved when the window was closed
        if (unsavedEdit()) $("editor-input").focus({preventScroll: true});
      }
      state.dropped ||= events.some(event => event.name === "drop");
      if (state.dropped && state.epoch === epoch) {
        state.dropped = false;
        if (!$("welcome").hidden) chooseFile("drop");
      }
      if (bookId && state.book?.id === bookId) {
        let matched = false;
        for (const event of events) {
          if (event.name === "page") {
            state.dirtyCards.add(event.page);
            if (preparedPage?.view.page.id === event.page) preparedPage = null;
          }
          if (event.name === "progress") takeProgress(event);
          if (event.name === "laying") {
            state.laying = event.read < event.pages || !event.pages ? event : null;
            matched = !state.laying;
            drawReviewBanner();
          }
          if (event.name === "other_texts") {
            state.book.other_texts = [...(state.book.other_texts ?? []), ...event.pages];  // a page shown meanwhile may have added itself
            if (state.view) drawOtherText(state.view);
          }
          if (event.name === "late_texts") {
            state.book.late_texts = event.texts;
            drawLateText();
          }
          if (event.name === "review") {
            state.book.review = event;
            if (event.state === "laid") {  // now it is known how the file was cut to the images
              const view = await call("book_view");
              if (state.book?.id === view.id) state.book = view;
              state.refresh = true;  // the page may have been drawn just before
            }
            drawReviewBanner();
          }
          if (event.name === "over_cap") {
            if (!state.overCap.has(event.page)) state.overCap.set(event.page, new Set());
            state.overCap.get(event.page).add(event.reader);
          }
        }
        // The match changes when it is made again after the last page, and how many pages are read, with each of them.
        if (state.book.typed_match?.waits && (matched || events.some(event => event.name === "page"))) {
          const view = await call("book_view");
          if (state.book?.id === view.id) state.book = view;
          drawReviewBanner();
        }
        const index = state.book.pages.findIndex(item => item.id === state.page);
        const previous = state.book.pages[index - 1]?.id;
        state.refresh ||= events.some(event => event.name === "page" && (event.page === state.page || event.page === previous));
        state.bookRefresh ||= events.some(event => event.name === "page");
      }
      if (state.refresh && state.epoch === epoch) {
        const view = await call("page_view", page);
        if (state.epoch === epoch) {
          drawPage(view);
          state.refresh = false;
          if (state.startReview && state.book.review?.state === "laid") await act(startReview);
          endTypedLoading();
        }
      }
      // A reopened book initially has unknown counts. In comparison view fill them in small batches,
      // even when the page picker is closed. Visible pages still come first.
      const dirty = state.stripPages.filter(id => state.dirtyCards.has(id)).slice(0, 20);
      if (!dirty.length && differencesShown()) {
        for (const id of state.dirtyCards) {
          dirty.push(id);
          if (dirty.length === 5) break;
        }
      }
      if (state.book && dirty.length && state.epoch === epoch) {
        const rows = await request("page_summaries", dirty);
        if (state.epoch === epoch) {
          for (const row of rows) {
            const index = state.book.pages.findIndex(page => page.id === row.id);
            if (index >= 0) state.book.pages[index] = row;
          }
          for (const id of dirty) state.dirtyCards.delete(id);
          drawStrip();
          if (differencesShown()) drawDifferencePrimary();
        }
      }
      if ($("readers-dialog").open && state.bookRefresh && state.epoch === epoch && Date.now() - state.updatedAt > 1500) {
        const book = await call("book_view");
        if (state.epoch === epoch) {
          state.book = book;
          state.bookRefresh = false;
          state.updatedAt = Date.now();
          drawStrip();
          drawReaderStatus();
          if ($("readers-dialog").open) drawReaders();
        }
      }
    }
  } catch (error) {
    status(error.message);
  } finally {
    setTimeout(poll, 400);
  }
}

document.addEventListener("keydown", keyboard);
document.addEventListener("dragover", event => {
  if (event.dataTransfer.types.includes("Files")) event.preventDefault();
});
document.addEventListener("drop", event => event.preventDefault());
new ResizeObserver(scheduleFit).observe($("text"));
new ResizeObserver(fitSpread).observe($("split-preview"));
document.fonts.addEventListener("loadingdone", scheduleFit);  // the Hebrew font loads only when the first page is drawn
window.addEventListener("resize", () => {
  paintWordsOnScan();
  positionEditor(true);
  drawStrip();
});
translate();
setSize(state.size);
function checkForUpdate() {
  request("new_version").then(found => {
    if (!found || found.version === state.updateClosed) return;
    $("update-text").textContent = t("newVersion", found);
    state.updateShown = found.version;
    $("update-banner").hidden = false;
  }).catch(() => {});
}

async function setUpdates(choice) {
  state.updates = (await request("preference", "updates", choice)).updates;
  $("updates-ask").hidden = true;
  $("updates-toggle").hidden = false;
  $("settings-updates").checked = state.updates === "yes";
  if (state.updates === "yes") checkForUpdate();
  else $("update-banner").hidden = true;
}

async function showHistory() {
  const rows = await call("history");
  const when = session => new Date(session).toLocaleString(state.language === "he" ? "he-IL" : "en-GB",
    {dateStyle: "medium", timeStyle: "short"});
  $("history-table").tBodies[0].replaceChildren(...rows.map(row => {
    const tr = el("tr");
    for (const value of [when(row.session), row.pages, row.flagged, row.fixed, row.kept, row.unflagged]) tr.append(el("td", String(value)));
    return tr;
  }));
  $("history-table").hidden = !rows.length;
  $("history-empty").hidden = rows.length > 0;
  $("history-dialog").showModal();
}

async function ready() {
  await act(async () => {
    const settings = await request("preferences");
    state.language = settings.language === "en" ? "en" : "he";
    state.consent = settings.consent;
    translate();
    setFace(settings.text_face);
    setSize(settings.text_size);
    setShare(settings.scan_share);
    state.updates = settings.updates;
    state.reviewFile = settings.review_file;
    state.byPictures = settings.by_pictures;
    state.reviewList = settings.review_list;
    state.reviewSmall = settings.review_small;
    state.reviewNiqqud = settings.review_niqqud;
    $("updates-ask").hidden = state.updates !== "unasked";
    $("updates-toggle").hidden = state.updates === "unasked";
    if (state.updates === "yes") checkForUpdate();
    // The app can stay open for days. GitHub is still asked once a day at most (updates.check).
    setInterval(() => { if (state.updates === "yes") checkForUpdate(); }, 3600000);
    state.offerAfterSave = settings.offer_after_save || settings.reask_consent;
  });
  // The shared action guard must already be free when any library I/O begins.
  loadLibrary(window.previewOpen);
  refreshContribute();
  setInterval(refreshContribute, 60000);
  setTimeout(poll, 400);
}
if (window.pywebview?.api?.preferences) ready();
else window.addEventListener("pywebviewready", ready, {once: true});
