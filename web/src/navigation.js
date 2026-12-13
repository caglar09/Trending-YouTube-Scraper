// Browser URLs are the source of truth for route and shareable filter state.
import {defaultScope,normalizeScope} from './api.js';

export const routePaths=Object.freeze({
 global:'/',country:'/country',topics:'/topics',videos:'/videos',channels:'/channels',
 research:'/research',niche:'/niche-research',watchlist:'/watchlist',usage:'/usage',latest:'/overview',
 live:'/live',history:'/history',workers:'/workers',runs:'/runs',logs:'/logs',mcp:'/mcp-integration'
});
const byPath=new Map(Object.entries(routePaths).map(([id,path])=>[path,id]));
const scopeRoutes=new Set(['latest','live','history']);
const intelRoutes=new Set(['global','country','topics','videos','channels','research','watchlist','usage']);
const region=v=>/^[a-z]{2}$/i.test(v||'')?v.toUpperCase():undefined;
const category=v=>/^[0-9]{1,4}$/.test(v||'')?v:undefined;
const uuid=v=>/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v||'')?v:undefined;
const channel=v=>/^UC[A-Za-z0-9_-]{22}$/.test(v||'')?v:undefined;
const choice=(v,values)=>values.includes(v)?v:undefined;
const bounded=(v,max)=>typeof v==='string'?v.slice(0,max):undefined;
const offset=v=>/^\d{1,7}$/.test(String(v??''))&&Number(v)<=1000000?Number(v):undefined;
const isRoute=id=>Object.hasOwn(routePaths,id);
function readScope(q){
 const source=choice(q.get('source'),['youtube','google_trends'])||defaultScope.source;
 const kind=source==='google_trends'?'trending':choice(q.get('kind'),['chart','keyword'])||'chart';
 return normalizeScope({source,kind,region:region(q.get('region'))||defaultScope.region,
  category:category(q.get('category'))||'0',query:bounded(q.get('query'),500)||''});
}
function readSelection(tab,q){
 const common={region:region(q.get('region'))};
 if(tab==='global'||tab==='country'||tab==='videos')return {...common,category:category(q.get('category'))};
 if(tab==='channels')return {...common,category:category(q.get('category')),channel:channel(q.get('channel')),channelTitle:bounded(q.get('channelTitle'),150),offset:offset(q.get('offset'))};
 if(tab==='research')return {...common,source:choice(q.get('source'),['youtube','google_trends']),keyword:bounded(q.get('query'),200),days:choice(q.get('days'),['1','7','14','29']),offset:offset(q.get('offset'))};
 if(tab==='topics')return {topicRegion:region(q.get('region')),age:choice(q.get('age'),['24','48','72','168']),newOnly:q.get('new')==='1'};
 return {};
}
export function routeHref(tab,{scope=defaultScope,snapshot,selection={}}={}){
 if(!isRoute(tab))return '/';
 const q=new URLSearchParams();
 const put=(k,v)=>{if(v!==undefined&&v!==null&&v!==''&&v!==false&&v!==0)q.set(k,String(v))};
 if(scopeRoutes.has(tab)){
  const s=normalizeScope(scope);
  if(s.source!==defaultScope.source)put('source',s.source);
  if(s.region!==defaultScope.region)put('region',s.region);
  if(s.kind==='keyword')put('kind',s.kind);
  if(s.category!=='0')put('category',s.category);
  if(s.kind==='keyword')put('query',s.query);
  if(tab==='history')put('snapshot',uuid(snapshot));
 }else if(intelRoutes.has(tab)){
  if(tab==='topics'){
   put('region',region(selection.topicRegion));if(selection.age!=='48')put('age',choice(selection.age,['24','48','72','168']));if(selection.newOnly)put('new','1');
  }else if(['global','country','videos','channels','research'].includes(tab)){
   if(selection.region!=='TR')put('region',region(selection.region));
   if(['country','videos','channels'].includes(tab)&&selection.category!=='0')put('category',category(selection.category));
   if(tab==='channels'){put('channel',channel(selection.channel));if(channel(selection.channel))put('channelTitle',bounded(selection.channelTitle,150));put('offset',offset(selection.offset))}
   if(tab==='research'){if(selection.source!=='google_trends')put('source',choice(selection.source,['youtube','google_trends']));put('query',bounded(selection.keyword,200));if(selection.days!=='7')put('days',choice(selection.days,['1','7','14','29']));put('offset',offset(selection.offset))}
  }
 }
 const query=q.toString();
 return routePaths[tab]+(query?'?'+query:'');
}
export function readNavigation(location){
 const pathname=location.pathname.replace(/\/+$/,'')||'/';
 const hash=location.hash.slice(1);
 // Migrate only the old root-level #tab links, not arbitrary fragments.
 const legacy=pathname==='/'&&isRoute(hash)?hash:null;
 const tab=legacy||(pathname==='/global'?'global':pathname==='/latest'?'latest':byPath.get(pathname))||'not-found';
 const q=new URLSearchParams(location.search);
 const scope=scopeRoutes.has(tab)?readScope(q):null;
 const snapshot=tab==='history'?uuid(q.get('snapshot'))||null:null;
 const selection=intelRoutes.has(tab)?readSelection(tab,q):{};
 const canonical=tab==='not-found'?null:routeHref(tab,{scope:scope||defaultScope,snapshot,selection});
 return {tab,scope,snapshot,selection,canonical};
}
export function currentNavigation(){
 const value=readNavigation(window.location);
 const current=window.location.pathname+window.location.search+window.location.hash;
 if(value.canonical!==null&&value.canonical!==current){
  window.history.replaceState(window.history.state,'',value.canonical);
 }
 return value;
}
export function isPlainClick(event){
 return !event.defaultPrevented&&event.button===0&&!event.metaKey&&!event.ctrlKey&&!event.shiftKey&&!event.altKey;
}
