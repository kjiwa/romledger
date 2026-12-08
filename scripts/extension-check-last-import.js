async () => {
  for (let tries = 0; tries < 100; tries += 1) {
    const { lastImport } = await chrome.storage.local.get("lastImport");
    if (lastImport) {
      return lastImport.error || lastImport.lines.join("; ");
    }
    await new Promise((done) => setTimeout(done, 100));
  }
  return "timeout";
}
