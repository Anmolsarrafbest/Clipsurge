/* Copyright (c) 2026 unlimitedera. All Rights Reserved. Tools page: upload scheduler and competitor checker (experimental). */

let toolsTab="sched",toolsTimer=null;
const tfmt=(ts)=>new Date(ts*1000).toLocaleString(undefined,{weekday:"short",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
const tnum=n=>n==null?"-":n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?(n/1e3).toFixed(1)+"K":String(n);
const tinput=d=>{const z=n=>String(n).padStart(2,"0");return `${d.getFullYear()}-${z(d.getMonth()+1)}-${z(d.getDate())}T${z(d.getHours())}:${z(d.getMinutes())}`};
function nextSlot(b){const d=new Date();d.setHours(b.hour+1,0,0,0);let n=0;while(((d.getDay()+6)%7)!==b.wday||d<=new Date()){d.setDate(d.getDate()+1);d.setHours(b.hour+1,0,0,0);if(++n>14)break}return d}

async function toolsView(){
 view="tools";
 app().innerHTML=`<div class="phead"><div><h1>Tools</h1><p class="mu">Helpers around your clips.</p></div></div>
 <div class="card" style="border-left:3px solid var(--org);margin-bottom:16px"><b>Experimental and still a work in progress.</b>
  <span class="mu"> These tools are new. They can be incomplete, change from one version to the next, and sometimes get things wrong. Check what they do before you rely on them.</span></div>
 <div class="tabs" role="tablist">${[["sched","Upload scheduler"],["comp","Competitor checker"]].map(([k,t])=>`<button role="tab" data-tt="${k}" class="${toolsTab==k?"on":""}">${t}</button>`).join("")}</div>
 <div id="toolsBody"></div>`;
 app().querySelectorAll("[data-tt]").forEach(b=>b.onclick=()=>{toolsTab=b.dataset.tt;toolsView()});
 clearTimeout(toolsTimer);
 if(toolsTab=="sched")schedLoad();else compLoad()}

/* ---------------- scheduler ---------------- */
async function schedLoad(keepForm){
 if(view!="tools"||toolsTab!="sched")return;
 let d;try{d=await jget("/api/tools/schedule")}catch(e){return}
 const host=$("toolsBody");if(!host)return;
 const pending=d.items.filter(i=>i.state=="waiting"||i.state=="uploading"),past=d.items.filter(i=>i.state=="done"||i.state=="error").reverse().slice(0,15);
 const st={waiting:["Waiting","var(--lime)"],uploading:["Uploading","var(--vio)"],done:["Posted","var(--lime)"],error:["Failed","var(--red)"]};
 const row=i=>`<div class="trow" data-sid="${i.id}"><div class="grow"><div class="utt">${esc(i.title)}${i.gone?` <span class="mu small">(clip was deleted)</span>`:""}</div>
   <div class="mu small">${i.video?esc(i.video.slice(0,60))+" · ":""}${tfmt(i.when)}${i.state=="waiting"&&i.when<d.now?" · overdue, goes up as soon as Clipsurge can":""}${i.error?` · <span style="color:var(--red)">${esc(i.error)}</span>`:""}</div></div>
   <span class="mono small" style="color:${st[i.state][1]}">${st[i.state][0]}</span>
   ${i.state=="done"&&i.url?`<a class="btn g sm" href="${esc(i.url)}" target="_blank" rel="noopener">Open</a>`:""}
   ${i.state=="error"?`<button class="g sm" data-retry="${i.id}">Try again</button>`:""}
   ${i.state=="waiting"?`<button class="g sm" data-move="${i.id}">Change time</button>`:""}
   ${i.state!="uploading"?`<button class="g sm" data-cancel="${i.id}" title="${i.state=="waiting"?"Cancel this upload":"Remove from the list"}">${i.state=="waiting"?"Cancel":"✕"}</button>`:""}</div>`;
 const def=new Date(Date.now()+3600e3*3);def.setMinutes(0,0,0);
 const prev=keepForm&&$("schClip")?{c:$("schClip").value,w:$("schWhen").value}:null;
 const html=`<div class="card"><h3>Schedule an upload</h3>
  ${d.youtube?"":`<p style="color:var(--org)">YouTube is not connected, so nothing can be scheduled yet. <a href="#/settings">Connect it in Settings, Accounts</a>.</p>`}
  <p class="mu small">Clipsurge uploads the clip to YouTube at the time you pick, as a <b>${esc(d.privacy)}</b> video (you can change that in Settings, Accounts). <b>Clipsurge has to be running at that time.</b> If the PC was off, the upload goes up as soon as you start it again. You stay responsible for what you post.</p>
  ${d.available.length?`<div class="row" style="gap:10px;flex-wrap:wrap;align-items:center;justify-content:flex-start">
   <select id="schClip" style="min-width:320px;max-width:520px">${d.available.map(a=>`<option value="${esc(a.job)}|${a.clip}">${a.posted?"(already posted) ":""}${esc(a.title.slice(0,60))} · ${a.dur}s · ${esc(a.video.slice(0,30))}</option>`).join("")}</select>
   <input type="datetime-local" id="schWhen" value="${tinput(def)}" min="${tinput(new Date())}"><button id="schGo" ${d.youtube?"":"disabled"}>Schedule</button></div>
   ${d.best_times.length?`<div class="small mu" style="margin-top:10px">Good times from your competitor check: ${d.best_times.map((b,n)=>`<button class="g sm" data-slot="${n}">${esc(b.day)} ${String(b.from).padStart(2,"0")}:00 to ${String(b.to).padStart(2,"0")}:00</button>`).join(" ")}</div>`:""}`
   :`<p class="mu">No finished clips to schedule. Make clips first, then come back here.</p>`}</div>
  <div class="card" style="margin-top:14px"><h3>Coming up</h3>${pending.length?pending.map(row).join(""):`<p class="mu small">Nothing scheduled.</p>`}</div>
  ${past.length?`<div class="card" style="margin-top:14px"><h3>Done and failed</h3>${past.map(row).join("")}</div>`:""}`;
 if(host.dataset.h!==html){host.dataset.h=html;host.innerHTML=html;if(prev){const s=$("schClip"),w=$("schWhen");if(s&&[...s.options].some(o=>o.value==prev.c))s.value=prev.c;if(w&&prev.w)w.value=prev.w}
  const go=$("schGo");
  if(go)go.onclick=async()=>{const [job,clip]=$("schClip").value.split("|");go.disabled=true;
   const r=await post("/api/tools/schedule",{job,clip:+clip,when:$("schWhen").value});const j=await r.json().catch(()=>({}));
   if(r.ok){toast("Scheduled for "+tfmt(j.when));schedLoad()}else{toast(j.detail||"Could not schedule","err");go.disabled=false}};
  host.querySelectorAll("[data-slot]").forEach(b=>b.onclick=()=>{$("schWhen").value=tinput(nextSlot(d.best_times[+b.dataset.slot]))});
  host.querySelectorAll("[data-cancel]").forEach(b=>b.onclick=async()=>{const w=b.closest("[data-sid]");
   if(b.textContent=="Cancel"&&!await confirmBox("Cancel upload","This clip will not be uploaded at the scheduled time.","Cancel upload"))return;
   const r=await api("/api/tools/schedule/"+b.dataset.cancel,{method:"DELETE"});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not cancel","err");schedLoad()});
  host.querySelectorAll("[data-retry]").forEach(b=>b.onclick=async()=>{const r=await post(`/api/tools/schedule/${b.dataset.retry}/retry`,{});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not retry","err");else toast("Uploading in a moment");schedLoad()});
  host.querySelectorAll("[data-move]").forEach(b=>b.onclick=()=>{const w=b.closest("[data-sid]");
   w.insertAdjacentHTML("afterend",`<div class="row" style="gap:8px;margin:6px 0 10px;justify-content:flex-start"><input type="datetime-local" data-mw value="${tinput(new Date(Date.now()+3600e3))}"><button class="sm" data-mok>Save</button><button class="g sm" data-mno>Close</button></div>`);
   const bx=w.nextElementSibling;bx.querySelector("[data-mno]").onclick=()=>bx.remove();
   bx.querySelector("[data-mok]").onclick=async()=>{const r=await post(`/api/tools/schedule/${b.dataset.move}/move`,{when:bx.querySelector("[data-mw]").value});
    if(r.ok){toast("Time changed");schedLoad()}else toast((await r.json().catch(()=>({}))).detail||"Could not change","err")}})}
 toolsTimer=setTimeout(()=>schedLoad(true),pending.some(i=>i.state=="uploading")||pending.some(i=>i.when<d.now+120)?3000:15000)}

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
   <div class="row" style="gap:8px;margin-top:10px;justify-content:flex-start;align-items:center"><span class="mu small">Topics to search (optional, separate with commas)</span><input type="text" id="cmTopics" value="${esc((d.queries||[]).join(", "))}" placeholder="for example: gta 6 funny moments, gta online" style="min-width:380px"></div>
   ${busy?`<div class="mu small" style="margin-top:10px">${esc(d.state.msg||"Working")}</div><div class="bar big"><b style="width:${Math.max(4,d.state.pct||0)}%"></b></div>`:""}
   ${d.state.error?`<p style="color:var(--red);margin-top:8px">${esc(d.state.error)}</p>`:""}
   ${d.own?`<p class="mu small" style="margin-top:10px">Your channel: <b>${esc(d.own.name)}</b>, ${tnum(d.own.subs)} subscribers. ${d.fetched?"Last checked "+tfmt(d.fetched)+".":""}${d.queries&&d.queries.length?" Searched for: "+d.queries.map(q=>`"${esc(q)}"`).join(", ")+".":""}</p>`:""}</div>
  ${d.suggested.length?`<div class="card" style="margin-top:14px"><h3>Channels it found</h3><p class="mu small">Pick the ones that really compete with you. Only tracked channels are studied.</p>${d.suggested.map(c=>chan(c,true)).join("")}</div>`:""}
  ${d.tracked.length?`<div class="card" style="margin-top:14px"><h3>Channels you track (${d.tracked.length})</h3>${d.tracked.map(c=>chan(c,false)).join("")}</div>`:""}
  ${L?`<div class="card" style="margin-top:14px"><h3>What it learned</h3>
   <p class="mu small">${L.n_videos} shorts from ${L.n_channels} channels${L.n_hits!=null?`, ${L.n_hits} of them standouts`:""}.</p>
   <ul style="margin:8px 0 0 18px;line-height:1.7">${L.advice.map(a=>`<li>${esc(a)}</li>`).join("")}</ul>
   ${L.top_videos&&L.top_videos.length?`<h4 style="margin:16px 0 6px">Their best shorts</h4>${L.top_videos.map(v=>`<div class="trow"><div class="grow"><a class="utt" target="_blank" rel="noopener" href="https://www.youtube.com/shorts/${v.id}">${esc(v.title)}</a><div class="mu small">${esc(v.channel)} · ${tnum(v.views)} views · ${v.dur}s · ${v.ratio}x their usual</div></div></div>`).join("")}`:""}
   ${L.caveat?`<p class="mu small" style="margin-top:10px">${esc(L.caveat)}</p>`:""}
   <label class="row" style="gap:8px;justify-content:flex-start;margin-top:14px;cursor:pointer"><input type="checkbox" id="cmUse" ${d.use_in_clipping?"checked":""} ${(L.hints&&L.hints.keywords&&L.hints.keywords.length)?"":"disabled"}>
    <span>Use these words when picking clips <span class="mu small">(a small nudge toward moments that talk about them, never the main reason for a pick. Off by default.)</span></span></label></div>`:""}`;
 if(host.dataset.h!==html){const q=$("cmQ")?$("cmQ").value:"",tp=$("cmTopics")&&document.activeElement===$("cmTopics")?$("cmTopics").value:null;host.dataset.h=html;host.innerHTML=html;if($("cmQ"))$("cmQ").value=q;if(tp!=null&&$("cmTopics"))$("cmTopics").value=tp;
  const act=async(url,m="POST")=>{const r=await api(url,{method:m,headers:{"Content-Type":"application/json"},body:m=="POST"?"{}":undefined});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Did not work","err");compLoad()};
  $("cmFind").onclick=()=>act("/api/tools/competitors/refresh?find=true&topics="+encodeURIComponent($("cmTopics").value));$("cmRef").onclick=()=>act("/api/tools/competitors/refresh");
  $("cmAdd").onclick=async()=>{const q=$("cmQ").value.trim();if(!q)return;$("cmAdd").disabled=true;const r=await post("/api/tools/competitors/add",{q});if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not add","err");else $("cmQ").value="";compLoad()};
  $("cmQ").onkeydown=e=>{if(e.key=="Enter")$("cmAdd").click()};
  host.querySelectorAll("[data-acc]").forEach(b=>b.onclick=()=>act(`/api/tools/competitors/${b.dataset.acc}/accept`));
  host.querySelectorAll("[data-rmc]").forEach(b=>b.onclick=()=>act(`/api/tools/competitors/${b.dataset.rmc}`,"DELETE"));
  if($("cmUse"))$("cmUse").onchange=async e=>{await post("/api/tools/competitors/use",{on:e.target.checked});toast(e.target.checked?"Competitor words will be used":"Not used")}}
 toolsTimer=setTimeout(compLoad,busy?1500:20000)}
