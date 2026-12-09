'use strict';
const byId = (id) => document.getElementById(id);
async function show(id, path, options) {
  try {
    const response = await fetch('/execution' + path, options);
    const data = await response.json();
    const detail = JSON.stringify(data, null, 2);
    const status = {
      acknowledged: 'Sandbox broker acknowledged the request. This does not confirm a fill or final order status.',
      rejected: 'Sandbox request rejected. Review the reason below.',
      unknown: 'Sandbox outcome unknown. Review the audit before sending another request.',
      dispatching: 'Sandbox outcome pending. Review the audit before sending another request.',
    };
    const summary = id === 'result' && Object.hasOwn(status, data.state) ? status[data.state] : '';
    byId(id).textContent = summary ? `${summary}\n\n${detail}` : detail;
    return id === 'result'
      ? response.ok && ['acknowledged', 'rejected'].includes(data.state)
      : response.ok;
  } catch {
    byId(id).textContent = 'Response unavailable. Check the sandbox audit before issuing another order.';
    return false;
  }
}
byId('read').onclick = () => show('account', '/api/account/' + byId('view').value);
byId('audit').onclick = () => show('events', '/api/sandbox/audit');
byId('pause').onclick = () => show('events', '/api/sandbox/pause', {
  method: 'POST', headers: {'X-PaperTrade-Action': 'sandbox'},
});
byId('reconcile').onclick = () => show('checks', '/api/reconciliation');
byId('readiness').onclick = () => show('checks', '/api/readiness');
byId('proposals').onclick = () => show('checks', '/api/proposals');
const reviewButton = byId('record-review');
const reviewForm = byId('review');
let currentDraft = null;
let revision = 0;
function invalidateDraft() {
  revision += 1;
  currentDraft = null;
  reviewButton.disabled = true;
}
reviewForm.addEventListener('input', invalidateDraft);
async function reviewRequest(path, body) {
  const response = await fetch('/execution' + path, {method: 'POST', headers: {
    'Content-Type': 'application/json', 'X-PaperTrade-Action': 'review-only',
  }, body: JSON.stringify(body)});
  return response.json();
}
reviewForm.onsubmit = async (event) => {
  event.preventDefault();
  invalidateDraft();
  const submittedRevision = revision;
  const order = Object.fromEntries(new FormData(reviewForm));
  Object.assign(order, {quantity: Number(order.quantity), transaction_type: 'BUY', order_type: 'LIMIT'});
  try {
    const result = await reviewRequest('/api/review/draft', order);
    if (submittedRevision !== revision) return;
    byId('review-status').textContent = JSON.stringify(result, null, 2);
    if (result.draft?.state === 'draft_not_authorized') {
      currentDraft = result.draft;
      reviewButton.disabled = false;
    }
  } catch {
    if (submittedRevision === revision) byId('review-status').textContent = 'Review unavailable. No live order was sent.';
  }
};
reviewButton.onclick = async () => {
  if (!currentDraft) return;
  const {intent_id, digest} = currentDraft;
  invalidateDraft();
  const submittedRevision = revision;
  try {
    const result = await reviewRequest('/api/review/record', {intent_id, digest});
    if (submittedRevision === revision) byId('review-status').textContent = JSON.stringify(result, null, 2);
  } catch {
    if (submittedRevision === revision) byId('review-status').textContent = 'Review receipt unavailable. No live order was sent.';
  }
};
byId('ticket').onsubmit = async (event) => {
  event.preventDefault();
  const button = event.submitter;
  if (button.disabled) return;
  const {action, order_id, ...order} = Object.fromEntries(new FormData(event.currentTarget));
  order.quantity = Number(order.quantity);
  const body = action === 'place' ? order : action === 'modify' ? {order_id, order} : {order_id};
  const key = Array.from(crypto.getRandomValues(new Uint8Array(16)), (v) => v.toString(16).padStart(2, '0')).join('');
  button.disabled = true;
  const confirmed = await show('result', '/api/sandbox/' + action, {method: 'POST', headers: {
    'Content-Type': 'application/json', 'X-PaperTrade-Action': 'sandbox', 'Idempotency-Key': key,
  }, body: JSON.stringify(body)});
  // Ambiguity requires review; never turn a fetch failure into a fresh request automatically.
  if (confirmed) button.disabled = false;
};
