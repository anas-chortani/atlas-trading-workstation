'use strict';
/* Artificial geometry fixtures only; no data provider, prices or active DB. */
const assert = require('node:assert/strict');
const {segments, createModel, draw} = require('../src/trading_agent/web/indicator-chart.js');
const base = 1790006400, step = 900;
const all = Array.from({length:100},(_,index)=>({timestamp:base+index*step,close:100+index/10}));
const rows = all.map((bar,index)=>({timestamp:bar.timestamp,closed_at:bar.timestamp+step,
  ichimoku_tenkan9:index>=8?100+index/10:null,ichimoku_kijun26:index>=25?99+index/10:null,
  ichimoku_span_a:index>=25?101+index/10:null,ichimoku_span_b:index>=51?98+index/10:null,
  ichimoku_cloud_a:index>=51?101+(index-26)/10:null,ichimoku_cloud_b:index>=77?98+(index-26)/10:null}));
const point=(index,price)=>({timestamp:base+index*step,price});
assert.deepEqual(segments([point(0,1),null,point(2,2),point(3,3)],step),[[point(0,1)],[point(2,2),point(3,3)]]);
assert.equal(segments([point(0,1),point(3,3)],step).length,2,'unobserved intervals split paths');
assert.equal(segments([point(0,NaN),point(1,Infinity),point(2,2)],step).length,1);

const annotations={zigzag:{confirmed_pivots:[
  {...point(10,100),type:'LOW',confirmed_at:base+21*step,confirmed_bar_timestamp:base+20*step},
  {...point(40,120),type:'HIGH',confirmed_at:base+51*step,confirmed_bar_timestamp:base+50*step},
  {...point(70,50),type:'LOW',confirmed_at:base+151*step,confirmed_bar_timestamp:base+150*step}]},
  fibonacci:{levels:[{ratio:0,price:99999}]}};
const options={all,data:all.slice(80),rows,annotations,step,atLatest:true,toggles:{ichimoku:true,zigzag:true,fibonacci:true}};
const original=JSON.stringify(options),model=createModel(options);
assert.equal(JSON.stringify(options),original,'geometry does not mutate candle/annotation inputs');
assert.equal(model.forwardBars,27);
assert.equal(model.confirmedPivots.length,2,'future confirmations do not become visible');
const fib=model.lines.filter(line=>line.label.startsWith('Fib '));
assert.equal(fib.length,7);
assert.equal(fib[0].points[0].price,120);
assert(fib.every(line=>line.points[0].timestamp>=base+51*step),'Fib levels begin after anchor confirmation, not at its earlier extreme');
assert.equal(fib.at(-1).points[0].price,100);
assert.equal(fib.find(line=>line.label.startsWith('Fib 61.8')).points[0].price,107.64);
assert(!model.values.includes(99999),'latest future Fibonacci context cannot bypass as-of anchors');
assert(model.cloud.some(pair=>pair[1].projected));
assert(model.cloud.filter(pair=>pair[1].projected).every(pair=>pair[1].origin<=all.at(-1).timestamp));
assert(model.cloud.every(pair=>[pair[0].a,pair[0].b,pair[1].a,pair[1].b].every(Number.isFinite)));

const past=createModel({...options,data:all.slice(10,35),atLatest:false});
assert.equal(past.confirmedPivots.length,1);
assert.equal(past.forwardBars,0);
assert(!past.lines.some(line=>line.label.startsWith('Fib ')));
assert(past.notes.some(note=>note.includes('waiting for two')));
const forming={timestamp:base+100*step,close:999,forming:true};
const withForming=createModel({...options,all:[...all,forming],data:[...all.slice(80),forming]});
assert.equal(withForming.asOf,base+100*step);
assert(!withForming.values.includes(999),'forming candle cannot supply a study value');

const pivotRows=rows.map(row=>({...row,pivot_status:'available',pivot_p:105,pivot_r1:106,pivot_s1:104,
  camarilla_h4:107,camarilla_l4:103,pivot_context:{available_at:base,for_session_start:base,
    for_session_end:base+86400*2,period_start:base-86400,period_end:base}}));
const pivots=createModel({...options,rows:pivotRows,toggles:{pivots:true,camarilla:true}});
assert(pivots.lines.some(line=>line.label==='Pivot P'));
assert(pivots.lines.some(line=>line.label==='Camarilla H4'));
assert(pivots.lines.every(line=>line.points[0].timestamp>=all[80].timestamp));
const notKnown=createModel({...options,rows:pivotRows.map(row=>({...row,pivot_context:{...row.pivot_context,available_at:base+200*step}})),toggles:{pivots:true}});
assert.equal(notKnown.lines.length,0,'unknown prior-session values are not drawn early');
const absent=createModel({...options,rows:rows.map(row=>({...row,pivot_status:'unavailable',pivot_context:{unavailable_reason:'Missing full prior session.'}})),toggles:{camarilla:true}});
assert(absent.notes.some(note=>note.includes('Missing full prior session')));

const chikou=createModel({...options,data:all.slice(60,80),toggles:{chikou:true},atLatest:false});
assert(chikou.notes.some(note=>note.includes('visual')));
assert(chikou.lines.every(line=>line.points.every(point=>point.timestamp<=all[53].timestamp)));
const rendered=[];
const svgNode=(tag,attrs,text)=>({tag,attrs,text,children:[],append(value){this.children.push(value);}});
draw(model,{layer:{append:value=>rendered.push(value)},sv:svgNode,x:value=>(value-base)/step,y:value=>200-value});
assert(rendered.some(item=>item.tag==='polygon'));
assert(rendered.some(item=>item.tag==='path'));
assert(!JSON.stringify(rendered).match(/NaN|Infinity/));
const onlyCloud=[];
draw(model,{layer:{append:value=>onlyCloud.push(value)},sv:svgNode,x:value=>value,y:value=>value,phase:'cloud'});
assert(onlyCloud.every(item=>item.tag==='polygon'));
const dense=[];
draw({lines:[{points:[point(0,100),point(1,100)],color:'#fff',label:'Pivot P'},
  {points:[point(0,100.1),point(1,100.1)],color:'#fff',label:'Fib 50%'}]},
  {layer:{append:value=>dense.push(value)},sv:svgNode,x:value=>(value-base)/step*100,y:value=>value});
const densePaths=dense.filter(item=>item.tag==='path');
assert.equal(densePaths.length,2,'colliding names must never remove an indicator level');
assert.equal(dense.filter(item=>item.tag==='text').length,1,'dense printed names are suppressed instead of overlapping');
assert.deepEqual(densePaths.map(item=>item.attrs['aria-label']),['Pivot P','Fib 50%']);
assert(densePaths.every(item=>item.attrs['data-indicator-label']&&item.children.some(child=>child.tag==='title'&&child.text===item.attrs['aria-label'])));
const separated=[];
draw({lines:[{points:[point(0,100),point(1,100)],color:'#fff',label:'Pivot P'},
  {points:[point(0,150),point(1,150)],color:'#fff',label:'Camarilla H4'}]},
  {layer:{append:value=>separated.push(value)},sv:svgNode,x:value=>(value-base)/step*100,y:value=>value});
assert.equal(separated.filter(item=>item.tag==='text').length,2,'well-separated level names remain visible');
console.log('Indicator chart geometry: gaps, causal view, cloud projection, confirmed Fib, pivots, Chikou and SVG safety passed.');
