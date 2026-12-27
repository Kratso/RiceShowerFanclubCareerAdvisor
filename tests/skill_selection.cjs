// Run with Node, Playwright and Chrome from the project root.
const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{
const browser=await chromium.launch({channel:'chrome',headless:true});
try {
for(const compact of [false,true]){
const p=await browser.newPage({viewport:{width:compact?360:1120,height:720}});
const errors=[];
p.on('pageerror',e=>errors.push(e.message));
await p.route('**/*',r=>r.request().isNavigationRequest() && r.request().frame()===p.mainFrame()?r.fulfill({path:'web/index.html',contentType:'text/html'}):r.abort());
await p.addInitScript(()=>{window.WebSocket=class{constructor(){window.socket=this}}});
await p.goto('http://localhost/?live=1'+(compact?'&overlay=1&compact=1':''));
await p.evaluate(()=>{
const skill={id:1,name:'Corner Recovery',price:120,total:120,value:3,why:[],hint:4,rating:150,needs:[],need_names:[]};
const other={...skill,id:2,name:'Straightaway Recovery'};
const target={id:3,name:'Slipstream',priority:'must',status:'missing',cards:[{id:15,name:'Nice Nature'}],chains:[]};
lastAdvice={type:'advice',meta:{seq:1,at:1},data:{turn:20,targets:{run_key:'demo'},skills:{now:[skill],now_why:'Hint',sp:180,
  sp_end:180,plan:[skill],plan_cost:120,rating_plan:[],evolutions:[],options:[skill,other],
  required:[],excluded:[],targets:{training:true,rows:[target,{...target,id:2,name:other.name,status:'hinted',hint:4,cards:[]}]}}}};
renderSkills(lastAdvice.data);$('app').hidden=false;
window.shop=active=>socket.onmessage({data:JSON.stringify({type:'status',meta:{phase:'career',skill_selection:active,level:'ok'}})});
shop(true);
});
assert(await p.isVisible('#skills .sk'));assert(await p.isVisible('#skillnow'));assert(!await p.isVisible('#pick'));
await p.evaluate(()=>shop(false));
assert(await p.isVisible('#pick'));assert(!await p.isVisible('#skills .sk'));
await p.click('#skillToggle',{timeout:2000});assert(await p.isVisible('#skills .sk'));
assert(!await p.isVisible('#skillEdit'));assert(!await p.isVisible('#skillTrack'));
await p.click('#showTargets');assert.match(await p.textContent('#trackRows'),/Nice Nature/);
await p.click('#trackRows [data-target="2"]');assert(!await p.isVisible('#skillTrack'));
assert.equal(await p.inputValue('#skillSearch'),'Straightaway Recovery');
assert.equal(await p.evaluate(()=>document.activeElement.dataset.option),'2');
await p.fill('#skillSearch','straightaway');
assert.equal(await p.locator('#skillOptions select').count(),1);
let edit;
await p.route('**/api/skills',async r=>{
 edit=r.request().postDataJSON();
 await p.evaluate(body=>{
  const msg=structuredClone(lastAdvice),k=msg.data.skills;
  msg.meta.seq++;msg.skill_edit=true;
  k.required=body.required;k.excluded=body.excluded;k.reserved=k.required.length*120;
  k.plan=[k.options[k.required[0]===2?1:0]];
  socket.onmessage({data:JSON.stringify(msg)});
 },edit);
 await r.fulfill({json:{ok:true,seq:edit.seq+1}});
});
await p.selectOption('[data-option="2"]','required');
await p.waitForSelector('#skillTools:not([aria-busy]) #clearSkills');
assert.deepEqual(edit,{run:'demo',seq:1,required:[2],excluded:[]});
assert.equal(await p.inputValue('#skillSearch'),'straightaway');
assert.match(await p.textContent('#skillCount'),/120 SP reserved/);
assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
await p.click('#editSkills');
await p.click('.skpick[data-skill="2"]');
await p.waitForSelector('#skillTools:not([aria-busy])');
assert.deepEqual(edit,{run:'demo',seq:2,required:[],excluded:[2]});
await p.click('#clearSkills');
await p.waitForSelector('#clearSkills',{state:'hidden'});
assert.deepEqual(edit,{run:'demo',seq:3,required:[],excluded:[]});
await p.click('#skillToggle');
await p.evaluate(()=>{
 const d=lastAdvice.data;
 d.skills.now=[];
 const list={skills:d.skills.plan,cost:120,score:3400,value:3,grade:'D'};
 d.final={now:{score:3250,grade:'D',parts:{stats:3000,skills:200,unique:50}},sp:180,sp_total:180,activity:list,rating:list};
 renderFinal(d);renderSkills(d);shop(true);
});
assert(await p.isVisible('#final .row'));
assert(await p.isVisible('#final #editSkills'));assert.equal(await p.locator('#skillTools').count(),1);
assert(!await p.isVisible('#skills .sk'));
assert(await p.evaluate(()=>$('final').querySelector('.flists').offsetTop < $('final').querySelector('.fbig').offsetTop));
assert.deepEqual(errors,[]);
console.log('Skill selection passed',compact?'compact':'standard');
}
}finally{await browser.close()}
})();
