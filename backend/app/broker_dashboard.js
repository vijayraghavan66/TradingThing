'use strict';
const byId = (id) => document.getElementById(id);
async function show(id, path, options) {
  try {
    const response = await fetch(path, options);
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
