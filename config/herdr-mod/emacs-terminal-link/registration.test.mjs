import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

test('local terminal code links have an emacsclient handler in the active layout',()=>{
  const layout=JSON.parse(readFileSync(new URL('../../herdr-layout/emacs-main.json',import.meta.url),'utf8'));
  assert(layout.link_handlers.includes('emacs-terminal-link'),'local code link currently falls through to the system opener');
  assert(!layout.link_handlers.includes('remote-markdown-link'),'remote Markdown still uses a retired snapshot handler');
});
