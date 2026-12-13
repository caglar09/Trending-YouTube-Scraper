import React,{useEffect,useState} from 'react';
import {Alert,Box,Button,Chip,Dialog,DialogActions,DialogContent,DialogTitle,MenuItem,Stack,Table,TableBody,TableCell,TableContainer,TableHead,TableRow,TextField,Typography} from '@mui/material';
import {api,params} from './api';
import {Panel,SectionTitle,Busy,Empty} from './ui';

const initial={source:'',outcome:'',days:'7',text:'',actor_id:'',correlation_id:''};
const sources={worker:'Worker',mcp:'MCP',api:'Dashboard API',provider:'Provider HTTP'};
const colors={success:'success',error:'error',blocked:'warning',info:'default'};
const time=v=>new Date(v).toLocaleString();
const fmt=v=>v==null?'—':v+' ms';
function Select({label,value,options,onChange}){
 return <TextField select size="small" label={label} value={value} onChange={e=>onChange(e.target.value)} fullWidth>{options.map(([v,l])=><MenuItem key={v} value={v}>{l}</MenuItem>)}</TextField>
}
export default function ActivityLogs({revision}){
 const [draft,setDraft]=useState(initial),[filters,setFilters]=useState(initial),[cursors,setCursors]=useState(['']),[data,setData]=useState(null),[error,setError]=useState(''),[loading,setLoading]=useState(true),[selected,setSelected]=useState(null),[refresh,setRefresh]=useState(0);
 const before=cursors.at(-1);
 const change=(key,value)=>setDraft(s=>({...s,[key]:value}));
 function apply(next){setDraft(next);setFilters(next);setCursors(['']);setSelected(null);setRefresh(v=>v+1)}
 useEffect(()=>{
  const controller=new AbortController();
  setLoading(true);setError('');
  const q=Object.fromEntries(Object.entries({...filters,limit:50,before}).filter(([,v])=>v!==''));
  api('/v1/logs?'+params(q),{signal:controller.signal}).then(x=>{if(!controller.signal.aborted)setData(x)}).catch(e=>{if(!controller.signal.aborted){setError(e.message);setData(null)}}).finally(()=>{if(!controller.signal.aborted)setLoading(false)});
  return()=>controller.abort();
 },[filters,before,refresh,revision]);
 return <Stack gap={2.5}>
 <Alert severity="info">Rolling 7-day retention. MCP actors are authenticated token names, not verified human identities. Free-text inputs, credentials, raw headers and response bodies are excluded.</Alert>
 <Panel><SectionTitle title="Filter activity" subtitle="Find a request or follow all events with the same correlation ID."/>
 <Box component="form" onSubmit={e=>{e.preventDefault();apply(draft)}}><Stack gap={2}>
 <Box sx={{display:'grid',gridTemplateColumns:{xs:'1fr',sm:'repeat(3,minmax(0,1fr))'},gap:2}}>
 <Select label="Source" value={draft.source} onChange={v=>change('source',v)} options={ [['','All sources'],...Object.entries(sources)] }/>
 <Select label="Outcome" value={draft.outcome} onChange={v=>change('outcome',v)} options={ [['','All outcomes'],['success','Success'],['error','Error'],['blocked','Blocked'],['info','Info']] }/>
 <Select label="Time range" value={draft.days} onChange={v=>change('days',v)} options={ [['1','Last 24 hours'],['3','Last 3 days'],['7','Last 7 days']] }/>
 <TextField size="small" label="Operation or actor name" value={draft.text} onChange={e=>change('text',e.target.value)} slotProps={{htmlInput:{maxLength:100}}}/>
 <TextField size="small" label="Actor ID" value={draft.actor_id} onChange={e=>change('actor_id',e.target.value)} slotProps={{htmlInput:{maxLength:100}}}/>
 <TextField size="small" label="Correlation ID" value={draft.correlation_id} onChange={e=>change('correlation_id',e.target.value)} slotProps={{htmlInput:{maxLength:36}}}/>
 </Box><Stack direction="row" gap={1} flexWrap="wrap"><Button type="submit" variant="contained">Apply filters</Button><Button onClick={()=>apply(initial)}>Clear filters</Button><Button onClick={()=>{setCursors(['']);setRefresh(v=>v+1)}}>Refresh logs</Button></Stack></Stack></Box></Panel>
 <Panel><SectionTitle title="Activity events" subtitle="Newest first. Up to 50 events per page."/>
 {error&&<Alert severity="error">{error}</Alert>}{loading?<Busy/>:!data?.items?.length?<Empty text="No matching activity logs."/>:<>
 <TableContainer><Table size="small" aria-label="Activity events"><TableHead><TableRow>{['Time','Source','Operation','Actor','Outcome','HTTP','Duration','Details'].map(x=><TableCell key={x}>{x}</TableCell>)}</TableRow></TableHead><TableBody>{data.items.map(row=><TableRow key={row.id}><TableCell sx={{whiteSpace:'nowrap'}}>{time(row.created_at)}</TableCell><TableCell>{sources[row.source]||row.source}</TableCell><TableCell sx={{overflowWrap:'anywhere',minWidth:130}}>{row.operation}</TableCell><TableCell sx={{overflowWrap:'anywhere'}}><Button size="small" onClick={()=>apply({...filters,actor_id:row.actor_id})}>{row.actor_name}</Button></TableCell><TableCell><Chip size="small" label={row.outcome} color={colors[row.outcome]||'default'} variant="outlined"/></TableCell><TableCell>{row.http_status??'—'}</TableCell><TableCell sx={{whiteSpace:'nowrap'}}>{fmt(row.duration_ms)}</TableCell><TableCell><Button size="small" onClick={()=>setSelected(row)}>View</Button></TableCell></TableRow>)}</TableBody></Table></TableContainer>
 <Stack direction="row" alignItems="center" justifyContent="space-between" mt={2}><Typography variant="caption">Page {cursors.length} · {data.items.length} events</Typography><Stack direction="row" gap={1}><Button disabled={cursors.length===1} onClick={()=>setCursors(c=>c.slice(0,-1))}>Previous</Button><Button disabled={!data.next_cursor} onClick={()=>setCursors(c=>[...c,data.next_cursor])}>Next</Button></Stack></Stack></>}</Panel>
 <Dialog open={!!selected} onClose={()=>setSelected(null)} fullWidth maxWidth="md"><DialogTitle>Event details</DialogTitle><DialogContent dividers>{selected&&<Stack gap={1}><Typography fontWeight={700}>{selected.operation}</Typography><Typography>{time(selected.created_at)} · {sources[selected.source]} · {selected.outcome}</Typography><Typography>Actor: {selected.actor_name} ({selected.actor_id})</Typography><Typography sx={{overflowWrap:'anywhere'}}>Correlation: {selected.correlation_id}</Typography><Typography>HTTP: {selected.http_status??'—'} · Duration: {fmt(selected.duration_ms)}</Typography><Box component="pre" sx={{m:0,p:2,bgcolor:'action.hover',whiteSpace:'pre-wrap',overflowWrap:'anywhere',fontSize:13}}>{JSON.stringify(selected.details,null,2)}</Box><Button onClick={()=>apply({...initial,correlation_id:selected.correlation_id})}>Show related events</Button></Stack>}</DialogContent><DialogActions><Button onClick={()=>setSelected(null)}>Close</Button></DialogActions></Dialog>
 </Stack>
}
