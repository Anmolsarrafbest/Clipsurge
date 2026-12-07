// Copyright (c) 2026 unlimitedera. All Rights Reserved.
// Interface language. English is written in the code; other languages come from /i18n/<code>.json:
//   {"exact": {"English text": "translation"}, "patterns": [["Add videos to {0}", "Añade videos a {0}"], ...]}
// Text is swapped as the page draws (a watcher on the page), so every screen is covered without changing how it is built.
// What you made yourself (titles, transcripts, captions, chat) is never translated: anything inside .notr, [data-notr],
// the chat log, inputs and editable text is left alone.
(function(){
  const LANGS={en:"English",es:"Español",pt:"Português",ar:"العربية",hi:"हिन्दी"};
  window.UI_LANGS=LANGS;
  let lang=null;
  try{lang=localStorage.getItem("ct_lang")}catch(e){}
  if(!lang){                                                   // a new browser: use the language saved in Settings
    try{const x=new XMLHttpRequest();x.open("GET","/api/settings",false);x.send();const J=JSON.parse(x.responseText)||{};lang=((J.settings||J).ui||{}).language||"en"}catch(e){lang="en"}
    try{localStorage.setItem("ct_lang",lang)}catch(e){}
  }
  if(!LANGS[lang])lang="en";
  document.documentElement.lang=lang;
  if(lang==="ar")document.documentElement.dir="rtl";            // Arabic reads right to left: the whole layout mirrors
  window.uiLang=()=>lang;
  window.setUiLang=async l=>{
    try{localStorage.setItem("ct_lang",l)}catch(e){}
    try{await fetch("/api/settings",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({ui:{language:l}})})}catch(e){}
    location.reload();
  };
  window.t=s=>s;
  if(lang==="en")return;
  let EX={},PATS=[];
  try{
    const x=new XMLHttpRequest();x.open("GET","/i18n/"+lang+".json",false);x.send();
    const D=JSON.parse(x.responseText);EX=D.exact||{};
    const esc=s=>s.replace(/[.*+?^$()|[\]\\]/g,"\\$&");
    PATS=(D.patterns||[]).filter(p=>p[2]||p[0].replace(/\{\d\}/g,"").replace(/[^A-Za-z]/g,"").length>=6)
      .sort((x,y)=>y[0].length-x[0].length).map(([a,b])=>{const order=[];const re=new RegExp("^"+esc(a).replace(/\\?\{(\d)\\?\}/g,(_,i)=>{order.push(+i);return "(.+?)"})+"$");return [re,b,order]});
  }catch(e){return}
  const norm=s=>s.replace(/\s+/g," ").trim();
  // Text this translator wrote is never translated again. Without this, a redraw can run a loose pattern over its own
  // output: "{0} moment{1}" turned Spanish "momento" into "momentoooo..." one letter per redraw.
  const DONE=new Set(Object.values(EX).map(norm));
  function tr(s){
    const k=norm(s);if(!k||k.length>600||DONE.has(k))return null;
    let r=null;
    if(Object.prototype.hasOwnProperty.call(EX,k))r=EX[k];
    else for(const [re,to,order] of PATS){const m=k.match(re);if(m){const v={};order.forEach((i,n)=>v[i]=m[n+1]);r=to.replace(/\{(\d)\}/g,(_,i)=>v[i]!=null?v[i]:"");break}}
    if(r!=null){if(DONE.size>20000)DONE.clear();DONE.add(norm(r))}
    return r;
  }
  window.t=s=>tr(s)||s;
  const SKIP=new Set(["SCRIPT","STYLE","TEXTAREA","CODE","PRE","NOSCRIPT"]);
  function skipped(el){
    for(let e=el;e&&e.nodeType===1;e=e.parentElement){
      if(SKIP.has(e.tagName)||e.isContentEditable||e.classList.contains("notr")||e.hasAttribute("data-notr")||e.id==="askLog")return true;
    }
    return false;
  }
  const ATTRS=["placeholder","title","aria-label"];
  function doText(n){
    const v=n.nodeValue;if(!v||!/[A-Za-z]/.test(v)||!n.parentElement||skipped(n.parentElement))return;
    const r=tr(v);if(r==null||r===norm(v))return;
    const lead=v.match(/^\s*/)[0],tail=v.match(/\s*$/)[0];n.nodeValue=lead+r+tail;
  }
  function doAttrs(el){
    if(skipped(el))return;
    for(const a of ATTRS){const v=el.getAttribute&&el.getAttribute(a);if(v&&/[A-Za-z]/.test(v)){const r=tr(v);if(r!=null&&r!==v)el.setAttribute(a,r)}}
    if(el.tagName==="INPUT"&&(el.type==="button"||el.type==="submit")&&el.value){const r=tr(el.value);if(r)el.value=r}
  }
  function walk(root){
    if(!root)return;
    if(root.nodeType===3){doText(root);return}
    if(root.nodeType!==1)return;
    doAttrs(root);
    const w=document.createTreeWalker(root,NodeFilter.SHOW_TEXT|NodeFilter.SHOW_ELEMENT);let n;
    while((n=w.nextNode())){if(n.nodeType===3)doText(n);else doAttrs(n)}
  }
  new MutationObserver(ms=>{for(const m of ms){
    if(m.type==="childList")m.addedNodes.forEach(walk);
    else if(m.type==="characterData")doText(m.target);
    else if(m.type==="attributes")doAttrs(m.target);
  }}).observe(document.documentElement,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:ATTRS});
  document.addEventListener("DOMContentLoaded",()=>walk(document.body));
  const oc=window.confirm.bind(window),oa=window.alert.bind(window),op=window.prompt.bind(window);
  window.confirm=m=>oc(window.t(String(m)));window.alert=m=>oa(window.t(String(m)));window.prompt=(m,d)=>op(window.t(String(m)),d);
  const ot=document.title;if(ot)document.title=window.t(ot);
})();
