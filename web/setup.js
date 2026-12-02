/* Copyright (c) 2026 unlimitedera. All Rights Reserved. First-run setup: what this PC can run, what you make, the AI model. */
async function setupWizard(force){
 let P;try{P=await jget("/api/setup/plan")}catch(e){return}
 if(!force&&(P.setup_done||P.projects))return;
 let S0={};try{S0=(await jget("/api/settings")).settings||{}}catch(e){}
 const A={mode:(S0.defaults||{}).mode||"auto",count:(S0.defaults||{}).count||5,captions:(S0.defaults||{}).captions||"pop",shape:(S0.look||{}).shape||"9:16",jumpcut:!!(S0.look||{}).jumpcut,hook:(S0.look||{}).hook||"off"};
 let step=0;const g=(P.hw.gpus||[])[0];
 const m=modal(`<div class="wiz"><div class="wizsteps"></div><div class="wizbody"></div><div class="mfoot"><button class="g" data-skip>Skip setup</button><span class="grow"></span><button class="g" data-back>Back</button><button data-next>Next</button></div></div>`,{wide:true,sticky:true});
 const q=s=>m.box.querySelector(s),names=["This PC","What you make","AI model","Done"];
 const card=(k,v,t,d,on)=>`<label class="card2 ${on?"on":""}"><input type="radio" name="${k}" value="${v}" ${on?"checked":""}><b>${t}</b><span class="mu small">${d}</span></label>`;
 function draw(){
  q(".wizsteps").innerHTML=names.map((n,i)=>`<span class="${i==step?"on":i<step?"done":""}">${i+1}. ${n}</span>`).join("");
  const B=q(".wizbody");q("[data-back]").classList.toggle("hide",step==0);q("[data-next]").textContent=step==3?"Start clipping":"Next";
  if(step==0)B.innerHTML=`<h3>Welcome to Clipsurge</h3><p class="mu">Everything runs on this computer. Here is what it found:</p>
   <div class="wizhw"><div><b>${g?esc(g.name):"No NVIDIA graphics card"}</b><span class="mu small">${g?`${Math.round(g.total)} GB video memory`:"Speech and rendering run on the processor (slower)"}</span></div>
   <div><b>${Math.round(P.hw.ram_total)} GB memory</b><span class="mu small">${P.hw.cores} processor threads</span></div></div>
   ${P.captions_ok===false?`<div class="note bad"><b>Captions will not work yet.</b> ${esc(P.captions_fix)}</div>`:""}
   <p><b>Speech to text:</b> ${esc(P.whisper.model)} on the ${P.whisper.device=="cuda"?"graphics card":"processor"}. <span class="mu small">${esc(P.whisper.reason||"")}. Settings picks this for you; you can change it later.</span></p>`;
  else if(step==1){B.innerHTML=`<h3>What do you make?</h3><p class="mu small">These become the defaults. Every project, video and clip can change them.</p>
   <b>Video type</b><div class="cards">${[["auto","Anything","Clipsurge works it out"],["gaming","Gaming and streams","Webcam on top, game below; kills and wins count"],["podcast","Podcasts and talks","Follows whoever is speaking"],["tutorial","Tutorials","Steps and explanations"]].map(([v,t,d])=>card("w_mode",v,t,d,A.mode==v)).join("")}</div>
   <b>Shape</b><div class="cards">${[["9:16","Vertical 9:16","Shorts, TikTok, Reels"],["4:5","Portrait 4:5","Feeds"],["1:1","Square","Feeds, X"],["16:9","Wide","YouTube, websites"]].map(([v,t,d])=>card("w_shape",v,t,d,A.shape==v)).join("")}</div>
   <div class="two" style="margin-top:10px"><label>Caption style<select id="w_cap">${[["pop","Pop (word highlight)"],["bold","Bold (big, bouncy)"],["neon","Neon glow"],["box","Words on a box"],["clean","Clean"],["off","No captions"]].map(([v,t])=>`<option value="${v}" ${A.captions==v?"selected":""}>${t}</option>`).join("")}</select></label>
   <label>Clips per video<input type="number" id="w_count" min="1" max="20" value="${A.count}"></label>
   <label class="chk"><input type="checkbox" id="w_jump" ${A.jumpcut?"checked":""}><span>Cut out pauses <small class="mu">faster clips</small></span></label>
   <label class="chk"><input type="checkbox" id="w_hook" ${A.hook=="auto"?"checked":""}><span>Hook headline at the start <small class="mu">needs an AI model</small></span></label></div>`;
   B.querySelectorAll("[name=w_mode]").forEach(r=>r.onchange=()=>{A.mode=r.value;draw()});B.querySelectorAll("[name=w_shape]").forEach(r=>r.onchange=()=>{A.shape=r.value;draw()});
   q("#w_cap").onchange=e=>A.captions=e.target.value;q("#w_count").onchange=e=>A.count=Math.max(1,Math.min(20,+e.target.value||5));
   q("#w_jump").onchange=e=>A.jumpcut=e.target.checked;q("#w_hook").onchange=e=>A.hook=e.target.checked?"auto":"off"}
  else if(step==2)B.innerHTML=`<h3>AI model (optional)</h3>
   ${P.ai_connected?`<div class="note">Connected: <b>${esc(P.ai_connected)}</b>. Clipsurge uses it to rate moments, write titles and hooks, translate captions and power SurgeAI.</div>`:
   `<p>An AI model makes the picks smarter and powers SurgeAI, titles, hooks and translated captions. Without one, Clipsurge still finds moments from speech, loudness and your goals.</p>
   <p><b>For this PC:</b> ${esc(P.ai.size)}. <span class="mu small">${esc(P.ai.note)}</span></p>
   <div class="row" style="justify-content:flex-start;gap:10px">${P.ai.repo?`<button class="sm" data-hub>Get a model in the model hub</button>`:""}<button class="g sm" data-conn>I use LM Studio or Ollama</button></div>
   <p class="mu small">Pick one and Settings opens at that page when you finish this setup.</p>`}`;
  else B.innerHTML=`<h3>All set</h3><p>Start with a project: give it a name and say what to look for, like "funny reactions" or "clutch plays". Then add videos by link or from this PC.</p>
   <p class="mu small">SurgeAI, the green helper in the corner, can explain any video and clip moments for you. You can run this setup again from Settings, About.</p>`;
  const hub=B.querySelector("[data-hub]");if(hub)hub.onclick=()=>{sessionStorage.setItem("wizAfter","ai/local");toast("The model hub opens when you finish")};
  const cn=B.querySelector("[data-conn]");if(cn)cn.onclick=()=>{sessionStorage.setItem("wizAfter","ai/conn");toast("Connections open when you finish")}}
 async function finish(skip){
  const body={setup_done:true};
  if(!skip)Object.assign(body,{defaults:{mode:A.mode,count:A.count,captions:A.captions,layout:(S0.defaults||{}).layout||"auto",minlen:(S0.defaults||{}).minlen||20,maxlen:(S0.defaults||{}).maxlen||55},look:{shape:A.shape,jumpcut:A.jumpcut,hook:A.hook}});
  await post("/api/settings",body);m.close();
  const after=sessionStorage.getItem("wizAfter");sessionStorage.removeItem("wizAfter");
  if(after){location.hash="#/settings";setTimeout(()=>{if(window.setNav){const [c,s]=after.split("/");setNav(c,s)}},700)}
  else if(!skip&&!force&&window.newProjectModal)newProjectModal();
  if(!skip)toast("Setup saved")}
 q("[data-next]").onclick=()=>{if(step<3){step++;draw()}else finish(false)};
 q("[data-back]").onclick=()=>{if(step>0){step--;draw()}};
 q("[data-skip]").onclick=()=>finish(true);
 draw()}
setTimeout(()=>setupWizard(false),1200);
