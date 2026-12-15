#!/usr/bin/env bash
# Recreate synthetic WAV fixtures with FFmpeg built with libflite.
set -euo pipefail
cd -- "$(dirname -- "$0")"

speech() {
    ffmpeg -nostdin -v error -y -f lavfi -i "flite=voice=$2:text=$3" \
        -af 'adelay=150,apad=pad_dur=1.15' -ar 16000 -ac 1 -c:a pcm_s16le "$1.wav"
}
speech stop awb 'Glide stop'
speech stop-slt slt 'Glide stop'
speech dictate slt 'Glide plan archive Atlas'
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
