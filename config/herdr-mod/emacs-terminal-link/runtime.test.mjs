import assert from 'node:assert/strict';
import test from 'node:test';
import {createLocalEmacsHandler,emacsArgv} from './runtime.js';
function fixture(execImpl=async()=>({code:0,stderr:''})) {
  const calls=[];
  const handler=createLocalEmacsHandler({exec:async(...args)=>{calls.push(args);return execImpl(...args);},isFile:async()=>true});
  return {handler,calls};
}
const click=(path='/work/VulkanContext.cpp',machine=null)=>({link:{kind:'file',path,raw:path,line:88,column:7},source:{machine,cwd:'/work',terminal:'t2k'}});
test('local code links use existing emacsclient with line and column, without spawning an editor',async()=>{
  const f=fixture();assert.equal(await f.handler(click()),'handled');
  assert.deepEqual(f.calls,[['emacsclient',['--no-wait','--timeout=3','--alternate-editor=/usr/bin/false','--','+88:7','/work/VulkanContext.cpp'],{cwd:'/work',on:null,timeout:5000}]]);
});
test('shader and Markdown links use the client',async()=>{
  const f=fixture();await f.handler(click('/work/video.shader'));await f.handler(click('/work/design.md'));assert.equal(f.calls.length,2);
});
test('remote files, HTML, images and URLs preserve their existing handlers',async()=>{
  const f=fixture();
  for(const c of [click('/work/file.md','remote'),click('/work/diagram.html'),click('/work/image.png'),{link:{kind:'url',url:'https://example.test'},source:{machine:null}}])assert.equal(await f.handler(c),'pass');
  assert.equal(f.calls.length,0);
});
test('failed client never falls back to the system opener',async()=>{
  const f=fixture(async()=>({code:1,stderr:'server not found'}));await assert.rejects(f.handler(click()),/server not found/);
  assert.equal(f.calls.length,1);assert.equal(f.calls[0][0],'emacsclient');
});
test('dynamic filenames stay in a separate argv with option terminator',async()=>{
  const f=fixture();const path='/work/引号 \' $() `x` -file.cpp';await f.handler(click(path));assert.equal(f.calls[0][1].at(-1),path);assert.equal(f.calls[0][0],'emacsclient');
});
test('invalid coordinates are ignored and directories are not sent to Emacs',async()=>{
  assert.deepEqual(emacsArgv({path:'/work/code.cpp',line:0,column:8}).slice(-2),['--','/work/code.cpp']);
  const handler=createLocalEmacsHandler({exec:async()=>{throw new Error('must not execute');},isFile:async()=>false});
  assert.equal(await handler(click()),'pass');
});
test('control characters are rejected before invoking client',async()=>{
  const f=fixture();await assert.rejects(f.handler(click('/work/bad\ncode.cpp')),/控制字符/);assert.equal(f.calls.length,0);
});
