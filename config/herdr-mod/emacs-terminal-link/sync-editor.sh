#!/bin/sh
# Package one editor implementation inside each Herdr mod's import root.
set -eu
editor_source=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for editor_mod in emacs-files emacs-terminal-menu; do
  editor_package="$editor_source/../$editor_mod/emacs-editor"
  mkdir -p "$editor_package"
  for editor_file in editor.js editor-host.js remote-targets.js; do
    cp "$editor_source/$editor_file" "$editor_package/$editor_file"
  done
done
cp "$editor_source/path-policy.js" "$editor_source/../emacs-terminal-menu/emacs-editor/path-policy.js"
