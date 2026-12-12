# Nexivo

Event ticketing for the Nigerian market. Hosts list events and sell tickets; buyers pay with Paystack and get a QR-code ticket by email, which is scanned at the gate. Promoters (affiliates) and marketers earn commission for bringing in buyers and hosts.

Live at **[nexivo.com.ng](https://nexivo.com.ng)**. Built by Nexora.

---

## Contents

- [What it does](#what-it-does)
- [Stack](#stack)
- [Project layout](#project-layout)
- [How ticket delivery works](#how-ticket-delivery-works)
- [Run it locally (Windows)](#run-it-locally-windows)
- [Tests](#tests)
- [Deploying](#deploying)
- [Known limits](#known-limits)
- [Recent updates](#recent-updates)
- [Admin quick reference](#admin-quick-reference)
- [Author](#author)

---

## What it does

### Buyers
- Browse live, upcoming and past events; search and filter
- Buy tickets with an account or as a guest. Guest checkout asks for the email twice (no pasting) and catches typos like `gmial.com` before payment
- Pay with Paystack; the ticket (PDF + QR code) arrives by email within seconds
- Coupon codes at checkout
- Customer dashboard (`/dashboard/customer/`): my tickets, bookings, favourite events, hosts I follow, notifications, profile
- Request a refund; open a dispute and message the host or admin about it
- Review an event after attending (hosts can reply; anyone can flag a review)
- Sign in with email and password, Google or Apple

### Hosts
- Sign up, then add bank details as step 2; Nexivo creates the host's Paystack payout subaccount from them (Paystack rejects an invalid account)
- Create an event in steps: details, ticket tiers, sponsors (optional, skippable), then publish now or save as upcoming
- Get paid automatically: each sale is split at payment time through the host's Paystack subaccount, so the host's 95% goes straight to their bank
- **Manage page** per event (`/dashboard/events/<slug>/manage/`): edit details, add or close tiers, change quantities, edit sponsors
- Host dashboard: live events, past events (with ticket counts, visible only to the host), tickets sold, earnings, payouts, refunds, coupons, profile, bank account
- Analytics per event and overall, with **CSV export** (attendees, earnings)
- **Gate scanner**: in-dashboard QR scanner (`/dashboard/scanner/`) plus a no-login check-in page (`/checkin/<slug>/`) for door staff
- Approve or decline refund requests
- **Affiliate programme** per event (see below)
- Emails: a "how to sell out" guide when an event is published, and a results summary after it ends

### Event affiliates (promoters for a specific event)
- A host invites promoters for one event at `/dashboard/events/<slug>/affiliates/` and sets the commission rate (e.g. 10% of each ticket)
- Each affiliate gets a referral code and link; sales through it are tracked automatically
- Commission is credited to the affiliate's wallet the moment a referred ticket is paid
- Affiliates see their sales and earnings at `/affiliate/<id>/`, add a bank account, and **withdraw** (minimum ₦100) by Paystack transfer
- Registered users or anyone with just a name, email and phone can be affiliates

### Marketers (people who bring hosts to Nexivo)
- Anyone can register as a marketer and gets a code starting `NXM…`
- When a host creates an event with a marketer's code, the marketer earns **10% of Nexivo's 5% cut** on every ticket that event sells, for as long as it sells
- Marketer dashboard (`/dashboard/marketer/`): referred events, commissions, wallet balance, withdrawal history
- Add a bank account and **withdraw** (minimum ₦100) by Paystack transfer

### Advertising
- Businesses buy ad slots at `/advertise/`: upload an image, link and caption, choose the number of days, pay with Paystack
- The price is calculated on the server (`ADS_RATE_PER_DAY`), and underpayments are refused
- Each ad goes into an admin approval queue before it shows on the site
- Ad money goes 100% to the platform account (no split)

### Platform / admin
- 5% commission per sale, set in **Platform settings** in the admin
- Admin dashboard (`/admin-dashboard/`) with platform-wide analytics
- Django admin (`/admin/`): users, events, bookings, payments, ads, payouts, coupons, reviews, disputes
- Payout ledger with hold and release per payout
- Review moderation (flagged reviews) and dispute resolution
- Past events page (`/events/past/`) showing event photos only, no sales figures
- Help centre, contact, terms and privacy pages
- Installable as an app on phones (PWA: `manifest.json` + service worker)
- Security: login lockout after repeated failures (django-axes), optional CAPTCHA, JWT with token blacklist, host bank account numbers encrypted in the database
- API docs at `/api/docs/` (Swagger) and `/api/redoc/`

---

## Stack

| | |
|---|---|
| Backend | Django 6, Django REST Framework, SimpleJWT |
| Frontend | Django templates + vanilla JS (`static/js/`), JWT kept in `localStorage` |
| Database | PostgreSQL (Supabase in production), SQLite locally |
| Payments | Paystack (live). Flutterwave and Stripe gateways exist but aren't configured |
| Email | Brevo HTTP API |
| Media | Cloudinary (event images, ticket PDFs) |
| Hosting | Render, one Docker web service (free plan) |
| Domain | nexivo.com.ng (WhoGoHost DNS → Render) |

---

## Project layout

```
accounts/       users, roles (super_admin / host / customer), host profiles, bank details
events/         events, ticket types, sponsors, categories, past events
bookings/       bookings and booking items, reservation expiry
payments/       Paystack / Flutterwave / Stripe gateways, verification, webhooks
tickets/        QR tickets, PDF generation, check-in
notifications/  ticket emails, host emails, background jobs, scheduler
payouts/        host payout records
ads/            paid advertising campaigns
affiliates/     per-event promoters, referral codes, commissions, wallets, withdrawals
marketers/      NXM referral codes for bringing hosts, commissions, withdrawals
coupons/        discount codes
reviews/        event reviews, host replies, flagging and moderation
disputes/       buyer disputes with message threads
analytics/      host, event and platform stats, CSV exports
frontend/       page routes for the website
templates/      HTML templates (frontend pages + emails)
static/js/      auth.js, events.js (checkout), dashboard.js, ads.js, nexivo.js
config/         settings, urls, celery app
tests/          pytest suite
```

---

## How ticket delivery works

This is the part that matters most, so it's built to keep working without anyone touching it.

1. Buyer pays on Paystack. Nexivo verifies the payment **server-side** with Paystack (a redirect alone is never trusted) and confirms the booking.
2. The ticket email is sent straight away in the background. Production has **no Redis and no Celery worker**, so the site sends it itself (`notifications/background.py`). If `REDIS_URL` is ever set, it uses Celery instead.
3. A booking is only marked "sent" **after Brevo accepts the email**. If Brevo rejects it or the send dies, it stays unsent and is retried.
4. A small scheduler (`manage.py run_scheduler`) runs alongside the website and:
   - every **2 min** asks Paystack about pending payments and confirms any that were actually paid
   - every **2 min** releases reservations that expired unpaid
   - every **5 min** sends any confirmed ticket that hasn't gone out
   - every **6 h** asks Brevo whether each buyer of an upcoming event really received their ticket, and resends if not
   - every **1 h** sends hosts their post-event results summary
5. Paid bookings, tickets and payment records **can't be deleted** by deleting their event or user (`on_delete=PROTECT`). A host can't delete an event once anyone has paid.

Ticket emails go to every buyer regardless of their notification settings.

### If a buyer says they didn't get their ticket

Almost always they typed their email wrong at checkout.

1. Check Brevo → Transactional → Logs for their address. A **hard bounce** on a slightly different address means a typo.
2. In the admin, open **Users**, search the wrong address, correct the email, save.
3. Open **Bookings**, search their reference (`NXV-…`), tick it, run **"⚡ Force confirm + generate tickets + send email"**.

Only force-confirm a booking that is still *pending* after checking the payment in the **Paystack dashboard** (not a screenshot).

---

## Run it locally (Windows)

```
git clone https://github.com/Timotee-dev/nexivo.git
cd nexivo
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

Create a `.env` file in the project folder:

```
SECRET_KEY=any-long-random-string
DEBUG=True
FIELD_ENCRYPTION_KEY=<generate one, see below>
PAYSTACK_PUBLIC_KEY=pk_test_...
PAYSTACK_SECRET_KEY=sk_test_...
BREVO_API_KEY=
FRONTEND_URL=http://127.0.0.1:8000
```

Generate the encryption key:

```
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Then:

```
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open http://127.0.0.1:8000. Admin is at `/admin/`, API docs at `/api/docs/`.

Without `DATABASE_URL` it uses SQLite. Without `BREVO_API_KEY` emails aren't sent.

---

## Tests

```
python -m pytest -q
```

Tests run background work inline (`tests/conftest.py`) and never touch real Paystack or Brevo.

---

## Deploying

Render auto-deploys every push to `main` on GitHub. The container (see `Dockerfile`) on start:

1. runs migrations
2. creates the super admin from `SUPERADMIN_EMAIL` / `SUPERADMIN_PASSWORD` if it doesn't exist
3. sends any ticket emails that never went out (`send_missing_tickets`)
4. starts the scheduler (only when there's no `REDIS_URL`)
5. starts gunicorn

Applying an update from a downloaded archive:

```
cd /d C:\Users\HPBV\Desktop\Websites\nexivo && git pull && tar -xzf "%USERPROFILE%\Downloads\nexivo-vXX.tar.gz" && git add -A && git commit -m "Update" && git push
```

Always `git pull` first so your push doesn't clash with changes already on GitHub.

### Environment variables (Render)

| Variable | What it's for |
|---|---|
| `SECRET_KEY` | Django secret |
| `DEBUG` | `False` in production |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | include `nexivo.com.ng` |
| `DATABASE_URL` | Supabase Postgres (use the us-west-2 pooler) |
| `FIELD_ENCRYPTION_KEY` | encrypts host bank account numbers — **never change it**, or saved bank details become unreadable |
| `PAYSTACK_PUBLIC_KEY`, `PAYSTACK_SECRET_KEY` | live Paystack keys |
| `BREVO_API_KEY`, `DEFAULT_FROM_EMAIL` | ticket emails |
| `CLOUDINARY_URL` (or the three `CLOUDINARY_*`) | images and ticket PDFs |
| `FRONTEND_URL` | `https://nexivo.com.ng`, used in email links |
| `SUPERADMIN_EMAIL`, `SUPERADMIN_PASSWORD` | first admin account |
| `REDIS_URL` | optional. Leave unset unless you add a Redis + Celery worker |
| `ADS_RATE_PER_DAY` | price of one ad day in naira |

Secrets live only in Render's Environment tab and your local `.env`. Never commit them.

---

## Known limits

- **Render free plan sleeps** after 15 minutes without visitors; the first visit after that takes up to ~50 s. The scheduler sleeps too and catches up on wake.
- **Brevo free plan: 300 emails a day.** Beyond that, ticket emails wait and go out once Brevo allows.
- **Event reminder emails are off.** The reminder job isn't idempotent yet and would email buyers repeatedly.
- **Automatic payouts job is off.** Host money already arrives through Paystack subaccount splits.
- Ticket emails come from a Brevo shared address, so some land in Spam/Promotions until a `nexivo.com.ng` sender domain is set up.

---

## Recent updates

**December 2026**

- **11 Dec**: Guest checkout asks for the email twice (no pasting) and catches typos like `gmial.com` before payment.
- **10 Dec**: Ticket delivery rebuilt to work without Redis or a worker. Tickets are marked sent only once Brevo accepts them, and a Brevo cross-check runs every 6 h. The scheduler (Paystack check, expired reservations, missing tickets, host results) runs beside the website. Paid bookings can no longer be deleted with their event or user.
- **9 Dec**: Past events page (photos only, no public sales figures) and a past-events section in the host dashboard. Finished events stop showing as LIVE. Advertise added to the nav and mobile menu. Sponsors became a step when creating an event. Host emails: a "how to sell out" guide on publish and a results summary after the event. Earnings export and check-in columns for hosts. Bank details became step 2 of host signup.
- **8 Dec**: Host event manage page (edit event, tiers, sponsors). Paid advertising section. The "From ₦" price ignores closed tiers. The sticky ticket bar no longer covers checkout.
- **7 Dec**: NIN verification removed; hosts sell once their bank details are verified. Sponsor credits on event pages. Duplicate ticket emails fixed.
- **5–6 Dec**: Working light mode. Hosts can publish immediately or save as upcoming. Live events shown first on the home page. Payment sweeper and checkout fixes.
- **1–3 Dec**: One-click publish. Host share shown as 95% with an earnings breakdown.

**November 2026**

- **25–27 Nov**: Ticket recovery from Cloudinary (used to rebuild Cloud 9's tickets). Fixed "sold out" showing when seats were only held by abandoned checkouts. Fixed a guest-checkout crash. Restored the UPCOMING event status.

---

## Admin quick reference

| Task | Where |
|---|---|
| Change commission % | Admin → Core → Platform settings |
| Resend a ticket | Admin → Bookings → tick → "Force confirm + generate tickets + send email" |
| Approve an ad | Admin → Ads → Ad campaigns |
| Check a payment | Admin → Payments, then Paystack dashboard by reference |
| See every email sent | Brevo → Transactional → Logs |

---

## Author

Built and maintained by **Timothy Arifalo** ([Nexora](https://github.com/Timotee-dev)).

- Website: [nexivo.com.ng](https://nexivo.com.ng)
- Email: arifalotimothy@gmail.com
