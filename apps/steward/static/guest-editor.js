const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const FIELDS=[['Name','name'],['Given name','given_name'],['Family name','family_name'],['Personal email','email'],['Personal phone','phone'],['Date of birth','date_of_birth'],['Home address','address'],['Work email','work_email'],['Work phone','work_phone'],['Work address','work_address'],['Company','company_name'],['Source context','contact_context']];
const palette=[['#245b91','#e8f1fb','#f5f9fd','#a6c3e2'],['#705095','#f0eafa','#faf7fd','#c5b2de'],['#266b61','#e3f2ed','#f4faf7','#a3cfc0'],['#815b27','#f8eedc','#fdf9f1','#ddc398'],['#8a4d64','#f8eaf0','#fdf7fa','#dbb4c3'],['#555a8e','#eceefa','#f8f9fd','#bec3e0']];
export class GuestDraft {
  constructor(data){this.records=data.records;this.rules=data.survivorship||null;this.groups=data.current_groups.map(g=>[...g]);this.picks=(data.golden_fields||[]).map(p=>({...p}));this.active=0;this.history=[];}
  snapshot(){return {groups:this.groups.map(g=>[...g]),picks:this.picks.map(p=>({...p})),active:this.active};}
  save(){this.history.push(this.snapshot());}
  undo(){const state=this.history.pop();if(state)Object.assign(this,state);}
  winner(g,field){const key=this.picks[g]?.[field];return this.groups[g].find(k=>k===key&&this.records.find(r=>r.record_key===k)?.[field])||ruleWinner(this.records.filter(r=>this.groups[g].includes(r.record_key)),field,this.rules);}
  choices(){return this.groups.map((_,g)=>Object.fromEntries(FIELDS.map(([,f])=>[f,this.winner(g,f)]).filter(([,v])=>v)));}
  action(){return this.groups.length===1?'MERGE':this.groups.every(g=>g.length===1)?'SEPARATE':'PARTITION';}
  choose(i,field){this.save();const key=this.records[i].record_key;this.active=this.groups.findIndex(g=>g.includes(key));this.picks[this.active]||={};this.picks[this.active][field]=key;}
  move(i,target){const key=this.records[i].record_key,from=this.groups.findIndex(g=>g.includes(key));if(from===target)return;this.save();if(target===this.groups.length){this.groups.push([]);this.picks.push({});}this.groups[from]=this.groups[from].filter(k=>k!==key);this.groups[target].push(key);this.active=target;if(!this.groups[from].length){this.groups.splice(from,1);this.picks.splice(from,1);if(from<target)this.active--;}}
  arrange(action){this.save();if(action==='MERGE')this.groups=[this.records.map(r=>r.record_key)];if(action==='SEPARATE')this.groups=this.records.map(r=>[r.record_key]);this.picks=[];this.active=0;}
}
// The release's survivorship rule (identity.py rule_winner): "priority" = most
// trusted source, then most recent; "recent" = most recent, then source priority.
const RULE_FIELDS={name:'priority',given_name:'priority',family_name:'priority',date_of_birth:'priority'};
export function ruleWinner(records,field,rules){
  const street=field==='address'||field==='work_address';
  const candidates=records.filter(r=>r[field]!=null&&r[field]!==''&&(!street||!rules||String(r[field]).split(',').length>=5));
  if(!candidates.length)return undefined;
  if(!rules)return candidates[0].record_key;
  const ordering=rules.rules?.[field]||RULE_FIELDS[field]||'recent', priority=r=>rules.priorities?.[r.source_system]??100;
  const time=r=>r.source_updated_at?Date.parse(r.source_updated_at):-Infinity;
  const byKey=(a,b)=>a.record_key<b.record_key?-1:a.record_key>b.record_key?1:0;
  const sorted=[...candidates].sort((a,b)=>ordering==='priority'?(priority(a)-priority(b))||(time(b)-time(a))||byKey(a,b):(time(b)-time(a))||(priority(a)-priority(b))||byKey(a,b));
  return sorted[0].record_key;
}
// Spreadsheet-style labels: A..Z, then AA, AB, ... (large cases exceed 26 records).
export const letter=i=>{let s='';for(let n=i+1;n>0;n=Math.floor((n-1)/26))s=String.fromCharCode(65+(n-1)%26)+s;return s};

export function mountGuestEditor(root,data,onChange,isBusy=()=>false,patch=null){
 const draft=new GuestDraft(data);let picked=null,arrived=null;
 const calm=()=>matchMedia('(prefers-reduced-motion: reduce)').matches;
 const color=g=>palette[g%palette.length];
 const style=g=>color(g).map((v,i)=>`${['--g-ink','--g-tint','--g-wash','--g-border'][i]}:${v}`).join(';');
 const named=g=>{const r=data.records.find(r=>r.record_key===draft.winner(g,'name'));return r?.name?r.name:null;};
 const name=g=>named(g)||`Guest ${g+1}`;
 const title=r=>r.name?r.name:`Record ${letter(data.records.indexOf(r))}`;
 const changed=()=>{onChange(draft);render();};
 function render(){const fields=FIELDS.filter(([,f])=>data.records.some(r=>r[f]!=null));
 const html=`<div class="ge-toolbar"><strong>Guest folders</strong><span>${draft.groups.length} guest${draft.groups.length===1?'':'s'} · ${data.records.length} record${data.records.length===1?'':'s'}</span><button data-undo ${draft.history.length?'':'disabled'}>Undo</button></div><div class="ge-folders">${draft.groups.map((group,g)=>`<section class="ge-folder ${draft.active===g?'ge-active':''}" style="${style(g)}" data-folder="${g}" data-render-key="folder-${g}"><button class="ge-folder-title" data-focus="${g}">${esc(name(g))}<small>${named(g)?`Guest ${g+1} · `:''}${group.length} record${group.length===1?'':'s'}</small></button>${group.map(key=>{const i=data.records.findIndex(r=>r.record_key===key),r=data.records[i];return `<button class="ge-record" data-record="${i}" data-render-key="record-${i}" aria-label="Record ${letter(i)}, ${esc(title(r))}. Drag to group; Enter to select, then activate a guest folder." aria-pressed="${picked===i}"><span class="ge-avatar">${letter(i)}</span><span>${esc(title(r))}<small>${esc(r.source_system)}</small></span></button>`}).join('')}</section>`).join('')}<button class="ge-new" data-folder="${draft.groups.length}" data-new>Drop here for a new guest</button></div><p class="ge-help">Drag records between folders. Click any source value to retain it for that guest.</p><div class="ge-evidence-title">Source selections · ${esc(name(draft.active))}</div><div class="ge-table-wrap"><table class="ge-table"><thead><tr><th>Field</th>${data.records.map((r,i)=>{const g=draft.groups.findIndex(a=>a.includes(r.record_key));return `<th class="${g===draft.active?'':'ge-muted'}" style="${style(g)}"><button data-focus="${g}">${letter(i)} · ${esc(r.source_system)}<small>Guest ${g+1}</small></button></th>`}).join('')}</tr></thead><tbody>${fields.map(([title,f])=>`<tr><th scope="row">${title}</th>${data.records.map((r,i)=>{const g=draft.groups.findIndex(a=>a.includes(r.record_key)),keep=draft.winner(g,f)===r.record_key;return `<td class="${g===draft.active?'':'ge-muted'}" style="${style(g)}">${r[f]==null?'<span class="muted">Not provided</span>':`<button class="ge-field" data-field="${i}:${f}" aria-label="Retain ${title} from record ${letter(i)}" aria-pressed="${keep}">${esc(r[f])}${keep?'<small>Retained</small>':''}</button>`}</td>`}).join('')}</tr>`).join('')}</tbody></table></div><div class="ge-results-heading"><strong>Resulting guests · ${draft.groups.length}</strong><small>Draft · save with your decision</small></div><div class="ge-results">${draft.groups.map((group,g)=>`<section class="ge-profile" style="${style(g)}" data-render-key="profile-${g}"><h3>${esc(name(g))}</h3><p>Guest ${g+1} · ${group.map(key=>letter(data.records.findIndex(r=>r.record_key===key))).join(' + ')}</p><dl>${fields.map(([title,f])=>{const key=draft.winner(g,f),i=data.records.findIndex(r=>r.record_key===key),r=data.records[i];return `<div><dt>${title}</dt><dd>${esc(r?.[f]??'Not provided')}</dd>${r?`<small>From ${letter(i)} · ${esc(r.source_system)}</small>`:''}</div>`}).join('')}</dl></section>`).join('')}</div>`;
 if(patch){const t=document.createElement('template');t.innerHTML=html;patch(root,t.content);}else root.innerHTML=html;
 if(arrived!==null){const node=root.querySelector(`[data-record="${arrived}"]`);arrived=null;if(node&&!calm())node.animate([{opacity:.35,transform:'translateY(-6px)'},{opacity:1,transform:'none'}],{duration:220,easing:'cubic-bezier(.2,.7,.3,1)'});}
 root.querySelector('[data-undo]').onclick=()=>{if(isBusy())return;draft.undo();changed();};
 root.querySelectorAll('[data-focus]').forEach(b=>b.onclick=()=>{draft.active=+b.dataset.focus;render();});
 root.querySelectorAll('[data-field]').forEach(b=>b.onclick=()=>{if(isBusy())return;const[i,f]=b.dataset.field.split(':');draft.choose(+i,f);changed();root.querySelector(`[data-field="${i}:${f}"]`)?.focus();});
 root.querySelectorAll('[data-record]').forEach(b=>{b.onclick=()=>{picked=+b.dataset.record;draft.active=draft.groups.findIndex(g=>g.includes(data.records[picked].record_key));render();};b.onpointerdown=e=>{if(e.button!==0||isBusy())return;const x=e.clientX,y=e.clientY,i=+b.dataset.record;let ghost=null;const clean=()=>{document.removeEventListener('pointermove',track);document.removeEventListener('pointerup',end);document.removeEventListener('pointercancel',cancel);ghost?.remove();root.querySelectorAll('.ge-over').forEach(n=>n.classList.remove('ge-over'));};const track=ev=>{if(!ghost&&Math.hypot(ev.clientX-x,ev.clientY-y)>6){ghost=b.cloneNode(true);ghost.classList.add('ge-drag');document.body.append(ghost);}if(ghost){ev.preventDefault();ghost.style.left=`${ev.clientX+12}px`;ghost.style.top=`${ev.clientY+12}px`;root.querySelectorAll('.ge-over').forEach(n=>n.classList.remove('ge-over'));document.elementFromPoint(ev.clientX,ev.clientY)?.closest('[data-folder]')?.classList.add('ge-over');}};const end=ev=>{const target=document.elementFromPoint(ev.clientX,ev.clientY)?.closest('[data-folder]'),moving=!!ghost;clean();if(moving&&target&&root.contains(target)&&root.isConnected&&!isBusy()){arrived=i;draft.move(i,+target.dataset.folder);picked=null;changed();}};const cancel=()=>clean();document.addEventListener('pointermove',track,{passive:false});document.addEventListener('pointerup',end,{once:true});document.addEventListener('pointercancel',cancel,{once:true});};});
 root.querySelectorAll('[data-folder]').forEach(el=>{el.tabIndex=0;el.setAttribute('aria-label',`Guest ${+el.dataset.folder+1} folder. With a record selected, press Enter to move it here.`);el.onkeydown=e=>{if(e.target===el&&e.key==='Enter'&&picked!==null&&!isBusy()){e.preventDefault();arrived=picked;draft.move(picked,+el.dataset.folder);picked=null;changed();}};});
 root.querySelector('[data-new]').onclick=()=>{if(picked!==null&&!isBusy()){arrived=picked;draft.move(picked,draft.groups.length);picked=null;changed();}};
 }
 render();return {draft,render,arrange:action=>{draft.arrange(action);changed();},
  restore:state=>{Object.assign(draft,{groups:state.groups.map(g=>[...g]),picks:state.picks.map(p=>({...p})),active:state.active,history:state.history});render();}};
}
