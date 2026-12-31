"""
What Nexivo's assistant knows.

Each intent has example questions (English, Nigerian English and Pidgin) the
engine learns from, and the answer it gives. Intents with an `action` do
something as well as answer: resend tickets, re-check a payment with
Paystack, look up a host's drafts or payouts. Add examples here to make the
assistant understand more ways of asking; no retraining step is needed.

Keep answers true to how Nexivo actually works. If something changes on the
site (fees, payout timing), change it here too.
"""

SITE = "https://nexivo.com.ng"

INTENTS = {
    "greet": {
        "examples": [
            "hi", "hello", "hey", "good morning", "good afternoon", "good evening",
            "how far", "hello nexivo", "hi there", "howdy", "wetin dey happen",
        ],
        "answer": "Hi! I'm Nexivo's assistant. I can resend your tickets, check a payment, "
                  "help you create or publish an event, and answer questions about payouts and fees. "
                  "What do you need?",
    },
    "thanks": {
        "examples": [
            "thank you", "thanks", "thanks a lot", "ok thanks", "e se", "thank you so much",
            "alright thanks", "great thanks", "okay got it", "that helped",
        ],
        "answer": "You're welcome! If anything else comes up, just ask.",
    },
    "lost_ticket": {
        "examples": [
            "i did not get my ticket", "i didn't receive my ticket", "where is my ticket",
            "resend my ticket", "send my ticket again", "i lost my ticket", "my ticket email did not come",
            "i no see my ticket", "ticket never came", "i can't find my qr code",
            "my qr code is missing", "please resend the qr code", "i deleted the ticket email",
            "ticket not in my email", "i bought a ticket but no email", "check my email for ticket",
            "i need my ticket", "send me my qr code", "my tickets did not drop", "ticket no drop",
            "my ticket never drop", "ticket no reach me", "i never see ticket for my mail",
        ],
        "action": "resend_tickets",
        "needs": "email",
        "ask": "No problem, I'll resend it. What email address did you use when you bought the ticket?",
    },
    "payment_debited": {
        "examples": [
            "i was debited but no ticket", "money left my account but no ticket",
            "i paid but it says payment not completed", "payment failed but i was charged",
            "they removed my money", "i paid and nothing happened", "debited without ticket",
            "my transfer went but no ticket", "i paid by bank transfer and no ticket",
            "payment pending but i have paid", "dem don collect my money no ticket",
            "i was charged twice", "paid but booking still pending", "i don pay but they no send ticket",
            "money comot my account but no ticket", "i have paid but no ticket came",
        ],
        "action": "recheck_payment",
        "needs": "email",
        "ask": "Sorry about that. I'll check with Paystack right now. What email did you use at checkout?",
    },
    "view_tickets": {
        "examples": [
            "how do i see my tickets", "where can i find my tickets on the site",
            "how do i access my ticket", "how to view my ticket", "open my tickets",
            "my tickets page", "where are my bookings",
        ],
        "answer": f"Your tickets are in the email we sent after payment (with a QR code and PDF). "
                  f"If you have an account, they're also at {SITE}/dashboard/my-tickets/. "
                  "Can't find the email? Tell me the email you used and I'll resend it.",
    },
    "qr_scan": {
        "examples": [
            "my ticket shows invalid", "qr code not scanning", "the scanner says invalid",
            "ticket says already used", "how does scanning work", "gate said my ticket is invalid",
            "qr code not working", "it says duplicate ticket", "my ticket was scanned already",
        ],
        "answer": "Each ticket works once: the first scan at the gate checks you in, and any later scan shows "
                  "\"already used\". If you scanned your own QR code with your phone camera, that only shows the "
                  "ticket; it does not use it up. \"Invalid\" means the code belongs to a different event or was "
                  "typed wrong. If the gate rejected a ticket you paid for, tell me your email and I'll pass it to "
                  "the team with your booking.",
        "escalate_if_negative": True,
    },
    "buy_ticket": {
        "examples": [
            "how do i buy a ticket", "how to buy ticket", "how can i pay for a ticket",
            "can i pay with transfer", "can i pay with card", "how to book an event", "i want to buy ticket",
            "payment methods", "can i use opay", "can i pay with ussd",
        ],
        "answer": f"Open the event on {SITE}, pick your ticket type and quantity, then pay with Paystack: card, "
                  "bank transfer, USSD or OPay all work. Your QR ticket is emailed to you as soon as the payment "
                  "goes through. You don't need an account to buy.",
    },
    "refund": {
        "examples": [
            "i want a refund", "can i get my money back", "refund my ticket", "how do refunds work",
            "event was cancelled i want refund", "i can't attend can i get refund", "return my money",
        ],
        "answer": "Refunds are decided by each event's organiser, because the money goes to them. "
                  "I've passed your request to the Nexivo team, who'll contact the organiser and reply to you "
                  "by email.",
        "escalate": True,
        "needs": "email",
        "ask": "I'll pass this to the team. What email did you use for the booking?",
    },
    "transfer_ticket": {
        "examples": [
            "can i transfer my ticket", "give my ticket to a friend", "send ticket to another person",
            "change the name on my ticket", "transfer ticket to someone",
        ],
        "answer": f"Yes. Log in, go to {SITE}/dashboard/my-tickets/ and tap Transfer on the ticket. "
                  "The other person accepts it from their email. The old QR code stops working once the "
                  "transfer is done.",
    },
    "create_event": {
        "examples": [
            "how do i create an event", "i want to host an event", "how to sell tickets on nexivo",
            "how to list my event", "i want to use nexivo for my event", "set up an event",
            "how do i become a host", "create event page", "post my event",
        ],
        "answer": f"It takes about 3 minutes: sign up as a host at {SITE}/auth/register/, add your bank account "
                  f"so ticket money goes straight to you, then go to {SITE}/events/create/, add the name, date, "
                  "venue, flyer and ticket prices, and click Publish. You get a link to share right away.",
    },
    "publish_event": {
        "examples": [
            "my event is not showing", "i created an event but it is not on the site",
            "how do i publish my event", "event not visible", "people can't see my event",
            "my event is still draft", "where is my event", "event not showing on homepage",
            "i can't find my event on nexivo",
        ],
        "action": "host_drafts",
        "answer": f"New events start as drafts, which only you can see. To make it public, open "
                  f"{SITE}/dashboard/events/, choose the event and click Publish. Paid tickets also need your "
                  f"bank account added at {SITE}/auth/setup-bank/.",
    },
    "fees": {
        "examples": [
            "how much do you charge", "what is your fee", "what is the commission", "how much is nexivo fee",
            "do you take a percentage", "is nexivo free", "how much will i pay to use nexivo",
            "processing fee", "why is there an extra charge on my ticket", "pricing",
        ],
        "answer": "Nexivo takes 5% of each paid ticket from the organiser's payout. Buyers pay a small "
                  "Paystack processing fee (1.5% + ₦100, capped at ₦2,000) on top of the ticket price. "
                  "Free events cost nothing for anyone. Hosts running their 3rd event or a big event can ask "
                  "us about a 3% rate.",
    },
    "payout_when": {
        "examples": [
            "when do i get paid", "when will my money come", "how do payouts work",
            "how long before i receive ticket money", "do i get paid instantly", "settlement time",
            "how will i receive my money", "when do hosts get their money",
        ],
        "answer": "Paystack splits every sale automatically: your 95% is settled to the bank account you added, "
                  "usually on the next business day (weekends and public holidays can add a day or two). "
                  "You don't need to request a withdrawal.",
    },
    "payout_missing": {
        "examples": [
            "i have not received my money", "my payout did not come", "where is my money",
            "ticket money has not dropped", "money no drop", "i sold tickets but no payment in my bank",
            "payout not received", "my settlement is missing", "host not paid", "i haven't been paid",
        ],
        "action": "host_payouts",
        "answer": "Payouts usually land the next business day after a sale. If it's been longer than 2 business "
                  "days, I've passed it to the team to trace with Paystack.",
        "escalate": True,
        "needs": "email",
        "ask": "Let me look into it. Log in to your host account and ask me again, or tell me the email on your "
               "host account.",
    },
    "bank_setup": {
        "examples": [
            "how do i add my bank account", "change my bank details", "update account number",
            "my bank is not on the list", "bank verification failed", "add payout account",
            "wrong bank account", "set up bank", "account name not matching",
        ],
        "answer": f"Add or change it at {SITE}/auth/setup-bank/. Choose your bank, type the account number and we "
                  "check the account name with the bank before saving. Changing it updates your existing payout "
                  "account, so future sales go to the new account. If your bank isn't listed or it keeps "
                  "failing, tell me and I'll pass it to the team.",
    },
    "free_event": {
        "examples": [
            "can i create a free event", "free tickets", "my event is free", "rsvp event",
            "do free events cost anything", "can i give complimentary tickets",
        ],
        "answer": "Yes. Add a ticket type with price 0 and it's free for buyers, with no fee for anyone. "
                  "Guests still get a QR ticket by email for check-in. Complimentary tickets on paid events are "
                  "issued by the Nexivo team; ask here and I'll pass it on.",
    },
    "scanner": {
        "examples": [
            "how do i scan tickets at the gate", "how to check in guests", "scanner for my event",
            "how do i verify tickets", "can my team scan tickets", "check in attendees",
            "gate scanning", "scan qr at entrance",
        ],
        "answer": f"Open {SITE}/dashboard/scanner/ on your phone, choose the event and point the camera at each "
                  "QR code. You can also share your event's check-in link with your gate team so they can scan "
                  "without logging in. Each ticket checks in once; a second scan shows \"already used\".",
    },
    "edit_event": {
        "examples": [
            "how do i edit my event", "change event date", "change my flyer", "update ticket price",
            "add more tickets", "edit ticket quantity", "change venue",
        ],
        "answer": f"Go to {SITE}/dashboard/events/, open the event and click Manage. You can change details, the "
                  "flyer and ticket types there. Ticket types that have already sold can't be deleted, but you "
                  "can add new ones or increase the quantity.",
    },
    "cancel_event": {
        "examples": [
            "cancel my event", "delete my event", "i want to remove my event", "postpone event",
            "my event is not holding",
        ],
        "answer": "You can delete an event that hasn't sold any tickets from your dashboard. Once tickets are "
                  "sold, it can't be deleted, so buyers keep their tickets. I've told the team so they can help "
                  "you unpublish or postpone it and sort out buyers.",
        "escalate": True,
        "needs": "email",
        "ask": "I'll get the team on it. What's the email on your host account?",
    },
    "affiliate": {
        "examples": [
            "how do i become a marketer", "affiliate program", "earn commission selling tickets",
            "referral link", "promote events and earn", "influencer partnership", "sell tickets for commission",
        ],
        "answer": f"Organisers can create affiliate links for promoters, who earn a commission on every ticket "
                  f"sold through their link. Organisers set this up at {SITE}/dashboard/events/ → Affiliates. If "
                  "you're a creator who wants to partner with Nexivo, tell me and I'll pass it to the team.",
    },
    "advertise": {
        "examples": [
            "how do i advertise on nexivo", "place an ad", "promote my business", "advert price",
            "run an ad on your site",
        ],
        "answer": f"You can place an ad at {SITE}/advertise/: upload your image and details and pay for the "
                  "number of days you want it live. Ads are checked before they go up.",
    },
    "international": {
        "examples": [
            "can i host outside nigeria", "i am in ghana", "do you support dollars", "what currency",
            "i am in the uk can i use nexivo", "do you accept hosts from other countries", "kenya",
        ],
        "answer": "Yes. Hosts anywhere can use Nexivo. Pick your country when you sign up and your events are "
                  "priced in your own currency, with payouts through Paystack, Flutterwave or Stripe depending "
                  "on the country.",
    },
    "account": {
        "examples": [
            "i forgot my password", "can't log in", "reset password", "login not working",
            "delete my account", "change my email", "my account is locked",
        ],
        "answer": f"Use \"Forgot password\" on {SITE}/auth/login/ to reset it by email. After several wrong "
                  "attempts the account locks for a short while, so wait a bit and try again. To delete your "
                  "account, use Delete Account in the menu. Still stuck? Tell me and I'll pass it to the team.",
    },
    "human": {
        "examples": [
            "i want to talk to a human", "speak to someone", "customer care", "talk to support",
            "i need a real person", "call me", "your number", "this is not helping", "complaint",
            "i want to report a host", "scam", "fraud",
        ],
        "answer": "I've passed your message to the Nexivo team. Someone will reply to you by email, usually "
                  "within 24 hours.",
        "escalate": True,
        "needs": "email",
        "ask": "Sure, I'll get a person on it. What email should they reply to?",
    },
}

FALLBACK = ("I'm not sure I understood that, so I've passed your message to the Nexivo team and someone will "
            "reply by email. Meanwhile, I can resend tickets, check a payment, or help with creating, publishing "
            "or getting paid for an event.")
FALLBACK_ASK = "I'll pass this to a person. What email should they reply to?"

SUGGESTIONS = ["Resend my ticket", "I paid but got no ticket", "My event isn't showing", "When do I get paid?"]
