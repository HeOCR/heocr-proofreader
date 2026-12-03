function readerNotice(book, view, overCap = new Set()) {
  if (!view || view.page.state === "done") return null;
  const enabled = book.readers.filter(reader => !reader.paid || book.families.includes(reader.family));
  const busy = view.busy[0];
  if (!view.text && busy) return {key: "noticeReading", reader: busy};
  const capped = enabled.find(reader => overCap.has(reader.id));
  if (capped) return {key: "noticeCap", reader: capped.id};
  const failed = view.readings.find(reading => reading.status === "failed" || reading.status === "refused");
  if (failed) {
    const message = {slow: "noticeSlow", no_quota: "noticeQuota", no_key: "noticeKey"}[failed.reason];
    return {key: message ?? "noticeRetry", reader: failed.reader};
  }
  if (busy) return {key: "noticeReading", reader: busy};
  const missing = enabled.find(reader => reader.ready === "no_key");
  if (missing) return {key: "noticeKey", reader: missing.id};
  if (!view.text && enabled.length && enabled.every(reader => reader.ready)) return {key: "noticeUnavailable"};
  if (book.readers.some(reader => reader.paid && !book.families.includes(reader.family))) return {key: "noticeOff"};
  return null;
}
