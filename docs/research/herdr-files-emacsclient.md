# Making Herdr Files open files with `emacsclient`

Date researched: 2026-11-17  
Installed versions examined: Herdr `0.1.16`; GNU `emacsclient 32.0.50`

## Conclusion

Herdr's shipped **Files** panel cannot be configured to use an external editor. A file-row click is hard-coded in the shipped `files` mod to call its own `show()` method, which reads the file and replaces the tree with a bounded, read-only preview. Neither `settings.json`, `programs.json`, the layout block, nor the mod's empty `mod.json` exposes an editor/open-command setting.

The smallest durable implementation is therefore:

1. clone the shipped `files` mod and the `main` layout;
2. point the cloned layout's Files block at the cloned mod;
3. change only the cloned mod's file-row click to launch
   `exec("emacsclient", ["--no-wait", "--", absolutePath], { cwd: root, on })`;
4. check the clone with `herdr-app check` and exercise both a local and (if applicable) a remote space in the live app.

Use an argument array, not `sh -c`, and pass an absolute path. This preserves spaces, apostrophes, parentheses, Unicode, and names that resemble command options without shell quoting or interpolation. `--no-wait` is important: without it, `emacsclient` normally stays alive until the server buffer is finished, while Herdr's `exec()` defaults to a 30-second timeout.

For a remote Herdr space, `{ on: space.machine }` executes `emacsclient` **on that remote machine** and opens the remote absolute path in an Emacs server reachable from that machine. It does not automatically send the file to the Mac's/local machine's Emacs. If the desired editor is the local Emacs, use an explicit, reviewed Herdr-machine-to-TRAMP-host mapping and invoke local `emacsclient` with a TRAMP file name, or set up the socket/TCP forwarding pattern documented by GNU Emacs. Do not assume a Herdr machine display name is a valid or equivalent SSH host.

## Evidence: the current click call chain

The active `main` layout's right panel contains a stack whose `files` child is a block loading the shipped `files` mod: `/Users/bytedance/.config/herdr-app/layouts/main.json:136-155`.

The installed mod's exact call chain is:

1. `render()` builds the tree from `this.rows("", 0, [], t)` when no file is selected (`/Users/bytedance/.config/herdr-app/mods/files/main.js:166-177`).
2. `rows()` constructs each row and binds `.on_click((_e, cx) => entry.dir ? this.toggle(path, cx) : this.show(path, cx))` (`main.js:150-163`, especially `:154-157`). A directory click calls `toggle`; an ordinary-file click calls `show`.
3. `show(path, cx)` releases the previous editor state, records the selected relative path, captures the current root/machine context, and spawns the read (`main.js:130-148`).
4. The read is `readTextFile(`${root}/${path}`, { on })` (`main.js:133-136`). It rejects absent/binary/oversized or unreadable preview cases, truncates text after 400,000 characters, and constructs a read-only `EditorState` (`main.js:136-145`).
5. The next render hides the tree and draws `Editor.new(this.code)` or the preview error (`main.js:171-177`). The back arrow calls `show(null)` to return to the tree (`main.js:170-174`).

The root directory and execution machine are selected before that chain:

- `location()` takes the active space and actual focus, prefers the focused model pane's live `cwd`, then `focused().cwd`, then the space folder (`main.js:6-11`).
- For a model pane it uses the active space's `machine`; for a directly focused terminal/layout block it derives the machine prefix from the terminal address (`main.js:7-10`).
- On refresh, the mod stores `{ cwd, on }` in `this.context`, then copies them to `this.root` and `this.on` (`main.js:72-80`). Directory enumeration and Git status already pass the same `on` and `cwd` to `exec()` (`main.js:16-38`, `:92-103`).

Thus a replacement opener should use `this.root`, `this.on`, and the same `${root}/${path}` construction, rather than recomputing focus after the click.

## Supported customization seams

### What is supported

Herdr's first-party instructions say that mods may run programs with `exec`, and that the generated `.d.ts` files are the authoritative API for the installed version (`/Users/bytedance/.config/herdr-app/AGENTS.md:27-47`). The installed declaration is:

```ts
exec(
  command: string,
  args?: string[],
  options?: { cwd?: string; on?: string | null; timeout?: number }
): Promise<{ code: number; stdout: string; stderr: string }>;
```

Its contract says the process gets the user's real `HOME`, `PATH`, and authentication environment; `on` routes through herdr-core to that machine; the default timeout is 30,000 ms (maximum 600,000 ms); and startup rejects for a missing program/folder or unreachable machine (`/Users/bytedance/.config/herdr-app/herdr.d.ts:4-14`). The longer first-party guide also states explicitly that omitted `on` means local and `{ on: space.machine }` runs there (`AGENTS.md:1102-1105`).

Herdr also documents the durable customization path:

```sh
herdr-app do layout.clone '{"name":"main","as":"emacs-main"}'
herdr-app do mod.clone '{"name":"files","as":"emacs-files"}'
```

Then change the cloned layout's `content.mod` from `"files"` to `"emacs-files"`. Herdr says shipped layouts/mods are replaced at startup, clones are user-owned, a cloned layout retains its original mod references until changed, and `mod.clone` rewrites the clone's own asset prefixes (`AGENTS.md:188-211`). This matters because editing `/mods/files/main.js` directly is intentionally non-durable.

After editing, the supported static check is:

```sh
herdr-app check ~/.config/herdr-app/mods/emacs-files
```

The check renders the mod once but does not execute deferred rows or later asynchronous click paths, so a live click test is still required (`AGENTS.md:49-58`, `:922-934`).

### Why configuration alone is insufficient

- The installed `settings.json` contains only appearance/user settings, and the documented settings surface covers zoom, sounds, core path, worktrees, terminal sizing/fonts/themes—not a file opener (`/Users/bytedance/.config/herdr-app/settings.json:1-9`; `AGENTS.md:707-745`).
- `programs.json` describes how running terminal programs are named, matched, displayed, and (for menu-startable agents) launched; it is not a MIME/file-opening association (`AGENTS.md:828-871`).
- The active Files layout block supplies only `{ "mod": "files" }`, with no props (`layouts/main.json:151-155`).
- Even adding arbitrary props would not help the shipped implementation: it never imports or reads `props()` and its click handler is hard-coded (`mods/files/main.js:2-4`, `:150-157`).
- `mods/files/mod.json` is only `{ "place": "none" }`; it supplies no preference schema (`/Users/bytedance/.config/herdr-app/mods/files/mod.json:1`).

Therefore a key binding, settings edit, program-table entry, or layout-only edit cannot redirect the existing file-row click. Mod code must change (preferably in a clone).

## Recommended minimal implementation

In the cloned `emacs-files/main.js`, add `notify` to the existing `herdr` import, add this method, and redirect the non-directory branch of the row click to it:

```js
import {
  spaces, panes, focused, exec, readTextFile, watchFolder,
  theme, settings, window, notify,
} from "herdr";

// Inside class Files extends View:
openInEmacs(path, cx) {
  // Capture click-time state: focus may change while the process starts.
  const root = this.root, on = this.on;
  const fullPath = `${root}/${path}`;
  cx.spawn(async () => {
    try {
      const result = await exec(
        "emacsclient",
        ["--no-wait", "--", fullPath],
        { cwd: root, on, timeout: 10000 },
      );
      if (result.code !== 0) {
        throw new Error(result.stderr.trim() || `emacsclient exited ${result.code}`);
      }
    } catch (error) {
      notify({
        title: "Could not open file in Emacs",
        body: String(error),
        level: "error",
        timeout: 8000,
      });
    }
  });
}

// In rows():
.on_click((_e, cx) =>
  entry.dir ? this.toggle(path, cx) : this.openInEmacs(path, cx)
)
```

Why these details are deliberate:

- **Separate argv:** Herdr hands `args: string[]` to the program directly. No shell parses spaces, quotes, `$()`, semicolons, or Unicode in `fullPath`.
- **Option terminator plus absolute path:** `--` ends GNU option parsing, and the current preview already makes the path from the absolute live root plus the relative tree path. Together they prevent a filename beginning with `-` or `+LINE` from being interpreted as an option/location argument and remove cwd ambiguity. `cwd` still describes the same file context and makes process behavior predictable, but file resolution does not depend on it. GNU's client source sends its own cwd as `-dir`, and server-side `server.el` expands relative files against it; the integration deliberately does not rely on that fallback.
- **Click-time capture:** `this.root`/`this.on` are captured synchronously, avoiding a focus or space change redirecting an already-clicked file.
- **`--no-wait`:** the GNU manual says ordinary `emacsclient` waits until all server buffers are finished; `--no-wait` exits immediately after handing them to the server. This fits a UI click and avoids Herdr's `exec` timeout.
- **Managed async work and visible errors:** the mod already uses `cx.spawn` for asynchronous calls. Both process-start rejection and nonzero exit are surfaced instead of becoming an unhandled promise or silent failure.
- **No `--create-frame` by default:** ordinary `emacsclient FILE` asks the existing server to visit the file in an existing frame. Add `--create-frame` only if every click should create a new graphical client frame.

The 10-second Herdr timeout is a policy choice, not an Emacs requirement. It bounds an offline/slow remote click more tightly than Herdr's 30-second default. Increase or omit it if remote startup commonly takes longer.

### Server-not-running behavior

By default, GNU `emacsclient` exits with an error when it cannot contact a server. That is the most predictable behavior for this integration because the toast identifies the missing prerequisite. If automatic daemon startup is desired, add `"--alternate-editor="`; GNU documents the empty alternate editor as “start Emacs in daemon mode and try again.” This has tradeoffs: it creates a long-lived process as a side effect, and a daemon has no pre-existing graphical frame. Pairing it with `--create-frame` may be appropriate, but should be an explicit user decision rather than hidden in the default click.

To target a named server, add `--socket-name=NAME` (Unix, not MS-Windows), or use `--server-file=FILE` for a TCP server. `--display=DISPLAY` chooses the graphical display when relevant. These are normal separate argv entries; do not embed them in a shell command string.

## Remote-machine behavior

| Desired result | Where `emacsclient` runs | File argument | Requirements and tradeoffs |
|---|---|---|---|
| Local space opens in local Emacs | local (`on` null/omitted) | local absolute path | Recommended default. `emacsclient` must be on Herdr's effective `PATH`; an Emacs server must be running. |
| Remote space opens in Emacs on that remote machine | remote (`on: this.on`) | remote absolute path | The minimal code above does this automatically. The remote host needs `emacsclient`, a reachable/displayable Emacs server, and any GUI display environment. A local GUI does not magically receive the request. |
| Remote file opens in this computer's Emacs via TRAMP | local (`on` omitted) | e.g. `/ssh:host:/absolute/remote/path` | Requires a reviewed map from Herdr machine name to a valid TRAMP/SSH target. It may prompt for authentication and can be slower. Do not concatenate an untrusted display name into a TRAMP method/host. |
| Remote `emacsclient` talks to local Emacs | remote (`on: this.on`) | remote path plus `--tramp=/ssh:host:` | GNU's documented pattern uses reverse-forwarded Unix socket (or TCP/server file) and a TRAMP prefix. This preserves remote-side editor invocation but requires explicit SSH forwarding and credentials. |

For the third case, the opener needs policy rather than a blind one-line change. A safe shape is a fixed mapping in the cloned mod:

```js
const TRAMP_HOST = {
  "build-machine": "build-user@build.example.com",
};

// For a remote space only; this exec is deliberately local (no `on`).
const host = TRAMP_HOST[this.on];
if (!host) throw new Error(`No TRAMP mapping for Herdr machine ${this.on}`);
await exec(
  "emacsclient",
  ["--no-wait", "--", `/ssh:${host}:${this.root}/${path}`],
  { timeout: 10000 },
);
```

This is slightly more code but avoids conflating Herdr's logical machine name with DNS/SSH identity. It also avoids exposing an Emacs TCP server. If TCP is used, GNU's server documentation warns that TCP sockets do not have filesystem permissions and relies on an authorization key in the server file; the randomly generated key is the recommended mode. The fixed GNU source is stronger: it calls remote connections “very dangerous” because server-client communication, including authentication, is unencrypted; it says a static key weakens security and is sent in clear text; and the client protocol accepts `-eval EXPR`. Possession of a forwarded socket or server/auth file is therefore effectively code-execution authority inside the user's Emacs session. Keep TCP on localhost behind SSH forwarding, preserve owner-only permissions, treat the server file as a secret, and never accept user-controlled eval input in this file-opening action.

On MS-Windows, GNU's documentation says `--socket-name` is unsupported and frame/display behavior differs. Herdr's Files mod itself supports Windows paths and already uses slash joining, but the executable may need to be an explicit path such as `C:/.../emacsclientw.exe` if it is not on `PATH`. Validate this on the target machine rather than adding shell quoting.

## Implementation choices and tradeoffs

1. **Replace single-click preview with same-machine `emacsclient` (recommended smallest change).** Two code changes in a clone: add an opener and redirect the row click. It exactly meets “click opens in Emacs,” preserves correct remote locality, and keeps the original folder tree. It removes the built-in preview path from ordinary file clicks, though leaving `show()` in the clone is harmless.
2. **Keep preview and add an explicit “Open in Emacs” control.** This retains shipped behavior and adds a header/button action when `this.file` is set. It requires two interactions and more UI/state code, so it does not literally make the initial file click open Emacs.
3. **Local Emacs plus TRAMP mapping.** Best when Herdr manages remote work but editing must stay in one local Emacs. It needs explicit per-machine configuration and SSH authentication; mapping errors can open the wrong host/path.
4. **Edit the shipped mod directly.** This is fewer immediate keystrokes but not safe or durable: Herdr says it restores shipped files at startup and moves edits aside. It is suitable only as a throwaway experiment, not the implementation.
5. **Shell wrapper script.** A wrapper can centralize socket, display, daemon, or TRAMP policy and leave the mod calling one stable command. This is useful for cross-host policy, but adds another executable/configuration artifact and still requires the cloned mod because Files has no external-opener setting.

## Validation checklist

1. Run `herdr-app check ~/.config/herdr-app/mods/emacs-files`.
2. Confirm the cloned layout references `"mod": "emacs-files"`, not the shipped mod.
3. Ensure an Emacs server is running (`M-x server-start`, `server-mode`, or a daemon, per the GNU manual).
4. Click files whose names contain spaces, apostrophes, parentheses, Chinese characters, and a leading `+` or `-`; verify the exact existing file buffer opens.
5. Click a binary and a file larger than the old preview limit; the external opener should not inherit `readTextFile`'s preview restrictions.
6. Stop the Emacs server and confirm Herdr shows the error toast promptly.
7. If using remote spaces, test one reachable remote machine and one unavailable machine. Verify which host owns the Emacs process and whether the resulting buffer is local or TRAMP-backed.
8. Switch spaces immediately after clicking and confirm the originally clicked path/machine is used.
9. Restart Herdr and confirm the cloned mod/layout remain selected and unchanged.

## Primary sources and command evidence

Herdr (installed, generated first-party sources for version 0.1.16):

- `/Users/bytedance/.config/herdr-app/mods/files/main.js:1-179` — complete Files implementation and click chain.
- `/Users/bytedance/.config/herdr-app/herdr.d.ts:1-29,48-91,123-149,207-269,378-458` — installed `exec`, machine/space/focus, settings, notification, and mod APIs.
- `/Users/bytedance/.config/herdr-app/AGENTS.md:27-58,74-86,176-220,707-745,828-934,1056-1142` — first-party customization, cloning, configuration, validation, execution, and remote-machine guidance.
- `/Users/bytedance/.config/herdr-app/layouts/main.json:136-167` and `/Users/bytedance/.config/herdr-app/mods/files/mod.json:1` — current layout wiring and lack of opener props.
- First-party local command evidence: `herdr-app --version` returned `herdr-app 0.1.16`; `herdr-app commands` lists both `layout.clone` and `mod.clone`.

GNU Emacs (official):

- [Invoking emacsclient](https://www.gnu.org/software/emacs/manual/html_node/emacs/Invoking-emacsclient.html) — `emacsclient FILE`, server requirement, normal wait-until-finished behavior, existing/new frame behavior.
- [emacsclient Options](https://www.gnu.org/software/emacs/manual/html_node/emacs/emacsclient-Options.html) — `--no-wait`, `--alternate-editor`, `--create-frame`, `--socket-name`, `--server-file`, `--display`, `--tramp`, and GNU's socket/TCP forwarding examples.
- [TCP Emacs server](https://www.gnu.org/software/emacs/manual/html_node/emacs/TCP-Emacs-server.html) — TCP server files, authorization keys, permissions, and remote client connections.
- [Remote Files (TRAMP)](https://www.gnu.org/software/emacs/manual/html_node/emacs/Remote-Files.html) — official remote file-name model used by local Emacs.
- GNU Emacs source pinned at commit `abc45ea6427404e4b0583ad58068067031878809`: [`emacsclient` usage/argv](https://github.com/emacs-mirror/emacs/blob/abc45ea6427404e4b0583ad58068067031878809/lib-src/emacsclient.c#L688-L706), [cwd transmission](https://github.com/emacs-mirror/emacs/blob/abc45ea6427404e4b0583ad58068067031878809/lib-src/emacsclient.c#L2209-L2238), [position parsing and absolute-path handling](https://github.com/emacs-mirror/emacs/blob/abc45ea6427404e4b0583ad58068067031878809/lib-src/emacsclient.c#L2306-L2320), [server-side cwd binding](https://github.com/emacs-mirror/emacs/blob/abc45ea6427404e4b0583ad58068067031878809/lisp/server.el#L1473-L1483), and [TRAMP client behavior](https://github.com/emacs-mirror/emacs/blob/abc45ea6427404e4b0583ad58068067031878809/doc/emacs/misc.texi#L2293-L2336).
- Security-critical fixed source: [`server.el` remote-connection warning](https://github.com/emacs-mirror/emacs/blob/abc45ea6427404e4b0583ad58068067031878809/lisp/server.el#L103-L110), [static-key and clear-text warning](https://github.com/emacs-mirror/emacs/blob/abc45ea6427404e4b0583ad58068067031878809/lisp/server.el#L144-L161), and [`-eval EXPR` protocol support](https://github.com/emacs-mirror/emacs/blob/abc45ea6427404e4b0583ad58068067031878809/lisp/server.el#L1101-L1106).
- First-party local command evidence: `emacsclient --version` returned `emacsclient 32.0.50`; `emacsclient --help` states `Usage: emacsclient [OPTIONS] FILE...`, accepts `+LINE[:COLUMN]`, and lists `--no-wait`, `--create-frame`, `--alternate-editor`, `--socket-name`, `--server-file`, `--display`, and `--tramp`. Installed GNU Info nodes `Invoking emacsclient`, `emacsclient Options`, and `TCP Emacs server` provided the same manual content used above.

The GNU web URLs are the official public counterparts of the installed GNU Info manual consulted locally; no behavior claim here depends on a third-party article.
