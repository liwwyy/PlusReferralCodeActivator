'use strict';
let csrf = '', busy = false;
const $ = id => document.getElementById(id);
const notice = message => { $('notice').textContent = message; };
async function post(path, body = {}, raw = false) {
  const response = await fetch('/api/' + path, {method:'POST', headers: {'X-CSRF-Token':csrf, 'Content-Type':raw ? 'text/plain' : 'application/json'}, body:raw ? body : JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Request failed');
  return data;
}
async function refresh() {
  try {
    const response = await fetch('/api/status', {cache:'no-store'});
    if (response.status === 401) { $('login').hidden = false; $('dashboard').hidden = true; return; }
    if (!response.ok) throw new Error('Unable to load status');
    const data = await response.json(); csrf = data.csrf;
    $('login').hidden = true; $('dashboard').hidden = false;
    $('count').textContent = `${data.token_count} tokens loaded`;
    $('state').textContent = data.active ? (data.waiting ? 'Waiting for code' : 'Processing') : 'Idle';
    $('answer-form').hidden = !data.waiting;
    $('start').disabled = data.active || data.token_count === 0;
    $('stop').disabled = !data.active;
    $('upload').disabled = $('delete').disabled = data.active;
    $('activity').replaceChildren(...data.messages.map(message => { const li = document.createElement('li'); li.textContent = message; return li; }));
    $('summary').textContent = data.error || (data.summary ? Object.entries(data.summary).map(([k,v]) => `${k}: ${v}`).join(' · ') : '');
  } catch (error) { notice(error.message); }
}
async function action(fn) { if (busy) return; busy = true; try { await fn(); notice(''); await refresh(); } catch (error) { notice(error.message); } finally { busy = false; } }
$('login-form').onsubmit = event => { event.preventDefault(); action(async () => { await post('login', {password:$('password').value}); $('password').value = ''; }); };
$('upload').onclick = () => action(async () => { const file = $('file').files[0]; if (!file) throw new Error('Choose a file first'); if (file.size > 1048576) throw new Error('File must be at most 1 MB'); if (!confirm('Replace the current token file?')) return; await post('upload', await file.arrayBuffer(), true); $('file').value = ''; });
$('delete').onclick = () => action(async () => { if (confirm('Delete the uploaded token file?')) await post('delete'); });
$('start').onclick = () => action(() => post('start'));
$('stop').onclick = () => action(() => post('stop'));
$('answer-form').onsubmit = event => { event.preventDefault(); action(async () => { await post('answer', {answer:$('code').value}); $('code').value = ''; }); };
$('skip').onclick = () => action(() => post('answer', {answer:'/skip'}));
$('logout').onclick = () => action(() => post('logout'));
refresh(); setInterval(refresh, 2500);
