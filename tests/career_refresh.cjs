// Run with Node, Playwright and Chrome from the project root.
const {chromium}=require('playwright'),assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true});
 try{
  for(const width of [360,1100]){
   const page=await browser.newPage({viewport:{width,height:720}});
   const setup={people:[],events:[],links:{},apt:{},presets:{Pace:{},Late:{}}};
   const forecast={deck:['Support'],steps:[3],size:12,must:[],nice:[],priority:[]};
   let release,frame;
   const pending=new Promise(resolve=>{release=resolve});
   await page.route('**/*',async r=>{
    const req=r.request();
    if(req.isNavigationRequest())return r.fulfill({path:'web/career_setup.html',contentType:'text/html'});
    if(req.url().endsWith('/api/career-setup'))return r.fulfill({json:setup});
    if(req.url().includes('/api/setup-live'))return r.fulfill({json:{phase:'setup',seq:setup.seq,frame}});
    if(req.url().endsWith('/api/setup-forecast')){
     if(req.postDataJSON().preset==='Late')await pending;
     return r.fulfill({json:forecast});
    }
    return r.abort();
   });
   await page.goto('http://localhost/career-setup');
   await page.waitForSelector('#deckChains:not([hidden])',{timeout:5000});
   const layout=()=>page.evaluate(()=>['tabs','deckChains','evidence','family','forecast'].map(id=>{
    const el=document.getElementById(id);
    return [el.offsetTop,el.offsetHeight,el.textContent];
   }));
   const before=await layout();
   await page.selectOption('#preset','Late');
   await page.waitForSelector('#insights[aria-busy]');
   assert.deepEqual(await layout(),before);
   await page.waitForFunction(()=>getComputedStyle(document.querySelector('#insights'),'::after').visibility==='visible',null,{timeout:3000});
   assert.deepEqual(await layout(),before);
   forecast.size++;
   release();
   await page.waitForSelector('#insights:not([aria-busy])');
   assert.match(await page.textContent('#evidence'),/13 previous runs/);
   setup.phase='setup';setup.seq=1;
   const skill={sid:1,name:'Slipstream',total:.1,parts:[0,.1,0],support:[],carriers:[]};
   Object.assign(forecast,{complete:true,deck:['A','B','C','D','E','Friend'],steps:[],must:[skill],gaps:[1]});
   frame={step:'Support deck',trainee:1,parents:[1,2],deck:[1,2,3,4,5],friend:6};
   await page.reload();
   await page.waitForSelector('#coverage',{timeout:3000});
   await page.click('#coverage');
   assert.match(await page.textContent('details[open] .gapName'),/Slipstream/);
   frame=null;
   await page.waitForSelector('#coverage',{state:'hidden',timeout:3000});
   assert.equal(await page.locator('.gapName').count(),0);
   await page.close();
  }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
