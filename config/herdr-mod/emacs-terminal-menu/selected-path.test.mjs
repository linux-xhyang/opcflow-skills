import assert from "node:assert/strict";
import test from "node:test";
import {execFileSync} from "node:child_process";
import {mkdtempSync, mkdirSync, writeFileSync, symlinkSync, rmSync, realpathSync} from "node:fs";
import {createSelectedPathOpener, terminalContext} from "./selected-path.js";

const source={terminal:"yun-pc/t1",machine:"yun-pc"};
function fixture(overrides={}) {
  const opened=[],resolved=[];
  const handler=createSelectedPathOpener({
    readContext:async terminal=>{assert.equal(terminal,"yun-pc/t1");return {cwd:"/work/tree"};},
    resolvePath:async(path,options)=>{resolved.push([path,options]);return path.startsWith("/")?path:`${options.cwd}/${path}`;},
    openFile:async target=>{opened.push(target);return true;},...overrides});
  return {handler,opened,resolved};
}
test("absolute selections bind their machine and coordinates without consulting an active cwd",async()=>{
  const f=fixture({readContext:async()=>{throw new Error("must not read cwd");}});
  await f.handler("`/home/yun/code.cpp:328:7`",source);
  assert.equal(f.opened[0].path,"/home/yun/code.cpp");
  assert.equal(f.opened[0].machine,"yun-pc");assert.equal(f.opened[0].line,328);assert.equal(f.opened[0].column,7);
});
test("plain filenames and relative paths use the right-clicked terminal and require no link detection",async()=>{
  const f=fixture();await f.handler("BBQSurfaceTexture.cpp:328",source);
  assert.equal(f.resolved[0][0],"BBQSurfaceTexture.cpp");
  assert.deepEqual(f.resolved[0][1],{machine:"yun-pc",cwd:"/work/tree"});
});
test("relative selections show their resolved target and can be cancelled before opening",async()=>{
  let plan;
  const f=fixture({confirm:async p=>{plan=p;return false;}});
  assert.equal(await f.handler("./src/code.cpp",source),null);
  assert.equal(plan.cwd,"/work/tree");assert.equal(plan.terminal,"yun-pc/t1");assert.equal(f.opened.length,0);
});
test("filesystem resolution preserves symlink and parent-directory semantics",async()=>{
  const root=mkdtempSync("/tmp/herdr-selected-path-");
  try {
    mkdirSync(`${root}/physical/sub`,{recursive:true});symlinkSync(`${root}/physical/sub`,`${root}/logical`);
    writeFileSync(`${root}/physical/code.cpp`,"correct");writeFileSync(`${root}/code.cpp`,"wrong");
    let opened;
    const open=createSelectedPathOpener({readContext:async()=>({cwd:`${root}/logical`}),
      resolvePath:async(path,{cwd})=>execFileSync("realpath",["-e","--",path],{cwd,encoding:"utf8"}).trim(),
      openFile:async target=>{opened=target;return true;}});
    await open("../code.cpp",{terminal:"t1",machine:null});
    assert.equal(opened.path,`${realpathSync(root)}/physical/code.cpp`);
  } finally {rmSync(root,{recursive:true,force:true});}
});
test("multiline selections resolve the unique existing spelling, including space breaks",async()=>{
  const f=fixture({resolvePath:async path=>path==="/work/space name/code.cpp"?path:null});
  await f.handler("/work/space\n name/code.cpp:88",source);
  assert.equal(f.opened[0].path,"/work/space name/code.cpp");assert.equal(f.opened[0].line,88);
  const ambiguous=fixture();await assert.rejects(ambiguous.handler("/work/\n code.cpp",source),/多个实际文件/);
  assert.equal(ambiguous.opened.length,0);
});
test("source mutation during lookup cannot redirect file resolution to another machine",async()=>{
  const s={...source};
  const f=fixture({readContext:async()=>{s.machine="other";s.terminal="other/t2";await Promise.resolve();return {cwd:"/original"};}});
  await f.handler("code.cpp",s);assert.equal(f.opened[0].machine,"yun-pc");assert.equal(f.resolved[0][1].cwd,"/original");
});
test("missing files, invalid text and invalid cwd metadata fail without opening",async()=>{
  const f=fixture({resolvePath:async()=>null});await assert.rejects(f.handler("/work/missing.cpp",source),/不存在/);
  for(const text of ["", "/work/bad\u0000.cpp", "https://host/code.cpp", "/work/\n\ncode.cpp"]){
    await assert.rejects(f.handler(text,source));
  }
  assert.equal(f.opened.length,0);
  assert.throws(()=>terminalContext({address:"other/t1",foreground:{cwd:"/wrong"}},"yun-pc/t1"),/不一致/);
  assert.throws(()=>terminalContext({address:"yun-pc/t1",cwd:"/old-launch"},"yun-pc/t1"),/无法确认/);
  assert.equal(terminalContext({address:"yun-pc/t1",cwd:"/home/yun",foreground:{cwd:"/work/tree"}},"yun-pc/t1").cwd,"/work/tree");
});
