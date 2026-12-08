export async function api(path, options = {}) {
  const res = await fetch('/api' + path, { cache: 'no-store', credentials:'same-origin', ...options, headers:{...options.headers,'X-Requested-With':'TrendObservatory'} });
  if (!res.ok) {
    let message = 'HTTP ' + res.status;
    try { const data = await res.json(); if (typeof data.detail === 'string') message = data.detail; else if (Array.isArray(data.detail)) message = data.detail.map(x => x.msg).join('; '); } catch {}
    if(res.status===401 && !path.startsWith('/v1/auth/')) window.dispatchEvent(new Event('session-expired'));
    const error=new Error(message);error.status=res.status;throw error;
  }
  return res.json();
}
export const params = data => new URLSearchParams(data).toString();
export const number = v => v == null ? '—' : new Intl.NumberFormat().format(v);
export const formatDate = v => { if (v == null || v === '') return '—'; const d = new Date(typeof v === 'number' ? v * 1000 : v); return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString(); };
export const categories = { '0':'All categories','1':'Film & Animation','2':'Autos & Vehicles','10':'Music','15':'Pets & Animals','17':'Sports','19':'Travel & Events','20':'Gaming','22':'People & Blogs','23':'Comedy','24':'Entertainment','25':'News & Politics','26':'Howto & Style','27':'Education','28':'Science & Technology','29':'Nonprofits & Activism' };
export const sourceLabel = source => source === 'youtube' ? 'YouTube Data API' : 'Google Trends';
export const defaultScope = {source:'youtube',region:'TR',kind:'chart',category:'0',query:''};
export const normalizeScope = scope => scope.source === 'google_trends' ? {...scope,kind:'trending',category:'0',query:''} : {...scope,kind:scope.kind === 'keyword'?'keyword':'chart',query:scope.kind === 'keyword'?scope.query.trim():''};
export const validScope = scope => scope.kind !== 'keyword' || !!scope.query.trim();
export const scopeKey = scope => JSON.stringify(normalizeScope(scope));
export const categoryOptions = (config, scopes=[]) => [...new Set(['0',...Object.keys(categories),...(config?.categories||[]),config?.search_category||'0',...scopes.filter(s=>s.source==='youtube').map(s=>s.category)])];
export const countryLabel = code => {try{return code+' · '+new Intl.DisplayNames(['en'],{type:'region'}).of(code)}catch{return code}};
