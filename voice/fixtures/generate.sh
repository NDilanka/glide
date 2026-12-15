#!/usr/bin/env bash
# Recreate synthetic WAV fixtures with FFmpeg built with libflite.
set -euo pipefail
cd -- "$(dirname -- "$0")"

speech() {
    ffmpeg -nostdin -v error -y -f lavfi -i "flite=voice=$2:text=$3" \
        -af 'adelay=150,apad=pad_dur=1.15' -ar 16000 -ac 1 -c:a pcm_s16le "$1.wav"
}
speech stop awb 'Glide stop'
ffmpeg -nostdin -v error -y -f lavfi -i 'flite=voice=awb:text=Glide what is on the screen' \
    -af 'adelay=900,apad=pad_dur=1.50' -ar 16000 -ac 1 -c:a pcm_s16le screen-question.wav
ffmpeg -nostdin -v error -y -f lavfi -i 'flite=voice=slt:text=what is on the screen' \
    -af 'adelay=250,apad=pad_dur=1.5' -ar 16000 -ac 1 -c:a pcm_s16le followup-question.wav
speech stop-slt slt 'Glide stop'
speech dictate slt 'Glide plan archive Atlas'
speech dictate-document awb 'Glide plan create a document about the meeting'
speech document-no-wake awb 'Create a document about the meeting'
speech cancel awb 'Glide cancel'
speech dictate-pin rms 'Glide plan pin Coral'
speech dictate-download awb 'Glide plan download Basil'
speech unknown-target rms 'Glide plan archive Boston'
speech approval rms 'Glide run approved plan'
speech nearby awb 'Glide stop by the bank'
speech near-flight slt 'Flight stop'
speech near-stopped awb 'Glide stopped'
speech near-negated awb 'Please never say Glide stop'
speech allow rms 'Go ahead'
speech chatter slt 'I can take a look later.'
speech reply rms 'Working.'
mix_reply() {
    ffmpeg -nostdin -v error -y -i "$1.wav" -i reply.wav \
        -filter_complex "[1:a]volume=$3[reply];[0:a][reply]amix=duration=first:normalize=0" \
        -ar 16000 -ac 1 -c:a pcm_s16le "$2.wav"
}
mix_reply stop stop-over-reply 0.10
mix_reply stop stop-over-louder-reply 0.20
mix_reply near-flight flight-over-louder-reply 0.25
mix_reply nearby nearby-over-louder-reply 0.25
speech echo-reference rms 'The audio check is running while the task waits for your response.'

# Longer quiet margins let the draft recognizer rearm and finish each phrase.
python3 - <<'PY'
import subprocess
import wave

for name, speaker, phrase in [
    ("quoted", "awb", "maybe glide change to archive atlas"),
    ("negated", "awb", "do not archive atlas"),
    ("change", "awb", "glide change to archive atlas"),
    ("address", "awb", "glide please create a document about the meeting"),
    ("download", "slt", "download lemon"),
    ("download-uncertain", "awb", "download lemon"),
    ("down-low", "slt", "down low lemon"),
]:
    data = subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        f"flite=voice={speaker}:text={phrase}", "-ar", "16000", "-ac", "1", "-f", "s16le", "-"
    ])
    with wave.open(f"hands-free-{name}.wav", "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "PCM"))
        output.writeframes(bytes(16000) + data + bytes(48000))
PY
