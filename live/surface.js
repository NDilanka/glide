// Inspect only rendered controls. Inspection and final activation use the same
// function, so DOM replacement, movement and visibility are checked together.
proposal => {
  const visible = (el, box) => {
    if (!box.width || !box.height || !el.checkVisibility({opacityProperty:true, visibilityProperty:true})) return false;
    const top = document.elementFromPoint(box.x + box.width/2,box.y + box.height/2);
    return top && el.contains(top);
  };
  const clean = s => (s || '').trim().replace(/\s+/g,' ');
  const viewportText = () => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    const parts = [];
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const el = node.parentElement;
      if (!node.textContent.trim() || !el.checkVisibility({opacityProperty:true, visibilityProperty:true})) continue;
      range.selectNodeContents(node);
      const box = range.getBoundingClientRect();
      const left = Math.max(0, box.left), right = Math.min(innerWidth, box.right);
      const top = Math.max(0, box.top), bottom = Math.min(innerHeight, box.bottom);
      if (left >= right || top >= bottom) continue;
      if (el.contains(document.elementFromPoint((left + right) / 2, (top + bottom) / 2))) parts.push(node.textContent);
    }
    return parts.join(' ');
  };
  const elements = document.querySelectorAll('button,input,textarea,select,[role=button]');
  const identity = el => {
    if (el.matches(':disabled,[aria-disabled=true]') || el.closest('[inert]')) return null;
    const type = el.type;
    if (el.tagName === 'INPUT' && !['text','search','checkbox','radio','button','submit'].includes(type)) return null;
    const label = clean(el.getAttribute('aria-label') || el.labels?.[0]?.innerText || el.innerText?.split('\n')[0] || el.placeholder || el.title || (type === 'button' && el.value));
    if (!label || label.length > 64 || /password|login|sign.in|payment|credit card|secret|credential/i.test(label)) return null;
    const kind = ['text','search','textarea'].includes(type) ? 'fill' : type === 'select-one' ? 'select' : 'click';
    if (kind === 'fill' && el.readOnly) return null;
    return {label, kind, text:!!clean(el.innerText)};
  };
  const controls = [], nodes = [];
  for (const el of elements) {
    const box = el.getBoundingClientRect();
    if (!visible(el,box)) continue;
    const control = identity(el);
    if (!control) continue;
    const {kind} = control;
    const choices = kind === 'select' ? Array.from(el.options).filter(x=>!x.disabled).map(x=>x.label) : [];
    controls.push({...control, choices, checked:!!el.checked, value:kind==='click'?'':el.value, box:[box.x,box.y,box.width,box.height]});
    nodes.push(el);
  }
  const root = document.scrollingElement;
  const maxScroll = Math.max(0, root.scrollHeight - root.clientHeight);
  const state = {controls, view:clean(maxScroll ? viewportText() : document.body.innerText).slice(0,4096), url:location.href};
  if (maxScroll) {
    const top = root.scrollTop;
    const step = Math.max(1, Math.floor(root.clientHeight * 0.75));
    state.scroll = {top, max: maxScroll};
    for (const [label, offset] of [['Scroll down', Math.min(top + step, maxScroll)], ['Scroll up', Math.max(0, top - step)]]) {
      if (offset !== top) controls.push({label, kind:'scroll', offset, text:false});
    }
  }
  if (!proposal) return state;
  if (JSON.stringify(state)!==JSON.stringify(proposal.state)) return false;
  const {index, value} = proposal, node = nodes[index], control = controls[index];
  if (control?.kind === 'scroll') {
    if (proposal.checkOnly) return true;
    root.scrollTo({top: control.offset, behavior:'instant'});
    return root.scrollTop === control.offset;
  }
  if (!node || !node.isConnected) return false;
  // Check only the selected visible identity. Offscreen candidates stay local
  // to this call. Repeat the check in the same invocation as dispatch.
  for (const other of elements) {
    if (other === node || !other.checkVisibility({opacityProperty:true, visibilityProperty:true})) continue;
    const box = other.getBoundingClientRect();
    if (!box.width || !box.height) continue;
    const x = box.x + box.width / 2, y = box.y + box.height / 2;
    if (x >= 0 && x < innerWidth && y >= 0 && y < innerHeight && !visible(other, box)) continue;
    const candidate = identity(other);
    if (candidate && candidate.kind === control.kind && candidate.label === control.label
        && (!control.text || candidate.text)) return proposal.checkOnly ? 'ambiguous' : false;
  }
  if (proposal.checkOnly) return true;
  if (control.kind === 'click') node.click();
  else {
    if (control.kind === 'select') {
      const matches = Array.from(node.options).filter(x=>x.label===value && !x.disabled);
      if (matches.length!==1) return false;
      node.selectedIndex = matches[0].index;
    } else node.value = value;
    node.dispatchEvent(new Event('input',{bubbles:true}));
    node.dispatchEvent(new Event('change',{bubbles:true}));
  }
  return true;
}
