// Copyright (c) 2026 unlimitedera. All Rights Reserved.
// Activity button next to SurgeAI: shows only while something is being worked on (videos, uploads, previews).
// When nothing runs but uploads are scheduled, a quiet "N scheduled" pill shows instead, so the schedule is never hidden.
(function(){
 const btn=document.createElement("button");btn.id="actfab";btn.hidden=true;btn.setAttribute("aria-haspopup","dialog");
 document.body.appendChild(btn);
 let pop=null,last=null,timer=null;
 const pct=f=>Math.max(0,Math.min(100,Math.round(f)));
 const when=ts=>{const d=new Date(ts*1000),t=new Date();const same=d.toDateString()==t.toDateString();
  const tm=d.toLocaleTimeString(undefined,{hour:"2-digit",minute:"2-digit"});
  const tom=new Date(t);tom.setDate(t.getDate()+1);
  return same?`Today ${tm}`:d.toDateString()==tom.toDateString()?`Tomorrow ${tm}`:d.toLocaleDateString(undefined,{weekday:"short",day:"numeric",month:"short"})+" "+tm};
 function place(){
  const a=document.getElementById("askfab");
  const r=a&&!a.hidden&&a.offsetParent?a.getBoundingClientRect():null;
  btn.style.left=(r?r.right+10:18)+"px";
  if(pop){const b=btn.getBoundingClientRect();pop.style.left=Math.max(12,Math.min(b.left,innerWidth-pop.offsetWidth-12))+"px"}}
 function label(d){
  const n=d.jobs.length+d.uploads.length+d.previews.length;
  if(d.active){btn.className="act";btn.innerHTML=`<span class="spin"></span><span>${n} working</span>`;btn.title="See what is being worked on"}
  else{btn.className="sched";btn.innerHTML=`<span class="cal">▦</span><span>${d.scheduled_total} scheduled</span>`;btn.title="See scheduled uploads"}}
 function body(d){
  const job=j=>`<div class="acti"><div class="row sp"><a href="#/p/${esc(j.project||"inbox")}/v/${esc(j.id)}" class="utt notr" data-go>${esc((j.title||j.id).slice(0,60))}</a><span class="mono small">${j.state=="queued"?"Waiting":pct(j.overall||0)+"%"}</span></div>
   <div class="bar sm ub"><b style="width:${pct(j.overall||0)}%"></b></div><div class="mu small">${esc(j.step||"")}${j.detail?` · ${esc(j.detail.slice(0,70))}`:""} · <span class="notr">${esc(j.project_name||"")}</span></div></div>`;
  const up=u=>`<div class="acti"><div class="row sp"><span class="utt notr">${esc((u.title||"Clip").slice(0,60))}</span><span class="mono small">${u.state=="queued"?"Waiting":pct((u.progress||0)*100)+"%"}</span></div>
   <div class="bar sm ub"><b style="width:${pct((u.progress||0)*100)}%"></b></div><div class="mu small">${u.platform=="tiktok"?"Uploading to TikTok":"Uploading to YouTube"} · <a href="#" data-tr>Transfers</a></div></div>`;
  const sec=(t,h)=>h?`<div class="acts"><div class="acth">${t}</div>${h}</div>`:"";
  return `<div class="row sp acthead"><b>Activity</b><button class="g sm" data-x aria-label="Close">✕</button></div>
   ${sec("Videos",d.jobs.map(job).join(""))}
   ${sec("Uploads",d.uploads.map(up).join(""))}
   ${sec("Previews",d.previews.map(p=>`<div class="acti"><div class="row sp"><span class="small">Editor preview, clip ${p.cid}</span><span class="mono small">${pct((p.f||0)*100)}%</span></div></div>`).join(""))}
   ${d.active?"":`<p class="mu small" style="margin:4px 0 10px">Nothing is being worked on right now.</p>`}
   <div class="acts"><div class="acth row sp"><span>Scheduled uploads${d.scheduled_total?` (${d.scheduled_total})`:""}</span><a href="#" data-sch>Open scheduler</a></div>
    ${d.scheduled.length?d.scheduled.map(s=>`<div class="acti row sp"><span class="utt notr small">${esc((s.title||"").slice(0,48))}</span><span class="mono small">${s.state=="uploading"?"Uploading":when(s.when)}</span></div>`).join(""):`<p class="mu small" style="margin:2px 0">Nothing scheduled. Schedule clips from a video page or in Tools, Upload scheduler.</p>`}</div>`}
 function wire(){
  pop.querySelector("[data-x]").onclick=close;
  pop.querySelectorAll("[data-go]").forEach(a=>a.onclick=()=>close());
  pop.querySelectorAll("[data-tr]").forEach(a=>a.onclick=e=>{e.preventDefault();close();nav("/transfers")});
  pop.querySelector("[data-sch]").onclick=e=>{e.preventDefault();close();if(typeof toolsTab!=="undefined")toolsTab="sched";nav("/tools")}}
 function draw(){if(!pop||!last)return;const h=body(last);if(pop.dataset.h!==h){pop.dataset.h=h;pop.innerHTML=h;wire()}place()}
 function open(){if(pop){close();return}
  pop=document.createElement("div");pop.id="actpop";pop.setAttribute("role","dialog");pop.setAttribute("aria-label","Activity");document.body.appendChild(pop);draw();
  setTimeout(()=>document.addEventListener("mousedown",outside),0);document.addEventListener("keydown",esc_);tick()}
 function close(){if(!pop)return;pop.remove();pop=null;document.removeEventListener("mousedown",outside);document.removeEventListener("keydown",esc_)}
 const outside=e=>{if(pop&&!pop.contains(e.target)&&e.target!==btn&&!btn.contains(e.target))close()};
 const esc_=e=>{if(e.key=="Escape")close()};
 btn.onclick=open;
 async function tick(){
  clearTimeout(timer);
  try{last=await jget("/api/activity")}catch(e){timer=setTimeout(tick,10000);return}
  const show=last.active||last.scheduled_total>0;
  btn.hidden=!show;if(show){label(last);place()}
  if(!show&&pop&&!last.active)close();
  draw();
  timer=setTimeout(tick,last.active||pop?2500:15000)}
 window.activityKick=()=>tick();
 addEventListener("resize",place);
 new MutationObserver(place).observe(document.body,{attributes:true,subtree:true,attributeFilter:["hidden","class"]});
 tick();
})();
