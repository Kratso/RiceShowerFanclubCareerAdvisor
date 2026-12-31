// From project root, run node tests/race_review.cjs with Playwright and Chrome.
// All response data is synthetic. No live server, saved recordings or probe needed.
const {chromium}=require("playwright");
const {execFileSync}=require("node:child_process");
const {existsSync}=require("node:fs");
const assert=require("node:assert/strict");
const venv=process.platform==="win32"?".venv/Scripts/python.exe":".venv/bin/python";
const python=process.env.PYTHON || (existsSync(venv)?venv:"python");
const sample=JSON.parse(execFileSync(python,["-B","-c",`
import json
from types import SimpleNamespace
from tests.test_race_review import replay, start, database
from tests.test_trial_history import match, race_sheet, standing
from gm.race_watch import decode, career_review
from gm.trial_history import extract_trials, extract_history, summarize
from gm.io import load_config, load_state
from gm.evaluate import advise
from gm.serialize import advice_to_dict
from gm.racelist import RaceResult
m=database()
m.card_names={}
m.chara_names.update({1001:'Runner A',1002:'Runner B',1003:'Runner C'})
m.skill_trigger={11:("", "weather==2",False)}
m.skill_meta[11]=SimpleNamespace(category=0,condition="weather==2")
race=decode(replay(),dict(start(),weather=1),m)
race['runners'][1]['trainer']='<img src=x onerror=alert(1)>'
races=[decode(replay(),{},m),race]
team=match(6,build=2)
team["race_result_array"][0]["race_scenario"]=replay()
races.append(decode(replay(),team["race_start_params_array"][0],m,"Team Trials"))
obs=[]
for i in range(7):
    results=[team if i==6 else match(i,build=2) if i>=3 else match(i,(21000,17000,16000)),match(i,slot=3)]
    for body in results: obs.extend(((1796300370+i)*10**9,t) for t in extract_trials(body))
for i,score in enumerate([965000,1080000,1040000]):
    packet=dict(ranking=dict(term_id=20261130,team_class=5,rank=2300,best_point=990000 if i==0 else 1080000),
        border_line=dict(promotion_point=1100000+i*1000,keep_point=1010000+i*1000,demotion_point=1009999+i*1000,
                         promotion_rank=2100,keep_rank=20500,demotion_rank=20501),
        total_score_info=dict(final_total_score=score))
    obs.extend(((1796300400+i*3600)*10**9,t) for t in extract_history(packet))
obs.extend((1795700000*10**9,t) for t in extract_history(dict(ranking=dict(term_id=20261123,team_class=5,
    best_point=1000000,rank=7000),border_line={},total_score_info=dict(final_total_score=1000000))))
cfg=load_config()
s=load_state('examples/turn_classic_june.json')
s.race_result=RaceResult(77,1,3)
d=advice_to_dict(s,advise(s,cfg),cfg)
d['race_result']['review']=career_review(d['race_result'],races,"42")
sheet=race_sheet()
sheet["race_result_array"][-1]["race_scenario"]=replay()
run=summarize([(1,r) for r in extract_history(sheet)]+[(2,r) for r in extract_history(standing(score=1028051))],
              m,{races[2]["trial"]})["latest"]
print(json.dumps(dict(races=races, trials=summarize(obs,m,{races[2]["trial"]}), run=run, advice=d)))
`],{encoding:"utf8"}));

// Gate 2 sits exactly 15 lengths back. Gate 3 catches up during the last spurt.
for(const [t,leader,second,third] of sample.races[1].frames){
  if(t<5)continue;
  second[0]=leader[0]-37.5;
  third[0]=leader[0]-(t<8?45:30);
}

(async()=>{
  const browser=await chromium.launch({channel:"chrome",headless:true});
  const errors=[];
  let clock=null, revision="42", trial_revision=0, calls=0, trials=sample.trials;
  const make=async(width,url)=>{
    const p=await browser.newPage({viewport:{width,height:820}});
    p.setDefaultTimeout(4500);
    p.on("pageerror",e=>errors.push(e.message));
    await p.addInitScript(()=>{window.WebSocket=class{constructor(){window.socket=this}}});
    await p.route("**/*",route=>{
      const u=new URL(route.request().url());
      if(u.origin!=="http://localhost")return route.abort();
      if(["/","/races"].includes(u.pathname))return route.fulfill({path:u.pathname==="/"?"web/index.html":"web/races.html",contentType:"text/html"});
      if(u.pathname==="/trials")return route.fulfill({path:"web/trials.html",contentType:"text/html"});
      if(u.pathname==="/api/trials"){
        calls++;
        const stamp=String(trial_revision);
        const payload=u.searchParams.get("revision")===stamp?{revision:stamp}:{...trials,revision:stamp};
        return trials?route.fulfill({json:payload}):route.fulfill({status:503});
      }
      if(u.pathname==="/api/races")return route.fulfill({json:{revision,trial_revision,clock:u.searchParams.get("follow")==="true"?clock:null,
        races:u.searchParams.get("revision")===revision?[]:sample.races}});
      return route.abort();
    });
    await p.goto("http://localhost"+url);
    return p;
  };
  const fits=async p=>assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth &&
    [...document.querySelectorAll("dialog[open]")].every(d=>d.scrollWidth<=d.clientWidth)),"overflow at "+p.viewportSize().width);
  try{
    for(const width of [1240,360]){
      const p=await make(width,"/races?review=42&race=1");
      await p.waitForSelector("#review");
      assert.equal(await p.inputValue("#race"),"1");
      assert.equal(await p.textContent("#clock"),"10.00s");
      assert(!await p.isChecked("#follow"));
      assert.match(await p.textContent("#metrics"),/1 \/ 3.*≈400.*\+100\.0 m.*≈5\.0s.*≈2\.5s.*Debuffs1/);
      assert.match(await p.textContent("#inactive"),/Sprint.*weather mismatch.*Skill 33/);
      assert.equal(await p.locator("#moments [data-kind=skill]").count(),2);
      assert.equal(await p.locator("#moments [data-kind=debuff]").count(),1);
      await p.click("#momentTitle");
      await fits(p);
      if(process.env.RACE_SHOTS)await p.screenshot({path:process.env.RACE_SHOTS+"/review-"+width+".png"});
      for(const [kind,t] of [["skill",1],["blocked",2],["spot",2],["debuff",5],["spurt",6],["rushed",7],["empty",8]]){
        await p.locator("#moments [data-kind="+kind+"]").first().click();
        assert.equal(await p.textContent("#clock"),t.toFixed(2)+"s");
        assert.equal(await p.locator("#order .selected").getAttribute("data-index"),"0");
      }
      await p.click("#metrics button:has-text('HP at spurt')");
      assert.equal(await p.textContent("#clock"),"6.00s");
      await p.selectOption("#reviewRunner","1");
      assert.match(await p.textContent("#inactive"),/All equipped/);
      assert.equal(await p.locator("#review img, #order img").count(),0);
      await p.click("#closeReview");
      await p.click("#reset");
      assert(!await p.isVisible("#review"));
      await p.evaluate(()=>{focusRunner(2);seek(6.24)});
      const visibleGates=()=>p.locator("#track .marker:visible").allTextContents();
      assert.deepEqual(await visibleGates(),["1","2","3"]);
      assert(await p.isChecked("#fullField"));
      assert.equal(await p.textContent("#scale"),"Lengths behind leader");
      assert.match(await p.textContent("#pick"),/3L behind #2/);
      const gaps=()=>p.locator("#order .margin").allTextContents();
      const gapsInView=()=>p.locator("#order .margin").evaluateAll(items=>items.every(item=>{
        const bounds=item.getBoundingClientRect(), view=item.closest(".scroll").getBoundingClientRect();
        return bounds.width>0 && bounds.left>=view.left && bounds.right<=view.right;
      }));
      assert.deepEqual(await gaps(),["–","15L","3L"]);
      assert(await gapsInView());
      await p.fill("#rangeL","10");
      assert(!await p.isChecked("#fullField"));
      assert.deepEqual(await visibleGates(),["1"]);
      // The leader reaches 750 m at 6.25s, before the selected runner.
      await p.evaluate(()=>seek(6.25));
      assert.equal(await p.inputValue("#rangeL"),"15");
      assert.deepEqual(await p.locator("#axis span").allTextContents(),["15L","11L","7½L","4L","0L"]);
      assert.deepEqual(await p.evaluate(()=>[
        0,.2,.201,.4,.401,.8,.801,1.875,3.75,23.75,24.375,25,26.24,26.25
      ].map(m=>gapLabel(1600-(1600-m)))),
        ["Nose","Nose","Neck","Neck","Head","Head","½L","1L","1½L","9½L","10L","10L","10L","11L"]);
      assert.match(await p.locator("#track .marker").nth(1).getAttribute("title"),/15L behind #1/);
      assert.equal(await p.textContent("#distance"),"150 m left");
      assert.deepEqual(await visibleGates(),["1","2"]);
      assert.equal(await p.locator("#order tr").count(),3);
      await p.fill("#rangeL","18");
      assert.deepEqual(await visibleGates(),["1","2","3"]);
      for(const [t,label] of [[7.49,"Nose"],[7.48,"Neck"],[7.45,"Head"],[7.4,"½L"],[7.25,"1½L"],[7.51,"Nose"]]){
        await p.evaluate(at=>seek(at),t);
        assert.equal((await gaps())[2],label);
        const [gate,ahead]=t<7.5?[3,2]:[2,3];
        const title=await p.locator("#track .marker").nth(gate-1).getAttribute("title");
        assert(title.includes(label+" behind #"+ahead),title);
      }
      await p.fill("#rangeL","0");
      await p.locator("#rangeL").blur();
      assert.equal(await p.inputValue("#rangeL"),"18");
      await p.fill("#rangeL","1");
      assert.deepEqual(await p.locator("#axis span").allTextContents(),["1L","½L","0L"]);
      await p.fill("#rangeL","13");
      await p.evaluate(()=>seek(8));
      assert.equal(await p.textContent("#axis span:first-child"),"13L");
      assert.deepEqual(await visibleGates(),["1","3"]);
      assert.deepEqual(await gaps(),["–","12L","3L"]);
      assert.match(await p.textContent("#pick"),/12L behind #1/);
      assert.match(await p.locator("#track .marker").nth(1).getAttribute("title"),/3L behind #3/);
      await p.check("#fullField");
      assert.deepEqual(await visibleGates(),["1","2","3"]);
      await p.click("#reset");
      await p.evaluate(()=>focusRunner(-1));
      await p.click("#marks button:has-text('Last spurt')");
      assert.deepEqual(await visibleGates(),["1","2"]);
      await p.evaluate(()=>seek(end()));
      assert.equal(await p.textContent("#axis span:first-child"),"15L");
      assert.deepEqual(await visibleGates(),["1","2","3"]);
      assert.match(await p.locator("#track .marker").nth(2).getAttribute("title"),/12L behind #1/);
      assert.deepEqual(await gaps(),["–","12L","3L"]);
      assert.deepEqual(await p.locator("#order .finishTime").allTextContents(),["8.50s","9.10s","9.50s"]);
      assert(await gapsInView());
      assert.match(await p.textContent("#result"),/12L ahead of P2/);
      await p.selectOption("#reviewRunner","1");
      assert.match(await p.textContent("#result"),/3L behind P2/);
      await p.evaluate(()=>seek(6.24));
      assert.deepEqual(await gaps(),["–","15L","3L"]);
      assert.equal(await p.textContent("#order .finishTime"),"");
      await p.selectOption("#race","0");
      await p.click("#reviewToggle");
      assert.match(await p.textContent("#inactive"),/no matching skill list/);
      await p.close();
    }
    assert.equal(calls,0);
    clock={matched:true,index:1,time:2};
    const p=await make(1200,"/races");
    await p.waitForSelector("#order tr");
    assert(!await p.isVisible("#review"));
    assert.match(await p.textContent("#order"),/Blocked|Spot struggle/);
    assert.equal(await p.locator("#trials,#openTrials").count(),0);
    await p.goto("http://localhost/trials");
    await p.waitForSelector("#ranking tbody tr");
    assert.match(await p.textContent("#trialStats"),/1,080,000.*Class 5.*3 matches.*Promotion.*-22,000.*Keep.*\+68,000.*Demotion.*\+68,001/);
    assert.equal(await p.locator("#trend svg").count(),1);
    trials.weeks[0].history.at(-1).demotion=1012000;
    trial_revision++;
    await p.waitForSelector("#trialStats:has-text('+68,000 vs line') .metric:has-text('Demotion'):has-text('+68,000')");
    assert.match(await p.textContent("#trialStats"),/Keep · #20,500.*Demotion · #20,501/);
    assert.match(await p.textContent("#leaders"),/Highest averageRunner B.*Lowest averageRunner A/);
    if(process.env.RACE_SHOTS)await p.screenshot({path:process.env.RACE_SHOTS+"/tracker-default.png"});
    await p.selectOption("#rankPoints","base");
    await p.selectOption("#rankSort","low");
    assert.match(await p.locator("#ranking tbody tr").first().textContent(),/Runner A.*10,000/);
    await p.check("#includePast");
    assert.equal(await p.locator("#ranking tbody tr").count(),7);
    assert.match(await p.textContent("#leaders"),/Highest averageRunner A.*21,000/);
    await p.selectOption("#rankSort","total");
    assert.match(await p.locator("#ranking tbody tr").first().textContent(),/Runner B.*119,000/);
    await p.selectOption("#trialPeriod","all");
    assert.match(await p.textContent("#trialStats"),/4 matches.*4,085,000/);
    await p.click("#scoreLog summary");
    await p.locator("#scoreLog button").first().click();
    assert.equal(await p.inputValue("#trialPeriod"),"2026-11-30");
    await p.click("#scoreLog summary");
    for(const width of [1200,520,360,320]){
      await p.setViewportSize({width,height:780});
      await fits(p);
      if(process.env.RACE_SHOTS)await p.screenshot({path:process.env.RACE_SHOTS+"/tracker-"+width+".png"});
    }
    await p.click("#formTab");
    await p.waitForSelector("#forms .formRow");
    assert.match(await p.textContent("#forms"),/Review · lowest 4\/4.*Compare an earlier build of Runner A.*Placement -6,500/);
    assert.equal(await p.locator("#forms .previous .formRow").count(),1);
    await p.click("#slots [data-slot=medium]");
    assert.equal(await p.locator("#forms .previous").count(),0);
    await p.click("#slots [data-slot=mile]");
    for(const width of [1200,520,360,320]){
      await p.setViewportSize({width,height:780});
      await fits(p);
      if(process.env.RACE_SHOTS)await p.screenshot({path:process.env.RACE_SHOTS+"/trials-"+width+".png"});
    }
    await p.locator("#forms .formRow button").first().click();
    await p.waitForSelector("#review");
    assert.equal(await p.inputValue("#race"),"2");
    assert.equal(await p.inputValue("#reviewRunner"),"0");
    assert(await p.isVisible("#review"));
    assert(!await p.isChecked("#follow"));
    await p.click("#follow");
    await p.waitForSelector("#review",{state:"hidden"});
    await p.goto("http://localhost/trials");
    await p.waitForSelector("#ranking tbody tr");
    trials={...trials,view:"result",latest:sample.run};
    trial_revision++;
    await p.waitForSelector("#breakdown table");
    assert.equal(await p.locator("#breakdown table").count(),5);
    assert.equal(await p.locator("#breakdown tbody tr").count(),15);
    assert.match(await p.textContent("#breakdown"),/1,028,051.*28,051.*3 of 5 races won/);
    await fits(p);
    if(process.env.RACE_SHOTS)await p.screenshot({path:process.env.RACE_SHOTS+"/last-run.png",fullPage:true});
    trials=null;
    await p.click("#refreshTrials");
    await p.waitForSelector("#trialStatus:has-text('Couldn’t load')");
    trials={groups:[]};
    await p.click("#refreshTrials");
    await p.waitForSelector("#trialStatus:has-text('No personal results')");
    await p.goto("http://localhost/races");
    clock.time=10;
    await p.waitForSelector("#review");
    clock.time=1;
    await p.waitForSelector("#review",{state:"hidden"});
    clock=null;
    await p.click("#reset");
    await p.evaluate(()=>seek(end()));
    assert(await p.isVisible("#review"));
    revision="43";
    await p.waitForSelector("#review",{state:"hidden"});
    await p.close();
    trials=structuredClone(sample.trials);
    const direct=await make(800,"/trials");
    await direct.waitForSelector("#ranking tbody tr");
    trials.weeks.unshift({week:"2026-12-07",runners:[],history:[]});
    trial_revision++;
    await direct.waitForFunction(()=>document.querySelector("#trialPeriod").value==="2026-12-07");
    await direct.selectOption("#trialPeriod","2026-11-23");
    trials.weeks.unshift({week:"2026-12-14",runners:[],history:[]});
    trial_revision++;
    await direct.waitForSelector("#trialPeriod option[value='2026-12-14']",{state:"attached"});
    assert.equal(await direct.inputValue("#trialPeriod"),"2026-11-23");
    assert.match(await direct.textContent("#ranking"),/No runner scores/);
    await direct.close();
    const stale=await make(800,"/races?review=42&race=1");
    await stale.waitForSelector("#reviewNote");
    assert(!await stale.isVisible("#review"));
    await stale.close();
    revision="42";
    for(const width of [1280,360]){
      const panel=await make(width,"/?live=1"+(width<500?"&overlay=1&compact=1":""));
      assert.equal(await panel.getAttribute("#tabs a[href='/trials']","href"),"/trials");
      const sendView=(view,seq)=>panel.evaluate(([trial_view,trial_signal])=>{
        window.socket.onmessage({data:JSON.stringify({type:"status",meta:{phase:"idle",trial_view,trial_signal}})});
      },[view,seq]);
      trials={...sample.trials,view:"tracker"};
      await sendView("tracker",1);
      const tt=panel.frameLocator("#trialFrame");
      await tt.locator("#ranking tbody tr").first().waitFor();
      await fits(panel);
      await tt.locator("#backLive").click();
      await panel.waitForSelector("html.in-trials",{state:"detached"});
      await sendView("tracker",1);
      assert(!await panel.isVisible("#trialFrame"));
      trials={...trials,view:"result",latest:sample.run};
      await sendView("result",2);
      await tt.locator("#breakdown table").first().waitFor();
      if(process.env.RACE_SHOTS)await panel.screenshot({path:process.env.RACE_SHOTS+"/auto-"+width+".png"});
      await sendView(null,2);
      assert(!await panel.isVisible("#trialFrame"));
      if(width<500){
        await panel.click("#ovtrials");
        await tt.locator("#trialNav").waitFor();
        await panel.click("#ovtrials");
        assert(!await panel.isVisible("#trialFrame"));
      }
      await panel.evaluate(data=>{
        window.opened="";
        window.open=path=>window.opened=path;
        window.socket.onmessage({data:JSON.stringify({type:"advice",data,meta:{seq:1,at:1,advisor:"stable"}})});
      },sample.advice);
      await panel.waitForSelector("#pick .reviewLink");
      await panel.click("#pick .reviewLink");
      assert.equal(await panel.evaluate(()=>window.opened),"/races?review=42&race=1");
      await fits(panel);
      clock={matched:true,index:1,time:5};
      const frame=panel.frameLocator("#raceFrame");
      await panel.waitForSelector("html.racing");
      assert(!await frame.locator("#review").isVisible());
      assert(!await frame.locator("#openTrials").isVisible());
      assert(!await frame.locator("#reviewToggle").isVisible());
      clock.time=10;
      await frame.locator("#review").waitFor();
      assert.deepEqual(await frame.locator("#order .margin").allTextContents(),["–","12L","3L"]);
      assert(await frame.locator("#order .margin").nth(1).isVisible());
      assert(!await frame.locator("#timeline").isVisible());
      assert(await frame.locator("body").evaluate(b=>b.scrollWidth<=b.clientWidth));
      if(process.env.RACE_SHOTS)await panel.screenshot({path:process.env.RACE_SHOTS+"/overlay-"+width+".png"});
      clock=null;
      await panel.waitForSelector("html.racing",{state:"detached"});
      await panel.waitForSelector("#pick .reviewLink");
      await panel.close();
    }
    assert.deepEqual(errors,[]);
    console.log("Race reviews, event jumps, skipped results, clock rewind, compact overlay and personal Trials passed.");
  }finally{await browser.close()}
})().catch(err=>{console.error(err);process.exitCode=1});
