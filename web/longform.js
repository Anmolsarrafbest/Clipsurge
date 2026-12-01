/* Copyright (c) 2026 unlimitedera. All Rights Reserved. Long-form outputs on the video page: chapters for the full video and a best-of video. */
let lfJid=null,lfTimer=null;
function lfInit(jid){
 lfJid=jid;clearTimeout(lfTimer);const host=$("lform");if(!host)return;
 host.innerHTML=`<div class="row sp"><div><b>Long video tools</b><div class="mu small">For the full video on YouTube: chapters for the description, and a best-of video made from the clips you keep.</div></div></div>
  <div class="two" style="margin-top:12px"><div class="lfbox"><b>Chapters</b><p class="mu small">Made from the talking points (uses the AI model the first time, then it is saved). YouTube shows chapters when there are at least 3, each 10 seconds or longer, starting at 0:00.</p>
   <div id="lfCh"><button class="g sm" id="lfChGo">Make chapters</button></div></div>
  <div class="lfbox"><b>Best-of video</b><p class="mu small">Your kept clips cut from the original wide video, joined with short fades. Overlapping clips become one part.</p>
   <div class="two"><label>Order<select id="lfOrder"><option value="time">As in the video</option><option value="score">Best first</option></select></label>
   <label>Longest<select id="lfMax"><option value="300">5 minutes</option><option value="600" selected>10 minutes</option><option value="1200">20 minutes</option><option value="3600">1 hour</option></select></label></div>
   <div id="lfBo" style="margin-top:8px"></div></div></div>`;
 $("lfChGo").onclick=()=>lfChapters(true);
 lfChapters(false);lfBestof(false)}
async function lfChapters(start){
 const box=$("lfCh");if(!box)return;
 if(!start){box.innerHTML=`<button class="g sm" id="lfChGo">Make chapters</button>`;$("lfChGo").onclick=()=>lfChapters(true);
  const r=await fetch(`/api/jobs/${lfJid}/outline?start=0`).catch(()=>null);const s=r&&r.ok?await r.json():{};if(s.state!="done")return}
 const r=await fetch(`/api/jobs/${lfJid}/chapters`);const c=await r.json().catch(()=>({}));if(!$("lfCh")||cur!=lfJid)return;
 if(!r.ok||c.state=="error"){box.innerHTML=`<div class="err">${esc(c.error||c.detail||"Could not make chapters")}</div><button class="g sm" id="lfChGo">Try again</button>`;$("lfChGo").onclick=()=>lfChapters(true);return}
 if(c.state!="done"){box.innerHTML=`<div class="mu small">${esc(c.note||"Reading the video")} · ${Math.round((c.pct||0)*100)}%</div><div class="bar sm rgb"><b style="width:${Math.round((c.pct||0)*100)}%"></b></div>`;lfTimer=setTimeout(()=>lfChapters(true),2000);return}
 if(!c.text){box.innerHTML=`<div class="mu small">${esc(c.message||"No chapters")}</div>`;return}
 box.innerHTML=`<textarea id="lfChT" rows="${Math.min(10,c.chapters.length+1)}" readonly>${esc(c.text)}</textarea><div class="row" style="justify-content:flex-start;margin-top:6px"><button class="g sm" id="lfCopy">${"Copy"}</button><span class="mu small">${c.chapters.length} chapters. Paste them into the video description.</span></div>`;
 $("lfCopy").onclick=()=>{navigator.clipboard.writeText(c.text).then(()=>toast("Chapters copied"),()=>{$("lfChT").select();toast("Press Ctrl+C to copy")})}}
async function lfBestof(start){
 const box=$("lfBo");if(!box)return;let s;
 if(start){const r=await post(`/api/jobs/${lfJid}/bestof`,{order:$("lfOrder").value,max_secs:+$("lfMax").value});s=await r.json().catch(()=>({}));if(!r.ok){toast(s.detail||"Could not start","err");return}}
 else s=await jget(`/api/jobs/${lfJid}/bestof`).catch(()=>({state:"none"}));
 if(!$("lfBo")||cur!=lfJid)return;
 if(s.state=="running"){box.innerHTML=`<div class="mu small">${esc(s.note||"Working")} · ${Math.round((s.pct||0)*100)}%</div><div class="bar sm rgb"><b style="width:${Math.round((s.pct||0)*100)}%"></b></div>`;setTimeout(()=>lfBestof(false),1500);return}
 const btn=`<button class="sm" id="lfBoGo">${s.state=="done"?"Make it again":"Make best-of video"}</button>`;
 box.innerHTML=(s.state=="error"?`<div class="err">${esc(s.error)}</div>`:"")+(s.state=="done"?`<video src="/files/${lfJid}/${s.file}?v=${s.made}" controls preload="metadata" style="width:100%;border-radius:10px;margin-bottom:8px"></video>
  <div class="row" style="justify-content:flex-start;gap:10px"><a class="btn g sm" href="/files/${lfJid}/${s.file}" download>${withIco("download","Download",12)}</a><span class="mu small">${fmt(s.secs)} · ${(s.clips||[]).length} clips</span>${btn}</div>
  ${s.chapters?`<details style="margin-top:8px"><summary class="mu small">Chapters for the best-of video</summary><textarea rows="6" readonly>${esc(s.chapters)}</textarea></details>`:""}`:btn);
 $("lfBoGo").onclick=()=>lfBestof(true)}
