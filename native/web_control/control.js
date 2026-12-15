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
  function controls() {
    const rows=[];
    for(const el of document.querySelectorAll('button,[role=button],input,textarea,select')) {
      if(!visible(el) || el.matches(':disabled,[aria-disabled=true]') || el.closest('a,[contenteditable=true]'))continue;
      let kind;
      if(el.matches('select:not([multiple])'))kind='select';
      else if(el.matches('textarea') || (el.tagName==='INPUT' && ['text','search'].includes(el.type)))kind='fill';
      else if(el.matches('[role=button],button,input[type=button],input[type=checkbox],input[type=radio]'))kind='click';
      else continue;
      if(el.type==='file'||el.type==='password'||el.matches('[formaction],[download]')||(el.form && ['submit','image','reset'].includes(el.type)))continue;
      const referenced=clean((el.getAttribute('aria-labelledby')||'').split(/\s+/).map(id=>document.getElementById(id)?.innerText).filter(Boolean).join(' '));
      const label=clean(referenced || el.ariaLabel || [...el.labels||[]].map(labelText).join(' ') ||
        (kind==='click' ? (el.innerText || (el.type==='button'?el.value:'')) : '') || el.title || el.placeholder);
      if(!label || label.length>160 || denied.test([label,el.name,el.id,el.autocomplete].join(' ')))continue;
      if(!ids.has(el))ids.set(el,++nextId);
      const options=kind==='select'?[...el.options].filter(eligibleOption).map(o=>o.label):[];
      rows.push({el,id:ids.get(el),kind,label,options,checked:el.matches('input[type=checkbox],input[type=radio]')?el.checked:null,pressed:el.getAttribute('aria-pressed'),index:kind==='select'?el.selectedIndex:null});
    }
    return rows;
  }
  function hash(s) {let h=2166136261;for(let i=0;i<s.length;i++)h=Math.imul(h^s.charCodeAt(i),16777619);return h>>>0;}
  function snapshot(rows) {
    return {rows:rows.map(({el,...rest})=>rest),text:hash(document.body.innerText),
      fields:rows.filter(r=>r.kind==='fill').map(r=>hash(r.el.value))};
  }
  let stopped=false;
  for(const t of ['pointerdown','pointermove','keydown','wheel','touchstart','beforeinput'])addEventListener(t,e=>{
    if(e.isTrusted){stopped=true;parent.postMessage('glide-stop','*');}
  },true);
  addEventListener('click',e=>{
    if(e.composedPath().some(n=>n?.matches?.('a, input[type=file], [download]')))e.preventDefault();
  },true);
  addEventListener('submit',e=>e.preventDefault(),true);
  globalThis.glide = ({op,step,before})=>{
    if(op==='arm')stopped=false;
    if(stopped && op==='act')throw Error('Manual input. Review again.');
    const rows=controls(), state=snapshot(rows);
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
