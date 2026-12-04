"use strict";

const creditsDialog = $("credits-dialog");
const creditsScroll = $("credits-scroll");
const creditsQuery = $("credits-query");
const creditLimit = 6;
const creditSections = [
  ["app", "crApp"], ["readers", "crReaders", "readers"], ["texts", "crTexts"],
  ["fonts", "crFonts"], ["software", "crSoftware"], ["licences", "crLicences"],
];
const creditLicences = {
  "Apache-2.0": ["Apache License 2.0", "crApache"],
  "OFL-1.1": ["SIL Open Font License 1.1", "crOFL"],
  "CC0-1.0": ["Creative Commons CC0 1.0", "crCC0"],
  "CC-BY-4.0": ["Creative Commons Attribution 4.0", "crBY"],
  "CC-BY-SA-4.0": ["Creative Commons Attribution-ShareAlike 4.0", "crBYSA"],
  "Unicode-3.0": ["Unicode License v3", "crUnicode"],
  "BSD-2-Clause": ["BSD 2-Clause License", "crBSD"],
  "BSD-3-Clause": ["BSD 3-Clause License", "crBSD3"],
  "MIT": ["MIT License", "crMIT"],
  "PSF-2.0": ["Python Software Foundation License 2.0", "crPSF"],
  "0BSD": ["BSD Zero Clause License", "cr0BSD"],
  "zlib": ["zlib License", "crZlib"],
  "FTL": ["FreeType License", "crFTL"],
  "PD": ["", "crPDSummary"],
};
let creditReturn;
let creditsData;

const creditTitle = row => row.name || t(row.note);
const licenceName = id => id === "PD" ? t("crPD") : creditLicences[id]?.[0] ?? id;

function creditJump(node) {
  const top = creditsScroll.getBoundingClientRect().top + $("credits-top").offsetHeight;
  creditsScroll.scrollTop += node.getBoundingClientRect().top - top - 6;
  node.focus({preventScroll: true});
  markCreditSection();
}

function creditDocument(label, text) {
  const details = el("details", "", "credit-doc");
  const file = el("pre", text);
  file.dir = "auto";
  details.append(el("summary", label), file);
  return details;
}

function creditRow(row) {
  const item = el("li", "", "credit-row");
  const title = creditTitle(row);
  const meta = [row.name && row.note ? t(row.note) : "", row.detail,
    row.version && t("crVersion", {v: row.version})].filter(Boolean);
  const heading = el("bdi", title, "credit-name");
  const info = el("div");
  info.append(heading);
  if (meta.length) info.append(el("p", meta.join(" · "), "credit-by"));
  item.append(info);
  item.dataset.query = [title, ...meta, row.licence, licenceName(row.licence)].join(" ").toLocaleLowerCase();
  if (row.licence) {
    const tag = button(row.licence === "PD" ? t("crPD") : row.licence, event => {
      creditReturn = {tag: event.currentTarget, query: creditsQuery.value};
      if (creditsQuery.value) {
        creditsQuery.value = "";
        filterCredits();
      }
      creditJump($("credit-lic-" + row.licence));
    }, "credit-tag");
    tag.setAttribute("aria-label", t("crLicOf", {lic: licenceName(row.licence)}));
    item.append(tag);
  } else {
    item.append(el("span"));
  }
  if (row.link !== undefined) {
    const link = button("", () => act(() => request("open_credit_link", row.link)), "icon-button credit-external");
    link.title = row.host;
    link.setAttribute("aria-label", t("crOpen", {name: title}));
    link.append(icon("external"));
    item.append(link);
  } else {
    item.append(el("span"));
  }
  if (row.document && !row.licence) item.append(creditDocument(t("crNotice"), row.document));
  return item;
}

function creditList(rows) {
  const list = el("ul", "", "credit-list");
  list.append(...rows.map(creditRow));
  return list;
}

function creditGroup(id, rows) {
  const group = el("div", "", "credit-group");
  const heading = el("h4", t("crGroup_" + id));
  heading.append(el("small", rows.length));
  const list = creditList(rows);
  group.append(heading, list);
  if (!rows.length) {
    const note = el("p", t(id === "donated" ? "crUnlistedDonations" : "crUnavailable"), "quiet");
    group.append(note);
  }
  if (rows.length > creditLimit) {
    const more = button("", () => {
      const expanded = group.dataset.expanded !== "true";
      group.dataset.expanded = String(expanded);
      more.setAttribute("aria-expanded", String(expanded));
      more.textContent = t(expanded ? "crShowFewer" : "crShowAll", {n: rows.length});
      filterCredits();
    }, "quiet-button credit-more");
    more.setAttribute("aria-expanded", "false");
    more.textContent = t("crShowAll", {n: rows.length});
    group.append(more);
  }
  return group;
}

function creditLicence(id, rows, documents) {
  const block = el("div", "", "credit-block");
  block.id = "credit-lic-" + id;
  block.tabIndex = -1;
  const heading = el("header");
  heading.append(el("b", licenceName(id)));
  if (id !== "PD") heading.append(el("bdi", id, "credit-version quiet"));
  block.append(heading);
  if (creditLicences[id]) block.append(el("p", t(creditLicences[id][1])));
  const names = [...new Set(rows.filter(row => row.licence === id).map(creditTitle))];
  const short = names.slice(0, 8).join(" · ");
  block.append(el("p", t("crUsedBy", {list: names.length > 8 ? `${short} +${names.length - 8}` : short}), "quiet"));
  for (const {file, text} of Object.values(documents[id] ?? {})) {
    block.append(creditDocument(t("crFullText", {file}), text));
  }
  for (const row of rows.filter(row => row.licence === id && row.document)) {
    block.append(creditDocument(t("crNoticeFor", {name: creditTitle(row)}), row.document));
  }
  block.append(button(t("crBackToList"), () => {
    if (creditReturn?.tag.isConnected) {
      creditsQuery.value = creditReturn.query;
      filterCredits();
      creditJump(creditReturn.tag);
    } else {
      creditJump(document.querySelector("#credit-app h3"));
    }
  }, "quiet-button credit-more"));
  return block;
}

function drawCredits(data) {
  const nav = $("credits-nav");
  const body = $("credits-body");
  nav.replaceChildren();
  body.replaceChildren();
  creditsQuery.placeholder = t("crFilter");
  creditsQuery.value = "";
  creditReturn = null;
  for (const [id, label, navLabel] of creditSections) {
    const section = el("section", "", "credit-section");
    section.id = "credit-" + id;
    const heading = el("h3", t(label));
    heading.tabIndex = -1;
    heading.id = section.id + "-title";
    section.setAttribute("aria-labelledby", heading.id);
    section.append(heading);
    const link = button(t(navLabel ?? label), () => creditJump(heading), "quiet-button");
    link.dataset.section = id;
    nav.append(link);
    body.append(section);
  }
  const lockup = document.querySelector(".top .identity").cloneNode(true);
  lockup.classList.add("credit-lockup");
  $("credit-app").append(lockup,
    el("p", `${t("crVersion", {v: data.version})} · ${t("crAppLine")}`, "quiet"), creditList([data.app]));
  const services = [{"name": "Gemini", "note": "crGemini"}, {"name": t("claude"), "note": "crClaude"}];
  $("credit-readers").append(
    data.readers.length ? creditList(data.readers) : el("p", t("crUnavailable"), "quiet"),
    el("h4", t("crServices")), creditList(services), el("p", t("crServicesNote"), "quiet"));
  $("credit-texts").append(el("p", t("crTextsLede"), "quiet"),
    ...Object.entries(data.texts).map(([id, rows]) => creditGroup(id, rows)));
  if (data.training) $("credit-texts").append(creditDocument(t("crTrainingNotice"), data.training));
  $("credit-fonts").append(creditList(data.fonts));
  const engine = data.software.filter(row => row.name === "Tesseract OCR");
  const libraries = data.software.filter(row => row.name !== "Tesseract OCR");
  if (engine.length) $("credit-software").append(creditList(engine));
  if (data.audit) {
    const audit = creditDocument("THIRD_PARTY_LICENSES.md", data.audit);
    audit.id = "credit-audit";
    audit.classList.add("credit-group");
    audit.insertBefore(creditList(libraries), audit.querySelector("pre"));
    $("credit-software").append(el("p", t("crAlso"), "quiet"), audit);
  }
  const rows = [data.app, ...data.readers, ...data.fonts, ...data.software, ...Object.values(data.texts).flat()];
  const licences = new Set(rows.map(row => row.licence).filter(Boolean));
  const order = [...new Set([...Object.keys(creditLicences), ...licences])];
  $("credit-licences").append(...order.filter(id => licences.has(id)).map(id => creditLicence(id, rows, data.documents)));
  filterCredits();
}

function filterCredits() {
  const query = creditsQuery.value.trim().toLocaleLowerCase();
  let hits = 0;
  for (const list of creditsDialog.querySelectorAll(".credit-list")) {
    const group = list.closest(".credit-group");
    const collapsed = group && group.id !== "credit-audit" && group.dataset.expanded !== "true";
    [...list.children].forEach((row, index) => {
      const match = row.dataset.query.includes(query);
      row.hidden = !match || !query && collapsed && index >= creditLimit;
      if (query && match) hits++;
    });
    if (group) {
      group.hidden = Boolean(query) && !list.querySelector(".credit-row:not([hidden])");
      if (group.id === "credit-audit" && query) group.open = !group.hidden;
      const more = group.querySelector(".credit-more");
      if (more) more.hidden = Boolean(query);
    }
  }
  for (const [id] of creditSections) {
    const section = $("credit-" + id);
    section.hidden = Boolean(query) && (!section.querySelector(".credit-row:not([hidden])") || id === "licences");
    $("credits-nav").querySelector(`[data-section="${id}"]`).disabled = section.hidden;
  }
  $("credits-count").textContent = query ? t("crFound", {n: hits}) : "";
  $("credits-empty").hidden = !query || hits > 0;
  $("credits-empty").textContent = query ? t("crNone", {q: creditsQuery.value.trim()}) : "";
  markCreditSection();
}

function markCreditSection() {
  const top = creditsScroll.getBoundingClientRect().top + $("credits-top").offsetHeight;
  const visible = [...$("credits-body").children].filter(section => !section.hidden);
  const current = visible.filter(section => section.getBoundingClientRect().top <= top + 42).at(-1) ?? visible[0];
  for (const button of $("credits-nav").children) {
    button.setAttribute("aria-current", String("credit-" + button.dataset.section === current?.id));
  }
}

$("credits-entry").onclick = () => act(async () => {
  creditsData ??= await request("credits");
  if (!$("settings-dialog").open) return;
  drawCredits(creditsData);
  $("settings-dialog").close();
  creditsDialog.showModal();
  creditsScroll.scrollTop = 0;
  $("credits-nav").firstElementChild.focus();
  markCreditSection();
});

function creditsToSettings() {
  creditsDialog.close();
  $("settings-dialog").showModal();
  $("credits-entry").focus();
}

$("credits-back").onclick = creditsToSettings;
$("close-credits").onclick = () => {
  creditsDialog.close();
  settingsOpener?.focus();
};
creditsDialog.oncancel = event => {
  event.preventDefault();
  if (creditsQuery.value && document.activeElement === creditsQuery) {
    creditsQuery.value = "";
    filterCredits();
  } else {
    creditsToSettings();
  }
};
creditsQuery.addEventListener("keydown", event => {
  if (event.key === "Escape" && creditsQuery.value) {
    event.preventDefault();
    creditsQuery.value = "";
    filterCredits();
  }
});
creditsQuery.addEventListener("input", filterCredits);
creditsScroll.addEventListener("scroll", markCreditSection, {passive: true});
