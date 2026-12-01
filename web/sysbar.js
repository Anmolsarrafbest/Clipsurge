/* Copyright (c) 2026 unlimitedera. All Rights Reserved. Header: memory meter, unload models, stop service. */

(function(){
 const hr=document.querySelector(".hright");if(!hr)return;
 const mem=document.createElement("div");mem.id="mem";mem.className="memmeter mono";mem.hidden=true;hr.insertBefore(mem,hr.firstChild);
 const stop=document.createElement("button");stop.className="g sm";stop.id="stopb";stop.title="Stop Clipsurge";stop.innerHTML=withIco("stop","Stop",13);
 const rs=document.getElementById("restart");rs.after(stop);
 let last=null,dead=false;
 function fit(){ /* make room for the tabs in steps: model name, hide the AI label, shorten the model, then drop DISK, model, VRAM (RAM last) */
  const nav=document.querySelector("header .nav");if(!nav)return;
  hr.classList.remove("nost","nomem","cmp");
  const items=[...mem.children].filter(c=>c.tagName==="SPAN");items.forEach(c=>{c.style.display="";c.classList.remove("sh")});
  const over=()=>hr.getBoundingClientRect().left<nav.getBoundingClientRect().right+14;
  if(!over())return;hr.classList.add("nost");
  if(!over())return;items.forEach(c=>{if(c.classList.contains("mdl"))c.classList.add("sh")});
  const pr=c=>c.classList.contains("mdl")?2:/^DISK/i.test(c.textContent.trim())?1:/^VRAM/i.test(c.textContent.trim())?3:4;
  for(const c of [...items].sort((a,b)=>pr(a)-pr(b))){if(!over())return;c.style.display="none"}
  if(over())hr.classList.add("nomem");if(over())hr.classList.add("cmp")}
 window.fitHeader=fit;addEventListener("resize",fit);setTimeout(fit,300);
 const gb=n=>n==null?"-":(n>=10?Math.round(n):n.toFixed(1));
 async function tick(){
  if(dead)return;
  try{const m=await jget("/api/memory");last=m;
   try{LDH=(await jget("/api/models/loaded")).items||[]}catch(e){}
   const parts=[];
   if(m.vram_total)parts.push(`<span title="Graphics memory in use">VRAM <b>${gb(m.vram_used)}</b>/${gb(m.vram_total)} GB</span>`);
   if(m.storage!=null)parts.push(`<span title="Space Clipsurge uses on disk (videos, clips, models). Click to open the folder." class="stor" id="stor">DISK <b>${m.storage>=1e11?Math.round(m.storage/1e9):(m.storage/1e9).toFixed(1)}</b> GB</span>`);
   parts.push(`<span title="System memory in use">RAM <b>${gb(m.ram_used)}</b>/${gb(m.ram_total)} GB</span>`);
   if(m.llm.loaded||LDH.length){const raw=(m.llm.name||"").split(/[\\/]/).pop().replace(/\.gguf$/i,"")||"language model",short=raw.replace(/[-_]?(instruct|chat|it)(?=[-_.]|$)/ig,"").replace(/[-_]gguf$/i,""),nm=short.length>22?short.slice(0,21)+"…":short;
    if(m.llm.loaded)parts.push(`<span class="mdl" title="${esc(raw)}${m.llm.ready?"":" (loading)"}"><i class="ml">MODEL </i><b>${esc(nm)}</b>${m.llm.ready?"":" ..."}</span>`)}
   if(LDH.length)parts.push(`<button class="g sm unl" id="unl" aria-haspopup="true" aria-expanded="${LDOPEN}" title="Models in memory right now">${withIco("power","Loaded models",12)} <b>${LDH.length}</b> <span class="car">${LDOPEN?"▴":"▾"}</span></button>`)
   const h=parts.join("");if(mem.dataset.h!==h){mem.dataset.h=h;mem.innerHTML=h;setTimeout(fit,0);const u=document.getElementById("unl");if(u)u.onclick=e=>{e.stopPropagation();ldToggle()};const s=document.getElementById("stor");if(s)s.onclick=()=>post("/api/open-folder",{})}
   mem.hidden=false;if(LDOPEN)ldDraw()}
  catch(e){mem.hidden=true}
  setTimeout(tick,5000)}
 let LDH=[],LDOPEN=false;
 function ldClose(){LDOPEN=false;const p=document.getElementById("ldpop");if(p)p.remove();const u=document.getElementById("unl");if(u){u.setAttribute("aria-expanded","false");const c=u.querySelector(".car");if(c)c.textContent="▾"}}
 function ldToggle(){if(LDOPEN)return ldClose();LDOPEN=true;const u=document.getElementById("unl");if(u){u.setAttribute("aria-expanded","true");const c=u.querySelector(".car");if(c)c.textContent="▴"}ldDraw()}
 function ldDraw(){
  const u=document.getElementById("unl");if(!u){ldClose();return}
  let p=document.getElementById("ldpop");if(!p){p=document.createElement("div");p.id="ldpop";p.setAttribute("role","menu");document.body.appendChild(p)}
  const h=`<div class="ldh">Loaded models</div>`+(LDH.length?LDH.map(m=>`<div class="ldr"><div class="ldn"><b title="${esc(m.name)}">${esc(m.name.length>34?m.name.slice(0,33)+"…":m.name)}</b><span>${esc(m.source)}${m.detail?" · "+esc(m.detail.split(" · ").slice(-2).join(" · ")):""}</span></div>${m.can_offload?`<button class="sm" data-offid="${esc(m.id)}">Offload</button>`:`<span class="chip">In use</span>`}</div>`).join(""):`<div class="ldr mu small">Nothing is loaded.</div>`);
  if(p.dataset.h!==h){p.dataset.h=h;p.innerHTML=h;p.querySelectorAll("[data-offid]").forEach(b=>b.onclick=()=>ldOff(b.dataset.offid,b))}
  const r=u.getBoundingClientRect();p.style.top=(r.bottom+6)+"px";p.style.right=Math.max(8,innerWidth-r.right)+"px"}
 async function ldOff(id,btn){
  const busy=last&&last.busy;
  if(busy&&!await confirmBox("Offload model",`${busy} video${busy>1?"s are":" is"} being processed. Offloading can stop AI rating for it. Offload anyway?`,"Offload"))return;
  if(id.startsWith("ext:")&&!await confirmBox("Offload model","This model is loaded by another app. Offload it now?","Offload"))return;
  if(btn){btn.disabled=true;btn.textContent="Offloading..."}
  const r=await post("/api/models/offload",{id});let d={};try{d=await r.json()}catch(e){}
  if(!r.ok)toast(d.detail||"Could not offload","err");else toast((d.offloaded||[]).length?"Offloaded, memory freed":"Nothing was loaded");
  try{LDH=(await jget("/api/models/loaded")).items||[]}catch(e){}
  if(!LDH.length)ldClose();else ldDraw();tick()}
 document.addEventListener("click",e=>{if(LDOPEN&&!e.target.closest("#ldpop")&&!e.target.closest("#unl"))ldClose()});
 document.addEventListener("keydown",e=>{if(e.key==="Escape"&&LDOPEN){const u=document.getElementById("unl");ldClose();if(u)u.focus()}});
 addEventListener("resize",()=>{if(LDOPEN)ldDraw()});
 async function unload(){
  const u=document.getElementById("unl");if(u)u.disabled=true;
  const busy=last&&last.busy;
  if(busy&&!await confirmBox("Unload model",`${busy} video${busy>1?"s are":" is"} being processed. Unloading the language model can stop AI rating for it. Unload anyway?`,"Unload"))return tick();
  const r=await post("/api/models/unload");if(r.ok)toast("Model unloaded, memory freed");else toast("Could not unload","err");
  tick()}
 stop.onclick=async()=>{
  let st={busy:0};try{st=await jget("/api/status")}catch(e){}
  const m=modal(`<h3>Stop Clipsurge</h3><p class="mu">${st.busy?`<b class="lime">${st.busy}</b> video${st.busy>1?"s are":" is"} being processed. ${st.busy>1?"They":"It"} will pause and can be resumed the next time Clipsurge starts. Finished work is kept.`:"Nothing is being processed right now."}</p>
   <p class="mu small">This closes the service and unloads its models. Start it again with start.bat.</p>
   <div class="mfoot"><button class="g" data-x>Cancel</button><button class="danger" data-go>${withIco("stop","Stop now")}</button></div>`);
  m.box.querySelector("[data-x]").onclick=()=>m.close();
  m.box.querySelector("[data-go]").onclick=async()=>{
   try{await post("/api/stop")}catch(e){}
   dead=true;stopPoll&&stopPoll();m.close();
   document.body.insertAdjacentHTML("beforeend",`<div class="stopped"><div><h2>Clipsurge is stopped</h2><p class="mu">Memory is freed. Run <b>start.bat</b> to start it again, then reload this page.</p><button onclick="location.reload()">Reload</button></div></div>`)}};
 tick()})();
