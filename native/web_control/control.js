// This script runs in a Chromium isolated world inside the selected app frame.
(() => {
  const ids = new WeakMap();
  let nextId = 0;
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const denied = /passw(?:or)?d|secret|token|credit|debit|card number|social security|one.time|private key|username|user.name|e.?mail|authenticat|credential|cvv|cvc|birth|telephone|address|upload|download|clipboard|command|terminal|shell|payment|bank account|\b(?:sign[ -]?in|log[ -]?in|purchase|checkout|pay|transfer funds|delete|erase|publish|install|uninstall|send)\b/i;
  const eligibleOption = o => !o.matches(':disabled') && !o.hidden && !denied.test(o.label);
  function visible(el) {
    if(!el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) || el.closest('[inert],[aria-hidden="true"]')) return false;
    const r = el.getBoundingClientRect();
    const left = Math.max(r.left,0), right = Math.min(r.right,innerWidth);
    const top = Math.max(r.top,0), bottom = Math.min(r.bottom,innerHeight);
    if(right-left < 2 || bottom-top < 2) return false;
    const hit = document.elementFromPoint((left+right)/2,(top+bottom)/2);
    return hit===el || el.contains(hit);
  }
  function labelText(label) {
    const walker=document.createTreeWalker(label,NodeFilter.SHOW_TEXT);
    const words=[];
    while(walker.nextNode()) {
      const parent=walker.currentNode.parentElement;
      if(!parent.closest('select,input,textarea,button,[hidden],[aria-hidden=true]'))
        words.push(walker.currentNode.textContent);
    }
    return words.join(' ');
  }
  // Capture history too: changing a label and changing it back still expires a review.
  let revision = 0;
  const changes = new MutationObserver(() => { revision++; });
  changes.observe(document, {attributes:true, characterData:true, childList:true, subtree:true});
  const extraSensitive = /\b(?:remove|destroy|wipe|buy|order|donate|withdraw|transfer|subscribe|submit|confirm|approve|allow|grant|authorize|sign[ -]?out|log[ -]?out|share|post|run|execute|reset|trash|export|print|clear all)\b/i;
  function spokenKey(label) {
    return (label.toLowerCase().replaceAll('’', "'").match(/[a-z0-9]+(?:'[a-z]+)?/g) || []).join('');
  }
  function ordinaryButton(el, label) {
    if (!el.matches('button,input[type=button],span[role=button],div[role=button]')) return false;
    if (el.hasAttribute('role') && el.role !== 'button') return false;
    if (el.matches('[command],[commandfor],[href], [type=submit i],[type=reset i]') ||
        el.closest('label,[role=link]') || el.isContentEditable ||
        el.querySelector('a,button,input,select,textarea,[role=button],[contenteditable]')) return false;
    const description = (el.getAttribute('aria-describedby') || '').split(/\s+/)
      .map(id => document.getElementById(id)?.textContent).join(' ');
    const metadata = [label, el.title, el.innerText, el.name, el.id, el.ariaDescription, description,
      el.autocomplete, el.type === 'button' ? el.value : ''].join(' ')
      .replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ');
    return !denied.test(metadata) && !extraSensitive.test(metadata);
  }
  function controls() {
    const rows = [], buttons = [], occurrences = new Map();
    for(const el of document.querySelectorAll('button,[role=button],input,textarea,select,a[href],[role=link]')) {
      if(!visible(el))continue;
      let kind;
      if(el.matches('select:not([multiple])'))kind='select';
      else if(el.matches('textarea') || (el.tagName==='INPUT' && ['text','search'].includes(el.type)))kind='fill';
      else if(el.matches('[role=button],button,input[type=button],input[type=checkbox],input[type=radio]'))kind='click';
      const referenced=clean((el.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>document.getElementById(id)?.innerText).filter(Boolean).join(' '));
      const caption = (kind === 'click' || !kind) && (el.innerText ||
        (['button','submit','reset'].includes(el.type) ? el.value : ''));
      const label=clean(referenced || el.ariaLabel || [...el.labels||[]].map(labelText).join(' ') ||
        caption || el.title || el.placeholder);
      if (!label) continue;
      // Unavailable buttons, fields and links can still make a spoken name ambiguous.
      for (const key of new Set([spokenKey(label), spokenKey(caption || '')])) {
        if (key) occurrences.set(key, (occurrences.get(key) || 0) + 1);
      }
      if(!kind || el.matches(':disabled') || el.closest('[aria-disabled=true i],a,[contenteditable=true i]'))continue;
      if(el.type==='file'||el.type==='password'||el.matches('[formaction],[download]')||(el.form && ['submit','image','reset'].includes(el.type)))continue;
      if(label.length>160 || denied.test([label,el.name,el.id,el.autocomplete].join(' ')))continue;
      if(!ids.has(el))ids.set(el,++nextId);
      const id = ids.get(el);
      const options=kind==='select'?[...el.options].filter(eligibleOption).map(o=>o.label):[];
      rows.push({el,id,kind,label,options,checked:el.matches('input[type=checkbox],input[type=radio]')?el.checked:null,pressed:el.getAttribute('aria-pressed'),index:kind==='select'?el.selectedIndex:null});
      if (ordinaryButton(el, label)) {
        const rect = el.getBoundingClientRect();
        const left = Math.max(0, rect.left), top = Math.max(0, rect.top);
        const width = Math.min(rect.right, innerWidth) - left;
        const height = Math.min(rect.bottom, innerHeight) - top;
        buttons.push({id, label, bounds:[left, top, width, height]});
      }
    }
    for (const button of buttons) button.ambiguous = occurrences.get(spokenKey(button.label)) > 1;
    return {rows,buttons};
  }
  function hash(s) {let h=2166136261;for(let i=0;i<s.length;i++)h=Math.imul(h^s.charCodeAt(i),16777619);return h>>>0;}
  function snapshot(rows,buttons) {
    if(changes.takeRecords().length)revision++;
    return {revision,buttons,rows:rows.map(({el,...rest})=>rest),text:hash(document.body.innerText),
      fields:rows.filter(r=>r.kind==='fill').map(r=>hash(r.el.value))};
  }
  let stopped=false;
  for(const t of ['pointerdown','pointermove','keydown','wheel','touchstart','beforeinput'])addEventListener(t,e=>{
    if(e.isTrusted){revision++;stopped=true;parent.postMessage('glide-stop','*');}
  },true);
  addEventListener('click',e=>{
    if(e.composedPath().some(n=>n?.matches?.('a, input[type=file], [download]')))e.preventDefault();
  },true);
  addEventListener('submit',e=>e.preventDefault(),true);
  globalThis.glide = ({op,step,before})=>{
    if(op==='arm')stopped=false;
    if(stopped && op==='act')throw Error('Manual input. Review again.');
    const {rows,buttons}=controls(), state=snapshot(rows,buttons);
    if(op==='snapshot'||op==='arm')return state;
    if(step?.expect){
      const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
      let seen=false;
      while(walker.nextNode()){
        const node=walker.currentNode;
        if(clean(node.textContent)===step.expect && visible(node.parentElement)){seen=true;break;}
      }
      if(op==='seen')return seen;
      if(seen && (op==='resolve' || op==='act'))throw Error('Expected text is already visible.');
    }
    const hits=rows.filter(r=>r.kind===step.kind && r.label.toLowerCase()===step.label.toLowerCase());
    if(hits.length!==1)throw Error(hits.length?'Ambiguous control label.':'Named control is unavailable.');
    const row=hits[0], el=row.el;
    const options=step.kind==='select'?[...el.options].filter(o=>o.label===step.value&&eligibleOption(o)):[];
    if(step.kind==='select' && options.length!==1)throw Error('Option unavailable or ambiguous.');
    if(op==='check'){
      if(step.kind==='fill')return el.value===step.value;
      if(step.kind==='select')return el.selectedIndex===options[0].index;
    }
    if(op==='resolve')return state;
    if(op!=='act')throw Error('Unsupported control operation.');
    if(JSON.stringify(before)!==JSON.stringify(state))throw Error('Application changed. Review again.');
    if(step.kind==='click')el.click();
    else{
      if(step.kind==='fill') {
        if(el.readOnly || (el.maxLength>=0 && step.value.length>el.maxLength))throw Error('Field refuses the requested value.');
        el.value=step.value;
      }else el.selectedIndex=options[0].index;
      el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}));
    }
    return true;
  };
})()
