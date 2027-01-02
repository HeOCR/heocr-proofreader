// The help topics, offline. help.json holds them in both languages; a button is named there by its key in strings.json,
// as {applyCut}, so the help always says what is written on the button.
function helpText(text) {
  return text.replace(/\{(\w+)\}/g, (_, key) => t(key));
}

// Niqqud, quotes and capitals do not matter in a search. Every word typed has to be somewhere in the topic.
function helpMatches(topic, language, typed) {
  const plain = text => text.normalize("NFKD").replace(/[\u0591-\u05c7"'“”„׳״]/g, "").toLowerCase();
  const {title, find, lead, steps, more = ""} = topic[language];
  const all = plain(helpText([title, find, lead, ...steps, more].join(" ")));
  return plain(typed).split(/\s+/).every(word => all.includes(word));
}

function drawHelp(open = null) {
  const found = HELP.filter(topic => topic.id === open || helpMatches(topic, state.language, $("help-search").value));
  $("help-topics").replaceChildren(...found.map(topic => {
    const {title, lead, steps, more} = topic[state.language];
    const box = el("details");
    box.dataset.topic = topic.id;
    box.open = topic.id === open;
    const list = el("ol");
    list.append(...steps.map(step => el("li", helpText(step))));
    box.append(el("summary", title), el("p", helpText(lead)), list);
    if (more) box.append(el("p", helpText(more)));
    return box;
  }));
  $("help-none").hidden = found.length > 0;
}

function showHelp(topic = null) {
  $("help-search").value = "";
  drawHelp(topic);
  showKeyboardHelp();
  if (topic) document.querySelector(`#help-topics [data-topic="${topic}"] summary`)?.focus();
}

$("help-search").oninput = () => drawHelp();
$("key-help").onclick = () => showHelp();
document.querySelectorAll("[data-help]").forEach(link => { link.onclick = () => showHelp(link.dataset.help); });
