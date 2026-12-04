#!/usr/bin/env bash
# Build a self-installing pulse-<version>.run from this folder.
# Usage: ./make-run.sh 1.8.3
set -e
V="${1:?usage: ./make-run.sh <version>}"
HERE="$(cd "$(dirname "$0")" && pwd)"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/pulse"
tar -C "$HERE" --exclude=.git --exclude='__pycache__' --exclude='*.run' -cf - . | tar -C "$T/pulse" -xf -
OUT="$HERE/pulse-$V.run"
{
  printf '#!/usr/bin/env bash\n# Pulse %s installer. Run it with:  bash pulse-%s.run\n' "$V" "$V"
  cat <<'HDR'
set -e
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
awk 'f{print} /^__PAYLOAD__$/{f=1}' "$0" | base64 -d | tar -xz -C "$T"
bash "$T/pulse/install.sh"
exit 0
__PAYLOAD__
HDR
  tar -C "$T" -cz pulse | base64
} > "$OUT"
chmod +x "$OUT"
echo "Built $OUT"
