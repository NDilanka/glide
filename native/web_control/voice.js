// Only the offline parent owns the microphone. The selected app cannot access it.
(() => {
  const button = by('speak'), done = by('voice-done'), ring = by('outline');
  let audio, node, mic, timer, pending = [], epoch = -1, sequence = 0;
  let lastPacket=0, prompting=false;
  const option=by('manual'), extendedOption=by('extended');
  let extended=false;
  let manual=false, sealing=false, sealed=false, captureLimit, flushLimit;
  function releaseDevice(){
    if(mic) for(const track of mic.getAudioTracks()) {
      track.onended=null;
      track.onmute=null;
    }
    dispose(mic);
    mic=null;
  }
  function releaseGraph(){
    if (node) { node.port.onmessage = null; node.disconnect(); node = null; }
    releaseDevice();
    if (audio) { audio.onstatechange=null; audio.close().catch(() => {}); audio = null; }
  }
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
    clearTimeout(captureLimit);
    clearTimeout(flushLimit);
    manual=extended=sealing=sealed=false;
    releaseGraph();
    option.disabled=false;
    extendedOption.disabled=option.checked;
    if (document.activeElement===done) by('stop').focus({preventScroll:true});
    done.disabled=true;
    done.hidden=true;
    done.textContent='Done speaking';
    button.hidden=false;
    button.disabled = false;
    delete button.dataset.listening;
    button.textContent = button.dataset.idleLabel || 'Choose button by voice';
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
        this.finished = false;
        this.port.onmessage = e=>{
          if(e.data!=='finish' || this.finished)return;
          this.finished = true;
          if(this.offset){
            new Uint8Array(this.buffer.buffer).fill(0,2*this.offset);
            this.port.postMessage(this.buffer.buffer);
          }
          this.port.postMessage('finished');
        };
      }
      process(input) {
        if(this.finished)return false;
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
        if (!sealing && !healthy()) return fail(g);
        lastPacket=performance.now();
        if(e.data==='finished'){
          if(!sealing || !manual || !sequence)return fail(g);
          clearTimeout(flushLimit);
          releaseGraph();
          pending.push([sequence,null]);
          sealing=false;
          sealed=true;
          return;
        }
        // The ordered end marker carries no audio and gets its own slot.
        if(pending.length>=12 || !(e.data instanceof ArrayBuffer) || e.data.byteLength!==2400)
          return fail(g);
        if(sequence===0){
          button.textContent='Listening…';
          button.dataset.listening='true';
          by('review').textContent=button.dataset.prompt || 'Name one button. You can change your mind while speaking.';
          if(manual){
            button.hidden=true;
            done.hidden=false;
            done.disabled=false;
            done.focus({preventScroll:true});
            by('review').textContent='Listening for up to 18 seconds. Choose Done speaking to review.';
            captureLimit=setTimeout(()=>{
              if(valid(g))cancel('Time limit reached. Microphone off. Try a shorter request.');
            },18000);
          }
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
    timing:g=>[valid(g) && manual,valid(g) && extended],
    isFinishGesture:e=>e.target===done && manual && !done.disabled &&
      (e.type==='pointerdown' || e.type==='touchstart' ||
        (e.type==='keydown' && (e.key==='Enter' || e.key===' '))),
    prompting:()=>prompting && !node && !mic,
    visible:bounds=>outline(bounds,false,true),
    clear(){close();hide();},
    drain(g) {
      if(node && !sealing && !healthy()) fail(g);
      return valid(g)?pending.splice(0):null;
    },
    ready(g){void open(g);},
    show(g,text,bounds) {
      if (!valid(g) || sealing || sealed) return;
      by('review').textContent=text;
      if (!outline(bounds,false)) return cancel('Button out of view. Review again.');
    },
    align(g,bounds) {
      return generation===g && armed && outline(bounds,true);
    },
    finish(g,bounds) {
      if (!valid(g) || (manual ? !sealed : !healthy()) || !outline(bounds,true)) return false;
      close();
      return true;
    }
  };
  button.hidden = false;
  by('manual-option').hidden=false;
  option.addEventListener('change',()=>{
    if(!option.disabled)extendedOption.disabled=option.checked;
  });
  // Native Start and Done controls keep their roles across cancellation. In
  // particular a Space or pointer release from Done cannot reopen the mic.
  done.onclick = e=>{
    if(!e.isTrusted || !manual || !valid(epoch) || done.disabled)return;
    const g=epoch;
    if(!node || !sequence || !healthy() || sealing || sealed)return fail(g);
    // Stop the device immediately. Flush captured samples before the marker.
    sealing=true;
    clearTimeout(captureLimit);
    done.disabled=true;
    delete button.dataset.listening;
    done.textContent='Checking speech…';
    releaseDevice();
    hide();
    by('review').textContent='Microphone off. Checking the complete request locally…';
    flushLimit=setTimeout(()=>{if(valid(g) && sealing)fail(g)},1000);
    node.port.postMessage('finish');
  };
  button.onclick = e=>{
    if(!e.isTrusted || button.disabled || button.hidden)return;
    cancel(button.dataset.preparing || 'Checking the visible buttons…');
    by('request').value='';
    planning=true;
    epoch=generation;
    manual=option.checked && !by('manual-option').hidden;
    extended=!manual && extendedOption.checked && !by('manual-option').hidden;
    option.disabled=true;
    extendedOption.disabled=true;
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
