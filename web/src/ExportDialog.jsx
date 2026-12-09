import React,{useState} from 'react';
import {Alert,Button,Dialog,DialogTitle,DialogContent,DialogActions,Stack,TextField,Typography,FormControlLabel,Checkbox} from '@mui/material';
import {Download} from 'lucide-react';
import {params} from './api';
export default function ExportDialog({scope,snapshot,onClose}){
 const [single,setSingle]=useState(!!snapshot?.id),[from,setFrom]=useState(''),[to,setTo]=useState(''),[text,setText]=useState(''),[offset,setOffset]=useState(0),[busy,setBusy]=useState(false),[error,setError]=useState(null),[notice,setNotice]=useState(null);
 const reset=fn=>v=>{fn(v);setOffset(0);setNotice(null)};
 async function download(){setBusy(true);setError(null);try{
   const filters={...scope,limit:10000,offset,...(single?{snapshot_id:snapshot.id}:{}),...(text?{text}:{}),...(from&&!single?{from_ts:Math.floor(new Date(from+'T00:00:00').getTime()/1000)}:{}),...(to&&!single?{to_ts:Math.floor(new Date(to+'T23:59:59').getTime()/1000)}:{})};
   const response=await fetch('/api/v1/export/csv?'+params(filters),{credentials:'same-origin',cache:'no-store'});
   if(response.status===401)window.dispatchEvent(new Event('session-expired'));
   if(!response.ok)throw new Error('Export failed (HTTP '+response.status+')');
   const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');
   link.href=url;link.download=scope.source+'-'+scope.region+'-'+offset+'.csv';document.body.appendChild(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
   const next=response.headers.get('X-Next-Offset');
   setNotice(response.headers.get('X-Row-Count')+' rows downloaded.'+(next?' More rows available; download next page.':' Export complete.'));
   setOffset(next?Number(next):0);
 }catch(e){setError(e.message)}finally{setBusy(false)}}
 return <Dialog open onClose={busy?undefined:onClose} fullWidth maxWidth="sm"><DialogTitle>Export CSV</DialogTitle><DialogContent dividers><Stack gap={2}><Typography variant="body2" color="text.secondary">Export saved {scope.source==='youtube'?'YouTube':'Google Trends'} data for {scope.region}. No provider requests are made.</Typography>{snapshot?.id&&<FormControlLabel control={<Checkbox checked={single} onChange={e=>reset(setSingle)(e.target.checked)}/>} label="Only selected snapshot"/>}<TextField label="From date" type="date" value={from} disabled={single||busy} onChange={e=>reset(setFrom)(e.target.value)} slotProps={{inputLabel:{shrink:true}}}/><TextField label="To date" type="date" value={to} disabled={single||busy} onChange={e=>reset(setTo)(e.target.value)} slotProps={{inputLabel:{shrink:true}}}/><TextField label="Search metadata" value={text} onChange={e=>reset(setText)(e.target.value)} slotProps={{htmlInput:{maxLength:200}}}/><Typography variant="caption">Dates use your browser timezone. CSV includes up to 10,000 rows per page; retained snapshots only.</Typography>{error&&<Alert severity="error">{error}</Alert>}{notice&&<Alert severity="success">{notice}</Alert>}</Stack></DialogContent><DialogActions><Button onClick={onClose} disabled={busy}>Close</Button><Button variant="contained" startIcon={<Download size={17}/>} disabled={busy||(!single&&from&&to&&from>to)} onClick={download}>{busy?'Exporting…':offset?'Download next page':'Download CSV'}</Button></DialogActions></Dialog>
}
