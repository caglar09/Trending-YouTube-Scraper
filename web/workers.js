"use strict";
(() => {
  const w = {jobs:[], runner:null, enabled:false, editing:null, history:null, loading:false, mutating:false, seq:0};
  const el = id => document.getElementById(id);
  const fmt = v => v==null?"—":date(v);
  function message(text,error=false){const m=el("worker-message");m.textContent=text||"";m.hidden=!text;m.classList.toggle("error",error);}
  function button(text, action, disabled=false, primary=false){const b=node("button",text,"button "+(primary?"primary":"secondary"));b.type="button";b.disabled=disabled;b.addEventListener("click",action);return b;}
  function fields(){const google=el("worker-source").value==="google_trends", daily=el("worker-mode").value==="daily", keyword=!google&&el("worker-kind").value==="keyword";
    el("worker-kind-field").hidden=google;el("worker-category-field").hidden=google;el("worker-query-field").hidden=!keyword;el("worker-query").required=keyword;
    el("worker-interval-field").hidden=daily;el("worker-interval").disabled=daily;el("worker-time-field").hidden=!daily;el("worker-time").required=daily;el("worker-time").disabled=!daily;el("worker-zone-field").hidden=!daily;el("worker-zone").required=daily;}
  function options(){const c=state.config||{};selectOptions("worker-region",c.countries||["US"],x=>x,c.countries?.[0]||"US");selectOptions("worker-category",[...new Set(["0",...Object.keys(labels),...(c.categories||[]),c.search_category||"0"])],x=>labels[x]||"Category "+x,"0");}
  function startForm(job=null){options();w.editing=job?.id||null;el("worker-form-title").textContent=job?"Edit worker":"Create worker";el("worker-form").hidden=false;
    el("worker-name").value=job?.name||"";el("worker-source").value=job?.scope.source||"youtube";el("worker-region").value=job?.scope.region||state.config?.countries?.[0]||"US";
    el("worker-kind").value=job?.scope.kind==="keyword"?"keyword":"chart";el("worker-category").value=job?.scope.category||"0";el("worker-query").value=job?.scope.query||"";
    el("worker-mode").value=job?.schedule.mode||"interval";el("worker-interval").value=job?.schedule.interval_minutes||60;el("worker-time").value=job?.schedule.daily_time||"09:00";el("worker-zone").value=job?.schedule.timezone||"Europe/Istanbul";fields();el("worker-name").focus();}
  function closeForm(){w.editing=null;el("worker-form").hidden=true;}
  function getSpec(){const source=el("worker-source").value,google=source==="google_trends",kind=google?"trending":el("worker-kind").value;
    return {name:el("worker-name").value.trim(),scope:{source,region:el("worker-region").value,kind,category:google?"0":el("worker-category").value,query:kind==="keyword"?el("worker-query").value.trim():""},
      schedule:{mode:el("worker-mode").value,interval_minutes:el("worker-mode").value==="daily"?60:Number(el("worker-interval").value),daily_time:el("worker-mode").value==="daily"?el("worker-time").value:"09:00",timezone:el("worker-mode").value==="daily"?el("worker-zone").value.trim():"Europe/Istanbul"}};}
  async function mutate(path,method,body){if(w.mutating)return false;const token=el("worker-token").value;if(!token){message("Enter your management token.",true);el("worker-token").focus();return false;}
    w.mutating=true;render();message("Saving…");try{await api("/v1/workers"+path,{method,headers:{"X-Refresh-Token":token,"Content-Type":"application/json"},...(body?{body:JSON.stringify(body)}:{})});message("Saved. The runner will pick up queued work.");return true;}catch(e){message(e.message,true);return false;}finally{w.mutating=false;render();}}
  async function action(job,what){if(await mutate("/"+job.id+"/actions/"+what,"POST"))await loadWorkers();}
  async function archive(job){if(!window.confirm("Delete worker "+job.name+"? Its retained execution history will remain in the database."))return;if(await mutate("/"+job.id,"DELETE")){if(w.history===job.id){w.history=null;el("worker-history").hidden=true;}if(w.editing===job.id)closeForm();await loadWorkers();}}
  function schedule(job){const s=job.schedule;return s.mode==="daily"?"Daily "+s.daily_time+" · "+s.timezone:"Every "+s.interval_minutes+" min";}
  function render(){const runner=w.runner, status=el("runner-state");status.textContent=runner?.online?"● Runner online":"● Runner offline";status.classList.toggle("online",!!runner?.online);el("runner-seen").textContent=runner?.last_seen?"Last heartbeat: "+fmt(runner.last_seen):"Start the worker service to execute jobs.";
    const disable=!w.enabled||w.mutating;el("worker-new").disabled=disable;el("worker-save").disabled=disable;
    const list=el("worker-list");if(!w.jobs.length){empty(list,"No workers configured. Create a worker to automate collection.");return;}
    const cards=node("div",null,"worker-cards");for(const job of w.jobs){const card=node("article",null,"worker-card");card.dataset.workerId=job.id;
      const header=node("header"), heading=node("div");heading.append(node("h3",job.name),node("p",[(job.scope.source==="youtube"?"YouTube":"Google Trends"),job.scope.region,job.scope.kind,job.scope.category!=="0"?labels[job.scope.category]||job.scope.category:"",job.scope.query].filter(Boolean).join(" · ")));
      const status=job.active_run_id?"Running":job.queued?"Queued":job.enabled?"Enabled":"Paused";
      header.append(heading,node("span",status,"worker-state"));card.append(header);
      const dl=node("dl");for(const [k,v] of [["Schedule",schedule(job)],["Next scheduled run",fmt(job.next_run_at)],["Updated",fmt(job.updated_at)]]){const d=node("div");d.append(node("dt",k),node("dd",v));dl.append(d);}card.append(dl);
      const actions=node("div",null,"worker-actions");actions.append(button(job.enabled||job.queued?"Pause":"Enable",()=>action(job,job.enabled||job.queued?"pause":"enable"),disable,true),button("Run now",()=>action(job,"run"),disable||!!job.active_run_id||job.queued),button("Edit",()=>startForm(job),disable||!!job.active_run_id||job.queued),button("History",()=>showHistory(job),false),button("Delete",()=>archive(job),disable||!!job.active_run_id));card.append(actions);cards.append(card);}
    list.replaceChildren(cards);}
  async function showHistory(job){w.history=job.id;el("worker-history").hidden=false;el("worker-history-title").textContent=job.name+" · Execution history";await loadHistory(job.id);}
  async function loadHistory(id){try{const rows=await api("/v1/workers/"+id+"/runs");if(w.history!==id||state.tab!=="workers")return;const target=el("worker-history-list");if(!rows.length){empty(target,"No executions yet.");return;}
    target.replaceChildren(table(["Started","Trigger","Status","Finished","Records","Error","Snapshot"],rows.map(row=>[fmt(row.started_at),row.trigger,row.status,fmt(row.finished_at),row.item_count??"—",row.error||"—",row.snapshot_id?button("View snapshot",()=>openSnapshot(row)): "—"])));}catch(e){if(w.history===id)message(e.message,true);}}
  async function openSnapshot(row){const s=row.scope;el("source").value=s.source;el("region").value=s.region;el("kind").value=s.kind==="keyword"?"keyword":"chart";el("category").value=s.category;el("keyword").value=s.query;state.tab="history";syncControls();await load();if(state.tab==="history")await loadSnapshot(row.snapshot_id);}
  async function loadWorkers(){if(state.tab!=="workers"||w.loading||w.mutating)return;const seq=++w.seq;w.loading=true;try{const data=await api("/v1/workers");if(seq!==w.seq||state.tab!=="workers")return;w.jobs=data.workers;w.runner=data.runner;w.enabled=data.management_enabled;render();if(w.history)await loadHistory(w.history);}catch(e){if(state.tab==="workers")message(e.message,true);}finally{w.loading=false;}}
  window.loadWorkers=loadWorkers;
  el("worker-new").addEventListener("click",()=>startForm());el("worker-cancel").addEventListener("click",closeForm);
  el("worker-history-close").addEventListener("click",()=>{w.history=null;el("worker-history").hidden=true;});
  for(const id of ["worker-source","worker-kind","worker-mode"])el(id).addEventListener("change",fields);
  el("worker-form").addEventListener("submit",async e=>{e.preventDefault();const ok=await mutate(w.editing?"/"+w.editing:"",w.editing?"PUT":"POST",getSpec());if(ok){closeForm();await loadWorkers();}});
  setInterval(()=>{if(state.tab==="workers")loadWorkers();},5000);
})();
