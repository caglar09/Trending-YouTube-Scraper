import React,{useEffect,useState} from 'react';
import {Alert,Box,Button,Chip,Dialog,DialogActions,DialogContent,DialogTitle,Stack,TextField,Typography} from '@mui/material';
import {Copy,Plus,Trash2} from 'lucide-react';
import {api,formatDate} from './api';
import {Panel,SectionTitle,Busy,Empty} from './ui';

const path='/v1/mcp/tokens';
export default function MCPTokenManager({onStatus}){
 const [data,setData]=useState(null),[name,setName]=useState(''),[secret,setSecret]=useState(null),[revoke,setRevoke]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[copied,setCopied]=useState(false);
 const apply=value=>{setData(value);onStatus({enabled:value.enabled,live_enabled:value.live_enabled})};
 useEffect(()=>{const controller=new AbortController();api(path,{signal:controller.signal}).then(value=>{if(!controller.signal.aborted){setData(value);onStatus({enabled:value.enabled,live_enabled:value.live_enabled})}}).catch(e=>{if(!controller.signal.aborted)setError(e.message)});return()=>controller.abort()},[onStatus]);
 async function create(e){
  e.preventDefault();setBusy(true);setError('');setCopied(false);
  try{
   const result=await api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:name.trim()})});
   setSecret(result.token);setName('');
   const record={id:result.id,name:result.name,prefix:result.prefix,created_at:result.created_at};
   // Update the list immediately without retaining the secret in list state.
   const next={...data,tokens:[record,...(data?.tokens||[])],enabled:true};
   apply(next);
   apply(await api(path));
  }catch(e){setError(e.message)}finally{setBusy(false)}
 }
 async function remove(){
  setBusy(true);setError('');
  try{
   await api(path+'/'+revoke.id,{method:'DELETE'});
   const tokens=data.tokens.filter(t=>t.id!==revoke.id);
   apply({...data,tokens,enabled:tokens.length>0||data.legacy_configured,live_enabled:(tokens.length>0||data.legacy_configured)&&data.live_enabled});
   setRevoke(null);apply(await api(path));
  }catch(e){setError(e.message)}finally{setBusy(false)}
 }
 async function copy(){try{await navigator.clipboard.writeText(secret);setCopied(true)}catch{setCopied(false);setError('Clipboard unavailable. Select and copy the token manually.')}}
 return <Panel><SectionTitle title="API tokens" subtitle="Create one token per MCP client. Tokens stay valid until revoked."/>
 {error&&<Alert severity="error" sx={{mb:2}} onClose={()=>setError('')}>{error}</Alert>}
 {data===null?<>{!error&&<Busy/>}<Button onClick={async()=>{try{apply(await api(path));setError('')}catch(e){setError(e.message)}}}>Reload tokens</Button></>:<Stack gap={2}>
 <Box component="form" onSubmit={create}><Stack direction={{xs:'column',sm:'row'}} gap={1}><TextField label="Token name" size="small" value={name} onChange={e=>setName(e.target.value)} required fullWidth slotProps={{htmlInput:{maxLength:100,autoComplete:'off'}}}/><Button variant="contained" type="submit" startIcon={<Plus size={16}/>} disabled={busy||!name.trim()}>Create token</Button></Stack></Box>
 {data.legacy_configured&&<Alert severity="info">An environment-managed token is also active. Remove MCP_API_TOKEN from the server environment and redeploy to revoke that legacy credential.</Alert>}
 {!data.tokens.length?<Empty text="No managed tokens yet."/>:data.tokens.map(t=><Stack key={t.id} direction={{xs:'column',sm:'row'}} alignItems={{sm:'center'}} gap={1} sx={{border:'1px solid',borderColor:'divider',borderRadius:2,p:1.5}}><Box flex={1} minWidth={0}><Typography fontWeight={700} sx={{overflowWrap:'anywhere'}}>{t.name}</Typography><Typography variant="caption" color="text.secondary" sx={{overflowWrap:'anywhere'}}>{t.prefix}… · Created {formatDate(t.created_at)}</Typography></Box><Chip label="Active" size="small" color="success" variant="outlined"/><Button size="small" color="error" startIcon={<Trash2 size={15}/>} disabled={busy} onClick={()=>setRevoke(t)}>Revoke</Button></Stack>)}
 </Stack>}
 <Dialog open={secret!==null} onClose={()=>{setSecret(null);setCopied(false)}} fullWidth maxWidth="sm"><DialogTitle>Copy your new token</DialogTitle><DialogContent><Alert severity="warning" sx={{mb:2}}>This is the only time the full token is displayed. Copy it now and store it securely.</Alert><TextField label="New MCP token" value={secret||''} fullWidth multiline slotProps={{input:{readOnly:true},htmlInput:{autoComplete:'off',spellCheck:false}}}/>{error&&<Typography color="error" variant="caption">{error}</Typography>}</DialogContent><DialogActions><Button onClick={copy} startIcon={<Copy size={16}/>}>{copied?'Copied':'Copy token'}</Button><Button variant="contained" onClick={()=>{setSecret(null);setCopied(false)}}>Done</Button></DialogActions></Dialog>
 <Dialog open={revoke!==null} onClose={()=>{if(!busy)setRevoke(null)}}><DialogTitle>Revoke token?</DialogTitle><DialogContent><Typography>Clients using {revoke?.name} will lose access on their next request. This cannot be undone.</Typography></DialogContent><DialogActions><Button disabled={busy} onClick={()=>setRevoke(null)}>Cancel</Button><Button color="error" variant="contained" disabled={busy} onClick={remove}>Revoke token</Button></DialogActions></Dialog>
 </Panel>
}
