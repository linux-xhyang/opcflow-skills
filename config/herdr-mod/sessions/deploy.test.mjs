import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {spawnSync} from 'node:child_process';
import {test} from 'node:test';
const deploy=new URL('./helper/deploy.mjs',import.meta.url);
function fixture(t){const root=fs.mkdtempSync(path.join(os.tmpdir(),'sessions-deploy-'));t.after(()=>fs.rmSync(root,{recursive:true,force:true}));return root;}
const execute=(root,args=[])=>spawnSync(process.execPath,[deploy.pathname,...args],{env:{...process.env,HERDR_APP_HOME:root},encoding:'utf8'});

test('Sessions deployment preserves conflicting keys and unrelated bindings',t=>{
  const root=fixture(t);fs.writeFileSync(path.join(root,'keys.json'),JSON.stringify({global:{'cmd-shift-h':'custom.action','ctrl-x':'custom.x'}}));
  const result=execute(root);assert.equal(result.status,0,result.stderr);
  const keys=JSON.parse(fs.readFileSync(path.join(root,'keys.json')));
  assert.equal(keys.global['cmd-shift-h'],'custom.action');assert.equal(keys.global['ctrl-x'],'custom.x');assert.equal(keys.global['cmd-shift-.'],'mod.open:sessions-continue');
  assert(fs.lstatSync(path.join(root,'mods/sessions')).isSymbolicLink());
  assert(fs.existsSync(path.join(root,'keys.json.sessions-backup')));
  assert.match(result.stdout,/Preserved key conflict/);
});
test('dry deployment has no file changes',t=>{
  const root=fixture(t);assert.equal(execute(root,['--dry-run']).status,0);assert.deepEqual(fs.readdirSync(root),[]);
});
test('existing mod override fails preflight before changing keys',t=>{
  const root=fixture(t);fs.mkdirSync(path.join(root,'mods/sessions'),{recursive:true});const before='{"global":{}}';fs.writeFileSync(path.join(root,'keys.json'),before);
  assert.notEqual(execute(root).status,0);assert.equal(fs.readFileSync(path.join(root,'keys.json'),'utf8'),before);assert(!fs.existsSync(path.join(root,'mods/sessions-continue')));
});
