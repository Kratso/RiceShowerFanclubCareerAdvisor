// Run from the project root with Node, Playwright and local Chrome.
// All network traffic is intercepted. No game, timer or system notification is generated.
const {chromium} = require("playwright");
const assert = require("node:assert/strict");
const {join} = require("node:path");

const names = {1:"Speed",2:"Stamina",3:"Power",4:"Guts",5:"Wit",32:"Mile",33:"Medium",100101:"Unique",
  20046:"Ramp Up",20237:"Unstoppable",20132:"Pace Chaser Corners"};
const grandparents=[{1:2,32:2,20046:2},{1:3,33:1}];
const people=Array.from({length:20},(_,i)=>({id:i,name:"[Outfit] Veteran "+i,rank:12000,grandparents,
  own:{1:1,32:1,...(i===0?{20046:1}:{})},points:i<5?{46:.1}:{}}));
const data={people,names,skills:[],revision:1,masterDate:"local",saved:{},examples:{},exampleColors:{},
  loopas:{Pace:[[46,237],[]],Nice:[[],[46]],Long:[Array.from({length:10},(_,i)=>i+1),[]]}};
const white={46:{chance:.4,points:[0,.1,.2,.3]},237:{chance:.25,points:[0,.1,.2,.3]},
  ...Object.fromEntries(Array.from({length:10},(_,i)=>[i+1,{chance:.2,points:[0,.01,.02,.03]}]))};
const model={blue:{1:[.9,.1,0],2:[.2,.7,.1],3:[.2,.7,.1],4:[.2,.7,.1],5:[.2,.7,.1]},
  stars:[.45,.5,.05],pink:[32,33],pinkStars:[.2,.7,.1],green:100101,white};
const offer={id:1,name:"Test trainee",rank:0,grandparents,own:{1:1,32:2,100101:2,20132:3},points:{}};
const initial={complete:true,offers:[offer],catalogReady:true,remaining:1,reroll:model,plan:{preset:"Pace"}};
const cfg={must:[],nice:[],green:[],watch:[],greenWeight:0};
for(const c of ["blue","pink","gpBlue","gpPink"]){
  cfg[c]=[];cfg[c+"Weight"]=0;cfg[c+"Mode"]="Prefer";cfg[c+"Min"]=1;
}
data.saved={
  Strict:{...cfg,blue:[1],blueMode:"Require",blueMin:2,pink:[32],pinkMode:"Require"},
  Impossible:{...cfg,gpPink:[32],gpPinkMode:"Require both"},
  Unique:{...cfg,greenWeight:30,green:[100101]}
};

const fits=async page=>assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),
                              "horizontal overflow at "+page.viewportSize().width);
const screenshot=async (page,name)=>{
  if(process.env.INHERITANCE_SHOTS)await page.screenshot({path:join(process.env.INHERITANCE_SHOTS,name+".png")});
};
async function selection(page){
  let current=initial,roster=data;
  await page.route("**/*",route=>{
    const url=new URL(route.request().url());
    if(url.pathname==="/presets")return route.fulfill({path:"web/presets.html",contentType:"text/html"});
    if(url.pathname==="/api/sparks/offers")return route.fulfill({json:current});
    if(url.pathname==="/api/sparks")return Number(url.searchParams.get("revision"))===roster.revision?
      route.fulfill({status:204}):route.fulfill({json:roster});
    return route.abort();
  });
  const url="http://localhost/presets?offers=1";
  await page.goto(url);
  const title=page.locator("#reroll summary");
  const check=async (preset,pattern)=>{
    await page.selectOption("#offerPreset",preset);
    assert.match(await title.innerText(),pattern);
  };
  await title.waitFor();
  // 1 - (1-.4)*(1-.25). An exact tie with the fifth roster score counts.
  assert.match(await title.innerText(),/55% better rating.*55% new must-have.*55% top 5/);
  await title.click();
  await page.click("#rolls summary");
  assert.match(await page.innerText("#reroll div"),/40% Ramp Up.*25% Unstoppable/s);
  assert.match(await page.innerText("#rolls details"),/Corners.*New/s);
  await fits(page);
  await screenshot(page,"reroll");
  await Promise.all([page.waitForResponse(r=>r.url().endsWith("/api/sparks/offers")),
    page.evaluate(()=>window.dispatchEvent(new Event("focus")))]);
  assert(await page.locator("#rolls details").evaluate(d=>d.open));
  await check("Nice",/40% better rating/);
  assert.doesNotMatch(await title.innerText(),/new must-have/);
  await check("Strict",/1% qualify/);  // 1/5 Speed × .1 two stars × 1/2 Mile
  await check("Impossible",/0% qualify/);
  assert.doesNotMatch(await title.innerText(),/top 5/); // no eligible veterans
  await check("Unique",/5% better rating/); // only a 3-star unique improves
  await check("Long",/better rating/);
  const stable=await title.innerText();
  await check("Pace",/55% better/);
  await check("Long",/better rating/);
  assert.equal(await title.innerText(),stable);
  current={...initial,offers:[{...offer,own:{...offer.own,20046:2},points:{46:.2}}]};
  await page.reload();
  await title.waitFor();
  assert.match(await title.innerText(),/25% new must-have/);
  assert.match(await page.innerText("#rolls"),/Rare · 1\/20/);
  // A grandparent's copy does not make the direct spark common.
  assert.equal(await page.locator("#rolls > section > .tags .scarce").count(),2);
  current={...current,remaining:0,offers:[...current.offers,{...offer,id:2}],reroll:null};
  await page.reload();
  await page.waitForSelector("#rolls details");
  assert.equal(await page.locator("#rolls section").count(),2);
  assert(!await title.isVisible());
  assert.match(await page.innerText("#offerInfo"),/No rerolls left/);
  await fits(page);
  await page.setViewportSize({width:320,height:155});
  await fits(page);
  await screenshot(page,"compact-offers");
  await page.setViewportSize({width:360,height:720});
  current={...initial,reroll:{reason:"Final build and offered sparks differ"}};
  await page.reload();
  await page.waitForSelector("#rolls details");
  assert(!await title.isVisible());
  assert.match(await page.innerText("#offerInfo"),/Final build/);
  roster={...data,people:[],revision:2};
  current=initial;
  await page.reload();
  await title.waitFor();
  assert.equal(await page.locator(".scarce").count(),0);
  assert.doesNotMatch(await title.innerText(),/top 5/);
  roster=data;
  await page.goto("http://localhost/presets");
  await page.waitForSelector("#editor .chip");
  assert.match(await page.innerText("#editor"),/Rare · 1\/20/);
  assert.match(await page.innerText("#editor"),/New/);
}

async function live(page){
  let attempted=[],fail=false;
  await page.route("**/*",route=>{
    const url=new URL(route.request().url());
    if(url.pathname==="/")return route.fulfill({path:"web/index.html",contentType:"text/html"});
    if(url.pathname==="/api/training-alert"){
      const body=route.request().postDataJSON();
      attempted.push(body);
      return route.fulfill({status:fail?409:200,json:fail?{error:"Run changed"}:body});
    }
    return route.abort();
  });
  await page.addInitScript(()=>{window.WebSocket=class{constructor(){window.socket=this}}});
  await page.goto("http://localhost/?live=1");
  const rolls=[{status:"upcoming",hits:[]},{status:"upcoming",hits:[]}];
  const info={active:false,latest:0,eligible:4,total:6,rolls,
    preview:{remaining:2,odds:{32:.19,46:.12},distance:{name:"Mile",grade:"A",next:.19,byEnd:.3439}},
    sparks:[{id:3203,color:"pink",name:"Mile",positions:[10,20],stars:3,chances:{10:.1,20:.1}},
      {id:2004602,color:"white",name:"Ramp Up",positions:[11],stars:2,chances:{11:.12}},
      {id:103,color:"blue",name:"Speed",positions:[11,21],stars:3}]};
  const draw=()=>page.evaluate(info=>{
    $("waiting").hidden=true;$("app").hidden=false;
    renderInspiration({chain_run:"demo",inspiration:info,careerPlan:{must:[46]}});
  },info);
  await draw();
  const panel=page.locator("#inspiration");
  assert(!await panel.evaluate(el=>el.open));
  assert.match(await page.innerText("#rollSummary"),/2 inspirations left.*Mile S ~34.4%/);
  await page.click("#rollSummary");
  assert.match(await page.innerText("#rollList"),/Must · Ramp Up.*12%.*19% any/s);
  assert.match(await page.locator("#rollList .pink span small").first().getAttribute("title"),/Parent 1/);
  await panel.scrollIntoViewIfNeeded();
  await fits(page);
  await screenshot(page,"preview");
  info.active=true;
  rolls[0]={status:"confirmed",hits:[[10,3203]],counted:1};
  info.preview.remaining=1;
  info.preview.distance.byEnd=.19;
  await draw();
  assert(await panel.evaluate(el=>el.open));
  assert.match(await page.innerText("#rollStats"),/1\/4 hit/);
  assert.doesNotMatch(await page.innerText("#rollList"),/%/);
  assert.equal(await page.locator("#rollList .hit").count(),1);
  await page.locator("#inspiration button").nth(1).click();
  assert.match(await page.innerText("#rollList"),/19% any/);
  assert.equal(await page.locator("#rollList .hit").count(),0);
  await page.evaluate(()=>document.documentElement.classList.add("compact"));
  info.active=false;
  await draw();
  assert(!await panel.isVisible());
  await page.evaluate(()=>document.documentElement.classList.remove("compact"));
  const start=Math.floor(Date.now()/1000)-10;
  const timer={name:"Sample",start,end:start+1800,notify:false};
  const status=()=>page.evaluate(training=>socket.onmessage({data:JSON.stringify({type:"status",
    meta:{phase:"training",training,advisor:"stable"}})}),timer);
  await status();
  await page.waitForSelector("#trainingNotify");
  await page.check("#trainingNotify");
  await page.waitForFunction(()=>!$("trainingNotify").disabled);
  assert.deepEqual(attempted,[{start,enabled:true}]);
  await screenshot(page,"timer");
  fail=true;
  await page.click("#trainingNotify");
  await page.waitForSelector("#trainingAlertError:not(:empty)");
  assert(await page.isChecked("#trainingNotify"));
  timer.start+=1;delete timer.notify;
  await status();
  assert(!await page.isVisible("#trainingNotify"));
  assert.equal(await page.innerText("#trainingAlertError"),"");
}
(async()=>{
  const browser=await chromium.launch({channel:"chrome",headless:true});
  try{
    for(const test of [selection,live]){
      const page=await browser.newPage({viewport:{width:360,height:760}});
      const errors=[];
      page.setDefaultTimeout(5000);
      page.on("pageerror",error=>errors.push(String(error)));
      try{await test(page)}catch(error){
        console.error(errors,await page.locator("body").innerText().then(s=>s.slice(0,800)));
        throw error;
      }
      assert.deepEqual(errors,[]);
      await page.close();
      console.log("PASS",test.name);
    }
  }finally{await browser.close()}
})()
