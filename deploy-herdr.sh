#!/usr/bin/env bash
# deploy-herdr.sh — 部署 Herdr app 子系统、原生 Agent launcher 与七个角色模板。
# 兼容 macOS 自带 bash 3.2 与 Linux bash。

set -euo pipefail

usage() {
  cat <<EOF
用法: $0 [选项]

  无选项            部署并切换到 emacs-main layout
  -n, --dry-run     只预览，不修改文件或切换 layout
  --no-switch       部署后不切换到 emacs-main layout
  --simple-only     仅部署轻量 launcher、角色配置、七个角色模板与配置面板
  --models-only     --simple-only 的兼容名称
  -h, --help        显示本帮助

所有目标先完成 preflight，再执行写入。内容不同的同名文件、指向其他来源的链接
和目录一律保留并报错，不覆盖。旧 dev/review/test 与 bug-* 模板只有在链接目标或
内容摘要与本仓库已知版本完全一致时才退役；无法证明归属的条目保留并告警。

目标目录:
  Herdr app         ${HERDR_APP_HOME:-~/.config/herdr-app}
  Herdr mods        ${HERDR_MODS_DIR:-<Herdr app>/mods}
  Herdr layouts     ${HERDR_LAYOUTS_DIR:-<Herdr app>/layouts}
  Herdr core        ${HERDR_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/herdr-core}
  Role templates    ${HERDR_TEMPLATES_DIR:-<Herdr core>/templates}
EOF
}

DRY_RUN=0
NO_SWITCH=0
MODELS_ONLY=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    -n|--dry-run) DRY_RUN=1 ;;
    --no-switch)  NO_SWITCH=1 ;;
    --simple-only|--models-only) MODELS_ONLY=1 ;;
    -h|--help)    usage; exit 0 ;;
    *)            printf '未知参数: %s\n\n' "$1" >&2; usage >&2; exit 1 ;;
  esac
  shift
done

REPO_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODS_SRC="$REPO_DIR/config/herdr-mod"
LAYOUTS_SRC="$REPO_DIR/config/herdr-layout"
HERDR_APP_SRC="$REPO_DIR/config/herdr-app"
TEMPLATES_SRC="$REPO_DIR/config/herdr-core/templates"
ROLE_TEMPLATE_NAMES="coordinator researcher scope document developer reviewer tester"
# Retired template sources, relative to config/herdr-core. A link is retired only
# when its raw target is exactly one of these paths inside this repository.
RETIRED_TEMPLATE_SOURCES="generic-templates/dev.md generic-templates/review.md generic-templates/test.md templates/bug-analyzer.md templates/bug-committer.md templates/bug-developer.md templates/bug-reviewer.md templates/bug-tester.md"

HERDR_APP_DST="${HERDR_APP_HOME:-$HOME/.config/herdr-app}"
MODS_DST="${HERDR_MODS_DIR:-$HERDR_APP_DST/mods}"
LAYOUTS_DST="${HERDR_LAYOUTS_DIR:-$HERDR_APP_DST/layouts}"
HERDR_KEYS_DST="${HERDR_KEYS_FILE:-$HERDR_APP_DST/keys.json}"
HERDR_PROGRAMS_DST="${HERDR_PROGRAMS_FILE:-$HERDR_APP_DST/programs.json}"
HERDR_CORE_DST="${HERDR_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/herdr-core}"
TEMPLATES_DST="${HERDR_TEMPLATES_DIR:-$HERDR_CORE_DST/templates}"
MODEL_POLICY_DST="${OPCFLOW_AGENTS_ROLE_CONFIG:-${OPCFLOW_MODEL_POLICY_DST:-${XDG_CONFIG_HOME:-$HOME/.config}/opcflow/agents_role.toml}}"
MODEL_BIN_DIR="${OPCFLOW_MODEL_BIN_DIR:-$HOME/.local/bin}"

step() { printf '\n==> %s\n' "$*"; }
done_() { printf '    [ok]   %s\n' "$*"; }
skip_() { printf '    [skip] %s\n' "$*"; }
warn() { printf '    [warn] %s\n' "$*"; }

do_mkdir() { if [ "$DRY_RUN" -eq 0 ]; then mkdir -p "$1"; else printf '    mkdir -p %s\n' "$1"; fi; }
do_rm() { if [ "$DRY_RUN" -eq 0 ]; then rm "$1"; else printf '    rm %s\n' "$1"; fi; }
do_ln() { if [ "$DRY_RUN" -eq 0 ]; then ln -s "$1" "$2"; else printf '    ln -s %s %s\n' "$1" "$2"; fi; }

if ! command -v python3 >/dev/null 2>&1; then
  printf 'Herdr 部署需要 python3。\n' >&2
  exit 10
fi

link_path() {
  local target="$1" dst="$2" label="$3"
  if [ -L "$dst" ]; then
    if [ "$(readlink "$dst")" = "$target" ]; then
      skip_ "$label 已链接"
      return
    fi
    do_rm "$dst"
    do_ln "$target" "$dst"
    done_ "$label 重新链接 -> $dst"
  elif [ -e "$dst" ]; then
    warn "跳过 $label：目标已存在且不是软链接（$dst）"
  else
    do_ln "$target" "$dst"
    done_ "$label -> $dst"
  fi
}

link_file_path() {
  local target="$1" dst="$2" label="$3"
  if [ -L "$dst" ]; then
    if [ "$(readlink "$dst")" = "$target" ]; then
      skip_ "$label 已链接"
      return
    fi
    do_rm "$dst"
    do_ln "$target" "$dst"
    done_ "$label 重新链接 -> $dst"
  elif [ -f "$dst" ] && cmp -s "$target" "$dst"; then
    do_rm "$dst"
    do_ln "$target" "$dst"
    done_ "$label 接管相同内容 -> $dst"
  elif [ -e "$dst" ]; then
    warn "跳过 $label：目标已存在且内容不同或不是普通文件（$dst）"
  else
    do_ln "$target" "$dst"
    done_ "$label -> $dst"
  fi
}

# Every directory this deployment writes into must be usable: the directory and
# each of its ancestors either do not exist yet or resolve to a directory.
preflight_directory() {
  local path="$1" probe parent
  probe="$path"
  while :; do
    if { [ -L "$probe" ] || [ -e "$probe" ]; } && [ ! -d "$probe" ]; then
      printf '部署目标不是可用的目录，未写入任何内容: %s\n' "$probe" >&2
      exit 2
    fi
    parent="$(dirname "$probe")"
    [ "$parent" = "$probe" ] && break
    probe="$parent"
  done
}

# The launcher link may be replaced only when it is exactly the current
# repository link or the recognized legacy repository link.
preflight_launcher_link() {
  local dst="$1" current="$2" legacy="$3" raw
  if [ -L "$dst" ]; then
    raw="$(readlink "$dst")"
    if [ "$raw" != "$current" ] && [ "$raw" != "$legacy" ]; then
      printf '原生 launcher 部署目标是指向其他来源的链接，未覆盖: %s\n' "$dst" >&2
      exit 2
    fi
  elif [ -e "$dst" ]; then
    if [ ! -f "$dst" ] || ! cmp -s "$current" "$dst"; then
      printf '原生 launcher 部署目标存在不同内容或不是普通文件，未覆盖: %s\n' "$dst" >&2
      exit 2
    fi
  fi
}

# A destination that is a link to another source is never replaced.
preflight_foreign_link() {
  local dst="$1" owner="$2" label="$3"
  if [ -L "$dst" ] && [ "$(readlink "$dst")" != "$owner" ]; then
    printf '%s目标是指向其他来源的链接，未覆盖: %s\n' "$label" "$dst" >&2
    exit 2
  fi
}

file_digest() {
  python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$1"
}

# Last content this repository shipped for each retired template name. A regular
# file is retired only when its digest is one of these values.
retired_template_digests() {
  case "$1" in
    bug-analyzer.md)  echo "d5d0567583b03861855d7a84e2f032ed0af07f4871aa6e95dc7bdc862fcc2000" ;;
    bug-committer.md) echo "73daa082d31fdde87147f2f1628b8a8c82ea58ddf217e4930920dad58ec8389e" ;;
    bug-developer.md) echo "431412e2ac23b0b0ad1115103198d0b5d777d8f22f833d3191c2b8ea59f8f2a8" ;;
    bug-reviewer.md)  echo "3691fafe1fde13c8617659f0fef2acf339edc8e689d4424fde558cddeda3394a" ;;
    bug-tester.md)    echo "07f49343453ba166bf2d66aa43d36122754840696bb3b551b71e3c22abcb6feb" ;;
    dev.md)           echo "3b07911883a0307549f6586a999b11e2c52af9557d2efddb5543cab4bd0b2716 328fa7d35a40a75c8ed4f6b956e8e38a322a0915e0b6e8f4f49201a582364518" ;;
    review.md)        echo "bd9a89d1758e77cf8cdc2de46a78b3903ca3a47f0a08b5158e8c1f8032cfb202 eb7498351c3dfa339ec318f63740bfb83b2e5207208af4c6f157982bc7096a2f" ;;
    test.md)          echo "ae8f9ceccc109131fb05783c021433f5e7520d72f4d9a0890ab8f6562191dc1e a8af4124543c5dcbc61d9c43cb81fa71db11673061ab6004bf7072165eabbd92" ;;
    *)                echo "" ;;
  esac
}

# Print the repository-relative source when a link's raw target is exactly a
# known retired repository source inside this checkout; otherwise print nothing.
retired_template_link_source() {
  local dst="$1" raw relative
  [ -L "$dst" ] || return 0
  raw="$(readlink "$dst")"
  for relative in $RETIRED_TEMPLATE_SOURCES; do
    if [ "$raw" = "$REPO_DIR/config/herdr-core/$relative" ]; then
      echo "$relative"
      return 0
    fi
  done
}

# Classify one obsolete entry: "link" or "file" when this repository can prove
# it is an unmodified retired entry, otherwise "preserve: REASON".
retired_template_verdict() {
  local dst="$1" name="$2" digest expected
  if [ -L "$dst" ]; then
    if [ -n "$(retired_template_link_source "$dst")" ]; then
      echo "link"
    else
      echo "preserve: 链接指向其他来源"
    fi
  elif [ -f "$dst" ]; then
    digest="$(file_digest "$dst")"
    for expected in $(retired_template_digests "$name"); do
      if [ "$digest" = "$expected" ]; then
        echo "file"
        return 0
      fi
    done
    echo "preserve: 内容与本仓库已知版本不同"
  else
    echo "preserve: 不是普通文件或链接"
  fi
}

# Reject a role-template collision before any deploy write. A target may be
# replaced only when it is already this repository's exact link, or a regular
# file whose content is byte-identical to the repository source.
preflight_role_template() {
  local src="$1" dst="$2"
  if [ -L "$dst" ]; then
    if [ "$(readlink "$dst")" != "$src" ]; then
      printf '角色模板目标是指向其他来源的链接，未覆盖: %s\n' "$dst" >&2
      exit 2
    fi
  elif [ -e "$dst" ]; then
    if [ ! -f "$dst" ] || ! cmp -s "$src" "$dst"; then
      printf '角色模板目标存在不同内容或不是普通文件，未覆盖: %s\n' "$dst" >&2
      exit 2
    fi
  fi
}

# Retire only the obsolete dev/review/test and bug-* entries this repository can
# prove it owns. Everything else is preserved and reported, never cleaned up.
retire_obsolete_templates() {
  local name dst verdict
  for name in dev.md review.md test.md bug-analyzer.md bug-committer.md bug-developer.md bug-reviewer.md bug-tester.md; do
    dst="$TEMPLATES_DST/$name"
    { [ -e "$dst" ] || [ -L "$dst" ]; } || continue
    verdict="$(retired_template_verdict "$dst" "$name")"
    case "$verdict" in
      link|file)
        do_rm "$dst"
        done_ "退役已确认属于本仓库的旧模板: $dst"
        ;;
      *)
        warn "保留无法确认归属的旧模板，需人工确认后处理: $dst（${verdict#preserve: }）"
        ;;
    esac
  done
  for dst in "$TEMPLATES_DST"/bug-*.md; do
    { [ -e "$dst" ] || [ -L "$dst" ]; } || continue
    case " bug-analyzer.md bug-committer.md bug-developer.md bug-reviewer.md bug-tester.md " in
      *" ${dst##*/} "*) continue ;;
    esac
    warn "保留未知的 bug-* 模板，需人工确认后处理: $dst"
  done
  for dst in "$TEMPLATES_DST"/*.pre-model-policy; do
    [ -e "$dst" ] || continue
    warn "保留旧模板备份，需人工确认后删除: $dst"
  done
}

deploy_role_templates() {
  local name
  [ -d "$TEMPLATES_DST" ] || do_mkdir "$TEMPLATES_DST"
  for name in $ROLE_TEMPLATE_NAMES; do
    link_file_path "$TEMPLATES_SRC/$name.md" "$TEMPLATES_DST/$name.md" "role template: $name"
  done
  retire_obsolete_templates
}

step "部署原生 Agent launcher 与角色配置"
model_tool_src="$REPO_DIR/scripts/agent_launcher.py"
specs_tool_src="$REPO_DIR/scripts/specs.py"
model_policy_src="$REPO_DIR/config/agents-role.example.toml"
if [ ! -f "$model_tool_src" ] || [ ! -f "$model_policy_src" ]; then
  printf '原生 launcher 或角色配置源码缺失\n' >&2
  exit 2
fi
# Validate and preserve existing user configuration before any deployment writes.
if [ -e "$MODEL_POLICY_DST" ] || [ -L "$MODEL_POLICY_DST" ]; then
  PYTHONDONTWRITEBYTECODE=1 python3 - "$REPO_DIR/scripts" "$MODEL_POLICY_DST" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from agent_launcher import _read, _validate
path = Path(sys.argv[2])
_validate(_read(path), path)
PY
fi
# The lightweight deployment owns canonical links for both the configuration
# panel and its toolbar entry. Reject every collision before any deploy write.
for lightweight_name in flow-roles quick-tabs specs; do
  lightweight_src="$MODS_SRC/$lightweight_name"
  lightweight_dst="$MODS_DST/$lightweight_name"
  if [ -d "$lightweight_src" ] && { { [ -e "$lightweight_dst" ] && [ ! -L "$lightweight_dst" ]; } || { [ -L "$lightweight_dst" ] && [ "$(readlink "$lightweight_dst")" != "$lightweight_src" ]; }; }; then
    printf '轻量 Herdr mod 目标已有其他内容或链接，未覆盖: %s\n' "$lightweight_dst" >&2
    exit 2
  fi
done
# Only the retired link owned by this repository is eligible for cleanup.
legacy_policy_dst="$(dirname "$MODEL_POLICY_DST")/agent-model-policy.toml"
legacy_policy_owned=0
if [ "$legacy_policy_dst" != "$MODEL_POLICY_DST" ]; then
  if [ -L "$legacy_policy_dst" ] && [ "$(readlink "$legacy_policy_dst")" = "$REPO_DIR/config/agent-model-policy.toml" ] && [ ! -e "$legacy_policy_dst" ]; then
    legacy_policy_owned=1
  elif [ ! -e "$MODEL_POLICY_DST" ] && [ ! -L "$MODEL_POLICY_DST" ] && { [ -e "$legacy_policy_dst" ] || [ -L "$legacy_policy_dst" ]; }; then
    printf '旧角色配置需先迁移到 schema 3，未修改任何部署目标: %s\n' "$legacy_policy_dst" >&2
    exit 2
  fi
fi
# Reject launcher collisions before changing any deployment path. Only the exact
# current and the recognized legacy repository launcher links may be replaced.
preflight_launcher_link "$MODEL_BIN_DIR/opc-agent-model" "$model_tool_src" "$REPO_DIR/scripts/agent-model-policy.py"
if { [ -L "$MODEL_BIN_DIR/opc-specs" ] && [ "$(readlink "$MODEL_BIN_DIR/opc-specs")" != "$specs_tool_src" ]; } || { [ -e "$MODEL_BIN_DIR/opc-specs" ] && [ ! -L "$MODEL_BIN_DIR/opc-specs" ] && { [ ! -f "$MODEL_BIN_DIR/opc-specs" ] || ! cmp -s "$specs_tool_src" "$MODEL_BIN_DIR/opc-specs"; }; }; then
  printf 'specs CLI 部署目标已有其他内容或链接，未覆盖: %s\n' "$MODEL_BIN_DIR/opc-specs" >&2
  exit 2
fi
# Every directory written by this mode must be usable before the first write.
preflight_directory "$MODEL_BIN_DIR"
preflight_directory "$(dirname "$MODEL_POLICY_DST")"
preflight_directory "$TEMPLATES_DST"
for lightweight_name in flow-roles quick-tabs specs; do
  if [ -d "$MODS_SRC/$lightweight_name" ]; then
    preflight_directory "$MODS_DST"
    break
  fi
done
if [ "$MODELS_ONLY" -eq 0 ]; then
  if [ -d "$MODS_SRC" ]; then
    preflight_directory "$MODS_DST"
    for src in "$MODS_SRC"/*/; do
      [ -d "$src" ] || continue
      name="${src%/}"; name="${name##*/}"
      preflight_foreign_link "$MODS_DST/$name" "$MODS_SRC/$name" "Herdr mod "
    done
  fi
  if [ -d "$LAYOUTS_SRC" ]; then
    preflight_directory "$LAYOUTS_DST"
    for src in "$LAYOUTS_SRC"/*.json; do
      [ -f "$src" ] || continue
      preflight_foreign_link "$LAYOUTS_DST/${src##*/}" "$src" "Herdr layout "
    done
  fi
  # The merged app files are rewritten in place; a link or other file type is kept.
  preflight_directory "$(dirname "$HERDR_PROGRAMS_DST")"
  for app_file in "$HERDR_KEYS_DST" "$HERDR_PROGRAMS_DST"; do
    if [ -L "$app_file" ] || { [ -e "$app_file" ] && [ ! -f "$app_file" ]; }; then
      printf 'Herdr app 配置目标是链接或不是普通文件，未覆盖: %s\n' "$app_file" >&2
      exit 2
    fi
  done
fi
for template_name in $ROLE_TEMPLATE_NAMES; do
  template_src="$TEMPLATES_SRC/$template_name.md"
  if [ ! -f "$template_src" ]; then
    printf '角色模板源码缺失: %s\n' "$template_src" >&2
    exit 2
  fi
  preflight_role_template "$template_src" "$TEMPLATES_DST/$template_name.md"
done
[ -d "$MODEL_BIN_DIR" ] || do_mkdir "$MODEL_BIN_DIR"
[ -d "$(dirname "$MODEL_POLICY_DST")" ] || do_mkdir "$(dirname "$MODEL_POLICY_DST")"
link_file_path "$model_tool_src" "$MODEL_BIN_DIR/opc-agent-model" "native agent launcher"
link_file_path "$specs_tool_src" "$MODEL_BIN_DIR/opc-specs" "specs local backend"
if [ -e "$MODEL_POLICY_DST" ] || [ -L "$MODEL_POLICY_DST" ]; then
  skip_ "保留现有 schema 3 角色配置: $MODEL_POLICY_DST"
else
  link_file_path "$model_policy_src" "$MODEL_POLICY_DST" "agent role configuration"
fi

if [ "$legacy_policy_owned" -eq 1 ]; then
  do_rm "$legacy_policy_dst"
  done_ "清理仓库所有的旧失效配置链接: $legacy_policy_dst"
fi

if [ "$MODELS_ONLY" -eq 1 ]; then
  for lightweight_name in flow-roles quick-tabs specs; do
    lightweight_src="$MODS_SRC/$lightweight_name"
    lightweight_dst="$MODS_DST/$lightweight_name"
    if [ -d "$lightweight_src" ]; then
      [ -d "$MODS_DST" ] || do_mkdir "$MODS_DST"
      link_path "$lightweight_src" "$lightweight_dst" "轻量 mod: $lightweight_name"
    fi
  done
  deploy_role_templates
  done_ "原生 launcher 部署完成；未启动 agent 或切换 layout"
  exit 0
fi

step "部署 Herdr mods"
printf '    源:   %s\n    目标: %s\n' "$MODS_SRC" "$MODS_DST"
if [ -d "$MODS_SRC" ]; then
  retired_markdown_mod="$MODS_DST/remote-markdown-link"
  if [ -L "$retired_markdown_mod" ] && [ "$(readlink "$retired_markdown_mod")" = "$MODS_SRC/remote-markdown-link" ]; then
    do_rm "$retired_markdown_mod"
    done_ "移除已退役的 remote-markdown-link 链接"
  fi
  if [ -f "$MODS_SRC/emacs-terminal-link/sync-editor.sh" ]; then
    if [ "$DRY_RUN" -eq 0 ]; then
      sh "$MODS_SRC/emacs-terminal-link/sync-editor.sh"
    else
      printf '    同步 Files 的共享 Emacs 策略包\n'
    fi
  fi
  [ -d "$MODS_DST" ] || do_mkdir "$MODS_DST"
  for src in "$MODS_SRC"/*/; do
    [ -d "$src" ] || continue
    name="${src%/}"; name="${name##*/}"
    [ -f "$src/mod.json" ] || warn "$name 缺少 mod.json"
    link_path "$MODS_SRC/$name" "$MODS_DST/$name" "mod: $name"
  done
else
  warn "未找到 config/herdr-mod"
fi

step "部署 Herdr layouts"
printf '    源:   %s\n    目标: %s\n' "$LAYOUTS_SRC" "$LAYOUTS_DST"
if [ -d "$LAYOUTS_SRC" ]; then
  [ -d "$LAYOUTS_DST" ] || do_mkdir "$LAYOUTS_DST"
  for src in "$LAYOUTS_SRC"/*.json; do
    [ -f "$src" ] || continue
    name="${src##*/}"
    link_path "$src" "$LAYOUTS_DST/$name" "layout: ${name%.json}"
  done
else
  warn "未找到 config/herdr-layout"
fi

step "部署 Herdr 角色模板"
printf '    源:   %s\n    目标: %s\n' "$TEMPLATES_SRC" "$TEMPLATES_DST"
deploy_role_templates

step "合并 Herdr 快捷键"
keys_src="$HERDR_APP_SRC/keys.json"
printf '    源:   %s\n    目标: %s\n' "$keys_src" "$HERDR_KEYS_DST"
if [ ! -f "$keys_src" ]; then
  warn "未找到 config/herdr-app/keys.json"
elif [ ! -f "$HERDR_KEYS_DST" ]; then
  warn "未找到 $HERDR_KEYS_DST；请先启动一次 herdr-app"
elif ! command -v python3 >/dev/null 2>&1; then
  warn "未找到 python3，无法安全合并 keys.json"
elif [ "$DRY_RUN" -eq 1 ]; then
  printf '    merge-json %s -> %s（只补缺失项，保留冲突）\n' "$keys_src" "$HERDR_KEYS_DST"
else
  python3 - "$keys_src" "$HERDR_KEYS_DST" <<'PY'
import json
import os
import shutil
import stat
import sys
import tempfile

src_path, dst_path = sys.argv[1:]
with open(src_path, encoding="utf-8") as f:
    source = json.load(f)
with open(dst_path, encoding="utf-8") as f:
    target = json.load(f)

added = []
conflicts = []

def merge_missing(dst, src, path=()):
    for key, value in src.items():
        key_path = path + (key,)
        if key not in dst:
            dst[key] = value
            added.append(".".join(key_path))
        elif isinstance(dst[key], dict) and isinstance(value, dict):
            merge_missing(dst[key], value, key_path)
        elif dst[key] != value:
            conflicts.append(".".join(key_path))

merge_missing(target, source)
if added:
    backup_path = dst_path + ".opcflow-backup"
    shutil.copy2(dst_path, backup_path)
    dst_dir = os.path.dirname(dst_path) or "."
    fd, temp_path = tempfile.mkstemp(prefix=".keys.json.", dir=dst_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(target, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(temp_path, stat.S_IMODE(os.stat(dst_path).st_mode))
        os.replace(temp_path, dst_path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
    print("    [ok]   新增快捷键: " + ", ".join(added))
else:
    print("    [skip] 快捷键配置已存在")
for key_path in conflicts:
    print("    [warn] 保留已有冲突配置: " + key_path)
PY
fi

step "合并 Herdr program 配置"
programs_src="$HERDR_APP_SRC/programs.json"
printf '    源:   %s\n    目标: %s\n' "$programs_src" "$HERDR_PROGRAMS_DST"
if [ ! -f "$programs_src" ]; then
  warn "未找到 config/herdr-app/programs.json"
elif [ "$DRY_RUN" -eq 1 ]; then
  printf '    merge-json %s -> %s（只补缺失项，保留冲突）\n' "$programs_src" "$HERDR_PROGRAMS_DST"
elif ! command -v python3 >/dev/null 2>&1; then
  warn "未找到 python3，无法安全合并 programs.json"
else
  python3 - "$programs_src" "$HERDR_PROGRAMS_DST" <<'PY'
import json
import os
import stat
import sys
import tempfile

src_path, dst_path = sys.argv[1:]
with open(src_path, encoding="utf-8") as f:
    source = json.load(f)
try:
    with open(dst_path, encoding="utf-8") as f:
        target = json.load(f)
except FileNotFoundError:
    target = {}

if not isinstance(source, dict) or not isinstance(target, dict):
    raise SystemExit("programs.json must contain a JSON object")

added = []
conflicts = []

def merge_missing(dst, src, path=()):
    for key, value in src.items():
        key_path = path + (key,)
        if key not in dst:
            dst[key] = value
            added.append(".".join(key_path))
        elif isinstance(dst[key], dict) and isinstance(value, dict):
            merge_missing(dst[key], value, key_path)
        elif dst[key] != value:
            conflicts.append(".".join(key_path))

merge_missing(target, source)
if added:
    dst_dir = os.path.dirname(dst_path) or "."
    os.makedirs(dst_dir, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".programs.json.", dir=dst_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(target, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.chmod(temp_path, stat.S_IMODE(os.stat(dst_path).st_mode) if os.path.exists(dst_path) else 0o600)
        os.replace(temp_path, dst_path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
    print("    [ok]   新增 program 配置: " + ", ".join(added))
else:
    print("    [skip] program 配置已存在")
for key_path in conflicts:
    print("    [warn] 保留已有冲突配置: " + key_path)
PY
fi

step "切换到 emacs-main layout"
if [ "$NO_SWITCH" -eq 1 ]; then
  skip_ "已用 --no-switch 跳过"
elif [ "$DRY_RUN" -eq 1 ]; then
  printf '    herdr-app do layout.switch %s\n' "'{\"name\":\"emacs-main\"}'"
elif ! command -v herdr-app >/dev/null 2>&1; then
  warn "未找到 herdr-app；部署已完成，请稍后手动切换到 emacs-main"
elif herdr-app do layout.switch '{"name":"emacs-main"}'; then
  done_ "已切换到 emacs-main"
else
  warn "layout 切换失败；可在 Herdr 中手动选择 emacs-main"
fi

if [ "$DRY_RUN" -eq 1 ]; then
  printf '\nHerdr deploy 预览完成，未修改文件。\n'
else
  printf '\nHerdr deploy 完成。\n'
fi
