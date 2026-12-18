/**
 * NEXIVO — Dashboard (host + customer + admin)
 */

/* ── Simple chart renderer (bar + line via canvas) ─────────────────────── */
const Charts = (() => {
  function bar(canvasId, labels, values, label = '') {
    const canvas = document.getElementById(canvasId);
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const W = canvas.width = canvas.offsetWidth * 2; canvas.style.width = '100%';
    const H = canvas.height = 200;
    const max = Math.max(...values, 1);
    const BAR = (W - 40) / (labels.length * 1.5);
    const gap = BAR / 2;
    const isLight = document.documentElement.getAttribute('data-theme') !== 'dark';
    const gold = '#C9A84C', text = isLight ? '#555' : '#aaa', bg = isLight ? '#fff' : '#1a1a1a';

    ctx.fillStyle = bg; ctx.fillRect(0, 0, W, H);

    values.forEach((v, i) => {
      const h = (v / max) * (H - 40);
      const x = 20 + i * (BAR + gap);
      const y = H - 20 - h;
      ctx.fillStyle = gold;
      ctx.beginPath(); ctx.roundRect(x, y, BAR, h, 3); ctx.fill();
      ctx.fillStyle = text; ctx.font = `${Math.max(16, BAR * .7)}px Inter`;
      ctx.textAlign = 'center';
      if (labels[i]) ctx.fillText(labels[i].slice(5), x + BAR/2, H - 5);
    });
  }

  function line(canvasId, labels, values) {
    const canvas = document.getElementById(canvasId);
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const W = canvas.width = canvas.offsetWidth * 2; canvas.style.width = '100%';
    const H = canvas.height = 200;
    const max = Math.max(...values, 1);
    const isLight = document.documentElement.getAttribute('data-theme') !== 'dark';
    const gold = '#C9A84C', bg = isLight ? '#fff' : '#1a1a1a';
    const W0 = 20, WN = W - 20;

    ctx.fillStyle = bg; ctx.fillRect(0, 0, W, H);

    const pts = values.map((v, i) => [
      W0 + (i / Math.max(values.length - 1, 1)) * (WN - W0),
      H - 20 - (v / max) * (H - 40)
    ]);

    // Gradient fill
    const grad = ctx.createLinearGradient(0, 0, 0, H);
    grad.addColorStop(0, 'rgba(201,168,76,.35)');
    grad.addColorStop(1, 'rgba(201,168,76,0)');
    ctx.beginPath(); ctx.moveTo(pts[0][0], H - 20);
    pts.forEach(([x, y]) => ctx.lineTo(x, y));
    ctx.lineTo(pts[pts.length-1][0], H - 20);
    ctx.fillStyle = grad; ctx.fill();

    // Line
    ctx.beginPath(); ctx.strokeStyle = gold; ctx.lineWidth = 3; ctx.lineJoin = 'round';
    pts.forEach(([x, y], i) => i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y));
    ctx.stroke();

    // Dots
    pts.forEach(([x, y]) => {
      ctx.beginPath(); ctx.arc(x, y, 5, 0, Math.PI*2);
      ctx.fillStyle = gold; ctx.fill();
    });
  }

  return { bar, line };
})();


/* ── Host dashboard ─────────────────────────────────────────────────────── */
async function loadHostDashboard() {
  const page = document.getElementById('host-dashboard');
  if (!page) return;
  Auth.requireAuth();

  try {
    const data = await Api.get('/analytics/host/');
    document.getElementById('stat-events').textContent = data.total_events;
    document.getElementById('stat-tickets').textContent = data.total_tickets_sold?.toLocaleString();
    document.getElementById('stat-revenue').textContent = `₦${Number(data.total_revenue).toLocaleString()}`;
    document.getElementById('stat-revenue-30d').textContent = `₦${Number(data.revenue_last_30_days).toLocaleString()}`;
    document.getElementById('stat-rating').textContent = parseFloat(data.average_rating).toFixed(1);

    if (data.revenue_by_day?.length) {
      Charts.bar('revenue-chart', data.revenue_by_day.map(r => r.day), data.revenue_by_day.map(r => parseFloat(r.revenue)));
    }

    const topList = document.getElementById('top-events-list');
    if (topList) {
      topList.innerHTML = data.top_events.map(e => `
        <tr>
          <td>${escHtml(e.title)}</td>
          <td>${e.tickets_sold}</td>
          <td>₦${Number(e.revenue).toLocaleString()}</td>
          <td>⭐ ${parseFloat(e.rating).toFixed(1)}</td>
          <td><a href="/events/${e.id}/analytics/" class="btn btn--ghost btn--sm">Details</a></td>
        </tr>`).join('');
    }
  } catch { Toast.error('Failed to load dashboard data.'); }
}


/* ── Host events management ─────────────────────────────────────────────── */
async function loadHostEvents() {
  const container = document.getElementById('host-events-list');
  if (!container) return;
  Auth.requireAuth();

  try {
    const data = await Api.get('/events/mine/');

    // Finished events are split out of the live list. Leaving them mixed in,
    // badged LIVE, made hosts think a past event was still selling — or that
    // it had been deleted when it vanished from the public listing.
    const all = data.results || [];
    const current = all.filter(e => !hasFinished(e.status, e.end_datetime));
    const past    = all.filter(e =>  hasFinished(e.status, e.end_datetime));

    const row = (event) => {
      const safeTitle = event.title.replace(/'/g, "\\'");
      let actionBtns = '';
      // One click publishes: the event goes live AND ticket sales open.
      // 'upcoming' is included so events stranded by the old two-step flow
      // can still be published with the same single button.
      if (event.status === 'draft' || event.status === 'pending_review' || event.status === 'upcoming') {
        actionBtns = `
          <a href="/events/${event.slug}/" class="btn btn--ghost btn--sm" target="_blank">Preview</a>
          <button class="btn btn--gold btn--sm" onclick="publishEvent('${event.slug}', this)" title="Publish — your event goes live and ticket sales open immediately">🚀 Publish Event</button>`;
      } else {
        actionBtns = `<a href="/events/${event.slug}/" class="btn btn--ghost btn--sm" target="_blank">View</a>`;
      }
      return `
      <tr>
        <td><strong>${escHtml(event.title)}</strong><br><small class="text-muted">${new Date(event.start_datetime).toLocaleDateString()}</small></td>
        <td><span class="badge badge--${statusBadge(event.status, event.end_datetime)}">${statusLabel(event.status, event.end_datetime)}</span></td>
        <td>${event.tickets_sold_count}</td>
        <td><div class="table-actions">
          <a href="/dashboard/events/${event.slug}/manage/" class="btn btn--outline btn--sm">✏️ Manage</a>
          ${actionBtns}
          <a href="/dashboard/events/${event.slug}/affiliates/" class="btn btn--outline btn--sm">🤝 Affiliates</a>
          <button class="btn btn--sm" style="background:rgba(239,68,68,.1);color:#ef4444;border:1px solid rgba(239,68,68,.3)" onclick="deleteEvent('${event.slug}', '${safeTitle}')">Delete</button>
        </div></td>
      </tr>`;
    };

    container.innerHTML = current.length
      ? current.map(row).join('')
      : '<tr><td colspan="4" style="text-align:center;color:var(--text-mute);padding:24px">No live or upcoming events. Create one to get started.</td></tr>';

    renderPastHostEvents(past);
  } catch { Toast.error('Failed to load your events.'); }
}

/* Past events, shown separately so a host can see what they have run and
   that it is still on the public site rather than wondering where it went. */
function renderPastHostEvents(past) {
  const section = document.getElementById('host-past-section');
  const list = document.getElementById('host-past-list');
  if (!section || !list) return;

  if (!past.length) { section.hidden = true; return; }
  section.hidden = false;

  list.innerHTML = past.map(e => `
    <tr>
      <td><strong>${escHtml(e.title)}</strong><br><small class="text-muted">${new Date(e.start_datetime).toLocaleDateString()}</small></td>
      <td><span class="badge badge--gold">Completed</span></td>
      <td>${e.tickets_sold_count}</td>
      <td><div class="table-actions">
        <a href="/events/${e.slug}/" class="btn btn--ghost btn--sm" target="_blank">View</a>
        <a href="/dashboard/events/${e.slug}/manage/" class="btn btn--outline btn--sm">Manage</a>
        <a href="/api/v1/analytics/event/${e.id}/export/csv/" class="btn btn--outline btn--sm" download>Export CSV</a>
      </div></td>
    </tr>`).join('');
}

async function publishEvent(slug, btn) {
  if (btn.dataset.busy === '1') return;   // guard against double clicks
  btn.dataset.busy = '1';
  btn.disabled = true; btn.textContent = 'Publishing…';
  try {
    await Api.post(`/events/${slug}/publish/`);
    Toast.success('🚀 Your event is LIVE! Ticket sales are open and it\'s visible on the home page.');
    loadHostEvents();
  } catch(err) {
    Toast.error(err?.detail || 'Could not publish event.');
    btn.dataset.busy = '0';
    btn.disabled = false; btn.textContent = '🚀 Publish Event';
  }
}
window.publishEvent = publishEvent;

// Back-compat: older pages/buttons may still reference these names.
window.announceEvent = publishEvent;
window.goLiveEvent = publishEvent;

async function deleteEvent(slug, title) {
  // Show inline confirmation instead of browser confirm() which is blocked in artifacts
  const confirmed = await new Promise(resolve => {
    const backdrop = document.createElement('div');
    backdrop.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.7);z-index:9999;display:flex;align-items:center;justify-content:center;padding:20px';
    backdrop.innerHTML = `
      <div style="background:var(--surface-1,#1c1c1c);border:1px solid rgba(255,255,255,.1);border-radius:16px;padding:32px;max-width:400px;width:100%;text-align:center">
        <div style="font-size:2.5rem;margin-bottom:12px">🗑️</div>
        <h3 style="margin:0 0 8px;font-size:1.125rem">Delete Event?</h3>
        <p style="color:var(--text-mute,#888);font-size:.875rem;margin:0 0 24px">"${title}" will be permanently deleted along with all its ticket types. This cannot be undone.</p>
        <div style="display:flex;gap:12px;justify-content:center">
          <button id="_del-cancel" style="flex:1;padding:10px;border-radius:8px;border:1px solid rgba(255,255,255,.15);background:transparent;color:inherit;cursor:pointer;font-size:.875rem">Cancel</button>
          <button id="_del-confirm" style="flex:1;padding:10px;border-radius:8px;border:none;background:#ef4444;color:#fff;cursor:pointer;font-size:.875rem;font-weight:600">Yes, Delete</button>
        </div>
      </div>`;
    document.body.appendChild(backdrop);
    backdrop.querySelector('#_del-cancel').onclick  = () => { backdrop.remove(); resolve(false); };
    backdrop.querySelector('#_del-confirm').onclick = () => { backdrop.remove(); resolve(true); };
    backdrop.onclick = e => { if (e.target === backdrop) { backdrop.remove(); resolve(false); } };
  });

  if (!confirmed) return;

  try {
    await Api.delete(`/events/${slug}/`);
    Toast.success('Event deleted.');
    loadHostEvents();
  } catch(err) {
    Toast.error(err?.detail || 'Could not delete event. It may have active bookings.');
  }
}
window.deleteEvent = deleteEvent;


/* ── Customer tickets ────────────────────────────────────────────────────── */
async function loadMyTickets() {
  const container = document.getElementById('my-tickets');
  if (!container) return;
  Auth.requireAuth();

  try {
    const data = await Api.get('/tickets/mine/');
    if (!data.results.length) {
      container.innerHTML = '<p class="text-muted text-center mt-32">No tickets yet. <a href="/events/">Browse events →</a></p>';
      return;
    }
    container.innerHTML = data.results.map(ticket => `
      <div class="ticket-card ${ticket.status === 'used' ? 'ticket-card--used' : ''}">
        <div class="ticket-card__body">
          <h3 class="ticket-card__event">${ticket.event_title}</h3>
          <p class="ticket-card__meta">${ticket.ticket_type_name} · <span class="badge badge--${ticket.status === 'valid' ? 'green' : 'grey'}">${ticket.status}</span></p>
          <code class="ticket-card__code">${ticket.ticket_code}</code>
          <div class="flex gap-8 mt-16">
            <a href="/api/v1/tickets/${ticket.ticket_code}/download/" class="btn btn--outline btn--sm" download>Download PDF</a>
            ${ticket.can_be_transferred
              ? `<button class="btn btn--ghost btn--sm" onclick="showTransferModal('${ticket.id}', '${ticket.ticket_code}')">Transfer</button>`
              : ''}
          </div>
        </div>
        <div class="ticket-card__qr">
          ${ticket.qr_image ? `<img src="${ticket.qr_image}" alt="QR code" width="80">` : '<div class="spinner"></div>'}
        </div>
      </div>`).join('');
  } catch { Toast.error('Failed to load your tickets.'); }
}

function showTransferModal(ticketId, ticketCode) {
  document.getElementById('transfer-ticket-code').value = ticketCode;
  Modal.open('transfer-modal');
}


/* ── QR Scanner (host check-in dashboard) ────────────────────────────────── */
const Scanner = (() => {
  let eventId;

  let lastCode = '', lastAt = 0, cameraBusy = false;
  const history = [];

  function addHistory(code, data) {
    history.unshift({ code, holder: data.holder_name || '', result: data.result, at: new Date() });
    const body = document.getElementById('scan-history-body');
    if (!body) return;
    const label = { success: 'Checked in', duplicate: 'Already used', invalid: 'Invalid', wrong_event: 'Wrong event', cancelled_ticket: 'Cancelled' };
    body.innerHTML = history.slice(0, 15).map(h => {
      const short = String(h.code).split('.')[0];
      const cls = h.result === 'success' ? 'badge--green' : h.result === 'duplicate' ? 'badge--gold' : 'badge--red';
      return `<tr><td style="font-family:monospace;font-size:.75rem">${short.replace(/[<>&"]/g, '')}</td><td>${String(h.holder).replace(/[<>&"]/g, '')}</td>
        <td><span class="badge ${cls}">${label[h.result] || h.result}</span></td><td>${h.at.toLocaleTimeString()}</td></tr>`;
    }).join('');
  }

  async function scan(code) {
    if (!code) return;
    const resultEl = document.getElementById('scan-result');
    if (resultEl) { resultEl.className = 'scan-result'; resultEl.textContent = 'Verifying…'; }

    try {
      let data;
      try {
        data = await Api.post(`/tickets/scan/${eventId}/`, {
          code,
          client_scanned_at: new Date().toISOString(),
          device_id: navigator.userAgent.slice(0, 50),
        });
      } catch (err) {
        // The server answers 409 for "invalid", "already used", "wrong event"
        // and so on. That's a real answer, not a network failure: show it.
        if (err && err.result) data = err;
        else throw err;
      }

      if (resultEl) {
        resultEl.className = `scan-result scan-result--${data.result === 'success' ? 'success' : data.result === 'duplicate' ? 'duplicate' : 'error'}`;
        resultEl.textContent = data.holder_name ? `${data.message} — ${data.holder_name}${data.ticket_type ? ' (' + data.ticket_type + ')' : ''}` : data.message;
      }
      addHistory(code, data);
      if (data.result === 'success') {
        navigator.vibrate?.([100, 50, 100]);
        updateScanStats();
      }
    } catch {
      if (resultEl) { resultEl.className = 'scan-result scan-result--error'; resultEl.textContent = 'Network error. Try again.'; }
    }
  }

  async function updateScanStats() {
    try {
      const data = await Api.get(`/analytics/event/${eventId}/`);
      document.getElementById('scan-checkedin').textContent = data.checked_in;
      document.getElementById('scan-total').textContent = data.tickets_sold;
    } catch {}
  }

  function init() {
    const page = document.getElementById('scanner-page');
    if (!page) return;
    eventId = document.getElementById('scanner-event-id')?.value;
    if (!eventId) return;
    Auth.requireAuth();

    // Manual code input
    const input = document.getElementById('manual-scan-input');
    const btn = document.getElementById('manual-scan-btn');
    if (btn && input) {
      btn.addEventListener('click', () => { scan(input.value.trim()); input.value = ''; });
      input.addEventListener('keydown', e => { if (e.key === 'Enter') { scan(input.value.trim()); input.value = ''; } });
    }
    // Simulate barcode scanner: listens for rapid keyboard input ending in Enter
    let barcodeBuffer = '', barcodeTimer;
    document.addEventListener('keypress', e => {
      if (e.target.tagName === 'INPUT') return;
      clearTimeout(barcodeTimer);
      barcodeBuffer += e.key;
      barcodeTimer = setTimeout(() => barcodeBuffer = '', 100);
      if (e.key === 'Enter' && barcodeBuffer.length > 4) {
        scan(barcodeBuffer.replace('Enter', '').trim());
        barcodeBuffer = '';
      }
    });
    updateScanStats();
    startCamera();
    document.getElementById('scan-camera-btn')?.addEventListener('click', startCamera);
    const copyBtn = document.getElementById('door-link-copy');
    copyBtn?.addEventListener('click', () => {
      const el = document.getElementById('door-link');
      navigator.clipboard?.writeText(el.value).then(() => { copyBtn.textContent = 'Copied'; },
        () => { el.select(); }).catch(() => el.select());
    });
  }

  // Camera: same approach as the public check-in page (jsQR on video frames).
  async function startCamera() {
    const video = document.getElementById('scan-video');
    const msg = document.getElementById('scan-camera-msg');
    if (!video || cameraBusy) return;
    if (!navigator.mediaDevices?.getUserMedia || typeof jsQR === 'undefined') {
      if (msg) msg.querySelector('p').textContent = 'Camera not available on this device — type the code below.';
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'environment', width: { ideal: 1280 }, height: { ideal: 720 } },
      });
      video.srcObject = stream;
      await video.play();
      cameraBusy = true;
      if (msg) msg.style.display = 'none';
      const canvas = document.createElement('canvas');
      const ctx = canvas.getContext('2d', { willReadFrequently: true });
      let paused = false;
      const tick = () => {
        if (!paused && video.readyState === video.HAVE_ENOUGH_DATA) {
          canvas.width = video.videoWidth; canvas.height = video.videoHeight;
          ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
          const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
          const found = jsQR(img.data, img.width, img.height, { inversionAttempts: 'attemptBoth' });
          const now = Date.now();
          if (found && found.data && !(found.data === lastCode && now - lastAt < 4000)) {
            lastCode = found.data; lastAt = now; paused = true;
            scan(found.data).finally(() => setTimeout(() => { paused = false; }, 1500));
          }
        }
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    } catch (e) {
      if (msg) {
        msg.style.display = 'flex';
        msg.querySelector('p').textContent = 'Camera blocked. Allow camera access for this site, then tap Start camera.';
      }
    }
  }

  return { init };
})();


/* ── Platform admin dashboard ─────────────────────────────────────────────── */
async function loadPlatformDashboard() {
  const page = document.getElementById('admin-dashboard');
  if (!page) return;
  Auth.requireAuth();

  try {
    const user = JSON.parse(localStorage.getItem('nexivo_user') || 'null');
    if (!user || user.role !== 'super_admin') return;
    const data = await Api.get('/analytics/platform/');
    document.getElementById('stat-gmv').textContent = `₦${Number(data.total_gmv).toLocaleString()}`;
    document.getElementById('stat-platform-rev').textContent = `₦${Number(data.total_platform_revenue).toLocaleString()}`;
    document.getElementById('stat-total-users').textContent = data.total_users.toLocaleString();
    document.getElementById('stat-live-events').textContent = data.live_events;
    document.getElementById('stat-open-disputes').textContent = data.open_disputes;

    if (data.revenue_by_month?.length) {
      Charts.line('platform-revenue-chart',
        data.revenue_by_month.map(r => r.month),
        data.revenue_by_month.map(r => parseFloat(r.platform_cut))
      );
    }
  } catch { Toast.error('Failed to load platform analytics.'); }
}


/* ── Helpers ──────────────────────────────────────────────────────────────── */
function statusBadge(status, endDatetime) {
  if (hasFinished(status, endDatetime)) return 'gold';
  return { published: 'green', upcoming: 'blue', draft: 'grey', pending_review: 'grey', suspended: 'red', cancelled: 'red', completed: 'gold' }[status] || 'grey';
}

function statusLabel(status, endDatetime) {
  if (hasFinished(status, endDatetime)) return 'Completed';
  return { published: 'Live', upcoming: 'Upcoming', draft: 'Draft', pending_review: 'Pending Review', suspended: 'Suspended', cancelled: 'Cancelled', completed: 'Completed' }[status] || status;
}

/* An event is never marked completed in the database — it stays "published"
   for ever. So the dashboard showed finished events as LIVE while the public
   listing had already dropped them, which looked like the event had been
   deleted. Work it out from the end time instead. */
function hasFinished(status, endDatetime) {
  if (status !== 'published' || !endDatetime) return false;
  const end = new Date(endDatetime);
  return !isNaN(end) && end < new Date();
}


/* ── Auto-init ────────────────────────────────────────────────────────────── */
document.addEventListener('DOMContentLoaded', () => {
  loadHostDashboard();
  loadHostEvents();
  loadMyTickets();
  loadPlatformDashboard();
  Scanner.init();
});