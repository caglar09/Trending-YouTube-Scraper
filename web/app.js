"use strict";
const $ = id => document.getElementById(id);
const state = {tab:"latest", config:null, scopes:[], rows:[], snapshot:null, history:[], offset:null,
  generation:0, busy:false, liveBusy:false, liveResult:null, liveKey:null};
const number = v => v == null ? "—" : new Intl.NumberFormat().format(v);
const date = v => {if(v == null || v === "")return "—";const d=new Date(typeof v==="number"?v*1000:v);return Number.isNaN(d.getTime())?"—":d.toLocaleString();};
const labels = {"0":"All categories","1":"Film & Animation","2":"Autos & Vehicles","10":"Music","15":"Pets & Animals","17":"Sports","19":"Travel & Events","20":"Gaming","22":"People & Blogs","23":"Comedy","24":"Entertainment","25":"News & Politics","26":"Howto & Style","27":"Education","28":"Science & Technology","29":"Nonprofits & Activism"};
const descriptions={latest:["Latest trends","Explore the latest successful snapshot saved by your collection engine.","DATABASE"],live:["Live discovery","Query a provider now, then save the response to the shared database.","ON DEMAND"],history:["Snapshot archive","Browse previously collected results without consuming provider quota.","DATABASE"],runs:["Collection runs","Inspect scheduled and on-demand collection attempts, errors and request counts.","OPERATIONS"],workers:["Workers","Configure automated trend collection, schedules and execution history.","AUTOMATION"]};
function node(tag, text, cls){const e=document.createElement(tag);if(text!=null)e.textContent=String(text);if(cls)e.className=cls;return e;}
function showMessage(text, error=false){$("message").textContent=text||"";$("message").hidden=!text;$("message").classList.toggle("error",error);}
async function api(path, options={}){
  const res=await fetch("/api"+path,{cache:"no-store",...options});
  if(!res.ok){let msg="HTTP "+res.status;try{const data=await res.json();if(typeof data.detail==="string")msg=data.detail;else if(Array.isArray(data.detail))msg=data.detail.map(x=>x.msg).join("; ");}catch{}throw new Error(msg);}
  return res.json();
}
function scope(){
  const source=$("source").value;
  return {source,region:$("region").value,kind:source==="youtube"?$("kind").value:"trending",
    category:source==="youtube"?$("category").value:"0",query:source==="youtube"&&$("kind").value==="keyword"?$("keyword").value.trim():""};
}
function valid(s){return s.kind!=="keyword"||s.query.length>0;}
const key=s=>JSON.stringify(s);
const params=s=>new URLSearchParams(s).toString();
function selectOptions(id, values, label, fallback){
  const control=$(id), prev=control.value;
  control.replaceChildren(...values.map(v=>{const e=node("option",label(v));e.value=v;return e;}));
  control.value=values.includes(prev)?prev:values.includes(fallback)?fallback:values[0];
}
function updateOptions(){
  const c=state.config||{}, all=state.scopes;
  const regions=[...new Set([...(c.countries||[]),...all.map(s=>s.region)])];
  if(!regions.length)regions.push("US"); 
  selectOptions("region",regions,v=>{try{return v+" · "+new Intl.DisplayNames(["en"],{type:"region"}).of(v);}catch{return v;}},"US");
  const categories=[...new Set(["0",...Object.keys(labels),...(c.categories||[]),...(c.search_category?[c.search_category]:[]),...all.filter(s=>s.source==="youtube").map(s=>s.category)])];
  selectOptions("category",categories,v=>(labels[v]||"Category "+v),"0");
  $("keywords").replaceChildren(...[...new Set([...(c.keywords||[]),...all.filter(s=>s.query).map(s=>s.query)])].map(v=>{const e=node("option");e.value=v;return e;}));
}
function syncControls(){
  const s=scope(), runs=state.tab==="runs", live=state.tab==="live", history=state.tab==="history", workers=state.tab==="workers";
  $("workers-panel").hidden=!workers;$("results").hidden=workers;
  $("filters").hidden=runs||workers;$("metrics").hidden=runs||workers;$("live-panel").hidden=!live;$("archive-panel").hidden=!history;
  $("kind-field").hidden=s.source!=="youtube";$("category-field").hidden=s.source!=="youtube";$("keyword-field").hidden=s.kind!=="keyword";
  const d=descriptions[state.tab];$("heading").textContent=d[0];$("intro").textContent=d[1];$("mode").textContent=d[2];
  document.querySelectorAll("[data-tab]").forEach(b=>{const yes=b.dataset.tab===state.tab;b.classList.toggle("active",yes);b.setAttribute("aria-pressed",String(yes));});
  const c=state.config;
  const canRefresh=!!c?.refresh_enabled&&c.countries.includes(s.region)&&(s.source==="youtube"?c.youtube_enabled:c.google_enabled)&&valid(s);
  $("live-fetch").disabled=!canRefresh||state.liveBusy;
  $("live-help").textContent=!c?.refresh_enabled?"Live refresh disabled. Configure DASHBOARD_REFRESH_TOKEN on the server.":!canRefresh?"Choose a configured country, enabled provider and valid keyword.":"Token is kept in this page only. YouTube API key never enters the browser.";
  $("reload").textContent=live?"Reload saved data":runs?"Reload runs":workers?"Reload workers":"Reload saved data";
  $("reload").disabled=state.busy||state.liveBusy;
}
function empty(container,text){container.replaceChildren(node("div",text,"empty"));}
function table(headers,rows){
  const wrap=node("div",null,"table-wrap"), t=node("table",null,"data-table"), head=node("thead"), tr=node("tr");
  headers.forEach(x=>{const th=node("th",x);th.scope="col";tr.append(th);});head.append(tr);t.append(head);
  const body=node("tbody");rows.forEach(cells=>{const row=node("tr");cells.forEach(c=>{const td=node("td");if(c instanceof Node)td.append(c);else td.textContent=c??"—";row.append(td);});body.append(row);});t.append(body);wrap.append(t);return wrap;
}
function metric(){
  const s=state.snapshot, source=s?.scope?.source||scope().source;
  $("total").textContent=s?number(s.items.length):"—";$("collected").textContent=date(s?.collected_at);
  const age=s?Math.max(0,Math.floor((Date.now()/1000-s.collected_at)/60)):null;
  $("age").textContent=age==null?"No snapshot selected":age<60?age+" min ago":Math.floor(age/60)+" h ago";
  $("provider").textContent=source==="youtube"?"YouTube":"Google Trends";
  $("source-note").textContent=source==="youtube"?"Provider response order":"Google web search trends";
}
function safeVideo(v){
  const info=node("div",null,"video-info");
  try{const url=new URL(v.thumbnail_url);if(url.protocol==="https:"&&["i.ytimg.com","img.youtube.com"].includes(url.hostname)){const image=node("img",null,"thumb");image.src=url.href;image.alt="";image.loading="lazy";image.referrerPolicy="no-referrer";info.append(image);}}catch{}
  const body=node("div");const title=node(/^[\w-]{11}$/.test(v.video_id||"")?"a":"span",v.title||v.video_id||"Untitled","keyword-title");
  if(title.tagName==="A"){title.href="https://www.youtube.com/watch?v="+encodeURIComponent(v.video_id);title.target="_blank";title.rel="noopener noreferrer";}
  body.append(title,node("span",v.channel_title||"Unknown channel","sub"),node("span",date(v.published_at),"sub"));info.append(body);return info;
}
function renderResults(){
  const container=$("result-list"), q=$("search").value.toLowerCase().trim();
  if(state.tab==="runs"){
    $("results-heading").textContent="Collection history";$("result-note").textContent="Failed attempts remain visible; previous successful snapshots are not overwritten.";
    const rows=state.rows.filter(r=>JSON.stringify(r).toLowerCase().includes(q));
    if(!rows.length)return empty(container,"No matching collection runs.");
    container.replaceChildren(table(["Started","Status","Finished","List requests","Search requests","Errors"],rows.map(r=>[date(r.started_at),node("span",r.status,"status "+r.status),date(r.finished_at),number(r.request_counts?.list),number(r.request_counts?.search),node("div",(r.errors||[]).map(e=>[e.source,e.region,e.error].filter(Boolean).join(" · ")).join(" | ")||"—","details")])));return;
  }
  const source=state.snapshot?.scope.source||scope().source, isYT=source==="youtube";
  $("results-heading").textContent=isYT?"Videos":"Trending searches";
  $("result-note").textContent=isYT?"Original YouTube Data API metadata. Missing counts are unavailable, not zero.":"Google Trends Trending Now RSS · approximate traffic as reported by Google.";
  metric();
  if(!state.snapshot)return empty(container,state.tab==="live"?"Fetch live data or reload the latest saved snapshot.":"No saved snapshot for this scope. Run the collector or use Live discovery.");
  const rows=state.snapshot.items.filter(r=>(isYT?[r.title,r.channel_title,r.video_id,...(r.tags||[])]:[r.keyword]).join(" ").toLowerCase().includes(q));
  if(!rows.length)return empty(container,q?"No matching records.":"This successful snapshot contains no records.");
  const n=v=>node("span",number(v),"num");
  container.replaceChildren(isYT?table(["Position","Video","Category","Views","Likes","Comments","Subscribers"],rows.map(v=>[n(v.provider_position),safeVideo(v),labels[v.category_id]||v.category_id||"—",n(v.view_count),n(v.like_count),n(v.comment_count),n(v.channel?.subscriber_count)])):table(["Position","Search term","Approx. traffic","Published"],rows.map(v=>[n(v.provider_position),node("strong",v.keyword),v.approx_traffic||"—",date(v.published_at)])));
}
function renderArchive(){
  const list=$("archive-list");
  if(!state.history.length)empty(list,"No stored snapshots for this scope.");
  else list.replaceChildren(...state.history.map(s=>{
    const b=node("button",null,"snapshot"+(state.snapshot?.id===s.id?" selected":""));b.type="button";b.setAttribute("aria-pressed",String(state.snapshot?.id===s.id));
    b.append(node("span",date(s.collected_at)),node("small",number(s.item_count)+" records"));b.addEventListener("click",()=>loadSnapshot(s.id));return b;
  }));
  $("older").hidden=state.offset==null;$("older").disabled=state.busy;
}
async function loadSnapshot(id){
  const seq=++state.generation;state.busy=true;syncControls();showMessage("Loading snapshot…");
  try{const snap=await api("/v1/dashboard/snapshots/"+encodeURIComponent(id));if(seq!==state.generation)return;state.snapshot=snap;renderArchive();renderResults();showMessage("");}
  catch(e){if(seq===state.generation){state.snapshot=null;renderArchive();renderResults();showMessage(e.message,true);}}
  finally{if(seq===state.generation){state.busy=false;syncControls();renderArchive();}}
}
async function load({older=false,forceSaved=false}={}){
  if(state.tab==="workers"){++state.generation;state.busy=false;syncControls();showMessage("");return window.loadWorkers?.();}
  const seq=++state.generation, s=scope(), tab=state.tab;
  state.busy=true;syncControls();showMessage("Loading saved data…");
  if(!older){state.snapshot=null;state.history=[];state.offset=null;state.rows=[];renderResults();renderArchive();}
  try{
    if(tab==="runs"){const rows=await api("/v1/runs?limit=100");if(seq!==state.generation)return;state.rows=rows;}
    else if(!valid(s)){showMessage("Enter a keyword to select a scope.");return;}
    else if(tab==="live"&&!forceSaved&&state.liveKey===key(s)&&state.liveResult){state.snapshot=state.liveResult;showMessage("Live response saved to the database.");}
    else {
      const offset=older?state.offset:0;
      const data=await api("/v1/dashboard/snapshots?"+params({...s,limit:tab==="history"?30:1,offset:offset||0}));
      if(seq!==state.generation)return;
      state.history=older?[...state.history,...data.items]:data.items;state.offset=data.next_offset;
      if(!older&&data.items.length){const snap=await api("/v1/dashboard/snapshots/"+data.items[0].id);if(seq!==state.generation)return;state.snapshot=snap;}
      showMessage(tab==="live"&&state.snapshot?"Showing saved data, not a new provider request.":"");
    }
    if(tab==="runs")showMessage("");
    renderArchive();renderResults();
  }catch(e){if(seq===state.generation){showMessage(e.message,true);renderArchive();renderResults();}}
  finally{if(seq===state.generation){state.busy=false;syncControls();renderArchive();}}
}
async function live(){
  const s=scope(), token=$("token").value;
  if(!token){showMessage("Enter your dashboard refresh token.",true);return;}
  const seq=++state.generation;
  state.liveBusy=true;state.busy=false;state.snapshot=null;renderResults();syncControls();showMessage("Fetching from provider and saving snapshot…");
  try{
    const snap=await api("/v1/dashboard/refresh",{method:"POST",headers:{"Content-Type":"application/json","X-Refresh-Token":token},body:JSON.stringify(s)});
    state.liveResult=snap;state.liveKey=key(s);
    if(seq===state.generation&&state.tab==="live"){state.snapshot=snap;renderResults();showMessage("Fresh provider response saved to the shared database.");}
  }catch(e){if(seq===state.generation)showMessage("Live request failed: "+e.message,true);}
  finally{state.liveBusy=false;syncControls();}
}
let keywordTimer;
for(const id of ["source","region","kind","category"]){$(id).addEventListener("change",()=>{if(id==="kind"&&$("kind").value==="keyword"&&state.config?.search_category)$("category").value=state.config.search_category;syncControls();load();});}
$("keyword").addEventListener("input",()=>{clearTimeout(keywordTimer);++state.generation;state.busy=false;state.snapshot=null;state.history=[];state.offset=null;renderResults();renderArchive();syncControls();keywordTimer=setTimeout(()=>load(),350);});
$("search").addEventListener("input",renderResults);
$("reload").addEventListener("click",()=>state.config?load({forceSaved:true}):boot());
$("older").addEventListener("click",()=>load({older:true}));
$("live-fetch").addEventListener("click",live);
document.querySelectorAll("[data-tab]").forEach(b=>b.addEventListener("click",()=>{clearTimeout(keywordTimer);state.tab=b.dataset.tab;$("search").value="";syncControls();load();}));
async function boot(){
  try{
    const [health, config, scopes]=await Promise.all([api("/health"),api("/v1/dashboard/config"),api("/v1/scopes")]);
    const first=!state.config;state.config=config;state.scopes=scopes;$("connection").classList.remove("off");$("connection").textContent=health.status==="ok"?"● Database connected":"Database unavailable";
    $("retention").textContent="Retention: "+config.retention_days+" days.";updateOptions();if(first&&config.countries.length)$("region").value=config.countries[0];syncControls();await load();
  }catch(e){$("connection").textContent="● Connection failed";$("connection").classList.add("off");showMessage("API unavailable: "+e.message,true);renderResults();}
}
boot();
