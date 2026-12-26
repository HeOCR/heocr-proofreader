// Pictures marked by hand on the scan. While the mode is on, a layer covers the scan: a drag draws a box, a box can be moved,
// sized and taken away. The boxes that the export finds by itself are shown too, dashed, until the proofreader says otherwise.
const pictures = {on: false, found: [], asked: null, drag: null, keyed: null, timer: 0};
const PICTURE_STEP = .005;

const ownPictures = () => (state.view?.text?.pictures ?? []).filter(picture => picture.kind === "picture");
const canMarkPictures = () => Boolean(state.view?.text || state.view?.blank);

function setPictureMode(on) {
  if (on && (!canMarkPictures() || keepUnsavedEdit())) return;
  if (on) closeEditor(false);
  pictures.on = on;
  pictures.drag = pictures.keyed = pictures.asked = null;
  pictures.found = [];
  drawPictures();
}

function drawPictures() {
  const toggle = $("mark-pictures");
  toggle.disabled = !canMarkPictures();
  if (toggle.disabled) pictures.on = false;
  toggle.setAttribute("aria-pressed", String(pictures.on));
  $("picture-bar").hidden = $("picture-layer").hidden = !pictures.on;
  if (!pictures.on) return $("picture-layer").replaceChildren();
  const now = `${state.page} ${state.view.text?.revision ?? 0}`;
  if (pictures.asked !== now) {
    if (pictures.asked?.split(" ")[0] !== state.page) pictures.found = [];
    pictures.asked = now;
    call("found_pictures", state.page).then(found => {
      if (!pictures.on || pictures.asked !== now) return;
      pictures.found = found;
      if (!pictures.drag && !pictures.keyed) paintPictures();
    }).catch(error => status(error.message));
  }
  paintPictures();
}

function paintPictures(focus = document.activeElement?.closest?.(".picture")?.dataset.key) {
  if (!pictures.on) return;
  const own = ownPictures().map(picture => pictureNode(picture.id, picture.box, t("pictureMarked"), "own"));
  const found = pictures.found.map(({box, table}) => pictureNode(box.join(), box, t(table ? "tableFound" : "pictureFound"), "found"));
  $("picture-layer").replaceChildren(...own, ...found);
  if (focus) [...own, ...found].find(node => node.dataset.key === focus)?.focus({preventScroll: true});
}

function pictureNode(key, box, label, kind) {
  const node = el("div", "", `picture ${kind}`);
  node.dataset.key = key;
  node.box = box;
  node.tabIndex = 0;
  node.setAttribute("role", "group");
  node.setAttribute("aria-label", `${label}. ${t("pictureKeys")}`);
  const remove = button("×", () => removePicture(node), "picture-remove");
  remove.title = t("notPicture");
  remove.setAttribute("aria-label", t("notPicture"));
  node.append(el("span", label, "picture-tag"), remove);
  for (const corner of ["top-left", "top-right", "bottom-left", "bottom-right"]) node.append(el("i", "", `handle ${corner}`));
  placePicture(node, box);
  return node;
}

function placePicture(node, box) {
  const [x0, y0, x1, y1] = node.box = box;
  Object.assign(node.style, {left: `${100 * x0}%`, top: `${100 * y0}%`, width: `${100 * (x1 - x0)}%`, height: `${100 * (y1 - y0)}%`});
}

function savePicture(node) {
  const own = node.classList.contains("own");
  const known = new Set(ownPictures().map(picture => picture.id));
  const change = {do: "picture", box: node.box};
  if (own) change.picture = node.dataset.key;
  else if (node.was) change.instead = node.was;
  act(async () => {
    await changeText(change);
    paintPictures(own ? node.dataset.key : ownPictures().find(picture => !known.has(picture.id))?.id);
  }).finally(() => paintPictures());
}

function removePicture(node) {
  const own = node.classList.contains("own");
  act(async () => {
    await changeText({do: "no_picture", ...(own ? {picture: node.dataset.key} : {box: node.box})});
    pictures.found = pictures.found.filter(({box}) => box.join() !== node.dataset.key);
    paintPictures();
    $("picture-layer").focus({preventScroll: true});
    status("pictureRemoved");
  });
}

function addPicture() {
  // For the keyboard: a box in the middle of what is seen of the scan, to be moved with the arrows.
  const frame = $("image-frame").getBoundingClientRect(), seen = $("scan").getBoundingClientRect();
  const middle = Math.min(.85, Math.max(.15, ((seen.top + seen.bottom) / 2 - frame.top) / frame.height));
  savePicture(pictureNode("new", [.3, middle - .1, .7, middle + .1], "", "drawn"));
}

function movedPicture(box, dx, dy, part) {
  let [x0, y0, x1, y1] = box;
  const between = (value, low, high) => Math.min(high, Math.max(low, value));
  if (part === "move") {
    dx = between(dx, -x0, 1 - x1);
    dy = between(dy, -y0, 1 - y1);
    return [x0 + dx, y0 + dy, x1 + dx, y1 + dy];
  }
  if (part.includes("left")) x0 = between(x0 + dx, 0, x1 - .02);
  if (part.includes("right")) x1 = between(x1 + dx, x0 + .02, 1);
  if (part.includes("top")) y0 = between(y0 + dy, 0, y1 - .02);
  if (part.includes("bottom")) y1 = between(y1 + dy, y0 + .02, 1);
  return [x0, y0, x1, y1];
}

function startPictures() {
  const layer = $("picture-layer");
  const at = event => {
    const rect = layer.getBoundingClientRect();
    return [(event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height].map(v => Math.min(1, Math.max(0, v)));
  };
  layer.onpointerdown = event => {
    event.stopPropagation();  // the scan under it is not dragged
    if (event.button !== 0 || state.busy || pictures.drag || event.target.closest(".picture-remove")) return;
    const node = event.target.closest(".picture");
    const part = event.target.closest(".handle")?.classList[1] ?? "move";
    pictures.drag = {node, part, from: at(event), box: node?.box, x: event.clientX, y: event.clientY, moved: false};
    layer.setPointerCapture(event.pointerId);
  };
  layer.onpointermove = event => {
    const drag = pictures.drag;
    if (!drag) return;
    drag.moved ||= Math.hypot(event.clientX - drag.x, event.clientY - drag.y) > 5;
    if (!drag.moved) return;
    const [x, y] = at(event), [fx, fy] = drag.from;
    if (drag.box) return placePicture(drag.node, movedPicture(drag.box, x - fx, y - fy, drag.part));
    if (!drag.node) layer.append(drag.node = pictureNode("new", [fx, fy, fx, fy], t("pictureMarked"), "drawn"));
    placePicture(drag.node, [Math.min(x, fx), Math.min(y, fy), Math.max(x, fx), Math.max(y, fy)]);
  };
  layer.onpointerup = () => {
    const {node, box, moved} = pictures.drag ?? {};
    pictures.drag = null;
    if (!moved) return (node ?? layer).focus({preventScroll: true});
    const [x0, y0, x1, y1] = node.box;
    if (x1 - x0 < .02 || y1 - y0 < .02) return paintPictures();  // a slip of the hand
    if (box) node.was = box;
    savePicture(node);
  };
  layer.onpointercancel = () => {
    pictures.drag = null;
    paintPictures();
  };
  const keep = () => {
    clearTimeout(pictures.timer);
    if (!pictures.keyed) return;
    if (state.busy) return void (pictures.timer = setTimeout(keep, 100));
    const node = pictures.keyed;
    pictures.keyed = null;
    savePicture(node);
  };
  layer.onkeydown = event => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      keep();
      setPictureMode(false);
      return $("mark-pictures").focus();
    }
    const node = event.target.classList.contains("picture") ? event.target : null;
    if (!node || state.busy || event.ctrlKey || event.metaKey || event.altKey) return;
    const [dx, dy] = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[event.key] ?? [];
    if (dx !== undefined) {
      event.preventDefault();
      event.stopPropagation();
      node.was ??= node.box;
      clearTimeout(pictures.timer);
      pictures.keyed = node;  // several presses are saved as one change, half a second after the last
      placePicture(node, movedPicture(node.box, dx * PICTURE_STEP, dy * PICTURE_STEP, event.shiftKey ? "bottom-right" : "move"));
    } else if (["Delete", "Backspace"].includes(event.key)) {
      event.preventDefault();
      event.stopPropagation();
      clearTimeout(pictures.timer);
      pictures.keyed = null;
      removePicture(node);
    }
  };
  layer.onkeyup = () => {
    if (pictures.keyed) pictures.timer = setTimeout(keep, 500);
  };
  layer.addEventListener("focusout", keep);
  $("mark-pictures").onclick = () => setPictureMode(!pictures.on);
  $("add-picture").onclick = addPicture;
  $("pictures-ready").onclick = () => {
    setPictureMode(false);
    $("mark-pictures").focus();
  };
}
