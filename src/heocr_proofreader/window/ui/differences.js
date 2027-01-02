// Checking a typed file: beside the scan stands a list of the places where the file and what was read from the scan differ,
// each with its three answers. The whole text, as for any other book, is a click away (state.fullText).

function comparedPage() {
  return state.book?.review?.state === "laid" && Boolean(state.view?.text && state.view.compared);
}

function differencesShown() {
  return comparedPage() && !state.fullText;
}

// Letters and words come first, then spaces between lines and punctuation, and niqqud alone comes last.
const KINDS = ["letters", "gaps", "punctuation", "niqqud"];

function smallKind(token) {
  if (token.why === "gap" && token.mark) return "gaps";
  return token.difference ?? (token.why === "unclosed" ? "punctuation" : "letters");
}

// Words in a row that only the file has, or only the scan, are one difference with one answer (``imported.runs``), until the
// person asks for its words one by one. The words of the runs that were opened so, on this page:
let wordByWord = {page: null, words: new Set()};

function openedRun(ids) {
  if (ids.includes(state.otherWord?.id)) return true;  // one of them is being typed
  return wordByWord.page === state.page && ids.some(id => wordByWord.words.has(id));
}

function differences() {
  const found = eachDifference(), at = new Map(found.map(difference => [difference.token.id, difference]));
  const inside = new Set();
  for (const ids of state.view?.runs ?? []) {
    const first = at.get(ids[0]);
    if (!first || openedRun(ids)) continue;
    const words = new Set(ids);
    first.run = lines().flatMap((line, index) => line.tokens.filter(token => words.has(token.id))
      .map(token => ({token, line, number: index + 1})));
    for (const id of ids.slice(1)) inside.add(id);
  }
  return found.filter(({token}) => !inside.has(token.id));
}

// The difference a word belongs to: its own, or that of its run.
function differenceOf(id, found = differences()) {
  return found.find(({token, run}) => token.id === id || run?.some(word => word.token.id === id));
}

function showWordByWord(ids, on) {
  if (keepUnsavedEdit()) return;
  if (wordByWord.page !== state.page) wordByWord = {page: state.page, words: new Set()};
  for (const id of ids) on ? wordByWord.words.add(id) : wordByWord.words.delete(id);
  selectDifference(ids[0]);
}

// The page's differences, word by word: those still open, and those a person answered (here, or once for the whole book). Each kind is in
// reading order.
function eachDifference() {
  const open = new Map((state.view?.review?.places ?? []).map(place => [place.token, place.kind]));
  const hidden = new Set(state.view?.in_picture ?? []);
  return lines().flatMap((line, index) => hidden.has(line.id) ? [] : line.tokens.flatMap(token => {
    const typed = token.choices?.[0]?.readers?.[0] === "transcript" ? token.choices[0] : null;
    const read = typed ? token.choices[1] ?? null : null;
    const answered = !open.has(token.id) && read && !settledEmpty(token)
      && (token.by === "user" && token.settled_by === "word" || Boolean(token.review_source));
    return open.has(token.id) || answered || token.id === state.otherWord?.id  // a word being typed keeps its place
      ? [{token, line, number: index + 1, open: open.has(token.id), kind: open.get(token.id), typed, read}] : [];
  })).sort((a, b) => KINDS.indexOf(smallKind(a.token)) - KINDS.indexOf(smallKind(b.token)));
}

// The places of a kind that is not listed now.
function notListed(kind) {
  // Of the lines: ``tokens()`` leaves out a mark that only the scan has once it isn't marked.
  const inRun = new Set((state.view.runs ?? []).flat());  // a dash between two words of a run is listed with them
  return lines().flatMap(line => line.tokens).filter(token => !inRun.has(token.id) && token.why === "transcription_small" && !token.mark && token.by !== "user" && token.difference === kind).length;
}

function kindShown(kind) {
  if (kind === "punctuation") return state.reviewSmall !== "hide";
  if (state.view.keep_unpointed) return false;
  return state.reviewNiqqud === "show" || state.reviewNiqqud === "auto" && Boolean(state.view.pointed);
}

async function toggleBookPoints() {
  if (keepUnsavedEdit()) return;
  await saveVisits(takeVisits());
  await request("remember", state.book.id, state.page, state.selected, Boolean(state.copyExplained), !state.view.keep_unpointed);
  // Discard any prepared page and refill the counts in the usual small batches.
  state.book = {...state.book, pages: state.book.pages.map(page => ({...page, counted: false}))};
  state.dirtyCards = new Set(state.book.pages.map(page => page.id));
  state.track.clear();
  drawPage(await call("page_view", state.page, true));
  startDifferences(state.selected);
  $("toggle-book-points").focus();
}

// The choice is for every page. Where "by the page" gives what the person asks for, niqqud goes back to that.
async function toggleKind(kind) {
  if (kind === "niqqud" && state.view.keep_unpointed) return toggleBookPoints();
  if (keepUnsavedEdit()) return;
  const shown = kindShown(kind), pointed = Boolean(state.view.pointed);
  const [name, value] = kind === "punctuation" ? ["review_small", shown ? "hide" : "after"]
    : ["review_niqqud", shown === pointed ? shown ? "hide" : "show" : "auto"];
  const settings = await request("preference", name, value);
  state.reviewSmall = settings.review_small;
  state.reviewNiqqud = settings.review_niqqud;
  drawDifferences();
}

function drawKinds(found) {
  const count = kind => found.filter(({token}) => smallKind(token) === kind).length;
  const letters = el("span", t("diffKindLetters", {count: count("letters")}), "difference-kind");
  const active = document.activeElement?.dataset?.kind;
  const gaps = count("gaps") ? [el("span", t("diffKindGaps", {count: count("gaps")}), "difference-kind")] : [];
  $("differences-kinds").replaceChildren(letters, ...gaps, ...["punctuation", "niqqud"].map(kind => {
    const shown = kindShown(kind);
    const control = button(t(kind === "niqqud" ? "diffKindNiqqud" : "diffKindPunctuation", {count: count(kind) + notListed(kind)}),
                           () => act(() => toggleKind(kind)), "difference-kind");
    control.dataset.kind = kind;
    const partial = kind === "niqqud" && state.view.keep_unpointed && found.some(d => d.open && smallKind(d.token) === kind);
    control.setAttribute("aria-pressed", partial ? "mixed" : String(shown));
    control.title = t(shown ? "diffKindHide" : "diffKindShow");
    if (!partial) control.prepend(icon(shown ? "check" : "close"));
    return control;
  }));
  if (active) $("differences-kinds").querySelector(`[data-kind="${active}"]`)?.focus();
  const niqqud = notListed("niqqud"), punctuation = notListed("punctuation");
  const keep = state.view.keep_unpointed;
  $("book-points").hidden = !state.view.unpointed_offer || state.reviewNiqqud === "hide";
  $("book-points").querySelector("span").textContent = t(keep ? "pointsKept" : "pointsOffer", {count: niqqud});
  $("toggle-book-points").textContent = t(keep ? "pointsRestore" : "pointsKeep");
  $("toggle-book-points").onclick = () => act(toggleBookPoints);
  const notes = [];
  if (niqqud && !keep) {
    notes.push(t(state.reviewNiqqud === "auto" ? niqqud === 1 ? "diffNiqqudOff1" : "diffNiqqudOff" : "diffNiqqudHidden", {count: niqqud}));
  }
  if (punctuation) notes.push(t("diffPunctuationHidden", {count: punctuation}));
  $("differences-hidden").textContent = notes.join(" ");
  $("differences-hidden").hidden = !notes.length;
}

function nextDifferenceAfter(id) {
  const found = differences(), at = found.findIndex(({token}) => token.id === id);
  const open = ({open, token}) => open && token.id !== id;
  return found.slice(at + 1).find(open) ?? found.find(open);
}

// The word itself, cut from the scan: single points are too small to compare from across the window.
function wordPicture(token) {
  if (!token.box) return null;
  const picture = el("div", "", "difference-picture");
  picture.setAttribute("role", "img");
  picture.setAttribute("aria-label", t("diffPicture"));
  picture.dataset.box = JSON.stringify(token.box);
  return picture;
}

function paintWordPictures() {
  const image = $("image"), width = image.naturalWidth, height = image.naturalHeight;
  for (const picture of $("differences-list").querySelectorAll(".difference-picture")) {
    picture.hidden = !width;
    if (!width) continue;
    const [x0, y0, x1, y1] = JSON.parse(picture.dataset.box);
    const tall = (y1 - y0) * height, pad = tall * .18;  // points stand above and below the letters
    const scale = 64 / (tall + 2 * pad);
    const cut = el("img");
    cut.src = image.src;
    cut.alt = "";
    cut.style.width = `${width * scale}px`;
    cut.style.left = `${-(x0 * width - pad) * scale}px`;
    cut.style.top = `${-(y0 * height - pad) * scale}px`;
    picture.style.width = `${((x1 - x0) * width + 2 * pad) * scale}px`;
    picture.replaceChildren(cut);
  }
}

// A newer typed file has another word than the one a person settled here: its two sides are the file and their word.
function settledBefore(token) {
  return Boolean(token.choices?.[1]?.readers?.includes("settled"));
}

function differenceKind({token, kind, typed, read}) {
  if (kind === "unread_line") return "unread_line";
  if (token.why === "gap" && token.mark) return "gap";
  if (settledBefore(token)) return "diffChangedInFile";
  if (!typed || !read) return token.why || "strong";
  if (!typed.text) return "diffNotTyped";
  if (!read.text) return token.why === "transcription_moved" ? token.why : "diffNotRead";
  if (token.difference) return token.difference === "niqqud" ? "diffNiqqud" : "diffPunctuation";
  const changed = [differenceFlags(typed.text, read.text), differenceFlags(read.text, typed.text)]
    .map(parts => parts.filter(([, other]) => other).length);
  return Math.max(...changed) <= 1 ? "diffLetter" : "diffWord";
}

function differenceAnswer({token, open, typed, read}) {
  if (open) return "";
  return token.text === read?.text ? "read" : token.text === typed?.text ? "typed" : "other";
}

const NEAR = 4;  // words shown on each side of a difference

function differenceContext(token, approximate) {
  // If a line was missed, its OCR fragments can stand beside the same
  // words in the typed file. Show the typed context just once.
  const words = tokens().filter(word => word.id === token.id ||
    (word.text && (!approximate || word.by === "user" || word.choices?.[0]?.readers?.[0] === "transcript")));
  const at = words.findIndex(word => word.id === token.id);
  const row = el("p", "", "difference-context");
  row.dir = "rtl";
  const near = (from, to) => words.slice(Math.max(0, from), to).map(word => word.text).join(" ");
  const before = near(at - NEAR, at), after = near(at + 1, at + 1 + NEAR);
  row.append(at > NEAR ? "… " : "", before, before ? " " : "", bidiText(el("mark"), token.text || "□"),
             after ? " " : "", after, at + 1 + NEAR < words.length ? " …" : "");
  return row;
}

// Frame the whole passage on a single baseline. On several lines, point to its start.
function moveBox(id) {
  const move = state.view?.moves?.[id];
  if (!move) return null;
  const boxes = move.typed.map(key => tokenById(key)?.box);
  if (boxes.some(box => !box) || Math.max(...boxes.map(b => b[1])) >= Math.min(...boxes.map(b => b[3]))) return null;
  return [Math.min(...boxes.map(b => b[0])), Math.min(...boxes.map(b => b[1])),
          Math.max(...boxes.map(b => b[2])), Math.max(...boxes.map(b => b[3]))];
}

// The two original orders, including the empty scan slots left by a move.
// A line number on the overlaid draft alone would describe neither position.
function moveContext(ids, fromFile) {
  const words = lines().filter(line => !state.view.in_picture?.includes(line.id)).flatMap(line => line.tokens)
    .filter(word => word.choices?.[0]?.readers?.[0] === "transcript")
    .map(word => ({id: word.id, text: (fromFile ? word.choices[0] : word.choices[1] ?? word.choices[0]).text}))
    .filter(word => word.text);
  const first = words.findIndex(word => word.id === ids[0]);
  const end = words.findIndex(word => word.id === ids.at(-1)) + 1;
  const row = el("p", "", "difference-context");
  row.dir = "rtl";
  const part = (a, b) => words.slice(Math.max(a, 0), b).map(word => word.text).join(" ");
  const label = el("div", t(fromFile ? "diffTyped" : "diffReaderOrder"), "difference-head");
  row.append(first > NEAR ? "… " : "", part(first - NEAR, first), " ",
             bidiText(el("mark"), part(first, end)), " ", part(end, end + NEAR), end + NEAR < words.length ? " …" : "");
  return [label, row];
}

function differenceFact(label, text, other) {
  const fact = el("span", "", "difference-fact");
  const value = el("bdi", text ? "" : "—");
  value.dir = textDir(text);
  if (text) for (const [part, changed] of differenceFlags(text, other ?? "")) {
    value.append(changed && other ? el("span", part, "difference") : part);
  }
  fact.append(`${t(label)}: `, value);
  return fact;
}

// The labels describe the exact edit, including an empty reading on either side.
// Isolate the word so punctuation and mixed scripts stay inside the quotes.
function differenceChoices(typed, read) {
  const word = text => `\u2068${text}\u2069`;
  return [
    read ? t(typed ? "diffReplace" : "diffInsert", {word: word(read)}) : t("diffDelete", {word: word(typed)}),
    typed ? t("diffKeep", {word: word(typed)}) : t("diffDoNotAdd"),
  ];
}

function answerButton(key, label, answer, handler) {
  const control = button(label, () => act(handler), "difference-answer");
  control.append(el("kbd", key));
  control.dataset.answer = key;
  control.setAttribute("aria-keyshortcuts", key);
  control.setAttribute("aria-pressed", String(answer));
  return control;
}

function otherWordForm(id, unread) {
  const form = el("form", "", "difference-other");
  const field = el("input");
  field.type = "text";
  field.id = "difference-input";
  field.value = state.otherWord.value;
  field.dir = textDir(field.value);
  field.autocomplete = "off";
  field.spellcheck = false;
  field.setAttribute("aria-label", t(unread ? "lineText" : "wordText"));
  field.oninput = () => {
    state.otherWord.value = field.value;
    field.dir = textDir(field.value);
    tellUnsaved();
  };
  form.onkeydown = event => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    closeOtherWord();
    drawDifferences();
    focusDifference();
  };
  const save = el("button", t("save"), "primary");
  save.type = "submit";
  form.onsubmit = event => {
    event.preventDefault();
    const text = field.value.trim();
    if (text) act(() => answerDifference(id, unread ? {do: "line", line: unread, text, was: ""} : {do: "type", token: id, text}));
  };
  form.append(field, save);
  return form;
}

function openOtherWord(id, text) {
  state.otherWord = {id, value: text, was: text};
  drawDifferences();
  $("differences").querySelector("#difference-input")?.select();
}

function closeOtherWord() {
  state.otherWord = null;
  tellUnsaved();
}

function otherWordUnsaved() {
  return Boolean(state.otherWord) && state.otherWord.value !== state.otherWord.was;
}

// The page was read again while a word was being typed, and its place is gone: what was typed stays until the person closes it.
function goneWordCard() {
  const card = el("li", "", "difference-card current");
  card.dataset.difference = state.otherWord.id;
  card.tabIndex = -1;
  const close = () => {
    closeOtherWord();
    drawDifferences();
    focusDifference();
  };
  const message = el("p", t("typedWordGone"), "difference-head");
  message.setAttribute("role", "alert");
  const row = el("div", "", "difference-other");
  const field = el("input");
  field.type = "text";
  field.id = "difference-input";
  field.value = state.otherWord.value;
  field.dir = textDir(field.value);
  field.setAttribute("aria-label", t("wordText"));
  field.oninput = () => {
    state.otherWord.value = field.value;
    tellUnsaved();
  };
  field.onkeydown = event => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    close();
  };
  row.append(field, button(t("typedWordClose"), close));
  card.append(message, row);
  return card;
}

const SHOWN = 24;  // words of a run that the list shows in full

function runContext(run) {
  const first = run[0].token, last = run.at(-1).token, all = lines().flatMap(line => line.tokens);
  const near = (from, to) => all.slice(from, to).filter(word => word.text).map(word => word.text);
  const before = near(0, all.indexOf(first)), after = near(all.indexOf(last) + 1);
  const words = run.map(({token}) => token.choices[0].text || token.choices[1].text);
  const text = words.length > SHOWN ? `${words.slice(0, SHOWN - 6).join(" ")} … ${words.slice(-5).join(" ")}` : words.join(" ");
  const row = el("p", "", "difference-context");
  row.dir = "rtl";
  row.append(before.length > NEAR ? "… " : "", before.slice(-NEAR).join(" "), before.length ? " " : "", bidiText(el("mark"), text),
             after.length ? " " : "", after.slice(0, NEAR).join(" "), after.length > NEAR ? " …" : "");
  return row;
}

function runCard(difference, index) {
  const {token, number, open, run, typed} = difference;
  const id = token.id, given = differenceAnswer(difference), last = run.at(-1).number;
  const count = run.filter(word => /[\p{L}\p{N}]/u.test(word.token.choices.map(choice => choice.text).join(""))).length;
  const card = el("li", "", "difference-card");
  card.dataset.difference = id;
  card.tabIndex = id === state.selected || !state.selected && !index ? 0 : -1;
  card.classList.toggle("answered", !open);
  card.classList.toggle("current", id === state.selected);
  if (id === state.selected) card.setAttribute("aria-current", "true");
  const place = last === number ? t("line", {number}) : t("diffRunLines", {first: number, last});
  const head = el("p", `${index + 1} · ${typed.text ? "" : `${place} · `}${t(typed.text ? "diffRunNotRead" : "diffRunNotTyped", {count})}`, "difference-head");
  if (!open) {
    const said = el("span", t(given === "read" ? "diffAnswerRead" : "diffAnswerTyped"), "difference-said");
    said.prepend(icon("check"));
    head.append(said);
  }
  const answers = el("div", "", "difference-answers");
  const take = side => () => answerDifference(id, {do: "choose_run", tokens: run.map(word => word.token.id),
                                                   texts: run.map(word => word.token.choices[side].text)});
  answers.append(answerButton("1", t(typed.text ? "diffRunDelete" : "diffRunInsert", {count}), given === "read", take(1)),
                 answerButton("2", t(typed.text ? "diffRunKeep" : "diffDoNotAdd"), given === "typed", take(0)),
                 answerButton("3", t("diffRunWords"), false, () => showWordByWord(run.map(word => word.token.id), true)));
  const row = el("div", "", "difference-row");
  row.append(answers);
  card.append(head, runContext(run), row);
  card.onclick = event => {
    if (event.target.closest("button") || state.busy || window.getSelection()?.toString()) return;
    if (id !== state.selected && keepUnsavedEdit()) return;
    selectDifference(id);
  };
  return card;
}

function differenceCard(difference, index) {
  if (difference.run) return runCard(difference, index);
  const {token, line, number, open, kind, typed, read} = difference;
  const id = token.id, given = differenceAnswer(difference), unread = kind === "unread_line";
  const card = el("li", "", "difference-card");
  card.dataset.difference = id;
  card.tabIndex = id === state.selected || !state.selected && !index ? 0 : -1;
  card.classList.toggle("answered", !open);
  card.classList.toggle("current", id === state.selected);
  if (id === state.selected) card.setAttribute("aria-current", "true");
  const label = differenceKind(difference);
  const approximate = label === "diffNotRead";
  const move = state.view.moves?.[id];
  const location = move ? t("diffCheckOrder") : approximate ? t(label) : `${t("line", {number})} · ${t(label)}`;
  const head = el("p", `${index + 1} · ${location}`, "difference-head");
  if (!open && read) {
    const said = el("span", t({read: settledBefore(token) ? "diffAnswerSettled" : token.difference === "niqqud" ? "diffAnswerNiqqud" : "diffAnswerRead", typed: "diffAnswerTyped", other: "diffAnswerOther"}[given]), "difference-said");
    said.prepend(icon("check"));
    head.append(said);
  }
  card.append(head);
  if (move) card.append(...moveContext(move.typed, true), ...moveContext(move.read, false));
  else card.append(differenceContext(token, approximate || unread));
  const row = el("div", "", "difference-row");
  const facts = el("div", "", "difference-facts");
  // Read elsewhere on the page: to take the scan's side here would only remove the word.
  const moved = token.why === "transcription_moved", gap = label === "gap";
  if (typed && read && !moved && !gap) facts.append(differenceFact("diffTyped", typed.text, read.text), differenceFact(settledBefore(token) ? "diffSettled" : "diffRead", read.text, typed.text));
  const niqqud = token.difference === "niqqud", picture = niqqud && wordPicture(token);
  if (picture) row.append(picture);
  const answers = el("div", "", "difference-answers");
  const [replace, keep] = differenceChoices(typed?.text ?? token.text, read?.text);
  if (typed && read && !moved && !gap) {
    answers.append(answerButton("1", replace, given === "read",
                                () => answerDifference(id, {do: "choose", token: id, choice_text: read.text})));
  }
  if (gap) answers.append(answerButton("2", t("diffGapSeen"), false, () => answerDifference(id, {do: "confirm", token: id})));
  else answers.append(unread
    ? answerButton("2", t("diffSkipLine"), false, () => answerDifference(id, {do: "remove", token: id}))
    : answerButton("2", move ? t("diffKeepOrder") : keep, given === "typed", () => answerDifference(id, typed && read
      ? {do: "choose", token: id, choice_text: typed.text} : {do: "confirm", token: id})));
  if (!gap) answers.append(answerButton("3", t(move ? "diffEditFirst" : "diffTakeOther"), given === "other", () => {
    state.selected = id;
    openOtherWord(id, token.text);
  }));
  row.append(facts, answers);
  card.append(row);
  const words = state.view.runs?.find(ids => ids[0] === id);
  if (words) answers.append(button(t("diffRunTogether"), () => act(() => showWordByWord(words, false)), "quiet-button"));
  if (state.otherWord?.id === id) card.append(otherWordForm(id, unread && line.id));
  card.onclick = event => {
    if (event.target.closest("button, input") || state.busy || window.getSelection()?.toString()) return;
    if (id !== state.selected && keepUnsavedEdit()) return;
    selectDifference(id);
  };
  return card;
}

// Drawn again after each answer, and when a page is read again: what was being typed, and the place in the list, stay.
function drawDifferences() {
  const shown = differencesShown();
  if (document.body.classList.contains("differences-only") !== shown) {
    document.body.classList.toggle("differences-only", shown);
    drawReviewBanner();
  }
  $("text").hidden = shown;
  $("differences").hidden = !shown;
  if (!shown) $("copy-hint").hidden = true;
  $("show-differences").hidden = shown || !comparedPage();
  if (!shown) return;
  $("load-typed-again").hidden = !state.book.typed_file;
  $("load-typed-again").disabled = Boolean(state.laying);
  const found = differences();
  if (state.otherWord) {
    state.otherWord.gone = !found.some(({token}) => token.id === state.otherWord.id);
    if (state.otherWord.gone && !otherWordUnsaved()) closeOtherWord();
  }
  const active = document.activeElement;
  const list = $("differences-list");
  const inList = list.contains(active);
  const card = inList ? active.closest("[data-difference]")?.dataset.difference : null;
  const answer = active?.dataset?.answer, typing = active?.id === "difference-input";
  const from = typing ? active.selectionStart : 0, to = typing ? active.selectionEnd : 0;
  const open = found.filter(difference => difference.open).length;
  $("differences-title").textContent = t(found.length === 1 ? "diffTitle1" : found.length ? "diffTitle" : "diffTitleNone", {count: found.length});
  $("differences-none").hidden = open > 0;
  $("differences-none").textContent = t(state.view.page.state === "done" ? "pageIsDone" :
    notListed("niqqud") + notListed("punctuation") ? found.length ? "diffAllListed" : "diffOthersNone"
    : found.length ? "diffAllHere" : "diffComparedOnly");
  drawKinds(found);
  list.replaceChildren(...(state.otherWord?.gone ? [goneWordCard()] : []), ...found.map(differenceCard));
  paintWordPictures();
  if (!inList) return;
  const again = [...list.children].find(row => row.dataset.difference === card);
  const target = typing ? again?.querySelector("#difference-input") : answer ? again?.querySelector(`[data-answer="${answer}"]`) : again;
  (target ?? again ?? $("differences")).focus({preventScroll: true});
  if (typing && target) target.setSelectionRange(from, to);
}

function drawDifferencePrimary() {
  const {left, pending, skipped} = comparisonCounts(state.book.pages);
  const open = differences().some(difference => difference.open);
  const more = open || differencesElsewhere();
  const marks = $("marks");
  marks.textContent = t(pending ? "diffCounting" : left ? "bookDiffLeft" : skipped ? "notCompared" : "diffBookChecked",
                        {n: left || skipped});
  marks.classList.toggle("review-complete", !more && !skipped);
  $("next").hidden = false;
  $("next").classList.add("primary");
  $("next-label").textContent = t(more ? "diffNext" : state.book.typed_file ? "saveCopy" : "exportDocument");
  $("done").classList.remove("primary");
  $("done").querySelector("kbd").hidden = true;
}

// A page that was not counted yet may have some.
function differencesElsewhere() {
  return state.book.pages.some(page => page.id !== state.page && (page.counted === false || page.strong + page.soft > 0));
}

// Nothing is left to answer on this page of a typed file, and no person said that they read it.
function comparedOnly(page) {
  return Boolean(state.book.review && page.compared && !page.strong && !page.soft && ["ready", "open"].includes(page.state));
}

function focusDifference() {
  const card = [...$("differences-list").children].find(row => row.dataset.difference === state.selected);
  (card ?? $("differences")).focus({preventScroll: true});
  card?.scrollIntoView({block: "nearest"});
}

function selectDifference(id, remember = true) {
  const chosen = differenceOf(id);
  if (!chosen) return;
  id = chosen.token.id;
  closeEditor(false);
  if (state.otherWord && state.otherWord.id !== id) closeOtherWord();
  state.selected = id;
  drawDifferences();
  paintSelection();
  focusDifference();
  markScan(true);
  for (const word of chosen.run ?? [chosen]) reportLooked(word.token.id);
  if (remember) rememberPosition();
}

// The page was opened: at the place asked for, or at its first open difference.
function startDifferences(selected) {
  const found = differences();
  const start = differenceOf(selected, found) ?? found.find(({open}) => open);
  state.selected = null;
  if (start) selectDifference(start.token.id);
  else {
    drawDifferences();
    paintSelection();
    rememberPosition();
  }
}

async function answerDifference(id, change) {
  const before = state.book.typed_file && differences().find(({token}) => token.id === id);
  const original = before?.typed?.text ?? before?.token?.text;
  state.selected = id;
  try {
    await (["choose", "type", "confirm"].includes(change.do) ? changeWord(change) : changeText(change));
  } catch (error) {
    if (error.message !== "stale_choice") throw error;
    drawPage(await call("page_view", state.page));
    status("stale_choice");
    return;
  }
  if (before) {
    const answer = change.do === "choose" ? change.choice_text : change.text;
    const fixed = before.run ? before.run.some(({token}, n) => change.texts[n] !== token.choices[0].text)
      : typeof answer === "string" && answer !== original;
    const firstFix = !state.copyExplained && fixed;
    const last = before.open && !differences().some(item => item.open) && !differencesElsewhere();
    $("copy-hint").hidden = !(firstFix || last);
    if (firstFix || last) state.copyExplained = true;
  }
  if (state.otherWord) closeOtherWord();
  const next = nextDifferenceAfter(id);
  if (next) {
    selectDifference(next.token.id);
    return;
  }
  drawDifferences();
  paintSelection();
  rememberPosition();
  $("next").focus();
}

async function nextDifference() {
  const open = differences().filter(difference => difference.open);
  if (open.length) {
    selectDifference((nextDifferenceAfter(state.selected) ?? open[0]).token.id);
    return;
  }
  if (!differencesElsewhere()) {
    await showExport();
    return;
  }
  const pages = state.book.pages, here = pages.findIndex(page => page.id === state.page);
  let found = here + 1 < pages.length ? await call("next_place", pages[here + 1].id) : null;
  if (!found && here > 0) {
    found = await call("next_place", pages[0].id);
    if (found && pages.findIndex(page => page.id === found.page) >= here) found = null;
  }
  if (found) {
    await showPage(found.page);
    return;
  }
  state.book = await call("book_view");  // the last ones were answered by an answer given on another page
  drawStrip();
  drawPrimary();
  status("diffAllDone");
}

function stepDifference(direction) {
  const found = differences();
  const target = found[found.findIndex(({token}) => token.id === state.selected) + direction];
  if (target && !keepUnsavedEdit()) selectDifference(target.token.id);
}

// 1, 2 and 3 answer, Enter goes on without an answer, the arrows move in the list. True: the key was one of these.
function differenceKey(event) {
  const node = event.target, list = $("differences");
  if (event.altKey || event.ctrlKey || event.metaKey || !list.contains(node) && node !== document.body) return false;
  const card = [...$("differences-list").children].find(row => row.dataset.difference === state.selected);
  const answer = /^[1-3]$/.test(event.key) && card?.querySelector(`[data-answer="${event.key}"]`);
  if (answer) answer.click();
  else if (event.key === "ArrowDown" || event.key === "ArrowUp") stepDifference(event.key === "ArrowDown" ? 1 : -1);
  else if (event.key === "Enter" && !node.closest("button")) {
    if (!keepUnsavedEdit()) act(nextDifference);
  } else return false;
  event.preventDefault();
  return true;
}

function showFullText(full) {
  if (keepUnsavedEdit()) return;
  closeEditor(false);
  state.fullText = full;
  const selected = state.selected;
  drawDifferences();
  if (differencesShown()) startDifferences(selected);
  else {
    paintSelection();
    scheduleFit();
    wordNode(selected)?.scrollIntoView({block: "center"});
    focusText();
  }
}

function focusText() {
  if (differencesShown()) focusDifference();
  else $("text").focus();
}
