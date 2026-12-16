// Runs only when the bot opened the page, with #pick=G08,G09|G10,G11 (groups, best first).
// It clicks seats on the map, which holds nothing. Continue, the site's
// security check, sign-in and payment are always left to the person.
(() => {
  const match = location.hash.match(/^#pick=(.+)$/);
  if (!match) return;
  const groups = decodeURIComponent(match[1]).split("|").map((g) => g.split(",").filter(Boolean));
  const started = Date.now();

  const seat = (label) =>
    [...document.querySelectorAll('[aria-label*="seat "]')].find((el) =>
      (el.getAttribute("aria-label") || "").includes(`seat ${label},`)
    );
  const is = (label, state) => (seat(label)?.getAttribute("aria-label") || "").includes(`, ${state},`);

  const banner = (text, color) => {
    let box = document.getElementById("doomsday-helper");
    if (!box) {
      box = document.createElement("div");
      box.id = "doomsday-helper";
      box.style.cssText =
        "position:fixed;top:0;left:0;right:0;z-index:99999;padding:12px;text-align:center;font:600 18px sans-serif;color:#fff";
      box.onclick = () => box.remove();
      document.body.appendChild(box);
    }
    box.style.background = color;
    box.textContent = text;
  };

  const pause = (ms) => new Promise((done) => setTimeout(done, ms));

  // The page only draws the rows near the screen area you are looking at,
  // so scroll down step by step until every wanted row has been drawn.
  const drawAll = async (labels) => {
    for (let step = 0; step < 25 && !labels.every(seat); step++) {
      const drawn = document.querySelectorAll('[aria-label^="Row "][aria-label*="seat "]');
      drawn[drawn.length - 1]?.scrollIntoView({ block: "center" });
      await pause(80);
    }
  };

  (async () => {
    // The map can take a while if the site has a waiting room; wait our turn.
    while (!document.querySelector('[aria-label^="Row "][aria-label*="seat "]')) {
      if (Date.now() - started > 30 * 60 * 1000) return;
      await pause(250);
    }
    await drawAll(groups.flat());
    for (const group of groups) {
      if (!group.every((label) => is(label, "available"))) continue;
      for (const label of group) {
        seat(label).click();
        await pause(80);
      }
      await pause(250);
      if (group.every((label) => is(label, "selected"))) {
        banner(`Seats ${group.join(", ")} are selected. Press Continue NOW, then pay yourself.`, "#15803d");
        return;
      }
      for (const label of group) if (is(label, "selected")) seat(label).click();
    }
    banner("The suggested seats are gone. Pick any free seats yourself, fast.", "#b91c1c");
  })();
})();
