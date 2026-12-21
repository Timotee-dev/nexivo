/*
 * Payout setup shared by the "Add your payout account" page and the
 * dashboard's Bank Account page. The host's country decides how they're paid:
 *   Nigeria            → Nigerian bank via Paystack (10-digit NUBAN)
 *   Rest of Africa     → local bank via Flutterwave
 *   UK/US/EU/Canada…   → "Connect with Stripe" (Stripe-hosted form)
 *   Anywhere else      → free events only for now
 */
const Payout = (() => {
  let opts = null;          // {country, provider, currency, enabled, has_payout_account}
  const $ = id => document.getElementById(id);

  async function loadBanks(country) {
    const sel = $('bank-code');
    if (!sel) return;
    try {
      const banks = await Api.get(`/auth/banks/?country=${encodeURIComponent(country)}`);
      if (Array.isArray(banks) && banks.length) {
        const cur = sel.value;
        sel.innerHTML = '<option value="">Select your bank…</option>' +
          banks.map(b => `<option value="${escHtml(b.code)}">${escHtml(b.name)}</option>`).join('');
        if (cur) sel.value = cur;
      } else if (country !== 'NG') {
        sel.innerHTML = '<option value="">Banks could not be loaded — try again shortly</option>';
      }
    } catch (_) {
      if (country !== 'NG') sel.innerHTML = '<option value="">Banks could not be loaded — try again shortly</option>';
      /* Nigeria keeps the built-in list */
    }
  }

  function show(id, on) { const el = $(id); if (el) el.hidden = !on; }

  async function render() {
    const p = opts.provider;
    const note = $('payout-note');
    const acct = $('account-number');
    show('bank-fields', p === 'paystack' || p === 'flutterwave');
    show('stripe-box', p === 'stripe');
    show('na-box', !p);
    if (acct) {
      const ng = p === 'paystack';
      acct.maxLength = ng ? 10 : 34;
      acct.placeholder = ng ? '10-digit account number' : 'Your bank account number';
      acct.inputMode = ng ? 'numeric' : 'text';
    }
    if (note) {
      const cur = opts.currency || 'NGN';
      note.textContent = `Your events will be priced in your currency: ${cur} (${Money.sym(cur)}).`
        + (p && p !== 'paystack' ? ' You are paid out in it too — no dollar account needed.' : '');
      if (p && !opts.enabled) note.textContent += ' Paid tickets for your country are switching on soon — you can run free events now.';
    }
    if (p === 'paystack' || p === 'flutterwave') await loadBanks(opts.country);
  }

  async function init() {
    const sel = $('payout-country');
    try {
      const data = await Api.get('/auth/payout-country/');
      opts = data;
      try { sessionStorage.setItem('nexivo_host_currency', data.currency); } catch (_) {}
      if (sel) {
        sel.innerHTML = data.countries.map(c =>
          `<option value="${c.code}">${escHtml(c.name)}</option>`).join('');
        sel.value = data.country;
        sel.addEventListener('change', async () => {
          const prev = opts.country;
          try {
            opts = { ...opts, ...(await Api.post('/auth/payout-country/', { country: sel.value })) };
            try { sessionStorage.setItem('nexivo_host_currency', opts.currency); } catch (_) {}
            await render();
            if (document.getElementById('bank-status-card')) location.reload();  // refresh the status card
          } catch (err) {
            Toast.error(err?.detail || 'Could not change country.');
            sel.value = prev;
          }
        });
      }
    } catch (_) {
      opts = { country: 'NG', provider: 'paystack', currency: 'NGN', enabled: true };
    }
    await render();

    const sBtn = $('stripe-connect');
    if (sBtn) sBtn.addEventListener('click', async () => {
      sBtn.disabled = true; sBtn.textContent = 'Opening Stripe…';
      try {
        const r = await Api.post('/auth/stripe/onboard/', {});
        window.location.href = r.url;
      } catch (err) {
        Toast.error(err?.detail || 'Could not open Stripe.');
        sBtn.disabled = false; sBtn.textContent = 'Connect with Stripe';
      }
    });

    // Back from Stripe's form: ask Stripe whether the account is ready.
    if (new URLSearchParams(location.search).get('stripe') === 'done' && opts.provider === 'stripe') {
      try {
        const r = await Api.get('/auth/stripe/onboard/');
        if (r.ready) { Toast.success('Stripe connected — you can now sell paid tickets.'); return 'ready'; }
        Toast.gold('Stripe is still checking your details. This page will show when it’s done.');
      } catch (err) { Toast.error(err?.detail || 'Could not check Stripe.'); }
    }
    return null;
  }

  async function save(btn) {
    const select = $('bank-code');
    const bankCode = select.value;
    const bankName = select.options[select.selectedIndex]?.text;
    const accountNumber = $('account-number').value.trim().replace(/\s+/g, '');
    if (!bankCode) { Toast.error('Please select your bank.'); return false; }
    if (opts.provider === 'paystack' && !/^[0-9]{10}$/.test(accountNumber)) {
      Toast.error('Account number must be exactly 10 digits.'); return false;
    }
    if (opts.provider !== 'paystack' && !/^[A-Za-z0-9]{5,34}$/.test(accountNumber)) {
      Toast.error('Please enter a valid account number.'); return false;
    }
    if (btn.disabled) return false;
    const label = btn.textContent;
    btn.disabled = true; btn.textContent = 'Saving…';
    try {
      const r = await Api.post('/auth/host-profile/bank-account/', {
        bank_name: bankName, bank_code: bankCode, account_number: accountNumber,
      });
      Toast.success(r?.detail || 'Saved.');
      return true;
    } catch (err) {
      Toast.error(err?.detail || 'Could not save those details. Please check and try again.');
      btn.disabled = false; btn.textContent = label;
      return false;
    }
  }

  return { init, save, options: () => opts };
})();
