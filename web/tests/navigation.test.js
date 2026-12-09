import test from 'node:test';
import assert from 'node:assert/strict';
import {readNavigation,routeHref,routePaths,isPlainClick} from '../src/navigation.js';
const read=url=>readNavigation(new URL(url,'https://trends.example.test'));

test('all routes round-trip and MCP page does not shadow server endpoint',()=>{
 for(const [id,path] of Object.entries(routePaths)){
  assert.equal(read(path).tab,id);
  assert.equal(routeHref(id),path);
  assert.equal(read('/#'+id).canonical,path);
 }
 assert.equal(read('/mcp').tab,'not-found');
 assert.equal(read('/bad/path').canonical,null);
 assert.equal(read('/latest').canonical,'/overview');
 assert.equal(read('/country/').canonical,'/country');
});
test('scope, snapshot and Unicode keywords survive deep links',()=>{
 const id='aabbccdd-1234-5678-9abc-001122334455';
 const scope={source:'youtube',region:'US',kind:'keyword',category:'20',query:'Türkiye & oyun'};
 const link=routeHref('history',{scope,snapshot:id});
 assert.deepEqual(read(link).scope,scope);
 assert.equal(read(link).snapshot,id);
 assert.equal(read('/history?snapshot=bad').snapshot,null);
 assert.deepEqual(read('/live?source=google_trends&region=de&kind=keyword&query=test').scope,{source:'google_trends',region:'DE',kind:'trending',category:'0',query:''});
});
test('exploration URL includes filters and discards invalid inputs',()=>{
 const link=routeHref('research',{selection:{region:'US',source:'youtube',keyword:'Türkiye %?',days:'14',offset:50}});
 assert.deepEqual(read(link).selection,{region:'US',source:'youtube',keyword:'Türkiye %?',days:'14',offset:50});
 const channel='UCabcdefghijklmnopqrstuv';
 assert.equal(read(routeHref('channels',{selection:{channel,region:'TR'}})).selection.channel,channel);
 assert.deepEqual(read('/topics?region=US&new=1&age=72').selection,{topicRegion:'US',age:'72',newOnly:true});
 assert.equal(read('/research?region=bad&days=99&offset=-1').selection.region,undefined);
 assert.equal(read('/research?region=bad&days=99&offset=-1').selection.offset,undefined);
});
test('modifier clicks remain native browser navigation',()=>{
 assert.equal(isPlainClick({button:0}),true);
 assert.equal(isPlainClick({button:0,metaKey:true}),false);
 assert.equal(isPlainClick({button:0,ctrlKey:true}),false);
 assert.equal(isPlainClick({button:1}),false);
});
