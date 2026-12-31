/* Nexivo assistant — the "Ask Nexivo" chat bubble on every page.
   Talks to /api/v1/assistant/ask/. Everything the server sends is shown as
   text (never as HTML); only links to nexivo.com.ng are made clickable. */
(() => {
  const HIDE_ON = [/^\/checkin\//, /^\/dashboard\/scanner/];
  if (HIDE_ON.some(r => r.test(location.pathname))) return;

  const css = `
  #nxa-btn{position:fixed;right:16px;bottom:calc(18px + env(safe-area-inset-bottom,0px));z-index:9998;
    background:var(--gold,#D4AF46);color:#111;border:0;border-radius:999px;padding:12px 18px;font-weight:700;
    font-size:.9rem;box-shadow:0 6px 24px rgba(0,0,0,.35);cursor:pointer;display:flex;gap:8px;align-items:center}
  #nxa-panel{position:fixed;right:16px;bottom:calc(76px + env(safe-area-inset-bottom,0px));z-index:9999;
    width:min(370px,calc(100vw - 32px));height:min(540px,calc(100vh - 120px));display:flex;flex-direction:column;
    background:var(--surface,#141414);color:var(--text,#F7F5F0);border:1px solid var(--border-hi,rgba(255,255,255,.16));
    border-radius:16px;box-shadow:0 12px 40px rgba(0,0,0,.45);overflow:hidden}
  #nxa-panel[hidden],#nxa-btn[hidden]{display:none!important}
  #nxa-head{padding:14px 16px;border-bottom:1px solid var(--border,rgba(255,255,255,.09));display:flex;
    justify-content:space-between;align-items:center}
  #nxa-head b{font-size:.95rem} #nxa-head small{display:block;color:var(--text-sub,#A6A29A);font-size:.75rem;margin-top:2px}
  #nxa-x{background:none;border:0;color:var(--text-sub,#A6A29A);font-size:1.3rem;cursor:pointer;line-height:1}
  #nxa-log{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:10px}
  .nxa-m{max-width:86%;padding:10px 12px;border-radius:12px;font-size:.88rem;line-height:1.5;white-space:pre-wrap;
    overflow-wrap:anywhere}
  .nxa-bot{background:var(--surface-2,#1C1C1C);align-self:flex-start;border-top-left-radius:4px}
  .nxa-me{background:var(--gold-subtle,rgba(212,175,70,.12));border:1px solid var(--gold-dim,#B08F35);align-self:flex-end;
    border-top-right-radius:4px}
  .nxa-m a{color:var(--gold,#D4AF46)}
  .nxa-chips{display:flex;flex-wrap:wrap;gap:6px}
  .nxa-chips button{background:none;border:1px solid var(--border-hi,rgba(255,255,255,.16));color:var(--text,#F7F5F0);
    border-radius:999px;padding:6px 10px;font-size:.78rem;cursor:pointer}
  #nxa-form{display:flex;gap:8px;padding:10px;border-top:1px solid var(--border,rgba(255,255,255,.09))}
  #nxa-in{flex:1;min-width:0;background:var(--surface-3,#242424);color:var(--text,#F7F5F0);border:1px solid var(--border,rgba(255,255,255,.09));
    border-radius:10px;padding:10px 12px;font-size:.9rem}
  #nxa-send{background:var(--gold,#D4AF46);color:#111;border:0;border-radius:10px;padding:0 14px;font-weight:700;cursor:pointer}
  #nxa-send:disabled{opacity:.5}`;
  const style = document.createElement('style'); style.textContent = css; document.head.appendChild(style);

  const btn = document.createElement('button');
  btn.id = 'nxa-btn'; btn.type = 'button'; btn.setAttribute('aria-label', 'Ask Nexivo');
  btn.textContent = '💬 Ask Nexivo';
  const panel = document.createElement('div');
  panel.id = 'nxa-panel'; panel.hidden = true; panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-label', 'Nexivo assistant');
  panel.innerHTML = `<div id="nxa-head"><div><b>Nexivo assistant</b><small>Tickets, payments, events and payouts</small></div>
    <button id="nxa-x" type="button" aria-label="Close">×</button></div>
    <div id="nxa-log" aria-live="polite"></div>
    <form id="nxa-form" autocomplete="off"><input id="nxa-in" maxlength="2000" placeholder="Type your question…" aria-label="Your question">
    <button id="nxa-send" type="submit">Send</button></form>`;
  document.body.append(btn, panel);

  const log = panel.querySelector('#nxa-log'), form = panel.querySelector('#nxa-form'),
        input = panel.querySelector('#nxa-in'), send = panel.querySelector('#nxa-send');
  let awaiting = '', earlier = '', started = false;

  function addText(el, text) {
    // Plain text, with Nexivo links made clickable.
    const parts = String(text).split(/(https:\/\/nexivo\.com\.ng\/[^\s)]*)/g);
    parts.forEach((p, i) => {
      if (i % 2) { const a = document.createElement('a'); a.href = p; a.textContent = p.replace('https://', ''); el.append(a); }
      else el.append(document.createTextNode(p));
    });
  }
  function say(text, who) {
    const m = document.createElement('div');
    m.className = 'nxa-m ' + (who === 'me' ? 'nxa-me' : 'nxa-bot');
    addText(m, text); log.append(m); log.scrollTop = log.scrollHeight;
    return m;
  }
  function chips(list) {
    if (!list || !list.length) return;
    const row = document.createElement('div'); row.className = 'nxa-chips';
    list.forEach(t => { const b = document.createElement('button'); b.type = 'button'; b.textContent = t;
      b.onclick = () => { row.remove(); ask(t); }; row.append(b); });
    log.append(row); log.scrollTop = log.scrollHeight;
  }

  async function ask(text) {
    text = text.trim(); if (!text) return;
    say(text, 'me'); send.disabled = true;
    const wait = say('…', 'bot');
    const headers = { 'Content-Type': 'application/json' };
    const token = localStorage.getItem('nexivo_access');
    if (token) headers.Authorization = 'Bearer ' + token;
    try {
      const res = await fetch('/api/v1/assistant/ask/', { method: 'POST', headers,
        body: JSON.stringify({ message: text, awaiting, earlier: awaiting ? earlier : '' }) });
      const data = await res.json().catch(() => ({}));
      wait.remove();
      if (res.status === 429) { say("You've sent a lot of messages quickly. Please wait a minute and try again.", 'bot'); return; }
      if (!res.ok) { say('Something went wrong on our side. Please try again, or email teetimo29@gmail.com.', 'bot'); return; }
      if (!awaiting) earlier = text;
      awaiting = data.awaiting || '';
      say(data.text || '', 'bot');
      chips(data.suggestions);
    } catch (e) {
      wait.remove(); say("I couldn't connect. Check your internet and try again.", 'bot');
    } finally { send.disabled = false; input.focus(); }
  }

  function open() {
    panel.hidden = false; btn.hidden = true;
    if (!started) {
      started = true;
      say("Hi! I'm Nexivo's assistant. I can resend tickets, check a payment with Paystack, and help with events and payouts.", 'bot');
      chips(['Resend my ticket', 'I paid but got no ticket', "My event isn't showing", 'When do I get paid?']);
    }
    setTimeout(() => input.focus(), 50);
  }
  btn.onclick = open;
  panel.querySelector('#nxa-x').onclick = () => { panel.hidden = true; btn.hidden = false; };
  form.addEventListener('submit', e => { e.preventDefault(); const t = input.value; input.value = ''; ask(t); });
  window.NexivoAssistant = { open };
})();
