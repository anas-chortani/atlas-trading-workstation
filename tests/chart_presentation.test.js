'use strict';
/* Execute Atlas's real renderer against a minimal DOM. Artificial, offline
 * fixtures verify presentation updates without any user DB or provider. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const indicator = require('../src/trading_agent/web/indicator-chart.js');

class Node {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.attributes = {}; this.dataset = {};
    this.style = {}; this.checked = false; this.value = ''; this.textContent = '';
    this.listeners = {}; this.parentNode = null;
    this.clientWidth = 960; this.clientHeight = 650;
    const classes = new Set();
    this.classList = {toggle(name, on) { const add = on === undefined ? !classes.has(name) : on;
      if (add) classes.add(name); else classes.delete(name); return add; },
      add(...names) { names.forEach(name => classes.add(name)); },
      remove(...names) { names.forEach(name => classes.delete(name)); }};
  }
  append(...nodes) { for (const node of nodes) { node.parentNode = this; this.children.push(node); } }
  prepend(node) { node.parentNode = this; this.children.unshift(node); }
  replaceChildren(...nodes) { this.children.forEach(node => { node.parentNode = null; }); this.children = []; this.append(...nodes); }
  get firstChild() { return this.children[0]; }
  get lastChild() { return this.children.at(-1); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name]; }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  querySelectorAll(tag) { return this.children.flatMap(child => [...(child.tagName === tag ? [child] : []), ...child.querySelectorAll(tag)]); }
  querySelector(tag) { return this.querySelectorAll(tag)[0] || null; }
  cloneNode() { const result = new Node(this.tagName); result.attributes = {...this.attributes}; return result; }
  getBoundingClientRect() {
    const width = this.tagName === 'svg' ? this.parentNode.clientWidth : this.clientWidth;
    const height = this.tagName === 'svg' ? Number(this.attributes.height) * width / Number(this.attributes.width) : this.clientHeight;
    return {left:0,top:0,width,height};
  }
  setPointerCapture() {}
  focus() {}
}
const nodes = new Map();
const node = id => { if (!nodes.has(id)) nodes.set(id, new Node('control')); return nodes.get(id); };
const navigation = ['find','stocks','plans','settings'].map(page=>Object.assign(new Node('button'),{dataset:{page}}));
const pages = ['find','stocks','plans','settings'].map(page=>Object.assign(new Node('section'),{id:'page-'+page}));
const windowEvents = {};
const frames = new Map(); let nextFrame = 1;
for (const id of ['auto-drawings','drawings-visible','drawing-snap','show-emas','show-macd','show-volume']) node(id).checked = true;
const store = new Map();
let now = 1794391260000;
class Clock extends Date { static now() { return now; } }
const sandbox = {window:{AtlasIndicatorChart:indicator,AtlasChartTheme:indicator.theme,
  addEventListener:(name,callback)=>{windowEvents[name]=callback;},scrollTo:()=>{}},
  document:{getElementById:node,createElement:tag=>new Node(tag),createElementNS:(_,tag)=>new Node(tag),
    createTextNode:text=>Object.assign(new Node('text'),{textContent:text}),
    querySelectorAll:selector=>selector==='.nav'?navigation:selector==='.page'?pages:[],addEventListener:()=>{}},
  localStorage:{getItem:key=>store.get(key)||null,setItem:(key,value)=>store.set(key,value)},
  requestAnimationFrame:callback=>{const id=nextFrame++;frames.set(id,callback);return id;},
  location:{hash:'#find'},Date:Clock,console,setTimeout:()=>{},clearTimeout:()=>{},Map,Set,JSON,Math,Number};
sandbox.history={replaceState:(_,__,hash)=>{sandbox.location.hash=hash;}};
vm.createContext(sandbox);
const source = fs.readFileSync(path.join(__dirname,'../src/trading_agent/web/app.js'),'utf8');
// Do not run boot/network wiring; exercise the actual declared renderer.
vm.runInContext(source.slice(0,source.indexOf('window.AtlasActivity?.init')),sandbox);
function run(code) { return vm.runInContext(code,sandbox); }
run(`ui.serverReachable=true;ui.lastStateAt=Date.now();
 ui.data={preferences:{timeframe:'M15'},data_source:'INDEPENDENT FOREX FEED',
 provider:{configured:true,status:'connected',generation:1,forming_candles:{}},
 opportunity_analysis:{opportunities:{EURUSD:{action:'WAIT',drawings:{lines:[],zones:[]}}}},
 market_context:{EURUSD:{source:'live',max_quote_age_seconds:90,quote:{symbol:'EURUSD',price:1.12,
 timestamp:Date.now()/1000,received_at:Date.now()/1000,timestamp_kind:'provider_tick'}}},
 market_data:{EURUSD:Array.from({length:90},(_,i)=>({timestamp:Date.now()/1000-(90-i)*900,
 open:1.1+i*.0001,high:1.101+i*.0001,low:1.099+i*.0001,close:1.1005+i*.0001,
 volume:null,volume_kind:'unavailable'}))},chart_features:{},chart_annotations:{}};
 ui.data.chart_features.EURUSD=ui.data.market_data.EURUSD.map(bar=>({timestamp:bar.timestamp,
 closed_at:bar.timestamp+900,ema50:bar.close,ema100:bar.close-.001,macd:.0001,
 macd_signal:.00008,macd_hist:.00002,momentum10:.0003}));renderChart();`);
const svg = () => node('chart-container').querySelector('svg');
assert(svg(),'actual renderer mounts a chart');
assert(Object.isFrozen(indicator.theme),'shared export-safe theme is immutable');
assert.equal(indicator.theme.background,'#101015');
const first = svg();
run('renderChart()'); assert(svg()===first,'unchanged render retains the interactive SVG');
run('ui.data=JSON.parse(JSON.stringify(ui.data));ui.lastStateAt=Date.now();renderChart()');
assert(svg()===first,'equivalent poll snapshots retain SVG despite new object identities');
function changes(code, message) {
  const before = svg(); run(code+';renderChart()');
  assert(svg()); assert(svg()!==before,message);
  const after = svg(); run('renderChart()'); assert(svg()===after,message+' then stabilizes');
}
changes('ui.data.market_context.EURUSD.quote.price+=.0001','real quote update invalidates');
changes('ui.data.market_data.EURUSD[30].high+=.0003','in-place candle correction invalidates');
changes('ui.data.chart_features.EURUSD[30].ema50+=.0004','changed feature content invalidates');
changes('ui.data.chart_annotations.EURUSD={ichimoku:{displacement:26}}','changed annotation invalidates');
changes('view().offset=10','historical pan invalidates');
changes('view().priceScale=1.5','price scale invalidates');
node('show-momentum').checked = true; changes('','indicator control invalidates');
assert(node('chart-container').querySelectorAll('text').some(item=>item.textContent==='Momentum 10 · close difference'));
store.set('atlas.chart.drawings.EURUSD',JSON.stringify([{id:'fixture-drawing',kind:'level',
  points:[{timestamp:1794380000,price:1.103}],timeframe:'M15',color:'#abcdef',label:'My fixture level'}]));
changes('','saved drawing invalidates');
assert(node('chart-container').querySelectorAll('line').some(item=>item.attributes.stroke==='#abcdef'),
  'explicit user drawing colour is preserved');
changes("ui.selectedDrawing='fixture-drawing'",'drawing selection invalidates');
changes("ui.firstPoint={timestamp:1794380000,price:1.103}",'pending drawing anchor invalidates');
changes("ui.data.provider.forming_candles.EURUSD={timestamp:Date.now()/1000,open:1.12,high:1.121,low:1.119,close:1.1205}",
  'real forming candle invalidates');
now += 11000;
changes('','freshness transition invalidates');
assert.equal(node('chart-source-label').dataset.source,'stale');
now += 900000;
changes('','quiet completion boundary invalidates');
changes("ui.data.market_context.EURUSD.source='history'",'source mode invalidates');
changes('ui.serverReachable=false','engine disconnect invalidates');
changes("ui.data.preferences.timeframe='M5'",'timeframe invalidates');
changes("ui.selected='GBPUSD';ui.data.market_data.GBPUSD=ui.data.market_data.EURUSD;ui.data.market_context.GBPUSD={source:'history'}",
  'market selection invalidates');
const rendered = JSON.stringify(node('chart-container'),(key,value)=>key==='parentNode'?undefined:value);
assert(!/NaN|Infinity/.test(rendered),'redesigned chart output stays finite');
const narrowLabels=new Node('g'),longStudy='ZigZag · confirmed close swings · 2×ATR';
indicator.draw({lines:[{points:[{timestamp:0,price:1},{timestamp:1,price:2}],color:'#fff',label:longStudy}]},
 {layer:narrowLabels,sv:(tag,attributes,text)=>{const result=new Node(tag);result.attributes=attributes;result.textContent=text||'';return result;},
 x:value=>100+value,y:value=>value,maxLabelWidth:65});
assert(narrowLabels.querySelector('text').textContent.endsWith('…'),'narrow view truncates only the printed study name');
assert.equal(narrowLabels.querySelector('path').attributes['aria-label'],longStudy);
assert(narrowLabels.querySelectorAll('title').every(item=>item.textContent===longStudy),'full study names survive as hover titles');
for (const width of [320,390,768,960]) {
  node('chart-container').clientWidth=width;
  changes('','container width '+width+' invalidates chart');
  assert.equal(Number(svg().attributes.width),width,'SVG uses readable native viewport width');
  assert.equal(Number(svg().attributes.height),run('ui.chart.h'),'SVG retains native pane height');
  assert.equal(node('chart-container').style.height,'auto');
  assert.equal(run(`{const chart=ui.chart,index=15,xx=chart.pad.left+(index+.5)*chart.bw;
    Math.abs(chart.timeAt(xx)-chart.data[index].timestamp)<.001;}`),true,'timestamp/point mapping survives viewport '+width);
  const point=run(`({x:ui.chart.pad.left+15.5*ui.chart.bw,y:ui.chart.pad.top+ui.chart.ph/2,
    timestamp:ui.chart.data[15].timestamp})`);
  svg().listeners.pointermove({clientX:point.x,clientY:point.y});
  assert(node('chart-tooltip').textContent.startsWith(run('date('+point.timestamp+')')),'hover selects the same observed candle at width '+width);
  assert(!/NaN|Infinity/.test(JSON.stringify(node('chart-container'),(key,value)=>key==='parentNode'?undefined:value)));
}
const beforeKeyboard=run('view().offset');
svg().listeners.keydown({key:'ArrowLeft',preventDefault(){}});
assert(run('view().offset')>beforeKeyboard,'keyboard panning still moves history');
run("ui.drawing='level';ui.firstPoint=null;$('drawing-snap').checked=false;renderChart()");
const drawPoint=run(`({x:ui.chart.pad.left+ui.chart.pw*.4,y:ui.chart.pad.top+ui.chart.ph*.4,
 price:ui.chart.max-.4*(ui.chart.max-ui.chart.min)})`);
svg().listeners.click({clientX:drawPoint.x,clientY:drawPoint.y});
const saved=JSON.parse(store.get('atlas.chart.drawings.GBPUSD'));
assert(Math.abs(saved.at(-1).points[0].price-drawPoint.price)<1e-10,'drawing price mapping remains exact after responsive resizing');
run(`ui.stockSelected='AAPL';ui.data.stocks={source:'History fixture',rows:[{symbol:'AAPL',as_of:Date.now()/1000}],
 histories:{AAPL:ui.data.market_data.GBPUSD.map((bar,index)=>({...bar,volume:100+index}))}};`);
for (const width of [320,390,768,960]) {
  node('stock-chart').clientWidth=width;
  run('renderStockChart()');const stockSvg=node('stock-chart').querySelector('svg');
  assert.equal(Number(stockSvg.attributes.width),width);
  assert.equal(Number(stockSvg.attributes.height),420);
  assert(stockSvg.querySelectorAll('text').some(item=>item.textContent==='Volume · traded shares on this source'));
  assert(stockSvg.querySelectorAll('text').some(item=>item.children.some(child=>child.tagName==='title')),'date range keeps full timestamp tooltip');
  run('renderStockChart()');assert(node('stock-chart').querySelector('svg')===stockSvg,'unchanged stock chart retains its SVG');
  assert(!/NaN|Infinity/.test(JSON.stringify(stockSvg,(key,value)=>key==='parentNode'?undefined:value)));
}
node('chart-container').clientWidth=320;node('show-pivots').checked=true;
run(`ui.selected='EURUSD';ui.drawing=null;ui.firstPoint=null;view().offset=0;view().visible=80;
 ui.data.market_context.EURUSD.quote.price=1.106;
 ui.data.chart_features.EURUSD.forEach(row=>Object.assign(row,{pivot_status:'available',pivot_p:1.106,
 pivot_context:{available_at:0,for_session_start:0,for_session_end:Date.now()/1000+86400}}));
 ui.data.opportunity_analysis.opportunities.EURUSD.drawings.lines=['Boundary A with a long descriptive title','Boundary B with another descriptive title'].map(label=>
 ({kind:'resistance',label,points:[{timestamp:ui.data.market_data.EURUSD.at(-1).timestamp-1800,price:1.106},
 {timestamp:ui.data.market_data.EURUSD.at(-1).timestamp+1500,price:1.106}]}));renderChart();`);
const plot=svg().querySelectorAll('g').find(item=>item.attributes['clip-path']==='url(#chart-area)');
const coincidentNames=['Pivot P','Boundary A with a long descriptive title','Boundary B with another descriptive title'];
const coincidentPaths=plot.querySelectorAll('path').filter(item=>coincidentNames.includes(item.attributes['aria-label']));
assert.equal(coincidentPaths.length,3,'shared collision pass retains every indicator and auto-analysis line');
assert(coincidentPaths.every(item=>item.querySelector('title')),'all coincident lines retain full hover titles');
const visibleNames=plot.querySelectorAll('text').filter(item=>item.attributes.visibility!=='hidden'&&coincidentNames.includes(item.querySelector('title')?.textContent));
assert.equal(visibleNames.length,1,'one shared collision pass suppresses overlapping helper and auto-analysis printed names');
const note=svg().querySelectorAll('text').find(item=>item.attributes['data-wrapped-note']==='volume-unavailable');
const noteLines=note.querySelectorAll('tspan');
assert(noteLines.length>=2&&noteLines.length<=3,'missing volume explanation wraps into native readable SVG lines');
assert.equal(noteLines.map(item=>item.textContent).join(' '),'No volume values are invented. Spot Forex has no single consolidated volume feed.');
const plotWidth=run('ui.chart.pw');
assert(noteLines.every(item=>item.textContent.length*10*.58<=plotWidth-10),'wrapped lines stay within the mobile plot width');
run('ui.data.market_context.EURUSD.quote.price=ui.chart.max-(ui.chart.max-ui.chart.min)*.4;renderChart()');
const badge=svg().querySelectorAll('g').find(item=>item.attributes['data-current-price-badge']==='true');
assert(badge,'observed price has a distinct axis badge');
const badgeBackground=badge.querySelector('rect'),badgeText=badge.querySelector('text');
assert.equal(badgeBackground.attributes.fill,indicator.theme.background,'opaque badge masks the older grid label');
assert.equal(badgeText.attributes.fill,indicator.theme.text);
const gridValue=svg().children.filter(item=>item.tagName==='text'&&Number(item.attributes.x)===run('ui.chart.w-ui.chart.pad.right+10'))
 .sort((a,b)=>Math.abs(Number(a.attributes.y)-Number(badgeText.attributes.y))-Math.abs(Number(b.attributes.y)-Number(badgeText.attributes.y)))[0];
assert(Number(badgeBackground.attributes.y)<=Number(gridValue.attributes.y)-11&&
 Number(badgeBackground.attributes.y)+Number(badgeBackground.attributes.height)>=Number(gridValue.attributes.y),
 'badge covers the colliding grid value while leaving the exact observed price readable');
run('wire()');
const frameCount=frames.size;
windowEvents.resize();windowEvents.resize();
assert.equal(frames.size,frameCount+1,'rapid resize events coalesce into one frame');
for(const [id,callback] of [...frames]){frames.delete(id);callback();}
const beforePan=run('view().offset');
node('chart-container').listeners.pointerdown({pointerId:1,pointerType:'mouse',button:0,clientX:100,clientY:150,shiftKey:false});
node('chart-container').listeners.pointermove({pointerId:1,clientX:140,clientY:150,preventDefault(){}});
assert(run('view().offset')>beforePan,'pointer panning still maps correctly after resize');
node('chart-container').listeners.pointerup({pointerId:1});
run("showPage('settings')");
assert.equal(navigation.find(item=>item.dataset.page==='settings').getAttribute('aria-current'),'page');
sandbox.location.hash='#workspace-main'; windowEvents.hashchange();
assert.equal(run('ui.page'),'settings','skip link keeps the selected workspace instead of routing to Find');
assert.equal(navigation.find(item=>item.dataset.page==='settings').getAttribute('aria-current'),'page');
sandbox.location.hash='#stocks'; windowEvents.hashchange();
assert.equal(run('ui.page'),'stocks','normal hash navigation still works');
assert.equal(navigation.find(item=>item.dataset.page==='stocks').getAttribute('aria-current'),'page');
assert.equal(navigation.find(item=>item.dataset.page==='settings').getAttribute('aria-current'),undefined);
console.log('Real chart renderer: unchanged polling identity, corrected data, tick/forming changes, controls, drawings, freshness, boundaries and source transitions passed.');
console.log('Accessible navigation: selected state follows routing; skip-to-content preserves the selected workspace.');
console.log('Responsive charts: native 320/390/768/960px SVGs, finite geometry, stable stock/FX polling, hover/drawing coordinates, keyboard/pointer pan and coalesced resize passed.');
console.log('Mobile annotations: shared collision suppression retains every line/title, missing-volume text wraps in bounds, and the opaque observed-price badge covers grid labels.');
