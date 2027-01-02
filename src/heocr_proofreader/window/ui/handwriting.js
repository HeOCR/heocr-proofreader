// Private alternatives live outside the editable words, search, undo stack and document.
globalThis.handwriting = (() => {
  const menu = $("hand-menu"), bar = $("hand-bar"), dialog = $("hand-dialog");
  const rows = $("hand-lines"), actions = $("hand-actions"), note = $("hand-status");
  let hand, generation = 0, checking = false;

  function start(info) {
    hand = info;
    generation++;
    checking = false;
    clearHints();
    menu.hidden = !hand;
    drawBar();
  }

  function ask(action, value = null) {
    return request("hand_reading", hand.key, action, value);
  }

  function control(key, work, primary = false) {
    return button(t(key), () => act(work), primary ? "primary" : "");
  }

  function clearHints() {
    for (const node of document.querySelectorAll(".hand-hint")) node.remove();
  }

  function drawBar() {
    bar.replaceChildren();
    bar.hidden = true;
    if (!hand) return;
    menu.querySelector("span").textContent = t(hand.mode === "new" ? "handBook" : "handLearn");
    const say = (key) => bar.append(el("span", t(key)));
    if (hand.saved) {
      const active = hand.mode === "active";
      say(hand.notice || (active ? "handOn" : "handOff"));
      bar.append(active ? control("handStandard", () => switchTo("standard")) : control("handUndo", () => switchTo("active")),
                 control("handForget", () => switchTo("forget")));
    } else if (hand.offer || hand.mode === "waiting") {
      if (hand.offer) bar.append(control("handLearn", review));
      else say("handWaiting");
      say("handPrivate");
      bar.append(control("handStandard", () => switchTo("dismiss")));
    } else if (hand.notice) say(hand.notice);
    bar.hidden = !bar.childElementCount;
  }

  async function switchTo(action) {
    generation++;
    clearHints();
    const result = await ask(action);
    hand = {key: hand.key, ...result};
    drawBar();
    if (hand.mode === "active" && !hand.notice) page(state.view);
  }

  menu.onclick = () => act(() => hand.mode === "new" ? switchTo("watch") : review());

  async function page(view) {
    if (!hand || hand.mode === "new") return;
    const ticket = ++generation;
    clearHints();
    if (hand.notice === "handReading") { hand.notice = null; drawBar(); }
    if (hand.mode === "waiting" && !checking) {
      const current = hand;
      checking = true;
      try {
        const result = await ask("check");
        if (current === hand && result.offer) {
          Object.assign(hand, result);
          drawBar();
        }
      } catch { /* The book may have closed. */ }
      finally {
        checking = false;
        if (current === hand && ticket !== generation && hand.mode === "waiting") page(state.view);
      }
    } else if (hand.mode === "active" && view?.text && view.page.state !== "done") {
      hand.notice = "handReading";
      drawBar();
      const result = await ask("hints", view.page.id).catch(() => ({notice: "handFailed"}));
      if (ticket !== generation || state.view !== view) return;
      hand.notice = result.notice;
      drawBar();
      const hints = new Map(result.hints?.map(item => [item.line, item.text]));
      for (const line of view.text.lines) {
        const text = hints.get(line.id);
        if (!text || line.tokens.some(token => token.by === "user" || token.review_source)) continue;
        if (text === line.tokens.map(token => token.text).filter(Boolean).join(" ")) continue;
        const hint = el("div", "", "hand-hint");
        hint.append(el("span", t("handPersonal")), " ", el("bdi", text));
        lineNode(line.id)?.closest(".line")?.append(hint);
      }
    }
  }

  function scan(item) {
    const image = el("img");
    image.alt = t("handImage");
    image.src = item.image;
    return image;
  }

  async function review() {
    const result = await ask("review");
    if (result.notice) { hand.notice = result.notice; drawBar(); return; }
    hand.offer = false;
    hand.mode = result.mode;
    drawBar();
    $("hand-instructions").textContent = t("handSelect");
    rows.replaceChildren();
    const compare = control("handCompare", () => preview(boxes.flatMap((box, i) => box.checked ? [i] : [])), true);
    const boxes = result.examples.map((item, i) => {
      const row = el("label", "", "hand-example");
      const check = el("input");
      check.type = "checkbox";
      check.onchange = count;
      const caption = el("span", t("handExample", {line: i + 1, page: item.number}));
      row.append(check, caption, scan(item), el("bdi", item.text));
      rows.append(row);
      return check;
    });
    function count() {
      const n = boxes.filter(box => box.checked).length;
      compare.disabled = n < 5;
      note.textContent = t("handCount", {n});
    }
    count();
    actions.replaceChildren(control("handContinue", discard), compare);
    dialog.showModal();
    rows.scrollTop = 0;
  }

  function reading(key, parts) {
    const cell = el("div");
    const text = el("bdi");
    for (const [part, changed] of parts) text.append(changed ? el("mark", part) : part);
    cell.append(el("span", t(key)), text);
    return cell;
  }

  async function preview(selected) {
    note.textContent = t("handWorking");
    for (const box of rows.querySelectorAll("input")) box.disabled = true;
    const result = await ask("compare", selected);
    for (const box of rows.querySelectorAll("input")) box.disabled = false;
    const messages = [];
    if (result.notice) messages.push(t(result.notice));
    if (result.same) messages.push(t("handSame"));
    if (result.few) messages.push(t("handFew"));
    if (result.worse?.length) messages.push(t("handWorse", {lines: result.worse.join(", ")}));
    if (result.doubtful?.length) messages.push(t("handDoubt", {lines: result.doubtful.join(", ")}));
    note.textContent = messages.join(" ");
    if (!result.comparisons) return;
    $("hand-instructions").textContent = t("handComparePage", {page: result.number});
    rows.replaceChildren();
    for (const item of result.comparisons) {
      const row = el("div", "", "hand-pair");
      row.append(scan(item), reading("handStandard", item.standard), reading("handPersonal", item.personal));
      rows.append(row);
    }
    rows.scrollTop = 0;
    const keep = control("handContinue", discard);
    actions.replaceChildren(keep, control("handUse", async () => {
      await switchTo("use");
      close();
    }, true));
    keep.focus();
  }

  function close() {
    dialog.close();
    rows.replaceChildren();
    actions.replaceChildren();
    note.textContent = "";
  }

  async function discard() {
    await ask("discard");
    close();
  }

  dialog.oncancel = event => { event.preventDefault(); act(discard); };
  return {start, page, drawBar};
})();
