import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const source = fs.readFileSync(new URL('../src/index.js', import.meta.url), 'utf8')
 .replace(/^import .*;\n/gm, '').replace('export class', 'class').replace('export default', 'globalThis.worker=');
function setup(exit=0) {
 const writes=[];
 const stub={fetch:async()=>Response.json({exit,state:btoa('saved state'),report:'# daily'})};
 const bucket={get:async()=>null,list:async()=>({objects:[],truncated:false}),put:async(...args)=>{writes.push(args);return {};}};
 const context=vm.createContext({Container:class{},getContainer:()=>stub,baseConfig:{},sourceConfig:async()=>({sources:{}}),
  Headers,Request,Response,URL,Uint8Array,TextEncoder,TextDecoder,btoa,atob,console});
 vm.runInContext(source,context);
 return {worker:context.worker,env:{STATE:bucket},writes};
}
test('scheduled daily awaits successful state and report persistence',async()=>{
 const s=setup();let task;
 await s.worker.scheduled({cron:'30 1 * * *'},s.env,{waitUntil:p=>{task=p;}});
 await task;
 assert.deepEqual(s.writes.map(x=>x[0]).map(x=>x.startsWith('reports/')?'archive':x),['state.tgz','archive','report.md']);
});
test('failed daily preserves prior R2 state and reports',async()=>{
 const s=setup(124);let task;
 await s.worker.scheduled({},s.env,{waitUntil:p=>{task=p;}});
 await assert.rejects(task,/exit 124/);
 assert.equal(s.writes.length,0);
});
test('runtime diagnostics require authentication',async()=>{
 const s=setup();
 assert.equal((await s.worker.fetch(new Request('https://radar.test/api/runtime'),s.env)).status,401);
});
