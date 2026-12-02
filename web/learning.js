/* Copyright (c) 2026 unlimitedera. All Rights Reserved. Learning from your choices + optional community model. */
ICONS.thumbup='<path d="M7 11v9H3v-9zM7 11l4-8a2 2 0 0 1 2 2v4h6a2 2 0 0 1 2 2l-1.5 7A2 2 0 0 1 17.5 20H7"/>';
ICONS.thumbdown='<g transform="rotate(180 12 12)"><path d="M7 11v9H3v-9zM7 11l4-8a2 2 0 0 1 2 2v4h6a2 2 0 0 1 2 2l-1.5 7A2 2 0 0 1 17.5 20H7"/></g>';
ICONS.users='<circle cx="9" cy="8" r="4"/><path d="M1 21a8 8 0 0 1 16 0M17 4a4 4 0 0 1 0 8M23 21a7 7 0 0 0-5-6.7"/>';

async function renderLearning(){
 const host=$("learnHub");if(!host)return;
 let st,cfg;
 try{[st,cfg]=await Promise.all([jget("/api/learning"),jget("/api/settings").then(r=>r.settings.learning)])}catch(e){host.innerHTML='<div class="mu">Could not load learning status.</div>';return}
 const pct=Math.min(100,Math.round(st.labeled/st.needed*100));
 const wmax=Math.max(0.5,...(st.weights||[]).map(w=>Math.abs(w.w)));
 const sg=st.storage||{};const kb=n=>n>=1048576?(n/1048576).toFixed(1)+" MB":Math.max(1,Math.round(n/1024))+" KB";
 const dt=t=>t?new Date(t*1000).toLocaleDateString():"-";
 const saved=sg.dir?`<div class="card"><h3>Saved on this computer</h3>
  <p class="mu small">Everything Clipsurge learns about your taste is kept in a folder on this PC. <b>${sg.sharing?"Sharing is ON, so anonymous numbers are sent to your server.":"Sharing is OFF, so nothing leaves this PC."}</b> It stays here until you decide to upload it.</p>
  <div class="lw3"><div><b>${sg.events}</b><span>choices saved${sg.since?" since "+dt(sg.since):""}</span></div><div><b>${sg.results}</b><span>results of posted clips saved</span></div><div><b>${sg.backups}</b><span>daily backups${sg.last_backup?" (last "+esc(sg.last_backup)+")":""}</span></div><div><b>${kb(sg.bytes||0)}</b><span>used on disk</span></div></div>
  <div class="mono small mu" style="margin:10px 0;word-break:break-all">${esc(sg.dir)}</div>
  <div class="row" style="justify-content:flex-start;gap:8px;flex-wrap:wrap"><button class="g sm" id="lnFolder">Open the folder</button>
   <a class="btn g sm" id="lnBak" href="/api/learning/export?kind=backup" download>Export a backup</a><a class="btn g sm" href="/api/learning/export?kind=shareable" download>Export for my server</a>
   <button class="g sm" id="lnImp">Restore from a backup</button><input type="file" id="lnImpF" accept=".json,application/json" hidden></div>
  <p class="mu small" style="margin:8px 0 0">Backup: everything, to restore on this or another PC (it contains your private ID: treat it like a password and never share it). For my server: only the anonymous numbers, ready to upload later. Old choices are never deleted: starting fresh moves them to an archive folder next to the backups.</p></div>`:"";
 host.innerHTML=saved+`<div class="card"><h3>Learning from your choices</h3>
  <p class="mu small">Clipsurge notices which clips you keep, trim, edit, upload, delete or rate with the thumbs, and learns what you like. It re-ranks future moments to match. This runs on your PC.</p>
  <div class="mem"><div class="t"><span>Choices recorded</span><span class="mono">${st.labeled} <span class="mu">(${st.liked} liked, ${st.disliked} disliked)</span></span></div>
   <div class="bar big"><b style="width:${pct}%"></b></div>
   <div class="mu small">${st.labeled>=st.needed?(st.active?`Active: ranking uses ${st.source==="you+community"?"your choices tuned from the community model":st.source==="you"?"your choices":"the community model"} at ${Math.round((st.alpha||0)*100)}% weight${st.auc?` · estimated accuracy ${Math.round(st.auc*100)}%`:""}.`:"Needs both liked and disliked clips to start."):`Rate or edit ${st.needed-st.labeled} more clip${st.needed-st.labeled==1?"":"s"} and it starts learning from you.`}${!st.labeled&&st.community?" Until then the community model is used.":""}</div></div>
   ${(()=>{const r=st.results;if(!r||r.error)return"";const q=r.pick_quality||{};
   const line=r.off?"Turned off in YouTube settings (Learn from my results).":r.readable>=r.needed?`${r.used} of your posted clips are used as real examples of what worked and what did not.`:`Needs ${r.needed} posted clips with a few days of views. You have ${r.readable} ready${r.too_new?`, ${r.too_new} too new`:""}${r.private?`, ${r.private} private or unreadable`:""}.`;
   return `<div class="lbox" style="margin-top:12px"><b class="small">Learning from your real results</b><br>${line}<br>${r.verdict?esc(r.verdict)+` (match ${r.rho}).<br>`:""}${(r.by_rank||[]).some(b=>b.n>=3)?`Liked by rank: ${r.by_rank.filter(b=>b.n).map(b=>`${b.band} ${Math.round(b.liked*100)}% (${b.n})`).join(", ")}.<br>`:""}${q.recent!=null?`Clips you liked: ${Math.round(q.earlier*100)}% earlier, ${Math.round(q.recent*100)}% most recent.`:q.n?`So far you liked ${Math.round((q.overall||0)*100)}% of the ${q.n} clips you rated.`:""}</div>`})()}
 ${st.weights?`<div class="lweights"><div class="mu small" style="margin:12px 0 6px">What it has learned about your taste</div>${st.weights.slice().sort((a,b)=>Math.abs(b.w)-Math.abs(a.w)).map(w=>`<div class="lw"><span>${esc(w.label)}</span><div class="lwbar"><i class="${w.w<0?"neg":"pos"}" style="width:${Math.round(Math.abs(w.w)/wmax*50)}%;${w.w<0?"right:50%":"left:50%"}"></i></div><span class="mono small mu">${w.w>0?"+":""}${w.w}</span></div>`).join("")}</div>`:""}
  <div class="row" style="justify-content:flex-start;gap:18px;flex-wrap:wrap;margin-top:14px">
   <label class="chk"><input type="checkbox" id="lnOn" ${cfg.enabled?"checked":""}><span>Learn from my choices</span></label>
   <label class="chk"><input type="checkbox" id="lnComm" ${cfg.use_community?"checked":""}><span>Start from the community model when I have little data</span></label>
   <button class="g sm danger" id="lnReset">${withIco("trash","Start fresh (keeps a copy)",13)}</button></div></div>

 <div class="card"><h3>Community model</h3>
  <p class="mu small">Everyone who opts in adds anonymous numbers about which clips they liked. One shared model is trained from all of it, so new users get good ranking from day one. It is off until you turn it on.</p>
  <div class="lbox"><b class="small">What is shared:</b> a handful of numbers per clip (loudness, pace, whether it had a strong opening, how well it matched your goals, and so on), a liked or disliked flag, the language and video type, and a random anonymous ID.<br>
   <b class="small">Never shared:</b> video, audio, what was said, titles, links, file names, project names, or your goal text.<br>
   <b class="small">Control:</b> you can preview the exact data first, and delete everything you shared at any time.</div>
  <div class="two" style="margin-top:12px"><label>Community server address<input type="text" id="lnUrl" value="${esc(cfg.url||"")}" placeholder="https://your-community-server.example"></label>
   <label>Server public key <span class="mu">(verifies the model is genuine)</span><input type="text" id="lnPk" value="${esc(cfg.pubkey||"")}" placeholder="given by the server owner, needed to use its model"></label></div>
  <label class="chk" style="margin-top:10px"><input type="checkbox" id="lnUnsigned" ${cfg.allow_unsigned?"checked":""}><span>Use a model that cannot be checked <small class="mu">only for a server you run yourself; without a key anyone who controls the address could change your clip ranking</small></span></label>
  <label class="chk" style="margin-top:12px"><input type="checkbox" id="lnShare" ${cfg.share?"checked":""}><span>Share my anonymous clip scores automatically after each video <small class="mu">needs an address above</small></span></label>
  <div class="row" style="justify-content:flex-start;gap:8px;flex-wrap:wrap;margin-top:12px">
   <button class="g sm" id="lnSave">Save</button><button class="g sm" id="lnPrev">${withIco("search","See exactly what would be shared",13)}</button>
   <button class="g sm" id="lnSend">${withIco("upload","Share now",13)}</button><button class="g sm" id="lnPull">${withIco("download","Get the community model",13)}</button>
   <button class="g sm danger" id="lnForget">${withIco("trash","Delete my shared data",13)}</button></div>
  <div class="mu small" id="lnMsg" style="margin-top:10px">${st.community?`Community model in use: trained on ${st.community_info.n||"?"} clips from ${st.community_info.contributors||"?"} people (${esc(st.community_info.trained||"")}), ${st.community_info._trust=="verified"?"signature verified":"<b>NOT verified</b>"}.`:"No community model downloaded yet."}</div></div>`;
 const save=async()=>{const r=await post("/api/settings",{learning:{enabled:$("lnOn").checked,use_community:$("lnComm").checked,share:$("lnShare").checked,url:$("lnUrl").value.trim(),pubkey:$("lnPk").value.trim(),allow_unsigned:$("lnUnsigned").checked}});return r.ok};
 const msg=t=>$("lnMsg").textContent=t;
 ["lnOn","lnComm"].forEach(i=>$(i).onchange=async()=>{await save();renderLearning()});
 $("lnSave").onclick=async()=>{if(await save())toast("Saved")};
 if($("lnFolder")){$("lnFolder").onclick=async()=>{const r=await post("/api/learning/open-folder");if(!r.ok)toast((await r.json().catch(()=>({}))).detail||"Could not open the folder","err")};
  $("lnImp").onclick=()=>$("lnImpF").click();
  $("lnBak").onclick=e=>{if(!confirm("This backup contains your private learning ID. Treat the file like a password: do not share it or post it anywhere.\n\nTo share your data, use \"Export for my server\" instead. It holds only anonymous numbers.\n\nSave the backup?"))e.preventDefault()};
  $("lnImpF").onchange=async e=>{const f=e.target.files[0];if(!f)return;let b;try{b=JSON.parse(await f.text())}catch(x){toast("That file is not a Clipsurge backup","err");return}
   const r=await post("/api/learning/import",b);const j=await r.json().catch(()=>({}));
   if(r.ok){toast(`Restored ${j.events_added} choices and ${j.results_added} results`);renderLearning()}else toast(j.detail||"Could not restore","err")}}
 $("lnReset").onclick=async()=>{if(await confirmBox("Start fresh","Clipsurge will stop using your old choices and begin learning again. A copy of the old choices is kept in the archive folder, so nothing is lost.","Start fresh")){await post("/api/learning/reset");toast("Started fresh. A copy of the old choices was kept.");renderLearning()}};
 $("lnPrev").onclick=async()=>{await save();const p=await jget("/api/learning/preview");
  const m=modal(`<h3>What would be shared</h3><p class="mu small">${p.count} clip${p.count==1?"":"s"} not shared yet. Each one is only this:</p>
   <pre class="code">${esc(JSON.stringify(p.sample.length?p.sample[0]:{f:[0.7,0.5,0.3,0.6,1,0.4,0.2,0.5,0],y:1,w:3,lang:"en",mode:"gaming"},null,1))}</pre>
   <p class="small mu">f = ${p.fields.map(esc).join(", ")} (each 0 to 1)<br>y = liked (1) or disliked (0) · w = how sure · plus your anonymous ID ${esc(p.owner)}</p>
   <p class="small mu">Sent to: ${esc(p.url||"nothing yet: no server address set")}</p><div class="mfoot"><button data-x>Close</button></div>`);m.box.querySelector("[data-x]").onclick=()=>m.close()};
 const run=async(btn,url,okmsg)=>{btn.disabled=true;await save();const r=await post(url);const j=await r.json().catch(()=>({}));btn.disabled=false;
  if(!r.ok){msg(j.detail||"Failed");toast(j.detail||"Failed","err");return}msg(okmsg(j));toast(okmsg(j));renderLearning()};
 $("lnSend").onclick=()=>run($("lnSend"),"/api/learning/contribute",j=>j.sent?`Shared ${j.sent} clip scores. Thank you.`:"Nothing new to share.");
 $("lnPull").onclick=()=>run($("lnPull"),"/api/learning/pull",j=>j.updated?`Community model updated (${j.n} clips, ${j.contributors} people, ${j.trust=="verified"?"signature verified":"NOT verified"}).`:(j.reason||"No update"));
 $("lnForget").onclick=async()=>{if(await confirmBox("Delete my shared data","Ask the community server to delete everything this PC shared?","Delete"))run($("lnForget"),"/api/learning/forget",j=>`Deleted ${j.deleted} shared clip scores.`)}}

async function voteClip(jid,cid,v){
 const el=document.getElementById("clip"+cid);const cur=+(el&&el.dataset.vote||0);const nv=cur===v?0:v;
 const r=await post(`/api/jobs/${jid}/clips/${cid}/vote`,{v:nv});if(!r.ok){toast("Could not save","err");return}
 if(el){el.dataset.vote=nv;paintVote(el,nv)}if(nv)toast(nv>0?"Noted: more like this":"Noted: fewer like this")}
function paintVote(el,v){el.querySelectorAll("[data-vote]").forEach(b=>{const on=(+b.dataset.vote===v);b.classList.toggle("votedon",on);b.setAttribute("aria-pressed",on)})}
function paintWhy(el,c){
 const w=el.querySelector(".why");if(!w)return;
 const pos=((c.why&&c.why.items)||[]).filter(i=>i[1]>0).map(i=>i[0]);
 const t=pos.length?`${c.why.source==="community"?"Community taste":"Your taste"}: ${pos.slice(0,2).join(", ")}`:"";
 if(w.dataset.h!==t){w.dataset.h=t;w.textContent=t}}

/* Quick review: step through the clips of a video with one key each. Every answer teaches Clipsurge your taste. */
async function reviewClips(jid){
 let j;try{j=await jget("/api/jobs/"+jid)}catch(e){toast("Could not load clips","err");return}
 const list=(j.clips||[]).filter(c=>c.status==="done"&&c.file);
 if(!list.length){toast("No finished clips to review yet","err");return}
 const order=[...list.filter(c=>!c.vote),...list.filter(c=>c.vote)];let i=0,voted=0;
 const m=modal(`<h3>Quick review</h3><div class="rv"><div class="rvv"><video controls autoplay loop playsinline></video></div><div class="rvi"><div class="mu small" data-n></div><b data-t></b><div class="mu small" data-w></div>
  <div class="row" style="gap:10px;margin-top:14px;flex-wrap:wrap"><button class="g" data-d title="Left arrow">${withIco("thumbdown","Not good",15)}</button><button class="g" data-s title="Space">Skip</button><button data-u title="Right arrow">${withIco("thumbup","Good clip",15)}</button></div>
  <div class="rvnote hide"><label class="mu small" for="rvTx">What is wrong with this clip? <span class="mu">(optional)</span></label>
   <div class="rvchips">${["Starts too late","Ends too early","Starts too early","Ends too late","Too long","Boring","Wrong topic","Bad crop"].map(t=>`<button class="chip" data-chip="${t}">${t}</button>`).join("")}</div>
   <textarea id="rvTx" rows="2" placeholder="For example: starts in the middle of the story, the punchline is cut off"></textarea>
   <div class="row" style="gap:8px;margin-top:8px;flex-wrap:wrap"><button class="sm" data-redo>Redo with my comment</button><button class="g sm hide" data-undo>Undo</button><button class="g sm" data-next>Next clip</button></div>
   <div class="mu small" data-nm aria-live="polite"></div></div>
  <p class="mu small" style="margin-top:12px">Keys: right arrow = good, left arrow = not good, space = skip. Each answer and comment helps Clipsurge pick better next time.</p></div></div><div class="mfoot"><button class="g" data-x>Done</button></div>`);
 const q=x=>m.box.querySelector(x);const v=q("video");
 const show=()=>{if(i>=order.length){q(".rv").innerHTML=`<div style="padding:30px 10px"><b>All done.</b><p class="mu">You rated ${voted} clip${voted==1?"":"s"}. Thank you.</p></div>`;q("[data-x]").textContent="Close";cleanup();return}
  const c=order[i];v.src=`/files/${jid}/${c.file}?v=${c.rev||0}`;q("[data-n]").textContent=`Clip ${i+1} of ${order.length} · score ${c.score??"-"}`;q("[data-t]").textContent=c.title||"";
  const w=((c.why&&c.why.items)||[]).filter(t=>t[1]>0).map(t=>t[0]).slice(0,2);q("[data-w]").textContent=w.length?"Why it was picked: "+w.join(", "):"";
  q("#rvTx").value=c.note||"";q("[data-nm]").textContent="";q("[data-undo]").classList.toggle("hide",!c.redo_prev);
  q(".rvnote").classList.toggle("hide",!(c.note||c.redo_prev))};
 const openNote=()=>{q(".rvnote").classList.remove("hide");q("[data-nm]").textContent="Saved as not good. Say what is wrong to teach Clipsurge, or go to the next clip.";setTimeout(()=>q("#rvTx").focus(),50)};
 const cur=()=>order[Math.min(i,order.length-1)];
 const saveNote=async()=>{const c=cur(),tx=q("#rvTx").value.trim();const r=await post(`/api/jobs/${jid}/clips/${c.id}/note`,{text:tx});const d=await r.json().catch(()=>({}));
  if(!r.ok){q("[data-nm]").textContent=(d.detail||"Could not save the comment")+(r.status===404||r.status===405?" Restart Clipsurge to finish updating.":"");return null}c.note=tx;
  q("[data-nm]").textContent=tx?("Saved. Clipsurge will remember this"+(d.labels&&d.labels.length?` (${d.labels.join(", ").toLowerCase()})`:"")+" when it picks moments."):"Comment removed.";return d};
 const waitDone=async c=>{for(let k=0;k<180;k++){await new Promise(r=>setTimeout(r,2000));let jj;try{jj=await jget("/api/jobs/"+jid)}catch(e){continue}
   const x=(jj.clips||[]).find(y=>y.id===c.id);if(x&&x.status==="done"){Object.assign(c,x);if(cur()===c&&v.isConnected&&!stopped){v.src=`/files/${jid}/${x.file}?v=${x.rev||Date.now()}`;q("[data-nm]").textContent+=" Done, playing the new version."}return}
   if(x&&x.status==="error"){q("[data-nm]").textContent="The new version could not be made: "+(x.error||"");return}}};
 q("[data-chip]")&&m.box.querySelectorAll("[data-chip]").forEach(b=>b.onclick=()=>{const t=q("#rvTx");const s=b.dataset.chip.toLowerCase();if(!t.value.toLowerCase().includes(s))t.value=(t.value.trim()?t.value.trim()+", ":"")+s;t.focus()});
 q("[data-next]").onclick=async()=>{const c=cur();if(q("#rvTx").value.trim()!==(c.note||"")&&!await saveNote())return;i++;show()};
 q("[data-redo]").onclick=async()=>{const c=cur();if(!q("#rvTx").value.trim()){q("[data-nm]").textContent="Write or pick what is wrong first.";q("#rvTx").focus();return}
  const b=q("[data-redo]");b.disabled=true;q("[data-nm]").textContent="Thinking about a better cut...";
  try{if(!await saveNote())return;const r=await post(`/api/jobs/${jid}/clips/${c.id}/redo`,{text:q("#rvTx").value.trim()});const d=await r.json().catch(()=>({}));
   if(!r.ok){q("[data-nm]").textContent=d.detail||"Could not redo the clip";return}
   q("[data-nm]").textContent=d.message+(d.why?" "+d.why:"");if(d.changed){c.redo_prev=true;q("[data-undo]").classList.remove("hide");waitDone(c)}}
  finally{b.disabled=false}};
 q("[data-undo]").onclick=async()=>{const c=cur();const r=await post(`/api/jobs/${jid}/clips/${c.id}/redo/undo`,{});const d=await r.json().catch(()=>({}));
  if(!r.ok){toast(d.detail||"Nothing to undo","err");return}c.redo_prev=null;q("[data-undo]").classList.add("hide");q("[data-nm]").textContent="Back to the old timing. Re-making the clip...";waitDone(c)};
 const answer=async d=>{if(i>=order.length)return;if(d){const c=order[i];const r=await post(`/api/jobs/${jid}/clips/${c.id}/vote`,{v:d});if(r.ok){voted++;c.vote=d;const el=document.getElementById("clip"+c.id);if(el){el.dataset.vote=d;paintVote(el,d)}}
  if(d<0){openNote();return}}i++;show()};
 const key=e=>{if(["TEXTAREA","INPUT"].includes(e.target.tagName))return;if(e.key==="ArrowRight"){e.preventDefault();answer(1)}else if(e.key==="ArrowLeft"){e.preventDefault();answer(-1)}else if(e.key===" "&&e.target.tagName!=="BUTTON"){e.preventDefault();answer(0)}};
 let stopped=false;const cleanup=()=>{stopped=true;document.removeEventListener("keydown",key);try{v.pause();v.removeAttribute("src");v.load()}catch(e){}};
 new MutationObserver((_,o)=>{if(!v.isConnected){cleanup();o.disconnect()}}).observe(document.body,{childList:true,subtree:true});document.addEventListener("keydown",key);
 q("[data-u]").onclick=()=>answer(1);q("[data-d]").onclick=()=>answer(-1);q("[data-s]").onclick=()=>answer(0);
 q("[data-x]").onclick=()=>{cleanup();m.close()};show()}
