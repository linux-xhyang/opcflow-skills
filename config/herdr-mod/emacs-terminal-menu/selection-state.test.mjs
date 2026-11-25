import assert from "node:assert/strict";
import test from "node:test";
import {targetSelection, selectionProblem} from "./selection-state.js";
const selection={start:{row:0,col:2},end:{row:1,col:24}};
test("a check or menu without a terminal and focus cannot produce a selection",()=>{
  assert.equal(targetSelection(undefined,[],null),null);
  assert.equal(targetSelection("yun-pc/t1",[],null),null);
});
test("a fresh focused selection supplements a stale terminal list only for the right-click target",()=>{
  assert.deepEqual(targetSelection("yun-pc/t1",[{address:"yun-pc/t1",selection:null}],
    {terminal:"yun-pc/t1",selection}),selection);
  assert.equal(targetSelection("yun-pc/t1",[{address:"yun-pc/t1",selection:null}],
    {terminal:"t2",selection}),null);
});
test("a non-focused target uses its own selection and the snapshot cannot be mutated",()=>{
  const snapshot=targetSelection("yun-pc/t1",[{address:"yun-pc/t1",selection}],{terminal:"t2",selection:null});
  assert.deepEqual(snapshot,selection); snapshot.end.col=99; assert.equal(selection.end.col,24);
});
test("program-owned selections explain Shift-drag and selection changes do not reach copying",()=>{
  assert.match(selectionProblem(null,null),/Shift/);
  assert.match(selectionProblem(selection,null),/Shift/);
  assert.match(selectionProblem(selection,{...selection,end:{row:2,col:4}}),/发生变化/);
  assert.equal(selectionProblem(selection,selection),null);
});
