// Renders the Splink contract fixture (tests/steward/fixtures/splink_case.json,
// produced by the API in test_splink_contract.py). Run: node tests/steward/model-evidence.test.mjs
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {modelEvidenceMarkup, pairBadge, percent, queueScore, ruleTitle, signed, weightScale, comparisonTitle,
  ruleChecks, ruleChecksMarkup, whyReviewMarkup, featureValue} from '../../apps/steward/static/model-evidence.js';

const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const detail = JSON.parse(await readFile(new URL('./fixtures/splink_case.json', import.meta.url), 'utf8'));
const pairs = detail.pair_evidence;
const scale = weightScale(pairs);
const review = pairs.find(p => p.decision === 'REVIEW' && p.model_evidence.routing_rule === 'CONFLICTING_PERSONAL_CONTACTS_REVIEW');
const html = modelEvidenceMarkup(review, esc, scale);

// The routing rule is named in words and as its code.
assert.match(html, /Routed to review by<\/span> <strong>Same name and address, conflicting personal contacts<\/strong><code>CONFLICTING_PERSONAL_CONTACTS_REVIEW<\/code>/);
// One row per comparison with its level, a signed weight and a proportional bar.
for (const c of review.model_evidence.comparisons) {
  assert.ok(html.includes(`<th scope="row">${comparisonTitle(c.comparison)}</th>`), c.comparison);
  assert.ok(html.includes(signed(c.match_weight)), c.comparison);
}
assert.match(html, /<tr class="for"><th scope="row">Name<\/th><td class="level">Exact<\/td><td class="bar" aria-hidden="true"><span style="--w:40.0%"><\/span><\/td><td class="num">\+7\.84<\/td>/);
assert.match(html, /<tr class="against"><th scope="row">Personal email<\/th><td class="level">Disagree<\/td>.*<td class="num">−4\.12<\/td>/);
assert.match(html, /<tr class="neutral"><th scope="row">Date of birth<\/th><td class="level">Missing<\/td>/);
// Starting weight closes the sum to the total match weight.
const sum = review.model_evidence.comparisons.reduce((t, c) => t + c.match_weight, 0);
assert.ok(html.includes(`Starting weight (prior)</th><td class="num">${signed(review.model_evidence.match_weight - sum)}</td>`));
assert.ok(html.includes(`<dd>${percent(review.model_evidence.match_probability)}</dd>`));
// Other decisions use their own verb; badges show probability.
const auto = pairs.find(p => p.decision === 'AUTO_MATCH');
assert.match(modelEvidenceMarkup(auto, esc, scale), /Auto-matched by<\/span> <strong>Personal contact and birth date agree/);
assert.match(pairBadge(review), /^ · \d+(\.\d)?% match probability$/);
assert.equal(pairBadge({model_evidence: null}), '');
// No model evidence renders nothing; unknown rules fall back to readable text.
assert.equal(modelEvidenceMarkup({...review, model_evidence: null}, esc), '');
assert.equal(ruleTitle('NEW_SAFETY_RULE'), 'New safety rule');
assert.equal(comparisonTitle('email_domain_n'), 'Email domain');
assert.equal(percent(0.00001), '<0.1%');
assert.equal(percent(0.99995), '>99.9%');
assert.equal(signed(0), '0.00');
// Queue score matches the evidence pane: Splink probabilities as a percentage.
const dec = v => v.toFixed(2);
assert.equal(queueScore({pipeline_confidence: 0.7790, confidence_kind: 'match_probability'}, dec).text, 'Match 77.9%');
assert.equal(queueScore({pipeline_confidence: 0.9999997, confidence_kind: 'match_probability'}, dec).text, 'Match >99.9%');
assert.equal(queueScore({pipeline_confidence: 0.6, confidence_kind: 'evidence_score'}, dec).text, 'Score 0.60');
assert.equal(queueScore({pipeline_confidence: null}, dec).text, 'No score');
// Labels are escaped and copy has no em dashes.
const hostile = {...review, model_evidence: {...review.model_evidence, routing_rule: 'X<script>'}};
assert.ok(!modelEvidenceMarkup(hostile, esc).includes('<script>'));
const source = await readFile(new URL('../../apps/steward/static/model-evidence.js', import.meta.url), 'utf8');
assert.ok(!html.includes('—') && !source.includes('—'));

// Splink v4 gamma levels carry a readable label; the Splink label stays as a tooltip.
const v4 = {...review, model_evidence: {...review.model_evidence, comparisons: [
  {comparison: 'name_n', level: 'Level 2', level_label: 'Close spelling (90%+ similar)', level_detail: 'Normalised edit similarity >= 0.9', match_weight: 9}]}};
assert.match(modelEvidenceMarkup(v4, esc), /<td class="level" title="Splink level: Normalised edit similarity &gt;= 0\.9">Close spelling \(90%\+ similar\)<\/td>/);
assert.ok(!modelEvidenceMarkup(v4, esc).includes('Level 2'));

// Rule checks: only what fired or matters, in words; everything else collapsed.
const flags = (on = {}) => [...['rare_email_exact','rare_phone_exact','shared_email_exact','shared_phone_exact','home_address_exact',
  'work_address_exact','name_exact','given_name_exact','family_name_exact','home_postcode_exact','company_exact',
  'multilingual_name_pair','valid_dob_exact','valid_dob_contradiction','left_dob_is_default','right_dob_is_default',
  'personal_email_disagrees','personal_phone_disagrees'].map(k => [k, on[k] ?? 0]),
  ['name_similarity', on.name_similarity ?? 0.9231], ['address_similarity', 1], ['name_ai_similarity', null]];
const high = {left_record_key: 'l', right_record_key: 'r', features: flags({home_address_exact: 1, given_name_exact: 1, home_postcode_exact: 1, valid_dob_exact: 1}),
  model_evidence: {comparisons: [{comparison: 'dob_usable', level: 'Level 1', level_label: 'Exact'}]}};
assert.deepEqual(ruleChecks(high).map(c => [c.check, c.result, c.tone]), [
  ['Personal contact', 'No personal email or phone in common', 'against'],
  ['Name', '92% similar, given name exact', 'for'], ['Birth date', 'Same', 'for'], ['Home address', 'Same', 'for']]);
const checks = ruleChecksMarkup(high, esc, k => `Record ${k.toUpperCase()}`);
assert.match(checks, /<caption>Rule checks<\/caption>/);
assert.match(checks, /<details class="all-features"><summary>All rule features · 20<\/summary>/);
assert.ok(checks.includes('<td>Name spelling similarity</td><td>92%</td>') && checks.includes('<td>Birth date is the same</td><td>Yes</td>'));
assert.ok(checks.includes('Record L birth date is a source default') && checks.includes('1 rule-based feature not supplied'));
assert.ok(!/rare email exact|<td>0<\/td>/.test(checks));
const contact = {...high, features: flags({shared_phone_exact: 1, personal_email_disagrees: 1, left_dob_is_default: 1, name_similarity: 0.5})};
assert.deepEqual(ruleChecks(contact, k => `Record ${k}`).map(c => c.result), [
  'Different', 'Same, but also used by other people', '50% similar', 'Source default on Record l, ignored', '100% similar']);
assert.equal(featureValue('name_similarity', null), 'Not evaluated');
assert.equal(ruleChecksMarkup({features: [['name_exact', null]]}, esc), '');

// "Why this needs review": server reasons rendered in place, escaped, with linked cases.
const why = whyReviewMarkup({graph_checks_imported: true, notes: ['The resolver currently holds these records as 2 separate guests.'],
  reasons: [{tag: 'Birth dates conflict', title: 'A likely link was blocked', detail: 'Kept <apart>.', records: ['k1'], other_cases: ['review-0123456789abcdef']},
            {tag: 'No personal contact', title: 'Probable match', detail: 'D', facts: ['Agrees on birth date.'], records: []}]}, esc, k => `A · ${k}`);
assert.match(why, /^<section class="why-review"[^>]*><h3 id="why-review-title">Why this needs review<\/h3>/);
assert.ok(why.includes('<span class="tag">Birth dates conflict</span>') && why.includes('Kept &lt;apart&gt;.'));
assert.ok(why.includes('<span>A · k1</span>') && why.includes('data-open-case="review-0123456789abcdef">01234567</button>'));
assert.ok(why.includes('<p>Agrees on birth date.</p>') && why.includes('<ul class="why-notes"><li>The resolver currently holds'));
assert.equal(whyReviewMarkup(null, esc, String), '');
assert.match(whyReviewMarkup({graph_checks_imported: false, reasons: [{tag: 't', title: 'x', detail: 'y'}]}, esc, String), /Graph checks for this release are not imported/);
// The API fixture carries server-derived reasons for the contract case.
assert.ok(detail.review_reasons.reasons.length && detail.review_reasons.reasons.every(r => r.tag && r.title && r.detail));
console.log('Splink evidence: routing rule, probability, per-comparison weights, level labels, rule checks, review reasons and escaping passed.');
