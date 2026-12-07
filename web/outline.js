/* Copyright (c) 2026 unlimitedera. All Rights Reserved. Talking points in the chat: click one to watch that part, then clip it. */
ICONS.play=ICONS.play||'<path d="M7 4l13 8-13 8z"/>';
ICONS.scissors=ICONS.scissors||'<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4L8.1 15.9M14.5 14.5L20 20M8.1 8.1L12 12"/>';
(function(){
 const DATA={},EXP={},POLL={};
 const fmt=t=>{t=Math.max(0,Math.round(t));const h=Math.floor(t/3600),m=Math.floor(t%3600/60),s=t%60;return (h?h+":"+String(m).padStart(2,"0"):m)+":"+String(s).padStart(2,"0")};
 const keyOf=el=>el.dataset.outline;
 const all=k=>[...document.querySelectorAll('[data-outline="'+k+'"]')];
 function paint(k){all(k).forEach(el=>render(el,k))}
 function render(el,k){
  const d=DATA[k];const [jid,lang]=k.split("|");
  if(!d||d.state==="running"||d.state==="none"){const p=Math.round(((d&&d.pct)||0)*100);
   el.innerHTML=`<div class="olx"><div class="t small"><b>Reading the video</b><span class="mono">${p}%</span></div><div class="bar big rgb"><b style="width:${Math.max(3,p)}%"></b></div><div class="mu small">${esc((d&&d.note)||"Starting")}. This takes about a minute for each hour of video.</div></div>`;return}
  if(d.state==="error"){el.innerHTML=`<div class="olx"><b>Could not explain this video.</b><p class="mu small">${esc(d.error||"Something went wrong.")}</p><button class="g sm" data-redo>Try again</button></div>`;
   el.querySelector("[data-redo]").onclick=()=>redo(k);return}
  const pts=d.points||[],shown=EXP[k]?pts:pts.filter(p=>p.key);
  el.innerHTML=`<div class="olx">${d.topic?`<div class="oltop">${esc(d.topic)}</div>`:""}<p class="olsum" dir="auto">${esc(d.summary)}</p>
   <div class="mu small" style="margin:10px 0 6px">${EXP[k]?"All":"Main"} talking points (${shown.length}). Click one to watch that part.</div>
   <div class="olist">${shown.map(p=>`<button class="opc" data-i="${p.id}"><span class="opt">${fmt(p.start)}</span><span class="opb" dir="auto"><b>${esc(p.title)}</b><small>${esc(p.explain)}</small></span><span class="opp">${ico("play",14)}</span></button>`).join("")}</div>
   <div class="row" style="justify-content:flex-start;gap:8px;margin-top:8px">${pts.length>shown.length||EXP[k]?`<button class="g sm" data-all>${EXP[k]?"Show only the main points":"Show all "+pts.length+" points"}</button>`:""}<button class="g sm" data-redo title="Read the video again">Make it again</button></div></div>`;
  el.querySelectorAll(".opc").forEach(b=>b.onclick=()=>{const p=pts.find(p=>p.id==b.dataset.i);if(p)window.playMoment(jid,p.start,p.end,p.title,0)});
  const a=el.querySelector("[data-all]");if(a)a.onclick=()=>{EXP[k]=!EXP[k];paint(k)};
  el.querySelector("[data-redo]").onclick=()=>redo(k)}
 async function redo(k){const [jid,lang]=k.split("|");delete DATA[k];await post(`/api/jobs/${jid}/outline/redo?lang=${lang}`);poll(k)}
 async function poll(k){
  if(POLL[k])return;POLL[k]=true;const [jid,lang]=k.split("|");
  try{for(let i=0;i<1800;i++){
   let d;try{d=await jget(`/api/jobs/${jid}/outline?lang=${lang}`)}catch(e){d={state:"error",error:"Could not reach Clipsurge."}}
   DATA[k]=d;paint(k);if(d.state==="done"||d.state==="error")break;
   if(!all(k).length)break;                      // the chat was closed: stop asking
   await new Promise(r=>setTimeout(r,2000))}}
  finally{POLL[k]=false}}
 window.hydrateOutlines=function(root){
  root.querySelectorAll("[data-outline]").forEach(el=>{const k=keyOf(el);if(DATA[k]&&DATA[k].state==="done")render(el,k);else{render(el,k);poll(k)}});
  root.querySelectorAll("[data-play]").forEach(el=>{const [jid,a,b,cid]=el.dataset.play.split("|");const t=+b-+a;
   el.innerHTML=`<button class="g sm playbtn" data-watch>${ico("play",14)} ${+cid?"Watch clip #"+cid:"Watch "+fmt(+a)+" to "+fmt(+b)}</button>`;
   el.querySelector("[data-watch]").onclick=()=>window.playMoment(jid,+a,+b,"",+cid)})};
 window.autoOpenPlay=function(root){const c=[...root.querySelectorAll("[data-play]")].pop();if(c){const b=c.querySelector("[data-watch]");if(b)b.click()}};
 window.fmtTime=fmt;

 /* ---- the player that docks into the chat ---- */
 let cur=null;const JOBS={};let yt=null,ytWait=null,ytTick=null;
 const ytIdOf=s=>{const m=String(s||"").match(/(?:youtube\.com\/(?:watch\?v=|shorts\/|live\/)|youtu\.be\/)([\w-]{11})/);return m?m[1]:null};
 const usesYT=()=>cur&&cur.yt&&!cur.isClip;
 function ytApi(){if(window.YT&&YT.Player)return Promise.resolve();
  return new Promise(res=>{const prev=window.onYouTubeIframeAPIReady;window.onYouTubeIframeAPIReady=()=>{prev&&prev();res()};
   if(!document.querySelector('script[src*="youtube.com/iframe_api"]')){const s=document.createElement("script");s.src="https://www.youtube.com/iframe_api";document.head.appendChild(s)}})}
 function ytStop(){clearInterval(ytTick);try{yt&&yt.destroy&&yt.destroy()}catch(e){}yt=null;ytWait=null;const h=document.querySelector("#opdock .ytdock");if(h)h.remove()}
 function ytOpen(d,id,at){        // Save space videos are not on this computer: YouTube's own player shows the part
  if(yt&&yt._id===id)return ytWait;ytStop();
  const h=document.createElement("div");h.className="ytdock";h.innerHTML="<div></div>";d.querySelector("video").after(h);
  ytWait=ytApi().then(()=>new Promise(res=>{yt=new YT.Player(h.firstChild,{host:"https://www.youtube-nocookie.com",videoId:id,width:"100%",height:"100%",
   playerVars:{start:Math.floor(at),rel:0,modestbranding:1,playsinline:1},events:{onReady:()=>{yt._id=id;res(yt)}}})}));
  ytTick=setInterval(()=>{if(!yt||!yt.getCurrentTime||!cur||!usesYT())return;const tt=yt.getCurrentTime();
   if(tt>=cur.end-0.05&&yt.getPlayerState&&yt.getPlayerState()===1){yt.pauseVideo();d.querySelector("[data-note]").textContent="End of this part"}},250);
  return ytWait}
 const linkAt=(src,t)=>{const s=Math.floor(t);if(/clips\.twitch\.tv\/|twitch\.tv\/[\w-]+\/clip\//i.test(src))return src;   // Twitch clips cannot start at a time
  if(/twitch\.tv/.test(src)){const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;return src.split("?")[0]+`?t=${h}h${m}m${x}s`}
  return src+(src.includes("?")?"&":"?")+"t="+s}
 async function jobInfo(jid){if(!JOBS[jid]||!JOBS[jid].id){try{JOBS[jid]=await jget("/api/jobs/"+jid)}catch(e){JOBS[jid]={}}}return JOBS[jid]}
 function dock(){
  const panel=document.getElementById("askpanel");if(!panel)return null;let d=document.getElementById("opdock");if(d)return d;
  d=document.createElement("div");d.id="opdock";
  d.innerHTML=`<div class="opdh"><b data-t></b><button class="g sm" data-close aria-label="Close the player" title="Close the player">Close</button></div>
   <video controls playsinline preload="metadata"></video>
   <div class="opdr"><span class="mono small" data-range></span><span class="mu small" data-note></span></div>
   <div class="opdr opadj"><span class="mu small">Start</span><button class="g sm" data-ds="-2">-2</button><button class="g sm" data-ds="2">+2</button>
    <span class="mu small">End</span><button class="g sm" data-de="-2">-2</button><button class="g sm" data-de="2">+2</button><button class="g sm" data-replay>Replay</button><button class="clipit" data-clip>${ico("scissors",14)} Clip it</button></div>
   <div class="opdr opcl" style="display:none"><button class="g sm" data-replay2>Replay</button><button class="g sm" data-open>Open this clip</button></div>
   <div class="mu small" data-res></div>`;
  panel.insertBefore(d,panel.querySelector(".alog"));
  const v=d.querySelector("video");
  v.addEventListener("timeupdate",()=>{if(cur&&!cur.isClip&&v.currentTime+(cur.off||0)>=cur.end-0.05&&!v.paused){v.pause();d.querySelector("[data-note]").textContent="End of this part"}});
  v.addEventListener("loadedmetadata",()=>{if(cur&&cur.isClip){d.querySelector("[data-range]").textContent=`Clip #${cur.cid} · ${Math.round(v.duration)} s`}});
  d.querySelector("[data-close]").onclick=()=>{v.pause();v.removeAttribute("src");ytStop();d.remove();cur=null};
  d.querySelector("[data-replay]").onclick=()=>seek(true);d.querySelector("[data-replay2]").onclick=()=>seek(true);
  d.querySelector("[data-open]").onclick=()=>{if(cur&&window.focusClip){try{focusClip(cur.cid)}catch(e){}}};
  d.querySelectorAll("[data-ds]").forEach(b=>b.onclick=()=>{cur.start=Math.max(0,Math.min(cur.end-3,cur.start+ +b.dataset.ds));seek(true)});
  d.querySelectorAll("[data-de]").forEach(b=>b.onclick=async()=>{cur.end=Math.max(cur.start+3,Math.min(cur.dur||1e9,cur.end+ +b.dataset.de));
   if(+b.dataset.de>0){const at=Math.max(cur.start,cur.end-4);if(usesYT()){await ytWait;yt.seekTo(at,true);yt.playVideo()}else{v.currentTime=Math.max(0,at-(cur.off||0));v.play()}}else seek(true)});
  d.querySelector("[data-clip]").onclick=clip;return d}
 async function seek(play){const d=dock();if(!d||!cur)return;const v=d.querySelector("video");
  if(usesYT()){await ytWait;if(!yt)return;yt.seekTo(cur.start,true);if(play)yt.playVideo()}
  else if(cur.nolocal){}
  else{v.currentTime=Math.max(0,cur.start-(cur.off||0));if(play)v.play().catch(()=>{d.querySelector("[data-note]").textContent="Press play to watch"})}
  if(!cur.isClip)d.querySelector("[data-range]").textContent=`${fmt(cur.start)} to ${fmt(cur.end)} · ${Math.round(cur.end-cur.start)} s`;
  if(!cur.nolocal)d.querySelector("[data-note]").textContent=cur.offNote||"";d.querySelector("[data-res]").textContent="";
  const c=d.querySelector("[data-clip]");c.disabled=false}
 /* play a stretch of the original video, or a clip that was already made */
 window.playMoment=async function(jid,start,end,title,cid){
  const d=dock();if(!d){toast("Open the chat first","err");return}
  const info=await jobInfo(jid),v=d.querySelector("video");
  const c=cid?(info.clips||[]).find(x=>x.id==cid):null;const isClip=!!(c&&c.file&&c.status==="done");
  const local=isClip||!!info.video;
  let ytid=!local?ytIdOf(info.source):null;
  let src=isClip?`/files/${jid}/${c.file}?v=${c.rev||0}`:(info.video?`/files/${jid}/${info.video}`:"");
  let off=0,offNote="";
  if(!local){let lm=null;try{lm=await jget(`/api/jobs/${jid}/local_media`)}catch(e){}
   if(lm&&!lm.reachable){             // the site is blocked or down: play what is on this computer
    const pc=lm.pieces.filter(p=>p.a<=start+0.5&&p.b>=end-0.5).sort((x,y)=>(x.b-x.a)-(y.b-y.a))[0];
    if(pc){src=`/files/${jid}/${pc.file}`;off=pc.a;ytid=null;offNote="The video's site cannot be reached, so this plays the part already downloaded."}
    else if(lm.sound){src=`/files/${jid}/${lm.sound}`;off=0;ytid=null;offNote="The video's site cannot be reached on this network, so only the sound plays."}}}
  cur={jid,cid:isClip?cid:0,isClip,start:isClip?0:start,end:isClip?1e9:end,title:title||(c&&c.title)||"",dur:(info.info||{}).duration,yt:ytid,nolocal:!src&&!ytid,off,offNote};
  d.querySelector("[data-t]").textContent=cur.title||(isClip?"Clip #"+cid:"Part of the video");
  d.querySelector(".opadj").style.display=isClip?"none":"";d.querySelector(".opcl").style.display=isClip?"flex":"none";
  d.querySelector("[data-range]").textContent=isClip?`Clip #${cid}`:`${fmt(start)} to ${fmt(end)} · ${Math.round(end-start)} s`;d.querySelector("[data-res]").textContent="";
  const cb=d.querySelector("[data-clip]");cb.disabled=false;
  const go=()=>seek(true);
  if(ytid){v.pause();v.removeAttribute("src");v.dataset.src="";v.style.display="none";await ytOpen(d,ytid,start);go();return}
  ytStop();v.style.display="";
  if(cur.nolocal){v.pause();v.removeAttribute("src");v.dataset.src="";v.style.display="none";
   d.querySelector("[data-note]").innerHTML=`This video was not downloaded (Save space), so it cannot play here. <a href="${esc(linkAt(info.source||"",start))}" target="_blank" rel="noopener">Watch it on the site at ${fmt(start)}</a>`;return}
  if(v.dataset.src!==src){v.dataset.src=src;v.src=src;v.addEventListener("loadedmetadata",go,{once:true});
   v.addEventListener("error",()=>{d.querySelector("[data-note]").textContent="This browser could not play the video."},{once:true});v.load()}else go()};
 async function clip(){
  const d=dock();if(!cur||!d)return;const b=d.querySelector("[data-clip]");b.disabled=true;
  const r=await post(`/api/jobs/${cur.jid}/clips`,{start:Math.round(cur.start*100)/100,end:Math.round(cur.end*100)/100,title:cur.title||"Clip from the chat"});
  if(r.ok){const j=await r.json().catch(()=>({}));d.querySelector("[data-res]").textContent=`Added as clip #${j.id}. It is rendering now.`;toast("Clip added");try{if(window.poll1)poll1()}catch(e){}}
  else{b.disabled=false;toast((await r.json().catch(()=>({}))).detail||"Could not add the clip","err")}}
})();
