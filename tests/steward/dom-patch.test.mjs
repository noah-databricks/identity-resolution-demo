// Run with DOM_TEST_MODULE pointing to an installed linkedom module.
import {strict as assert} from 'node:assert';
import {patchChildren} from '../../apps/steward/static/dom-patch.js';
const {parseHTML} = await import(process.env.DOM_TEST_MODULE || 'linkedom');
const {document} = parseHTML('<html><body><main></main></body></html>');
const root = document.querySelector('main');
function render(text, extra='') {
  const template = document.createElement('template');
  template.innerHTML = `<article data-render-key="run"><div><span class="spinner"></span>Running</div><details data-render-key="tool-1"><summary>Read records</summary>${text}</details>${extra}</article>`;
  patchChildren(root, template.content);
}
render('first');
const spinner = root.querySelector('.spinner');
const details = root.querySelector('details');
details.setAttribute('open','');
for(let i=0;i<100;i++) render(`snapshot ${i}`);
assert.equal(root.querySelector('.spinner'), spinner, 'streaming must not replace spinner');
assert.equal(root.querySelector('details'), details);
assert.ok(details.hasAttribute('open'), 'disclosure state survives updates');
render('final','<details data-render-key="tool-2"><summary>Second tool</summary></details>');
assert.equal(root.querySelectorAll('details').length,2);
assert.equal(root.querySelector('.spinner'), spinner);
render('done');
assert.equal(root.querySelectorAll('details').length,1);
assert.ok(root.textContent.includes('done'));
console.log('DOM regression checks passed: stable spinner, disclosure state, keyed insert/remove, streamed text.');
