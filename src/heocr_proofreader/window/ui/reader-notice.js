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
