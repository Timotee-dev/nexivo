/* Fills any ad slot on the page. Silent on failure: an advert that cannot
   load must never break the page it sits on. */
(function () {
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  async function fillSlot(slot) {
    try {
      const placement = slot.dataset.placement || 'home';
      const res = await fetch('/api/v1/ads/live/?placement=' + encodeURIComponent(placement));
      if (!res.ok) return;
      const ads = await res.json();

      if (!Array.isArray(ads) || ads.length === 0) {
        // No live adverts. On a slot marked as inviting (the home page), show
        // a single quiet line so businesses learn this is available at all —
        // otherwise nobody ever discovers it. Event pages stay silent.
        if (slot.dataset.invite) {
          slot.querySelector('.ad-slot__grid').innerHTML =
            '<a class="ad-invite" href="/advertise/">' +
              '<div class="ad-invite__title">Advertise your business here</div>' +
              '<div class="ad-invite__text">Reach students buying tickets across Ondo. ' +
              'Upload a picture, choose how many days, and go live.</div>' +
            '</a>';
          slot.hidden = false;
        }
        return;
      }

      slot.querySelector('.ad-slot__grid').innerHTML = ads.map(function (ad) {
        const inner =
          '<img class="ad-card__img" src="' + esc(ad.image) + '" alt="" loading="lazy">' +
          '<div class="ad-card__body">' +
            '<div class="ad-card__brand">' + esc(ad.business_name) + '</div>' +
            '<div class="ad-card__headline">' + esc(ad.headline) + '</div>' +
            (ad.body ? '<div class="ad-card__text">' + esc(ad.body) + '</div>' : '') +
          '</div>';
        return ad.target_url
          ? '<a class="ad-card" href="' + esc(ad.target_url) + '" target="_blank" rel="noopener nofollow sponsored" data-ad="' + esc(ad.id) + '">' + inner + '</a>'
          : '<div class="ad-card" data-ad="' + esc(ad.id) + '">' + inner + '</div>';
      }).join('');

      slot.hidden = false;

      slot.querySelectorAll('[data-ad]').forEach(function (card) {
        card.addEventListener('click', function () {
          // Counts the click; never blocks the navigation.
          navigator.sendBeacon
            ? navigator.sendBeacon('/api/v1/ads/' + card.dataset.ad + '/click/')
            : fetch('/api/v1/ads/' + card.dataset.ad + '/click/', { method: 'POST' }).catch(function () {});
        });
      });
    } catch (e) { /* leave the slot hidden */ }
  }

  document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('.ad-slot').forEach(fillSlot);
  });
})();
