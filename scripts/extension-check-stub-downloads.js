() => {
  chrome.downloads.search = async ({ id, url }) => {
    const number = id ?? Number(new URL(url).searchParams.get("mediaId")) - 30;
    return [
      {
        id: number,
        state: globalThis.stubState ?? "complete",
        filename: `/saved/romledger/Game ${number}.zip`,
      },
    ];
  };
}
