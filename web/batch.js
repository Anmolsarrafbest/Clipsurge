/* Copyright (c) 2026 unlimitedera. All Rights Reserved. Batch actions on the video page: select clips, then keep, render, restyle, download or delete them together. */
const btSel=new Set();
function btReset(){btSel.clear();btBar()}
function btToggle(id,on){if(on)btSel.add(id);else btSel.delete(id);btBar()}
function btIds(){return [...document.querySelectorAll("#grid .clip")].map(el=>+el.id.replace("clip",""))}
function btAll(){btIds().forEach(id=>btSel.add(id));document.querySelectorAll("#grid [data-bsel]").forEach(i=>i.checked=true);btBar()}
function btClear(){btSel.clear();document.querySelectorAll("#grid [data-bsel]").forEach(i=>i.checked=false);btBar()}
function btBar(){
 const b=document.getElementById("bbar");if(!b)return;const n=btSel.size,all=btIds().length;
 b.innerHTML=!all?"":`<div class="bbar ${n?"on":""}"><b>${n?`${n} of ${all} selected`:"Tick clips to work on several at once"}</b>
  <button class="g sm" onclick="btAll()">Select all</button>${n?`<button class="g sm" onclick="btClear()">Clear</button><span class="grow"></span>
  <button class="sm" onclick="btDo('keep')">Keep</button><button class="g sm" onclick="btDo('unkeep')">Don't keep</button>
  <button class="g sm" onclick="btDo('render')">${withIco("refresh","Re-render",12)}</button><button class="g sm" onclick="btStyle()">${withIco("sliders","Restyle",12)}</button>
  <button class="g sm" onclick="btZip()">${withIco("download","Download zip",12)}</button><button class="g sm danger" onclick="btDel()">${withIco("trash","Delete",12)}</button>`:""}</div>`}
async function btDo(action,extra={}){
 const r=await post(`/api/jobs/${cur}/batch`,{ids:[...btSel],action,...extra});const j=await r.json().catch(()=>({}));
 if(!r.ok){toast(j.detail||"Could not do that","err");return false}
 const word={keep:"Kept",unkeep:"Marked not kept",render:"Re-rendering",delete:"Deleted",look:extra.render?"Restyled and re-rendering":"Restyled"}[action];
 toast(`${word} ${j.done} of ${j.of} clips`+(action=="render"&&j.done<j.of?" (clips you don't keep or that are busy are skipped)":""));
 if(action=="delete")btClear();return true}
async function btDel(){if(await confirmBox("Delete clips",`Delete ${btSel.size} clips? Their video files are removed too.`,"Delete"))btDo("delete")}
async function btZip(){
 toast("Preparing the zip…");const r=await fetch(`/api/jobs/${cur}/zip?ids=${[...btSel].join(",")}`);
 if(!r.ok){const j=await r.json().catch(()=>({}));toast(j.detail||"Could not make the zip","err");return}
 const t=((document.getElementById("jt")||{}).textContent||"").replace(/[^\w\- ]+/g,"").trim().slice(0,40);const name=(t||"Clipsurge")+" clips.zip";
 const a=document.createElement("a");a.href=URL.createObjectURL(await r.blob());a.download=name;document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},2000)}
function btStyle(){
 const keep=[["","Keep as it is"]],sel=(id,list)=>`<select id="${id}">${list.map(([k,t])=>`<option value="${k}">${t}</option>`).join("")}</select>`;
 const onoff=[...keep,["1","On"],["0","Off"]];
 const m=modal(`<h3>Restyle ${btSel.size} clips</h3><p class="mu small">Only what you change is applied. Timing and crop stay per clip.</p>
  <div class="two"><label>Shape${sel("bt_shape",[...keep,["9:16","Vertical 9:16"],["4:5","Portrait 4:5"],["1:1","Square 1:1"],["16:9","Wide 16:9"]])}</label>
  <label>Caption style${sel("bt_style",[...keep,["pop","Pop"],["bold","Bold"],["neon","Neon glow"],["box","Words on a box"],["clean","Clean"],["fire","Fire"],["off","No captions"]])}</label>
  <label>Key words stand out${sel("bt_emph",onoff)}</label><label>Emoji${sel("bt_emoji",onoff)}</label>
  <label>Caption language${sel("bt_lang",[...keep,["same","Same as spoken"],["en","English"],["ar","Arabic"],["es","Spanish"],["fr","French"],["de","German"],["pt","Portuguese"],["tr","Turkish"],["hi","Hindi"]])}</label>
  <label>Hook${sel("bt_hook",[...keep,["off","None"],["auto","Written by the AI"]])}</label>
  <label>Jump cuts${sel("bt_jump",onoff)}</label><label>B-roll${sel("bt_broll",onoff)}</label></div>
  <label class="chk" style="margin-top:10px"><input type="checkbox" id="bt_render" checked><span>Re-render them now</span></label>
  <div class="mfoot"><button class="g" data-x>Cancel</button><span class="grow"></span><button data-go>Apply</button></div>`);
 const v=id=>m.box.querySelector("#"+id).value,b=x=>x==""?undefined:x=="1";
 m.box.querySelector("[data-x]").onclick=()=>m.close();
 m.box.querySelector("[data-go]").onclick=async()=>{
  const look={},cap={};
  if(v("bt_shape"))look.shape=v("bt_shape");if(v("bt_hook"))look.hook=v("bt_hook");if(b(v("bt_jump"))!==undefined)look.jumpcut=b(v("bt_jump"));if(b(v("bt_broll"))!==undefined)look.broll=b(v("bt_broll"));
  if(v("bt_style"))cap.style=v("bt_style");if(b(v("bt_emph"))!==undefined)cap.emph=b(v("bt_emph"));if(b(v("bt_emoji"))!==undefined)cap.emoji=b(v("bt_emoji"));if(v("bt_lang"))cap.cap_lang=v("bt_lang")=="same"?"":v("bt_lang");
  if(!Object.keys(look).length&&!Object.keys(cap).length){toast("Nothing changed","err");return}
  if(await btDo("look",{look,captions:cap,render:m.box.querySelector("#bt_render").checked}))m.close()}}
