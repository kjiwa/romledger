async ({ url, filename }) => {
  const id = await chrome.downloads.download(filename ? { url, filename } : { url });
  for (let tries = 0; tries < 100; tries += 1) {
    const [item] = await chrome.downloads.search({ id });
    if (item.state !== "in_progress") {
      return item.filename;
    }
    await new Promise((done) => setTimeout(done, 100));
  }
  return "timeout";
}
