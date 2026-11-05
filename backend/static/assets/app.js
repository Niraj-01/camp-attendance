// Helpers shared by the dashboard and the capture desk.
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch {} },
};

async function request(path, options) {
  let r;
  try { r = await fetch(path, options); }
  catch { throw new Error('Cannot reach the camp computer. Check the connection and try again.'); }
  if (r.status === 401) { location.href = '/login.html'; throw new Error('Please enter the PIN again.'); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Something went wrong. Please try again.');
  return data;
}
const getJSON = path => request(path);
const postJSON = (path, body) => request(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body ?? {})});
const postForm = (path, form) => request(path, {method:'POST', body:form});

let toastTimer;
function toast(message, bad) {
  $('toast')?.remove();
  clearTimeout(toastTimer);
  const el = Object.assign(document.createElement('div'), {id:'toast', textContent:message});
  el.setAttribute('role', 'status');
  if (bad) el.className = 'bad';
  document.body.append(el);
  toastTimer = setTimeout(() => el.remove(), bad ? 6000 : 3500);
}

// Shows a working label on a button while `fn` runs.
async function working(btn, label, fn) {
  const before = btn.innerHTML;
  btn.disabled = true;
  btn.textContent = label;
  try { return await fn(); }
  finally { btn.disabled = false; btn.innerHTML = before; }
}

function campLine(camp) {
  const title = s => s.toLowerCase().replace(/\b\w/g, c => c.toUpperCase());
  const times = [camp.report_time && `reporting ${camp.report_time}`, camp.depart_time && `departure ${camp.depart_time}`].filter(Boolean);
  return [`${camp.name}-${camp.number}`, camp.unit, title(camp.place), `${camp.from} to ${camp.to}`, ...times].join(' · ');
}

function candidateCard(c, onclick) {
  return `<button type="button" class="cand" onclick="${onclick}">
    ${c.photo ? `<img src="${c.photo}" alt="" loading="lazy">` : ''}
    <b>${esc(c.name)}</b><small>${esc(c.regimental_no)}</small><small>${esc(c.school)}</small>
    ${c.score != null ? `<small class="${c.score >= 0.45 ? 'sim' : ''}">${Math.max(0, c.score * 100).toFixed(0)}% similar</small>` : ''}</button>`;
}
