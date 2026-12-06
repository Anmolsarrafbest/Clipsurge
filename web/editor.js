/* Copyright (c) 2026 unlimitedera. All Rights Reserved. Clip editor: timing, crop, captions, sound, look. */
let GN={enabled:false,title_caption:false};const loadGN=()=>jget("/api/settings").then(r=>{GN={...GN,...(r.settings.narration||{})}}).catch(()=>{});loadGN();
let GL={shape:"9:16",jumpcut:false,jc_gap:0.45,jc_fillers:true,hook:"off",hook_text:"",emph:false,emoji:false,cap_lang:"",broll:false};
const loadGL=()=>jget("/api/settings").then(r=>{GL={...GL,...(r.settings.look||{})}}).catch(()=>{});loadGL();
const SHAPES=[["9:16","Vertical 9:16","Shorts, TikTok, Reels",9/16],["4:5","Portrait 4:5","Instagram and Facebook feed",4/5],["1:1","Square 1:1","Feeds, X, LinkedIn",1],["16:9","Wide 16:9","YouTube, X, websites",16/9]];
const CAP_LANGS=[["","Same as spoken"],["en","English"],["ar","Arabic"],["es","Spanish"],["fr","French"],["de","German"],["pt","Portuguese"],["it","Italian"],["tr","Turkish"],["ru","Russian"],["hi","Hindi"],["id","Indonesian"],["ja","Japanese"],["ko","Korean"],["zh","Chinese"],["nl","Dutch"],["pl","Polish"],["ur","Urdu"],["fa","Persian"]];
const VOICES=[["","None"],["deep","Deep"],["high","High"],["chipmunk","Chipmunk"],["monster","Monster"],["robot","Robot"],["radio","Radio"],["telephone","Telephone"],["megaphone","Megaphone"],["echo","Echo"],["stadium","Stadium"]];
const LAYOUTS=[["","Project default","Uses the crop chosen for the video"],["auto","Auto","Finds the webcam, else follows the action"],["stack","Webcam + gameplay","Webcam on top, game below"],["game","Gameplay only","Centered vertical slice of the screen"],["fit","Whole screen","Full frame over a blurred copy"],["follow","Follow face","Keeps one face in frame"],["speaker","Cut to speaker","Hard cuts to whoever is talking, no camera movement"],["manual","Manual crop","You place the crop box, optionally pan across the clip"]];

async function openEditor(jid,cid,onSaved){
 loadGN();await loadGL();
 let job;try{job=await jget("/api/jobs/"+jid)}catch(e){toast("Cannot open editor","err");return}
 const clip=job.clips.find(c=>c.id==cid);if(!clip)return;
 const S={jid,cid,job,start:clip.start,end:clip.end,dur:job.info?.duration||clip.end+60,tab:"timing",
  _ls:clip.start,_le:clip.end,ed:JSON.parse(JSON.stringify(clip.edit||{})),words:[],energy:null,rev:clip.rev||0,file:clip.file,sel:null,mTime:null,mWhich:"a"};
 const ed=()=>S.ed;
 const sub=(k)=>(ed()[k]=ed()[k]||{});
 const m=modal(`<div class="ed"><div class="edhead"><div><b>Edit clip</b> <span class="mu">${esc(clip.title||"")}</span></div><button class="g sm" data-close>Close</button></div>
  <div class="edbody"><aside class="edprev"><div class="edvt" role="group" aria-label="What the player shows"><button data-vm="live" title="The original video between your start and end. Updates the moment you change the timing.">Live timing</button><button data-vm="saved" title="The last rendered clip">Saved clip</button></div>
   <div class="phone sm"><video controls loop playsinline preload="metadata"></video><div class="livecap notr" dir="auto" hidden></div><div class="ph hide"><span class="pt"></span><div class="bar"><b></b></div></div></div>
   <div class="small" data-pvtag style="display:none;color:var(--lime)"></div><div class="small" data-livenote style="color:var(--org)"></div><div class="mu small" data-status></div><div class="mu small" data-len></div></aside>
  <section class="edmain"><div class="tabs" role="tablist">${[["timing","Timing"],["crop","Crop"],["captions","Captions"],["sound","Sound"],["look","Look"],["extras","Shape and extras"],["cover","Cover"]].map(([k,t])=>`<button role="tab" data-t="${k}">${t}</button>`).join("")}</div><div class="edpanel" data-panel></div></section></div>
  <div class="mfoot"><button class="g" data-reset>Reset edits</button><span class="grow"></span><button class="g" data-prev title="Render a quick draft with crop, captions and look, to check them before saving (takes a little while). Timing changes show at once in Live timing.">Full preview</button><button class="g" data-save>Save</button><button data-render>Save and render</button></div></div>`,{full:true,sticky:true,onClose:()=>{S.closed=true;try{S.liveStop&&S.liveStop();vid.pause();vid.removeAttribute("src");vid.load()}catch(e){}}});
 const q=s=>m.box.querySelector(s);
 q("[data-close]").onclick=()=>m.close();
 const vid=q("video");
 const ytId=(()=>{const m=String(job.source||"").match(/(?:youtube\.com\/(?:watch\?v=|shorts\/|live\/)|youtu\.be\/)([\w-]{11})/);return m?m[1]:null})();
 let liveKind=job.video?"file":ytId?"yt":null;      // the downloaded file, or YouTube's own player for Save space videos
 let local=null;S.off=0;                            // offline fallback: a fetched piece of the picture, or the sound file
 if(liveKind=="yt"||(!liveKind&&job.light))jget(`/api/jobs/${jid}/local_media`).then(r=>{local=r;
  if(!r.reachable&&(r.sound||r.pieces.length)){liveKind="local";ytReady=null;const h=phone.querySelector(".ytlive");if(h)h.remove();
   if(S.mode=="live")liveShow()}}).catch(()=>{});
 function localSrc(){if(!local)return null;
  const pc=local.pieces.filter(p=>p.a<=S.start+0.5&&p.b>=S.end-0.5).sort((x,y)=>(x.b-x.a)-(y.b-y.a))[0];
  if(pc)return {src:`/files/${jid}/${pc.file}`,off:pc.a,picture:true};
  return local.sound?{src:`/files/${jid}/${local.sound}`,off:0,picture:false}:null}
 const hasSrc=!!liveKind||!!job.light;
 const cap=q(".livecap"),phone=q(".phone");
 let yt=null,ytReady=null,ytTimer=null;
 S.mode=S.file?"saved":(hasSrc?"live":"saved");
 function modeBtns(){m.box.querySelectorAll("[data-vm]").forEach(b=>{b.classList.toggle("on",b.dataset.vm==S.mode);b.setAttribute("aria-pressed",b.dataset.vm==S.mode)});
  const lb=m.box.querySelector("[data-vm=live]");if(lb){lb.disabled=!hasSrc;if(!hasSrc)lb.title="Needs the downloaded video or a YouTube source. Use Full preview instead."}}
 function ytLoad(){if(window.YT&&YT.Player)return Promise.resolve();
  return new Promise(res=>{const prev=window.onYouTubeIframeAPIReady;window.onYouTubeIframeAPIReady=()=>{prev&&prev();res()};
   if(!document.querySelector('script[src*="youtube.com/iframe_api"]')){const s=document.createElement("script");s.src="https://www.youtube.com/iframe_api";document.head.appendChild(s)}})}
 function ytEnsure(){
  if(ytReady)return ytReady;
  const holder=document.createElement("div");holder.className="ytlive";holder.innerHTML='<div></div>';phone.insertBefore(holder,cap);
  ytReady=ytLoad().then(()=>new Promise(res=>{yt=new YT.Player(holder.firstChild,{host:"https://www.youtube-nocookie.com",videoId:ytId,width:"100%",height:"100%",
   playerVars:{start:Math.floor(S.start),controls:1,rel:0,modestbranding:1,playsinline:1},events:{onReady:()=>res(yt)}})}));
  return ytReady}
 const live={
  time:()=>liveKind=="yt"?(yt&&yt.getCurrentTime?yt.getCurrentTime():0):vid.currentTime+S.off,
  seek:async at=>{if(liveKind=="yt"){await ytEnsure();yt.seekTo(at,true)}else vid.currentTime=Math.max(0,at-S.off)},
  play:async()=>{if(liveKind=="yt"){await ytEnsure();yt.playVideo()}else vid.play().catch(()=>{})},
  pause:()=>{if(liveKind=="yt"){yt&&yt.pauseVideo&&yt.pauseVideo()}else vid.pause()}};
 function showYT(on){const h=phone.querySelector(".ytlive");if(h)h.hidden=!on;if(on)vid.classList.add("hide")}
 function setVideo(){if(S.mode=="live")return liveShow();cap.hidden=true;vid.loop=true;showYT(false);if(liveKind=="yt")live.pause();
  if(S.file){vid.src=`/files/${jid}/${S.file}?v=${S.rev}`;vid.classList.remove("hide")}modeBtns()}
 async function liveShow(seekTo){
  if(!hasSrc)return;
  cap.hidden=false;modeBtns();
  const note=q("[data-livenote]");note.textContent="";
  if(liveKind=="yt"){vid.pause();vid.classList.add("hide");await ytEnsure();showYT(true);live.seek(seekTo??S.start);return}
  if(!liveKind){note.textContent="Checking what can play...";return}
  let want=`/files/${jid}/${job.video}`;S.off=0;
  if(liveKind=="local"){const ls=localSrc();if(!ls){note.textContent="Nothing of this part is on this computer, and the video's site cannot be reached.";return}
   want=ls.src;S.off=ls.off;
   note.textContent=ls.picture?"The video's site cannot be reached, so this plays the part already downloaded for the clip.":"The video's site cannot be reached on this network, so only the sound plays. The timing is exact."}
  vid.loop=false;const at=seekTo??S.start;
  if(!vid.src.endsWith(want)){vid.src=want;vid.addEventListener("loadedmetadata",()=>{vid.currentTime=Math.max(0,at-S.off)},{once:true})}
  else vid.currentTime=Math.max(0,at-S.off);
  vid.classList.remove("hide")}
 function tickLive(){                     // keep playback inside start..end and draw the caption line
  if(S.mode!="live"||S.closed)return;
  const t=live.time();if(!t&&t!==0)return;
  if(t>=S.end){live.seek(S.start);if(S.stopAtEnd){live.pause();S.stopAtEnd=false}}
  else if(t<S.start-0.6)live.seek(S.start);
  const ws=(S.words||[]).filter(w=>w.e>=t-0.15&&w.s<=t+1.2).slice(0,6);
  cap.textContent=ws.map(w=>(S.ed.word_edits&&S.ed.word_edits[w.i])||w.w).join(" ")}
 vid.addEventListener("timeupdate",()=>{if(liveKind=="file"||liveKind=="local")tickLive()});
 ytTimer=setInterval(()=>{if(S.closed){clearInterval(ytTimer);return}if(liveKind=="yt")tickLive()},200);
 vid.addEventListener("error",()=>{if(S.mode=="live"&&liveKind=="file"){toast("This video file cannot play in the browser. Use Full preview instead.","err");S.mode="saved";setVideo()}});
 // timing changed: jump to the edge that moved, so the cut can be heard at once
 S.liveSeek=async edge=>{if(!hasSrc||S.closed)return;S.mode="live";q("[data-pvtag]").style.display="none";
  const at=edge=="end"?Math.max(S.start,S.end-3):S.start;await liveShow(at);S.stopAtEnd=edge=="end";live.play()};
 S.liveStop=()=>{try{live.pause();if(yt&&yt.destroy)yt.destroy()}catch(e){}clearInterval(ytTimer)};
 m.box.querySelectorAll("[data-vm]").forEach(b=>b.onclick=async()=>{if(b.disabled)return;S.mode=b.dataset.vm;q("[data-pvtag]").style.display="none";if(S.mode=="live"){await liveShow();live.play()}else setVideo()});
 setVideo();
 const lenInfo=()=>q("[data-len]").textContent=`${fmt(S.start)} to ${fmt(S.end)} · ${(S.end-S.start).toFixed(1)} s`+(((ed().video||{}).speed||1)!=1?` · plays in ${((S.end-S.start)/(ed().video.speed)).toFixed(1)} s`:"");
 lenInfo();

 m.box.querySelectorAll(".tabs button").forEach(b=>b.onclick=()=>{S.tab=b.dataset.t;panel()});
 async function loadWords(){S.words=await jget(`/api/jobs/${jid}/words?start=${Math.max(0,S.start-6)}&end=${S.end+6}`)}
 function sl(label,key,min,max,step,val,unit="",obj){return `<label class="slr"><span>${label}<b data-v="${key}">${val}${unit}</b></span><input type="range" min="${min}" max="${max}" step="${step}" value="${val}" data-k="${key}"></label>`}

 /* ---------------- panels ---------------- */
 async function panel(){
  m.box.querySelectorAll(".tabs button").forEach(b=>{b.classList.toggle("on",b.dataset.t==S.tab);b.setAttribute("aria-selected",b.dataset.t==S.tab)});
  const P=q("[data-panel]");
  if(S.tab=="timing")await timing(P);else if(S.tab=="crop")crop(P);else if(S.tab=="captions")await captions(P);else if(S.tab=="sound")sound(P);else if(S.tab=="extras")extras(P);else if(S.tab=="cover")coverTab(P);else look(P)}
 const lv=k=>(ed().look||{})[k]??GL[k];
 const ratio=()=>(SHAPES.find(s=>s[0]==lv("shape"))||SHAPES[0])[3];

 async function timing(P){
  await loadWords();
  P.innerHTML=`<p class="mu">Drag the green handles or the region on the loudness map. Click a word to cut exactly at it.</p>
   <canvas class="tl" height="120"></canvas>
   <div class="trow"><div class="tcol"><b>Start</b><div class="nud">${[-1,-0.1].map(d=>`<button class="g sm" data-ns="${d}">${d}</button>`).join("")}<input type="number" step="0.1" data-in="start" value="${S.start.toFixed(1)}">${[0.1,1].map(d=>`<button class="g sm" data-ns="${d}">+${d}</button>`).join("")}</div><img class="fr" data-fr="start" alt="Start frame"></div>
   <div class="tcol"><b>End</b><div class="nud">${[-1,-0.1].map(d=>`<button class="g sm" data-ne="${d}">${d}</button>`).join("")}<input type="number" step="0.1" data-in="end" value="${S.end.toFixed(1)}">${[0.1,1].map(d=>`<button class="g sm" data-ne="${d}">+${d}</button>`).join("")}</div><img class="fr" data-fr="end" alt="End frame"></div></div>
   <div class="wordsbar"><b>Words</b><span class="mu small">select a word, then</span><button class="g sm" data-ws disabled>Start here</button><button class="g sm" data-we disabled>End here</button></div>
   <div class="words" data-words></div>`;
  const cv=P.querySelector("canvas");cv.width=cv.clientWidth*devicePixelRatio;cv.style.height="120px";
  const view=()=>({a:Math.max(0,S.start-45),b:Math.min(S.dur,S.end+45)});
  function drawTL(){
   if(S.tab!="timing"||!cv.isConnected)return;
   const c=cv.getContext("2d"),W=cv.width,H=cv.height,{a,b}=view(),x=t=>(t-a)/(b-a)*W;
   c.clearRect(0,0,W,H);c.fillStyle="#0f141b";c.fillRect(0,0,W,H);
   if(S.energy){const n=Math.floor(W/3);for(let i=0;i<n;i++){const t=a+(i+.5)/n*(b-a),v=S.energy[Math.min(S.energy.length-1,Math.floor(t))]||0,h=Math.max(2,v*H*.8);
     c.fillStyle=(t>=S.start&&t<=S.end)?"#c6ff3d":"#3a4558";c.fillRect(i*3,H-h,2,h)}}
   c.fillStyle="rgba(198,255,61,.12)";c.fillRect(x(S.start),0,x(S.end)-x(S.start),H);
   c.fillStyle="#c6ff3d";c.fillRect(x(S.start)-2,0,4,H);c.fillRect(x(S.end)-2,0,4,H);
   c.fillStyle="#7d8798";c.font=`${11*devicePixelRatio}px sans-serif`;
   for(let k=0;k<=4;k++){const t=a+(b-a)*k/4;c.fillText(fmt(t),Math.min(W-40,x(t)+3),12*devicePixelRatio)}}
  S.drawTL=drawTL;drawTL();
  if(!S.energy)jget(`/api/jobs/${jid}/energy`).then(e=>{S.energy=e;drawTL()}).catch(()=>{});
  let drag=null;
  const tOf=e=>{const r=cv.getBoundingClientRect(),{a,b}=view();return a+(e.clientX-r.left)/r.width*(b-a)};
  cv.onpointerdown=e=>{const t=tOf(e),{a,b}=view(),px=(b-a)/cv.clientWidth*10;cv.setPointerCapture(e.pointerId);
   drag=Math.abs(t-S.start)<px?{k:"s"}:Math.abs(t-S.end)<px?{k:"e"}:(t>S.start&&t<S.end)?{k:"m",o:t-S.start}:null};
  cv.onpointermove=e=>{if(!drag)return;const t=Math.round(tOf(e)*10)/10;
   if(drag.k=="s")S.start=Math.max(0,Math.min(t,S.end-3));else if(drag.k=="e")S.end=Math.min(S.dur,Math.max(t,S.start+3));
   else{const L=S.end-S.start;S.start=Math.max(0,Math.min(S.dur-L,Math.round((t-drag.o)*10)/10));S.end=S.start+L}
   sync(false)};
  cv.onpointerup=()=>{drag=null;sync(true)};
  const frames=debounce(()=>{["start","end"].forEach(k=>{const im=P.querySelector(`[data-fr=${k}]`);if(im)im.src=`/api/jobs/${jid}/frame?w=320&t=${S[k].toFixed(1)}`})},350);
  const live=debounce(e=>S.liveSeek&&S.liveSeek(e),220);
  function sync(full){P.querySelector('[data-in=start]').value=S.start.toFixed(1);P.querySelector('[data-in=end]').value=S.end.toFixed(1);lenInfo();drawTL();frames();
   if(S._ls!=null&&(S._ls!==S.start||S._le!==S.end))live(S._le!==S.end&&S._ls===S.start?"end":"start");   // play from the edge that moved
   S._ls=S.start;S._le=S.end;if(full){loadWords().then(words)}}
  P.querySelectorAll("[data-ns]").forEach(b=>b.onclick=()=>{S.start=Math.max(0,Math.min(S.end-3,+(S.start+ +b.dataset.ns).toFixed(1)));sync(true)});
  P.querySelectorAll("[data-ne]").forEach(b=>b.onclick=()=>{S.end=Math.min(S.dur,Math.max(S.start+3,+(S.end+ +b.dataset.ne).toFixed(1)));sync(true)});
  P.querySelector("[data-in=start]").onchange=e=>{S.start=Math.max(0,Math.min(S.end-3,+e.target.value));sync(true)};
  P.querySelector("[data-in=end]").onchange=e=>{S.end=Math.min(S.dur,Math.max(S.start+3,+e.target.value));sync(true)};
  const ws=P.querySelector("[data-ws]"),we=P.querySelector("[data-we]");
  function words(){const box=P.querySelector("[data-words]");if(!box)return;
   box.innerHTML=S.words.map(w=>`<button dir="auto" class="w ${w.s>=S.start-0.05&&w.e<=S.end+0.3?"in":""} ${S.sel==w.i?"sel":""}" data-i="${w.i}" title="${fmt(w.s)}">${esc((ed().word_edits||{})[w.i]??w.w)}</button>`).join("")||'<span class="mu">No speech detected here.</span>';
   box.querySelectorAll(".w").forEach(b=>b.onclick=()=>{S.sel=+b.dataset.i;ws.disabled=we.disabled=false;words()})}
  ws.onclick=()=>{const w=S.words.find(x=>x.i==S.sel);if(w&&w.s<S.end-3){S.start=Math.max(0,+(w.s-0.1).toFixed(1));sync(true)}};
  we.onclick=()=>{const w=S.words.find(x=>x.i==S.sel);if(w&&w.e>S.start+3){S.end=+(w.e+0.2).toFixed(1);sync(true)}};
  words();frames()}

 function crop(P){
  const cur=ed().layout||"";const mn=sub("manual");
  P.innerHTML=`<div class="cards">${LAYOUTS.map(([k,t,d])=>`<label class="card2 ${cur==k?"on":""}"><input type="radio" name="lay" value="${k}" ${cur==k?"checked":""}><b>${t}</b><span class="mu small">${d}</span></label>`).join("")}</div>
   <div data-manual class="${cur=="manual"?"":"hide"}">
    <div class="trow"><label class="slr grow"><span>Zoom<b data-v="zoom">${Math.round((mn.zoom??1)*100)}%</b></span><input type="range" min="30" max="100" step="1" value="${Math.round((mn.zoom??1)*100)}" data-m="zoom"></label>
     <label class="chk"><input type="checkbox" data-pan ${mn.cx2!=null?"checked":""}><span>Pan to a second position</span></label>
     <div class="seg ${mn.cx2!=null?"":"hide"}" data-which><button class="g sm ${S.mWhich=="a"?"on":""}" data-w="a">Start box</button><button class="g sm ${S.mWhich=="b"?"on":""}" data-w="b">End box</button></div></div>
    <div class="stage"><img data-img alt="Source frame"><div class="cbox a"><span>start</span></div><div class="cbox b hide"><span>end</span></div></div>
    <label class="slr"><span>Frame time<b data-v="mt">${fmt(S.mTime??((S.start+S.end)/2))}</b></span><input type="range" min="${S.start}" max="${S.end}" step="0.5" value="${S.mTime??((S.start+S.end)/2)}" data-mt></label>
    <p class="mu small">Drag the box over the picture. The clip shows what is inside the box.</p></div>`;
  P.querySelectorAll("[name=lay]").forEach(r=>r.onchange=()=>{ed().layout=r.value||undefined;if(!r.value)delete ed().layout;crop(P)});
  if(cur!="manual")return;
  const img=P.querySelector("[data-img]"),A=P.querySelector(".cbox.a"),B=P.querySelector(".cbox.b");
  const loadImg=()=>{S.mTime=+P.querySelector("[data-mt]").value;img.src=`/api/jobs/${jid}/frame?w=960&t=${S.mTime.toFixed(1)}`};
  P.querySelector("[data-mt]").oninput=e=>{P.querySelector('[data-v=mt]').textContent=fmt(+e.target.value)};
  P.querySelector("[data-mt]").onchange=loadImg;
  function place(){
   const iw=img.clientWidth,ih=img.clientHeight;if(!iw)return;const z=mn.zoom??1;let h=z*ih,w=h*ratio();if(w>iw){w=iw;h=w/ratio()}
   const set=(el,cx,cy)=>{el.style.height=h+"px";el.style.width=w+"px";el.style.left=Math.min(iw-w,Math.max(0,cx*iw-w/2))+"px";el.style.top=Math.min(ih-h,Math.max(0,cy*ih-h/2))+"px"};
   set(A,mn.cx??0.5,mn.cy??0.5);const pan=mn.cx2!=null;B.classList.toggle("hide",!pan);if(pan)set(B,mn.cx2,mn.cy??0.5);
   A.classList.toggle("act",!pan||S.mWhich=="a");B.classList.toggle("act",pan&&S.mWhich=="b")}
  img.onload=place;if(!img.src)loadImg();else place();
  const dragBox=(el,key)=>{el.onpointerdown=e=>{el.setPointerCapture(e.pointerId);const iw=img.clientWidth,ih=img.clientHeight,z=mn.zoom??1;
    const mv=ev=>{const r=img.getBoundingClientRect();mn[key]=Math.min(1,Math.max(0,(ev.clientX-r.left)/iw));if(z<1)mn.cy=Math.min(1,Math.max(0,(ev.clientY-r.top)/ih));place()};
    el.onpointermove=mv;el.onpointerup=()=>{el.onpointermove=null}}};
  dragBox(A,"cx");dragBox(B,"cx2");
  P.querySelector("[data-m=zoom]").oninput=e=>{mn.zoom=e.target.value/100;P.querySelector('[data-v=zoom]').textContent=e.target.value+"%";place()};
  P.querySelector("[data-pan]").onchange=e=>{if(e.target.checked){mn.cx2=Math.min(1,(mn.cx??0.5)+0.25);S.mWhich="b"}else{delete mn.cx2;S.mWhich="a"}crop(P)};
  P.querySelectorAll("[data-w]").forEach(b=>b.onclick=()=>{S.mWhich=b.dataset.w;crop(P)});
  mn.cx=mn.cx??0.5;mn.cy=mn.cy??0.5;mn.zoom=mn.zoom??1}

 async function captions(P){
  await loadWords();const c=sub("captions");const edits=ed().word_edits||{};
  if(!S.fonts){S.fonts=[];jget("/api/themes/fonts").then(r=>{S.fonts=r.fonts;const dl=P.querySelector("#edFonts");if(dl)dl.innerHTML=S.fonts.map(f=>`<option value="${esc(f)}">`).join("")}).catch(()=>{})}
  if(!S.allThemes){try{S.allThemes=(await jget("/api/themes")).themes}catch(e){S.allThemes=[]}}
  const curStyle=c.style||(S.job.settings||{}).captions||"pop";
  const th=S.allThemes.find(x=>x.id==String(curStyle).replace("theme:",""))||S.allThemes.find(x=>x.id=="pop")||{};
  P.innerHTML=`<div class="two">
   <label>Style or theme<select data-c="style">${capOpts([["","Project default"]],"No captions").map(([k,t])=>`<option value="${k}" ${(c.style||"")==k?"selected":""}>${esc(t)}</option>`).join("")}</select></label>
   <label>Position<select data-c="pos">${[["bottom","Bottom"],["middle","Middle"],["top","Top"]].map(([k,t])=>`<option value="${k}" ${(c.pos||"bottom")==k?"selected":""}>${t}</option>`).join("")}</select></label>
   ${sl("Size","size",40,140,2,c.size||84)}${sl("Words per line","per",1,6,1,c.per||3)}
   <label>Highlight color<input type="color" data-c="hi" value="${c.hi||th.hi||"#c6ff3d"}"></label>
   <label>Text color<input type="color" data-c="text" value="${c.text||th.text||"#ffffff"}"></label>
   <label>Outline color<input type="color" data-c="outline" value="${c.outline||th.outline||"#000000"}"></label>
   <label>Stand-out word color<input type="color" data-c="emph_color" value="${c.emph_color||th.emph_color||"#ffd700"}"></label>
   <label>Font<input type="text" data-c="font" list="edFonts" value="${esc(c.font||th.font||"")}" placeholder="${esc(th.font||"Arial")}"><datalist id="edFonts">${(S.fonts||[]).map(f=>`<option value="${esc(f)}">`).join("")}</datalist></label>
   <label class="chk"><input type="checkbox" data-c="box" ${(c.box??th.box)?"checked":""}><span>Dark box behind the words</span></label>
   <div class="row" style="gap:8px;justify-content:flex-start;align-items:center;grid-column:1/-1"><button class="g sm" data-savetheme>Save this look as a theme</button>
    ${String(c.style||"").startsWith("theme:")?`<button class="g sm" data-updtheme>Update theme "${esc(th.name||"")}"</button>`:""}<span class="mu small">Reuse it on other clips and as a project's default.</span>
    ${["text","outline","emph_color","font","box","hi"].some(k=>c[k]!=null&&c[k]!=="")?`<button class="g sm" data-clrcol>Use the theme's colors</button>`:""}</div>
   <label>Bad language<select data-cs>${[["","Follow the setting above"],["on","Hide curse words"],["off","Show as spoken"]].map(([k,t])=>`<option value="${k}" ${(ed().censor||"")==k?"selected":""}>${t}</option>`).join("")}</select></label>
   <label class="chk"><input type="checkbox" data-c="upper" ${c.upper===false?"":"checked"}><span>ALL CAPS</span></label>
   <label class="chk"><input type="checkbox" data-c="emph" ${(c.emph??GL.emph)?"checked":""}><span>Make key words stand out <small class="mu">(one bigger yellow word per line, like numbers and strong words)</small></span></label>
   <label class="chk"><input type="checkbox" data-c="emoji" ${(c.emoji??GL.emoji)?"checked":""}><span>Add emoji <small class="mu">(a matching emoji pops up above some lines, a few per clip)</small></span></label>
   <label>Caption language<select data-c="cap_lang">${CAP_LANGS.map(([k,t])=>`<option value="${k}" ${(c.cap_lang??GL.cap_lang??"")==k?"selected":""}>${t}</option>`).join("")}</select><small class="mu">Translating needs a connected AI model. Each sentence is translated whole and shown while it is spoken.</small></label></div>
   <div class="capprev"><div class="capmock ${c.pos||"bottom"}" style="font-size:${Math.round((c.size||th.size||84)/5)}px;font-family:'${esc(c.font||th.font||"Arial")}';color:${c.text||th.text||"#fff"};-webkit-text-stroke:${Math.min(3,((c.box??th.box)?0:(th.outline_w||4))/3)}px ${c.outline||th.outline||"#000"};${(c.box??th.box)?"background:rgba(0,0,0,.6);padding:2px 8px;":""}"><span>${(c.upper===false?"this is":"THIS IS")}</span> <b style="color:${c.hi||th.hi||"#c6ff3d"}">${c.upper===false?"your caption":"YOUR CAPTION"}</b></div></div>
   <div class="wordsbar"><b>Fix wording</b><span class="mu small">edit any misheard word</span></div>
   <div class="words edit">${S.words.filter(w=>w.s>=S.start-0.05&&w.e<=S.end+0.3).map(w=>`<input dir="auto" data-wi="${w.i}" value="${esc(edits[w.i]??w.w)}" size="${Math.max(3,(edits[w.i]??w.w).length)}" aria-label="word at ${fmt(w.s)}">`).join("")||'<span class="mu">No speech in this clip.</span>'}</div>`;
  P.querySelectorAll("[data-cs]").forEach(el=>el.onchange=()=>{if(el.value)ed().censor=el.value;else delete ed().censor});
  const look=()=>{const o={base:String(curStyle).startsWith("theme:")?(th.base||"pop"):(th.base||curStyle)};
   for(const k of ["font","text","hi","outline","emph_color"]){const v=c[k]??th[k];if(v)o[k]=v}
   o.box=!!(c.box??th.box);o.outline_w=th.outline_w;o.size=c.size||th.size;return o};
  const ts=P.querySelector("[data-savetheme]");if(ts)ts.onclick=async()=>{
   const name=await promptBox("Save as theme","Name of the theme","My theme");if(!name)return;
   const r=await post("/api/themes",{...look(),name});if(!r.ok){toast((await r.json().catch(()=>({}))).detail||"Could not save the theme","err");return}
   const nt=await r.json();await loadThemes();S.allThemes=null;
   for(const k of ["font","text","hi","outline","emph_color","box"])delete c[k];c.style="theme:"+nt.id;toast(`Theme "${name}" saved and used on this clip`);captions(P)};
  const tu=P.querySelector("[data-updtheme]");if(tu)tu.onclick=async()=>{
   const r=await api("/api/themes/"+th.id,{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({...look(),name:th.name})});
   if(!r.ok){toast((await r.json().catch(()=>({}))).detail||"Could not update","err");return}
   for(const k of ["font","text","hi","outline","emph_color","box"])delete c[k];await loadThemes();S.allThemes=null;toast("Theme updated. Re-render other clips to see it there.");captions(P)};
  const cc=P.querySelector("[data-clrcol]");if(cc)cc.onclick=()=>{for(const k of ["font","text","hi","outline","emph_color","box"])delete c[k];captions(P)};
  P.querySelectorAll("[data-c]").forEach(el=>el.onchange=()=>{const k=el.dataset.c;let v=el.type=="checkbox"?el.checked:el.value;if(k=="style"&&!v){delete c.style}else c[k]=v;captions(P)});
  P.querySelectorAll("[data-k=size],[data-k=per]").forEach(el=>el.oninput=()=>{c[el.dataset.k]=+el.value;P.querySelector(`[data-v=${el.dataset.k}]`).textContent=el.value});
  P.querySelectorAll("[data-k=size],[data-k=per]").forEach(el=>el.onchange=()=>captions(P));
  P.querySelectorAll("[data-wi]").forEach(el=>el.onchange=()=>{const i=el.dataset.wi,o=S.words.find(w=>w.i==i);ed().word_edits=ed().word_edits||{};
   if(el.value.trim()&&el.value.trim()!==o.w)ed().word_edits[i]=el.value.trim();else delete ed().word_edits[i];el.size=Math.max(3,el.value.length)})}

 function sound(P){
  const a=sub("audio"),nr=sub("narration"),clipTitle=S.job.clips.find(c=>c.id==S.cid)?.title||"",jn=S.job.settings?.narration||{};
  const nOn=nr.on??jn.on??GN.enabled,nCap=nr.title_caption??jn.title_caption??GN.title_caption;
  P.innerHTML=`<div class="two">
   ${sl("Volume","gain",-12,12,1,a.gain||0," dB")}
   <div class="chks"><label class="chk"><input type="checkbox" data-a="denoise" ${a.denoise?"checked":""}><span>Reduce background noise</span></label>
    <label class="chk"><input type="checkbox" data-a="leveler" ${a.leveler?"checked":""}><span>Even out the voice</span></label>
    <label class="chk"><input type="checkbox" data-a="mute" ${a.mute?"checked":""}><span>Mute the original sound</span></label>
    <label class="chk"><input type="checkbox" data-a="normalize" ${a.normalize===false?"":"checked"}><span>Auto loudness balance <small class="mu">(turn off to keep your volume exactly)</small></span></label></div>
   ${sl("Bass","bass",-10,10,1,a.bass||0," dB")}${sl("Treble","treble",-10,10,1,a.treble||0," dB")}</div>
   <b>Voice effect</b><div class="chips">${VOICES.map(([k,t])=>`<button class="chip2 ${(a.voice||"")==k?"on":""}" data-voice="${k}">${t}</button>`).join("")}</div>
   <b>Title narration</b><div class="two"><label class="chk"><input type="checkbox" data-nar="on" ${nOn?"checked":""}><span>Read a title at the start <small class="mu">(the original sound lowers while it talks)</small></span></label>
    <label>Words to read <input type="text" dir="auto" data-nar="text" value="${esc(nr.text??clipTitle)}" ${nOn?"":"disabled"}></label>
    <label class="chk"><input type="checkbox" data-nar="title_caption" ${nCap?"checked":""}><span>Show the title on screen while it is read</span></label></div>
   <p class="mu small">Unset choices follow this video's narration, then Settings.</p>
   <b>Background music</b><div class="trow"><button class="g" data-music>${a.music?"Change file":"Choose a music file"}</button><span class="mu small grow">${a.music?esc(a.music.split("/").pop()):"None"}</span>${a.music?'<button class="g sm" data-nomusic>Remove</button>':""}</div>
   ${a.music?`<div class="two">${sl("Music volume","music_vol",5,100,5,Math.round((a.music_vol??0.25)*100),"%")}<label class="chk"><input type="checkbox" data-a="duck" ${a.duck===false?"":"checked"}><span>Lower the music when someone speaks</span></label></div>`:""}`;
  P.querySelectorAll("[data-a]").forEach(el=>el.onchange=()=>{a[el.dataset.a]=el.checked;lenInfo()});
  P.querySelectorAll("[data-nar]").forEach(el=>el.onchange=()=>{const k=el.dataset.nar;nr[k]=el.type=="checkbox"?el.checked:el.value;if(k=="on")sound(P)});
  P.querySelectorAll("[data-k]").forEach(el=>{el.oninput=()=>{const k=el.dataset.k;a[k]=k=="music_vol"?el.value/100:+el.value;P.querySelector(`[data-v=${k}]`).textContent=el.value+(k=="music_vol"?"%":" dB")}});
  P.querySelectorAll("[data-voice]").forEach(b=>b.onclick=()=>{a.voice=b.dataset.voice||undefined;if(!b.dataset.voice)delete a.voice;sound(P)});
  P.querySelector("[data-music]").onclick=async()=>{const r=await pickFiles({kind:"audio",multi:false,title:"Choose background music",okLabel:"Use"});if(r&&r[0]){a.music=r[0];sound(P)}};
  const nm=P.querySelector("[data-nomusic]");if(nm)nm.onclick=()=>{delete a.music;sound(P)}}

 function extras(P){
  const L=(ed().look=ed().look||{});const sh=lv("shape"),hk=lv("hook");
  P.innerHTML=`<b>Shape</b><div class="cards">${SHAPES.map(([k,t,d])=>`<label class="card2 ${sh==k?"on":""}"><input type="radio" name="shape" value="${k}" ${sh==k?"checked":""}><b>${t}</b><span class="mu small">${d}</span></label>`).join("")}</div>
   <p class="mu small">Wide clips always show the whole picture. Cut to speaker works for vertical clips only; other shapes follow the face instead.</p>
   <b>Jump cuts</b><div class="two"><label class="chk"><input type="checkbox" data-l="jumpcut" ${lv("jumpcut")?"checked":""}><span>Cut out pauses <small class="mu">(shorter, faster clip; the timing tab still sets where it starts and ends)</small></span></label>
    <label class="chk"><input type="checkbox" data-l="jc_fillers" ${lv("jc_fillers")?"checked":""} ${lv("jumpcut")?"":"disabled"}><span>Also cut filler words <small class="mu">(um, uh, erm)</small></span></label>
    ${sl("Longest pause kept","jc_gap",0.2,1.5,0.05,lv("jc_gap")," s")}</div>
   <b>Hook</b><p class="mu small">Big headline over the first seconds, so people keep watching. Hidden when the narrated title is shown.</p>
   <div class="two"><label>Hook<select data-l="hook">${[["off","None"],["auto","Written by the AI from the clip"],["text","My own words"]].map(([k,t])=>`<option value="${k}" ${hk==k?"selected":""}>${t}</option>`).join("")}</select></label>
    <label>Hook words<input type="text" dir="auto" data-l="hook_text" maxlength="70" value="${esc(lv("hook_text")||"")}" placeholder="He did not see this coming" ${hk=="text"?"":"disabled"}></label></div>
   ${hk=="auto"&&S.job.clips.find(c=>c.id==S.cid)?.hook?`<p class="mu small">Last hook: "${esc(S.job.clips.find(c=>c.id==S.cid).hook)}"</p>`:""}
   <b>B-roll</b><label class="chk"><input type="checkbox" data-l="broll" ${lv("broll")?"checked":""}><span>Add B-roll <small class="mu">(the AI picks up to 3 things that are said and shows a short matching video over them, from your folder or Pexels; set the source in Settings, Clipping, Clip style)</small></span></label>
   <div class="trow" style="margin-top:14px"><button class="g" data-allsave>Use these for every clip in this video</button><button class="g" data-allrender>Use for every clip and re-render all</button></div>
   <p class="mu small">Shape, jump cuts, hook, B-roll and the caption extras (style, key words, emoji, language) are copied. Timing and crop stay per clip. New videos follow Settings.</p>`;
  P.querySelectorAll("[name=shape]").forEach(r=>r.onchange=()=>{L.shape=r.value;extras(P)});
  P.querySelectorAll("[data-l]").forEach(el=>el.onchange=()=>{const k=el.dataset.l;L[k]=el.type=="checkbox"?el.checked:el.value;if(k=="jumpcut"||k=="hook")extras(P)});
  P.querySelectorAll("[data-k=jc_gap]").forEach(el=>el.oninput=()=>{L.jc_gap=+el.value;P.querySelector("[data-v=jc_gap]").textContent=el.value+" s"});
  const all=async(render)=>{const c=ed().captions||{},ids=S.job.clips.map(x=>x.id);
   const cap={};for(const k of ["style","emph","emoji","cap_lang"])if(c[k]!==undefined)cap[k]=c[k];
   if(!await save(false))return;
   const r=await post(`/api/jobs/${jid}/batch`,{ids,action:"look",look:ed().look||{},captions:cap,render});
   const j=await r.json();if(!r.ok){toast(j.detail||"Could not apply","err");return}
   toast(render?`Re-rendering ${j.done} clips`:`Saved for ${ids.length} clips. Re-render them to see it.`);onSaved&&onSaved()};
  P.querySelector("[data-allsave]").onclick=()=>all(false);
  P.querySelector("[data-allrender]").onclick=async()=>{if(await confirmBox("Re-render every clip","Apply these choices to every clip in this video and render them all again? Hand-edited timing and crop are kept.","Re-render all"))all(true)}}

 function coverTab(P){
  const cl=S.job.clips.find(c=>c.id==S.cid)||{},cv=cl.cover||{};S.cv=S.cv||{t:cv.t??null,text:cv.text??"",pos:cv.pos||"top",style:cv.style||"lime",url:cv.file?`/files/${jid}/${cv.file}?v=${Date.now()}`:""};
  const C=S.cv,mid=(S.start+S.end)/2;
  P.innerHTML=`<p class="mu small">A cover picture for the clip: a frame cropped to the clip's shape, with a big title. Use it as the thumbnail or TikTok cover. It is saved next to the clip and included in zip downloads.</p>
   <div class="covwrap"><div class="covprev">${C.url?`<img src="${C.url}" alt="Cover preview">`:`<div class="mu small">No cover yet</div>`}</div>
   <div class="covform"><label class="slr"><span>Frame<b data-v="ct">${C.t!=null?fmt(C.t):"best"}</b></span><input type="range" min="${S.start}" max="${S.end}" step="0.25" value="${C.t??mid}" data-ct></label>
    <img class="fr" data-cfr alt="Frame" src="/api/jobs/${jid}/frame?w=320&t=${(C.t??mid).toFixed(1)}">
    <label>Title on the cover<input type="text" dir="auto" maxlength="90" data-ctext value="${esc(C.text)}" placeholder="Empty = the hook, else the start of the clip title"></label>
    <div class="two"><label>Position<select data-cpos>${[["top","Top"],["middle","Middle"],["bottom","Bottom"]].map(([k,t])=>`<option value="${k}" ${C.pos==k?"selected":""}>${t}</option>`).join("")}</select></label>
    <label>Look<select data-cstyle>${[["lime","Black on a lime block"],["white","White with an outline"],["none","No text"]].map(([k,t])=>`<option value="${k}" ${C.style==k?"selected":""}>${t}</option>`).join("")}</select></label></div>
    <div class="trow"><button class="g" data-cbest>Pick the best frame</button><button data-cmake>Make cover</button>${C.url?`<a class="btn g" href="${C.url}" download="cover.jpg">Download</a>`:""}</div></div></div>`;
  const rng=P.querySelector("[data-ct]");
  rng.oninput=()=>{C.t=+rng.value;P.querySelector("[data-v=ct]").textContent=fmt(C.t)};
  rng.onchange=()=>{P.querySelector("[data-cfr]").src=`/api/jobs/${jid}/frame?w=320&t=${C.t.toFixed(1)}`};
  P.querySelector("[data-ctext]").oninput=e=>C.text=e.target.value;
  P.querySelector("[data-cpos]").onchange=e=>C.pos=e.target.value;P.querySelector("[data-cstyle]").onchange=e=>C.style=e.target.value;
  const go=async(best)=>{const b=P.querySelectorAll("[data-cbest],[data-cmake]");b.forEach(x=>x.disabled=true);
   const r=await post(`/api/jobs/${jid}/clips/${cid}/cover`,{t:best?null:C.t,text:C.text.trim()||null,pos:C.pos,style:C.style});const j=await r.json();
   b.forEach(x=>x.disabled=false);if(!r.ok){toast(j.detail||"Could not make the cover","err");return}
   C.t=j.t;C.url=j.url+"?v="+Date.now();cl.cover={file:j.file,t:j.t};coverTab(P);toast("Cover saved")};
  P.querySelector("[data-cbest]").onclick=()=>go(true);P.querySelector("[data-cmake]").onclick=()=>go(false)}

 function look(P){
  const v=sub("video");
  P.innerHTML=`<div class="two">${sl("Speed","speed",0.5,2,0.05,v.speed||1,"x")}${sl("Fade in","fade_in",0,3,0.1,v.fade_in||0," s")}${sl("Fade out","fade_out",0,3,0.1,v.fade_out||0," s")}
   ${sl("Brightness","brightness",-0.3,0.3,0.02,v.brightness||0,"")}${sl("Contrast","contrast",0.6,1.6,0.05,v.contrast||1,"")}${sl("Saturation","saturation",0,2,0.05,v.saturation||1,"")}</div>
   <p class="mu small">Speed changes the sound too, and the clip gets shorter or longer.</p>`;
  P.querySelectorAll("[data-k]").forEach(el=>el.oninput=()=>{v[el.dataset.k]=+el.value;P.querySelector(`[data-v=${el.dataset.k}]`).textContent=el.value+({speed:"x",fade_in:" s",fade_out:" s"}[el.dataset.k]||"");lenInfo()})}

 /* ---------------- save / render ---------------- */
 function payload(){
  const e=JSON.parse(JSON.stringify(S.ed));
  for(const k of ["captions","audio","video","manual","narration","look"]){if(e[k]&&!Object.keys(e[k]).length)delete e[k]}
  if(e.layout!="manual")delete e.manual;
  return {start:S.start,end:S.end,edit:e}}
 async function save(render){
  const r=await post(`/api/jobs/${jid}/clips/${cid}?render=${render}`,payload());
  if(!r.ok){toast((await r.json()).detail||"Could not save","err");return false}
  onSaved&&onSaved();return true}
 const pvtag=q("[data-pvtag]");
 function showSaved(){pvtag.style.display="none";S.mode="saved";setVideo()}
 q("[data-prev]").onclick=async()=>{
  const btn=q("[data-prev]");btn.disabled=true;const old=btn.textContent;btn.textContent="Making preview…";
  const ph=q(".ph"),bar=ph.querySelector("b"),pt=ph.querySelector(".pt");
  const r=await post(`/api/jobs/${jid}/clips/${cid}/preview`,payload());
  if(!r.ok){toast((await r.json().catch(()=>({}))).detail||"Could not make a preview","err");btn.disabled=false;btn.textContent=old;return}
  ph.classList.remove("hide");vid.pause();vid.classList.add("hide");
  for(;;){await new Promise(res=>setTimeout(res,700));if(S.closed||!document.body.contains(m.box))return;
   const p=await jget(`/api/jobs/${jid}/clips/${cid}/preview`);const pc=Math.round((p.f||0)*100);
   pt.textContent=`Preview ${pc}%`+(p.note&&p.state=="running"?` · ${p.note}`:"");bar.style.width=pc+"%";
   if(p.state=="done"){ph.classList.add("hide");S.mode="draft";cap.hidden=true;vid.loop=true;modeBtns();showYT(false);live.pause();vid.src=`/files/${jid}/${p.file}?t=${Date.now()}`;vid.classList.remove("hide");vid.play().catch(()=>{});
    pvtag.innerHTML=`Preview of your changes (not saved, draft quality) · <a href="#" data-back>show saved clip</a>`;pvtag.style.display="";
    pvtag.querySelector("[data-back]").onclick=e=>{e.preventDefault();showSaved()};break}
   if(p.state=="error"){ph.classList.add("hide");vid.classList.remove("hide");toast(p.error||"Preview failed","err");break}}
  btn.disabled=false;btn.textContent=old};
 q("[data-save]").onclick=async()=>{if(await save(false))toast("Saved")};
 q("[data-reset]").onclick=async()=>{if(await confirmBox("Reset edits","Remove all edits from this clip and go back to the project's automatic look?","Reset")){S.ed={};S.start=clip.start;S.end=clip.end;lenInfo();panel()}};
 q("[data-render]").onclick=async()=>{
  const btn=q("[data-render]");btn.disabled=true;if(!await save(true)){btn.disabled=false;return}
  const ph=q(".ph"),bar=ph.querySelector("b"),pt=ph.querySelector(".pt");ph.classList.remove("hide");vid.classList.add("hide");
  for(;;){await new Promise(r=>setTimeout(r,900));if(S.closed){toast("Rendering continues. See the activity button.");break}
   const j=await jget("/api/jobs/"+jid),c=j.clips.find(x=>x.id==cid);
   const p=Math.round(((j.cprog||{})[cid]?.f||0)*100);pt.textContent=c.status=="rendering"?`Rendering ${p}%`:"Waiting in queue";bar.style.width=p+"%";
   if(c.status=="done"){S.file=c.file;S.rev=c.rev;ph.classList.add("hide");pvtag.style.display="none";S.mode="saved";setVideo();if(!S.closed)vid.play().catch(()=>{});toast("Clip rendered");break}
   if(c.status=="error"){ph.classList.add("hide");vid.classList.remove("hide");toast("Render failed. See the log on the video page.","err");break}}
  btn.disabled=false;onSaved&&onSaved()};
 panel()}

function debounce(f,ms){let t;return(...a)=>{clearTimeout(t);t=setTimeout(()=>f(...a),ms)}}
