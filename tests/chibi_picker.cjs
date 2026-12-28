// Run with Node and Playwright against Preview-Overlay.cmd or a local sample server.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");

(async () => {
  const browser = await chromium.launch({channel: "chrome", headless: true});
  try {
    const page = await browser.newPage({viewport: {width: 1150, height: 940}});
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    page.setDefaultTimeout(5000);
    await page.goto((process.argv[2] || "http://127.0.0.1:18766") + "/overlay-preview");
    const overlay = page.frameLocator("iframe");
    const menu = overlay.locator("#chibiMenu"), toggle = overlay.locator("#ovchibi");
    const sprite = overlay.locator("#chibi canvas");
    const names = [
      "Rice Shower", "Oguri Cap", "Inari One", "Copano Rickey", "Narita Taishin", "Mayano Top Gun",
      "Curren-chan", "Smart Falcon", "Mejiro McQueen", "Stay Gold", "Gold Ship", "Orfevre",
      "Dream Journey", "Fenomeno", "Nakayama Festa", "Winning Ticket", "Biwa Hayahide", "Agnes Tachyon",
      "Mejiro Palmer", "K.S. Miracle", "Daiichi Ruby", "Daitaku Helios", "Haru Urara", "Neo Universe",
      "Gentildonna"
    ];
    const option = name => menu.getByRole("button", {name, exact: true});
    const sheet = () => sprite.evaluate(canvas => canvas.toDataURL());

    await toggle.click();
    assert.deepEqual(await menu.getByRole("button").allTextContents(), names);
    assert.equal(await option(names[0]).getAttribute("aria-pressed"), "true");
    await page.keyboard.press("Escape");
    await menu.waitFor({state: "hidden"});
    const sheets = new Set();
    const reactions = ["win", "loss", "training", "failure", "worried", "wisdom-red", "wisdom-blue", "wisdom-yellow"];
    for (const name of names) {
      await toggle.click();
      await option(name).click();
      await menu.waitFor({state: "hidden"});
      assert.ok((await toggle.getAttribute("title")).includes(name));
      sheets.add(await sheet());
      await sprite.evaluate(canvas => {
        const selected = document.querySelector('#chibiChoices [aria-pressed="true"]');
        const {grid, name, detail, eyes} = chibis[selected.value];
        const portrait = selected.querySelector("canvas");
        if (grid.length !== 46 || grid.some(row => row.length !== 36)) throw Error(name + " grid size");
        if (canvas.height !== 46 || canvas.width !== 36 * 56) throw Error(name + " sheet size");
        const source = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
        const still = portrait.getContext("2d").getImageData(0, 0, 36, 46).data;
        // A stray iris pixel outside the 6 × 6 eye patches stays visible during a blink.
        for (let y = 19; y < 25; y++) {
          for (const {index: x} of grid[y].matchAll(/[pPVl]/g)) {
            if (!eyes.some(left => x >= left && x < left + 6))
              throw Error(name + " iris outside blink at " + x + ", " + y);
          }
        }
        if (detail) {
          // Both still and blink have the same head position. Glasses and bangs must not blink.
          const [x, y, rows] = detail;
          if (x < 0 || y < 0 || y + rows.length > 30 || rows.some(row => x + row.length > 36))
            throw Error(name + " face detail outside head");
          rows.forEach((row, j) => [...row].forEach((ink, i) => {
            if (ink === ".") return;
            const p = 4 * (canvas.width * (y + j) + x + i);
            if (!source[p + 3] || source.subarray(p, p + 4).some((c, k) => c !== source[p + 36 * 4 + k]))
              throw Error(name + " face detail changed during blink");
          }));
        }
        const occupied = new Set();
        for (let i = 0; i < source.length; i += 4) {
          const x = (i / 4) % canvas.width, y = Math.floor(i / 4 / canvas.width);
          const alpha = source[i + 3];
          if (alpha !== 0 && alpha !== 255) throw Error(name + " blended pixel");
          if (alpha) occupied.add(Math.floor(x / 36));
          if (x < 36 && source.subarray(i, i + 4).some((c, j) => c !== still[4 * (y * 36 + x) + j]))
            throw Error(name + " menu portrait differs from the still frame");
        }
        if (occupied.size !== 56) throw Error(name + " empty frame");
      });
      for (const reaction of reactions) {
        await page.selectOption("#reaction", reaction);
        await overlay.locator('.runner[data-activity="' + reaction + '"]').waitFor();
      }
    }
    assert.equal(sheets.size, names.length);
    const last = await sheet();
    await toggle.click();
    await menu.getByRole("switch").click();
    await sprite.waitFor({state: "hidden"});
    await page.reload();
    await toggle.click();
    assert.equal(await option(names.at(-1)).getAttribute("aria-pressed"), "true");
    assert.equal(await menu.getByRole("switch").isChecked(), false);
    await option(names.at(-1)).click();
    await sprite.waitFor();
    assert.equal(await sheet(), last);

    for (const width of [320, 460, 820]) {
      await page.click('[data-width="' + width + '"]');
      await toggle.click();
      assert.ok(await menu.evaluate(el => {
        const rect = el.getBoundingClientRect();
        const list = el.querySelector("#chibiChoices");
        return rect.left >= 0 && rect.right <= innerWidth && rect.bottom <= innerHeight &&
          list.scrollHeight <= list.clientHeight && list.scrollWidth <= list.clientWidth &&
          el.scrollWidth <= el.clientWidth && document.body.scrollWidth <= innerWidth &&
          document.getElementById("ovop").offsetWidth >= 30;
      }), "menu and toolbar at " + width);
      await page.keyboard.press("Home");
      await page.keyboard.press("ArrowDown");
      assert.equal(await menu.locator("button:focus").textContent(), names[width === 820 ? 6 : 3]);
      assert.equal(await option(names.at(-1)).getAttribute("aria-pressed"), "true");
      await toggle.click();
    }

    // At the minimum overlay height the last row is offscreen. The switch must stay reachable.
    await page.click('[data-width="320"]');
    await page.evaluate(() => window.previewApi.resize(320 * devicePixelRatio, 240 * devicePixelRatio));
    await toggle.click();
    assert.equal(await menu.locator("button:focus").textContent(), names.at(-1));
    await page.keyboard.press("Home");
    await page.keyboard.press("End");
    assert.ok(await menu.evaluate(el => {
      const list = el.querySelector("#chibiChoices");
      const last = list.lastElementChild.getBoundingClientRect();
      const header = el.querySelector("label").getBoundingClientRect();
      return list.scrollTop > 0 && last.bottom <= innerHeight && last.top >= header.bottom &&
        header.top >= el.getBoundingClientRect().top && list.scrollWidth <= list.clientWidth;
    }), "scroll choices without losing the visibility switch");
    await page.keyboard.press("ArrowLeft");
    await page.keyboard.press("Enter");
    await menu.waitFor({state: "hidden"});
    assert.ok((await toggle.getAttribute("title")).includes(names.at(-2)));
    await page.evaluate(() => window.previewApi.resize(460 * devicePixelRatio, 720 * devicePixelRatio));

    await overlay.locator("#ovfold").click();
    await sprite.waitFor({state: "hidden"});
    await toggle.click();
    await option("Inari One").click();
    assert.equal(await sprite.isVisible(), false);
    await overlay.locator("#ovfold").click();
    await sprite.waitFor();
    await page.emulateMedia({reducedMotion: "reduce"});
    await page.reload();
    await sprite.waitFor();
    assert.match(await toggle.getAttribute("title"), /Inari One/);
    assert.equal(await sprite.evaluate(el => el.getAnimations().length), 0);
    assert.deepEqual(errors, []);
    console.log("Chibi picker checks passed for " + names.length + " companions, " +
      names.length * 56 + " frames and " + names.length * reactions.length + " reactions");
  } finally {
    await browser.close();
  }
})();
