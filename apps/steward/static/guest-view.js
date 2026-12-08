import {FIELDS} from './guest-editor.js';
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const LOCALE = 'en-AU';
const RULE = {priority:'Most trusted source', recent:'Most recent', steward:'Steward choice'};
const MODE = {manual:'manual review', confirm:'agent recommendation, confirmed', auto:'agent, auto-approved'};
const FIELD = Object.fromEntries(FIELDS.map(([title, key]) => [key, title]));
const plural = (n, noun) => `${Number(n).toLocaleString(LOCALE)} ${noun}${n === 1 ? '' : 's'}`;
const date = value => value ? new Date(value).toLocaleDateString(LOCALE, {day:'numeric', month:'short', year:'numeric'}) : '';
const time = value => value ? new Date(value).toLocaleString(LOCALE, {day:'numeric', month:'short', year:'numeric', hour:'numeric', minute:'2-digit'}) : '';
const short = key => String(key).slice(0, 8);

export function mountGuestView(root, {api, open, back, notice, saved}) {
  let view = null, epoch = 0, busy = false;

  const guestRef = (id) => `<button class="link gv-ref" data-guest="${esc(id)}">${esc(id)}</button>`;
  const refs = (ids, names) => ids.map(id => guestRef(id, names)).join(', ');

  function skeleton() {
    const line = width => `<span class="skeleton-line" style="width:${width}%"></span>`;
    root.innerHTML = `<div class="gv"><div class="gv-top"><button class="link" data-back>Back to review queue</button></div><span class="sr-only" role="status">Loading golden record</span><div class="case-skeleton" aria-hidden="true">${line(28)}${line(18)}<div class="skeleton-table">${Array.from({length:10}, () => `<div>${line(35)}${line(70)}</div>`).join('')}</div></div></div>`;
    root.querySelector('[data-back]').onclick = back;
  }

  function historyItem(event, names) {
    const others = event.others || [];
    const text = {
      resolver: event.issued ? `Created by the resolver from ${plural(event.records, 'source record')}` : `Kept by the resolver · ${plural(event.records, 'source record')}`,
      resolver_merge: `The resolver merged ${guestRef(event.retired, names)} into ${guestRef(event.surviving, names)}`,
      merged: `Merged with ${refs(others, names)}${event.moved ? ` · ${plural(event.moved, 'source record')} added` : ''}`,
      merged_into: `Merged into ${guestRef(event.other, names)}`,
      restored: `Restored by unmerge · ${plural(event.records || 0, 'source record')}`,
      split_off: `Split out of ${refs(others, names) || 'another guest'} · ${plural(event.records || 0, 'source record')}`,
      split: `${plural(event.moved || 0, 'record')} moved to ${refs(others, names)}`,
      unmerged: `Unmerged · ${plural(event.moved || 0, 'source record')} back to ${refs(others, names)}`,
      moved_in: `${plural(event.moved || 0, 'record')} moved in from ${refs(others, names)}`,
      confirmed: `Confirmed by a steward · ${plural(event.records || 0, 'source record')}`,
      held: `Steward decision kept in this release`,
    }[event.kind] || esc(event.kind);
    const meta = [event.at && time(event.at), event.actor || event.reviewed_by,
      event.mode && MODE[event.mode], event.release && `release ${event.release}`].filter(Boolean).map(esc).join(' · ');
    return `<li><p>${text}</p>${meta ? `<small>${meta}</small>` : ''}${event.rationale ? `<q>${esc(event.rationale)}</q>` : ''}</li>`;
  }

  function undoPreview(undo) {
    const records = undo.records || {};
    return undo.groups.map((group, i) => `<p><strong>Guest ${i + 1}</strong> · ${group.map(key => {
      const r = records[key];
      return r ? `${esc(r.name || 'No name')} <small>${esc(r.source_system)}</small>` : esc(short(key));
    }).join(', ')}</p>`).join('');
  }

  function render() {
    const v = view, names = v.related_names || {};
    const sources = [...new Set(v.records.map(r => r.source_system))];
    const heading = v.redirect && !v.records.length
      ? `<div><h1>Merged guest</h1><p class="gv-id"><code>${esc(v.customer_id)}</code></p><p class="gv-redirect">This guest ID now points to ${guestRef(v.redirect, names)}.</p></div>`
      : `<div><h1>${esc(v.name || 'Unnamed guest')}</h1><p class="gv-id"><code>${esc(v.customer_id)}</code></p><p class="muted">${plural(v.records.length, 'source record')} · ${esc(sources.join(', '))}</p></div>`;
    const action = v.undo ? `<button class="primary" data-undo>${esc(v.undo.label)}</button>` : '';
    const golden = v.golden.length ? `<table class="gv-table"><thead><tr><th>Field</th><th>Value</th><th>Source</th><th>Rule</th></tr></thead><tbody>${v.golden.map(g => `<tr><th scope="row">${esc(FIELD[g.field] || g.field)}</th><td>${esc(g.value)}</td><td>${esc(g.source_system)} <small>${esc(short(g.source_record_id || g.record_key))}${g.source_updated_at ? ' · ' + esc(date(g.source_updated_at)) : ''}</small></td><td>${esc(RULE[g.basis] || g.basis)}${g.carried ? `<small>Kept from release ${esc(g.carried.decision_source_run_id || '')}</small>` : ''}</td></tr>`).join('')}</tbody></table>` : '<p class="muted">No surviving values.</p>';
    const columns = [['Name', 'name'], ['Personal email', 'email'], ['Personal phone', 'phone'], ['Date of birth', 'date_of_birth'], ['Home address', 'address']]
      .filter(([, key]) => v.records.some(r => r[key] != null));
    const records = v.records.length ? `<div class="gv-scroll"><table class="gv-table gv-records"><thead><tr><th>Source</th>${columns.map(([title]) => `<th>${title}</th>`).join('')}<th>Updated</th></tr></thead><tbody>${v.records.map(r => `<tr><th scope="row">${esc(r.source_system)}<small title="${esc(r.source_record_id)}">${esc(short(r.source_record_id))}</small></th>${columns.map(([, key]) => `<td>${r[key] == null ? '<span class="muted">Not provided</span>' : esc(r[key])}</td>`).join('')}<td>${esc(date(r.source_updated_at)) || '<span class="muted">Unknown</span>'}</td></tr>`).join('')}</tbody></table></div>` : '';
    root.innerHTML = `<div class="gv"><div class="gv-top"><button class="link" data-back>Back to review queue</button></div>
      <header class="gv-head">${heading}<div class="gv-actions">${action}</div></header>
      ${v.undo ? `<section class="gv-undo" hidden><h3>${esc(v.undo.label)}</h3><p class="muted">Undoes the decision of ${esc(time(v.undo.decided_at))}. The records go back to these guests:</p>${undoPreview(v.undo)}<label for="gv-reason">Reason</label><textarea id="gv-reason" rows="2" placeholder="Why these records are different guests"></textarea><div class="gv-undo-actions"><button class="primary" data-confirm disabled>Confirm ${esc(v.undo.label.toLowerCase())}</button><button data-cancel>Cancel</button></div></section>` : ''}
      <div class="gv-body">${v.records.length ? `<section><h2>Golden record</h2>${golden}</section>` : ''}<section class="gv-history"><h2>History</h2><ol>${v.history.map(e => historyItem(e, names)).join('') || '<li class="muted">No changes recorded.</li>'}</ol></section></div>
      ${records ? `<section class="gv-source"><h2>Source records</h2>${records}</section>` : ''}</div>`;
    root.querySelector('[data-back]').onclick = back;
    root.querySelectorAll('[data-guest]').forEach(b => b.onclick = () => open(b.dataset.guest));
    const panel = root.querySelector('.gv-undo');
    if (panel) {
      const reason = panel.querySelector('textarea'), confirm = panel.querySelector('[data-confirm]');
      root.querySelector('[data-undo]').onclick = () => { panel.hidden = false; root.querySelector('[data-undo]').hidden = true; reason.focus(); };
      panel.querySelector('[data-cancel]').onclick = () => { panel.hidden = true; root.querySelector('[data-undo]').hidden = false; };
      reason.oninput = () => { confirm.disabled = busy || !reason.value.trim(); };
      confirm.onclick = () => undo(reason.value.trim(), confirm);
    }
  }

  async function undo(rationale, button) {
    if (busy || !view?.undo) return;
    const u = view.undo, id = view.customer_id;
    busy = true; button.disabled = true; button.textContent = 'Saving…';
    try {
      const body = {case_version: u.case_version, evidence_fingerprint: u.evidence_fingerprint, action: u.action,
                    groups: u.groups, golden_fields: [], rationale, evidence_refs: []};
      const proposal = await api(`/api/cases/${encodeURIComponent(u.case_id)}/proposals`, body);
      await api(`/api/proposals/${encodeURIComponent(proposal.proposal_id)}/confirm`,
                {request_id: crypto.randomUUID(), confirmed_digest: proposal.confirmation_digest});
      notice(`${u.label} saved.`);
      saved?.();
      busy = false;
      await show(id);
    } catch (error) {
      notice(error.message); button.textContent = `Confirm ${u.label.toLowerCase()}`; button.disabled = false;
    } finally { busy = false; }
  }

  async function show(id) {
    const mine = ++epoch;
    if (!view || view.customer_id !== id) skeleton();
    try {
      const data = await api(`/api/guests/${encodeURIComponent(id)}`);
      if (mine !== epoch) return;
      view = data; render(); root.scrollTop = 0;
    } catch (error) {
      if (mine !== epoch) return;
      root.innerHTML = `<div class="gv"><div class="gv-top"><button class="link" data-back>Back to review queue</button></div><div class="empty">${esc(error.message === 'Not found' ? 'This guest is not in the active release.' : error.message)}</div></div>`;
      root.querySelector('[data-back]').onclick = back;
    }
  }
  return {show, reset: () => { view = null; ++epoch; }};
}
