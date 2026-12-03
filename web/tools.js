/* Copyright (c) 2026 unlimitedera. All Rights Reserved. Tools page: upload scheduler and competitor checker (experimental). */

let toolsTab="sched",toolsTimer=null;
const schWhenText=(ts)=>new Date(ts*1000).toLocaleString(undefined,{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
const tnum=n=>n==null?"-":n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?(n/1e3).toFixed(1)+"K":String(n);
const tinput=d=>{const z=n=>String(n).padStart(2,"0");return `${d.getFullYear()}-${z(d.getMonth()+1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`};
function nextSlot(b){const d=new Date();d.setHours(b.hour+1,0,0,0);let n=0;while(((d.getDay()+6)%7)!==b.wday||d<=new Date()){d.setDate(d.getDate()+1);d.setHours(b.hour+1,0,0,0);if(++n>14)break}return d}

async function toolsView(){
 view="tools";
 app().innerHTML=`<div class="phead"><div><h1>Tools</h1><p class="mu">Helpers around your clips.</p></div></div>
 <div class="card" style="border-left:3px solid var(--org);margin-bottom:16px"><b>Experimental and still a work in progress.</b>
  <span class="mu"> These tools are new. They can be incomplete, change from one version to the next, and sometimes get things wrong. Check what they do before you rely on them.</span></div>
 <div class="tabs ttabs" role="tablist">${[["sched","Upload scheduler"],["reshare","Reshare finder"],["comp","Competitor checker"],["watch","Source watcher"],["title","Title lab"],["res","Results"],["kit","Cross-post kit"],["trend","Trend match"],["brand","Branding"]].map(([k,t])=>`<button role="tab" data-tt="${k}" class="${toolsTab==k?"on":""}">${t}</button>`).join("")}</div>
 <div id="toolsBody"></div>`;
 app().querySelectorAll("[data-tt]").forEach(b=>b.onclick=()=>{toolsTab=b.dataset.tt;toolsView()});
 clearTimeout(toolsTimer);
 if(toolsTab=="sched")schedLoad();else if(toolsTab=="watch")watchLoad();else if(toolsTab=="title")titleLoad();else if(toolsTab=="res")resLoad();else if(toolsTab=="kit")kitLoad();else if(toolsTab=="trend")trendLoad();else if(toolsTab=="brand")brandLoad();else if(toolsTab=="reshare")reshareLoad();else compLoad()}

/* ---------------- scheduler ---------------- */
const SCH={view:"list",month:null,proj:null,vid:null,sel:[],q:"",mode:"gap",when:null,gap:3,per:3,from:9,to:21,d:null,busy:false};
const skey=(j,c)=>j+"|"+c;
const dayLabel=ts=>{const d=new Date(ts*1000),t=new Date();t.setHours(0,0,0,0);const n=Math.round((new Date(d).setHours(0,0,0,0)-t)/864e5);
 return n==0?"Today":n==1?"Tomorrow":n==-1?"Yesterday":d.toLocaleDateString(undefined,{weekday:"long",day:"numeric",month:"long"})};
const hhmm=ts=>new Date(ts*1000).toLocaleTimeString(undefined,{hour:"2-digit",minute:"2-digit"});
const schTimes=()=>{const base=SCH.when?new Date(SCH.when).getTime():NaN;if(isNaN(base))return[];const n=SCH.sel.length;
 if(SCH.mode=="same")return SCH.sel.map(()=>base);
 if(SCH.mode=="gap")return SCH.sel.map((_,i)=>base+i*SCH.gap*3600e3);
 const out=[],span=(SCH.to-SCH.from)*60/SCH.per;let day=new Date(base);day.setHours(0,0,0,0);
 for(let g=0;out.length<n&&g<400;g++){for(let k=0;k<SCH.per&&out.length<n;k++){const t=new Date(day);t.setMinutes(Math.round(SCH.from*60+(k+0.5)*span));if(t.getTime()>=base-60000)out.push(t.getTime())}day.setDate(day.getDate()+1)}
 return out};
const gapName=h=>h<1?Math.round(h*60)+" minutes":h==1?"hour":h<24?h+" hours":h==24?"day":h==48?"2 days":"week";
function schCheck(times,lim){ /* problems to show before anything is sent */
 const out=[],per={};times.forEach(t=>{const k=new Date(t).toDateString();per[k]=(per[k]||0)+1});
 const worst=Math.max(0,...Object.values(per));if(worst>lim.daily)out.push(`That is ${worst} uploads on one day. The most Clipsurge schedules for a day is ${lim.daily}.`);
 const s=[...times].sort((a,b)=>a-b);for(let i=1;i<s.length;i++)if(s[i]-s[i-1]<lim.gap_min*60e3-1000&&SCH.mode!="same"){out.push(`Uploads need at least ${lim.gap_min} minutes between them.`);break}
 if(SCH.mode=="day"&&(SCH.to-SCH.from)*60/SCH.per<lim.gap_min)out.push(`${SCH.per} clips do not fit between ${String(SCH.from).padStart(2,"0")}:00 and ${String(SCH.to).padStart(2,"0")}:00 with ${lim.gap_min} minutes between them. Widen the hours or lower the number.`);
 return out}

async function schedLoad(){
 if(view!="tools"||toolsTab!="sched")return;
 let d;try{d=await jget("/api/tools/schedule")}catch(e){return}
 SCH.d=d;const host=$("toolsBody");if(!host)return;
 if(!$("schPick")){
  host.innerHTML=`<div id="schNote"></div><div class="sch2"><div class="card" id="schPick"></div><div class="card schside" id="schForm"></div></div>
   <div class="card" style="margin-top:14px" id="schList"></div><div class="card" style="margin-top:14px" id="schPast"></div>`;
  if(!SCH.when){const x=new Date(Date.now()+3600e3*3);x.setMinutes(0,0,0);SCH.when=tinput(x)}}
 const alive=new Set();d.projects.forEach(p=>p.videos.forEach(v=>v.clips.forEach(c=>{if(!c.scheduled)alive.add(skey(v.id,c.id))})));
 SCH.sel=SCH.sel.filter(k=>alive.has(k));
 if(!SCH.proj||!d.projects.some(p=>p.id==SCH.proj))SCH.proj=d.projects.length?d.projects[0].id:null;
 schDraw();
 toolsTimer=setTimeout(schedLoad,d.items.some(i=>i.state=="uploading"||(i.state=="waiting"&&i.when<d.now+120))?3000:15000)}

function schDraw(){
 const d=SCH.d;if(!d)return;
 const put=(id,h,fn)=>{const el=$(id);if(el&&el.dataset.h!==h){el.dataset.h=h;el.innerHTML=h;fn&&fn(el)}};
 put("schNote",d.youtube?"":`<div class="card" style="border-left:3px solid var(--org);margin-bottom:14px"><b>YouTube is not connected.</b> <span class="mu">You can browse and plan, but nothing can be scheduled until you <a href="#/settings">connect it in Settings, Accounts</a>.</span></div>`);
 /* ---- picker: project -> video -> clips ---- */
 const P=d.projects.find(p=>p.id==SCH.proj),q=SCH.q.trim().toLowerCase();
 const V=P&&(P.videos.find(v=>v.id==SCH.vid)||null);
 const match=v=>!q||v.title.toLowerCase().includes(q)||v.clips.some(c=>c.title.toLowerCase().includes(q));
 const free=v=>v.clips.filter(c=>!c.scheduled).length;
 const pk=`<div class="phh"><h3>Choose clips</h3><input type="text" id="schQ" placeholder="Search videos and clips" value="${esc(SCH.q)}"></div>
  ${d.projects.length?`<div class="pk3">
   <div class="pkc1"><div class="pkh">Projects</div>${d.projects.map(p=>`<button class="pkp${p.id==SCH.proj?" on":""}" data-pp="${esc(p.id)}"><b>${esc(p.name)}</b><span>${p.videos.length} video${p.videos.length>1?"s":""} · ${p.videos.reduce((a,v)=>a+free(v),0)} clips</span></button>`).join("")}</div>
   <div class="pkc2"><div class="pkh">Videos${P?" in "+esc(P.name):""}</div>${P?P.videos.filter(match).map(v=>`<button class="pkv${v.id==SCH.vid?" on":""}" data-pv="${esc(v.id)}">
     <img alt="" loading="lazy" src="/api/jobs/${esc(v.id)}/thumb" onerror="this.style.visibility='hidden'"><span><b>${esc(v.title.slice(0,70))}</b><i>${free(v)} of ${v.clips.length} clips free${v.clips.some(c=>SCH.sel.includes(skey(v.id,c.id)))?` · ${v.clips.filter(c=>SCH.sel.includes(skey(v.id,c.id))).length} picked`:""}</i></span></button>`).join("")||`<div class="mu small" style="padding:10px">No video matches.</div>`:""}</div>
   <div class="pkc3"><div class="pkh">${V?"Clips":"Pick a video"} ${V&&free(V)?`<span class="pkall"><button class="g sm" data-all="1">Select all</button></span>`:""}</div>
    ${V?`<div class="pkgrid">${V.clips.filter(c=>!q||c.title.toLowerCase().includes(q)||V.title.toLowerCase().includes(q)).map(c=>{const k=skey(V.id,c.id),on=SCH.sel.includes(k);
     return `<button class="pkt${on?" on":""}${c.scheduled?" off":""}" data-pc="${esc(k)}" ${c.scheduled?"disabled":""} title="${esc(c.title)}"><img alt="" loading="lazy" src="/api/jobs/${esc(V.id)}/clips/${c.id}/poster" onerror="this.style.visibility='hidden'">
      <span class="pkb">${c.dur}s</span>${on?`<span class="pkck">✓</span>`:""}${c.scheduled?`<span class="pkst">Scheduled</span>`:c.posted?`<span class="pkst pst">Posted</span>`:""}<em>${esc(c.title.slice(0,46))}</em></button>`}).join("")}</div>`
     :`<div class="mu small" style="padding:14px">Pick a video on the left to see its clips.</div>`}</div></div>`
   :`<p class="mu" style="padding:10px 0">No finished clips yet. Make clips in a project, then come back to schedule them.</p>`}`;
 put("schPick",pk,el=>{
  const qi=el.querySelector("#schQ");if(qi)qi.oninput=e=>{SCH.q=e.target.value;clearTimeout(SCH.qt);SCH.qt=setTimeout(()=>{schDraw();const x=$("schQ");if(x){x.focus();x.setSelectionRange(x.value.length,x.value.length)}},180)};
  el.querySelectorAll("[data-pp]").forEach(b=>b.onclick=()=>{SCH.proj=b.dataset.pp;SCH.vid=null;schDraw()});
  el.querySelectorAll("[data-pv]").forEach(b=>b.onclick=()=>{SCH.vid=b.dataset.pv;schDraw()});
  el.querySelectorAll("[data-pc]").forEach(b=>b.onclick=()=>{const k=b.dataset.pc,i=SCH.sel.indexOf(k);if(i<0)SCH.sel.push(k);else SCH.sel.splice(i,1);schDraw()});
  const al=el.querySelector("[data-all]");if(al)al.onclick=()=>{V.clips.filter(c=>!c.scheduled).forEach(c=>{const k=skey(V.id,c.id);if(!SCH.sel.includes(k))SCH.sel.push(k)});schDraw()}});
 /* ---- side panel: what, when ---- */
 const find=k=>{const [j,c]=k.split("|");for(const p of d.projects)for(const v of p.videos)if(v.id==j){const cl=v.clips.find(x=>x.id==+c);if(cl)return{...cl,job:j,video:v.title}}return null};
 const picked=SCH.sel.map(find).filter(Boolean),times=schTimes(),multi=picked.length>1,problems=picked.length?schCheck(times,d.limits):[];
 const side=`<h3>Schedule</h3>
  ${picked.length?`<div class="schsel">${picked.map((c,i)=>`<div class="schs"><img alt="" src="/api/jobs/${esc(c.job)}/clips/${c.id}/poster" onerror="this.style.visibility='hidden'"><div class="grow"><b>${esc(c.title.slice(0,48))}</b><span>${c.dur}s · ${esc(c.video.slice(0,28))}</span>${times[i]?`<span class="schat">${esc(dayLabel(times[i]/1000))} ${hhmm(times[i]/1000)}</span>`:""}</div><button class="g sm" data-un="${esc(skey(c.job,c.id))}" title="Remove">✕</button></div>`).join("")}</div>`
   :`<p class="mu small">Pick one or more clips on the left.</p>`}
  <label class="schl">When${multi?" (first clip)":""}</label><input type="datetime-local" id="schWhen" value="${esc(SCH.when)}" min="${tinput(new Date())}">
  ${d.best_times.length?`<div class="schchips">${d.best_times.map((b,n)=>`<button class="g sm" data-slot="${n}" title="From your competitor check: ${b.ratio}x, ${b.n} videos">${esc(b.day.slice(0,3))} ${String(b.from).padStart(2,"0")}:00</button>`).join("")}</div>`:`<div class="schchips">${[["In 1 hour",1],["Tonight 20:00","t"],["Tomorrow 18:00","m"]].map(([t,v])=>`<button class="g sm" data-quick="${v}">${t}</button>`).join("")}</div>`}
  ${multi?`<label class="schl">Spacing</label><div class="segs"><button class="${SCH.mode=="gap"?"on":""}" data-mode="gap">Delay between</button><button class="${SCH.mode=="day"?"on":""}" data-mode="day">Through the day</button><button class="${SCH.mode=="same"?"on":""}" data-mode="same">Same time</button></div>
   ${SCH.mode=="gap"?`<label class="schl">Wait between uploads</label><select id="schGap">${[0.25,0.5,1,2,3,6,12,24,48,168].map(h=>`<option value="${h}"${h==SCH.gap?" selected":""}>${h==0.25?"15 minutes":h==0.5?"30 minutes":h==1?"1 hour":h<24?h+" hours":h==24?"1 day":h==48?"2 days":"1 week"}</option>`).join("")}</select>`:""}
   ${SCH.mode=="day"?`<label class="schl">Clips per day</label><select id="schPer">${[1,2,3,4,5,6].map(n=>`<option value="${n}"${n==SCH.per?" selected":""}>${n}</option>`).join("")}</select>
    <label class="schl">Between</label><div class="row" style="gap:8px;justify-content:flex-start"><select id="schFrom">${[...Array(24).keys()].map(h=>`<option value="${h}"${h==SCH.from?" selected":""}>${String(h).padStart(2,"0")}:00</option>`).join("")}</select><span class="mu">and</span><select id="schTo">${[...Array(24).keys()].map(h=>h+1).map(h=>`<option value="${h}"${h==SCH.to?" selected":""}>${String(h%24).padStart(2,"0")}:00</option>`).join("")}</select></div>`:""}
   ${SCH.mode=="same"?`<p class="mu small" style="margin:8px 0 0">They are still sent one at a time, at least ${d.limits.gap_min} minutes apart.</p>`:""}`:""}
  ${problems.map(t=>`<p class="schwarn">${esc(t)}</p>`).join("")}
  ${picked.length&&times.length?`<p class="mu small" style="margin:12px 0 0">${multi?`${picked.length} clips over ${new Set(times.map(t=>new Date(t).toDateString())).size} day${new Set(times.map(t=>new Date(t).toDateString())).size>1?"s":""}, from ${esc(dayLabel(times[0]/1000))} ${hhmm(times[0]/1000)} to ${esc(dayLabel(times[times.length-1]/1000))} ${hhmm(times[times.length-1]/1000)}.`:""}</p>`:""}
  <button id="schGo" class="schgo" ${picked.length&&d.youtube&&!SCH.busy&&!problems.length?"":"disabled"}>${SCH.busy?"Scheduling...":picked.length?`Schedule ${picked.length} clip${multi?"s":""}`:"Schedule"}</button>
  <p class="mu small" style="margin:10px 0 0">Posted as <b>${esc(d.privacy)}</b> on YouTube. <b>Clipsurge must be running</b> at that time; if the PC was off, it goes up when you start it again.</p>
  <details class="schrules"><summary>YouTube limits and what Clipsurge does about them</summary><ul>
   <li>YouTube gives an app a daily allowance of 10,000 units, and one upload costs 1,600. That is about ${d.limits.daily} uploads a day. Searches in the competitor checker use the same allowance.</li>
   <li>Clipsurge never schedules more than ${d.limits.daily} for a day, never sends more than ${d.limits.daily} in 24 hours, and keeps at least ${d.limits.gap_min} minutes between two uploads, even when many are overdue.</li>
   <li>Posting many near-identical clips a day can look like spam to YouTube. One to three a day, at different hours, is the safer choice.</li>
   <li>You stay responsible for what you post and for YouTube's rules.</li></ul></details>`;
 put("schForm",side,el=>{
  const w=el.querySelector("#schWhen");if(w)w.onchange=e=>{SCH.when=e.target.value;schDraw()};
  el.querySelectorAll("[data-slot]").forEach(b=>b.onclick=()=>{SCH.when=tinput(nextSlot(d.best_times[+b.dataset.slot]));schDraw()});
  el.querySelectorAll("[data-quick]").forEach(b=>b.onclick=()=>{const v=b.dataset.quick,x=new Date();if(v=="1")x.setTime(Date.now()+3600e3);else if(v=="t"){x.setHours(20,0,0,0);if(x<=new Date())x.setDate(x.getDate()+1)}else{x.setDate(x.getDate()+1);x.setHours(18,0,0,0)}
   x.setSeconds(0,0);SCH.when=tinput(x);schDraw()});
  el.querySelectorAll("[data-mode]").forEach(b=>b.onclick=()=>{SCH.mode=b.dataset.mode;schDraw()});
  const g=el.querySelector("#schGap");if(g)g.onchange=e=>{SCH.gap=+e.target.value;schDraw()};
  const pe=el.querySelector("#schPer");if(pe)pe.onchange=e=>{SCH.per=+e.target.value;schDraw()};
  const fr=el.querySelector("#schFrom");if(fr)fr.onchange=e=>{SCH.from=+e.target.value;if(SCH.to<=SCH.from)SCH.to=Math.min(24,SCH.from+1);schDraw()};
  const to=el.querySelector("#schTo");if(to)to.onchange=e=>{SCH.to=+e.target.value;if(SCH.from>=SCH.to)SCH.from=Math.max(0,SCH.to-1);schDraw()};
  el.querySelectorAll("[data-un]").forEach(b=>b.onclick=()=>{SCH.sel=SCH.sel.filter(k=>k!=b.dataset.un);schDraw()});
  const go=el.querySelector("#schGo");if(go)go.onclick=async()=>{
   const ts=schTimes();if(ts.some(t=>isNaN(t))){toast("Pick a date and time","err");return}
   SCH.busy=true;schDraw();let ok=0,bad="";
   for(let i=0;i<picked.length;i++){const c=picked[i],t=new Date(ts[i]);
    const r=await post("/api/tools/schedule",{job:c.job,clip:c.id,when:tinput(t)});
    if(r.ok){ok++;SCH.sel=SCH.sel.filter(k=>k!=skey(c.job,c.id))}else bad=(await r.json().catch(()=>({}))).detail||"Could not schedule"}
   SCH.busy=false;if(ok)toast(`Scheduled ${ok} clip${ok>1?"s":""}`);if(bad)toast(bad,"err");
   try{SCH.d=await jget("/api/tools/schedule")}catch(e){}schDraw()}});
 /* ---- coming up, grouped by day ---- */
 const pend=d.items.filter(i=>i.state=="waiting"||i.state=="uploading"),past=d.items.filter(i=>i.state=="done"||i.state=="error").reverse().slice(0,20);
 const st={waiting:["Waiting","var(--lime)"],uploading:["Uploading","var(--vio)"],done:["Posted","var(--lime)"],error:["Failed","var(--red)"]};
 const row=i=>`<div class="tl" data-sid="${i.id}"><div class="tlt">${hhmm(i.when)}</div>
   <img class="tli" alt="" src="/api/jobs/${esc(i.job)}/clips/${i.clip}/poster" onerror="this.style.visibility='hidden'">
   <div class="grow"><div class="utt">${esc(i.title)}${i.gone?` <span class="mu small">(clip was deleted)</span>`:""}</div>
    <div class="mu small">${i.video?esc(i.video.slice(0,54)):""}${i.dur?" · "+i.dur+"s":""}${i.state=="waiting"&&i.when<d.now?(i.note=="limit"?" · waiting: the upload allowance for 24 hours is used":i.note=="gap"?" · waiting a few minutes after the last upload":" · overdue, goes up as soon as Clipsurge can"):""}${i.error?` · <span style="color:var(--red)">${esc(i.error)}</span>`:""}</div></div>
   <span class="tlst" style="color:${st[i.state][1]}">${st[i.state][0]}</span>
   ${i.state=="done"&&i.url?`<a class="btn g sm" href="${esc(i.url)}" target="_blank" rel="noopener">Open</a>`:""}
   ${i.state=="error"?`<button class="g sm" data-retry="${i.id}">Try again</button>`:""}
   ${i.state=="waiting"?`<button class="g sm" data-move="${i.id}">Change time</button>`:""}
   <button class="g sm" data-cancel="${i.id}" data-waiting="${i.state!="done"&&i.state!="error"?1:""}" title="${i.state=="uploading"?"Stop this upload. Nothing gets published.":i.state=="waiting"?"Cancel this upload":"Remove from the list"}">${i.state=="waiting"||i.state=="uploading"?"Cancel":"✕"}</button></div>`;
 const days=[];pend.forEach(i=>{const k=dayLabel(i.when),g=days.find(x=>x[0]==k);g?g[1].push(i):days.push([k,[i]])});
 const wire=el=>{
  el.querySelectorAll("[data-cancel]").forEach(b=>b.onclick=async()=>{
   if(b.dataset.waiting&&!await confirmBox("Cancel upload","This clip will not be uploaded at the scheduled time.","Cancel upload"))return;
   const r=await api("/api/tools/schedule/"+b.dataset.cancel,{method:"DELETE"});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not cancel","err");schLoadNow()});
  el.querySelectorAll("[data-retry]").forEach(b=>b.onclick=async()=>{const r=await post(`/api/tools/schedule/${b.dataset.retry}/retry`,{});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not retry","err");else toast("Uploading in a moment");schLoadNow()});
  el.querySelectorAll("[data-move]").forEach(b=>b.onclick=()=>{const w=b.closest("[data-sid]");if(w.nextElementSibling&&w.nextElementSibling.classList.contains("tlm")){w.nextElementSibling.remove();return}
   w.insertAdjacentHTML("afterend",`<div class="tlm"><input type="datetime-local" data-mw value="${tinput(new Date(w.dataset.when?+w.dataset.when:Date.now()+3600e3))}"><button class="sm" data-mok>Save</button><button class="g sm" data-mno>Close</button></div>`);
   const bx=w.nextElementSibling;bx.querySelector("[data-mno]").onclick=()=>bx.remove();
   bx.querySelector("[data-mok]").onclick=async()=>{const r=await post(`/api/tools/schedule/${b.dataset.move}/move`,{when:bx.querySelector("[data-mw]").value});
    if(r.ok){toast("Time changed");schLoadNow()}else toast((await r.json().catch(()=>({}))).detail||"Could not change","err")}})};
 const head=`<div class="row sp" style="margin-bottom:6px"><h3 style="margin:0">Coming up ${pend.length?`<span class="mu small">(${pend.length})</span>`:""}</h3><div class="segs" style="width:190px"><button class="${SCH.view=="list"?"on":""}" data-view="list">List</button><button class="${SCH.view=="cal"?"on":""}" data-view="cal">Calendar</button></div></div>`;
 const wire2=el=>{wire(el);el.querySelectorAll("[data-view]").forEach(b=>b.onclick=()=>{SCH.view=b.dataset.view;schDraw()});calWire(el,d)};
 put("schList",head+(SCH.view=="cal"?calHtml(d):(days.length?days.map(([k,g])=>`<div class="tld">${esc(k)}</div>${g.map(row).join("")}`).join(""):`<p class="mu small">Nothing scheduled. Pick clips above and choose a time.</p>`)),wire2);
 put("schPast",past.length?`<h3>Done and failed</h3>${past.map(row).join("")}`:"",wire);$("schPast").style.display=past.length?"":"none"}
function calHtml(d){
 const m=SCH.month||(SCH.month=new Date(new Date().getFullYear(),new Date().getMonth(),1)),first=new Date(m.getFullYear(),m.getMonth(),1);
 const start=new Date(first);start.setDate(1-((first.getDay()+6)%7));const today=new Date().toDateString();
 const by={};d.items.forEach(i=>{const k=new Date(i.when*1000).toDateString();(by[k]=by[k]||[]).push(i)});
 const good=new Set((d.best_times||[]).map(b=>b.wday));let cells="";
 for(let n=0;n<42;n++){const x=new Date(start);x.setDate(start.getDate()+n);const k=x.toDateString(),items=(by[k]||[]).sort((a,b)=>a.when-b.when),out=x.getMonth()!=m.getMonth();
  const cnt=items.filter(i=>i.state=="waiting"||i.state=="uploading").length;
  cells+=`<div class="cald${out?" out":""}${k==today?" today":""}${good.has((x.getDay()+6)%7)?" best":""}" data-day="${tinput(new Date(x.getFullYear(),x.getMonth(),x.getDate(),12)).slice(0,10)}">
   <div class="calh"><span>${x.getDate()}</span>${cnt>=d.limits.daily?`<i title="Full: ${d.limits.daily} uploads is the daily limit">full</i>`:""}</div>
   ${items.slice(0,4).map(i=>`<div class="calc ${i.state}" ${i.state=="waiting"?`draggable="true" data-drag="${i.id}"`:""} title="${esc(i.title)}"><b>${hhmm(i.when)}</b> ${esc(i.title.slice(0,22))}</div>`).join("")}${items.length>4?`<div class="calm">+${items.length-4} more</div>`:""}</div>`}
 return `<div class="calnav"><button class="g sm" data-cm="-1">‹</button><b>${m.toLocaleDateString(undefined,{month:"long",year:"numeric"})}</b><button class="g sm" data-cm="1">›</button><button class="g sm" data-cm="0">Today</button>
  <span class="mu small">Drag a waiting clip to another day to move it (the time of day stays). ${good.size?"Shaded days are your best posting days.":""}</span></div>
  <div class="calg">${["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].map(w=>`<div class="calw">${w}</div>`).join("")}${cells}</div>`}
function calWire(el,d){
 el.querySelectorAll("[data-cm]").forEach(b=>b.onclick=()=>{const v=+b.dataset.cm,m=SCH.month||new Date();SCH.month=v==0?new Date(new Date().getFullYear(),new Date().getMonth(),1):new Date(m.getFullYear(),m.getMonth()+v,1);schDraw()});
 el.querySelectorAll("[data-drag]").forEach(c=>{c.ondragstart=e=>{e.dataTransfer.setData("text/plain",c.dataset.drag);e.dataTransfer.effectAllowed="move"}});
 el.querySelectorAll("[data-day]").forEach(c=>{c.ondragover=e=>{e.preventDefault();c.classList.add("drop")};c.ondragleave=()=>c.classList.remove("drop");
  c.ondrop=async e=>{e.preventDefault();c.classList.remove("drop");const id=e.dataTransfer.getData("text/plain"),it=d.items.find(i=>i.id==id);if(!it)return;
   const old=new Date(it.when*1000),[y,mo,da]=c.dataset.day.split("-").map(Number),nw=new Date(y,mo-1,da,old.getHours(),old.getMinutes());
   if(nw.toDateString()==old.toDateString())return;
   const r=await post(`/api/tools/schedule/${id}/move`,{when:tinput(nw)});
   if(r.ok){toast("Moved to "+nw.toLocaleDateString(undefined,{weekday:"long",day:"numeric",month:"long"}));schLoadNow()}else toast((await r.json().catch(()=>({}))).detail||"Could not move","err")}});
}
function schLoadNow(){clearTimeout(toolsTimer);schedLoad()}

/* ---------------- competitor checker ---------------- */
async function compLoad(){
 if(view!="tools"||toolsTab!="comp")return;
 let d;try{d=await jget("/api/tools/competitors")}catch(e){return}
 const host=$("toolsBody");if(!host)return;
 const L=d.learned,busy=d.state.busy;
 const chan=(c,sug)=>`<div class="trow"><div class="grow"><div class="utt">${esc(c.name)} <span class="mu small">${esc(c.handle||"")}</span></div>
  <div class="mu small">${tnum(c.subs)} subscribers · ${c.videos} videos${c.read_videos?` · ${c.read_videos} read`:""}${sug&&c.query?` · found by "${esc(c.query)}"`:""}${sug&&c.near===false?" · much bigger or smaller than you":""}</div></div>
  <a class="btn g sm" target="_blank" rel="noopener" href="https://www.youtube.com/channel/${c.id}">Open</a>
  ${sug?`<button class="sm" data-acc="${c.id}" ${busy?"disabled":""}>Track</button>`:""}<button class="g sm" data-rmc="${c.id}" title="Remove">✕</button></div>`;
 const html=`
  ${!d.connected||!d.can_read?`<div class="card"><p style="color:var(--org)">${!d.connected?"YouTube is not connected.":"YouTube is connected without permission to read."} <a href="#/settings">Open Settings, Accounts</a> to ${d.connected?"reconnect it":"connect it"}. The checker reads your channel and public data of other channels through YouTube's official API.</p></div>`:""}
  <div class="card"><h3>How it works</h3>
   <p class="mu small">It reads your channel, searches YouTube for short videos on your topics, and picks channels of a similar size. Then it reads their recent uploads and looks at which ones did far better than that channel's usual (twice as well or more). From those it works out clip length, title habits, posting times and words worth using. It uses public numbers only, so it shows what went with success, not what caused it. One search costs part of your daily YouTube limit, so it does not run on its own.</p>
   <div class="row" style="gap:8px;flex-wrap:wrap;justify-content:flex-start;align-items:center">
    <button id="cmFind" ${busy||!d.can_read?"disabled":""}>Find similar channels</button><button class="g" id="cmRef" ${busy||!d.can_read||!d.tracked.length?"disabled":""}>Update what I track</button>
    <input type="text" id="cmQ" placeholder="Add a channel: @handle, link or name" style="min-width:260px"><button class="g" id="cmAdd" ${busy||!d.can_read?"disabled":""}>Add</button></div>
   <div class="row" style="gap:8px;margin-top:10px;justify-content:flex-start;align-items:center"><span class="mu small">Topics to search (optional, up to 4, separate with commas)</span><input type="text" id="cmTopics" value="${esc((d.queries||[]).join(", "))}" placeholder="for example: gta 6 funny moments, gta online" style="min-width:380px"><span id="cmTopicsNote" class="mu small"></span></div>
   ${busy?`<div class="mu small" style="margin-top:10px">${esc(d.state.msg||"Working")}</div><div class="bar big"><b style="width:${Math.max(4,d.state.pct||0)}%"></b></div>`:""}
   ${d.state.error?`<p style="color:var(--red);margin-top:8px">${esc(d.state.error)}</p>`:""}
   ${d.own?`<p class="mu small" style="margin-top:10px">Your channel: <b>${esc(d.own.name)}</b>, ${tnum(d.own.subs)} subscribers. ${d.fetched?"Last checked "+schWhenText(d.fetched)+".":""}${d.queries&&d.queries.length?" Searched for: "+d.queries.map(q=>`"${esc(q)}"`).join(", ")+".":""}${d.topics_left&&d.topics_left.length?` <b>Not searched</b> (only 4 topics per check, to save your YouTube quota): `+d.topics_left.map(q=>`"${esc(q)}"`).join(", ")+".":""}</p>`:""}</div>
  ${d.suggested.length?`<div class="card" style="margin-top:14px"><h3>Channels it found</h3><p class="mu small">Pick the ones that really compete with you. Only tracked channels are studied.</p>${d.suggested.map(c=>chan(c,true)).join("")}</div>`:""}
  ${d.tracked.length?`<div class="card" style="margin-top:14px"><h3>Channels you track (${d.tracked.length})</h3>${d.tracked.map(c=>chan(c,false)).join("")}</div>`:""}
  ${d.text?`<div class="card" style="margin-top:14px"><h3>What they say</h3>
   <p class="mu small">It reads the captions of their shorts (from YouTube, no video is downloaded) and compares the words of standout shorts with the rest. Then it trains a small model and tests it on channels it was <b>not</b> trained on. Only a model that passes that test is used when Clipsurge picks clips.</p>
   ${d.text.n?`<p>${d.text.n} shorts with captions (${d.text.pos} standout, ${d.text.neg} ordinary) from ${d.text.channels} channels.</p>`:""}
   ${d.text.auc!=null?`<div class="lw3" style="grid-template-columns:repeat(3,1fr)"><div><b>${d.text.auc.toFixed(2)}</b><span>accuracy on channels it did not see (0.50 is a coin flip, it needs 0.58)</span></div>
     <div><b style="color:${d.text.used?"var(--lime)":"var(--org)"}">${d.text.used?"Used":"Not used"}</b><span>${d.text.used?"nudges clip picking":"too weak to trust"}</span></div>
     ${d.text.own?`<div><b>${d.text.own.spearman>0?"+":""}${d.text.own.spearman}</b><span>match with how your own ${d.text.own.n} shorts did (-1 to 1, 0 is none)</span></div>`:`<div><b>-</b><span>your own shorts: need 10 with captions to check</span></div>`}</div>`:""}
   ${d.text.why?`<p class="mu small" style="margin-top:10px;color:var(--org)">${esc(d.text.why)}</p>`:""}
   ${(d.text.advice||[]).length?`<ul style="margin:10px 0 0 18px;line-height:1.7">${d.text.advice.map(a=>`<li>${esc(a)}</li>`).join("")}</ul>`:""}
   ${(d.openings||[]).length?`<h4 style="margin:16px 0 6px">How their best shorts open</h4>${d.openings.map(o=>`<div class="trow"><div class="grow"><a class="utt" target="_blank" rel="noopener" href="https://www.youtube.com/shorts/${o.id}">"${esc(o.hook)}"</a><div class="mu small">${esc(o.channel)} · ${o.ratio}x their usual</div></div></div>`).join("")}`:""}
   <label class="row" style="gap:8px;justify-content:flex-start;margin-top:14px;cursor:pointer"><input type="checkbox" id="cmText" ${d.use_text_model?"checked":""}>
    <span>Let the clip picker use this model <span class="mu small">(a small push, up to 8 points of 100, only while it passes its test)</span></span></label></div>`:""}
  ${L?`<div class="card" style="margin-top:14px"><h3>What it learned</h3>
   <p class="mu small">${L.n_videos} shorts from ${L.n_channels} channels${L.n_hits!=null?`, ${L.n_hits} of them standouts`:""}.</p>
   <ul style="margin:8px 0 0 18px;line-height:1.7">${L.advice.map(a=>`<li>${esc(a)}</li>`).join("")}</ul>
   ${L.top_videos&&L.top_videos.length?`<h4 style="margin:16px 0 6px">Their best shorts</h4>${L.top_videos.map(v=>`<div class="trow"><div class="grow"><a class="utt" target="_blank" rel="noopener" href="https://www.youtube.com/shorts/${v.id}">${esc(v.title)}</a><div class="mu small">${esc(v.channel)} · ${tnum(v.views)} views · ${v.dur}s · ${v.ratio}x their usual</div></div></div>`).join("")}`:""}
   ${L.caveat?`<p class="mu small" style="margin-top:10px">${esc(L.caveat)}</p>`:""}
   <label class="row" style="gap:8px;justify-content:flex-start;margin-top:14px;cursor:pointer"><input type="checkbox" id="cmUse" ${d.use_in_clipping?"checked":""} ${(L.hints&&L.hints.keywords&&L.hints.keywords.length)?"":"disabled"}>
    <span>Use these words when picking clips <span class="mu small">(a small nudge toward moments that talk about them, never the main reason for a pick. Off by default.)</span></span></label></div>`:""}`;
 if(host.dataset.h!==html){const q=$("cmQ")?$("cmQ").value:"",tp=$("cmTopics")&&document.activeElement===$("cmTopics")?$("cmTopics").value:null;host.dataset.h=html;host.innerHTML=html;if($("cmQ"))$("cmQ").value=q;if(tp!=null&&$("cmTopics"))$("cmTopics").value=tp;
  const act=async(url,m="POST")=>{const r=await api(url,{method:m,headers:{"Content-Type":"application/json"},body:m=="POST"?"{}":undefined});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Did not work","err");compLoad()};
  const cmNote=()=>{const t=[...new Set($("cmTopics").value.split(/[,;\n]/).map(s=>s.trim()).filter(Boolean))];$("cmTopicsNote").innerHTML=t.length>4?`<b>Only the first 4 are searched:</b> ${t.slice(4).map(esc).join(", ")} will be left out.`:t.length?`${t.length} of 4 topics`:"";};$("cmTopics").oninput=cmNote;cmNote();
  $("cmFind").onclick=()=>act("/api/tools/competitors/refresh?find=true&topics="+encodeURIComponent($("cmTopics").value));$("cmRef").onclick=()=>act("/api/tools/competitors/refresh");
  $("cmAdd").onclick=async()=>{const q=$("cmQ").value.trim();if(!q)return;$("cmAdd").disabled=true;const r=await post("/api/tools/competitors/add",{q});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not add","err");else $("cmQ").value="";compLoad()};
  $("cmQ").onkeydown=e=>{if(e.key=="Enter")$("cmAdd").click()};
  host.querySelectorAll("[data-acc]").forEach(b=>b.onclick=()=>act(`/api/tools/competitors/${b.dataset.acc}/accept`));
  host.querySelectorAll("[data-rmc]").forEach(b=>b.onclick=()=>act(`/api/tools/competitors/${b.dataset.rmc}`,"DELETE"));
  if($("cmText"))$("cmText").onchange=async e=>{await post("/api/tools/competitors/use",{on:e.target.checked,which:"text"});toast(e.target.checked?"Picker will use the word model":"Not used")}
  if($("cmUse"))$("cmUse").onchange=async e=>{await post("/api/tools/competitors/use",{on:e.target.checked});toast(e.target.checked?"Competitor words will be used":"Not used")}}
 toolsTimer=setTimeout(compLoad,busy?1500:20000)}

/* ---------------- source watcher ---------------- */
async function watchLoad(){
 if(view!="tools"||toolsTab!="watch")return;
 let d;try{d=await jget("/api/tools/watch")}catch(e){return}
 const host=$("toolsBody");if(!host)return;
 const ago=t=>{if(!t)return "never";const m=Math.round((Date.now()/1000-t)/60);return m<1?"just now":m<60?m+" min ago":m<1440?Math.round(m/60)+" h ago":Math.round(m/1440)+" days ago"};
 const keepProj=$("wProj")?$("wProj").value:"";
 const html=`<div class="card"><h3>How it works</h3>
  <p class="mu small">Name a YouTube channel you follow. When it posts a new video, Clipsurge adds the video to the project you choose and makes clips with that project's settings. It checks every ${d.every_min} minutes, only looks at videos posted <b>after</b> you started following, skips shorts, live streams and videos outside your length limits, and queues at most 2 new videos per channel per check. <b>Nothing is posted for you.</b> The clips wait in the project for your review. Only follow channels whose videos you have the right to use.</p>
  <div class="row" style="gap:8px;flex-wrap:wrap;justify-content:flex-start;align-items:center">
   <input type="text" id="wQ" placeholder="Channel link or @handle" style="min-width:260px">
   <select id="wProj">${d.projects.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("")}</select>
   <span class="mu small">Videos of</span><input type="number" id="wMin" value="5" min="1" max="120" style="width:70px"><span class="mu small">minutes to</span><input type="number" id="wMax" value="4" min="0.5" max="12" step="0.5" style="width:70px"><span class="mu small">hours</span>
   <button id="wAdd">Follow</button></div></div>
  <div class="card" style="margin-top:14px"><div class="row sp" style="margin-bottom:6px"><h3 style="margin:0">Channels you follow (${d.items.length})</h3><button class="g sm" id="wNow" ${d.busy||!d.items.length?"disabled":""}>${d.busy?"Checking...":"Check now"}</button></div>
   ${d.items.length?d.items.map(i=>`<div class="trow"><div class="grow"><div class="utt">${esc(i.name)} ${i.paused?`<span class="chip">Paused</span>`:""}</div>
     <div class="mu small">Into <b>${esc(i.project_name)}</b> · ${i.min_min}+ minutes · checked ${ago(i.last_check)} · ${i.queued} queued so far${i.last_video?` · latest: ${esc(i.last_video)}`:""}${i.error?` · <span style="color:var(--red)">${esc(i.error)}</span>`:""}</div></div>
     <a class="btn g sm" target="_blank" rel="noopener" href="https://www.youtube.com/channel/${esc(i.channel)}">Open</a><button class="g sm" data-wp="${i.id}" data-on="${i.paused?0:1}">${i.paused?"Resume":"Pause"}</button><button class="g sm" data-wd="${i.id}" title="Stop following">✕</button></div>`).join("")
    :`<p class="mu small">You are not following any channel yet.</p>`}</div>
  ${d.log.length?`<div class="card" style="margin-top:14px"><h3>What happened</h3>${d.log.slice(0,15).map(e=>`<div class="tl"><div class="tlt" style="width:90px;font-size:12px">${ago(e.t)}</div><div class="grow small">${esc(e.msg)}</div></div>`).join("")}</div>`:""}`;
 if(host.dataset.h!==html){const q=$("wQ")?$("wQ").value:"";host.dataset.h=html;host.innerHTML=html;if($("wQ"))$("wQ").value=q;if(keepProj&&$("wProj"))$("wProj").value=keepProj;
  $("wAdd").onclick=async()=>{const b=$("wAdd");b.disabled=true;b.textContent="Looking...";
   const r=await post("/api/tools/watch",{q:$("wQ").value,project:$("wProj").value,min_minutes:+$("wMin").value||5,max_hours:+$("wMax").value||4});
   if(r.ok){toast("Following. New videos from now on will be clipped.");$("wQ").value=""}else toast((await r.json().catch(()=>({}))).detail||"Could not follow","err");watchLoad()};
  $("wQ").onkeydown=e=>{if(e.key=="Enter")$("wAdd").click()};
  $("wNow").onclick=async()=>{await post("/api/tools/watch/check",{});toast("Checking now");setTimeout(watchLoad,1500)};
  host.querySelectorAll("[data-wp]").forEach(b=>b.onclick=async()=>{await post(`/api/tools/watch/${b.dataset.wp}/pause`,{paused:b.dataset.on=="1"});watchLoad()});
  host.querySelectorAll("[data-wd]").forEach(b=>b.onclick=async()=>{if(!await confirmBox("Stop following","Clips already made stay in your project.","Stop following"))return;await api("/api/tools/watch/"+b.dataset.wd,{method:"DELETE"});watchLoad()})}
 toolsTimer=setTimeout(watchLoad,d.busy?2000:20000)}

/* ---------------- title lab ---------------- */
const TL={tree:null,p:null,v:null,c:null,res:null,busy:false};
async function titleLoad(){
 if(view!="tools"||toolsTab!="title")return;
 if(!TL.tree){try{TL.tree=(await jget("/api/tools/clips")).projects}catch(e){return}}
 const host=$("toolsBody");if(!host)return;
 const T=TL.tree;if(!T.length){host.innerHTML=`<div class="card"><p class="mu">No finished clips yet. Make clips first.</p></div>`;return}
 if(!T.some(p=>p.id==TL.p))TL.p=T[0].id;const P=T.find(p=>p.id==TL.p);
 if(!P.videos.some(v=>v.id==TL.v))TL.v=P.videos[0].id;const V=P.videos.find(v=>v.id==TL.v);
 if(!V.clips.some(c=>c.id==TL.c))TL.c=V.clips[0].id;const C=V.clips.find(c=>c.id==TL.c),R=TL.res&&TL.res.key==TL.v+"|"+TL.c?TL.res.d:null;
 const chip=(t,on)=>`<span class="chip ${on?"idea":""}">${esc(t)}</span>`;
 const html=`<div class="card"><h3>Title lab</h3>
  <p class="mu small">Pick a clip and the connected AI model writes title options for it. It reads what the clip says, your own best titles, the titles of standout shorts from channels you track (Competitor checker) and the tags trending now. Each option is checked against the clip's words. Run the Competitor checker first to give it more to work from.</p>
  <div class="tlsel"><div><label class="schl">Project</label><select id="tlP">${T.map(p=>`<option value="${esc(p.id)}"${p.id==TL.p?" selected":""}>${esc(p.name)}</option>`).join("")}</select></div>
   <div><label class="schl">Video</label><select id="tlV">${P.videos.map(v=>`<option value="${esc(v.id)}"${v.id==TL.v?" selected":""}>${esc(v.title.slice(0,60))}</option>`).join("")}</select></div>
   <div><label class="schl">Clip</label><select id="tlC">${V.clips.map(c=>`<option value="${c.id}"${c.id==TL.c?" selected":""}>#${c.id} · ${c.dur}s · ${esc(c.title.slice(0,40))}</option>`).join("")}</select></div></div>
  <div class="tlpre"><img alt="" src="/api/jobs/${esc(TL.v)}/clips/${TL.c}/poster" onerror="this.style.visibility='hidden'"><div><div class="mu small">Current title</div><b>${esc(C.title)}</b>
   <div style="margin-top:12px"><button id="tlGo" ${TL.busy?"disabled":""}>${TL.busy?"Writing...":R?"Write new options":"Suggest titles"}</button></div></div></div></div>
  ${R?(R.titles.length?`<div class="card" style="margin-top:14px"><h3>Options</h3>${R.titles.map((t,i)=>`<div class="trow"><div class="grow"><div class="utt" style="white-space:normal">${esc(t.title)}</div>
    <div class="mu small">${esc(t.why)}</div><div class="tlchk">${chip(t.check.len+" characters",t.check.len<=60)}${chip(t.check.grounded?"matches the clip":"check it matches the clip",t.check.grounded)}${t.check.question?chip("question",1):""}${t.check.number?chip("number",1):""}${t.check.keywords.map(k=>chip("uses \""+k+"\"",1)).join("")}${t.check.notes.map(n=>chip(n,0)).join("")}</div></div>
    <button class="g sm" data-tcopy="${i}">Copy</button><button class="sm" data-tuse="${i}">Use this title</button></div>`).join("")}</div>
   ${R.description||(R.hashtags||[]).length?`<div class="card" style="margin-top:14px"><h3>Description and hashtags</h3><p>${esc(R.description||"")}</p><p class="mu">${(R.hashtags||[]).map(h=>"#"+esc(h)).join(" ")}</p>
    <button class="g sm" id="tlCopyD">Copy both</button> <span class="mu small">${R.has_reference?"Written with your competitor and trend data.":"No competitor or trend data yet, so this is based on the clip alone."}</span></div>`:""}`
   :`<div class="card" style="margin-top:14px"><p class="mu">${esc(R.message||"No suggestions came back.")}</p></div>`):""}`;
 const host2=$("toolsBody");if(host2.dataset.h!==html){host2.dataset.h=html;host2.innerHTML=html;
  $("tlP").onchange=e=>{TL.p=e.target.value;TL.v=null;TL.c=null;titleLoad()};$("tlV").onchange=e=>{TL.v=e.target.value;TL.c=null;titleLoad()};$("tlC").onchange=e=>{TL.c=+e.target.value;titleLoad()};
  $("tlGo").onclick=async()=>{TL.busy=true;titleLoad();const key=TL.v+"|"+TL.c;
   try{const r=await post("/api/tools/titles",{job:TL.v,clip:TL.c});const d=await r.json();if(r.ok)TL.res={key,d};else toast(d.detail||"Failed","err")}catch(e){toast("Failed","err")}
   TL.busy=false;titleLoad()};
  host2.querySelectorAll("[data-tcopy]").forEach(b=>b.onclick=()=>{navigator.clipboard.writeText(R.titles[+b.dataset.tcopy].title);b.textContent="Copied"});
  host2.querySelectorAll("[data-tuse]").forEach(b=>b.onclick=async()=>{const t=R.titles[+b.dataset.tuse].title;
   const r=await post(`/api/jobs/${TL.v}/clips/${TL.c}`,{title:t});if(r.ok){toast("Title saved on the clip");C.title=t;TL.tree=null;TL.res.d.clip.title=t;titleLoad()}else toast("Could not save","err")});
  const cd=$("tlCopyD");if(cd)cd.onclick=()=>{navigator.clipboard.writeText((R.description||"")+"\n\n"+(R.hashtags||[]).map(h=>"#"+h).join(" "));cd.textContent="Copied"}}}

/* ---------------- results ---------------- */
async function resLoad(){
 if(view!="tools"||toolsTab!="res")return;
 let d;try{d=await jget("/api/tools/results")}catch(e){return}
 const host=$("toolsBody");if(!host)return;const F=d.findings;
 const html=`<div class="card"><h3>How your posted clips did</h3>
  <p class="mu small">Views per day of every clip you posted with Clipsurge, compared with your own usual. A clip must be at least 3 days old and public or unlisted to be compared. Numbers refresh by themselves every few hours.</p>
  <div class="lw3"><div><b>${d.rows.length}</b><span>posted clips</span></div><div><b>${tnum(d.total_views)}</b><span>views in total</span></div><div><b>${d.median_vpd!=null?d.median_vpd:"-"}</b><span>your usual views per day</span></div><div><b>${d.n_ok}</b><span>old enough to compare</span></div></div></div>
  <div class="card" style="margin-top:14px"><h3>What the better half has in common</h3>
   ${F.enough?`<ul style="margin:6px 0 0 18px;line-height:1.7">${F.lines.map(l=>`<li>${esc(l)}</li>`).join("")}</ul><p class="mu small" style="margin-top:8px">${esc(F.caveat)}</p>`
    :`<p class="mu">Not enough yet: it needs ${F.need} clips that are old enough, and you have ${F.have}. Post more and check back.</p>`}</div>
  <div class="card" style="margin-top:14px"><h3>Every clip</h3>${d.rows.length?`<div class="restab"><div class="resh"><span>Clip</span><span>Posted</span><span>Views</span><span>Likes</span><span>Per day</span><span>vs usual</span><span>Length</span></div>
   ${d.rows.map(r=>`<div class="resr"><span class="rt"><a href="${esc(r.url||"#")}" target="_blank" rel="noopener">${esc((r.title||"").slice(0,60))}</a><i>${esc(r.privacy||"")}</i></span><span>${r.published?new Date(r.published).toLocaleDateString(undefined,{day:"numeric",month:"short"}):"-"}</span><span>${tnum(r.views)}</span><span>${tnum(r.likes)}</span><span>${r.vpd!=null?r.vpd:"-"}</span>
    <span class="${r.ratio==null?"":r.ratio>=1.5?"rup":r.ratio<0.6?"rdn":""}">${r.ratio!=null?r.ratio+"x":"too new"}</span><span>${r.dur?Math.round(r.dur)+"s":"-"}</span></div>`).join("")}</div>`:`<p class="mu small">No posted clips with numbers yet.</p>`}</div>`;
 if(host.dataset.h!==html){host.dataset.h=html;host.innerHTML=html}
 toolsTimer=setTimeout(resLoad,60000)}

/* ---------------- cross-post kit ---------------- */
const KT={tree:null,p:null,v:null,sel:[],res:null,busy:false};
async function kitLoad(){
 if(view!="tools"||toolsTab!="kit")return;
 if(!KT.tree){try{KT.tree=(await jget("/api/tools/clips")).projects}catch(e){return}}
 const host=$("toolsBody");if(!host)return;const T=KT.tree;
 if(!T.length){host.innerHTML=`<div class="card"><p class="mu">No finished clips yet.</p></div>`;return}
 if(!T.some(p=>p.id==KT.p))KT.p=T[0].id;const P=T.find(p=>p.id==KT.p);
 if(!P.videos.some(v=>v.id==KT.v)){KT.v=P.videos[0].id;KT.sel=[]}const V=P.videos.find(v=>v.id==KT.v);
 const html=`<div class="card"><h3>Cross-post kit</h3>
  <p class="mu small">TikTok and Instagram can only be posted to by approved apps, so Clipsurge cannot upload there for you. This makes a folder for each clip with the video, the cover image, the captions file and ready-to-paste captions for TikTok, Instagram Reels and YouTube Shorts. Then you post them yourself.</p>
  <div class="tlsel" style="grid-template-columns:repeat(2,minmax(0,1fr))"><div><label class="schl">Project</label><select id="ktP">${T.map(p=>`<option value="${esc(p.id)}"${p.id==KT.p?" selected":""}>${esc(p.name)}</option>`).join("")}</select></div>
   <div><label class="schl">Video</label><select id="ktV">${P.videos.map(v=>`<option value="${esc(v.id)}"${v.id==KT.v?" selected":""}>${esc(v.title.slice(0,60))}</option>`).join("")}</select></div></div>
  <div class="row sp" style="margin:14px 0 6px"><span class="mu small">${KT.sel.length} of ${V.clips.length} clips picked</span><span><button class="g sm" id="ktAll">Select all</button> <button class="g sm" id="ktNone">None</button></span></div>
  <div class="pkgrid" style="padding:0">${V.clips.map(c=>{const on=KT.sel.includes(c.id);return `<button class="pkt${on?" on":""}" data-kc="${c.id}" title="${esc(c.title)}"><img alt="" loading="lazy" src="/api/jobs/${esc(V.id)}/clips/${c.id}/poster" onerror="this.style.visibility='hidden'"><span class="pkb">${c.dur}s</span>${on?`<span class="pkck">✓</span>`:""}<em>${esc(c.title.slice(0,46))}</em></button>`}).join("")}</div>
  <div style="margin-top:14px"><button id="ktGo" ${KT.sel.length&&!KT.busy?"":"disabled"}>${KT.busy?"Building...":`Build kit for ${KT.sel.length} clip${KT.sel.length==1?"":"s"}`}</button></div></div>
  ${KT.res?`<div class="card" style="margin-top:14px"><h3>Ready</h3><p class="mu small" style="word-break:break-all">${esc(KT.res.folder)}</p>
   ${KT.res.clips.map(c=>`<div class="trow"><div class="grow"><div class="utt">${esc(c.title)}</div><div class="mu small">${esc(c.folder)} · ${c.files.join(", ")}</div></div></div>`).join("")}
   <div style="margin-top:12px"><button id="ktOpen">Open the folder</button></div></div>`:""}`;
 if(host.dataset.h!==html){host.dataset.h=html;host.innerHTML=html;
  $("ktP").onchange=e=>{KT.p=e.target.value;KT.v=null;KT.sel=[];kitLoad()};$("ktV").onchange=e=>{KT.v=e.target.value;KT.sel=[];kitLoad()};
  host.querySelectorAll("[data-kc]").forEach(b=>b.onclick=()=>{const id=+b.dataset.kc,i=KT.sel.indexOf(id);i<0?KT.sel.push(id):KT.sel.splice(i,1);kitLoad()});
  $("ktAll").onclick=()=>{KT.sel=V.clips.map(c=>c.id);kitLoad()};$("ktNone").onclick=()=>{KT.sel=[];kitLoad()};
  $("ktGo").onclick=async()=>{KT.busy=true;kitLoad();const r=await post("/api/tools/crosspost",{job:KT.v,clips:KT.sel});const j=await r.json().catch(()=>({}));KT.busy=false;
   if(r.ok){KT.res=j;toast("Kit ready")}else toast(j.detail||"Could not build","err");kitLoad()};
  const o=$("ktOpen");if(o)o.onclick=()=>post("/api/tools/open",{path:KT.res.folder})}}

/* ---------------- trend match ---------------- */
const TM={words:null,from:[],res:null,busy:false};
async function trendLoad(){
 if(view!="tools"||toolsTab!="trend")return;
 const host=$("toolsBody");if(!host)return;
 if(TM.words==null){try{const w=await jget("/api/tools/trend/words");TM.words=w.words.join(", ");TM.from=w.from}catch(e){TM.words=""}}
 const hl=(t,ws)=>{let h=esc(t);ws.forEach(w=>{h=h.replace(new RegExp("("+w.replace(/[.*+?^${}()|[\]\\]/g,"\\$&")+")","ig"),"<mark>$1</mark>")});return h};
 const html=`<div class="card"><h3>Trend match</h3>
  <p class="mu small">Type the words or topics that are trending in your niche. Clipsurge searches the transcripts of all your finished videos for 20 to 45 second stretches that talk about them, and skips parts you already clipped. The starting words come from ${TM.from.length?TM.from.join(" and "):"nothing yet (run the Competitor checker)"}.</p>
  <div class="row" style="gap:8px;justify-content:flex-start;align-items:center"><input type="text" id="tmW" value="${esc(TM.words)}" placeholder="for example: gta 6, trailer, money, kids" style="flex:1;min-width:300px"><button id="tmGo" ${TM.busy?"disabled":""}>${TM.busy?"Searching...":"Find moments"}</button></div></div>
  ${TM.res?(TM.res.hits.length?`<div class="card" style="margin-top:14px"><h3>${TM.res.hits.length} moments in ${TM.res.searched} videos</h3>${TM.res.hits.map((h,i)=>`<div class="trow"><div class="grow"><div class="utt">${esc(h.title.slice(0,70))} <span class="mono small mu">${Math.floor(h.start/60)}:${String(Math.floor(h.start%60)).padStart(2,"0")} to ${Math.floor(h.end/60)}:${String(Math.floor(h.end%60)).padStart(2,"0")}</span></div>
    <div class="small" style="margin:4px 0">${hl(h.text,h.terms)}</div><div class="tlchk">${h.terms.map(t=>`<span class="chip idea">${esc(t)}</span>`).join("")}</div></div>
    <a class="btn g sm" href="#/p/${esc(h.project||"inbox")}/v/${esc(h.job)}">Open video</a><button class="sm" data-mk="${i}">Make clip</button></div>`).join("")}</div>`
   :`<div class="card" style="margin-top:14px"><p class="mu">No moments matched in ${TM.res.searched} videos. Try other or fewer words.</p></div>`):""}`;
 if(host.dataset.h!==html){const q=$("tmW")&&document.activeElement===$("tmW")?$("tmW").value:null;host.dataset.h=html;host.innerHTML=html;if(q!=null)$("tmW").value=q;
  $("tmW").oninput=e=>{TM.words=e.target.value};$("tmW").onkeydown=e=>{if(e.key=="Enter")$("tmGo").click()};
  $("tmGo").onclick=async()=>{TM.busy=true;trendLoad();const r=await post("/api/tools/trend",{words:(TM.words||"").split(/[,\n;]/).map(x=>x.trim()).filter(Boolean)});if(r.ok)TM.res=await r.json();else toast("Search failed","err");TM.busy=false;trendLoad()};
  host.querySelectorAll("[data-mk]").forEach(b=>b.onclick=async()=>{const h=TM.res.hits[+b.dataset.mk];b.disabled=true;
   const r=await post(`/api/jobs/${h.job}/clips`,{start:h.start,end:h.end,title:h.text.slice(0,60)});
   if(r.ok){toast("Clip is being made in the project");b.textContent="Added"}else{toast("Could not make the clip","err");b.disabled=false}})}}

/* ---------------- branding ---------------- */
const BR={c:null,t:Date.now()};
async function brandLoad(){
 if(view!="tools"||toolsTab!="brand")return;
 try{BR.c=await jget("/api/tools/brand")}catch(e){return}
 const c=BR.c,host=$("toolsBody");if(!host)return;
 const pos=[["tl","Top left"],["tr","Top right"],["c","Middle"],["bl","Bottom left"],["bc","Bottom"],["br","Bottom right"]];
 const html=`<div class="card"><div class="row sp"><h3 style="margin:0">Branding</h3><label style="display:inline-flex;align-items:center;gap:8px;cursor:pointer"><input type="checkbox" id="brOn" ${c.enabled?"checked":""}><b>${c.enabled?"On":"Off"}</b></label></div>
  <p class="mu small">Adds your logo or name on top of every clip, and an intro and outro, as the last step when a clip finishes rendering. It applies to clips rendered <b>from now on</b>. To brand an old clip, render it again in the editor. If something goes wrong, the clip is left exactly as it was. Only use pictures and videos you have the right to use.</p>
  <div class="brgrid"><div>
   <label class="schl">Watermark</label><div class="segs"><button data-kind="none" class="${c.kind=="none"?"on":""}">None</button><button data-kind="logo" class="${c.kind=="logo"?"on":""}">Logo picture</button><button data-kind="text" class="${c.kind=="text"?"on":""}">Name or text</button></div>
   ${c.kind=="logo"?`<div class="row" style="gap:8px;margin-top:10px;justify-content:flex-start"><button class="g sm" id="brLogoB">${c.has_logo?"Replace the picture":"Choose a picture"}</button>${c.has_logo?`<button class="g sm" data-rm="logo">Remove</button>`:""}<input type="file" id="brLogo" accept="image/*" hidden></div><p class="mu small" style="margin:6px 0 0">A PNG with a transparent background looks best.</p>`:""}
   ${c.kind=="text"?`<div class="row" style="gap:8px;margin-top:10px;justify-content:flex-start"><input type="text" id="brText" value="${esc(c.text)}" maxlength="40" placeholder="@yourname" style="flex:1"><button class="sm" id="brTextB">Save</button></div><p class="mu small" style="margin:6px 0 0">Latin letters and numbers. White with a soft shadow.</p>`:""}
   ${c.kind!="none"?`<label class="schl">Where</label><div class="brpos">${pos.map(([k,t])=>`<button class="${c.pos==k?"on":""}" data-pos="${k}">${t}</button>`).join("")}</div>
    <label class="schl">Size <span class="mu">${c.size}% of the width</span></label><input type="range" id="brSize" min="6" max="45" value="${c.size}">
    <label class="schl">Visibility <span class="mu">${c.opacity}%</span></label><input type="range" id="brOp" min="20" max="100" value="${c.opacity}">`:""}
   <label class="schl">Intro and outro <span class="mu">(up to 6 seconds each)</span></label>
   ${["intro","outro"].map(w=>`<div class="row" style="gap:8px;margin-bottom:8px;justify-content:flex-start;align-items:center"><span style="width:60px;text-transform:capitalize">${w}</span>
     ${c[w]?`<span class="chip idea">${c[w]} s</span><button class="g sm" data-rm="${w}">Remove</button>`:`<span class="mu small">none</span>`}<button class="g sm" data-bump="${w}">${c[w]?"Replace":"Choose a video"}</button><input type="file" accept="video/*" data-bf="${w}" hidden></div>`).join("")}
   <p class="mu small" style="margin:4px 0 0">Any size is fine: it is fitted to 1080 by 1920, set to 30 frames a second and levelled to the same loudness as your clips.</p></div>
  <div class="brad"><label class="schl">Ad segment <span class="mu">(your own ad clips, up to ${c.ads_max||15} seconds each)</span></label>
   <p class="mu small" style="margin:0 0 10px">Import short ad clips. Clipsurge puts one in the middle of each clip, at the nearest pause in the speech so no word is cut off. Clips shorter than the length below are left alone. If an ad is a paid promotion, tell your viewers (YouTube has a setting for paid promotion).</p>
   <div class="row" style="gap:12px;align-items:center;justify-content:flex-start;flex-wrap:wrap"><label style="display:inline-flex;align-items:center;gap:8px;cursor:pointer"><input type="checkbox" id="adOn" ${c.ad_on?"checked":""}><b>${c.ad_on?"Ads on":"Ads off"}</b></label>
    <button class="g sm" id="adAdd" ${c.ads.length>=10?"disabled":""}>Add an ad clip</button><input type="file" id="adFile" accept="video/*" hidden multiple><span class="mu small" id="adBusy"></span></div>
   ${c.ads.length?`<div style="margin-top:10px">${c.ads.map(a=>`<div class="trow"><div class="grow"><div class="utt">${esc(a.name)}</div><div class="mu small">${a.dur} s${a.cut?" (cut to the first "+a.dur+" s)":""}</div></div>
     ${c.ad_mode=="one"?`<label class="row" style="gap:6px;cursor:pointer"><input type="radio" name="adPick" data-ap="${a.id}" ${c.ad_pick==a.id||(!c.ad_pick&&a.id==c.ads[0].id)?"checked":""}><span class="small">Use this one</span></label>`:""}
     <button class="g sm" data-rmad="${a.id}">Remove</button></div>`).join("")}</div>
    <label class="schl">Which ad</label><div class="segs"><button data-am="rotate" class="${c.ad_mode=="rotate"?"on":""}">Take turns</button><button data-am="random" class="${c.ad_mode=="random"?"on":""}">Random</button><button data-am="one" class="${c.ad_mode=="one"?"on":""}">Always one</button></div>
    <label class="schl">Only clips of at least <span class="mu">${c.ad_min} seconds</span></label><input type="range" id="adMin" min="10" max="60" step="5" value="${c.ad_min}">`
    :`<p class="mu small" style="margin:10px 0 0">No ads yet.</p>`}</div>
  <div><label class="schl">Preview on one of your clips</label><div class="brprev">${c.kind!="none"&&((c.kind=="logo"&&c.has_logo)||(c.kind=="text"&&c.has_text))?`<img alt="" src="/api/tools/brand/preview?t=${BR.t}">`:`<div class="mu small" style="padding:40px 14px">Choose a logo or type a name to see it here.</div>`}</div></div></div></div>`;
 if(host.dataset.h!==html){const q=$("brText")&&document.activeElement===$("brText")?$("brText").value:null;host.dataset.h=html;host.innerHTML=html;if(q!=null)$("brText").value=q;
  const save=async d=>{const r=await post("/api/tools/brand",d);if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not save","err");BR.t=Date.now();brandLoad()};
  $("brOn").onchange=e=>save({enabled:e.target.checked});
  host.querySelectorAll("[data-kind]").forEach(b=>b.onclick=()=>save({kind:b.dataset.kind}));
  host.querySelectorAll("[data-pos]").forEach(b=>b.onclick=()=>save({pos:b.dataset.pos}));
  const sz=$("brSize");if(sz)sz.onchange=e=>save({size:+e.target.value});const op=$("brOp");if(op)op.onchange=e=>save({opacity:+e.target.value});
  const lb=$("brLogoB");if(lb){lb.onclick=()=>$("brLogo").click();$("brLogo").onchange=async e=>{const f=e.target.files[0];if(!f)return;const fd=new FormData();fd.append("file",f);
    const r=await fetch("/api/tools/brand/logo",{method:"POST",body:fd});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not use that picture","err");BR.t=Date.now();brandLoad()}}
  $("adOn").onchange=e=>save({ad_on:e.target.checked});
  host.querySelectorAll("[data-am]").forEach(b=>b.onclick=()=>save({ad_mode:b.dataset.am}));
  host.querySelectorAll("[data-ap]").forEach(b=>b.onchange=()=>save({ad_pick:b.dataset.ap}));
  const am=$("adMin");if(am)am.onchange=e=>save({ad_min:+e.target.value});
  host.querySelectorAll("[data-rmad]").forEach(b=>b.onclick=async()=>{await api("/api/tools/brand/ad/"+b.dataset.rmad,{method:"DELETE"});brandLoad()});
  $("adAdd").onclick=()=>$("adFile").click();
  $("adFile").onchange=async e=>{const fs=[...e.target.files];let ok=0;
   for(let i=0;i<fs.length;i++){$("adBusy").textContent=`Converting ${i+1} of ${fs.length}...`;const fd=new FormData();fd.append("file",fs[i]);
    const r=await fetch("/api/tools/brand/ad",{method:"POST",body:fd});if(r.ok)ok++;else toast((await r.json().catch(()=>({}))).detail||"Could not use "+fs[i].name,"err")}
   if(ok)toast(ok+" ad"+(ok>1?"s":"")+" added");brandLoad()};
  const tb=$("brTextB");if(tb)tb.onclick=()=>save({text:$("brText").value,kind:"text"});
  host.querySelectorAll("[data-rm]").forEach(b=>b.onclick=async()=>{await api("/api/tools/brand/"+b.dataset.rm,{method:"DELETE"});BR.t=Date.now();brandLoad()});
  host.querySelectorAll("[data-bump]").forEach(b=>{const w=b.dataset.bump,inp=host.querySelector(`[data-bf=${w}]`);b.onclick=()=>inp.click();
   inp.onchange=async e=>{const f=e.target.files[0];if(!f)return;b.disabled=true;b.textContent="Converting...";const fd=new FormData();fd.append("file",f);
    const r=await fetch("/api/tools/brand/bumper/"+w,{method:"POST",body:fd});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not use that video","err");else toast(w+" ready");brandLoad()}})}}

/* ---------------- reshare finder ---------------- */
const RS={kind:"memes",topic:"",cc:true,form:"shorts",busy:false,res:null,proj:null,done:{},seq:0,projects:null};
const RS_KINDS=[["memes","Memes"],["cute","Cute animals"],["pets","Funny pets"],["fails","Fails"],["satisfying","Satisfying"],["wholesome","Wholesome"],["sports","Sports moments"],["kids","Funny kids"]];
const rsNum=n=>n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?Math.round(n/1e3)+"K":String(n);
const rsDur=s=>s>=3600?`${Math.floor(s/3600)}:${String(Math.floor(s%3600/60)).padStart(2,"0")}:${String(Math.floor(s%60)).padStart(2,"0")}`:`${Math.floor(s/60)}:${String(Math.floor(s%60)).padStart(2,"0")}`;
async function rsProjects(){try{RS.projects=await jget("/api/projects")}catch(e){RS.projects=RS.projects||[]}
 if(!RS.proj||!RS.projects.some(p=>p.id==RS.proj))RS.proj=RS.projects.length?RS.projects[0].id:null}
async function reshareLoad(){
 if(view!="tools"||toolsTab!="reshare")return;
 const host=$("toolsBody");if(!host)return;
 if(!RS.projects)await rsProjects();
 if(!host.querySelector("#rsT")){      // the controls are drawn once, so typing is never interrupted
  host.dataset.h="";host.innerHTML=`<div class="card"><h3>Reshare finder</h3>
  <p class="mu small">Finds popular clips that you may repost, best first by views per day. Resharing writes the creator's name on screen and adds a credit line with the original link to every upload description. A short becomes one clip; in a normal video Clipsurge finds the best moments.</p>
  <div class="row" style="gap:10px;justify-content:flex-start;align-items:center;flex-wrap:wrap;margin:8px 0">
   <div class="seg" role="group" aria-label="Kind of video"><button data-rf="shorts">Shorts</button><button data-rf="videos">Videos</button></div>
   <div class="tlchk" style="margin:0">${RS_KINDS.map(([k,t])=>`<button class="chip rsk" data-rk="${k}">${t}</button>`).join("")}</div></div>
  <div class="row" style="gap:8px;justify-content:flex-start;align-items:center;flex-wrap:wrap"><input type="search" id="rsT" value="${esc(RS.topic)}" placeholder="optional topic, for example: golden retriever" style="flex:1;min-width:260px">
   <button id="rsGo"></button></div>
  <div class="rscc"><input type="checkbox" id="rsCC" ${RS.cc?"checked":""}><span>Only videos with a Creative Commons license (reuse is allowed with credit)</span></div>
  <p class="mu small" style="margin:6px 0 0">The uploader sets that license. If a clip shows someone else's cartoon, show, movie or music, the uploader could not license it, so skip those.</p>
  <p class="small" id="rsWarn" style="color:var(--org);margin:6px 0 0">Without a reuse license, credit alone is not permission. Ask the creator first, or the platform can remove the clip and give your channel a strike.</p></div>
  <div id="rsRes"></div>`;
  const auto=debounce(()=>rsSearch(),900);
  $("rsT").oninput=e=>{RS.topic=e.target.value;auto()};
  $("rsT").onkeydown=e=>{if(e.key=="Enter"){e.preventDefault();rsSearch()}};
  $("rsGo").onclick=()=>rsSearch();
  $("rsCC").onchange=e=>{RS.cc=e.target.checked;rsControls();if(RS.res)rsSearch()};
  host.querySelectorAll("[data-rk]").forEach(b=>b.onclick=()=>{RS.kind=b.dataset.rk;rsControls();rsSearch()});
  host.querySelectorAll("[data-rf]").forEach(b=>b.onclick=()=>{if(RS.form==b.dataset.rf)return;RS.form=b.dataset.rf;rsControls();rsSearch()});
 }
 rsControls();rsResults()}
function rsControls(){
 const h=$("toolsBody");if(!h||!$("rsT"))return;
 h.querySelectorAll("[data-rk]").forEach(b=>{const on=b.dataset.rk==RS.kind;b.classList.toggle("on",on);b.setAttribute("aria-pressed",on)});
 h.querySelectorAll("[data-rf]").forEach(b=>{const on=b.dataset.rf==RS.form;b.classList.toggle("on",on);b.setAttribute("aria-pressed",on)});
 $("rsGo").textContent=RS.busy?"Searching...":"Find clips";
 $("rsWarn").style.display=RS.cc?"none":""}
async function rsSearch(){
 const my=++RS.seq;RS.busy=true;rsControls();rsResults();
 const r=await post("/api/tools/reshare/hunt",{topic:RS.topic,kind:RS.kind,cc_only:RS.cc,form:RS.form});
 if(my!==RS.seq)return;                // a newer search started: drop this answer
 if(r.ok)RS.res=await r.json();else toast((await r.json().catch(()=>({}))).detail||"Search failed","err");
 RS.busy=false;rsControls();rsResults()}
function rsResults(){
 const el=$("rsRes");if(!el)return;
 const it=RS.res?RS.res.items:[];
 const busy=RS.busy?`<div class="card" style="margin-top:14px"><p class="mu">${RS.form=="videos"?"Searching videos":"Searching shorts"}${RS.topic.trim()?` about "${esc(RS.topic.trim())}"`:""}... (about 30 s)</p><div class="bar sm ub"><b class="indet"></b></div></div>`:"";
 const projSel=`<label class="small">Add to project <select id="rsP">${(RS.projects||[]).map(p=>`<option value="${esc(p.id)}" ${p.id==RS.proj?"selected":""}>${esc(p.name)}</option>`).join("")}<option value="__new">+ New project...</option></select></label>`;
 const card=(d,i)=>`<div class="rscard"><button class="rsthumb" data-play="${i}" title="Watch here"><img loading="lazy" src="${esc(d.thumb)}" alt=""><span class="rsdur mono">${rsDur(d.duration)}</span><span class="rsplay">▶</span></button>
    <div class="utt notr" dir="auto" title="${esc(d.title)}">${esc(d.title.slice(0,70))}</div>
    <div class="mu small"><span class="notr">${esc(d.handle||d.channel)}</span> · ${rsNum(d.views)} views · ${rsNum(d.per_day)}/day</div>
    <div class="row sp" style="margin-top:6px"><span class="chip ${d.cc?"idea":""}" title="${esc(d.license)}">${d.cc?"CC BY: reuse allowed":"No reuse license"}</span>${rsBtn(d,i)}</div></div>`;
 const res=RS.res?(it.length?`<div class="card" style="margin-top:14px;${RS.busy?"opacity:.45":""}"><div class="row sp"><h3 style="margin:0">${it.length} ${RS.res.form=="videos"?"videos":"shorts"}</h3>${projSel}</div>
   <div class="rsgrid">${it.map(card).join("")}</div></div>`
   :`<div class="card" style="margin-top:14px"><p class="mu">Nothing found. Try another kind or topic${RS.cc?", or allow videos without a license":""}.</p></div>`):"";
 const html=busy+res;if(el.dataset.h===html)return;el.dataset.h=html;el.innerHTML=html;
 if($("rsP"))$("rsP").onchange=async e=>{
  if(e.target.value!="__new"){RS.proj=e.target.value;return}
  const name=await rsAsk("New project","Name of the new project");
  if(!name){e.target.value=RS.proj||"";return}
  const r=await post("/api/projects",{name});if(!r.ok){toast("Could not create the project","err");e.target.value=RS.proj||"";return}
  const p=await r.json();RS.proj=p.id;await rsProjects();RS.proj=p.id;el.dataset.h="";rsResults();toast(`Project "${name}" created`)};
 el.querySelectorAll("[data-rs]").forEach(b=>b.onclick=()=>rsAdd(it[+b.dataset.rs],b));
 el.querySelectorAll("[data-play]").forEach(b=>b.onclick=()=>rsPlay(it[+b.dataset.play],+b.dataset.play))}
const rsBtn=(d,i)=>RS.done[d.id]?`<a class="btn g sm" href="#/p/${esc(RS.done[d.id])}">Open project</a>`:`<button class="sm" data-rs="${i}">Reshare</button>`;
function rsAsk(title,label){return new Promise(res=>{
 const m=modal(`<h3 style="margin-top:0">${title}</h3><label class="small">${label}<input type="text" data-n maxlength="60" style="width:100%;margin-top:6px"></label>
  <div class="mfoot"><span class="grow"></span><button class="g" data-x>Cancel</button><button data-ok>Create</button></div>`);
 const inp=m.box.querySelector("[data-n]");setTimeout(()=>inp.focus(),50);
 const done=v=>{m.close();res(v)};
 m.box.querySelector("[data-x]").onclick=()=>done(null);
 m.box.querySelector("[data-ok]").onclick=()=>done(inp.value.trim()||null);
 inp.onkeydown=e=>{if(e.key=="Enter")done(inp.value.trim()||null)}})}
async function rsAdd(d,b){
 if(!RS.proj){toast("Create a project first","err");return false}
 let ack=false;
 if(!d.cc){ack=await confirmBox("No reuse license","This video does not allow reuse. Only continue if the creator gave you permission. Credit is added either way.","I have permission");if(!ack)return false}
 if(b){b.disabled=true;b.textContent="Adding..."}
 const r=await post("/api/tools/reshare",{item:d,project:RS.proj,ack});
 if(!r.ok){toast((await r.json().catch(()=>({}))).detail||"Could not add it","err");if(b){b.disabled=false;b.textContent="Reshare"}return false}
 RS.done[d.id]=RS.proj;toast(`Added. "${(await r.json()).credit.screen}" goes on screen and in the description.`);$("rsRes").dataset.h="";rsResults();return true}
function rsPlay(d,i){              // watch inside Clipsurge (YouTube's privacy-enhanced player)
 const vert=RS.res&&RS.res.form!="videos";
 const m=modal(`<div class="rsview ${vert?"vert":""}"><div class="rsframe"><iframe src="https://www.youtube-nocookie.com/embed/${encodeURIComponent(d.id)}?autoplay=1&rel=0&modestbranding=1" title="${esc(d.title)}" allow="autoplay; encrypted-media; picture-in-picture; fullscreen" allowfullscreen></iframe></div>
  <div class="rsinfo"><h3 class="notr" dir="auto" style="margin:0 0 6px">${esc(d.title)}</h3>
   <div class="mu small"><span class="notr">${esc(d.channel)}${d.handle&&d.handle!=d.channel?" ("+esc(d.handle)+")":""}</span></div>
   <div class="small" style="margin:8px 0">${rsNum(d.views)} views · ${rsNum(d.per_day)}/day · ${rsDur(d.duration)}${d.age_days?` · ${Math.round(d.age_days)} days old`:""}</div>
   <span class="chip ${d.cc?"idea":""}">${d.cc?"CC BY: reuse allowed":"No reuse license"}</span>
   <p class="mu small" style="margin:10px 0">Credit that will be added: <b class="notr">Credit: ${esc(d.handle||d.channel)}</b></p>
   <div class="row" style="gap:8px;justify-content:flex-start;flex-wrap:wrap">${RS.done[d.id]?`<a class="btn g sm" href="#/p/${esc(RS.done[d.id])}">Open project</a>`:`<button class="sm" data-add>Reshare to ${esc(((RS.projects||[]).find(p=>p.id==RS.proj)||{}).name||"project")}</button>`}
    <a class="btn g sm" href="${esc(d.url)}" target="_blank" rel="noopener">Open on YouTube</a><button class="g sm" data-x>Close</button></div></div></div>`,{wide:true});
 m.box.querySelector("[data-x]").onclick=()=>m.close();
 const a=m.box.querySelector("[data-add]");if(a)a.onclick=async()=>{if(await rsAdd(d,a))m.close()}}
