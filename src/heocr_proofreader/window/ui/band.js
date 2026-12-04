// One band in each scroller. The scan images are clipped views of the same JPEG.
let bandOffset = null;
const drivenScroll = new WeakMap();

function imageRestingScroll() {
  const first = lines().find(line => line.box);
  return .45 * innerHeight + (first?.box[1] ?? 0) * $("image").offsetHeight - 28;
}

function editorLine() {
  const editor = state.editor;
  if (!editor) return null;
  if (["line", "unread_line", "addLine"].includes(editor.mode)) {
    return lines().find(line => line.id === editor.id) ?? null;
  }
  return lines().find(line => line.tokens.some(token => token.id === editor.id)) ?? null;
}

function editorAnchor() {
  if (!state.editor) return null;
  const {mode, id} = state.editor;
  return (["line", "unread_line", "addLine"].includes(mode) ? lineNode(id) : wordNode(id))
    ?? (mode === "note" ? $("note") : $("text"));
}

function renderRows(rows) {
  const text = $("lines");
  const editor = $("editor");
  if (editor.parentElement !== text) {
    text.replaceChildren(...rows);
    return;
  }
  // Keep the editor attached while new reader results replace the rows.
  const line = editorLine();
  const before = line ? rows.findIndex(row => row.dataset.row === line.id) + 1 : 0;
  for (const child of [...text.children]) {
    if (child !== editor) child.remove();
  }
  editor.before(...rows.slice(0, before));
  editor.after(...rows.slice(before));
}

function boxParts() {
  return ["top-left", "top-right", "bottom-left", "bottom-right"].map(corner =>
    el("i", "", "handle " + corner));
}

function paintBox(node, tag) {
  const label = el("span", tag, "box-tag");
  label.setAttribute("aria-hidden", "true");
  node.replaceChildren(label, ...boxParts());
}

function positionEditor(opening = false) {
  if (!state.editor) return;
  const editor = $("editor");
  const row = editorLine();
  const anchor = row && lineNode(row.id)?.closest(".line");
  const pageNote = state.editor.mode === "note" && !state.editor.id;
  editor.classList.toggle("page-note", pageNote);
  for (const line of $("lines").querySelectorAll(".line")) {
    line.classList.toggle("working", line === anchor);
  }

  if (pageNote) {
    if (editor.parentElement !== document.body) document.body.append(editor);
    const button = $("note").getBoundingClientRect();
    editor.style.top = `${button.bottom + 4}px`;
    editor.style.left = `${Math.max(8, Math.min(button.left, innerWidth - editor.offsetWidth - 8))}px`;
  } else if (anchor) {
    if (anchor.nextElementSibling !== editor) anchor.after(editor);
  } else if ($("lines").firstElementChild !== editor) {
    $("lines").prepend(editor);
  }
  if (opening && anchor && !pageNote) {
    const text = $("text");
    const pane = text.getBoundingClientRect();
    const preferred = anchor.getBoundingClientRect().top - pane.top - text.clientHeight * .16;
    const save = $("editor-save").getBoundingClientRect();
    const required = save.bottom - pane.bottom + 8;
    setBandScroll(text, text.scrollTop + Math.max(preferred, required));
  }
  drawScanBand();
}

function bandBox() {
  const {mode, token, id} = state.editor;
  if (mode === "unread_line") return tokens().find(word => word.id === token)?.box;
  if (mode === "line" || mode === "addLine") return editorLine()?.box;
  return tokens().find(word => word.id === id)?.box;
}

function bandCut(box) {
  const line = editorLine();
  const row = line?.box ?? box;
  if (!row) return .15;
  const end = Math.max(row[3], box?.[3] ?? 0);
  const following = lines().slice(lines().indexOf(line) + 1).find(item =>
    item.box && item.box[1] >= end && Math.min(row[2], item.box[2]) > Math.max(row[0], item.box[0]));
  return following ? (end + following.box[1]) / 2 : Math.min(1, end + .008);
}

function cropScan(box) {
  const image = $("image");
  const crop = $("scan-crop");
  $("scan-loupe").hidden = !box;
  $("loupe-missing").hidden = Boolean(box);
  if (!box) return;

  const [x0, y0, x1, y1] = box;
  const cropImage = $("crop-image");
  if (cropImage.getAttribute("src") !== image.getAttribute("src")) cropImage.src = image.src;
  const naturalWidth = image.naturalWidth;
  const naturalHeight = image.naturalHeight;
  const maxWidth = Math.max(80, $("scan").clientWidth - 42);
  const line = ["line", "addLine", "unread_line"].includes(state.editor.mode);
  const maxHeight = line ? 120 : 168;
  const dx = Math.max(.002, x1 - x0);
  const dy = Math.max(.002, y1 - y0);
  const scale = Math.min((maxWidth - 36) / (dx * naturalWidth),
    (maxHeight - 36) / (dy * naturalHeight), 4);
  const width = naturalWidth * scale;
  const height = naturalHeight * scale;
  const boxWidth = dx * width;
  const boxHeight = dy * height;
  const cropWidth = Math.min(maxWidth, width);
  const cropHeight = Math.min(maxHeight, height);
  const atX = (cropWidth - boxWidth) / 2;
  const atY = (cropHeight - boxHeight) / 2;
  crop.style.width = `${cropWidth}px`;
  crop.style.height = `${cropHeight}px`;
  cropImage.style.width = `${width}px`;
  cropImage.style.height = `${height}px`;
  cropImage.style.left = `${atX - x0 * width}px`;
  cropImage.style.top = `${atY - y0 * height}px`;
  const mark = $("crop-mark");
  mark.style.left = `${atX - 3}px`;
  mark.style.top = `${atY - 3}px`;
  mark.style.width = `${boxWidth + 6}px`;
  mark.style.height = `${boxHeight + 6}px`;
  $("loupe-label").textContent = t(line ? "lineInScan" : "wordInScan");
  paintBox(mark, reviewTag());
}

function setBandScroll(target, value) {
  const top = Math.max(0, Math.min(value, target.scrollHeight - target.clientHeight));
  if (Math.abs(top - target.scrollTop) < .75) return;
  target.scrollTop = top;
  drivenScroll.set(target, target.scrollTop);
}

function drawScanBand() {
  const image = $("image");
  const head = $("scan-top");
  const tail = $("scan-bottom");
  const band = $("scan-band");
  const active = state.editor && !$("editor").classList.contains("page-note")
    && !$("image-frame").hidden && image.complete && image.naturalWidth > 0;
  head.style.height = "";
  band.hidden = tail.hidden = !active;
  bandOffset = null;
  if (!active) {
    markScan();
    return;
  }

  const box = bandBox();
  const height = image.getBoundingClientRect().height;
  const cut = Math.round(height * bandCut(box));
  const editor = $("editor");
  const scan = $("scan");
  const text = $("text");
  const gap = editor.getBoundingClientRect().height;
  head.style.height = `${cut}px`;
  band.style.height = `${gap}px`;
  band.style.width = `${scan.clientWidth}px`;
  band.style.marginLeft = `${scan.getBoundingClientRect().left - $("image-frame").getBoundingClientRect().left + scan.scrollLeft}px`;
  tail.style.height = `${Math.max(0, height - cut)}px`;
  $("image-tail").style.top = `${-cut}px`;
  cropScan(box);
  const scanOrigin = scan.scrollTop + band.getBoundingClientRect().top - scan.getBoundingClientRect().top;
  const textOrigin = text.scrollTop + editor.getBoundingClientRect().top - text.getBoundingClientRect().top;
  bandOffset = scanOrigin - textOrigin;
  setBandScroll(scan, text.scrollTop + bandOffset);
  markScan();
}

function syncBandScroll(source) {
  if (bandOffset === null) return;
  if (drivenScroll.has(source) && Math.abs(drivenScroll.get(source) - source.scrollTop) < .75) {
    drivenScroll.delete(source);
    return;
  }
  const fromText = source === $("text");
  setBandScroll(fromText ? $("scan") : $("text"), source.scrollTop + (fromText ? bandOffset : -bandOffset));
}
