/**
 * NEXIVO — Events browse, search, filter, detail, checkout
 */
// escHtml() lives in nexivo.js, loaded on every page.

/* ── Event listing page ───────────────────────────────────────────────── */
const EventBrowse = (() => {
  let state = { page: 1, search: '', category: '', event_type: '', loading: false };

  async function load() {
    if (state.loading) return;
    state.loading = true;
    const grid = document.getElementById('events-grid');
    const loader = document.getElementById('events-loader');
    const empty = document.getElementById('events-empty');
    if (!grid) return;

    if (loader) loader.classList.remove('hidden');
    grid.style.opacity = '.5';

    const params = new URLSearchParams();
    if (state.search)     params.set('search', state.search);
    if (state.category)   params.set('category', state.category);
    if (state.event_type) params.set('event_type', state.event_type);
    params.set('page', state.page);

    try {
      const data = await Api.get(`/events/?${params}`, true);
      grid.innerHTML = data.results.map(renderEventCard).join('');
      if (empty) empty.classList.toggle('hidden', data.count > 0);

      // Pagination
      const pagination = document.getElementById('pagination');
      if (pagination) {
        pagination.innerHTML = '';
        pagination.className = 'pagination';
        if (data.previous) {
          const btn = document.createElement('button');
          btn.className = 'page-btn';
          btn.textContent = '←';
          btn.title = 'Previous page';
          btn.onclick = () => { state.page--; load(); window.scrollTo(0,0); };
          pagination.appendChild(btn);
        }
        // Page number indicator
        if (data.count > 0) {
          const info = document.createElement('span');
          info.style.cssText = 'font-size:.8125rem;color:var(--text-mute);padding:0 8px';
          const totalPages = Math.ceil(data.count / (data.results.length || 1));
          info.textContent = `Page ${state.page}`;
          pagination.appendChild(info);
        }
        if (data.next) {
          const btn = document.createElement('button');
          btn.className = 'page-btn';
          btn.textContent = '→';
          btn.title = 'Next page';
          btn.onclick = () => { state.page++; load(); window.scrollTo(0,0); };
          pagination.appendChild(btn);
        }
        // Count display
        const countEl = document.getElementById('filter-count');
        if (countEl) countEl.textContent = `${data.count} event${data.count !== 1 ? 's' : ''}`;
      }
    } catch(e) {
      Toast.error('Failed to load events. Please refresh.');
    } finally {
      grid.style.opacity = '1';
      if (loader) loader.classList.add('hidden');
      state.loading = false;
    }
  }

  function renderEventCard(event) {
    const isFree = event.min_price == null || parseFloat(event.min_price) === 0;
    const priceText = isFree ? 'Free' : Money.fmt(event.min_price, event.currency);
    const priceLabel = isFree ? '' : '<span class="ev-card__price-sub"> / ticket</span>';
    const d = new Date(event.start_datetime);
    const day = d.getDate();
    const mon = d.toLocaleDateString('en', { month: 'short' }).toUpperCase();
    const dateStr = d.toLocaleDateString('en-NG', { weekday:'short', month:'short', day:'numeric' });

    let statusBadge = '';
    if (event.is_featured) statusBadge = '<span class="ev-card__status ev-card__status--featured">Featured</span>';
    else if (isFree)       statusBadge = '<span class="ev-card__status ev-card__status--free">Free</span>';
    else if (event.is_trending) statusBadge = '<span class="ev-card__status ev-card__status--trending">Trending</span>';

    const img = event.banner_image
      ? `<img src="${event.banner_image}" alt="${escHtml(event.title)}" loading="lazy">`
      : `<div class="ev-card__img-placeholder">🎭</div>`;

    const cat = event.category_name || event.event_type || '';
    const loc = event.city || event.venue_name || '';

    return `
      <div class="ev-card">
        <div class="ev-card__img-wrap">
          ${img}
          <div class="ev-card__date-badge">
            <span class="day">${day}</span>
            <span class="mon">${mon}</span>
          </div>
          ${statusBadge}
          <div class="ev-card__cta">
            <a href="/events/${event.slug}/" class="ev-card__cta-btn">Get Tickets →</a>
          </div>
        </div>
        <div class="ev-card__body">
          ${cat ? `<div class="ev-card__category">${escHtml(cat)}</div>` : ''}
          <h3 class="ev-card__title">
            <a href="/events/${event.slug}/" style="color:inherit;text-decoration:none">${escHtml(event.title)}</a>
          </h3>
          <div class="ev-card__meta">
            <div class="ev-card__meta-row">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>
              ${escHtml(dateStr)}
            </div>
            ${loc ? `<div class="ev-card__meta-row">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>
              ${escHtml(loc)}
            </div>` : ''}
          </div>
        </div>
        <div class="ev-card__foot">
          <div class="ev-card__price">${priceText}${priceLabel}</div>
          <a href="/events/${event.slug}/" class="ev-card__book">Book <span>→</span></a>
        </div>
      </div>`;
  }

  function init() {
    if (!document.getElementById('events-grid')) return;

    // Read initial state from URL params (e.g. from homepage search)
    const urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get('search')) {
      state.search = urlParams.get('search');
      const searchInput = document.getElementById('search-input');
      if (searchInput) searchInput.value = state.search;
    }
    if (urlParams.get('category')) state.category = urlParams.get('category');
    if (urlParams.get('event_type')) state.event_type = urlParams.get('event_type');

    load();

    // Search
    let searchTimer;
    document.getElementById('search-input')?.addEventListener('input', e => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => { state.search = e.target.value; state.page = 1; load(); }, 350);
    });

    // Category chips
    document.querySelectorAll('.filter-chip[data-category]').forEach(chip => {
      chip.addEventListener('click', () => {
        document.querySelectorAll('.filter-chip[data-category]').forEach(c => c.classList.remove('filter-chip--active'));
        const val = chip.dataset.category;
        state.category = state.category === val ? '' : val;
        if (state.category) chip.classList.add('filter-chip--active');
        state.page = 1; load();
      });
    });

    // Type chips
    document.querySelectorAll('.filter-chip[data-type]').forEach(chip => {
      chip.addEventListener('click', () => {
        document.querySelectorAll('.filter-chip[data-type]').forEach(c => c.classList.remove('filter-chip--active'));
        const val = chip.dataset.type;
        state.event_type = state.event_type === val ? '' : val;
        if (state.event_type) chip.classList.add('filter-chip--active');
        state.page = 1; load();
      });
    });
  }

  return { init };
})();


/* ── Event detail & checkout ──────────────────────────────────────────── */
const EventDetail = (() => {
  let selections = {};

  /**
   * Pull a human-readable message out of whatever the API layer threw.
   * DRF speaks in several shapes depending on where the error came from:
   *   "Sold out."                                  (plain string)
   *   ["General Admission is sold out."]           (ValidationError list)
   *   {detail: "..."}                              (APIException)
   *   {non_field_errors: ["..."]}                  (serializer, non-field)
   *   {event_id: ["This field is required."]}      (serializer, per-field)
   * Showing the real text matters: a generic "Validation failed" hides
   * exactly the information needed to tell a sold-out event from a bad form.
   */
  function errorMessage(err) {
    const FALLBACK = 'Checkout failed. Please try again.';
    const seen = new Set();

    function dig(value, depth) {
      if (value == null || depth > 4) return null;
      if (typeof value === 'string') {
        const text = value.trim();
        return text || null;
      }
      if (typeof value !== 'object') return null;
      if (seen.has(value)) return null;
      seen.add(value);

      if (Array.isArray(value)) {
        for (const entry of value) {
          const found = dig(entry, depth + 1);
          if (found) return found;
        }
        return null;
      }

      // Most specific keys first, then any remaining field errors.
      const ordered = ['detail', 'message', 'non_field_errors', 'errors', 'data', 'body', 'response'];
      for (const key of ordered) {
        if (key in value) {
          const found = dig(value[key], depth + 1);
          if (found) return found;
        }
      }
      for (const key of Object.keys(value)) {
        if (ordered.includes(key) || key === 'status' || key === 'stack') continue;
        const found = dig(value[key], depth + 1);
        if (found) return found;
      }
      return null;
    }

    return dig(err, 0) || FALLBACK;
  }

  function initCountdown(targetDateStr) {
    const target = new Date(targetDateStr);
    const el = document.getElementById('event-countdown');
    if (!el) return;

    function tick() {
      const diff = target - Date.now();
      if (diff <= 0) { el.innerHTML = '<p class="text-gold">Event has started!</p>'; return; }
      const d = Math.floor(diff / 86400000);
      const h = Math.floor((diff % 86400000) / 3600000);
      const m = Math.floor((diff % 3600000) / 60000);
      const s = Math.floor((diff % 60000) / 1000);
      el.innerHTML = `
        <div class="countdown">
          ${[['Days',d],['Hrs',h],['Min',m],['Sec',s]].map(([l,v]) => `
            <div class="countdown__unit">
              <div class="countdown__number">${String(v).padStart(2,'0')}</div>
              <div class="countdown__label">${l}</div>
            </div>`).join('')}
        </div>`;
      setTimeout(tick, 1000);
    }
    tick();
  }

  function updateTotal() {
    let subtotal = 0;
    Object.entries(selections).forEach(([id, {price, qty}]) => { subtotal += price * qty; });
    const subtotalEl = document.getElementById('checkout-subtotal');
    const finalEl   = document.getElementById('checkout-final');
    const btnEl     = document.getElementById('checkout-btn');
    const formatted = Money.fmt(subtotal, document.getElementById('event-currency')?.value);
    if (subtotalEl) subtotalEl.textContent = formatted;
    if (finalEl)    finalEl.textContent    = formatted;
    if (btnEl) btnEl.disabled = Object.values(selections).every(s => s.qty === 0);
  }

  async function submitCheckout() {
    const items = Object.entries(selections)
      .filter(([,s]) => s.qty > 0)
      .map(([id, s]) => ({ ticket_type_id: id, quantity: s.qty }));

    if (!items.length) { Toast.error('Please select at least one ticket.'); return; }

    // If logged in proceed normally
    if (Auth.isLoggedIn()) {
      await processCheckout(items);
      return;
    }

    // Guest checkout — show modal for name and email
    showGuestModal(items);
  }

  function showGuestModal(items) {
    // Create guest modal if it doesn't exist
    let modal = document.getElementById('guest-checkout-modal');
    if (!modal) {
      modal = document.createElement('div');
      modal.id = 'guest-checkout-modal';
      modal.className = 'modal-backdrop';
      modal.innerHTML = `
        <div class="modal" style="position:relative;max-width:420px">
          <button class="modal__close" onclick="document.getElementById('guest-checkout-modal').classList.remove('is-open');document.body.classList.remove('modal-open')">×</button>
          <h2 class="modal__title" style="margin-bottom:4px">Almost there! 🎟️</h2>
          <p class="text-muted" style="margin-bottom:20px;font-size:.875rem">Enter your details to receive your ticket</p>
          <div class="form-group" style="margin-bottom:14px">
            <label class="form-label">First Name *</label>
            <input class="form-input" id="guest-firstname" type="text" placeholder="Your first name">
          </div>
          <div class="form-group" style="margin-bottom:14px">
            <label class="form-label">Last Name *</label>
            <input class="form-input" id="guest-lastname" type="text" placeholder="Your last name">
          </div>
          <div class="form-group" style="margin-bottom:20px">
            <label class="form-label">Email Address *</label>
            <input class="form-input" id="guest-email" type="email" autocomplete="email" autocapitalize="off" spellcheck="false" placeholder="you@example.com">
            <p class="text-muted" style="font-size:.8125rem;margin-top:4px">Your QR code ticket will be sent here</p>
          </div>
          <div class="form-group" style="margin-bottom:20px">
            <label class="form-label">Confirm Email Address *</label>
            <input class="form-input" id="guest-email-confirm" type="email" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Type your email again"
              onpaste="return false" ondrop="return false">
            <p class="text-muted" style="font-size:.8125rem;margin-top:4px">Type it again — a wrong email means your ticket can't reach you</p>
          </div>
          <p id="guest-error" style="color:var(--error);font-size:.875rem;margin-bottom:12px;display:none"></p>
          <button class="btn btn--gold btn--full" id="guest-proceed-btn" onclick="proceedAsGuest()">Continue to Payment 🔒</button>
          <div style="text-align:center;margin-top:16px">
            <span class="text-muted" style="font-size:.8125rem">Already have an account? </span>
            <a href="/auth/login/" style="font-size:.8125rem;color:var(--gold)">Sign in</a>
          </div>
        </div>`;
      document.body.appendChild(modal);
    }
    modal.classList.add('is-open');
    document.body.classList.add('modal-open');
    // Store items for later use
    modal._items = items;
  }

  // Common misspellings of the email providers Nigerian buyers use. Returns
  // the corrected address, or null if the domain looks fine.
  function emailDomainTypo(email) {
    const at = email.lastIndexOf('@');
    const local = email.slice(0, at), domain = email.slice(at + 1).toLowerCase();
    const fixes = {
      'gmial.com': 'gmail.com', 'gmai.com': 'gmail.com', 'gmal.com': 'gmail.com',
      'gamil.com': 'gmail.com', 'gnail.com': 'gmail.com', 'gmaill.com': 'gmail.com',
      'gmail.con': 'gmail.com', 'gmail.co': 'gmail.com', 'gmail.cm': 'gmail.com',
      'gmail.om': 'gmail.com', 'gmail.comm': 'gmail.com', 'gmali.com': 'gmail.com',
      'gmailcom': 'gmail.com', 'gmail.coom': 'gmail.com', 'g.mail.com': 'gmail.com',
      'yaho.com': 'yahoo.com', 'yahooo.com': 'yahoo.com', 'yahoo.con': 'yahoo.com',
      'yhoo.com': 'yahoo.com', 'yahoo.co': 'yahoo.com',
      'hotmial.com': 'hotmail.com', 'hotmail.con': 'hotmail.com', 'hotmai.com': 'hotmail.com',
      'outlok.com': 'outlook.com', 'outlook.con': 'outlook.com', 'icloud.con': 'icloud.com',
    };
    return fixes[domain] ? `${local}@${fixes[domain]}` : null;
  }

  window.proceedAsGuest = async function proceedAsGuest() {
    const firstName = document.getElementById('guest-firstname').value.trim();
    const lastName = document.getElementById('guest-lastname').value.trim();
    const email = document.getElementById('guest-email').value.trim();
    const errEl = document.getElementById('guest-error');
    errEl.style.display = 'none';

    if (!firstName || !lastName || !email) {
      errEl.textContent = 'Please fill in all fields.';
      errEl.style.display = '';
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) {
      errEl.textContent = 'Please enter a valid email address.';
      errEl.style.display = '';
      return;
    }
    const confirmEmail = document.getElementById('guest-email-confirm').value.trim();
    if (email.toLowerCase() !== confirmEmail.toLowerCase()) {
      errEl.textContent = "The two emails don't match. Check them — your ticket goes to this address.";
      errEl.style.display = '';
      return;
    }
    const typo = emailDomainTypo(email);
    if (typo) {
      errEl.textContent = `Did you mean ${typo}? Please correct your email — your ticket goes to this address.`;
      errEl.style.display = '';
      return;
    }

    const modal = document.getElementById('guest-checkout-modal');
    const items = modal._items;

    await processCheckout(items, { first_name: firstName, last_name: lastName, email });
  }

  async function processCheckout(items, guestDetails = null) {
    const gateway = document.querySelector('input[name="gateway"]:checked')?.value || 'paystack';
    const couponCode = document.getElementById('coupon-input')?.value || '';
    const eventId = document.getElementById('event-id')?.value;

    // Guest checkout runs from the modal button; the page button isn't on
    // screen then (and vice versa). Guard both so a missing element can never
    // throw and masquerade as a server-side failure.
    const btn = document.getElementById('checkout-btn');
    const guestBtn = document.getElementById('guest-proceed-btn');
    const errEl = document.getElementById('guest-error');
    if (btn) { btn.disabled = true; btn.textContent = 'Processing…'; }
    if (guestBtn) { guestBtn.disabled = true; guestBtn.textContent = 'Processing…'; }
    if (errEl) errEl.style.display = 'none';

    try {
      const payload = {
        event_id: eventId, items, gateway,
        coupon_code: couponCode || undefined,
        affiliate_code: localStorage.getItem(`aff_${document.getElementById('event-slug')?.value || eventId}`) || undefined,
      };
      if (guestDetails) {
        payload.guest_first_name = guestDetails.first_name;
        payload.guest_last_name = guestDetails.last_name;
        payload.guest_email = guestDetails.email;
      }
      const data = await Api.post('/bookings/checkout/', payload);
      if (data.payment?.checkout_url) {
        window.location.href = data.payment.checkout_url;
      } else if (data.free && !Auth.isLoggedIn()) {
        // Guests can't open the tickets page; their ticket is in their email.
        const to = data.booking?.customer_email || 'your email';
        const note = `You're in! Your free ticket has been sent to ${to}.`;
        Toast.success(note);
        if (errEl) { errEl.textContent = note; errEl.style.color = 'var(--success, #16a34a)'; errEl.style.display = ''; }
        if (guestBtn) { guestBtn.textContent = 'Done ✓'; }
      } else {
        Toast.success('Booking confirmed!');
        setTimeout(() => window.location.href = '/dashboard/tickets/', 1500);
      }
    } catch (err) {
      const msg = errorMessage(err);
      Toast.error(msg);
      // The guest modal covers the page, so the toast alone can go unseen.
      if (errEl) { errEl.textContent = msg; errEl.style.display = ''; }
      if (btn) { btn.disabled = false; btn.textContent = 'Book Now'; }
      if (guestBtn) { guestBtn.disabled = false; guestBtn.textContent = 'Continue to Payment 🔒'; }
    }
  }

  async function toggleFavorite(slug, btn) {
    if (!Auth.isLoggedIn()) { Toast.gold('Sign in to save events'); return; }
    try {
      const data = await Api.post(`/events/${slug}/favorite/`);
      btn.textContent = data.favorited ? '❤️' : '🤍';
      Toast.gold(data.favorited ? 'Saved to favourites' : 'Removed from favourites');
    } catch { Toast.error('Could not update favourites'); }
  }

  function init() {
    const countdownDate = document.getElementById('countdown-date')?.value;
    if (countdownDate) initCountdown(countdownDate);

    document.querySelectorAll('.qty-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const row = btn.closest('.ticket-row');
        const id = row.dataset.ticketTypeId;
        const price = parseFloat(row.dataset.price);
        const display = row.querySelector('.qty-display');
        if (!selections[id]) selections[id] = { price, qty: 0 };
        const delta = btn.dataset.dir === 'up' ? 1 : -1;
        const max = parseInt(row.dataset.max || 10);
        selections[id].qty = Math.max(0, Math.min(max, selections[id].qty + delta));
        if (display) display.textContent = selections[id].qty;
        updateTotal();
      });
    });

    document.getElementById('checkout-btn')?.addEventListener('click', submitCheckout);

  // Track affiliate referral
  const urlParams = new URLSearchParams(window.location.search);
  const ref = urlParams.get('ref');
  const eventSlug = document.getElementById('event-slug')?.value;
  if (ref && eventSlug) {
    localStorage.setItem(`aff_${eventSlug}`, ref);
    fetch('/api/v1/affiliates/track/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ref: ref, event_slug: eventSlug }),
    }).catch(() => {});
  }

    const favBtn = document.getElementById('favorite-btn');
    const slug = document.getElementById('event-slug')?.value;
    if (favBtn && slug) favBtn.addEventListener('click', () => toggleFavorite(slug, favBtn));

    // Coupon validation
    document.getElementById('apply-coupon-btn')?.addEventListener('click', async () => {
      const code = document.getElementById('coupon-input')?.value;
      const eventId = document.getElementById('event-id')?.value;
      if (!code || !eventId) return;
      const subtotalStr = document.getElementById('checkout-subtotal')?.textContent.replace(/[^\d.]/g,'') || '0';
      try {
        const data = await Api.post('/coupons/validate/', { code, event_id: eventId, subtotal: parseFloat(subtotalStr) });
        const cur = document.getElementById('event-currency')?.value;
        Toast.success(`Coupon applied! You save ${Money.fmt(data.discount_amount, cur)}`);
        document.getElementById('coupon-discount').textContent = `-${Money.fmt(data.discount_amount, cur)}`;
        document.getElementById('checkout-final').textContent = Money.fmt(data.discounted_subtotal, cur);
      } catch (err) {
        Toast.error(errorMessage(err) || 'Invalid coupon code');
      }
    });
  }

  return { init };
})();


/* ── Auto-init ────────────────────────────────────────────────────────── */
document.addEventListener('DOMContentLoaded', () => {
  EventBrowse.init();
  EventDetail.init();
});
