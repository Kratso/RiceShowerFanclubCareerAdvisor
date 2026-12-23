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
    const names = ["Rice Shower", "Oguri Cap", "Inari One", "Copano Rickey", "Narita Taishin", "Mayano Top Gun"];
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
        const {grid, name} = chibis[selected.value];
        const portrait = selected.querySelector("canvas");
        if (grid.length !== 46 || grid.some(row => row.length !== 36)) throw Error(name + " grid size");
        if (canvas.height !== 46 || canvas.width !== 36 * 56) throw Error(name + " sheet size");
        const source = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
        const still = portrait.getContext("2d").getImageData(0, 0, 36, 46).data;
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
        return rect.left >= 0 && rect.right <= innerWidth && rect.bottom <= innerHeight &&
          el.scrollWidth <= el.clientWidth && document.body.scrollWidth <= innerWidth &&
          document.getElementById("ovop").offsetWidth >= 30;
      }), "menu and toolbar at " + width);
      await toggle.click();
    }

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
    console.log("Chibi picker checks passed");
  } finally {
    await browser.close();
  }
})();
