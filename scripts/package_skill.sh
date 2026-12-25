#!/usr/bin/env bash
# 把执行 Skill 所需的最少文件打包成 zip。
#
# 包内每个 Skill 各自占一个独立子目录；共享运行脚本只放一份在 ll-runtime/scripts/，
# 其余 Skill 通过相对路径 ../ll-runtime/scripts/cli.py 复用。附带 MANIFEST.json，结果可复现。
#
# 用法：
#   bash scripts/package_skill.sh
#   bash scripts/package_skill.sh --output /tmp/ai-learning-loop.zip
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILL_DIR="$REPO_ROOT/skill"
PACKAGE_NAME="ai-learning-loop"
PACKAGE_VERSION="1.0.0"
DEFAULT_OUTPUT="$REPO_ROOT/dist/${PACKAGE_NAME}-skill.zip"
MANIFEST_NAME="MANIFEST.json"
# 固定时间戳与权限，保证同样的输入产出字节一致的 zip。
FIXED_MTIME="200001010000.00"
FIXED_MODE="644"

usage() {
  cat <<EOF
Usage: package_skill.sh [-o|--output PATH]

把 5 个业务 Skill 与 1 个共享运行时 Skill 各自打包为独立子目录，
Python 脚本只存放在 ll-runtime/scripts/ 一份，外加 MANIFEST.json 清单。测试与缓存文件不打包。

Options:
  -o, --output PATH  输出 zip 路径（默认：dist/${PACKAGE_NAME}-skill.zip）
  -h, --help         显示本帮助
EOF
}

fail() {
  echo "打包失败：$*" >&2
  exit 1
}

OUTPUT="$DEFAULT_OUTPUT"
while [[ $# -gt 0 ]]; do
  case "$1" in
    -o|--output)
      [[ $# -ge 2 ]] || { echo "错误：$1 需要一个路径" >&2; usage >&2; exit 2; }
      OUTPUT="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "错误：未知参数 $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

command -v zip >/dev/null 2>&1 || fail "找不到 zip 命令"
command -v sha256sum >/dev/null 2>&1 || fail "找不到 sha256sum 命令"
SKILLS=(ll-runtime ll-parse ll-teach ll-paper-generate ll-paper-grade ll-diagnose)
for required in "${SKILLS[@]}"; do
  [[ -f "$SKILL_DIR/$required/SKILL.md" ]] || fail "找不到 Skill 文档：$SKILL_DIR/$required/SKILL.md"
done

runtime_scripts() {
  find "$SKILL_DIR/scripts" -maxdepth 1 -type f -name "*.py" ! -name "test_*" -printf '%f\n' | LC_ALL=C sort
}

list_files() {
  local skill fname
  for skill in "${SKILLS[@]}"; do
    printf '%s/SKILL.md\n' "$skill"
  done
  while IFS= read -r fname; do
    printf 'll-runtime/scripts/%s\n' "$fname"
  done < <(runtime_scripts)
}

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
STAGE_PKG="$STAGE/$PACKAGE_NAME"
mkdir -p "$STAGE_PKG"

FILES="$(list_files)"
while IFS= read -r rel; do
  [[ -n "$rel" ]] || continue
  if [[ "$rel" == */scripts/* ]]; then
    src="$SKILL_DIR/scripts/${rel##*/scripts/}"
  else
    src="$SKILL_DIR/$rel"
  fi
  [[ -f "$src" ]] || fail "找不到文件：$src"
  mkdir -p "$STAGE_PKG/$(dirname "$rel")"
  cp "$src" "$STAGE_PKG/$rel"
  chmod "$FIXED_MODE" "$STAGE_PKG/$rel"
  touch -t "$FIXED_MTIME" "$STAGE_PKG/$rel"
done <<< "$FILES"

# 生成清单：文件列表 + 版本 + 每个文件的大小与 sha256。
{
  printf '{\n'
  printf '  "name": "%s",\n' "$PACKAGE_NAME"
  printf '  "version": "%s",\n' "$PACKAGE_VERSION"
  printf '  "files": [\n'
  first=1
  while IFS= read -r rel; do
    [[ -n "$rel" ]] || continue
    size="$(wc -c < "$STAGE_PKG/$rel" | tr -d '[:space:]')"
    hash="$(sha256sum "$STAGE_PKG/$rel" | cut -d' ' -f1)"
    if [[ "$first" -eq 0 ]]; then printf ',\n'; fi
    first=0
    printf '    {\n      "path": "%s",\n      "size": %s,\n      "sha256": "%s"\n    }' \
      "$rel" "$size" "$hash"
  done <<< "$FILES"
  printf '\n  ]\n}\n'
} > "$STAGE_PKG/$MANIFEST_NAME"
chmod "$FIXED_MODE" "$STAGE_PKG/$MANIFEST_NAME"
touch -t "$FIXED_MTIME" "$STAGE_PKG/$MANIFEST_NAME"

mkdir -p "$(dirname "$OUTPUT")"
TMP_OUT="$OUTPUT.tmp"
rm -f "$TMP_OUT"
(
  cd "$STAGE"
  {
    printf '%s/%s\n' "$PACKAGE_NAME" "$MANIFEST_NAME"
    while IFS= read -r rel; do
      [[ -n "$rel" ]] || continue
      printf '%s/%s\n' "$PACKAGE_NAME" "$rel"
    done <<< "$FILES"
  } | LC_ALL=C sort | zip -q -X "$TMP_OUT" -@
)
mv "$TMP_OUT" "$OUTPUT"

echo "已打包 $(grep -c '' <<< "$FILES") 个文件：$OUTPUT"
while IFS= read -r rel; do
  [[ -n "$rel" ]] || continue
  echo "  $rel"
done <<< "$FILES"
echo "  $MANIFEST_NAME"
