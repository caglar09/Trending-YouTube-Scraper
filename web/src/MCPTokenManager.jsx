import React,{useEffect,useState} from 'react';
import {Alert,Box,Button,Chip,Dialog,DialogActions,DialogContent,DialogTitle,Stack,Tab,Tabs,TextField,Typography} from '@mui/material';
import {Copy,Plus,ShieldOff,Trash2} from 'lucide-react';
import {api,formatDate} from './api';
import {Panel,SectionTitle,Busy,Empty} from './ui';

const path='/v1/mcp/tokens';
export default function MCPTokenManager({onStatus}){
 const [data,setData]=useState(null),[name,setName]=useState(''),[secret,setSecret]=useState(null),[confirmation,setConfirmation]=useState(null),[filter,setFilter]=useState('all'),[busy,setBusy]=useState(false),[error,setError]=useState(''),[copied,setCopied]=useState(false);
 const apply=value=>{setData(value);onStatus({enabled:value.enabled,live_enabled:value.live_enabled})};
 useEffect(()=>{const controller=new AbortController();api(path,{signal:controller.signal}).then(value=>{if(!controller.signal.aborted){setData(value);onStatus({enabled:value.enabled,live_enabled:value.live_enabled})}}).catch(e=>{if(!controller.signal.aborted)setError(e.message)});return()=>controller.abort()},[onStatus]);
 async function reload(){try{apply(await api(path));setError('')}catch(e){setError(e.message)}}
 async function create(e){
  e.preventDefault();setBusy(true);setError('');setCopied(false);
  try{
   const result=await api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:name.trim()})});
   setSecret(result.token);setName('');setFilter('active');
   apply(await api(path));
  }catch(e){setError(e.message)}finally{setBusy(false)}
 }
 async function confirm(){
  setBusy(true);setError('');
  try{
   const {token,action}=confirmation;
   await api(path+'/'+token.id+(action==='revoke'?'/revoke':''),{method:action==='revoke'?'POST':'DELETE'});
   setConfirmation(null);apply(await api(path));
  }catch(e){setError(e.message)}finally{setBusy(false)}
 }
 async function copy(){try{await navigator.clipboard.writeText(secret);setCopied(true)}catch{setCopied(false);setError('Clipboard unavailable. Select and copy the token manually.')}}
 const visible=(data?.tokens||[]).filter(t=>filter==='all'||t.status===filter);
 const deleting=confirmation?.action==='delete';
 return <Panel><SectionTitle title="API tokens" subtitle="Create one token per MCP client. Revoked tokens stay in history until deleted."/>
 {error&&<Alert severity="error" sx={{mb:2}} onClose={()=>setError('')}>{error} <Button size="small" disabled={busy} onClick={reload}>Reload tokens</Button></Alert>}
 {data===null?<>{!error&&<Busy/>}</>:<Stack gap={2}>
 <Box component="form" onSubmit={create}><Stack direction={{xs:'column',sm:'row'}} gap={1}><TextField label="Token name" size="small" value={name} onChange={e=>setName(e.target.value)} required fullWidth slotProps={{htmlInput:{maxLength:100,autoComplete:'off'}}}/><Button variant="contained" type="submit" startIcon={<Plus size={16}/>} disabled={busy||!name.trim()}>Create token</Button></Stack></Box>
 {data.legacy_configured&&<Alert severity="info">An environment-managed token is also active. Remove MCP_API_TOKEN from the server environment and redeploy to revoke that legacy credential.</Alert>}
 <Tabs value={filter} onChange={(_,value)=>setFilter(value)} aria-label="Token status filters" variant="scrollable" scrollButtons="auto" sx={{borderBottom:'1px solid',borderColor:'divider'}}><Tab value="all" label={'All ('+(data.active_count+data.revoked_count)+')'}/><Tab value="active" label={'Active ('+data.active_count+')'}/><Tab value="revoked" label={'Revoked ('+data.revoked_count+')'}/></Tabs>
 {!visible.length?<Empty text={filter==='active'?'No active tokens.':filter==='revoked'?'No revoked tokens.':'No managed tokens yet.'}/>:visible.map(t=><Stack data-testid="mcp-token-row" key={t.id} direction={{xs:'column',sm:'row'}} alignItems={{sm:'center'}} gap={1} sx={{border:'1px solid',borderColor:'divider',borderRadius:2,p:1.5,bgcolor:t.status==='revoked'?'action.hover':'transparent'}}><Box flex={1} minWidth={0}><Typography fontWeight={700} sx={{overflowWrap:'anywhere'}}>{t.name}</Typography><Typography display="block" variant="caption" color="text.secondary" sx={{overflowWrap:'anywhere'}}>{t.prefix}…</Typography><Typography display="block" variant="caption" color="text.secondary">Created: {formatDate(t.created_at)}</Typography>{t.status==='revoked'&&<Typography display="block" variant="caption" color="text.secondary">Revoked: {formatDate(t.revoked_at)}</Typography>}</Box><Chip label={t.status==='active'?'Active':'Revoked'} size="small" color={t.status==='active'?'success':'default'} variant="outlined"/>{t.status==='active'?<Button size="small" color="error" startIcon={<ShieldOff size={15}/>} disabled={busy} onClick={()=>setConfirmation({token:t,action:'revoke'})}>Revoke</Button>:<Button size="small" color="error" startIcon={<Trash2 size={15}/>} disabled={busy} onClick={()=>setConfirmation({token:t,action:'delete'})}>Delete</Button>}</Stack>)}
 </Stack>}
 <Dialog open={secret!==null} onClose={()=>{setSecret(null);setCopied(false)}} fullWidth maxWidth="sm"><DialogTitle>Copy your new token</DialogTitle><DialogContent><Alert severity="warning" sx={{mb:2}}>This is the only time the full token is displayed. Copy it now and store it securely.</Alert><TextField label="New MCP token" value={secret||''} fullWidth multiline slotProps={{input:{readOnly:true},htmlInput:{autoComplete:'off',spellCheck:false}}}/>{error&&<Typography color="error" variant="caption">{error}</Typography>}</DialogContent><DialogActions><Button onClick={copy} startIcon={<Copy size={16}/>}>{copied?'Copied':'Copy token'}</Button><Button variant="contained" onClick={()=>{setSecret(null);setCopied(false)}}>Done</Button></DialogActions></Dialog>
 <Dialog open={confirmation!==null} onClose={()=>{if(!busy)setConfirmation(null)}}><DialogTitle>{deleting?'Delete revoked token?':'Revoke token?'}</DialogTitle><DialogContent><Typography>{deleting?'Permanently remove the revoked token record for '+confirmation?.token.name+'. This cannot be undone.':'Clients using '+confirmation?.token.name+' will lose access on their next request. The revoked record will remain in history.'}</Typography></DialogContent><DialogActions><Button disabled={busy} onClick={()=>setConfirmation(null)}>Cancel</Button><Button color="error" variant="contained" disabled={busy} onClick={confirm}>{deleting?'Delete token':'Revoke token'}</Button></DialogActions></Dialog>
 </Panel>
}
