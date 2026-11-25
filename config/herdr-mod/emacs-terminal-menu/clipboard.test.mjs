import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import test from "node:test";
import {CLIPBOARD_LIBRARY} from "./clipboard.js";

const enabled = process.platform === "darwin" && process.env.HERDR_MACOS_CLIPBOARD_TESTS === "1";
// Preserve the person's pasteboard independently of the function under test,
// so a failing cleanup regression cannot leave the fixture behind.
const harness = String.raw`
function protectTest(action) {
  var pb=$.NSPasteboard.generalPasteboard, saved=$.NSMutableArray.alloc.init;
  var original=pb.pasteboardItems;
  for(var i=0;original && i<original.count;i++) {
    var old=original.objectAtIndex(i), item=$.NSPasteboardItem.alloc.init;
    for(var j=0;j<old.types.count;j++) {
      var type=old.types.objectAtIndex(j); item.setDataForType(old.dataForType(type),type);
    }
    saved.addObject(item);
  }
  try {action(pb);return 'pass';}
  finally {pb.clearContents;if(saved.count)pb.writeObjects(saved);}
}
function fixture(pb) {
  pb.clearContents;pb.setStringForType('original fixture',$.NSPasteboardTypeString);
  pb.setStringForType('<b>rich fixture</b>','public.html');
}
function assertRestored(pb) {
  if(ObjC.unwrap(pb.stringForType($.NSPasteboardTypeString))!=='original fixture')throw new Error('fixture text not restored');
  if(ObjC.unwrap(pb.stringForType('public.html'))!=='<b>rich fixture</b>')throw new Error('fixture rich type not restored');
}
`;
function nativeCheck(body) {
  const script=CLIPBOARD_LIBRARY+harness+`\nfunction run(){return protectTest(function(pb){${body}});}`;
  assert.equal(execFileSync("/usr/bin/osascript",["-l","JavaScript","-e",script],{encoding:"utf8",timeout:10000}).trim(),"pass");
}
test("native clipboard capture restores text and rich data after successful selection",{skip:!enabled},()=>{
  nativeCheck(String.raw`
    fixture(pb);
    var result=JSON.parse(captureClipboard(function(){pb.clearContents;pb.setStringForType('/work/code.cpp:8',$.NSPasteboardTypeString);}));
    if(result.text!=='/work/code.cpp:8')throw new Error('selected text missing');
    assertRestored(pb);
  `);
});
test("native clipboard capture restores data when copying throws after changing the clipboard",{skip:!enabled},()=>{
  nativeCheck(String.raw`
    fixture(pb);
    try {captureClipboard(function(){pb.clearContents;pb.setStringForType('/work/code.cpp',$.NSPasteboardTypeString);throw new Error('copy failed');});}
    catch(error) {if(error.message!=='copy failed')throw error;}
    assertRestored(pb);
  `);
});
