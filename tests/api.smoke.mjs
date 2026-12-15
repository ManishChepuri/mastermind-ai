import assert from 'node:assert/strict';
import { build } from 'esbuild';

// Exercise the same browser adapter as the UI against the real local API.
const bundle = await build({ entryPoints: ['lib/demo-workspace-client.ts'], bundle: true, platform: 'node', format: 'esm', write: false });
const { createDemoWorkspaceClient } = await import(`data:text/javascript;base64,${Buffer.from(bundle.outputFiles[0].contents).toString('base64')}`);
const base=process.env.TEST_BASE_URL||'http://127.0.0.1:5173';
let cookie='',lastStatus;
const client=createDemoWorkspaceClient(async (url,init={})=>{
 const headers=new Headers(init.headers);if(cookie)headers.set('Cookie',cookie);
 if(init.method==='POST')headers.set('Origin',base);
 const response=await fetch(`${base}${url}`,{...init,headers});
 lastStatus=response.status;
 cookie=(response.headers.get('set-cookie')||cookie).split(';')[0];
 return response;
});
async function get(user='alex'){return client.load(user);}
async function act(action,user='alex'){await client.submit(user,'fraud-scoring',action);}
let s=await get();assert.equal(s.projects.length,1);assert(!JSON.stringify(s).includes('RESTRICTED_DEMO_CANARY'));assert(!JSON.stringify(s).includes('Hunter2Example'));
await act({action:'ask',question:'What access does our VM need to read restricted transaction data?'});
s=await get();assert.equal(s.requests.length,1);const requestId=s.requests[0].id;
await assert.rejects(act({action:'reply',requestId,answer:'No permission'}));assert.equal(lastStatus,400);
await act({action:'reply',requestId,answer:'Use a dedicated identity and obtain Security approval.',approve:true},'jordan');
await act({action:'ask',question:'What access does our VM need to read restricted transaction data?'},'priya');
s=await get('priya');assert.equal(s.requests.length,1);assert.equal(s.events.filter(e=>e.type==='knowledge_reused').length,1);
const before=s.messages.length;await Promise.all([act({action:'ask',question:'Why do we need test and production environments?'}),act({action:'ask',question:'Which Terraform module should we use?'})]);s=await get();assert.equal(s.messages.length,before+4);
await assert.rejects(act({action:'infra',payload:{}}));assert.equal(lastStatus,400);
const foreign=await fetch(`${base}/api/workspace`,{method:'POST',headers:{'Content-Type':'application/json',Cookie:cookie,Origin:'https://unrelated.example'},body:JSON.stringify({action:'reset',actionId:crypto.randomUUID(),userId:'alex'})});assert.equal(foreign.status,403);
console.log('API smoke passed through the demo client: persistence, permissions, full request/reuse cycle, concurrent writes, validation, origin protection.');
