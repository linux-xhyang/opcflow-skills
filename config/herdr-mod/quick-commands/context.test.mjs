import assert from "node:assert/strict";
import test from "node:test";
import {commandContext, shellLaunch} from "./model.js";
test("cross-host terminal focus cannot move cwd or agent lookup away from the target Space",()=>{
  const context=commandContext([{id:"local",active:true,machine:null,folder:"/local/project"}],[],
    {pane:null,terminal:"yun-pc/t1",cwd:"/remote/project"});
  assert.deepEqual(context,{space:"local",folder:"/local/project",on:null});
  const plan=shellLaunch({id:"c1",name:"Build",type:"shell",command:"make"},context);
  assert.equal(plan.args.space,"local");assert.equal(plan.args.folder,"/local/project");
});
test("same-host focused directories work for remote Spaces and cross-host local focus falls back",()=>{
  const spaces=[{id:"yun-pc/s1",active:true,machine:"yun-pc",folder:"/remote/project"}];
  assert.deepEqual(commandContext(spaces,[],{pane:null,terminal:"yun-pc/t1",cwd:"/remote/worktree"}),
    {space:"yun-pc/s1",folder:"/remote/worktree",on:"yun-pc"});
  assert.deepEqual(commandContext(spaces,[],{pane:null,terminal:"t2",cwd:"/local/project"}),
    {space:"yun-pc/s1",folder:"/remote/project",on:"yun-pc"});
});
