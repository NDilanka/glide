// Only the offline parent owns the microphone. The selected app cannot access it.
(() => {
  const button = by('speak'), ring = by('outline');
  let audio, node, mic, timer, pending = [], epoch = -1, sequence = 0;
  let lastPacket=0, prompting=false;
  function healthy() {
    const track=mic?.getAudioTracks()[0];
    return audio?.state==='running' && track?.readyState==='live' && !track.muted
      && performance.now()-lastPacket<800;
  }
  const dispose = source => source?.getTracks().forEach(t => t.stop());
  function close() {
    epoch = -1;
    prompting=false;
    clearTimeout(timer);
    pending = [];
    if (node) { node.port.onmessage = null; node.disconnect(); node = null; }
    dispose(mic);
    mic = null;
    if (audio) { audio.close().catch(() => {}); audio = null; }
    button.disabled = false;
    delete button.dataset.listening;
    button.textContent = 'Choose button by voice';
  }
  function hide() { ring.hidden = true; }
  const frame = document.querySelector('iframe');
  function outline(bounds, final, checkOnly=false) {
    if (!bounds) { hide(); return true; }
    const [x,y,width,height] = bounds;
    const rect = frame.getBoundingClientRect();
    const left = rect.left + frame.clientLeft + x;
    const top = rect.top + frame.clientTop + y;
    if (left < 0 || top < 0 || left + width > innerWidth || top + height > innerHeight ||
        document.elementFromPoint(left + width/2,top + height/2) !== frame) return false;
    if (checkOnly) return true;
    Object.assign(ring.style, {
      left:left+'px',top:top+'px',width:width+'px',height:height+'px',
      outline:final?'3px solid #14735b':'3px dashed #ae640c'
    });
    ring.hidden=false;
    return true;
  }
  function valid(g) { return epoch===g && generation===g && planning; }
  function fail(g) {
    if (valid(g)) cancel('Voice stopped. Check microphone access and try again.');
  }
  const processor = `
    class GlideCapture extends AudioWorkletProcessor {
      constructor() {
        super();
        this.buffer = new DataView(new ArrayBuffer(2400));
        this.offset = 0;
      }
      process(input) {
        for (const sample of input[0]?.[0] || []) {
          this.buffer.setInt16(2*this.offset,
            Math.max(-32768,Math.min(32767,Math.round(sample*32768))),true);
          if (++this.offset === 1200) {
            this.port.postMessage(this.buffer.buffer);
            this.offset=0;
          }
        }
        return true;
      }
    }
    registerProcessor('glide-voice',GlideCapture);`;
  async function open(g) {
    if (!valid(g)) return;
    button.textContent='Waiting for permission…';
    by('review').textContent = 'Allow the microphone for one request. Audio stays on this computer.';
    try {
      const context = new AudioContext({sampleRate:24000});
      audio=context;
      await context.resume();
      if (!valid(g)) return;
      // Edge can move focus to its own permission bubble. This exception
      // ends before connecting a source or processing the first sample.
      prompting=true;
      const stream=await navigator.mediaDevices.getUserMedia({
        audio:{channelCount:1,echoCancellation:true,noiseSuppression:true},video:false
      });
      if (!valid(g)) { dispose(stream); return; }
      prompting=false;
      mic=stream;
      if (document.hidden || !document.hasFocus()) {
        dispose(stream);
        cancel('Focus the window, then enable voice again. Microphone off.');
        return;
      }
      button.textContent='Starting microphone…';
      const track=stream.getAudioTracks()[0];
      track.onended=track.onmute=()=>fail(g);
      const url=URL.createObjectURL(new Blob([processor],{type:'text/javascript'}));
      try { await context.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
      if (!valid(g)) return;
      if (context.sampleRate !== 24000 || !document.hasFocus() || track.readyState !== 'live')
        return fail(g);
      node=new AudioWorkletNode(context,'glide-voice',{numberOfOutputs:0});
      lastPacket=performance.now();
      node.onprocessorerror=()=>fail(g);
      context.onstatechange=()=>{if(context.state!=='running')fail(g)};
      node.port.onmessage=e=>{
        if (!valid(g)) return;
        if (!healthy()) return fail(g);
        lastPacket=performance.now();
        if (pending.length>=12) return fail(g);
        if(sequence===0){
          button.textContent='Listening…';
          button.dataset.listening='true';
          by('review').textContent='Name one button. You can change your mind while speaking.';
        }
        pending.push([sequence++,btoa(String.fromCharCode(...new Uint8Array(e.data)))]);
      };
      context.createMediaStreamSource(stream).connect(node);
    } catch (e) {
      if (valid(g) && e.name==='NotAllowedError') cancel('Microphone access was denied. No audio was used.');
      else fail(g);
    }
  }
  window.voice = {
    prompting:()=>prompting && !node && !mic,
    visible:bounds=>outline(bounds,false,true),
    clear(){close();hide();},
    drain(g) {
      if(node && !healthy()) fail(g);
      return valid(g)?pending.splice(0):null;
    },
    ready(g){void open(g);},
    show(g,text,bounds) {
      if (!valid(g)) return;
      by('review').textContent=text;
      if (!outline(bounds,false)) return cancel('Button out of view. Review again.');
    },
    align(g,bounds) {
      return generation===g && armed && outline(bounds,true);
    },
    finish(g,bounds) {
      if (!valid(g) || !healthy() || !outline(bounds,true)) return false;
      close();
      return true;
    }
  };
  button.hidden = false;
  button.onclick = e=>{
    if(!e.isTrusted) return;
    cancel('Checking the visible buttons…');
    by('request').value='';
    planning=true;
    epoch=generation;
    task='speak';
    sequence=0;
    button.disabled=true;
    button.textContent='Preparing voice…';
    const g=epoch;
    timer=setTimeout(()=>{if(valid(g)) cancel('Voice request expired. Microphone off.');},30000);
  };
  for (const name of ['resize','scroll','pagehide']) addEventListener(name,()=>{
    if (epoch!==-1 || !ring.hidden) cancel('View changed. Review again.');
  });
})();
