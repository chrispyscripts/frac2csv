(() => {
'use strict';
const button=document.createElement('button');button.id='change-view';button.textContent='Change View';button.setAttribute('aria-label','Change View to underground cluster');document.body.append(button);
const overlay=document.createElement('section');overlay.id='underground';overlay.setAttribute('aria-label','Underground cluster explorer');overlay.setAttribute('aria-hidden','true');overlay.inert=true;
overlay.innerHTML=`<canvas aria-label="Interactive surveyed well paths. Arrow keys move the view, Shift and the arrows turn and tilt it, plus and minus zoom. Select pads using the pad menu." tabindex="0"></canvas><div class="ug-head"><div><div class="ug-title">Below the surface</div><div class="ug-sub">Loading…</div></div><div class="ug-tools"><div class="ug-color" role="group" aria-label="Colour wells by"><span>Colour</span><button data-color="pad" aria-pressed="true">Pad</button><button data-color="gamma" aria-pressed="false" title="Colour the wells by their log data: gamma ray, rock type, porosity, oil shows or a log curve ([ and ] step through them)">Gamma</button><button data-color="metric" aria-pressed="false" title="Colour each stage by a measure from its treatment">Stage</button><button data-color="relation" aria-pressed="false" title="Colour the wells parent, child, co-completed or standalone">Parent/child</button><button data-color="date" aria-pressed="false" title="Colour the wells by when they were fracked">Date</button></div><button id="ug-quakes" type="button" aria-pressed="false" title="Earthquakes since 2013 (Earthquakes Canada, the BC Energy Regulator and the BC Seismic Research Consortium)">Quakes</button><button id="ug-qfilter" type="button" hidden aria-haspopup="dialog" aria-expanded="false" title="Filter the earthquakes: dates, magnitude, undetermined depths">Filter</button><button id="ug-geo" type="button" hidden aria-haspopup="dialog" aria-expanded="false" title="The Alberta Geological Survey's formation models under these wells: the Duvernay and the Leduc shelf it ends against, the Montney, the Cardium and the provincial framework's units">Layers</button><button id="ug-fluor" type="button" hidden aria-pressed="false" title="Fluorescence in the samples: light up where each well's sample descriptions saw it (F)">Fluorescence</button><button id="ug-all">All pads</button><button id="ug-reset">Reset camera</button><button id="ug-png" type="button" title="Save this view as a PNG image">PNG</button><button id="ug-back">Surface view ↗</button></div></div><aside class="ug-panel"><label for="ug-pad">Explore the cluster</label><select id="ug-pad"><option value="">All pads</option></select><div id="ug-content" class="ug-summary">Loading directional surveys…</div></aside><div class="ug-hint">Drag to orbit · Shift-drag / right-drag to pan · Scroll to zoom · Arrow keys move, Shift + arrows turn and tilt, + / − zoom · Click a pad to lock on<br>Survey geometry uses local surface-relative TVD; measured intervals are shown; treatment-stage matching is unverified.</div><div class="ug-tip"></div><div class="ug-legend" hidden></div>`;
document.body.append(overlay);
const padPage=document.createElement('iframe');padPage.className='ug-pad-page';padPage.title='Pad data';padPage.hidden=true;overlay.append(padPage);
const returnButton=document.createElement('button');returnButton.id='ug-return';returnButton.textContent='← Back to underground';returnButton.hidden=true;overlay.querySelector('.ug-tools').prepend(returnButton);

const canvas=overlay.querySelector('canvas'),ctx=canvas.getContext('2d'),tip=overlay.querySelector('.ug-tip'),padMenu=overlay.querySelector('select'),content=overlay.querySelector('#ug-content');
let entryCamera=null;
let data=null,active=false,pad=null,well=null,stage=null,interval=null,hits=[],hover=null,width=0,height=0,drag=null,raf=0,colorBy='pad',gamma=null,quakes=null,showQuakes=false;
const camera={yaw:-.5,pitch:.4,scale:.085,target:[0,-1000,0],pan:[110,20]},goal={scale:.085,target:[0,-1000,0]};
// the AGS formation layers under the area (geo-models.js), and the fluorescence highlight
const SM=window.StratumModels;let geo=null,geoP=null,geoFocus=null,showFluor=false,geoIds=SM?SM.chosen():new Set();
// Gamma ray, low API (cleaner rock) to high (shalier), in the colours chosen in
// gamma-palettes.js (amber, viridis, sand to shale, cool to warm about the median);
// every step clears 2.3:1 on the backdrop, so a low reading never reads as a
// missing one; missing is dashed slate.
const GAMMA_N=24,SG=window.StratumGamma;
let GAMMA_RAMP=SG.stops();
// the scene's own inks, for the theme on screen (theme.js): the light one draws dark on pale
const UGK={dark:{grid:'#397082',gridA:[.22,.09],depth:'#7695a5',neutral:'#d6e6ee',none:'#6b8290',lit:'#5ee2d0',on:'#ffffff',padOn:'#e6fff7',padRing:'#b4ebef',glow:1,quake:'#ff5fa2',base:'#29404c',mut:'#93adb9',hl:'#ffffff'},
 light:{grid:'#4f7584',gridA:[.3,.12],depth:'#566b78',neutral:'#3d4f5b',none:'#7b8e9a',lit:'#0d8577',on:'#14212b',padOn:'#14212b',padRing:'#ffffff',glow:0,quake:'#d6336c',base:'#d3dde4',mut:'#566b78',hl:'#14212b'}};
const isDark=()=>typeof document!=='undefined'&&!!document.documentElement&&!!document.documentElement.dataset&&document.documentElement.dataset.theme==='dark';
let UK=UGK[isDark()?'dark':'light'];
const padColor=i=>typeof window!=='undefined'&&window.StratumTheme?StratumTheme.padColor(i):PAD_COLORS[i%PAD_COLORS.length];
let GAMMA_INK=SG.steps(GAMMA_N);
// (at the bottom of the map, in the middle: cluster-underground.css)
function positionButton(){const on=map.getZoom()>=12;button.classList.toggle('visible',on);if(on&&region&&!button.disabled&&!active){const n=areaIds().length;button.textContent=n?'Change View · '+n+' pad'+(n>1?'s':''):'Change View';}}
map.on('zoom',positionButton);map.on('moveend',positionButton);positionButton();
// The region: every pad's position, so the 3D view can take whichever pads the
// map is showing. A pad's wells are fetched only when an area containing it opens.
let region=null,areaTitle='Below the surface',areaName='';
const SL=window.StratumLogs;
// (with the pads of files dropped on the map, kept in this browser: drop-store.js)
const SD=window.StratumDrop,isDrop=id=>!!(SL&&SL.isDropPad&&SL.isDropPad(id));
const regionReady=Promise.all([fetch('data/region/index.json').then(r=>{if(!r.ok)throw Error('Unable to load the region');return r.json()}),SL?SL.skReady:null,SD?SD.ready.catch(()=>null):null]).then(([d,sk,dr])=>{if(sk)d.pads=d.pads.concat(sk.pads);if(dr)d.pads=d.pads.concat(dr.indexPads);region=d;positionButton();return d});
addEventListener('stratum:dropped',e=>{if(!region)return;region.pads=region.pads.filter(p=>!isDrop(p.id)).concat(e.detail.indexPads||[]);for(const k of [...padCache.keys()])if(isDrop(k))padCache.delete(k)});
const padCache=new Map(),AREA_MAX=30;
function fetchPad(id){if(!padCache.has(id))padCache.set(id,fetch(SL?SL.padUrl(id):'data/region/pads/'+encodeURIComponent(id)+'.json').then(r=>{if(!r.ok)throw Error('pad '+id);return r.json()}));return padCache.get(id)}
const padDist=(a,lat,lon)=>Math.hypot(a.lat-lat,(a.lon-lon)*Math.cos(lat*Math.PI/180))*111.32;
// the map's setting: only wells with treatment charts, or every well
const chartedOnly=()=>!!(window.stratumWells&&window.stratumWells.chartedOnly());
const shownPads=()=>chartedOnly()?region.pads.filter(p=>p.curves||p.logs||isDrop(p.id)):region.pads;
// the pads in the map's view, nearest its centre first, at most AREA_MAX of them
// so the scene stays legible; an empty view takes the nearest few instead
function areaIds(){if(!region)return[];const b=map.getBounds(),c=map.getCenter(),near=p=>padDist(p,c.lat,c.lng);let ps=shownPads().filter(p=>b.contains([p.lon,p.lat]));if(!ps.length)ps=shownPads().slice().sort((x,y)=>near(x)-near(y)).slice(0,6);return ps.sort((x,y)=>near(x)-near(y)).slice(0,AREA_MAX).map(p=>p.id)}
// the pads around one pad, for opening the 3D view on it from the map
function idsAround(id,km=4){const c=region&&region.pads.find(p=>p.id===id);if(!c)return[];return shownPads().filter(p=>padDist(p,c.lat,c.lon)<=km).sort((x,y)=>padDist(x,c.lat,c.lon)-padDist(y,c.lat,c.lon)).slice(0,AREA_MAX).map(p=>p.id)}
async function loadArea(ids){await regionReady;const entries=ids.map(id=>region.pads.find(p=>p.id===id)).filter(Boolean);if(!entries.length)throw Error('No pads in this area');
 const raw=await Promise.all(entries.map(e=>fetchPad(e.id)));
 // copies: the scene writes points, colours and caches onto its pads
 let pads=raw.map(p=>structuredClone(p));if(chartedOnly()){pads.forEach(p=>{if(!isDrop(p.id))p.wells=p.wells.filter(w=>w.well.curves||w.well.logs)});pads=pads.filter(p=>p.wells.length);if(!pads.length)throw Error('No wells with treatment charts in this area')}
 if(data&&pad)selectPad('');rackLayer.replaceChildren();well=null;stage=null;interval=null;hover=null;
 const d={pads};data=d;
 const lat0=d.pads.reduce((a,p)=>a+p.lat,0)/d.pads.length,lon0=d.pads.reduce((a,p)=>a+p.lon,0)/d.pads.length;
 const xy=(lon,lat)=>[(lon-lon0)*111320*Math.cos(lat0*Math.PI/180),(lat-lat0)*111320];d.xy=xy;
 while(padMenu.options.length>1)padMenu.remove(1);
 d.pads.forEach((p,i)=>{p.ci=i;p.color=padColor(i);const [x,z]=xy(p.lon,p.lat);p.point=[x,0,z];p.wells.forEach(w=>{const [wx,wz]=xy(w.well.lon,w.well.lat),t=w.trajectory;w.points=t.md.map((m,j)=>[wx+t.ew[j],-t.tvd[j],wz+t.ns[j]]).filter(q=>q.every(Number.isFinite));w.pad=p;w.depth_intervals=(w.depth_intervals||[]).filter(d=>d.top_m!=null).map(d=>({...d,point:pointAt(w,(d.top_m+(d.base_m??d.top_m))/2)}));});const opt=document.createElement('option');opt.value=p.id;opt.textContent=p.name+' · '+p.wells.length+' wells';padMenu.append(opt);});
 // the grid reaches past the furthest well, and down past the deepest
 const pts=d.pads.flatMap(p=>p.wells.flatMap(w=>w.points));d.gridR=Math.max(6000,Math.ceil(Math.max(...pts.map(q=>Math.max(Math.abs(q[0]),Math.abs(q[2]))))/1000)*1000+1000);d.gridD=Math.max(3000,Math.ceil(-Math.min(...pts.map(q=>q[1]))/1000)*1000);
 d.lat0=lat0;d.lon0=lon0;geo=null;geoP=null;fluorPrep(d);if(geoIds.size)ensureGeo();
 const fields={};entries.forEach(e=>{if(e.field)fields[e.field]=(fields[e.field]||0)+e.wells});const top=Object.entries(fields).sort((a,b)=>b[1]-a[1])[0];
 const skArea=SL&&entries.every(e=>(SL.isSkPad||SL.isLocalPad)(e.id)),dropArea=entries.length&&entries.every(e=>isDrop(e.id));areaTitle=(top?top[0]+' area':dropArea?'Your file\u2019s wells near '+entries[0].name:skArea?'Well logs near '+entries[0].name:'This area')+' · Below the surface';
 overlay.querySelector('.ug-title').textContent=areaTitle;
 overlay.querySelector('.ug-sub').textContent=`${d.pads.length} pads / ${d.pads.reduce((n,p)=>n+p.wells.length,0)} surveyed well paths · metres`;
 if(gamma)attachGamma(gamma);
 if(quakes)attachQuakes();
 logType=SL?SL.pick(areaWells()):'gamma';logLabel();
 UGX.dom=null;asofRange();if(colorBy==='metric')ensureMetrics();if(colorBy!=='pad')renderLegend();
 return d;}
// ---------- Earthquakes ----------
// Natural Resources Canada's catalog. Each event is a ring on the surface at its
// epicentre, sized by magnitude; where the network solved a depth a dashed line
// drops to it (more than half are reported at a fixed 1, 5 or 10 km and get no
// line). Each is checked against the frac jobs drawn here: a well whose stages
// ran from a day before to a week before the event, within 5 km, is named.
let gmmr=null;fetch('data/seismic/gmmr.json').then(r=>r.ok?r.json():null).then(g=>{gmmr=g;if(data&&pad)renderPanel()}).catch(()=>{});
const quakesReady=fetch('data/seismic/events.json').then(r=>r.ok?r.json():null).then(q=>{quakes=q;if(data)attachQuakes()}).catch(e=>console.warn('quakes',e));
const DAY=864e5;
function attachQuakes(){if(!quakes||!data||!data.xy)return;
 const byWa={};data.pads.forEach(p=>p.wells.forEach(w=>byWa[String(w.well.wa).padStart(5,'0')]=w));
 // catalogue depths are below sea level; the scene measures down from the wellheads
 const elev=data.pads.flatMap(p=>p.wells).reduce((a,w,_,all)=>a+(w.well.elev_m||0)/all.length,0);
 data.quakes=quakes.rows.map(r=>{const [x,z]=data.xy(r[2],r[1]),m=r[11];const e={t:Date.parse(r[0]),date:r[0].slice(0,16).replace('T',' ')+' UTC',x,z,depth:r[3]==null?null:r[3]*1000+elev,mag:r[4],type:r[5],fixed:!!r[6]||r[3]==null,industry:!!r[7],src:r[8],herr:r[9],derr:r[10],match:m,matched:!!m,maj:r[12],min:r[13],az:r[14]};
  if(m){const w=byWa[m[0]];e.near=`coincides with the frac of WA ${m[0]}${w?' ('+w.pad.name+')':''}: stage ${m[1]} ${m[2]==='after'?'had ended '+m[3]+' min before':'was pumping'}, ${m[4]} km away`+(m[5]!=null?`, ${Math.abs(m[5])} m ${m[5]>0?'below':'above'} it`:'')}
  return e}).filter(e=>Math.abs(e.x)<=data.gridR&&Math.abs(e.z)<=data.gridR);}
// located on a local or regional velocity model (the consortium's relocations, the BCER catalogue): drawn firmer than Earthquakes Canada's km-scale fixes
const located=e=>e.src==='bcsrc'||e.src==='bcer';
function drawQuakes(){for(const e of data.quakes||[]){if(!SQ.pass(e)||(UGX.asOf!=null&&e.t>(UGX.asOf+1)*DAY))continue;const s=project([e.x,0,e.z]),r=3+Math.max(0,e.mag)*2.6;
  if(!e.fixed){const h=project([e.x,-e.depth,e.z]);ctx.setLineDash([2,3]);ctx.strokeStyle=UK.quake;ctx.globalAlpha=.55;ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(s[0],s[1]);ctx.lineTo(h[0],h[1]);ctx.stroke();ctx.setLineDash([]);ctx.globalAlpha=.9;ctx.fillStyle=UK.quake;ctx.beginPath();ctx.arc(h[0],h[1],2.2,0,Math.PI*2);ctx.fill();}
  ctx.globalAlpha=e.near?.5:located(e)?.32:.18;ctx.fillStyle=UK.quake;ctx.beginPath();ctx.arc(s[0],s[1],r,0,Math.PI*2);ctx.fill();ctx.globalAlpha=e.near?1:.75;ctx.strokeStyle=UK.quake;ctx.lineWidth=e.near?1.8:1;ctx.stroke();ctx.globalAlpha=1;
  hits.push({x:s[0],y:s[1],q:e,r:Math.max(6,r)});}}
overlay.querySelector('#ug-quakes').onclick=async e=>{showQuakes=!showQuakes;e.currentTarget.setAttribute('aria-pressed',String(showQuakes));qfButton.hidden=!showQuakes;if(!showQuakes)SQ.close();await quakesReady;if(data&&!data.quakes)attachQuakes();renderPanel()};
// the quake filter (quake-filter.js) is shared with the map and the well charts: one setting, every view
const SQ=window.StratumQuakes,qfButton=overlay.querySelector('#ug-qfilter');
const qfLabel=()=>{qfButton.textContent=SQ.active()?'Filter · on':'Filter';qfButton.classList.toggle('on',SQ.active())};qfLabel();
qfButton.onclick=e=>{if(!quakes)return;const rows=quakes.rows,days=rows.map(r=>r[0].slice(0,10)).sort(),mags=rows.map(r=>r[4]).filter(m=>m!=null),here=()=>data&&data.quakes||[];
 SQ.panel(e.currentTarget,{bounds:{first:days[0],last:days.at(-1),magMin:Math.min(...mags),magMax:Math.max(...mags)},count:f=>`${here().filter(q=>SQ.pass(q,f)).length} of ${here().length} here shown`})};
addEventListener('stratum:quakefilter',()=>{qfLabel();if(data&&showQuakes)renderPanel()});
// ---------- Geology layers (geo-models.js) ----------
// The AGS models under the area, sampled once per area when a layer is first
// asked for, and drawn before the wells (they stay in front). A well's mark is
// where it crosses a shown unit's top: where its log would meet the formation.
const geoBtn=overlay.querySelector('#ug-geo'),flBtn=overlay.querySelector('#ug-fluor');
if(SM)SM.ready.then(I=>{geoBtn.hidden=!I});
geoBtn.classList.toggle('on',geoIds.size>0);
function ensureGeo(){if(!SM||!data)return Promise.resolve(null);if(!geoP){const d=data,wells=d.pads.flatMap(p=>p.wells).map(w=>{const [x,z]=d.xy(w.well.lon,w.well.lat),kb=w.well.elev_m;return{x,z,kb:kb==null?NaN:+kb}});
 geoP=SM.area({lat0:d.lat0,lon0:d.lon0,R:d.gridR,wells}).then(a=>{if(data===d){geo=a;geoCross();if(geoIds.size)renderPanel()}return a}).catch(e=>{console.warn('geology layers',e);return null})}return geoP}
function geoCross(){if(!data)return;data.pads.forEach(p=>p.wells.forEach(w=>{w.geoX=geo&&geoIds.size?geo.crossings(w.points,geoIds).filter(c=>c.edge==='top'):[]}));
 // the depth grid reaches down past the deepest layer shown
 if(data.gridD0==null)data.gridD0=data.gridD;let deep=0;if(geo&&geoIds.size)for(const u of geo.units){if(!geoIds.has(u.id))continue;for(let v=0;v<u.base.length;v++)if(u.on[v])deep=Math.max(deep,-u.base[v])}
 data.gridD=Math.max(data.gridD0,Math.ceil(deep/1000)*1000)}
geoBtn.onclick=e=>{if(SM)SM.panel(e.currentTarget,ensureGeo(),{onFocus:id=>{geoFocus=id}})};
addEventListener('stratum:geolayers',e=>{geoIds=new Set(e.detail||[]);geoBtn.classList.toggle('on',geoIds.size>0);if(!data)return;if(geoIds.size)ensureGeo().then(()=>{geoCross();renderPanel()});else{geoCross();renderPanel()}});
// the MD at a point index of a well (its survey's), and at a crossing
const mdAt=(w,i,f=0)=>{const m=w.trajectory&&w.trajectory.md;if(!m||m.length!==w.points.length)return null;const a=m[Math.min(i,m.length-1)],b=m[Math.min(i+1,m.length-1)];return a+(b-a)*f};
function drawCross(w){for(const c of w.geoX){if(!geoIds.has(c.unit.id))continue;const a=project(c.q),r=4.5;ctx.beginPath();ctx.moveTo(a[0],a[1]-r);ctx.lineTo(a[0]+r,a[1]);ctx.lineTo(a[0],a[1]+r);ctx.lineTo(a[0]-r,a[1]);ctx.closePath();ctx.fillStyle=c.unit.c;ctx.fill();ctx.lineWidth=1.2;ctx.strokeStyle=UK.hl;ctx.globalAlpha=.9;ctx.stroke();ctx.globalAlpha=1;hits.push({x:a[0],y:a[1],w,p:w.pad,gx:c,r:7})}}
// ---------- Fluorescence in the samples (logs.js; scripts/build_fluor.py) ----------
// Each well's fluorescent runs as stretches of its path, lit in the
// fluorescence colours; with the highlight on, the wells without any fade.
function pathBetween(w,a,b){const n=Math.max(2,Math.min(40,Math.ceil((b-a)/5)));return Array.from({length:n+1},(_,i)=>pointAt(w,a+(b-a)*i/n)).filter(q=>q&&q.every(Number.isFinite))}
function fluorPrep(d){d.pads.forEach(p=>p.wells.forEach(w=>{const F=SL&&SL.fluor?SL.fluor(w):null;w.flTop=F?F.top:-1;w.flRuns=F&&w.trajectory&&w.trajectory.md&&w.trajectory.md.length>1?F.runs.map(([a,b,l])=>({a,b,l,pts:pathBetween(w,a,b)})).filter(r=>r.pts.length>1):[]}));
 flBtn.hidden=!d.pads.some(p=>p.wells.some(w=>w.fluor));if(flBtn.hidden&&showFluor)setFluor(false)}
function setFluor(on){showFluor=!!on;flBtn.setAttribute('aria-pressed',String(showFluor));if(data)renderPanel()}
flBtn.onclick=()=>setFluor(!showFluor);
function drawFluor(w,sel){const dk=isDark();for(const r of w.flRuns){const c=SL.ink('fluor',r.l);ctx.save();ctx.lineCap='round';
  if(dk){ctx.shadowColor=c;ctx.shadowBlur=r.l>=3?18:r.l>=2?11:6;path(r.pts,c,(sel?10:7)+r.l,.3)}else path(r.pts,'#ecff3d',(sel?11:8)+r.l,.7);
  ctx.shadowBlur=0;path(r.pts,c,(sel?4.4:2.6)+r.l*.5,1);ctx.restore();
  for(let i=0;i<r.pts.length;i+=3){const a=project(r.pts[i]);hits.push({x:a[0],y:a[1],w,p:w.pad,fr:r,r:7})}}}
addEventListener('keydown',e=>{if(!active||e.metaKey||e.ctrlKey||e.altKey||(e.key!=='f'&&e.key!=='F')||/input|select|textarea/i.test((e.target&&e.target.tagName)||'')||flBtn.hidden)return;setFluor(!showFluor);e.preventDefault()});
const FL_WORD=l=>SL?SL.words('fluor',l).toLowerCase():'';
// what a hover adds: the fluorescence there, the layer the point is in
function geoTip(h){if(!h||!h.w)return'';const w=h.w;let s='';
 if(h.gx){const m=mdAt(w,h.gx.i,h.gx.f);return ` · enters the ${h.gx.unit.t} (AGS model) at ${fmt(-h.gx.q[1])} m TVD${m!=null?', '+fmt(m)+' m MD':''}`}
 if(h.fr)return ` · ${FL_WORD(h.fr.l)} in its samples, ${fmt(h.fr.a)}–${fmt(h.fr.b)} m MD`;
 const q=h.i!=null?w.points[h.i]:null;
 if(q&&geo){const u=(geoIds.size&&geo.unitAt(q,geoIds))||geo.unitAt(q,null);if(u)s+=` · in the ${u.t} (AGS ${u.detail?'model':'framework'})`}
 if(showFluor&&w.flTop>=0&&h.i!=null){const m=mdAt(w,h.i);const r=m!=null&&w.flRuns.find(r=>m>=r.a&&m<=r.b);s+=r?` · ${FL_WORD(r.l)} here`:w.flTop>=1?` · ${FL_WORD(w.flTop)} at its best in its samples`:' · no fluorescence stated in its samples'}
 return s}
// the panel's foot: fluorescence and the layers, for the area or the well picked
function extraPanel(){if(!data)return;const all=data.pads.flatMap(p=>p.wells);
 if(showFluor||(well&&well.flTop>=0)){const box=document.createElement('div');box.className='ug-fluor';
  if(well&&pad){const F=SL.fluor(well);if(F){const runs=F.runs;box.innerHTML=`<div class="ug-glabel">Fluorescence in its samples</div>`+(runs.length?`<div>${runs.slice(0,10).map(([a,b,l])=>`<div class="ug-flrow"><i style="background:${SL.ink('fluor',l)}"></i>${fmt(a)}–${fmt(b)} m MD · ${esc(FL_WORD(l))}</div>`).join('')}${runs.length>10?`<div class="ug-gsrc">and ${runs.length-10} more runs</div>`:''}</div>`:'<div>The samples described say no fluorescence.</div>')+`<div class="ug-gsrc">Read from ${F.n} sample description${F.n===1?'':'s'}${F.src.includes('printout')?' and show symbols on its printout':' in its logs and reports'}. Colour the well by it with the Gamma button’s menu (Fluorescence).</div>`;content.append(box)}}
  else if(!pad||!well){const ws=pad?pad.wells:all,by=[0,0,0,0];let d=0;ws.forEach(w=>{if(w.flTop>=0){d++;by[Math.max(0,w.flTop)]++}});box.innerHTML=`<div class="ug-glabel">Fluorescence in the samples</div><div>${fmt(by[1]+by[2]+by[3])} of ${fmt(ws.length)} wells ${pad?'on this pad':'here'} show it${by[1]+by[2]+by[3]?': '+[[3,'bright'],[2,'fluorescence'],[1,'weak or a cut alone']].filter(([l])=>by[l]).map(([l,t])=>fmt(by[l])+' '+t).join(', '):''}${by[0]?`; ${fmt(by[0])} described with none`:''}.</div>${SL.keyHtml('fluor')}<div class="ug-gsrc">${esc(SL.about('fluor'))} Wells with none described are faded. F turns it on and off.</div>`;content.append(box)}}
 if(geo&&geoIds.size){const shown=geo.units.filter(u=>geoIds.has(u.id));if(shown.length){const box=document.createElement('div');box.className='ug-geo';
  const cross=well&&pad&&well.geoX?well.geoX.filter(c=>geoIds.has(c.unit.id)):[],toe=well&&pad&&well.points.length?well.points[well.points.length-1]:null,lands=toe?geo.unitAt(toe,null):null;
  box.innerHTML=`<div class="ug-glabel">Geology layers</div>${shown.map(u=>`<div class="ug-flrow"><i style="background:${esc(u.c)}"></i>${esc(u.t)} <span class="ug-gsrc">${Math.round(u.share*100)}% of the area, about ${fmt(u.thick)} m thick</span></div>`).join('')}`+
   (cross.length?`<div class="ug-gsrc" style="margin-top:6px">This well ${cross.map(c=>{const m=mdAt(well,c.i,c.f);return `enters the ${esc(c.unit.t)} at ${fmt(-c.q[1])} m TVD${m!=null?' ('+fmt(m)+' m MD)':''}`}).join('; ')}.</div>`:'')+
   (lands?`<div class="ug-gsrc">Its toe lies in the ${esc(lands.t)} by the AGS ${lands.detail?'model':'framework'}${well.well.formation?' (filed as '+esc(well.well.formation)+')':''}.</div>`:'')+
   `<div class="ug-gsrc">${esc(SM.credit()).replace(/^Contains information/,'Contains information')} The shelf edge is drawn hard: where the Duvernay ends against the Leduc reefs and platform. Models are on a 500 m grid; a well’s own tops are the better depth.</div>`;content.append(box)}}
 else if(geoIds.size&&SM&&geoP){geoP.then(a=>{if(a&&!a.units.some(u=>geoIds.has(u.id))&&!content.querySelector('.ug-geo')){const box=document.createElement('div');box.className='ug-geo ug-gsrc';box.textContent='None of the geology layers chosen reach this area.';content.append(box)}})}}
// the PNG's key: the layers shown and the fluorescence highlight
function extraKey(c,x,y){c.font='12px system-ui,sans-serif';c.textBaseline='middle';let px=x;
 if(geo&&geoIds.size){geo.units.filter(u=>geoIds.has(u.id)).forEach(u=>{c.fillStyle=u.c;c.fillRect(px,y-5,12,10);c.fillStyle=UK.mut;c.fillText(u.t,px+16,y);px+=c.measureText(u.t).width+28});c.fillStyle=UK.mut;c.fillText('AGS models (AER / AGS, OGL – Alberta)',px,y);y+=20;px=x}
 if(showFluor&&SL){c.fillStyle=UK.mut;c.fillText('Fluorescence',px,y);px+=c.measureText('Fluorescence').width+12;SL.FLUOR_NAMES.slice(1).forEach((n,i)=>{c.fillStyle=SL.ink('fluor',i+1);c.fillRect(px,y-5,12,10);c.fillStyle=UK.mut;c.fillText(n,px+16,y);px+=c.measureText(n).width+30})}
 c.textBaseline='alphabetic'}

// Gamma is an extra layer: if it fails to load, the view still opens in pad colours.
const gammaReady=fetch('data/gamma.json').then(r=>r.ok?r.json():null).then(g=>{if(g){gamma=g;if(data)attachGamma(g)}}).catch(e=>console.warn('gamma layer',e)).then(()=>SL&&SL.skReady).then(sk=>{if(!gamma&&!sk){const b=overlay.querySelector('[data-color=gamma]');b.disabled=true;b.title='Gamma data unavailable'}});
function gammaBucket(v){return SG.bucket(v,gamma.scale,GAMMA_N)}
// another scheme chosen, here or in another window: recolour everything that shows gamma
addEventListener('stratum:gammapalette',()=>{GAMMA_RAMP=SG.stops();GAMMA_INK=SG.steps(GAMMA_N);UGX.ver++;if(gamma)attachGamma(gamma);if(data)renderPanel()});
// another kind of log data chosen, here or in another window (logs.js)
addEventListener('stratum:logtype',()=>{if(!SL)return;logType=SL.pick(areaWells());UGX.ver++;logLabel();renderLegend();if(data)renderPanel()});
// light or dark (theme.js): the pads take that theme's colours; the scene redraws on its next frame
addEventListener('stratum:theme',()=>{UK=UGK[isDark()?'dark':'light'];if(data)data.pads.forEach(p=>{p.color=padColor(p.ci)});UGX.ver++;renderLegend();if(data)renderPanel()});
// Each bin becomes one segment of the path between its two MD edges; segments are
// grouped by colour once here so a frame strokes one path per colour, not per bin.
function attachGamma(g){gamma=g;const bin=g.bin_m;if(data)data.pads.forEach(p=>p.wells.forEach(w=>{const x=g.wells[String(w.well.wa).padStart(5,'0')];if(!x)return;w.gmd0=x.md0;w.gbin=bin;w.gv=x.v;w.gruns=x.runs;w.gest=!!x.estimated;w.gfrom=x.from||[];w.gpts=x.v.concat([null]).map((_,i)=>pointAt(w,x.md0+i*bin));w.gby=GAMMA_INK.map(()=>[]);x.v.forEach((v,i)=>{if(v!=null)w.gby[gammaBucket(v)].push(i)})}));renderLegend();}
function renderLegend(){const L=overlay.querySelector('.ug-legend');if(colorBy==='metric'||colorBy==='relation'||colorBy==='date'){modeLegend(L);return}if(colorBy!=='gamma'){L.hidden=true;return}logLegend(L);L.hidden=false;placeLegend();}
// ---------- Colour by log data: gamma, rock type, porosity, oil shows, a curve (logs.js) ----------
// Each well's run of the type chosen is cut into segments along its path, one per
// bin, grouped by colour once (cached with UGX.ver) so a frame strokes a path per colour.
let logType='gamma';
const areaWells=()=>data?data.pads.flatMap(p=>p.wells):[];
// gamma on a BC well keeps data/gamma.json's scale; a WellSight log's runs, the Saskatchewan set's
const logScale=(w,k)=>SL?SL.scale(k,w&&!w.logs&&gamma?gamma.scale:null):gamma&&gamma.scale;
function logRun(w){const k=logType;if(w.lr&&w.lr.k===k&&w.lr.ver===UGX.ver)return w.lr;const t=SL?SL.track(w,k):(w.gv?{md0:w.gmd0,bin:w.gbin,v:w.gv,est:w.gest}:null);
 if(!t)return w.lr={k,ver:UGX.ver,t:null};const sc=logScale(w,k),pts=t.v.concat([null]).map((_,i)=>pointAt(w,t.md0+i*t.bin)),by=new Map();
 t.v.forEach((v,i)=>{if(v==null)return;const c=SL?SL.ink(k,v,sc):GAMMA_INK[gammaBucket(v)];if(!c)return;if(!by.has(c))by.set(c,[]);by.get(c).push(i)});
 return w.lr={k,ver:UGX.ver,t,pts,by,sc}}
function logLabel(){const b=overlay.querySelector('[data-color=gamma]');if(b&&SL)b.textContent=SL.def(logType).short}
function setLogType(k){logType=k;UGX.ver++;logLabel();renderLegend();if(data)renderPanel()}
function logLegend(L){const all=areaWells(),k=logType,d=SL?SL.def(k):{t:'Gamma ray'},has=all.filter(w=>logRun(w).t),est=has.filter(w=>w.lr.t.est).length,bc=all.some(w=>!w.logs);
 L.innerHTML=`<div class="ug-glabel">Wells coloured by ${esc(lower(d.t))}</div>`;
 if(SL)L.append(SL.menu({types:SL.available(all),value:k,onPick:setLogType}));
 const key=document.createElement('div');key.className='ug-lkey';
 if(k==='gamma'&&bc&&gamma){const s=gamma.scale,E=gamma.estimate,n=has.length-est;key.innerHTML=`<div class="ug-gbar" style="background:linear-gradient(90deg,${GAMMA_RAMP.join(',')})"></div><div class="ug-gticks"><span>≤${s.lo}</span><span>${SG.PALETTES[SG.current()].diverging?'median '+s.p50:Math.round((s.lo+s.hi)/2)}</span><span>≥${s.hi} API</span></div><div class="ug-gticks ug-gends"><span>cleaner</span><span>shalier</span></div><div class="ug-gnone ug-gest"><i></i>Estimated from offset logs · ${est} wells</div><div class="ug-gnone"><i></i>No gamma · ${all.length-has.length} wells</div><div class="ug-gfoot">${n} measured (LAS logs from the BCER eLibrary)${est&&E?`; ${est} estimated: neighbours' gamma at the same subsea depth, smoothed to ${E.smoothed_m} m. Tested on ${E.tested} logged wells, an estimate's lateral level is off by ${E.level_mae} API on average`:''}. Scale spans the laterals (P2–P98).</div>`}
 else{const w0=has[0]||all[0];key.innerHTML=(SL?SL.keyHtml(k,logScale(w0,k),SL.rocksIn(all)):'')+(all.length>has.length?`<div class="ug-gnone"><i></i>Dashed: no ${esc(lower(d.t))} · ${all.length-has.length} of ${all.length} wells</div>`:'')+`<div class="ug-gfoot">${SL?esc(SL.about(k)):''}</div>`}
 L.append(key);
 const ramp=!SL||SL.def(k).kind==='ramp';if(ramp)key.querySelector('.ug-gbar,.lg-bar')?.after(SG.picker());}
// "Drill time (ROP)" -> "drill time (ROP)"
const lower=t=>/^[A-Z][a-z]/.test(t)&&!/^Duvernay\b/.test(t)?t[0].toLowerCase()+t.slice(1):t;
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function setColor(m){if(m==='gamma'){await gammaReady;if(SL)await SL.skReady;if(!gamma&&!(SL&&SL.sk()))m='pad'}if(m!=='pad'&&m!=='gamma'&&!FVM())m='pad';colorBy=m;UGX.ver++;overlay.querySelectorAll('.ug-color button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.color===m)));if(m==='metric')ensureMetrics();if(m==='relation')ensureRels();renderLegend();if(data)renderPanel();}
overlay.querySelectorAll('.ug-color button').forEach(b=>b.onclick=()=>setColor(b.dataset.color));
function pointAt(w,md){const t=w.trajectory;let i=t.md.findIndex(m=>m>=md);if(i<0)i=t.md.length-1;if(i===0)return w.points[0];const a=w.points[i-1],b=w.points[i],v=(md-t.md[i-1])/(t.md[i]-t.md[i-1]||1);return a.map((x,k)=>x+(b[k]-x)*v);}
function focusInterval(w,d){well=w;interval=d;goal.target=d.point.slice();goal.scale=Math.max(goal.scale,.45);camera.pan=[width>640?145:70,0];renderPanel();}
function fit(p){const points=(p?[p]:data.pads).flatMap(p=>p.wells.flatMap(w=>w.points));const min=[0,1,2].map(i=>Math.min(...points.map(q=>q[i]))),max=[0,1,2].map(i=>Math.max(...points.map(q=>q[i])));goal.target=min.map((v,i)=>(v+max[i])/2);
 const c=Math.cos(camera.yaw),s=Math.sin(camera.yaw),cp=Math.cos(camera.pitch),sp=Math.sin(camera.pitch);const projected=points.map(q=>{const x=q[0]-goal.target[0],y=q[1]-goal.target[1],z=q[2]-goal.target[2];return [x*c-z*s,y*cp-(x*s+z*c)*sp]});const lo=[0,1].map(i=>Math.min(...projected.map(q=>q[i]))),hi=[0,1].map(i=>Math.max(...projected.map(q=>q[i])));goal.scale=Math.max(.015,Math.min((width-(width>640?370:240))/(hi[0]-lo[0]),(height-230)/(hi[1]-lo[1]))*.9);camera.pan=[(width>640?145:85)-(lo[0]+hi[0])/2*goal.scale,15+(lo[1]+hi[1])/2*goal.scale];}

// the bottom panel shows the locked pad's data, or a well's section (wellsection-host.js) when asked
let sectionOn=false;
const padUrl=()=>'pad.html?set='+encodeURIComponent(pad.set||'region')+'&pad='+encodeURIComponent(pad.id)+'&embedded=1';
// the Data window (data-window.js): the well or stage under the pointer, and each one clicked
const hitStage=h=>h&&h.m?String(h.m.z.label):h&&h.d?String(h.d.label??h.d.n):null;
const dwPoint=(w,label)=>{if(window.stratumDataWindow&&w)stratumDataWindow.point(w.well.wa,label,w.well.name)};
const dwPick=(w,label,open)=>window.stratumDataWindow&&w?stratumDataWindow.pick(w.well.wa,label,w.well.name,open):false;
const viewPicked=()=>{if(window.stratumSection&&well)window.stratumSection.view(well.well.wa,stage?stage.label:null)};
const section={available:()=>active&&!!pad,showing:()=>sectionOn&&active&&!!pad,frame:()=>padPage,
 show:src=>{sectionOn=true;padPage.title='Well section';padPage.src=src},
 hide:()=>{if(!sectionOn)return;sectionOn=false;if(pad){padPage.title='Pad data';padPage.src=logPad()?'about:blank':padUrl()}}};
function selectPad(id){
 const next=data.pads.find(p=>p.id===id)||null;
 if(pad&&next&&next!==pad)return;
 if(next&&!pad){entryCamera=structuredClone(camera);pad=next;overlay.classList.add('pad-data');sectionOn=false;padPage.title='Pad data';if(logPad())padPage.src='about:blank';else padPage.src=padUrl();padPage.hidden=false;returnButton.hidden=false;padMenu.disabled=true;overlay.querySelector('#ug-all').hidden=true;overlay.querySelector('.ug-title').textContent=pad.name+' · Pad data';resize();}
 if(!next){pad=null;sectionOn=false;padPage.hidden=true;returnButton.hidden=true;overlay.classList.remove('pad-data');padMenu.disabled=false;overlay.querySelector('#ug-all').hidden=false;overlay.querySelector('.ug-title').textContent=areaTitle;resize();}
 padMenu.value=pad?.id||'';well=pad?.wells[0]||null;stage=null;interval=null;hover=null;tip.style.display='none';fit(pad);renderPanel();
 if(next&&logPad()&&window.stratumSection&&well)window.stratumSection.view(well.well.wa);
}
// a pad of WellSight wells: no pad page (no frac stages), the section shows the well instead
const logPad=()=>!!(pad&&SL&&SL.isLocalPad(pad.id));
function returnToCluster(){if(!pad)return;const saved=entryCamera;selectPad('');if(saved){Object.assign(camera,structuredClone(saved));goal.scale=saved.scale;goal.target=saved.target.slice();}entryCamera=null;returnButton.hidden=true;canvas.focus();}
returnButton.onclick=()=>returnToCluster();

function renderPanel(){renderPanel0();extraPanel()}
function renderPanel0(){content.replaceChildren();if(!pad){const all=data.pads.flatMap(p=>p.wells),nS=all.reduce((n,w)=>n+(w.stages||[]).length,0),nI=all.reduce((n,w)=>n+w.depth_intervals.length,0),nG=all.filter(w=>logRun(w).t).length,nL=all.filter(w=>w.logs).length,lt=SL?SL.def(logType).t:'Gamma ray';const skArea=SL&&data.pads.length&&data.pads.every(p=>(SL.isSkPad||SL.isLocalPad)(p.id)),dropArea=data.pads.length&&data.pads.every(p=>isDrop(p.id)),nF=all.filter(w=>(w.stages||[]).length).length,nE=all.filter(w=>w.well.path_estimated).length,abArea=skArea&&all.length&&all.every(w=>w.well.prov==='AB');content.innerHTML=(dropArea?`<div class="ug-stat">${all.length} wells from your file · ${fmt(nF)} with frac stages (${fmt(nS)})</div>Click a pad marker to lock on to it, or press its Wine rack button to open it in the wine rack window.<p>These wells come from a file you dropped on the map, read and kept in this browser only. Each path is the file\u2019s survey${nE?`; ${fmt(nE)} wells have none and are drawn from the surface to the bottom hole, an estimate`:''}. Frac stages are the file\u2019s own.</p>`:abArea?`<div class="ug-stat">${all.length} wells · ${fmt(nL)} with LAS logs · ${fmt(nF)} with frac stages (${fmt(nS)})</div>Click a pad marker to lock on to it, or press its Wine rack button to open it in the wine rack window. Other pads stay visible.<p>Each Alberta path is the Photon export\u2019s survey${nE?`; ${fmt(nE)} wells have none and are drawn from the surface down and out to the bottom hole, an estimate`:''}. Wells with LAS logs carry their gamma and curves along them; colour by any of these with the Gamma button\u2019s menu. Frac stages are the export\u2019s: each stage\u2019s top, base and date, with its rates and pressures where the stage summary has them.</p>`:skArea?`<div class="ug-stat">${all.length} wells · ${fmt(nL)} with a mud log · ${fmt(nF)} with frac stages (${fmt(nS)})</div>Click a pad marker to lock on to it, or press its Wine rack button to open it in the wine rack window. Other pads stay visible.<p>Each Saskatchewan path is a survey: the Photon well export’s where it has the well, else the WellSight log’s own (or, where the log has none, estimated from the depths it states). Wells with a mud log carry its rock types, porosity, oil shows and curves along them; colour by any of these with the Gamma button’s menu. Frac stages are the province’s frac data: each stage’s top, pressures, rate, fluid and proppant.</p>`:`<div class="ug-stat">${all.length} wells · ${fmt(nS)} stage summaries · ${fmt(nI)} stage depths</div>Click a pad marker to lock on to it, or press its Wine rack button to open it in the wine rack window. Other pads stay visible.<p>Stage summaries and depths are as filed with the BCER. Open a well for its treatment charts where the Lab has read its frac report.</p>`)+(colorBy==='gamma'?`<p>${esc(lt)} is drawn along ${nG} of these wells${logType==='gamma'&&all.some(w=>w.gest)?` (${all.filter(w=>w.gest).length} of them estimated from offset logs, dashed)`:''}. Hover a well for its reading; lock a pad and pick a well for its full log.${SL&&SL.available(all).length>1?' <span class="ug-keys">[ and ] step through the kinds of log data.</span>':''}</p>`:'')+(showQuakes&&data.quakes?quakeSummary():'');return;}
 const select=document.createElement('select');select.setAttribute('aria-label','Select well');pad.wells.forEach(w=>{const o=document.createElement('option');o.value=w.well.wa;o.textContent=(SL?SL.wellId(w.well):'WA '+w.well.wa)+(w.logs?((w.logs.src||[]).every(x=>x.log==='las')?' · LAS logs':' · mud log'):' · '+w.stages.length+' stages')+(w.well.charts?' · charts':'');select.append(o)});select.value=well.well.wa;select.onchange=()=>{well=pad.wells.find(w=>w.well.wa===select.value);stage=null;interval=null;renderPanel();viewPicked()};content.append(select);
 const title=document.createElement('div');title.textContent=well.well.name;content.append(title);
 if(window.stratumDataWindow){const dw=document.createElement('button');dw.type='button';dw.className='ug-viewwell';dw.textContent='Data window ↗';dw.title='Stack this well (and the stage picked) in the Data window, in a window of its own';dw.onclick=()=>dwPick(well,stage?String(stage.label):null,true);content.append(dw)}
 if(window.stratumSection){const vw=document.createElement('button');vw.type='button';vw.className='ug-viewwell';vw.textContent='View well';vw.title='The whole well in 2D, below; pop it out to keep it beside this view';vw.onclick=()=>window.stratumSection.view(well.well.wa,stage?stage.label:null);content.append(vw);window.stratumSection.follow(well.well.wa,stage?stage.label:null)}
 const W_=well.well,facts=[W_.operator,W_.formation,W_.pool&&W_.pool.toUpperCase()!==(W_.formation||'').toUpperCase()?W_.pool+' pool':null,W_.year,W_.surface_loc&&well.logs?'surface '+W_.surface_loc:null,W_.status?W_.status+(W_.status_date?' since '+W_.status_date:''):null,W_.on_production?'on production '+W_.on_production:null,W_.cum_oil_m3!=null?fmt(W_.cum_oil_m3)+' m³ oil to date':null,W_.cum_gas_e3m3!=null?fmt(W_.cum_gas_e3m3)+' e³m³ gas to date':null,W_.cum_water_m3!=null?fmt(W_.cum_water_m3)+' m³ water to date':null,W_.refracs?W_.refracs+' later completion'+(W_.refracs>1?'s':'')+' on file':null].filter(Boolean);if(facts.length){const f=document.createElement('div');f.className='ug-facts';f.textContent=facts.join(' · ');content.append(f)}
 const rl=UGX.rel&&UGX.rel.get(String(+W_.wa));if(rl){const f=document.createElement('div');f.className='ug-facts';f.textContent='Spacing: '+relWords(rl)+(rl.parents&&rl.depletionDays!=null?` · its parent${rl.parents>1?'s':''} had produced up to ${fmt(rl.depletionDays)} days`:'');content.append(f)}
 if(colorBy==='gamma')gammaPanel(well);
 if(well.logs){logFacts(well);return}
 gmmrPanel(pad);
 const depthSelect=document.createElement('select');depthSelect.setAttribute('aria-label','Measured depth interval');const empty=document.createElement('option');empty.value='';empty.textContent='Measured intervals · select to focus';depthSelect.append(empty);well.depth_intervals.forEach(d=>{const o=document.createElement('option');o.value=d.n;o.textContent='Depth order '+d.n+' · '+fmt(d.top_m,1)+'–'+fmt(d.base_m,1)+' m';depthSelect.append(o)});depthSelect.value=interval?.n||'';depthSelect.onchange=()=>{const d=well.depth_intervals.find(d=>String(d.n)===depthSelect.value);if(d)focusInterval(well,d)};content.append(depthSelect);if(interval){const x=document.createElement('div');x.textContent='Selected interval: '+fmt(interval.top_m,1)+'–'+fmt(interval.base_m,1)+' m MD. Depth-order ID '+interval.n+'.';content.append(x)}
 const label=document.createElement('div');label.textContent=well.stages[0]?.source==='BCER hydraulic fracture'?'Stage summaries as filed with the BCER':'Treatment summaries (independent numbering)';content.append(label);
 const grid=document.createElement('div');grid.className='ug-stages';well.stages.forEach(s=>{const b=document.createElement('button');b.textContent=s.label;b.classList.toggle('on',stage===s);b.title='Stage '+s.label;b.onclick=()=>{stage=s;renderPanel();if(window.stratumDataWindow&&stratumDataWindow.shown)dwPick(well,String(s.label))};b.onmouseenter=b.onfocus=()=>dwPoint(well,String(s.label));grid.append(b)});content.append(grid);
 const info=document.createElement('div');const v=(x)=>x==null?'Not supplied':fmt(x,2);info.innerHTML=stage?`<strong>Stage ${stage.n}</strong><dl><dt>Average rate</dt><dd>${v(stage.avg_rate_m3_min)}${stage.avg_rate_m3_min==null?'':' m³/min'}</dd><dt>Proppant</dt><dd>${v(stage.proppant_t)}${stage.proppant_t==null?'':' t'}</dd><dt>Max pressure</dt><dd>${v(stage.max_pressure_mpa)}${stage.max_pressure_mpa==null?'':' MPa'}</dd><dt>Fluid pumped</dt><dd>${v(stage.fluid_m3)}${stage.fluid_m3==null?'':' m³'}</dd><dt>Top / base MD</dt><dd>${stage.top_m!=null?fmt(stage.top_m,1)+'–'+fmt(stage.base_m,1)+' m':'Not supplied'}</dd></dl>`:well.stages.length?'Choose a stage above.':'Stage data not supplied for this well.';if(stage){const date=document.createElement('div');date.textContent=stage.date||'Date not supplied';info.append(date)}
 const note=document.createElement('p');note.textContent='Depth-order IDs and treatment summaries are kept separate unless printed depths support their match. The well charts show each stage\'s treatment curves: stage chart, stacked and sequential.';info.append(note);if(!(SL&&SL.isLocalWell(well.well.wa))||well.well.charts){const link=document.createElement('a');link.href='wellview.html?wa='+encodeURIComponent(well.well.wa)+(stage?'&stage='+encodeURIComponent(stage.label):'');link.textContent='Open well charts →';info.append(link)}content.append(info);
}
// The selected well's gamma as a log strip along MD: bar height and colour are both
// the reading, so the strip reads without the legend. Hover it for a value.
function quakeSummary(){const q=data.quakes.filter(e=>SQ.pass(e)),n=q.length,rel=q.filter(e=>e.src==='bcsrc').length,bcer=q.filter(e=>e.src==='bcer').length,near=q.filter(e=>e.near).length,big=n?Math.max(...q.map(e=>e.mag||0)):0,c=quakes.control;
 return `<p class="ug-quake"><b>${n} earthquakes</b> here since 2013${n?`, largest M${big}; ${rel} relocated by the BC Seismic Research Consortium (May 2022–Apr 2024, located to a few hundred metres), ${bcer} from the BC Energy Regulator’s catalogue (suspected induced, M1.5 and up, located on regional velocity models), the rest from Earthquakes Canada (km-scale)`:''}. <b>${near}</b> coincide with a frac stage on a nearby well${c&&c.share_beyond_chance!=null?`; across the region about ${Math.round(c.share_beyond_chance*100)}% of such coincidences are more than chance (matching the same events with dates shifted by weeks finds ${c.by_chance} of ${c.matched})`:''}. A coincidence names the stage that was pumping, not a proven cause. Ring size is magnitude; a dashed line drops to the solved depth.${SQ.active()?` <b>Filtered:</b> ${SQ.describe()} (${n} of ${data.quakes.length} here).`:''}</p>`}
// The pad's ground-motion monitoring reports, once each: wells on a pad file
// copies of the same report, so they are grouped by content.
function gmmrPanel(p){if(!gmmr)return;const reps={};p.wells.forEach(w=>{const r=gmmr[String(w.well.wa).padStart(5,'0')];if(r&&!reps[r.pad_report])reps[r.pad_report]=r});const list=Object.values(reps);if(!list.length)return;
 const box=document.createElement('div');box.className='ug-gmmr';const h=document.createElement('div');h.className='ug-glabel';h.textContent='Ground motion at this pad (filed with the BCER)';box.append(h);
 const loc=t=>new Date(Date.parse(t)-7*36e5).toISOString().slice(0,16).replace('T',' ')+' local';
 list.forEach(r=>{const d=document.createElement('div');const peak=r.peak_pct_g;
  const lines=[`${r.vendor}${r.window?`, ${r.window[0]} to ${r.window[1]}`:''}`+(r.availability_pct!=null?` · data ${r.availability_pct}%`:''),
   r.triggers.length?`${new Set(r.triggers.map(x=>x.t)).size} trigger${r.triggers.length>1?'s':''} recorded`:(r.n_triggers!=null?`${r.n_triggers} triggers above the logger threshold`:'no triggers listed'),
   peak!=null?`peak ${peak} %g${peak>=0.8?' — over the BCER 0.8 %g reporting threshold':''}`:null].filter(Boolean);
  lines.forEach(t=>{const x=document.createElement('div');x.textContent=t;if(/over the BCER/.test(t))x.className='ug-hot';d.append(x)});
  const seen=new Set();r.triggers.filter(x=>{const k=x.t;if(seen.has(k))return false;seen.add(k);return true}).sort((a,b)=>b.pga_pct_g-a.pga_pct_g).slice(0,4).forEach(x=>{const y=document.createElement('div');y.className='ug-gtrig';
   y.textContent=`${loc(x.t)} · ${x.pga_pct_g} %g`+(x.pumping&&x.pumping.length?` · pumping: ${x.pumping.map(q=>'WA '+q[0]+' stage '+q[1]).join(', ')}`:x.after?` · ${x.after[2]} min after WA ${x.after[0]} stage ${x.after[1]}`:' · no stage pumping');d.append(y)});
  (r.felt||[]).forEach(f=>{const y=document.createElement('div');y.className='ug-felt';y.textContent='Felt: '+f;d.append(y)});
  box.append(d)});
 content.append(box)}
// The selected well's log data of the type chosen, as a strip along MD: a reading's
// bar height and colour are both the reading (a rock fills its bar), so the strip
// reads without the key. Hover it for a value.
function gammaPanel(w){const k=logType,d=SL?SL.def(k):{t:'Gamma ray',u:'API',kind:'ramp'},R=logRun(w),t=R.t;const box=document.createElement('div');box.className='ug-gamma';content.append(box);const head=document.createElement('div');head.className='ug-glabel';head.textContent=d.t+(d.u&&d.kind==='ramp'?' · '+d.u:'')+(t&&t.est?' · estimated':'');box.append(head);
 if(!t){box.append(SL&&SL.isModel&&SL.isModel(k)?`This well does not pass through the AGS Duvernay model; its path is dashed.`:w.logs?`This well’s log has no ${d.t.toLowerCase()}; its path is dashed.`:k==='gamma'?'No gamma log filed with the BCER for this well; its path is dashed.':`No ${d.t.toLowerCase()} for this well: the BC wells have gamma only. Its path is dashed.`);return}
 const td=w.trajectory.md.at(-1),heel=w.well.heel_md||0,mdAt=i=>t.md0+(i+.5)*t.bin,logged=t.v.map((v,i)=>v==null?null:mdAt(i)).filter(m=>m!=null),sc=R.sc;
 const lat=t.v.filter((v,i)=>v!=null&&mdAt(i)>=heel),pool=lat.length?lat:t.v.filter(v=>v!=null),q=f=>{const x=pool.slice().sort((a,b)=>a-b);return x.length?x[Math.floor(f*(x.length-1))]:null},u=d.u?' '+d.u:'',dg=v=>Math.abs(v)>=100?0:Math.abs(v)>=10?1:2;
 let rows;
 if(k==='rock'){const n=new Map();pool.forEach(v=>n.set(v,(n.get(v)||0)+1));rows=[['Rocks'+(lat.length?' on the lateral':''),[...n.entries()].sort((a,b)=>b[1]-a[1]).slice(0,4).map(([r,c])=>SL.rockName(r)+' '+Math.round(100*c/pool.length)+'%').join(' · ')]]}
 else if(k==='m:zone'){const n=new Map();pool.forEach(v=>n.set(v,(n.get(v)||0)+1));rows=[['Zones'+(lat.length?' on the lateral':''),[...n.entries()].sort((a,b)=>b[1]-a[1]).slice(0,4).map(([z,c])=>SL.zoneName(z)+' '+Math.round(100*c/pool.length)+'%').join(' · ')]]}
 else if(k==='show'){const m=l=>pool.filter(v=>v>=l).length*t.bin;rows=[['Shows',fmt(m(1))+' m'+(lat.length?' on the lateral':'')],['Moderate or strong',fmt(m(3))+' m'],['Strongest',SL.SHOW_NAMES[Math.max(...pool)]||'–']]}
 else rows=[[(lat.length?'Lateral':'Logged')+' median',q(.5)==null?'–':(t.est?'~':'')+fmt(q(.5),dg(q(.5)))+u],[(lat.length?'Lateral':'Logged')+' P10–P90',q(.1)==null?'–':fmt(q(.1),dg(q(.1)))+'–'+fmt(q(.9),dg(q(.9)))+u]];
 rows.push(['Logged',fmt(logged[0])+'–'+fmt(logged.at(-1))+' m MD']);
 const cv=document.createElement('canvas');cv.setAttribute('role','img');cv.setAttribute('aria-label',d.t+' against measured depth, '+fmt(logged[0])+' to '+fmt(logged.at(-1))+' m');box.append(cv);
 const read=document.createElement('div');read.className='ug-gread';read.textContent='Hover the strip for a reading';box.append(read);
 const dl=document.createElement('dl');rows.forEach(([a,b])=>{const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=a;dd.textContent=b;dl.append(dt,dd)});box.append(dl);
 const src=document.createElement('div');src.className='ug-gsrc';src.textContent=SL&&SL.isModel&&SL.isModel(k)?'AGS Duvernay property model (MOD 2019-02, Open Government Licence – Alberta): the model cells along the path, '+fmt(logged[0])+'–'+fmt(logged.at(-1))+' m MD. A model, not a log.':w.logs?((w.logs.src||[]).every(x=>x.log==='printout')?'Mud log read off its printout: ':(w.logs.src||[]).every(x=>x.log==='las')?'LAS logs: ':'WellSight ')+(w.logs.src||[]).map(x=>(x.log==='printout'?'printout':x.log==='las'?'run':x.log+' log')+(x.from!=null?' '+fmt(x.from)+'–'+fmt(x.to)+' m':'')).join(' + ')+(k==='rock'&&w.logs.src.some(x=>x.lith)?'; rock from the '+w.logs.src.find(x=>x.lith).lith:''):t.est?'No gamma log was filed for this well. Estimated from '+(w.gfrom||[]).map(f=>'WA '+f.wa+' ('+f.km+' km)').join(', ')+' at the same subsea depth, smoothed; expect its level to be within about '+(gamma.estimate?.level_mae??'?')+' API, and no detail along the lateral.':(w.gruns||[]).map(r=>r.mnemonic+' · '+r.file).join(' + ');box.append(src);
 const W=cv.clientWidth||230,H=74,base=H-14,dpr=devicePixelRatio||1;cv.width=W*dpr;cv.height=H*dpr;const c=cv.getContext('2d');c.setTransform(dpr,0,0,dpr,0,0);const X=md=>md/td*W;
 c.strokeStyle=UK.base;c.beginPath();c.moveTo(0,base+.5);c.lineTo(W,base+.5);c.stroke();
 c.globalAlpha=t.est?.55:1;t.v.forEach((v,i)=>{if(v==null)return;const x0=X(t.md0+i*t.bin),h=(SL?SL.height(k,v,sc):Math.min(1,v/200))*(base-4);c.fillStyle=SL?SL.ink(k,v,sc)||UK.none:GAMMA_INK[gammaBucket(v)];c.fillRect(x0,base-h,Math.max(1,X(t.bin)),h)});c.globalAlpha=1;
 if(heel){c.strokeStyle=UK.mut;c.setLineDash([2,3]);c.beginPath();c.moveTo(X(heel)+.5,2);c.lineTo(X(heel)+.5,base);c.stroke();c.setLineDash([]);}
 if(interval){c.fillStyle=UK.on;c.fillRect(X(interval.top_m),base+1,Math.max(2,X(interval.base_m-interval.top_m)),3)}
 c.fillStyle=UK.mut;c.font='10px system-ui';c.textBaseline='bottom';c.fillText('0 m',0,H);c.textAlign='right';c.fillText(fmt(td)+' m MD',W,H);if(heel){c.textAlign='center';c.fillText('heel',Math.min(W-60,Math.max(20,X(heel))),H)}
 cv.onpointermove=e=>{const br=cv.getBoundingClientRect(),md=(e.clientX-br.left)/(br.width||W)*td,v=SL?SL.at(t,md):t.v[Math.floor((md-t.md0)/t.bin)];read.textContent=fmt(md)+' m MD · '+(SL?SL.words(k,v):v==null?'no reading':'GR '+v+' API')};cv.onpointerleave=()=>{read.textContent='Hover the strip for a reading'};
}
// a WellSight well in the pad panel: what its log holds, and where the well's place and path come from
function logFacts(w){const L=w.logs,W_=w.well,box=document.createElement('div');box.className='ug-logfacts';
 const types=SL?SL.available([w]):[];
 const fromPdf=(L.src||[]).every(x=>x.log==='printout'),fromLas=(L.src||[]).every(x=>x.log==='las'),nLas=(L.src||[]).filter(x=>x.log==='las').length,nPdf=(L.src||[]).filter(x=>x.log==='printout').length,both=nLas&&nPdf&&nLas+nPdf===(L.src||[]).length;box.innerHTML=`<div class="ug-glabel">${fromPdf?'Mud log, read off its printout':fromLas?'LAS logs':both?'LAS logs and its mud log':'WellSight mud log'}</div><div>Logged ${fmt(L.md0)}–${fmt(L.md0+L.n*L.bin)} m MD (${fromPdf?(L.src||[]).length+' printout'+((L.src||[]).length>1?'s':''):fromLas?(L.src||[]).length+' LAS file'+((L.src||[]).length>1?'s':''):both?nLas+' LAS file'+(nLas>1?'s':'')+' and '+nPdf+' printout'+(nPdf>1?'s':'')+'; each kind from the LAS where it has it':(L.src||[]).map(x=>esc(x.log)+' log').join(' + ')}).</div><div>Holds ${types.map(t=>esc(t.short.toLowerCase())).join(', ')}; colour the wells by any of them with the Gamma button’s menu.</div><div class="ug-gsrc">Placed from its ${esc(W_.placed_by||'location')}; ${W_.vertical?'a vertical well':W_.path_estimated?'no survey in its logs: the path is an estimate from '+esc((W_.path_from||'the depths its log states').replace(/^estimated from /,'')):'path from its '+esc(W_.path_from||'survey')}. ${(w.stages||[]).length?(w.stages.length+' frac stages on file ('+(W_.prov==='AB'?'the Photon export':'the province’s frac data')+').'):'No frac stages on file.'}</div>`;
 content.append(box);if(window.StratumStrip&&(L.src||[]).some(x=>x.log==='printout'))content.append(StratumStrip.button(W_.wa,()=>W_.heel_md||null,'ug-strip'));if(W_.charts){const a=document.createElement('a');a.href='wellview.html?wa='+encodeURIComponent(W_.wa);a.textContent='Open well charts ('+W_.charts+' treatment charts) →';content.append(a)}}
function project(q){const x=q[0]-camera.target[0],y=q[1]-camera.target[1],z=q[2]-camera.target[2],c=Math.cos(camera.yaw),s=Math.sin(camera.yaw),xx=x*c-z*s,zz=x*s+z*c,cp=Math.cos(camera.pitch),sp=Math.sin(camera.pitch);return [width/2+camera.pan[0]+xx*camera.scale,height/2+camera.pan[1]-(y*cp-zz*sp)*camera.scale,zz*cp+y*sp];}
function path(points,color,lineWidth,alpha=1){ctx.beginPath();points.forEach((q,i)=>{const a=project(q);i?ctx.lineTo(a[0],a[1]):ctx.moveTo(a[0],a[1])});ctx.strokeStyle=color;ctx.lineWidth=lineWidth;ctx.globalAlpha=alpha;ctx.stroke();ctx.globalAlpha=1;}
function draw(){if(!active)return;raf=requestAnimationFrame(draw);keyNav();camera.scale+=(goal.scale-camera.scale)*.11;camera.target=camera.target.map((v,i)=>v+(goal.target[i]-v)*.1);ctx.clearRect(0,0,width,height);hits=[];
 const GR=data.gridR||6000,GD=data.gridD||3000,GS=GR>12000?2000:1000;for(let d=0;d<=GD;d+=1000){for(let a=-GR;a<=GR;a+=GS){path([[a,-d,-GR],[a,-d,GR]],UK.grid,.6,UK.gridA[d===0?0:1]);path([[-GR,-d,a],[GR,-d,a]],UK.grid,.6,UK.gridA[d===0?0:1])}const t=project([-GR*.6,-d,0]);ctx.fillStyle=UK.depth;ctx.font='11px monospace';ctx.fillText(d+' m TVD',t[0],t[1]);}
 if(geo&&geoIds.size)geo.draw(ctx,project,geoIds,{focus:geoFocus});
 if(showQuakes&&data.quakes)drawQuakes();
 const wells=data.pads.flatMap(p=>p.wells).sort((a,b)=>project(a.points.at(-1))[2]-project(b.points.at(-1))[2]);
 // In gamma mode colour means gamma only, as it does the stage, parent/child and date colours: pads, toes and intervals go neutral.
 const g=colorBy==='gamma',ink=c=>colorBy!=='pad'?UK.neutral:c;
 // the well under the pointer is picked out: an outline of ink, and thicker
 const hw=hover&&hover.w&&!hover.q?hover.w:null;
 wells.forEach(w=>{const selected=w===well,bright=(!pad||w.pad===pad)&&(!showFluor||w.flTop>=1||selected),hov=w===hw&&bright;
  // not fracked yet on the "as of" date: a faint dashed trace with nothing to hover
  if(ghost(w)){ctx.setLineDash([2,5]);path(w.points,UK.none,1,bright?.3:.1);ctx.setLineDash([]);return}
  if(hov)path(w.points,UK.hl,(selected?3.5:3)+4,.85);if(g)logWell(w,selected||hov,bright);else if(colorBy==='metric')metricWell(w,selected||hov,bright);else path(w.points,colorBy==='pad'?w.pad.color:wellInk(w),selected?3.5:hov?3:bright?1.7:1,bright?(hov?1:.88):.25);
  if(showFluor&&bright&&w.flRuns.length)drawFluor(w,selected||hov);
  if(bright&&geo&&geoIds.size&&w.geoX&&w.geoX.length)drawCross(w);
  // hover targets along the path, so a well can be caught anywhere, not only at its toe
  if(bright)for(let i=2;i<w.points.length-1;i+=3){const a=project(w.points[i]);hits.push({x:a[0],y:a[1],w,p:w.pad,r:6,path:true,i})}if(bright&&colorBy==='metric')metricHits(w);const q=project(w.points.at(-1)),lit=rackHover===w.pad;ctx.beginPath();ctx.arc(q[0],q[1],selected?4:lit?5:2,0,Math.PI*2);ctx.fillStyle=lit?UK.lit:ink(w.pad.color);ctx.globalAlpha=bright?1:.18;ctx.fill();ctx.globalAlpha=1;if(bright)hits.push({x:q[0],y:q[1],w,p:w.pad,r:8});// the stage, parent/child and date colours are the message: interval marks only where one is focused
  w.depth_intervals.forEach(d=>{if(colorBy!=='pad'&&colorBy!=='gamma'&&interval!==d)return;const a=project(d.point),on=interval===d||hover?.d===d,s=on?4:colorBy!=='pad'?1.2:1.7;ctx.globalAlpha=bright?(colorBy!=='pad'&&!on?.55:1):.22;ctx.fillStyle=on?UK.on:ink(w.pad.color);ctx.fillRect(a[0]-s,a[1]-s,s*2,s*2);ctx.globalAlpha=1;if(bright)hits.push({x:a[0],y:a[1],w,p:w.pad,d,r:5})});});
 const labels=[];data.pads.forEach(p=>{const q=project(p.point),selectable=!pad||p===pad,pc=ink(p.color);ctx.globalAlpha=selectable?1:.18;const on=p===pad||hover?.p===p;ctx.beginPath();ctx.arc(q[0],q[1],on?12:9,0,Math.PI*2);ctx.fillStyle=on?UK.padOn:pc;ctx.shadowColor=pc;ctx.shadowBlur=UK.glow?(on?20:8):(on?10:0);ctx.fill();ctx.shadowBlur=0;ctx.strokeStyle=UK.padRing;ctx.lineWidth=UK.glow?1:1.5;ctx.stroke();ctx.fillStyle=on?UK.padOn:pc;ctx.font=(on?'600 ':'')+'12px system-ui';let ly=q[1];while(labels.some(l=>Math.abs(l.x-q[0])<115&&Math.abs(l.y-ly)<20))ly+=22;labels.push({x:q[0],y:ly});if(ly!==q[1]){ctx.beginPath();ctx.moveTo(q[0]+7,q[1]);ctx.lineTo(q[0]+14,ly);ctx.strokeStyle=pc;ctx.stroke();}ctx.fillText(p.name,q[0]+14,ly+4);if(selectable){hits.push({x:q[0],y:q[1],p,r:18});hits.push({x:q[0]+55,y:ly,p,r:14,label:true});}ctx.globalAlpha=1;});
 placeRackButtons();
}
// The whole path dashed in slate first: where there is no reading (no LAS, or above
// the first logged depth) that is what shows; logged bins are stroked over it.
function logWell(w,selected,bright){ctx.setLineDash([3,4]);path(w.points,UK.none,selected?1.8:1.1,bright?.85:.2);ctx.setLineDash([]);const R=logRun(w);if(!R.t)return;
 const P=R.pts.map(project);ctx.lineCap='round';ctx.lineWidth=selected?4.5:bright?2.4:1.2;ctx.globalAlpha=bright?.96:.22;
 if(R.t.est){ctx.setLineDash([7,5]);ctx.lineCap='butt';ctx.globalAlpha*=.8}
 R.by.forEach((ix,col)=>{ctx.beginPath();ix.forEach(i=>{ctx.moveTo(P[i][0],P[i][1]);ctx.lineTo(P[i+1][0],P[i+1][1])});ctx.strokeStyle=col;ctx.stroke()});
 ctx.setLineDash([]);ctx.globalAlpha=1;ctx.lineCap='butt';
 const v=R.t.v;if(bright)for(let i=1;i<v.length;i+=3)if(v[i]!=null)hits.push({x:(P[i][0]+P[i+1][0])/2,y:(P[i][1]+P[i+1][1])/2,w,p:w.pad,g:i,r:5});}
// ---------- Colour by stage metric, parent/child or frac date; "as of" a date ----------
// metrics.js (FVMetrics) works out the measures and the labels. Colours are cached on
// each well with UGX.ver: a new measure, theme, area or spacing limits bump it and a well
// rebuilds its colours on its next frame, not every frame.
const UGX={metric:'avgP',asOf:null,rows:new Map(),rel:null,dom:null,dateDom:null,span:null,loading:false,ver:0,play:0};
const FVM=()=>(typeof window!=='undefined'&&window.FVMetrics)||null;
const dayOf=s=>{const m=/^(\d{4})-?(\d{2})-?(\d{2})/.exec(String(s||''));return m?Date.UTC(+m[1],m[2]-1,+m[3])/864e5:null};
const dayStr=d=>d==null?'':new Date(Math.round(d)*864e5).toISOString().slice(0,10);
// a well's frac start: its first filed stage date, in days
function fracDay(w){if(w.fracDay===undefined){const d=(w.stages||[]).map(s=>dayOf(s.date)).filter(v=>v!=null);w.fracDay=d.length?Math.min(...d):null}return w.fracDay}
// not fracked yet on the "as of" date; a well with no dates on file always shows
const ghost=w=>UGX.asOf!=null&&fracDay(w)!=null&&fracDay(w)>UGX.asOf;
const wa5=w=>String(w.well.wa).padStart(5,'0');
// each stage owns the hole halfway to its neighbours, as on the well section; where the filed
// stages carry no depths (the Gundy pads) the filed stage depths stand in by number, as there
function stageZones(w){if(w.zones)return w.zones;let src=(w.stages||[]).filter(s=>s.top_m!=null).map(s=>({label:String(s.label),top:s.top_m,base:s.base_m}));
 if(!src.length)src=(w.depth_intervals||[]).filter(d=>d.top_m!=null).map(d=>({label:String(d.n),top:d.top_m,base:d.base_m}));
 const st=src.map(s=>({label:s.label,mid:(s.top+(s.base??s.top))/2})).sort((a,b)=>a.mid-b.mid);
 return w.zones=st.map((z,i)=>({label:z.label,mid:z.mid,z0:i?(st[i-1].mid+z.mid)/2:z.mid-((st[1]?.mid??z.mid+60)-z.mid)/2,z1:i<st.length-1?(z.mid+st[i+1].mid)/2:z.mid+(z.mid-(st[i-1]?.mid??z.mid-60))/2}))}
function metricVal(w,label){const M=FVM(),r=UGX.rows.get(wa5(w)),row=r&&r.get(label);return M&&row?M.value(row,UGX.metric):null}
// the lateral in stage pieces, grouped by colour so a frame strokes one path per colour
function metricSegs(w){if(w.mseg&&w.mseg.ver===UGX.ver)return w.mseg;const M=FVM(),t=w.trajectory.md,by=new Map(),marks=[];
 stageZones(w).forEach(z=>{const v=metricVal(w,z.label),col=M?M.colour(v,UGX.dom,UGX.metric):UK.none,seg=[pointAt(w,z.z0)];t.forEach((m,i)=>{if(m>z.z0&&m<z.z1&&w.points[i])seg.push(w.points[i])});seg.push(pointAt(w,z.z1));
  if(!by.has(col))by.set(col,[]);by.get(col).push(seg);marks.push({z,v,p:pointAt(w,z.mid)})});
 return w.mseg={ver:UGX.ver,by,marks}}
// outside every stage the path stays the neutral colour, under the stage pieces
function metricWell(w,selected,bright){path(w.points,UK.none,selected?1.8:1.1,bright?.75:.2);const S=metricSegs(w);ctx.lineWidth=selected?4.5:bright?2.6:1.2;ctx.globalAlpha=bright?.96:.22;
 S.by.forEach((segs,col)=>{ctx.beginPath();segs.forEach(seg=>seg.forEach((q,i)=>{const a=project(q);i?ctx.lineTo(a[0],a[1]):ctx.moveTo(a[0],a[1])}));ctx.strokeStyle=col;ctx.stroke()});ctx.globalAlpha=1}
// each stage's hover target, after the well's own so a stage wins where both are under the pointer
function metricHits(w){metricSegs(w).marks.forEach(m=>{const a=project(m.p);hits.push({x:a[0],y:a[1],w,p:w.pad,m,r:5})})}
// a whole well's colour: its parent/child label, or when it was fracked
function wellInk(w){if(w.ink&&w.ink.ver===UGX.ver)return w.ink.c;const M=FVM();let c=UK.none;
 if(M&&colorBy==='relation'){const r=UGX.rel&&UGX.rel.get(String(+w.well.wa));if(r)c=M.relColour(r.relation)}
 else if(M&&colorBy==='date'&&fracDay(w)!=null&&UGX.dateDom)c=M.colour(fracDay(w),UGX.dateDom);
 w.ink={ver:UGX.ver,c};return c}
function resize(){width=overlay.clientWidth;height=canvas.clientHeight;const d=devicePixelRatio||1;canvas.width=width*d;canvas.height=height*d;ctx.setTransform(d,0,0,d,0,0);placeLegend()}
// The stage rows for every well in the area, by stage label (metrics.js caches each pad's file);
// the range spans every stage drawn here
function ensureMetrics(){const M=FVM();if(!M||!data)return;const ds=data;UGX.loading=true;
 Promise.all(ds.pads.flatMap(p=>p.wells.map(async w=>{if(!UGX.rows.has(wa5(w)))UGX.rows.set(wa5(w),new Map((await M.rows(p.id,w.well.wa)).map(r=>[String(r.label),r])))}))).catch(e=>console.warn('stage metrics',e))
  .then(()=>{UGX.loading=false;if(data===ds){metricDomain();renderLegend()}})}
function metricDomain(){const M=FVM();if(!M||!data)return;const vals=[];data.pads.forEach(p=>p.wells.forEach(w=>{const r=UGX.rows.get(wa5(w));if(r)r.forEach(row=>vals.push(M.value(row,UGX.metric)))}));UGX.dom=M.domain(vals,UGX.metric);UGX.ver++}
function dateDomain(){const d=data?data.pads.flatMap(p=>p.wells.map(fracDay)).filter(v=>v!=null):[];UGX.span=d.length?[Math.min(...d),Math.max(...d)]:null;UGX.dateDom=UGX.span&&[UGX.span[0],Math.max(UGX.span[1],UGX.span[0]+1)];UGX.ver++}
function ensureRels(){const M=FVM();if(!M)return;M.relations().then(m=>{UGX.rel=m;UGX.ver++;renderLegend();if(data&&pad)renderPanel()}).catch(e=>console.warn('spacing labels',e))}
// the limits changed in Settings, here or in another window: relabel
addEventListener('stratum:spacing',()=>{if(UGX.rel||colorBy==='relation')ensureRels()});
// metrics.js missing (it loads with the page): the three colours stand down
regionReady.then(()=>{if(!FVM())overlay.querySelectorAll('.ug-color [data-color=metric],.ug-color [data-color=relation],.ug-color [data-color=date]').forEach(b=>{b.disabled=true;b.title='Stage metrics unavailable'})}).catch(()=>{});
// a reading along a well, in words; for a WellSight well, everything its log says there
function logTip(h){const w=h.w,R=logRun(w),t=R.t,md=t.md0+(h.g+.5)*t.bin,v=t.v[h.g];let s=(SL?SL.wellId(w.well):'WA '+w.well.wa)+' · '+fmt(md)+' m MD · ';
 if(!SL)return s+'GR '+v+' API';s+=SL.words(logType,v)+(t.est?' (estimated from WA '+(w.gfrom||[]).map(f=>f.wa).join(', ')+')':'');
 if(w.logs||w.model){const more=SL.available([w]).filter(x=>x.k!==logType&&!x.curve).map(x=>SL.words(x.k,SL.at(SL.track(w,x.k),md))).filter(x=>!/^no /.test(x));if(more.length)s+=' · '+more.join(' · ')}
 return s}
const relWords=r=>{const M=FVM(),L=M&&r&&M.REL[r.relation];return L?`${L.t}${M.BOUNDED[r.bounded]?' · '+M.BOUNDED[r.bounded].toLowerCase():''}`:''};
const stageTip=h=>{const M=FVM();return 'WA '+h.w.well.wa+' · stage '+h.m.z.label+(M?' · '+M.BY[UGX.metric].t+(h.m.v==null?': no value':' '+M.fmt(h.m.v,UGX.metric)):'')};
const wellTip=w=>colorBy==='relation'?(UGX.rel&&UGX.rel.get(String(+w.well.wa))?' · '+relWords(UGX.rel.get(String(+w.well.wa))):''):colorBy==='date'?(fracDay(w)!=null?' · fracked '+dayStr(fracDay(w)):' · no frac dates on file'):'';
function modeLegend(L){const M=FVM();if(!M){L.hidden=true;return}
 if(colorBy==='metric'){L.innerHTML=`<div class="ug-glabel">Stages coloured by</div><select class="ug-metric" aria-label="Stage metric">${M.METRICS.map(m=>`<option value="${m.k}">${m.t}${m.u?' ('+m.u+')':''}</option>`).join('')}</select><div class="ug-mkey">${UGX.loading?'Loading the stage metrics…':UGX.dom?M.legend(UGX.metric,UGX.dom):'No values for these wells'}</div><div class="ug-gfoot">Each stage owns the lateral halfway to its neighbours. Worked out from the treatment curves where the Lab has read them, else as filed; grey where neither has it. The range spans these wells’ stages (P5–P95).</div>`;
  const sel=L.querySelector('select');sel.value=UGX.metric;sel.onchange=()=>{UGX.metric=sel.value;metricDomain();renderLegend()}}
 else if(colorBy==='relation'){const l=M.limits();L.innerHTML=`<div class="ug-glabel">Wells coloured by parent/child</div>${Object.entries(M.REL).map(([k,x])=>`<div class="ug-rel"><b style="background:${M.relColour(k)}">${x.s}</b><span><span class="ug-relt">${x.t}</span> · ${x.d}</span></div>`).join('')}<button type="button" class="ug-limits" title="Change the limits in Settings">Spacing limits: ${fmt(l.across)} m across · ${fmt(l.vertical)} m vertical · ${fmt(l.siblingDays)} days</button>${UGX.rel?'':'<div class="ug-gfoot">Loading the offsets…</div>'}`;
  L.querySelector('.ug-limits').onclick=()=>{if(window.StratumMenu)StratumMenu.open('settings')}}
 else{const sp=UGX.span,stops=Array.from({length:7},(_,i)=>M.colour(i/6,[0,1]));L.innerHTML=`<div class="ug-glabel">Wells coloured by frac date</div><div class="ug-gbar" style="background:linear-gradient(90deg,${stops.join(',')})"></div><div class="ug-gticks"><span>${sp?dayStr(sp[0]):''}</span><span>${sp?dayStr(sp[1]):''}</span></div><div class="ug-gticks ug-gends"><span>oldest</span><span>newest</span></div><div class="ug-gnone ug-nodate"><i style="background:${UK.none}"></i>No stage dates on file</div><div class="ug-gfoot">The date of each well’s first filed stage.</div>`}
 L.hidden=false;placeLegend()}
// the key sits under the tools, which wrap onto a second row in a narrow window (on a phone it sits at the foot)
function placeLegend(){const L=overlay.querySelector('.ug-legend'),t=overlay.querySelector('.ug-tools');if(!L||L.hidden)return;if(innerWidth<=640){L.style.top='';return}
 const z=parseFloat(getComputedStyle(L).zoom)||1;L.style.top=Math.max(76,t.getBoundingClientRect().bottom-overlay.getBoundingClientRect().top+10)/z+'px'}
// "As of" a date: laterals fracked after it ghost, earthquakes after it hide; the right end is every well
const asof=document.createElement('div');asof.className='ug-asof';
asof.innerHTML=`<div class="ug-asof-row"><label for="ug-asof">As of</label><button type="button" class="ug-asof-play" aria-label="Play the fracs through time">▶</button><input type="range" id="ug-asof" step="1" title="Laterals fracked after this date are ghosted and earthquakes after it hidden"></div><div class="ug-asof-when" aria-live="polite"></div>`;
padMenu.after(asof);
const asofInput=asof.querySelector('input'),asofPlay=asof.querySelector('button');
function asofRange(){dateDomain();const sp=UGX.span;asofInput.disabled=asofPlay.disabled=!sp||sp[1]<=sp[0];if(sp){asofInput.min=sp[0];asofInput.max=sp[1]}if(UGX.asOf!=null&&(!sp||UGX.asOf>=sp[1]||UGX.asOf<sp[0]))UGX.asOf=null;asofLabel()}
function asofLabel(){const sp=UGX.span,all=data?data.pads.flatMap(p=>p.wells):[];asofInput.value=UGX.asOf??(sp?sp[1]:0);asofInput.setAttribute('aria-valuetext',UGX.asOf==null?'All wells':dayStr(UGX.asOf));
 asof.querySelector('.ug-asof-when').textContent=!sp?'No frac dates on file':UGX.asOf==null?`All wells · fracked ${dayStr(sp[0])}${sp[1]>sp[0]?' to '+dayStr(sp[1]):''}`:`${dayStr(UGX.asOf)} · ${all.filter(w=>!ghost(w)).length} of ${all.length} wells fracked`}
function setAsOf(d){const sp=UGX.span;UGX.asOf=d==null||!sp||d>=sp[1]?null:Math.max(sp[0],Math.floor(d));if(hover&&hover.w&&ghost(hover.w)){hover=null;tip.style.display='none'}asofLabel()}
function stopAsOf(){cancelAnimationFrame(UGX.play);UGX.play=0;asofPlay.textContent='▶';asofPlay.setAttribute('aria-label','Play the fracs through time')}
asofInput.oninput=()=>{stopAsOf();setAsOf(+asofInput.value)};
// about twelve seconds from the area's first frac to its last, a day at a time at least
asofPlay.onclick=()=>{if(UGX.play){stopAsOf();return}const sp=UGX.span;if(!sp||sp[1]<=sp[0])return;let t=UGX.asOf??sp[0],last=performance.now();asofPlay.textContent='❚❚';asofPlay.setAttribute('aria-label','Pause');setAsOf(t);
 const step=now=>{const dt=Math.min(.1,(now-last)/1000);last=now;t+=Math.max(1,(sp[1]-sp[0])/12)*dt;setAsOf(t);if(t>=sp[1]){stopAsOf();return}UGX.play=requestAnimationFrame(step)};UGX.play=requestAnimationFrame(step)};
// ---------- PNG ----------
// The scene as drawn, on the backdrop the page paints behind it (CSS, so not on the canvas),
// with its title and key, since the panels over it are not part of the picture
function modeKey(c,x,y){const M=FVM();c.font='12px system-ui,sans-serif';c.textBaseline='middle';
 const bar=(stops,a,b,label)=>{c.fillStyle=UK.mut;c.fillText(label,x,y);let px=x+c.measureText(label).width+10;c.fillText(a,px,y);px+=c.measureText(a).width+6;const gr=c.createLinearGradient(px,0,px+110,0);stops.forEach((s,i)=>gr.addColorStop(i/(stops.length-1),s));c.fillStyle=gr;c.fillRect(px,y-4,110,8);c.fillStyle=UK.mut;c.fillText(b,px+116,y)};
 if(colorBy==='gamma'&&SL&&(logType!=='gamma'||!gamma||!areaWells().some(w=>!w.logs))){const d=SL.def(logType),all=areaWells(),sc=logScale(all.find(w=>logRun(w).t),logType);
  if(logType==='rock'||logType==='show'||logType==='m:zone'){const list=logType==='rock'?SL.rocksIn(all).slice(0,8).map(r=>[SL.rockInk(SL.rockTerm(r)),SL.rockName(r)]):logType==='m:zone'?[10,9,8,3,4].map(z=>[SL.ink('m:zone',z),SL.zoneName(z)]):SL.SHOW_NAMES.map((n,i)=>[SL.ink('show',i),n]);c.fillStyle=UK.mut;c.fillText(d.t,x,y);let px=x+c.measureText(d.t).width+12;list.forEach(([col,n])=>{c.fillStyle=col;c.fillRect(px,y-5,12,10);c.fillStyle=UK.mut;c.fillText(n,px+16,y);px+=c.measureText(n).width+30})}
  else if(logType==='por')bar(Array.from({length:8},(_,i)=>SL.ink('por',i*24/7)),'0','24 %','Porosity');
  else if(sc)bar(GAMMA_RAMP,'≤'+fmt(sc.lo,1),'≥'+fmt(sc.hi,1)+(d.u?' '+d.u:''),d.t)}
 else if(colorBy==='gamma'&&gamma)bar(GAMMA_RAMP,'≤'+gamma.scale.lo,'≥'+gamma.scale.hi+' API','Gamma ray');
 else if(colorBy==='metric'&&M&&UGX.dom)bar(Array.from({length:7},(_,i)=>M.colour(UGX.dom[0]+i/6*(UGX.dom[1]-UGX.dom[0]),UGX.dom,UGX.metric)),M.fmt(UGX.dom[0],UGX.metric),M.fmt(UGX.dom[1],UGX.metric),'Stages: '+M.BY[UGX.metric].t);
 else if(colorBy==='date'&&M&&UGX.span)bar(Array.from({length:7},(_,i)=>M.colour(i/6,[0,1])),dayStr(UGX.span[0]),dayStr(UGX.span[1]),'Frac date');
 else if(colorBy==='relation'&&M){let px=x;Object.entries(M.REL).forEach(([k,r])=>{c.fillStyle=M.relColour(k);c.beginPath();c.arc(px+5,y,5,0,Math.PI*2);c.fill();c.fillStyle=UK.mut;c.fillText(r.t,px+14,y);px+=c.measureText(r.t).width+30})}
 c.textBaseline='alphabetic'}
function ugPng(){if(!active||!canvas.width)return Promise.resolve(null);const out=document.createElement('canvas'),W=out.width=canvas.width,H=out.height=canvas.height,c=out.getContext('2d'),dk=isDark(),k=devicePixelRatio||1;
 const bg=c.createRadialGradient(W*.6,H*.4,0,W*.6,H*.4,Math.hypot(W*.6,H*.6));bg.addColorStop(0,dk?'#122b36':'#ffffff');bg.addColorStop(.75,dk?'#080f18':'#e6edf1');bg.addColorStop(1,dk?'#080f18':'#e6edf1');
 c.fillStyle=bg;c.fillRect(0,0,W,H);c.drawImage(canvas,0,0);c.setTransform(k,0,0,k,0,0);
 c.fillStyle=UK.hl;c.font='600 18px system-ui,sans-serif';c.fillText((pad?pad.name:areaTitle.replace(/ · Below the surface$/,''))+' · below the surface',20,32);
 c.fillStyle=UK.mut;c.font='12px system-ui,sans-serif';c.fillText(`${UGX.asOf==null?'All wells':'As of '+dayStr(UGX.asOf)} · surveyed well paths, metres TVD · FracView`,20,52);modeKey(c,20,72);extraKey(c,20,92);
 return new Promise(res=>out.toBlob(res,'image/png'))}
overlay.querySelector('#ug-png').onclick=async e=>{const b=e.currentTarget;b.disabled=true;try{const blob=await ugPng();if(!blob)return;const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='FracView-3D.png';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),4000)}finally{b.disabled=false}};
async function openArea(ids,opts={}){button.disabled=true;button.textContent='Loading…';if(window.stratumSection)window.stratumSection.closeMapDock();
 try{await loadArea(ids);if(opts.title){areaTitle=opts.title+' · Below the surface';overlay.querySelector('.ug-title').textContent=areaTitle}areaName=opts.title||'';active=true;overlay.inert=false;overlay.classList.add('active');overlay.setAttribute('aria-hidden','false');resize();selectPad('');camera.scale=goal.scale*.75;cancelAnimationFrame(raf);draw();
  if(opts.pad)selectPad(opts.pad);else overlay.querySelector('#ug-all').focus();button.textContent='Change View'}
 catch(e){button.textContent='Retry Change View';console.error(e)}finally{button.disabled=false}}
button.onclick=()=>openArea(areaIds());
// for the map: open 3D on the pads around one pad, locked to it
window.stratum3D={section,open:padId=>openArea(idsAround(padId),{pad:padId}),openArea:(ids,opts={})=>openArea(ids,opts),ready:regionReady,png:()=>ugPng()};
function close(){active=false;cancelAnimationFrame(raf);overlay.classList.remove('active');overlay.setAttribute('aria-hidden','true');overlay.inert=true;positionButton();button.focus()}
overlay.querySelector('#ug-back').onclick=close;overlay.querySelector('#ug-all').onclick=()=>selectPad('');overlay.querySelector('#ug-reset').onclick=()=>{camera.yaw=-.5;camera.pitch=.4;fit(pad)};padMenu.onchange=()=>selectPad(padMenu.value);
window.addEventListener('resize',()=>{resize();if(active)fit(pad)});overlay.addEventListener('keydown',e=>{if(e.key==='Escape'){if(pad)returnToCluster();else close()}});
canvas.oncontextmenu=e=>e.preventDefault();canvas.onpointerdown=e=>{drag={x:e.clientX,y:e.clientY,startX:e.clientX,startY:e.clientY,pan:e.shiftKey||e.button===2};canvas.setPointerCapture(e.pointerId);tip.style.display='none'};
canvas.onpointermove=e=>{if(drag){const dx=e.clientX-drag.x,dy=e.clientY-drag.y;if(drag.pan){camera.pan[0]+=dx;camera.pan[1]+=dy}else{camera.yaw+=dx*.006;camera.pitch=Math.max(-.9,Math.min(1.3,camera.pitch+dy*.005))}drag.x=e.clientX;drag.y=e.clientY;return}hover=[...hits].reverse().find(h=>Math.hypot(h.x-e.clientX,h.y-e.clientY)<h.r);canvas.style.cursor=hover?'pointer':'grab';tip.style.display=hover?'block':'none';if(hover){tip.textContent=hover.q?`M${hover.q.mag} ${hover.q.type} · ${hover.q.date} · ${hover.q.src==='bcsrc'?'relocated (BC Seismic Research Consortium), ±'+(hover.q.herr??'?')+' m across, ±'+(hover.q.derr??'?')+' m deep':hover.q.src==='bcer'?'BC Energy Regulator catalogue, ±'+fmt(hover.q.maj??hover.q.herr)+' × '+fmt(hover.q.min)+' m (az '+fmt(hover.q.az)+'°), ±'+fmt(hover.q.derr)+' m deep':'Earthquakes Canada'+(hover.q.fixed?', depth not solved':'')}${hover.q.industry?' · suspected industry-related':''}${hover.q.near?' · '+hover.q.near:''}`:hover.m?stageTip(hover):hover.d?'WA '+hover.w.well.wa+' · depth order '+hover.d.n+' · '+fmt(hover.d.top_m,1)+'–'+fmt(hover.d.base_m,1)+' m MD':hover.g!=null?logTip(hover):hover.w?(SL?SL.wellId(hover.w.well):'WA '+hover.w.well.wa)+(hover.w.logs?' · WellSight mud log'+(hover.w.well.path_estimated?' · path estimated (no survey)':'')+(hover.w.stages.length?' · '+hover.w.stages.length+' frac stages':''):' · '+hover.w.stages.length+' stage summaries'+wellTip(hover.w)):hover.p.name+' · '+hover.p.wells.length+' wells · Click to lock';if(!hover.q&&!hover.m)tip.textContent+=geoTip(hover);tip.style.left=Math.min(width-270,e.clientX+16)+'px';tip.style.top=Math.min(height-65,e.clientY+16)+'px';if(hover.w&&!hover.q)dwPoint(hover.w,hitStage(hover))}};
canvas.onpointerup=e=>{if(drag&&Math.hypot(e.clientX-drag.startX,e.clientY-drag.startY)<5){const hit=[...hits].reverse().find(h=>Math.hypot(h.x-e.clientX,h.y-e.clientY)<h.r);if(hit&&!hit.q&&(!pad||hit.p===pad)){if(!pad)selectPad(hit.p.id);if(hit.w){well=hit.w;if(hit.d)focusInterval(well,hit.d);else renderPanel();viewPicked();if(window.stratumDataWindow&&stratumDataWindow.shown)dwPick(hit.w,hitStage(hit))}}}drag=null};canvas.onpointercancel=()=>drag=null;canvas.onpointerleave=()=>{hover=null;tip.style.display='none'};
canvas.addEventListener('wheel',e=>{e.preventDefault();goal.scale=Math.max(.012,Math.min(2,goal.scale*Math.exp(-e.deltaY*.0015)))},{passive:false});
// ---------- the keyboard ----------
// As on the map: the arrows move across the scene, Shift and an arrow turn it
// (left, right) and tilt it (up, down), + and − zoom. Held, they keep going,
// a little each frame. Not while typing or choosing in a menu.
const navKeys=new Set(),NAV=['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','+','=','-','_'];let navShift=false,navLast=0;
const typing=t=>!!(t&&t.closest&&t.closest('input,select,textarea,[contenteditable=""],[contenteditable=true]'));
addEventListener('keydown',e=>{if(active&&colorBy==='gamma'&&SL&&!typing(e.target)&&SL.stepKey(e,SL.available(areaWells()),setLogType)){e.preventDefault();return}});
addEventListener('keydown',e=>{navShift=e.shiftKey;if(!active||e.metaKey||e.ctrlKey||e.altKey||!NAV.includes(e.key)||typing(e.target))return;e.preventDefault();if(!navKeys.size)navLast=0;navKeys.add(e.key);tip.style.display='none'});
addEventListener('keyup',e=>{navShift=e.shiftKey;navKeys.delete(e.key);if(e.key==='+'||e.key==='=')navKeys.delete('+'),navKeys.delete('=');if(e.key==='-'||e.key==='_')navKeys.delete('-'),navKeys.delete('_')});
addEventListener('blur',()=>{navKeys.clear();navShift=false});
function keyNav(){if(!navKeys.size)return;const now=performance.now(),dt=navLast?Math.min(.05,(now-navLast)/1000):1/60;navLast=now;const k=x=>navKeys.has(x)?1:0;
 const h=k('ArrowRight')-k('ArrowLeft'),v=k('ArrowDown')-k('ArrowUp'),z=Math.sign(k('+')+k('=')-k('-')-k('_'));
 if(navShift){camera.yaw+=h*1.5*dt;camera.pitch=Math.max(-.9,Math.min(1.3,camera.pitch+v*.9*dt))}
 else{camera.pan[0]-=h*620*dt;camera.pan[1]-=v*620*dt}
 if(z)goal.scale=Math.max(.012,Math.min(2,goal.scale*Math.exp(z*1.6*dt)))}

// ---------- Wine rack ----------
// A pad across its laterals (winerack.html), in a window of its own, so this
// view and the map stay exactly as they are. One window: each pad sent to it is
// added under the racks already there. Its wells show their 2D section here, in
// this page's dock (wellsection-host.js), following the rack's line. The window is found by its name; one
// still loading takes the pad from a queue it reads as it starts.
let rackHover=null;
const RACK_WIN='stratum-rack';
function openRackWindow(id){if(!id)return false;let w=null;const me=window.stratumSection&&window.stratumSection.id;
 try{w=window.open('',RACK_WIN,'popup,width=1240,height=920')}catch(e){}
 if(!w){rackBlocked(id);return false}
 try{if(w.stratumRacks){w.stratumRacks.add(id,me);w.focus();return true}
  if(/\/winerack(\.html)?$/.test(w.location.pathname)){(w.stratumRackQueue=w.stratumRackQueue||[]).push(id);w.focus();return true}}catch(e){}
 // a fresh window: load the racks into it
 try{w.location.href='winerack.html?pads='+encodeURIComponent(id)+(me?'&owner='+encodeURIComponent(me):'');w.focus()}catch(e){rackBlocked(id);return false}
 return true}
// a pop-up blocker in the way: a link instead, which opens the racks in a tab
function rackBlocked(id){let n=document.getElementById('rack-blocked');if(!n){n=document.createElement('div');n.id='rack-blocked';n.setAttribute('role','status');document.body.append(n)}
 n.innerHTML='Your browser blocked the wine rack window. <a target="'+RACK_WIN+'" href="winerack.html?pads='+encodeURIComponent(id)+'">Open the wine rack</a> <button type="button" aria-label="Dismiss">×</button>';n.hidden=false;n.querySelector('button').onclick=()=>{n.hidden=true};n.querySelector('a').onclick=()=>{n.hidden=true};clearTimeout(n._t);n._t=setTimeout(()=>{n.hidden=true},12000)}
window.stratumRack={open:openRackWindow};
const rackLayer=document.createElement('div');rackLayer.className='ug-rackbtns';overlay.append(rackLayer);
// where a pad's button rides: the middle of its toes
function toeMid(p){if(!p.toeMid)p.toeMid=[0,1,2].map(i=>p.wells.reduce((a,w)=>a+w.points.at(-1)[i],0)/p.wells.length);return p.toeMid}
// The buttons ride on each pad's cluster of toes as the scene turns; ones that
// would land on each other step down, the way the pad labels do.
function placeRackButtons(){if(!data)return;const placed=[];data.pads.forEach(p=>{let b=p.rackBtn;if(!b){b=p.rackBtn=document.createElement('button');b.type='button';b.className='ug-rackbtn';b.onclick=()=>openRackWindow(p.id);b.onmouseenter=b.onfocus=()=>{rackHover=p};b.onmouseleave=b.onblur=()=>{if(rackHover===p)rackHover=null};rackLayer.append(b)}
 const on=active&&(!pad||p===pad)&&!(SL&&SL.isLocalPad(p.id)&&p.wells.length<2),q=on?project(toeMid(p)):null,vis=on&&q[0]>20&&q[0]<width-20&&q[1]>90&&q[1]<height-30;b.hidden=!vis;if(!vis)return;
 b.textContent='Wine rack ↗';b.title='Wine rack: '+p.name+' across its laterals, in the wine rack window';b.setAttribute('aria-label',b.title);let y=q[1]+12;while(placed.some(l=>Math.abs(l.x-q[0])<90&&Math.abs(l.y-y)<30))y+=30;placed.push({x:q[0],y});b.style.transform=`translate(${Math.round(q[0])}px,${Math.round(y)}px) translateX(-50%)`;});}
// Leaving for a well view and coming back should land where you were, not at the
// default cluster. The camera, the focused pad and the selected well are stashed
// for this tab only, and restored once, so a normal close still reopens clean.
const UG_KEY='stratum.underground';
function ugSave(){if(!active)return;try{sessionStorage.setItem(UG_KEY,JSON.stringify(ugState()))}catch(e){}}
function ugState(){return({
 yaw:camera.yaw,pitch:camera.pitch,scale:camera.scale,target:camera.target.slice(),pan:camera.pan.slice(),
 pad:pad?pad.id:'',wa:well&&well.well?well.well.wa:'',entryCamera,
 stage:stage?stage.label:null,interval:interval?interval.n:null,colorBy,metric:UGX.metric,asOf:UGX.asOf,area:data?data.pads.map(p=>p.id):null,areaName,
 panelScroll:overlay.querySelector('.ug-panel').scrollTop,section:sectionOn,fluor:showFluor,label:pad?pad.name:areaTitle.replace(/ · Below the surface$/,''),
 surface:{center:map.getCenter().toArray(),zoom:map.getZoom(),bearing:map.getBearing(),pitch:map.getPitch()}})}
function ugClear(){try{sessionStorage.removeItem(UG_KEY)}catch(e){}}
addEventListener('pagehide',ugSave);
overlay.querySelector('#ug-back').addEventListener('click',ugClear);
// a saved session reads the 3D view as it is now (session.js)
if(typeof window!=='undefined'&&window.StratumSession)StratumSession.provide(()=>({[UG_KEY]:active?JSON.stringify(ugState()):null}));
(async()=>{let s=null;try{s=JSON.parse(sessionStorage.getItem(UG_KEY)||'null')}catch(e){}
 if(!s)return;ugClear();
 try{if(!s.area)return;await loadArea(s.area)}catch(e){return}
 if(s.areaName){areaName=s.areaName;areaTitle=areaName+' · Below the surface';overlay.querySelector('.ug-title').textContent=areaTitle}
 active=true;overlay.inert=false;overlay.classList.add('active');overlay.setAttribute('aria-hidden','false');resize();
 if(s.metric)UGX.metric=s.metric;
 if(s.colorBy&&s.colorBy!=='pad')await setColor(s.colorBy);
 if(s.asOf!=null)setAsOf(s.asOf);
 if(s.fluor)setFluor(true);
 selectPad(s.pad||'');
 if(s.wa&&pad){const w=pad.wells.find(x=>x.well&&x.well.wa===s.wa);if(w){well=w;stage=w.stages.find(x=>x.label===s.stage)||null;interval=w.depth_intervals.find(x=>x.n===s.interval)||null;renderPanel()}}
 if(s.section&&pad&&well&&window.stratumSection)window.stratumSection.view(well.well.wa,stage?stage.label:null);
 if(s.entryCamera)entryCamera=structuredClone(s.entryCamera);
 overlay.querySelector('.ug-panel').scrollTop=s.panelScroll||0;
 if(s.surface)map.jumpTo(s.surface);
 camera.yaw=s.yaw;camera.pitch=s.pitch;camera.scale=s.scale;
 camera.pan=s.pan.slice();camera.target=s.target.slice();
 goal.scale=s.scale;goal.target=s.target.slice();
 draw();button.textContent='Change View';
})();
})();
