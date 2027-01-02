function readerNotice(book, view, overCap = new Set()) {
  if (!view || view.page.state === "done") return null;
  const enabled = book.readers.filter(reader => !reader.paid || book.families.includes(reader.family));
  const enabledIds = new Set(enabled.map(reader => reader.id));
  const busy = view.busy.find(reader => enabledIds.has(reader));
  if (!view.text && busy) return {key: "noticeReading", reader: busy};
  const capped = enabled.find(reader => overCap.has(reader.id));
  if (capped) return {key: "noticeCap", reader: capped.id};
  const failed = view.readings.find(reading =>
    (reading.status === "failed" || reading.status === "refused") && enabledIds.has(reading.reader));
  if (failed) {
    const message = {slow: "noticeSlow", no_quota: "noticeQuota", no_key: "noticeKey", output_limit: "noticeOutputLimit"}[failed.reason];
    return {key: message ?? "noticeRetry", reader: failed.reader};
  }
  if (busy) return {key: "noticeReading", reader: busy};
  const missing = enabled.find(reader => reader.ready === "no_key");
  if (missing) return {key: "noticeKey", reader: missing.id};
  if (!view.text && enabled.length && enabled.every(reader => reader.ready)) return {key: "noticeUnavailable"};
  return null;
}

// The numbers of the pages from first to last that no reader has read: an export has nothing of them. As "2, 5–300".
function unreadPages(pages, first, last) {
  return pageNumbers(pages, (page, number) => number >= first && number <= last && ["new", "reading"].includes(page.state)
    && !page.reader_family_count && !page.empty);
}

// The numbers of the pages that are so, those in a row as one: "2, 5–7".
function pageNumbers(pages, so) {
  const runs = [];
  pages.forEach((page, index) => {
    const number = index + 1;
    if (!so(page, number)) return;
    if (runs.length && runs.at(-1)[1] === number - 1) runs.at(-1)[1] = number;
    else runs.push([number, number]);
  });
  return runs.map(([from, to]) => from === to ? `${from}` : `${from}–${to}`).join(", ");
}

// How far a reader is, for its bar: the words to show and how much of the bar is full. Only read lines are counted. In any
// other stage "full" is null: the bar moves and claims nothing.
function readerStage(progress) {
  const {stage, line = 0, lines = null, round = 1} = progress ?? {};
  if (stage === "lines" && lines) {
    return {key: round > 1 ? "stageLinesAgain" : "stageLines", values: {line: Math.max(1, line), lines}, full: line / lines};
  }
  const key = {open: "stageOpen", layout: "stageLayout", ocr: "stageOcr", tables: "stageTables", order: "stageFinish", finish: "stageFinish"}[stage];
  return {key: key ?? "readerBusy", values: {}, full: null};
}

// A scan as wide as an open book that nobody said is one page. Only while it can still be cut: not after somebody worked on its text.
function mayBeTwoPages(page) {
  return page.side === "whole" && !page.one_page && page.height > 0 && page.width / page.height >= 1.18 && !["open", "done"].includes(page.state);
}

// After three scans that somebody said are one page each, a book of wide pages is not asked about again.
const ONE_PAGE_ANSWERS = 3;
function onePageAnswers(pages, current) {
  return pages.filter(page => page.one_page && page.id !== current.id).length;
}
