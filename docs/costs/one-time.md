# One-off costs

**28 October 2026 · analysis for discussion, not decisions** · part of
[What Unio costs](README.md)

What we pay once, in money or in weeks of building. Recurring costs are in
[fixed.md](fixed.md) and [per-office.md](per-office.md). Every amount names its
currency; US$1 = R$5.50.

## Before charging

| Item | Cost | When | Notes |
| --- | --- | --- | --- |
| **Opening the company** (CNPJ, Simples Nacional) | R$500–3,000 | Before the first invoice | Online accountants often include it with a yearly contract. The simulation uses R$1,500. |
| **Lawyer**: terms of use, privacy policy (LGPD), contract with offices | R$0 for now | Before public signup | Fabio's mother, a lawyer, does it for free for now; a paid arrangement once there is revenue ([fixed.md](fixed.md)). |
| Meta business verification (for WhatsApp updates) | US$0 | Before building WhatsApp | [whatsapp-updates.md](../whatsapp-updates.md) |
| **Total in cash** | **~R$1,500** (R$500–3,000) | | Less than a month of fixed costs at 20 offices |

## Building the extras

Each extra in [per-office.md](per-office.md#extras-an-office-could-add) costs
weeks of work before it costs anything per office. With Claude Code, the cash
cost is the subscription already counted in [fixed.md](fixed.md); the real cost is the weeks not spent on
something else.

| Extra | Work | Then |
| --- | --- | --- |
| Our own file storage (Google Cloud Storage, A50; under way) | ~2–3 weeks | [storage-strategy.md](../storage-strategy.md#c-our-own-storage) |
| Each more cloud provider (OneDrive, Dropbox) | ~2–3 weeks | Upkeep as their APIs change |
| WhatsApp updates | ~1–2 weeks | Template approvals with Meta |
| WhatsApp file bot | ~3–5 weeks, after the updates | Cloud Tasks queue (a change to A09) |
| AI assistant in the panel | 1–2 weeks | Keeping its help texts current |
| Plans, limits and trial end dates in the product | Not estimated | [pricing-and-trials.md](../pricing-and-trials.md#what-the-product-needs-for-this-not-built) |
| An office's own domain for its pages | An hour per office | — |
