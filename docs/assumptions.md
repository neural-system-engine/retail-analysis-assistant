# Decisions, metric definitions, and current limits

## Decisions made for this assessment

| Topic | Prototype decision |
| --- | --- |
| Access | Two password-protected local demo identities: `ops_men` and `ops_women`. Each is restricted to its matching `products.department`. Password hashes use salted PBKDF2. Production requires SSO and product-level entitlements. |
| Sales | A sale is an `order_items` row whose status is `Complete`. Revenue is the sum of its `sale_price`; returns and other statuses are excluded. This is an assessment definition, not a finance-approved net revenue ledger. |
| Time | UTC dates. Start is inclusive; end is exclusive. An order item created after the report's UTC as-of time is excluded. Reports display that as-of time. |
| Average order value | Complete-item revenue divided by distinct order IDs with Complete items in the selected scope. An order spanning departments contributes only the selected department's item revenue. |
| Customer count | Distinct `user_id` values among Complete order items in scope. IDs stay internal to BigQuery and are never in result columns. |
| Top customers | Anonymous rank and total spend only; no names, emails, or customer IDs. Production should add small-group/disclosure controls. |
| Churn | No definition was supplied. The agent asks for the inactivity window and eligible cohort rather than calculate an invented metric. |
| State labels | The public dataset stores full names such as `California` and `New York`. U.S. two-letter codes are mapped to those names. International regions can be supplied by full name through Gemini plans; the mock parser recognizes U.S. states. |
| Causality | Revenue, units, and customer counts can identify an association. They cannot prove why performance changed; report action items are hypotheses to investigate. |
| Reports | SQLite saves report body, title, owner, session, and creation time. A deletion request previews owned matches and requires exact token confirmation within five minutes. |
| Gemini failure | Mock planning and fixture data run without a Gemini call or billing. Gemini mode requires a key with project access; the previously observed 403 prevents a live validation in this environment. |

## Scope of the working code

- Natural-language intent routing covers the documented mock examples. The Gemini adapter can plan broader phrasing but has not been exercised against the live API due to the 403.
- BigQuery queries are constructed dynamically from a **fixed** metric, dimension, join, and filter vocabulary. The model cannot supply executable SQL. This limits arbitrary analysis, by design.
- All four specified tables are represented: `order_items`/`products` for sales, `users` for state analysis, and `orders` for order/AOV measures. The schema answer summarizes each table without displaying personal columns.
- The theoretical Golden Knowledge Bucket, long-term user preferences, report tone editing, production authentication, and enterprise tracing are design work in [architecture.md](architecture.md). They are not CLI features.
- The public dataset changes over time. Live figures and scanned bytes will differ from a recorded run. The fixture has fixed values but the display's as-of time is current UTC.

## Questions for the client before a production build

1. Which product IDs or hierarchies does each executive own, and who grants/revokes those rights? Can executives see cross-department totals?
2. What is the approved financial definition of revenue (tax, discounts, refunds, currency conversion, shipment vs. purchase date)?
3. What cohort and inactivity window define churn, and should cancellations/returns affect it?
4. Which demographic cuts are permitted, and what minimum cell size prevents reidentification?
5. What retention, export, legal hold, and undo policies apply to reports and audit data?
6. Who approves Golden trios, tone edits, and user preference defaults? What are the tenant boundaries and retention periods?
7. What latency, query cost, answer-quality, and availability targets gate launch?

These questions refine production policy; they do not block the runnable assessment prototype.
