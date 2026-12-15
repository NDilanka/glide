// Inspect only rendered controls. Inspection and final activation use the same
// function, so DOM replacement, movement and visibility are checked together.
proposal => {
  const visible = (el, box) => {
    if (!box.width || !box.height || !el.checkVisibility({opacityProperty:true, visibilityProperty:true})) return false;
    const top = document.elementFromPoint(box.x + box.width/2,box.y + box.height/2);
    return top && el.contains(top);
  };
  const clean = s => (s || '').trim().replace(/\s+/g,' ');
  const controls = [], nodes = [];
  for (const el of document.querySelectorAll('button,input,textarea,select,[role=button]')) {
    const box = el.getBoundingClientRect();
    if (!visible(el,box) || el.matches(':disabled,[aria-disabled=true]') || el.closest('[inert]')) continue;
    const type = el.type;
    if (el.tagName === 'INPUT' && !['text','search','checkbox','radio','button','submit'].includes(type)) continue;
    const label = clean(el.getAttribute('aria-label') || el.labels?.[0]?.innerText || el.innerText?.split('\n')[0] || el.placeholder || el.title || (type === 'button' && el.value));
    if (!label || label.length > 64 || /password|login|sign.in|payment|credit card|secret|credential/i.test(label)) continue;
    const kind = ['text','search','textarea'].includes(type) ? 'fill' : type === 'select-one' ? 'select' : 'click';
    if (kind === 'fill' && el.readOnly) continue;
    const choices = kind === 'select' ? Array.from(el.options).filter(x=>!x.disabled).map(x=>x.label) : [];
    controls.push({label, kind, choices, checked:!!el.checked, value:kind==='click'?'':el.value, text:!!clean(el.innerText), box:[box.x,box.y,box.width,box.height]});
    nodes.push(el);
  }
  const state = {controls, view:clean(document.body.innerText).slice(0,4096), url:location.href};
  if (!proposal) return state;
  if (JSON.stringify(state)!==JSON.stringify(proposal.state)) return false;
  const {index, value} = proposal, node = nodes[index], control = controls[index];
  if (!node || !node.isConnected) return false;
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
