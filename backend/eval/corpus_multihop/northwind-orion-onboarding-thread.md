From: Priya Nair <priya.nair@northwind.example>
To: Dana Okafor <dana.okafor@example.com>
Cc: Marcus Bell <marcus.bell@example.com>
Subject: Northwind Analytics x Orion — analytics feed onboarding
Date: Q3, week 1

Hi Dana,

Priya here from Northwind Analytics. Now that the Orion region decision has landed, I wanted to kick
off the analytics feed onboarding in writing so we have a clean record of scope and ownership.

For the record on what we supply: **Northwind Analytics provides the analytics event stream that
powers the Orion reporting and dashboard layer.** To be very precise — and I keep repeating this
because it gets garbled in handoffs — Northwind is **reporting-tier**. We are not on the
recommendation-serving path. If our feed goes dark, Orion keeps serving recommendations; what you lose
is dashboard freshness. That tiering matters for your on-call severity, so please carry it through.

I understand Orion is moving to a new primary region this quarter. We'll point our feed at the new
regional endpoint as soon as it's live — just send me the endpoint and the cutover date. We don't have
a regional dependency on our side; we deliver to wherever Orion's reporting ingest lives.

On commercials: Northwind runs on an **annual subscription with a flat monthly platform fee plus a
per-event overage above an included monthly event allowance.** No per-seat component. I'll send the
order form once we confirm the expected monthly event volume.

Best,
Priya Nair
Northwind Analytics

---

From: Dana Okafor <dana.okafor@example.com>
To: Priya Nair <priya.nair@northwind.example>
Cc: Marcus Bell <marcus.bell@example.com>
Subject: RE: Northwind Analytics x Orion — analytics feed onboarding
Date: Q3, week 1

Hi Priya,

Thanks, and thank you for stating the tiering so plainly — you're right that it's the thing people get
wrong. Confirmed on our side: **Northwind is reporting-tier for Orion; a Northwind outage degrades
dashboards, not recommendations.** I've made sure our on-call runbook reflects that a Northwind feed
gap is a no-page daytime ticket, not a serving incident.

On the region: Orion's new primary region is live shortly. Marcus owns the Orion deployment pipeline,
so he'll send you the regional reporting-ingest endpoint and the cutover date directly — Marcus, can
you take that?

On commercials: the annual subscription + flat platform fee + per-event overage model is fine in
principle. We'll come back with an expected monthly event volume so you can size the included
allowance. I don't have a final Orion budget envelope yet — finance hasn't closed planning — so treat
the volume estimate as indicative, not committed, until I confirm.

Thanks,
Dana

---

From: Marcus Bell <marcus.bell@example.com>
To: Priya Nair <priya.nair@northwind.example>
Cc: Dana Okafor <dana.okafor@example.com>
Subject: RE: RE: Northwind Analytics x Orion — analytics feed onboarding
Date: Q3, week 2

Hi Priya,

Marcus here — I own the Orion deployment pipeline, so the regional cutover is my piece. I'll send the
reporting-ingest endpoint and the exact cutover date through the secure channel rather than email.

Two operational notes for your records:

1. Because Northwind is reporting-tier and off the serving path, your feed cutover does **not** gate
   the Orion regional go-live. We cut over Orion first; you re-point the feed afterward, on your own
   schedule. No coordination lock needed.
2. If you see your feed land but dashboards look stale, that's on our reporting-ingest side, not
   yours — open a daytime ticket and it routes to me, not to a pager.

Looking forward to having the dashboards lit up in the new region.

Best,
Marcus Bell

---

From: Priya Nair <priya.nair@northwind.example>
To: Marcus Bell <marcus.bell@example.com>
Cc: Dana Okafor <dana.okafor@example.com>
Subject: RE: RE: RE: Northwind Analytics x Orion — analytics feed onboarding
Date: Q3, week 2

Hi Marcus,

Both notes land exactly right, and I appreciate the clarity on the no-coordination-lock — that's
genuinely how a reporting-tier feed *should* be onboarded, and it's refreshing to work with a team that
treats the tiering as a design property rather than an afterthought.

One thing I want to put on the record for our own runbook, so there's no ambiguity later: because
Northwind feeds the Orion *reporting and dashboard layer* and not the recommendation-serving path, our
SLA is a freshness SLA on the dashboards, not an availability SLA on Orion's serving. If Northwind has
an outage, the correct customer-facing statement is "dashboards may be stale," never "recommendations
are affected." I've seen vendor relationships go sideways when an analytics outage gets reported as a
product outage, so I want us aligned on the language from day one.

I'll watch for the endpoint and cutover date through the secure channel. Once we're live I'll confirm
first-feed-received and we can call the onboarding done.

Best,
Priya Nair
Northwind Analytics

---

From: Dana Okafor <dana.okafor@example.com>
To: Priya Nair <priya.nair@northwind.example>
Cc: Marcus Bell <marcus.bell@example.com>
Subject: RE: RE: RE: RE: Northwind Analytics x Orion — analytics feed onboarding
Date: Q3, week 2

Priya,

Fully aligned on the language. "Dashboards may be stale, recommendations unaffected" is the exact
framing, and I've put it in our incident-comms template so any on-call who hits a Northwind gap reaches
for the right words. That alignment is the whole reason I wanted the tiering stated in writing up front.

To close the loop on commercials: I'll get you the indicative monthly event volume next week so you can
size the included allowance under the annual subscription. As I said, treat it as indicative until I
confirm the budget envelope — finance hasn't closed planning and I'm not going to hand you a committed
number I don't have. But the model (flat platform fee + per-event overage above the allowance) is
agreed in principle.

Thanks for making this clean. Looking forward to first-feed-received.

Dana
