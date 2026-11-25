// The helper retains all pasteboard item types in process memory and restores
// them after copying. Only the deliberately selected text leaves the helper.
export const CLIPBOARD_LIBRARY = String.raw`
ObjC.import('Foundation');
ObjC.import('AppKit');
function captureClipboard(copyAction) {
  var pb = $.NSPasteboard.generalPasteboard;
  var initialCount = pb.changeCount;
  var saved = $.NSMutableArray.alloc.init;
  var items = pb.pasteboardItems;
  for (var i = 0; items && i < items.count; i++) {
    var old = items.objectAtIndex(i), item = $.NSPasteboardItem.alloc.init;
    for (var j = 0; j < old.types.count; j++) {
      var type = old.types.objectAtIndex(j);
      item.setDataForType(old.dataForType(type), type);
    }
    saved.addObject(item);
  }
  var copiedCount;
  try {
    try { copyAction(); }
    finally { copiedCount = pb.changeCount; }
    if (copiedCount === initialCount) throw new Error('终端未复制选中的文本');
    var text = ObjC.unwrap(pb.stringForType($.NSPasteboardTypeString));
    if (typeof text !== 'string' || !text.trim()) throw new Error('没有选中的文件路径');
    return JSON.stringify({text:text});
  } finally {
    // Respect any clipboard change made by the person during the operation.
    if (copiedCount !== undefined && copiedCount !== initialCount && pb.changeCount === copiedCount) {
      pb.clearContents;
      if (saved.count) pb.writeObjects(saved);
    }
  }
}
function appCommand(args) {
  var task = $.NSTask.alloc.init, output = $.NSPipe.pipe, errors = $.NSPipe.pipe;
  task.launchPath = '/usr/bin/env'; task.arguments = ['herdr-app'].concat(args);
  task.standardOutput = output; task.standardError = errors;
  task.launch;
  var data = output.fileHandleForReading.readDataToEndOfFile;
  task.waitUntilExit;
  if (task.terminationStatus !== 0) throw new Error('无法执行终端选择命令');
  return ObjC.unwrap($.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding));
}
`;

export const CAPTURE_SELECTION_SCRIPT = CLIPBOARD_LIBRARY + String.raw`
function run(argv) {
  var terminal = argv[0];
  var before = JSON.parse(appCommand(['status']));
  try {
    appCommand(['do', 'pane.focus', JSON.stringify({terminal:terminal})]);
    return captureClipboard(function () {
      appCommand(['do', 'terminal.copy']);
    });
  } finally {
    if (before.agent && before.agent !== terminal) {
      appCommand(['do', 'pane.focus', JSON.stringify({terminal:before.agent})]);
    }
  }
}
`;
