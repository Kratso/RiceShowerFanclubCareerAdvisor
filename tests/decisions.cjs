// From the project root, run node tests/decisions.cjs with Playwright and Chrome.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const {existsSync} = require("node:fs");

// Exercise the actual wire format on an offline example. Set the scores for a
// repeatable close call regardless of future tuning of the advisor.
const venv = process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python";
const python = process.env.PYTHON || (existsSync(venv) ? venv : "python");
const sample = JSON.parse(execFileSync(python, ["-B", "-c", [
  "import json",
  "from gm.io import load_config, load_state",
  "from gm.evaluate import advise",
  "from gm.serialize import advice_to_dict",
  "cfg=load_config('config.yaml')",
  "s=load_state('examples/turn_classic_june.json')",
  "a=advise(s,cfg)",
  "a.ranked.sort(key=lambda r: {'speed':0,'wit':1}.get(r.command.id,2))",
  "a.ranked[0].score, a.ranked[1].score=105,100",
  "print(json.dumps(advice_to_dict(s,a,cfg)))"
].join("\n")], {encoding:"utf8", env:{...process.env,GM_MASTER_MDB:"tests/no-game.mdb"}}));

(async () => {
  const browser = await chromium.launch({channel:"chrome", headless:true});
  try {
    for (const [width, compact] of [[1440,false],[360,false],[320,true]]) {
      const p = await browser.newPage({viewport:{width,height:700}});
      const errors = [];
      p.setDefaultTimeout(3500);
      p.on("pageerror", e => errors.push(e.message));
      await p.route("**/*", r => r.request().isNavigationRequest() && r.request().frame() === p.mainFrame()
        ? r.fulfill({path:"web/index.html", contentType:"text/html"}) : r.abort());
      await p.addInitScript(() => { window.WebSocket = class { constructor(){ window.socket = this; } }; });
      await p.goto("http://localhost/?live=1" + (compact ? "&overlay=1&compact=1" : ""));
      const send = async (data, edit=false) => p.evaluate(({data,edit}) => {
        socket.onmessage({data:JSON.stringify({type:"advice", data, skill_edit:edit,
          meta:{seq:(lastAdvice?.meta.seq||0)+1, at:1, advisor:"stable"}})});
      }, {data,edit});
      const fits = async () => assert(await p.evaluate(() =>
        document.documentElement.scrollWidth <= innerWidth &&
        [...document.querySelectorAll("dialog[open]")].every(d => d.scrollWidth <= d.clientWidth)), "overflow at "+width);

      const d = structuredClone(sample);
      await send(d);
      assert.deepEqual(errors, []);
      assert(await p.isVisible("#pick .trade"));
      assert.match(await p.textContent("#pick .trade"), /Speed.*Wit/);
      assert(!await p.isVisible("#careerCheck"));
      const live = await p.textContent("#tree");
      if (!compact) {
        await p.locator("#rows tr").first().hover();
        assert.equal(await p.locator("#tree .projected").count(), 2);
        assert.match(await p.textContent("#treeLabel"), /Speed on success/);
        assert.match(await p.textContent("#flat"), /→/);
        await p.mouse.move(1,1);
        assert.equal(await p.textContent("#tree"),live);
        await p.focus('#rows [data-preview="2"]');
        assert.equal(await p.locator("#tree .projected").count(), 1);
        await p.keyboard.press("Escape");
        assert.equal(await p.textContent("#tree"), live);
        await p.keyboard.press("Enter");
        assert.equal(await p.inputValue("#peekAction"),"2");
        await p.keyboard.press("Escape");
      }
      await p.click("#pick [data-preview]");
      assert.equal(await p.locator("#peekTree .projected").count(), 2);
      await p.selectOption("#peekAction","2");
      assert.equal(await p.locator("#peekTree .projected").count(), 1);
      await fits();
      assert.deepEqual(await p.evaluate(() => lastAdvice.data.tree), sample.tree);
      d.turn++;
      d.career_check.alert = {when:"next", name:"Frontier Spirit", text:"Next race", brief:"Win Mile Championship"};
      await send(d);
      assert(!await p.isVisible("#wisdomPeek"));
      assert.equal(await p.textContent("#tree"), live);
      assert.match(await p.textContent("#checkToggle"), /Evo T36 · Win Mile Championship/);
      await p.click("#checkToggle");
      assert.equal(await p.textContent("#checkGoal"), d.career_check.title);
      d.career_check.rows.push({label:"Skill budget", text:"15 SP short",level:"watch"});
      d.career_check.alert = null;
      await send(d,true);
      assert.match(await p.textContent("#checkRows"),/15 SP short/);
      await fits();
      await p.keyboard.press("Escape");
      assert.equal(await p.textContent("#checkToggle"),"Career check");
      assert(!await p.isVisible("#careerCheck"));
      await p.evaluate(() => setView(true));
      assert(await p.isVisible("#pick .or"));
      assert(!await p.isVisible("#pick .trade"));
      assert(!await p.isVisible("#pick [data-preview]"));
      assert(!await p.isVisible("#main"));
      await fits();
      await p.evaluate(() => setView(false));
      d.plain.confidence.level = "clear";
      await send(d);
      assert.match(await p.textContent("#pick .alt"), /Runner-up/);
      assert.equal(await p.locator("#pick .trade").count(),0);
      if (width <= 360) assert(await p.evaluate(() => {
        const name = document.querySelector("#pick .what");
        return name.clientHeight <= parseFloat(getComputedStyle(name).lineHeight)+1;
      }), "the action name must fit on one line");
      await p.click("#checkToggle");
      await p.evaluate(() => socket.onmessage({data:JSON.stringify({type:"status",
        meta:{phase:"setup",setup_seq:1,level:"ok"}})}));
      assert(!await p.isVisible("#careerCheck"));
      assert.deepEqual(errors, []);
      await p.close();
      console.log("Decision controls passed",width);
    }
  } finally { await browser.close(); }
})().catch(err => {console.error(err); process.exitCode = 1;});
