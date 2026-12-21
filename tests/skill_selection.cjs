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
const skill={id:1,name:'Corner Recovery',price:120,total:120,value:3,why:[],hint:4,rating:150};
lastAdvice={data:{turn:20,skills:{now:[skill],now_why:'Hint',sp:180,plan:[skill],plan_cost:120,rating_plan:[],evolutions:[]}}};
renderSkills(lastAdvice.data);$('app').hidden=false;
window.shop=active=>socket.onmessage({data:JSON.stringify({type:'status',meta:{phase:'career',skill_selection:active,level:'ok'}})});
shop(true);
});
assert(await p.isVisible('#skills .sk'));assert(await p.isVisible('#skillnow'));assert(!await p.isVisible('#pick'));
await p.evaluate(()=>shop(false));
assert(await p.isVisible('#pick'));assert(!await p.isVisible('#skills .sk'));
await p.click('#skillToggle',{timeout:2000});assert(await p.isVisible('#skills .sk'));
await p.click('#skillToggle');
await p.evaluate(()=>{
 const d=lastAdvice.data;
 d.skills.now=[];
 const list={skills:d.skills.plan,cost:120,score:3400,value:3,grade:'D'};
 d.final={now:{score:3250,grade:'D',parts:{stats:3000,skills:200,unique:50}},sp:180,sp_total:180,activity:list,rating:list};
 renderFinal(d);renderSkills(d);shop(true);
});
assert(await p.isVisible('#final .row'));
assert(!await p.isVisible('#skills .sk'));
assert(await p.evaluate(()=>$('final').querySelector('.flists').offsetTop < $('final').querySelector('.fbig').offsetTop));
assert.deepEqual(errors,[]);
console.log('Skill selection passed',compact?'compact':'standard');
}
}finally{await browser.close()}
})();
