#!/usr/bin/env bash
set -euo pipefail

# Memory Hub interactive installer (Linux / Docker Compose)
# Selects a multilingual embedding model based on host RAM, configures
# semantic_min_similarity, prepares data/secrets directories, writes compose.yaml,
# and initializes the admin password as a salted scrypt hash (no plaintext file).

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODEL_ARG=""
MIN_SIM_ARG=""
BM_CONFIG=""
PUBLIC_HOST=""
ALLOW_NETS="127.0.0.1/32"
BM_NETWORK=""
NON_INTERACTIVE=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Memory Hub Installer

Usage:
  ./install.sh [options]

Options:
  --model ID_OR_NAME     minilm-l12 | mpnet-base | multilingual-e5-large
  --min-similarity VAL   Default semantic_min_similarity (0.05-0.95)
  --bm-config PATH       Optional path to upstream Basic Memory config.json
  --host HOST:PORT       Public HTTPS host:port for PUBLIC_HOSTS (lowercase)
  --allow-nets CIDRS     Allowed source CIDRs seen by container (default: 127.0.0.1/32)
  --bm-network NAME      Existing Docker network shared with Basic Memory
  --non-interactive      Use flags/defaults without prompting
  --dry-run              Print planned configuration without modifying files
  -h, --help             Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --model) MODEL_ARG="$2"; shift 2 ;;
    --min-similarity) MIN_SIM_ARG="$2"; shift 2 ;;
    --bm-config) BM_CONFIG="$2"; shift 2 ;;
    --host) PUBLIC_HOST="$2"; shift 2 ;;
    --allow-nets) ALLOW_NETS="$2"; shift 2 ;;
    --bm-network) BM_NETWORK="$2"; shift 2 ;;
    --non-interactive) NON_INTERACTIVE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

detect_ram_mb() {
  if [[ -r /proc/meminfo ]]; then
    awk '/MemTotal:/ {print int($2/1024)}' /proc/meminfo
  elif command -v free >/dev/null 2>&1; then
    free -m | awk '/^Mem:/ {print $2}'
  else
    echo 0
  fi
}

RAM_MB="$(detect_ram_mb)"
REC_IDX=1
if [[ "$RAM_MB" -ge 8192 ]]; then
  REC_IDX=3
elif [[ "$RAM_MB" -ge 4096 ]]; then
  REC_IDX=2
else
  REC_IDX=1
fi

echo "============================================"
echo "  Memory Hub Installer"
echo "============================================"
if [[ "$RAM_MB" -gt 0 ]]; then
  echo "Detected system RAM: ${RAM_MB} MB"
fi
echo ""
echo "Select a multilingual embedding model for Basic Memory:"
echo "  1) MiniLM-L12-v2                          (384d, RAM 0.5-1 GB, Disk ~470 MB, rec sim 0.38)"
echo "  2) paraphrase-multilingual-mpnet-base-v2  (768d, RAM 1.2-2 GB, Disk ~1.1 GB, rec sim 0.42)"
echo "  3) intfloat/multilingual-e5-large        (1024d, RAM 2.5-4 GB, Disk ~2.2 GB, rec sim 0.72)"
echo "Recommended for this host: option ${REC_IDX}"
echo ""

MODEL_CHOICE="$MODEL_ARG"
if [[ -z "$MODEL_CHOICE" ]]; then
  if [[ "$NON_INTERACTIVE" -eq 1 ]]; then
    case "$REC_IDX" in
      1) MODEL_CHOICE="minilm-l12" ;;
      2) MODEL_CHOICE="mpnet-base" ;;
      3) MODEL_CHOICE="multilingual-e5-large" ;;
    esac
  else
    read -r -p "Choose model [1-3] (default ${REC_IDX}): " sel
    sel="${sel:-$REC_IDX}"
    case "$sel" in
      1|minilm-l12) MODEL_CHOICE="minilm-l12" ;;
      2|mpnet-base) MODEL_CHOICE="mpnet-base" ;;
      3|multilingual-e5-large) MODEL_CHOICE="multilingual-e5-large" ;;
      *) echo "Invalid selection: $sel" >&2; exit 1 ;;
    esac
  fi
fi

case "$MODEL_CHOICE" in
  minilm-l12|sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2)
    MODEL_NAME="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    MODEL_DIMS=384
    REC_SIM="0.38"
    BM_MEM="1g"
    ;;
  mpnet-base|sentence-transformers/paraphrase-multilingual-mpnet-base-v2)
    MODEL_NAME="sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
    MODEL_DIMS=768
    REC_SIM="0.42"
    BM_MEM="2g"
    ;;
  multilingual-e5-large|intfloat/multilingual-e5-large)
    MODEL_NAME="intfloat/multilingual-e5-large"
    MODEL_DIMS=1024
    REC_SIM="0.72"
    BM_MEM="4g"
    ;;
  *)
    echo "Unsupported model: $MODEL_CHOICE" >&2
    exit 1
    ;;
esac

MIN_SIM="$MIN_SIM_ARG"
if [[ -z "$MIN_SIM" ]]; then
  if [[ "$NON_INTERACTIVE" -eq 1 ]]; then
    MIN_SIM="$REC_SIM"
  else
    read -r -p "Default semantic_min_similarity [0.05-0.95] (default ${REC_SIM}): " sim_in
    MIN_SIM="${sim_in:-$REC_SIM}"
  fi
fi

if [[ "$NON_INTERACTIVE" -eq 0 ]]; then
  [[ -z "$PUBLIC_HOST" ]] && read -r -p "PUBLIC_HOSTS (e.g. hub.local:8444): " PUBLIC_HOST
  [[ -z "$BM_NETWORK" ]] && read -r -p "Existing Basic Memory Docker network (BM_NETWORK): " BM_NETWORK
  read -r -p "ALLOW_NETS (default ${ALLOW_NETS}): " nets_in
  ALLOW_NETS="${nets_in:-$ALLOW_NETS}"
  [[ -z "$BM_CONFIG" ]] && read -r -p "Path to Basic Memory config.json (optional, Enter to skip): " BM_CONFIG
fi

echo ""
echo "Summary:"
echo "  Model:                  ${MODEL_NAME} (${MODEL_DIMS}d)"
echo "  Basic Memory mem_limit: ${BM_MEM}"
echo "  semantic_min_similarity:${MIN_SIM}"
echo "  PUBLIC_HOSTS:           ${PUBLIC_HOST:-<not set>}"
echo "  ALLOW_NETS:             ${ALLOW_NETS}"
echo "  BM_NETWORK:             ${BM_NETWORK:-<not set>}"
echo "  Basic Memory config:    ${BM_CONFIG:-<manual>}"

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo ""
  echo "[dry-run] No files modified."
  exit 0
fi

mkdir -p "$APP_DIR/data" "$APP_DIR/secrets"
chmod 700 "$APP_DIR/data" "$APP_DIR/secrets"

if [[ -n "$BM_CONFIG" && -f "$APP_DIR/scripts/switch_model.py" ]]; then
  python3 "$APP_DIR/scripts/switch_model.py" \
    --bm-config "$BM_CONFIG" \
    --model "$MODEL_NAME" \
    --min-similarity "$MIN_SIM"
else
  echo ""
  echo "Add these settings to your upstream Basic Memory config.json:"
  python3 "$APP_DIR/scripts/switch_model.py" \
    --model "$MODEL_NAME" \
    --min-similarity "$MIN_SIM"
fi

if [[ -n "$PUBLIC_HOST" && -n "$BM_NETWORK" && -f "$APP_DIR/compose.example.yaml" ]]; then
  cat > "$APP_DIR/.env" <<EOF
PUBLIC_HOSTS=${PUBLIC_HOST}
ALLOW_NETS=${ALLOW_NETS}
BM_NETWORK=${BM_NETWORK}
EOF
  chmod 600 "$APP_DIR/.env"
  if [[ ! -f "$APP_DIR/compose.yaml" ]]; then
    cp "$APP_DIR/compose.example.yaml" "$APP_DIR/compose.yaml"
    echo "Created compose.yaml and .env"
  fi
fi

# Seed preferred model & min_similarity into SQLite state DB
python3 - "$APP_DIR" "$MODEL_NAME" "$MIN_SIM" <<'PY'
import sys
from pathlib import Path
root = Path(sys.argv[1])
sys.path.insert(0, str(root))
from hub.store import HubStore
store = HubStore(root / "data" / "hub.db", clear_sessions=False)
try:
    store.set_preferred_model(sys.argv[2])
    store.set_min_similarity(float(sys.argv[3]))
finally:
    store.close()
print("Saved search preferences to data/hub.db")
PY

if [[ "$NON_INTERACTIVE" -eq 0 ]]; then
  echo ""
  read -r -p "Set initial administrator password now (stored as scrypt hash)? [Y/n]: " set_pw
  if [[ ! "${set_pw:-Y}" =~ ^[Nn]$ ]]; then
    python3 "$APP_DIR/scripts/reset_password.py" --state-db "$APP_DIR/data/hub.db"
  fi
  echo ""
  echo "Before starting, place reader, pg.crt, server.crt, and server.key in ./secrets/"
  echo "Then start Memory Hub with: docker compose up -d --build"
fi

echo "Done."
