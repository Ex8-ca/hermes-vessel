#!/usr/bin/env bash
# Hermes Vessel - Local voice: install everything on one Linux box with an NVIDIA GPU (16 GB or more).
#
#   tools/local_voice/install.sh [--dir DIR] [--listen ADDR] [--quant auto|nf4|none] [--no-services]
#
# Installs, under DIR (default ~/vessel-local-voice):
#   - the duplex voice worker (MiniCPM-o 4.5, pinned revision; 4-bit on cards under 24 GB)   port 8797
#   - speech-to-text (faster-whisper "turbo", int8)                                          port 8798
#   - the hand-off model (MiniCPM5-2B fine-tune, GGUF, CPU) in llama.cpp's llama-server       port 8799
# and three systemd user services (vessel-local-voice, -stt, -router) sharing one random token.
# Nothing here runs at call time except those three servers; all downloads are pinned and happen now.
#
# Needs: Linux x86-64, an NVIDIA driver for CUDA 12.8 (nvidia-smi), uv (https://docs.astral.sh/uv/), curl,
# ~30 GB of disk, and 16 GB of GPU memory with nothing else on the card.
set -euo pipefail

DIR="$HOME/vessel-local-voice"
LISTEN="127.0.0.1"
QUANT="auto"
SERVICES=1
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    --listen) LISTEN="$2"; shift 2 ;;
    --quant) QUANT="$2"; shift 2 ;;
    --no-services) SERVICES=0; shift ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)"; exit 2 ;;
  esac
done

# Pinned sources (bump deliberately, after testing).
VOICE_REPO="openbmb/MiniCPM-o-4_5"
VOICE_REV="eb4141de24550a3a1a4082f718be58f46b761728"
HANDOFF_REPO="BurtleLife/vessel-handoff-MiniCPM5-2B"
HANDOFF_REV="6b2d78bd1891f96f4c10cae8808f15615ed12d97"
VOICES_REPO="BurtleLife/vessel-local-voices"  # reference voices: VCTK/LibriTTS-R (CC BY 4.0), Kokoro (Apache-2.0)
VOICES_REV="a7ba041e19594458785868441783d6b0934fc4f3"
HANDOFF_FILE="MiniCPM5-2B-vessel-handoff-Q6_K.gguf"
LLAMA_TAG="b12177"
LLAMA_TGZ="llama-${LLAMA_TAG}-bin-ubuntu-x64.tar.gz"
LLAMA_SHA256="5d936162de06187654d1353fe94d65390904f1c67cd1a887023dbc9b0b207284"
HERE="$(cd "$(dirname "$0")" && pwd)"

say() { printf '\n== %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)-$(uname -m)" = "Linux-x86_64" ] || die "Linux x86-64 only"
command -v nvidia-smi >/dev/null || die "no nvidia-smi: install the NVIDIA driver first"
command -v uv >/dev/null || die "uv is required: see https://docs.astral.sh/uv/getting-started/installation/"
command -v curl >/dev/null || die "curl is required"
GPU_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1 | tr -d ' ')
[ "${GPU_MB:-0}" -ge 15000 ] || die "the GPU has ${GPU_MB} MB; the local voice needs about 16 GB"
if [ "$QUANT" = "auto" ]; then
  if [ "$GPU_MB" -ge 23000 ]; then QUANT="none"; else QUANT="nf4"; fi
fi
MAX_GIB=0
# Leave ~2.9 GB for speech-to-text and CUDA overhead: 13.0 GiB on a 16 GB card, where the voice peaks at 12.6.
[ "$QUANT" = "nf4" ] && MAX_GIB=$(awk -v mb="$GPU_MB" 'BEGIN { printf "%.1f", int((mb - 2900) / 1024 * 10) / 10 }')
say "GPU: ${GPU_MB} MB -> voice model precision: $QUANT${MAX_GIB:+ (capped at ${MAX_GIB} GiB)}"

mkdir -p "$DIR"
cd "$DIR"

say "Python environment ($DIR/.venv)"
[ -d .venv ] || env -u PYTHONPATH uv venv -q --python 3.10 .venv
PY="$DIR/.venv/bin/python"
env -u PYTHONPATH uv pip install -q --python "$PY" "torch==2.8.0" "torchaudio==2.8.0" \
  --index-url https://download.pytorch.org/whl/cu128
env -u PYTHONPATH uv pip install -q --python "$PY" "transformers==4.51.0" "accelerate>=1.0,<2" \
  "minicpmo-utils[all]>=1.0.5,<=1.0.6" "bitsandbytes>=0.46,<1" librosa soundfile "aiohttp>=3.9,<4" \
  "setuptools<81" "faster-whisper==1.2.1" "huggingface_hub>=0.34,<2"
env -u PYTHONPATH "$PY" -c "import torch; assert torch.cuda.is_available(), 'CUDA not available to torch'; print('torch', torch.__version__, torch.cuda.get_device_name(0))"

say "Voice model ($VOICE_REPO @ ${VOICE_REV:0:10}, ~19 GB)"
env -u PYTHONPATH "$DIR/.venv/bin/hf" download "$VOICE_REPO" --revision "$VOICE_REV" --local-dir "$DIR/MiniCPM-o-4_5" \
  --exclude "*.mp4" >/dev/null

say "Hand-off model ($HANDOFF_REPO @ ${HANDOFF_REV:0:10})"
env -u PYTHONPATH "$DIR/.venv/bin/hf" download "$HANDOFF_REPO" "$HANDOFF_FILE" --revision "$HANDOFF_REV" \
  --local-dir "$DIR/handoff" >/dev/null

say "llama.cpp $LLAMA_TAG (CPU build, checksum-verified)"
if [ ! -x "$DIR/llama.cpp/llama-server" ]; then
  curl -fsSL -o "$DIR/$LLAMA_TGZ" "https://github.com/ggml-org/llama.cpp/releases/download/$LLAMA_TAG/$LLAMA_TGZ"
  echo "$LLAMA_SHA256  $DIR/$LLAMA_TGZ" | sha256sum -c --quiet - || die "llama.cpp download failed its checksum"
  mkdir -p "$DIR/llama.cpp.tmp"
  tar -xzf "$DIR/$LLAMA_TGZ" -C "$DIR/llama.cpp.tmp"
  SERVER=$(find "$DIR/llama.cpp.tmp" -name llama-server -type f | head -1)
  [ -n "$SERVER" ] || die "llama-server not found in $LLAMA_TGZ"
  rm -rf "$DIR/llama.cpp" && mv "$(dirname "$SERVER")" "$DIR/llama.cpp"
  rm -rf "$DIR/llama.cpp.tmp" "$DIR/$LLAMA_TGZ"
fi

say "Code and token"
cp "$HERE/duplex_worker.py" "$HERE/stt_server.py" "$DIR/"
if [ ! -s "$DIR/worker_token" ]; then
  (umask 077; env -u PYTHONPATH "$PY" -c "import secrets; print(secrets.token_urlsafe(24))" > "$DIR/worker_token")
fi
chmod 600 "$DIR/worker_token"
TOKEN="$(cat "$DIR/worker_token")"

say "Voices ($VOICES_REPO @ ${VOICES_REV:0:10}): North American and British, real and synthetic"
env -u PYTHONPATH "$DIR/.venv/bin/hf" download "$VOICES_REPO" --repo-type dataset --revision "$VOICES_REV" \
  --include "*.wav" "voices.json" "README.md" --local-dir "$DIR/voices" >/dev/null || die "couldn't download the voices"
(cd "$DIR/voices" && sha256sum -c --quiet - <<'SUMS') || die "the voices failed their checksums"
a045771155c36a39a128a1aed9b912951968a466458dc0316a0c993321c5524a  af_bella.wav
b7fd729e6a7d42f2cb45fd88fee7c7af601dfd0fa3455fe0cdadf295710c5d57  af_heart.wav
6651823d6fddff08ebf95f07539fff76ac343d02719dcd19647ac8848a619f06  bf_emma.wav
743bb8bbe2e9b7c9701e64cbc1f7acae97ea9e1c5f173b9b267a94ca3cbea97c  bf_isabella.wav
241e6a1daa24cc354139af78ad5a9d15729723dc2f3654b1dca1231b4b977d10  na_6319.wav
23fe6ae885b6ebe039eee4ed312f1fa2ef55eed901adca7bb3ec31e6abb096d7  na_7850.wav
d0c94c533c7677d25454570070e87d58798f279c9e9584bf180de78d35b089e6  na_84.wav
5f173a6d924933ff86db6a27fd4b5a9f9070f03a609d64879839d55af7cb4b3f  uk_p225.wav
96397d3c18eff603de0f0d56e1d73d447132538431aa28d921e6612df8b5444a  uk_p257.wav
3d5543c473f75be99eea63c287118a6ad81d1f40b66e8088ce6e933b96a7ba86  uk_p268.wav
079ae6a7105d87407a95f3d05c20e9b524a9b839611a2fceb070ff264c992710  voices.json
SUMS

# CPU placement. The hand-off model on the same cores as the voice worker made the voice fall behind real time
# (measured: chunks 0.28 -> 0.74 s, stalls of 2-3 s). On a hybrid CPU (Intel P/E cores: different max clocks), give
# the hand-off model the slower cores and the voice the faster ones; everywhere, run the hand-off model at low
# priority with a quarter of the threads.
FAST="" SLOW=""
if ls /sys/devices/system/cpu/cpu[0-9]*/cpufreq/cpuinfo_max_freq >/dev/null 2>&1; then
  TOP=$(cat /sys/devices/system/cpu/cpu[0-9]*/cpufreq/cpuinfo_max_freq | sort -n | tail -1)
  for f in /sys/devices/system/cpu/cpu[0-9]*/cpufreq/cpuinfo_max_freq; do
    n=$(echo "$f" | sed -E 's#.*/cpu([0-9]+)/cpufreq.*#\1#')
    if [ "$(cat "$f")" -ge "$TOP" ]; then FAST="$FAST $n"; else SLOW="$SLOW $n"; fi
  done
fi
NFAST=$(echo $FAST | wc -w); NSLOW=$(echo $SLOW | wc -w)
VOICE_AFFINITY="" ROUTER_AFFINITY=""
if [ "$NSLOW" -ge 2 ] && [ "$NFAST" -ge 4 ]; then
  VOICE_AFFINITY="CPUAffinity=$(echo $FAST)"
  ROUTER_AFFINITY="CPUAffinity=$(echo $SLOW)"
  THREADS=$NSLOW
  say "Hybrid CPU: voice on cores$FAST; hand-off model on cores$SLOW"
else
  THREADS=$(( $(nproc) / 4 )); [ "$THREADS" -ge 2 ] || THREADS=2
fi
VOICE_ARGS="--model $DIR/MiniCPM-o-4_5 --quant $QUANT --host $LISTEN --port 8797 --token-file $DIR/worker_token --voices $DIR/voices"
[ "$MAX_GIB" != 0 ] && VOICE_ARGS="$VOICE_ARGS --max-gpu-gib $MAX_GIB"

if [ "$SERVICES" = 1 ]; then
  say "systemd user services"
  UNITS="$HOME/.config/systemd/user"
  mkdir -p "$UNITS"
  cat > "$UNITS/vessel-local-voice.service" <<EOF
[Unit]
Description=Vessel local voice: MiniCPM-o 4.5 duplex worker
After=network-online.target

[Service]
WorkingDirectory=$DIR
Environment=PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
UnsetEnvironment=PYTHONPATH PYTHONHOME
$VOICE_AFFINITY
ExecStart=$PY $DIR/duplex_worker.py $VOICE_ARGS
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
EOF
  cat > "$UNITS/vessel-local-stt.service" <<EOF
[Unit]
Description=Vessel local voice: speech-to-text (faster-whisper)

[Service]
WorkingDirectory=$DIR
UnsetEnvironment=PYTHONPATH PYTHONHOME
ExecStart=/bin/sh -c 'export LD_LIBRARY_PATH="\$(echo $DIR/.venv/lib/python3.10/site-packages/nvidia/*/lib | tr " " ":")"; exec $PY $DIR/stt_server.py --host $LISTEN --port 8798 --token-file $DIR/worker_token'
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
EOF
  cat > "$UNITS/vessel-local-router.service" <<EOF
[Unit]
Description=Vessel local voice: hand-off model (CPU)

[Service]
# CPU only: the GPU belongs to the voice model and speech-to-text.
Environment=CUDA_VISIBLE_DEVICES=
# Low priority (and the slower cores, if any): the voice must stay real time.
Nice=10
$ROUTER_AFFINITY
ExecStart=$DIR/llama.cpp/llama-server -m $DIR/handoff/$HANDOFF_FILE -a handoff --host $LISTEN --port 8799 -ngl 0 -t $THREADS -c 4096 --jinja --min-p 0.0 -np 1 --api-key-file $DIR/worker_token
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable -q vessel-local-stt.service vessel-local-router.service vessel-local-voice.service
  # restart, not just start: a re-run must apply changed settings to services that are already running
  systemctl --user restart vessel-local-stt.service vessel-local-router.service vessel-local-voice.service
  loginctl enable-linger "$USER" 2>/dev/null || echo "(run 'sudo loginctl enable-linger $USER' to keep them running after logout)"
  say "Waiting for the voice model to load (up to 3 minutes)"
  for _ in $(seq 1 90); do curl -sf -m 2 "http://$LISTEN:8797/health" >/dev/null && break; sleep 2; done
  for port in 8797 8798 8799; do
    if curl -sf -m 3 -H "Authorization: Bearer $TOKEN" "http://$LISTEN:$port/health" >/dev/null; then
      echo "  ok   port $port"
    else
      echo "  FAIL port $port  (journalctl --user -u vessel-local-voice / -stt / -router)"
    fi
  done
fi

HOSTNAME_HINT="$LISTEN"
[ "$LISTEN" = "0.0.0.0" ] && HOSTNAME_HINT="$(hostname)"
say "Done. On your Hermes machine (copy $DIR/worker_token there first if it's another machine):"
echo "  hermes vessel local --url ws://$HOSTNAME_HINT:8797/ws --token-file $DIR/worker_token"
echo "Then restart the Vessel server and pick 'Local' in the app's voice list."
[ "$LISTEN" = "127.0.0.1" ] || echo "Keep ports 8797-8799 on a private network (e.g. your tailnet); every request needs the token."
