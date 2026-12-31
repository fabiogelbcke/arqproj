# Multi-tenant portal: architecture, implementation and rollout

**Decision draft · 13 October 2026**

Prepared against repository `main` at `8a21b5b`, the supplied
`multi-tenant-plan.md`, and Fabio's subsequent decisions. The newer decisions
below supersede conflicting parts of the attachment. This document proposes a
new backend; it does not apply migrations, create cloud resources, or authorize
deployment. It separates chosen product behavior, recommended implementation,
verified behavior, and work that still needs external verification.

Framework decision updated after discussion: the new backend will use FastAPI
and Pydantic, while retaining Python. Updated 14 October 2026 (A20), revised 16
October 2026: the client project page and the staff administration are both React
+ TypeScript, built by Vite and served by the same service on the same origin;
the server renders the client page's preview tags and its "not found" answers. Offices
are served at `{office}.myunio.app` behind a load balancer (A21, section 4). References to Flask/Gunicorn in the
current-state inventory and verification history describe the existing
application, not the target backend.

Companion: [infrastructure cost comparison and POC options](infrastructure-cost-comparison.md),
including free-tier assumptions and Cloud Scheduler versus local cron.

[Future ideas](future-ideas.md) collects possibilities outside committed scope,
including templates, finer-grained team permissions, project organization and
WhatsApp updates. This plan remains the source of implementation decisions.

## 1. Product agreement and scope

The product is an architecture office's client portal. Each office keeps its
working files in its own Google Drive. Its staff can continue using Drive, while
clients get a clearer, branded view of deliverables, versions, project progress,
and meetings. Staff also gain a website for creating projects and managing files.

Changing (A50, 9 Dec 2026): project files move from each office's Drive to
Unio's own storage (a Google Cloud Storage bucket), office by office, so the site becomes the
only place project files are managed and offices no longer need to connect
Google. Until an office's switch, what this plan says about Drive holds for it.
See section 15.

Start with approximately five friendly offices, onboarded personally and probably
free. Aim to put a useful pilot in their hands in the next few weeks. After
feedback, expand to another 10–20 early offices, likely paid. Engineering time is
variable, including nights/weekends. AI assistance should shorten implementation;
release readiness is determined by evidence rather than an assumed coding speed.

Confirmed choices:

- Keep Python; use FastAPI and Pydantic for the new backend. The client project
  page and the staff administration are React apps on the same origin; the
  client page is its own small bundle, and its edit mode is the same page with
  controls switched on (A20).
- Build a clean multi-tenant backend instead of threading tenant parameters
  through the prototype's single-office backend.
- Office URLs: `{office-slug}.myunio.app`, behind a load balancer (A21, section
  4; chosen 17 Oct 2026 over one domain with office paths). Display-name changes
  do not silently change URLs. The product is Unio, on
  `myunio.app` (A33). The first office is at `alinea.myunio.app` too since 25 Oct 2026;
  its own domain, `alineaarquitetos.com`, redirects there (A23).
- Project links are simple: `/{project-slug}` on the office's address, as today
  (A22). Optional per-project passwords cover projects that need privacy.
- Creating a project asks for its name, the client's name and its type, whose
  usual stages come ticked and can be changed (A27). Details, meeting, cover
  image and files are edited afterwards: content in a staff edit mode on the
  project page, settings in the painel (A24).
- Files are versioned as `v1, v2, v3`: "send new version" on a file, and an
  upload with an existing name offers to become its next version (A25).
- PostgreSQL owns project metadata. Drive owns file bytes and physical folders.
- Use office-user OAuth with `drive.file` for writes, and an explicitly shared
  service account for reads. Fabio has tested the essential split successfully.
- Automatically publish files placed in the designated client-deliverables
  folder. A separate manual approval step is not required for the pilot.
- Public project links are supported. Password protection is optional per project.
  Office administration always requires authentication and authorization.
- Start with email update digests, grouping nearby uploads; support other channels
  later through a small delivery interface.
- Start with constrained office branding, then expand templates/customization.
- Keep Drive ownership and familiar workflows as product advantages. Hosting the
  offices' originals ourselves is a possible future option, not pilot scope.
- Preserve the working office's existing site until migration is proven.

Personal Gmail/My Drive is the first account type to validate. Workspace My Drive
and Shared Drives remain intended supported configurations, but each needs a real
acceptance result before we advertise it. Unknown account types are an onboarding
question, not a reason to require offices to purchase Workspace.

## 2. Decision register

“Recommended” means a concrete default for implementation review, not something
already deployed. A change to a recommendation should update this register and
its affected tests before coding proceeds.

| ID | Decision | Status and reason |
| --- | --- | --- |
| A01 | New backend in the same repository, retaining Python and the client-page UI | Agreed direction; replace the Flask backend with FastAPI rather than preserve the prototype's architecture. Staff UI direction revised by A20 |
| A02 | Modular application, one database, shared web deployment | Recommended; independent web/worker processes can use the same code and image |
| A03 | PostgreSQL + SQLAlchemy 2 + Alembic + psycopg 3 | Recommended; relationships, transactions, migrations and local parity |
| A04 | OAuth writes + service-account reads | Product choice, core flow reported tested by Fabio; remaining capability matrix below. **Hard ordering constraint on provisioning** — see section 9. Revised by A50 for an office once it moves to Unio's bucket: Google is used only by the few days' Drive backup after the switch, through the office's own grant; no reader identity. |
| A05 | Tenant and project checks on every resource path | Required even for public projects; public within one office does not mean cross-office access |
| A06 | Public or password-protected project access | Agreed; no mandatory client account for the pilot. Details agreed 16 Oct 2026 (Fabio): staff set the password in the "Projeto" dialog (at least 6 characters, no generator); the client types it once per device and stays unlocked for 90 days; five wrong tries from one device make it wait 15 minutes, with no email to the office; a new password or access mode ends every unlock. See section 6 |
| A07 | All-or-nothing project creation | Pilot (15 Oct 2026): within the request, folders first, then every row in one transaction; on any failure nothing is saved and the new project folder (with its stage folders) is trashed, best effort; a one-time creation key makes retries safe. The durable provisioning operation in section 10 replaces it when there is a worker. See section 10 |
| A08 | Stable document/revision records, not filename-only versioning | Recommended replacement for the prototype's grouping rules. Revised by A25: clear `vN` names still group automatically |
| A09 | Recoverable background work; deployment and dispatch technology open | Revised POC proposal: an authenticated maintenance endpoint in the web service, called every 10 minutes (15 Oct 2026, was hourly), with durable application state. Managed queue/separate worker deferred unless needed. See section 4. |
| A10 | The client page reads Drive live; the sync job only notices changes | Revised 16 Oct 2026 (Fabio): a project page lists its stage folders from Drive on each visit, so a file added in Drive shows at once (staff) or within two minutes (a public page's browser cache); since comments came to every office (A49, 29 Nov 2026) the list carries them and is never kept, so it shows at once for everyone. The incremental, polled sync no longer feeds the display; it records what changed, for emails (A12), "Atualizado" and the updates feed (A28); versions are worked out from the listing itself (A25). Reconciliation stays the repair path; webhooks can wake it later without becoming a correctness dependency. For the pilot it finds new files by scanning each published project's stage folders every pass rather than reading Drive's changes feed (Fabio, 16 Oct 2026). See sections 8 and 13. Revised by A50 for an office once it moves to Unio's bucket: pages list the `files` table, not Drive, and the scan for files added in Drive goes away; a new file or version is recorded as news when its upload finishes (`ready_at`). |
| A11 | Streaming proxy for private Drive content; optional Drive links | Recommended; clients need not have Google accounts or Drive sharing permissions. Revised by A50 for an office once it moves to Unio's bucket: after the access check the app signs a short-lived download link to the bucket, so bytes no longer stream through Cloud Run. |
| A12 | Email first, trailing "settle" window: send once uploads stop | Revised 14 Oct 2026 from a fixed 60-minute window. 45-minute quiet period, 2-hour maximum hold from the first publication, the same for every office in the pilot (a per-office setting is deferred, section 24). Revised 10 Nov 2026: both are Unio-wide settings in "Configurações", these their defaults (A48); per office stays a later addition. Clarified 15 Oct 2026: a batch becomes *due* by these rules and is *sent* by the next maintenance run (every 10 minutes); the delay prevents an email about withdrawn files, it does not hide them. See section 14 and the [changelog](decision-changelog.md) |
| A13 | Protected main, staging and approved promotion of one build | Recommended; environments are separate without requiring permanent divergent code branches |
| A14 | Same PostgreSQL engine locally and in production | Recommended; SQLite cannot validate the intended constraints, queue locks or row policies |
| A15 | Cloud Run web with bounded maintenance execution | Proposed hosting continuation; POC can run maintenance in the same service. Actual infrastructure requires separate approval |
| A16 | Managed PostgreSQL: Cloud SQL for PostgreSQL, one small instance in us-east1 holding separate staging and production databases | Agreed 14 Oct 2026, replacing Neon as the candidate. Same region as Cloud Run, so about 1 ms per query instead of roughly 10–15 ms to another cloud; Cloud Run's built-in connector and IAM login instead of a stored database password; daily backups kept 7 days. About $9–10/month for the smallest shared-core instance (verify at creation). Split staging onto its own instance, or upgrade the machine, when load or the number of offices calls for it. See the [changelog](decision-changelog.md) |
| A17 | Resend behind an email adapter | Proposed first provider; choose a plan based on actual volumes and delivery limits |
| A18 | FastAPI + Pydantic + Uvicorn for the new web backend | Agreed framework switch; validated request/response contracts, dependency injection and native async support; Cloud Run remains compatible |
| A19 | Cloud Scheduler preferred within its free allowance; local cron retained as an alternative | User accepts managed scheduling when free. Both call the same protected maintenance endpoint; cadence and deployment shape remain separate decisions. See the [cost comparison](infrastructure-cost-comparison.md). |
| A20 | Client project page and staff administration both React + TypeScript, built by Vite, served by the same FastAPI service on the same origin | Agreed 14 Oct 2026 with client pages in Jinja; revised 16 Oct 2026 (Fabio): since the project page is also where staff edit content (A24), one React page serves viewing and editing instead of two copies of every section. The client page is a separate, small bundle (staff editing code loads only on "Editar"). The server still answers before any script runs: the preview tags (title, description, cover) that messaging apps read, "not found" for drafts and unknown addresses, redirects from old addresses, and the password check. One image, one Cloud Run service. See section 4 and the [changelog](decision-changelog.md) |
| A21 | Office address scheme: **office subdomains, `{office}.myunio.app`, behind a global load balancer** (option A) | Agreed 17 Oct 2026 (Fabio), choosing between the two options recorded 14 Oct. Each office is its own origin (cookies, storage and script bugs stay inside one office), addresses read as the office's own, and custom domains fit later. The load balancer (~$18.25/month plus processing; Fabio has credits for the first three months) is a global external Application Load Balancer with a serverless backend for the production service, certificates from Certificate Manager (DNS authorization at GoDaddy) covering `*.myunio.app`, `myunio.app` and each office's own domain (`alineaarquitetos.com`, `www.`) before its DNS moves, and Cloud Run ingress limited to it. Cloud CDN is on for its backend (10 Nov 2026, Fabio), in "use origin headers" mode: it keeps only what the app marks `public` with `s-maxage` (published portfolio photos, A45), never a private page or file. It is built before the second office's first client link; `alineaarquitetos.com` and `myunio.app` move behind it then, leaving Cloud Run domain mappings (Preview, "not recommended for production"). Staging keeps its domain mapping (`staging.myunio.app`, one office), so it does not pay for a second balancer. See section 4 and the [changelog](decision-changelog.md) |
| A22 | Project links are `/{project-slug}` on the office's address; no random token | Agreed 14 Oct 2026, replacing `/p/{public_token}/{slug}`. Readable and shareable, and the first office's existing links keep working unchanged. Guessable by design; privacy comes from the optional password (A06). Slugs are unique per office and stable once shared. See section 6 and the [changelog](decision-changelog.md) |
| A23 | First office's own domain (`alineaarquitetos.com`) kept as an address of the shared deployment, redirecting to `alinea.myunio.app` | Agreed 14 Oct 2026. No separate deployment: `tenant_domains` maps the hostname to the office. Custom domains stay deferred for other offices; this one is the exception because it predates the product domain. Hosting settled 15 Oct 2026: the domain and `www` were free Cloud Run domain mappings on the `portal` service, which the rewrite replaced in place; since 20 Oct 2026 every production address is behind the load balancer (A21). Revised 25 Oct 2026 (Fabio; recorded 10 Nov 2026): Alinea's primary address is `alinea.myunio.app`, the shape every office has (A21); `alineaarquitetos.com` and `www.` stay its addresses and redirect there, except the `/` home page, which every address shows ([infrastructure](infrastructure.md)). Alinea's emails still send from `alineaarquitetos.com` (A32). See the [changelog](decision-changelog.md) |
| A24 | Minimal project creation; content edited on the project page, settings in the painel | Agreed 14 Oct 2026. Creation asks for the project name and the client's name (shown prominently in the painel), plus the project type and its stages (A27). Revised 20 Oct 2026 (Fabio): it also asks, optionally, for the client's email addresses (A32), so the updates start with the project. Narrowed 16 Oct 2026: day-to-day content (description, details including project type, stages, progress and completion, meeting, files) is edited only in the staff edit mode of the project page. The painel edits the project's settings in the prototype's "Projeto" dialog: name, client, client link and access (with the client page, slice 2) and the client's email addresses (A32). Revised 19 Oct 2026 (Fabio): the card's pencil (a "⋯" since the painel redesign of 22 Oct 2026) opens a short menu instead of the dialog at once: "Trocar foto" (revised 3 Nov 2026: a dialog offering an upload, then the cropper, or one of the bundled stock photos; saved on its own; a new project starts with one of those photos as its cover, see section 10), "Remover foto" (when there is one), "Configurações do projeto" (the dialog, without the cover) and "Arquivar projeto", which asks for confirmation first. Revised 5 Nov 2026 (Fabio): "Arquivados (n)" under the painel's groups, shown only when there are any, opens the archived projects (declined proposals stay in the Propostas tab, A42); an archived card's "⋯" offers only "Desarquivar projeto", which needs no confirmation and returns the project to the status it had. No delete for now. Uploads happen per stage on the project page. Revised 28 Oct 2026 (Fabio): "Nova proposta" opens the same form and starts the project as a proposal (A42); since 29 Oct it is in the Propostas tab. Revised 1–2 Nov 2026 (Fabio, trial): creation asks only for the name, client, type and address, for a project and a proposal alike; a new project's page (an accepted proposal's too) then opens setup steps in a dialog, "Passo 1 de 3" to "3 de 3": stages (the type's usual ones ticked, only those that suit it listed), description and details, the client's emails; each can be skipped (revised 3 Nov 2026: the cover photo step went, as a new project starts with a cover, section 10). Revised 29 Oct 2026 (Fabio): besides ticking built-in stages, creation adds the office's own by name ("Outra etapa"), after the built-in ones; and a new project opens its page at once instead of a toast in the painel. Revised 18 Oct 2026 (Fabio): the name can also be changed from the title in the project page's edit mode (the same change as the dialog's; the address stays). See section 10 and the [changelog](decision-changelog.md) |
| A25 | File versions named `v1, v2, v3`; "send new version" and same-name upload prompt; automatic grouping of clear `vN` names | Agreed 14 Oct 2026, revising A08. Uploading a file with an existing name asks whether it is a new version; if so it is stored as the next `vN`. Existing files are never renamed (the write scope cannot rename files the app did not create); an unnumbered original counts as v1. Refined 15 Oct 2026: the client page shows the clean name with a separate version badge, while the copy in Drive carries the version (`Planta v3.pdf`); grouping only within one folder; clashes are flagged, never merged; current = highest version. Revised 25 Oct 2026 (Fabio): no document index. Versions are worked out from the file names each time a folder is listed, as the page already lists Drive live (A10); nothing about files is stored, not even staff corrections: the names decide, and a wrong grouping is fixed by renaming the file. The current version is always the highest. No label per version for now. Only `v` numbers mark a version, and a file shows its version from v2: v1 appears only in the file's list of versions. Refined 17 Nov 2026 (Fabio): staff rename a file from its "⋯" ("Renomear"): the name only, its extension kept, and every version together, each keeping its `vN` (`Planta Térreo v2.pdf`), so the document stays one; only when the app may rename all of them (drive.file), checked before any is, else the site says to rename them in Drive. A name another document of the folder has, or one ending in a version or a comparison's "(antes)"/"(depois)", is refused, since it would join that document. The file keeps its identity, so its comments, updates and share links follow it. See section 12 and the [changelog](decision-changelog.md). Revised by A50 for an office once it moves to Unio's bucket: each version is a `file_versions` row, not a `vN` name, and staff rename every file, since `drive.file` no longer limits them. |
| A26 | Built-in options live in code and are translated; office-written content is stored as typed | Agreed 15 Oct 2026. Refined the same day: values the code **acts on** (status, access mode, roles, a detail's value type, languages, error codes) are enums stored with a CHECK; **content the app only displays** (project types, detail types, built-in stages with their descriptions, each type's usual stages) lives in reference tables with its texts per language, referenced by foreign key, and the code keeps enums naming the built-in rows (a test keeps them in step on a database built from the migrations; since 3 Nov 2026 operators edit these tables and add rows from the operator dashboard, A44, and those rows have no enum: the code names only the rows it acts on, such as "Outro"). Interface text lives in one translation catalog per language shared by the server and the staff app. Anything an office writes (custom details, custom stages, notes, descriptions) is stored as text and never translated. "Supports a language" means the product's own text and built-in options are translated. See sections 7 and 16 |
| A27 | Typed project details; project type chosen at creation, with its usual stages | Agreed 15 Oct 2026 (prototype review). Details are text, choice, area (m²) or date, formatted per language. Project type is a column with five built-in types: Projeto Arquitetônico, Projeto de Interiores, Projeto de Reforma, Projeto de Paisagismo and, since 2 Nov 2026 (Fabio), Visualização Arquitetônica (named without "Projeto de" so it fits its button on one line). Revised 16 Oct 2026 (Alinea's partners): creation asks for the type; the built-in stages have one fixed order (11 from 26 Oct 2026, when "Levantamento e Diagnóstico" merged into "Levantamento"; 15 from 2 Nov 2026, when Visualização brought its own: Documentação, Entrega Prévia, Revisões and Entrega Final (Documentação first since 3 Nov 2026), after the others; Pós-Produção, last among them, was dropped the same day), the type's usual ones ticked, and staff tick or untick any. Revised 2 Nov 2026 (Fabio, trial): a type lists only the stages that suit it (its usual ones and a few more, unticked: Visualização offers Briefing and its own four, all ticked, described in the words Alinea uses in its proposals; Interiores leaves out Estudo de Viabilidade and Projeto Legal; the others offer the first 11), the rest behind "Mostrar todas as etapas". Each type gives its stages its own description; a stage outside its type's list uses a general one. Built-in stages have a description only (no separate deliverables). Stage templates are gone. The pilot offers only built-in details, types and stages; office-defined ones are a later addition (since 3 Nov 2026 Unio's operators edit the built-in types and stages, their texts and which stages each type lists and ticks, from the operator dashboard, A44), except that since 2 Nov 2026 (Fabio) a project may be of type "Outro", named by the office per project (`projects.custom_type`, up to 40 characters), which lists every stage with Briefing ticked; the painel's chips group such projects by that name. See sections 7 and 10 |
| A28 | One feed of client-visible project events | Agreed 15 Oct 2026 (prototype review). New files and versions, stage notes, stage progress (a stage completed or reopened, the project completed; before 23 Oct 2026 a stage advanced; reopening since 25 Oct 2026) and meeting changes are recorded once as `project_events`; the client page's "latest updates" panel, the project's "last updated" date and email batching (A12) all read it. Which of them email: A32 (not notes). See sections 7 and 14 |
| A29 | A project address (slug), once used, stays reserved for that project | Agreed 15 Oct 2026. Old slugs keep redirecting and can never be given to another project in the office, so an old client link cannot land on someone else's project. See section 6 |
| A30 | Staff app and API stay compatible across a deploy | Agreed 15 Oct 2026, correcting "one revision means the staff app can never run against another API version": an open tab keeps the old code. Fingerprinted assets, a build ID on API responses, a reload prompt that keeps unsaved edits, and API changes compatible with the previous release. See section 4 |
| A31 | Uploads go from the browser straight to Drive | Agreed 16 Oct 2026 (Fabio), first part of slice 3b. Any staff member uploads into a stage from edit mode. The app checks the request (staff, project not archived, the stage's folder, at most 100 MB a file) and opens a Google resumable upload in that folder through the office's grant; the browser sends the bytes to Google, never through Cloud Run. A file named like a document already in the stage is saved as its next version or kept beside it under a distinct name ("Planta (2).pdf"), as staff choose (A25). The 100 MB cap settles the upload cap that section 24 listed as open; usage metrics (future ideas) may move it. "Ocultar do cliente" moves a file, every version, into an `_arquivados` folder inside the folder it was in, its name unchanged (A05: the page never shows a `_` folder); the folder is made the first time. Until 21 Nov 2026 it renamed the file with a leading `_` where it was; those stay as they are (Fabio: from now on only). The office's grant (`drive.file`) reaches only files the app uploaded, so a file put straight into Drive is hidden there (moved into a `_` folder or renamed with a leading `_`); for the same reason an `_arquivados` someone made by hand in Drive is left alone and the app makes its own beside it. Versions, covers in Drive and usage metrics are later. Refined 26 Oct 2026 (Fabio): staff make **sections** of a stage on the page ("Nova seção"): a subfolder of the stage's folder, one level, as the page already lists them. The page says "seção", never "pasta". Staff see a new, empty section at once, with its own drop area; clients see a section once it holds a file. Uploads, the version check and "Mover para…" name a section by its name, never a Drive id; two sections of one name are refused. Refined 28 Oct 2026 (Fabio): a section's "⋯" offers "Renomear seção" and "Ocultar seção". Hiding moves its folder, name and files unchanged, into its stage's `_arquivados`, as "Ocultar do cliente" does a file (until 21 Nov 2026 it renamed it with a leading `_`): the section and its files leave the page (for staff too) but stay in Drive, which the question before it says. There is no "remove": nothing is deleted by it. Like files, only a section the app made can be changed (`drive.file`); for one made in Drive the site says to change it there. See section 11 and the [changelog](decision-changelog.md). Revised by A50 for an office once it moves to Unio's bucket: the browser sends the bytes to the bucket through an upload session the app starts, at most 500 MB a file, and staff change every section and file, not only those the app made. "Ocultar do cliente" sets the file's `hidden_at`: clients stop seeing it, staff still see it, marked, and can show it again; a new "Arquivar" sets `archived_at`, taking it off the page for everyone until restored. "Ocultar seção" sets the section's `hidden_at` and, as today, takes it and its files off the page for everyone. See section 15. |
| A32 | Client email updates: what, to whom, from where, and how often | Agreed 16 Oct 2026 (Fabio). Staff list the client's addresses in the Projeto dialog, several per project (`project_recipients`). Revised 20 Oct 2026 (Fabio): they are an important part of the process, not an afterthought, so creation asks for them too (A24), and a project nobody receives updates for says so: "Sem e-mail do cliente" on its painel card, and a notice in the project page's edit mode, each leading to where the addresses are added. Also 20 Oct 2026: clients sign themselves up from the project page ("Novidades por e-mail"). The address is listed at once and gets a welcome email saying so, with a small "Não foi você?" link to stop them (the updates' own unsubscribe link); no confirmation step (Fabio: simpler for clients). Requests are rate-limited per device. A client who had unsubscribed may sign up again this way (their own choice; staff still can't). Not for archived projects, and not past the 20 addresses. An email goes out for new files on the page, a stage completed or reopened (one line per stage whose state, when it is sent, differs from before the email's changes; revised 23 Oct 2026, it was a stage advanced; reopening added 25 Oct 2026, Fabio, and the reopen confirmation says the subscribed clients will be emailed, as completing's does) or the project completed, and a meeting scheduled, changed or removed; a stage's note does not email (it still counts for the updates panel). Batching as A12, 45 minutes quiet and 2 hours at most, confirmed for the pilot. Each office sends from its own domain once that domain is verified with the provider (Alinea: `alineaarquitetos.com`); until then, and for every other office, from the product's general domain with the office's name. Replies go to the office's contact email (office settings), else its owner. Locally and in tests a collecting fake records emails; staging sends only to allowlisted addresses. One Cloud Scheduler job calls the maintenance endpoint every 10 minutes (A09, A19), staging first. See section 14 |
| A33 | Product name and domain: **Unio**, `myunio.app` | Agreed 17 Oct 2026 (Fabio). `myunio.app` is the `{product-domain}` throughout this plan, registered at GoDaddy. Every office, Alinea included since 25 Oct 2026 (`alinea.myunio.app`; its own `alineaarquitetos.com` redirects there, A23), is served at `{office}.myunio.app` (A21). `.app` domains are HSTS-preloaded, so every address on it works over HTTPS only (the load balancer's managed certificates do that). The hosting region is `us-east1` (A16). See the [changelog](decision-changelog.md) |
| A34 | Staff change files on the website, not in Drive | Agreed 17 Oct 2026 (Fabio). The project page does not send staff to Drive: no "Abrir no Google Drive" action on a file or stage. (The Drive settings page keeps its link to the office's connected folder: that is about the connection itself, not a way to change a project's files.) Drive keeps working for whoever prefers it, but every everyday change is offered on the project page. Each file's "⋯" menu offers "Definir como capa" (images), "Mover para outra etapa" (a list of the other stages) and "Ocultar do cliente"; dragging a file card onto another stage, or into a section, does the same move (built 28 Oct 2026; not on touch screens, where the menu stays). A card's picture is not draggable on its own, and the drop areas upload only files from the computer, never anything dragged from the page (20 Nov 2026: a card dragged by its picture uploaded that picture as "thumb.png"). A file put straight into Drive can be shown but not changed through the office's grant (drive.file): the site says, in plain words, to make that change in the stage's folder; authorizing such files through the Picker stays a later option (section 9). See section 11 and the [changelog](decision-changelog.md). Revised by A50 for an office once it moves to Unio's bucket: Drive is no longer a place to change files at all (the site stops reading the folder), and staff change every file on the site. |
| A35 | No drafts for now: a new project is published at once | Agreed 17 Oct 2026 (Fabio). Creation makes the project `active`, so its client page answers as soon as it exists; there is no "Publicar" step or "Rascunhos" group. The `draft` status stays allowed in the database, unused, so drafts can return without a schema change; existing drafts were published (migration 0024). Revised 19 Oct 2026 (Fabio): the staff bar says nothing about publishing, neither "Publicado" nor a "Publicar" button on a draft; the publish endpoint stays, unused, for when drafts return. Replaces the draft step of 15 Oct (section 10). See the [changelog](decision-changelog.md) |
| A36 | Owners invite staff from the painel: a personal invite, or a shared office link | Agreed 20 Oct 2026 (Fabio), bringing forward the invitation screen section 5 had deferred. In Configurações → Equipe ("Convidar pessoa", a dialog under the team list) an owner invites a person by name, email and role: the app creates the account without a password and emails a one-time link to choose one (the existing invite link, 7 days), with "Copiar link" to send it another way; a pending invite can be sent again or cancelled. An owner can also turn on one shared office link, to post in a group: whoever opens it gives a name, an email and a password on one page and is signed in, but the account does nothing except confirm the email until a 6-digit code emailed to it is typed in, or the email's link is pressed (revised 25 Oct 2026; section 5: invitations bind a verified email). The screen offers "Reenviar código" (once every 2 minutes) and "Corrigir e-mail" (only while unconfirmed), and signing in again brings it back; the code works only in that account's own session, 5 wrong codes use it up, and 5 wrong in 15 minutes per account make it wait; code and link last 24 hours. Equipe shows "E-mail não confirmado" until it's done. An invite or reset link used counts as confirmation too. A shared link ("Convidar através de um link") always makes a member, never an owner; it works for 24 hours (Fabio: a link passed around goes stale); only its hash is stored, so it can be copied when made, and making a new one turns the old one off. An address that already has an account is refused ("Já existe uma conta com este e-mail"): only someone holding the office's link learns it, at the rate limit (Fabio, 25 Oct 2026); requests are rate-limited per device. A deployment operator can create a one-time owner signup link with `make owner-link TENANT=…`, without knowing the person's name or email (approved 25 Oct 2026). It lasts 7 days by default, is consumed atomically when the account is created, and requires the same email confirmation before the owner can act. Owner links are separate from the painel's member links: turning the shared link on or off never changes them. Removing active staff and changing roles come later. See section 5 and the [changelog](decision-changelog.md) |
| A37 | Clients and staff share files by link ("Compartilhar arquivos") | Agreed 25 Oct 2026 (Fabio), from the idea in future ideas. From the project page, anyone who can see it (the client, or staff) picks files from any stages and gets a link to send, say to a supplier for a quote; the supplier needs no account. One panel, opened above the stage list or from a stage (its files ticked). Files hidden from the client never appear. **A link serves the exact versions it was made with**, so a quote matches what was sent: renamed or moved to another stage, a file stays in it; hidden, trashed or taken out of the project, it drops out, and the supplier's page says how many are no longer available. When a file in a link has a newer version, the links list says so, and "Atualizar link" moves the same address to the newer versions. The sender picks the expiry (7 days, 30 days, none) and an optional "Para quem?" label. Staff see every link of the project (label, who made it: the staff member's name, or "Cliente"; files available; dates; downloads), copy any of them again, and can turn any off ("Desativar"); a client sees, copies and turns off only the links made on their own device (Fabio, 25 Oct 2026: kept per device, since anyone with the page's address counts as the client). Limits: 300 MB per link, checked when it is made; a few new links per device every 15 minutes; 5 GB of downloads per link per day ("Este link atingiu o limite de downloads de hoje"), no cap on links per project. Links work without the project's password, which the sender already had; staff turn a link off to stop it. The sender can add a password to a link, typed once per device as a page's. "Baixar tudo" downloads every file as one zip, a folder per stage, counted against the day as its whole size (built 25 Oct 2026). See section 15 and the [changelog](decision-changelog.md) |
| A38 | An operator dashboard for Unio: offices, health, support and office lifecycle | Agreed 26 Oct 2026 (Fabio). At `myunio.app/admin` only (never on an office's address: 404 there), in the same app and deploy. Operators sign in with Google; only emails on an allowlist set in the deployment (not the database) get in, with their own session apart from office staff logins. It shows every office with operational counts and health, and finds a support ID's log line; no client content (file names, project texts). Actions: create an office with its owner link, a new owner link, suspend (offline, reversible) and, only for a suspended office with its name typed, delete (our data only; the office's Drive files are never touched). Every operator action is audited. Cross-office reads use the app login, scoped to one tenant at a time; lifecycle actions use a separate, limited login. Built in slices: read-only, actions, then PostHog groups (PR #106). Proposed 28 Oct 2026 (Fabio asked; for his review): an operator can also make a one-time **link to create an office** (7 days, only its hash kept). Its holder opens `myunio.app/criar-escritorio`, names the office and picks its address (`{address}.myunio.app`, free and not reserved), and the app creates both through the lifecycle login, using up the link in the same transaction and auditing it as `signup-link:{id}`. The browser then goes to the new address's owner signup (A36), so the page creates no account itself. It is the base for a public signup page later: the same page without the link, plus abuse controls. Revised 30 Oct 2026 (Fabio): the dashboard still shows no client content, but an operator may enter an office's painel through audited support access (A43). See section 21 and the [changelog](decision-changelog.md) |
| A39 | Product analytics with PostHog: staff actions by account id, role and office; clients' and visitors' use without cookies or identity | Agreed 26 Oct 2026 (Fabio), from the PostHog wizard's setup. The backend sends staff actions (sign-in and out, a password set, a project created or its content saved, a meeting set or cleared, a stage added or completed, a project completed, a share link made, renewed or turned off; a stage renamed, moved or removed; a project published or its cover set; the office's settings or logo changed; Drive connected or disconnected; the page tour finished; an upload started or failed, with its size; a section made; a file hidden, moved or renamed (with how many versions), and on the bucket (A50) shown again, archived or restored; how a staff member signed in; and, for the portfolio (A45, since 9 Nov 2026), the portfolio published or unpublished, its format changed, a piece added (from a project or not) or removed, a photo added (on its own or into a project), a video added or its upload failed (with its size), a section added (a type's or the office's own) or removed, pieces merged into one or a piece split (how many), and from the browser photos dropped (how many, where they went, as one project or not) and a link shared (the portfolio's or a section's), and a comment posted or removed (A49, whether on a stage or a file; removed: whose it was)) to PostHog, each tied to the account's id (never its email or name) with its role, and to the office as a `tenant` property and PostHog group. Clients and suppliers stay personless. Extended 26 Oct 2026: server-side `file_transfer` events record application-emitted bytes, completion and source (preview, project download, share download or zip; thumbnails are not counted, one event each would outnumber everything else), always personless, with no file names. For an office on the bucket (A50) the browser fetches the file itself, so the event carries the file's whole size, `delivery: "link"` and no completion. Extended 28 Oct 2026 (Fabio): what clients and other visitors do is recorded too, still without cookies, person profiles or names. The server sends a project page unlocked (or a wrong password), the meeting's calendar file, a share page opened or unlocked, an email address subscribed or unsubscribed, a client's comment posted (A49, on a stage or a file) or taken back, and update emails sent per office (count, for cost; the emails' links carry `utm_source=email`); meeting reminders sent per office (`meeting_reminders_sent`: emails and WhatsApp messages, counts, for cost; A48, since 10 Nov 2026; the operator dashboard's "emails sent" stays the update emails); each visitor event (and each `file_transfer`, with whether staff or a visitor downloaded) carries an anonymous visitor id that changes every day (a keyed hash of the address, browser and date, never stored) and the device kind (phone, tablet, computer), so distinct visitors can be counted but not followed across days. Unhandled server errors are captured too. It runs only where `POSTHOG_PROJECT_TOKEN` and `POSTHOG_HOST` are set: production, not staging, local runs or tests (the old app's `.env` is not read). No PostHog Logs export. In the browser, PostHog starts only for signed-in staff, from the key `/api/me` gives them (one image serves staging and production, each with its own key or none); it is loaded only then, from PostHog's self-contained build (no scripts from PostHog's servers; the Content Security Policy only lets events out), with the same id, role and office, clicks without their text, no session recording, and unhandled errors. On project pages, visitors who aren't signed-in staff get PostHog's cookieless mode (`cookieless_mode: "always"`, no person profiles, nothing stored in the browser; PostHog's own daily hash), from the key `/api/tenant` gives: page views, where they came from (an update email's link says so), clicks without their text and a few named actions on the page; no session recording. No browser event carries a project's or file's name: the page title is dropped, a project page's address (made from the project's name) is sent as `/projeto` with the project's id alongside, and addresses keep only their `utm_` tags (a file's link names it in the query; a sign-in link carries a token). A share link made, renewed or turned off by a client counts as a visitor's event, not staff's. Events the server already sends are not sent again from the browser. The privacy policy names PostHog and says what is measured on project pages. See the [changelog](decision-changelog.md) |
| A40 | Features switched on per office, from the operator dashboard | Agreed 28 Oct 2026 (Fabio): work Fabio isn't sure about yet must reach staging (and main) without being turned on for every office, so his partners can try it and other deploys never wait for it. A feature is a `Feature` value in code; `tenants.features` lists the ones an office has. Off by default; the operator dashboard switches each on or off per office, audited like the other lifecycle actions, and only the operator role may change the list. The request's tenant carries its features; the API refuses a switched-off feature's changes (`feature_off`) and leaves its data out of responses; `/api/me` gives the screens the list. No CHECK on the stored names, so a feature comes and goes without a migration; one the code no longer knows is ignored. A feature is removed from the code once every office has it. Not PostHog's feature flags: those would put an outside service on the request path and evaluate per person rather than per office. See the [changelog](decision-changelog.md) |
| A41 | Who works on a project: its members, from the office's staff | Agreed 28 Oct 2026 (Fabio), behind the `project_members` feature (A40). The Projeto dialog ticks any of the office's staff accounts ("Equipe do projeto"), several per project; only accounts of the office, never a typed name. The painel's "Responsável" chips and "Meus projetos" then filter by account. The client page names the members as "Responsável" (or "Responsáveis"), by their account names; the typed "Responsável" detail is neither offered nor shown while the feature is on, and offices without it keep that detail as before. Membership organizes, it doesn't restrict: every staff member still sees and edits every project (section 5). A removed account leaves its projects. See section 5 and the [changelog](decision-changelog.md) |
| A42 | Proposals: a "Proposta" project status and a generated proposal PDF | Agreed 28 Oct 2026 (Fabio). Behind the `proposals` feature (A40) until 29 Nov 2026, when Fabio opened it to every office: the feature is gone from the code (as A40 has it), so every painel has the Propostas tab, the proposal buttons on the proposal page and "Dados para propostas" in Configurações. Any staff member generates a proposal PDF for a project from its page, in the office's branding (owners only may come later). Revised 29 Oct 2026 (Fabio): an accepted proposal is fixed, what the client agreed to: no new versions (saving answers `proposal_accepted`), and the project's staff bar no longer links to the generator. Revised 29 Oct 2026 (Fabio): proposals have their own painel tab, "Propostas", beside Projetos and Configurações, listing them as "Ativas", "Aceitas" and "Recusadas"; "Nova proposta" is there, not beside "Novo projeto", and the projects list leaves open proposals out. A project starts in the new `proposal` status when created from "Nova proposta", which opens the same creation form (type and stages included), no new step, and leads straight to the proposal generator; the generator offers only the writing, and saving goes to the proposal's page as the client sees it. While in it, the client page shows only the proposal (on the page and "Baixar PDF") and the office's contact details: no stages, files or updates. From that page staff mark it accepted ("Proposta aceita", asked first as "Criar o projeto a partir desta proposta?"): the same record becomes the `active` project and its page shows the work. Or they mark it declined ("Recusada"): it is archived while a proposal, listed under "Recusadas" and reopened from there. A proposal's services are its own list and have their own texts, separate from the stage descriptions; the office saves its versions of them as presets. Revised 30 Oct 2026 (Fabio): a new proposal starts its services from the stages ticked when it was created, the office's own included, in their order: each takes the office's text for a service of the same name, else the stage's description (an office's own stage starts blank); without stages, the office's services. After that the list is the proposal's own, and the office's other services can still be added. Carrying a proposal's edited texts into the project's stages on acceptance is a possible follow-up, not decided. Revised 2 Nov 2026 (Fabio, with the multi-step creation trial): "Nova proposta" is the same short form as "Novo projeto" (name, client, type, address; no stages or folders while a proposal). Revised the same day (Fabio): its first step, "Serviços da proposta", opens on the generator right after creation and lists the type's stages, its usual ones ticked, the office's own added by name; the stages ticked become its services, one each, in the stages' order, the office's own last, each with the office's text for a service of the same name, else the stage's description in the type's words (an office's own stage starts blank). Skipped, it starts from the type's usual stages that way. The office's other services can still be added in the generator. "Proposta aceita" opens the project's setup steps, whose stages step starts from the services, one stage each: the built-in stage a service's name loosely matches (case, accents, punctuation and a word's plural aside, ões/ães → ão, ais → al, eis → el, else a final "s": the same name, or one containing the other when the shorter has at least 8 characters, so "Projeto" alone matches none), else the office's own stage named as the service, ticked; the type's other stages are listed unticked. Staff tick or untick any before the stages and their folders are made. The PDF follows the example proposals: logo, office address/phone/WhatsApp/email footer, city and date, "Prezado(a)" and the client's name, an intro, numbered services with descriptions, fees (the amount also written out in words), payment instalments, services not included, observations, and two signature lines. Office details it needs and lacks are asked once in the generator and saved to the office's settings. Revised 28 Oct 2026 (Fabio): when an owner saves a proposal whose office details differ from the office's, they are asked whether to update the office with them ("Atualizar escritório" / "Só nesta proposta"); members are not asked, and a proposal's changes stay its own. One fixed layout; every text editable per proposal. No online acceptance or negotiation. Generating does not email the client: staff send the page link themselves, as they may present it first. The client sees only the latest version; earlier ones stay for staff. After acceptance the project page shows it as a first stage, "Proposta", holding its PDF (drawn from the latest version; not one of the project's stages), for staff and client. Revised 2 Dec 2026 (Fabio): a proposal may name the work's location and area (m²), both optional, prefilled from the project's "Local" and "Área total" (else "Área construída"); shown as one line, "Local: … · Área: 380 m²", under the client's name in the PDF and under the date on the client's page. Carrying them into the project's details on acceptance is not done. Also 2 Dec 2026 (Fabio): "Arquivar" in a proposal's "⋯", for any proposal, apart from its outcome: it moves under "Arquivadas (n)", closed, under the groups (open while a search finds some there), each row tagged with how it ended, and "Desarquivar" returns it to its group. An archived proposal not accepted (open or declined) is offline: its page answers "not found" to clients, as an unknown address does, until unarchived; staff still see it. An accepted one keeps the project's page; accepting an archived one unarchives it (`projects.proposal_archived_at`, migration 0060). See section 10 and the [changelog](decision-changelog.md) |
| A43 | Support access: an operator enters an office as its owner or a member | Agreed 30 Oct 2026 (Fabio), to debug an office's problem and to see the painel as each role sees it. The operator dashboard's office page offers "Entrar como administrador(a)" and "Entrar como equipe" (the painel's names for owner and member). Each opens the office's painel, in that browser, signed in as a hidden account of the office, "Suporte Unio", with that role: two per office (one per role), made the first time they are needed, marked `users.support`, with no password and an address no mail reaches. The session lasts 1 hour from entry and is never extended; the painel shows a banner saying it is a support session and when it ends. It can do everything the role can, and what it changes is recorded as Suporte Unio's. Permission is the operator's to ask for: the office's owner is asked outside Unio, and the app neither asks nor tells them (Fabio). Every entry is written to the operator audit log first (`support:owner` or `support:member`, by whom, which office, when). The hand-off to the office's address is a one-time link that works once, for 2 minutes, carried in the address's fragment, so it never reaches a server log. Support accounts never sign in any other way (password, Google, a reset or invite link), are left out of the team list, the office's counts and its owner's notices, and can't change their own name, email or password; their actions send nothing to PostHog. See section 21 and the [changelog](decision-changelog.md) |
| A44 | Built-in project types, stages and their texts, edited from the operator dashboard | Agreed 3 Nov 2026 (Fabio). The dashboard splits into "Escritórios" (the offices, as before) and "Configurações", the site's settings, with a side list of sections: "Tipos de projeto" and "Etapas" for now. They edit the one list every office uses (per-office lists stay a later addition, A27): a type's name; a stage's name and general description; per type, which stages it lists, which of them come ticked, and each one's description in the type's words (where a new proposal's services take their text from, A42); the order of the types and of the stages; new types and stages; and hiding a type or stage, never deleting it. A hidden type or stage is not offered for a new project, a proposal's services, a setup step, a type switch or a new stage, and projects that use it keep it as it is. "Outro" lists every stage that isn't hidden; only its ticked ones are set. Texts are edited in Portuguese and English side by side; English left blank takes the Portuguese. Changes apply at once everywhere the built-in texts are read, existing projects included (a saved proposal keeps its own copy): before saving a change that reaches existing projects, the screen shows a red warning saying how many it changes and asks to go ahead. Which stages a type lists moves from the code to the database (`project_type_stages.usual`, the description there optional), with `hidden` on types and stages. Writes use the operator's limited login, given rights on those three tables only, and each change is written to the operator audit log with no office. See section 21 and the [changelog](decision-changelog.md) |
| A45 | An office's portfolio at its own address's root | Proposed 31 Oct 2026 (Fabio asked for it "to test"; built by Claude for his review), behind the `portfolio` feature (A40) until 11 Nov 2026, when Fabio opened it to every office: the feature is gone from the code (as A40 has it), every painel has the tab, and each portfolio starts unpublished. Once published, the office's own address shows its portfolio at `/`; until then (since 11 Nov 2026, Fabio: Unio's home there was never the office's) it shows a card of the office: its logo or its name, the ways to reach it (email, WhatsApp, phone, address) and its networks where saved, and a discreet "Acesso da equipe" link to the painel. An address no office owns (Unio's own, `myunio.app`) keeps Unio's home, and an office's address falls back to it only when the office can't be read; on staging, where the one address `staging.myunio.app` is both Unio's and the test office's, the office's card or portfolio shows (since 12 Nov 2026, Fabio: "there's no way to see the portfolio in staging now?"). A painel tab, "Portfólio", where any staff member writes an opening text and keeps the images. Since 9 Nov 2026 (Fabio: "a person doesn't have to create many projects and individually upload photos into one"; four layouts and three upload behaviours were compared in a working mockup, see the [changelog](decision-changelog.md)) the image is the atom: every image is a piece of the portfolio, on its own or inside a project, and a project is a piece of several images with the first as its cover. The tab is laid out as the project page's file manager: one **section** per type (`portfolio_sections`: one of the site's project types (A44) or a name of the office's own, up to 40 characters, "Nova seção"; a section is removed only when empty), in the office's order (↑ ↓), each a card with its name and counts, a drop area ("Solte fotos aqui ou escolha no computador") and, inside, its projects then its loose photos as groups, each shown only when it has something; a last section, "Sem tipo", holds what has none. Photos are added by dropping them on a section: every drop, one photo or many, opens one dialog showing the photos that arrived, a caption for each, a type for all and where they go (loose in the section, one new project with an optional title, or into an existing project), all optional, so "Adicionar" with nothing filled in simply adds them. A piece without a title shows nothing over its cover. In the tab a piece is clicked to open it (a bare photo: its sheet with caption and section, and a way to the editor; a project, or a photo with more words than a caption: its editor), the circle in its corner selects it, and a selection opens a bar at the bottom, the project page's dock: "Agrupar em projeto" (the selected pieces become one project, the first as cover; whatever words the first lacks, title, section, place, year, description, credits, sheet, the project it was drawn from, come from the first of the others that has them, and the others' remaining words go with them; since 10 Nov 2026 (audit, issue #210) it asks first when that discards any, naming them, and so do "Adicionar a…" and a drop onto another piece), "Adicionar a…" an existing project, "Mover para…" another section, "Desfazer projeto" (its images become loose pieces after it, the first staying with its words and videos), "Legenda" and "Remover". Pieces drag to reorder within a section, onto another piece to join them, or onto a section's head to move there. The earlier ways stay: a work drawn from one of the office's projects (its name, then images picked from its files; the project's type becomes its section, made for the office if missing) and, at the drop area, "envie um projeto inteiro", the files as one project opened in its editor. "Compartilhar" at the top copies the portfolio's address (on a phone, the system's share sheet) and an icon in each section's head copies that section's (`/?tipo=<section>`). Since 5 Nov 2026 (Fabio: "with the image focus it should make creation very simple too") a work's editor is its photos and videos together, taking most of the page on the left, and its words in one panel on the right (below them on a narrow screen): its title, the one text the portfolio needs, and the rest folded under "Mais informações", open only where something there is filled in, as one sheet of rows, a name and its value (type, place, year, the sheet's details, description, credits), the shape the public page gives them. A work's page and its editor open from a "Ver no portfólio" button at the top; the tab has "Ver portfólio" (or "Ver prévia") the same way. Each piece is in one section or none; the public page names a section of a built-in type by its short label (Arquitetura, Interiores, Reformas, Paisagismo, Visualização, Outros), one of a type the operator added (A44) by that name, and an own section by its name. In the address a section is its type's key or a slug made from its name, unique in the office. A work has a sheet of details, edited as a project's (A27): lines chosen from the same built-in details, each once and typed (an area in m², a date, text), formatted per language on the page, and, since 4 Nov 2026 (Fabio), lines with a label of the office's own (a label of up to 40 characters, a text of up to 200), offered ready-made for what a portfolio's sheet usually names and a project's page doesn't, after ArchDaily's project sheets and what office sites credit (Fotografia, Construtora, Marcenaria, Paisagismo, Iluminação, Estrutura, Colaboradores, Fornecedores) or typed, in the order added; up to 20 lines. A work drawn from a project starts with the project's details in their order, never its client or address, with "Responsável" as the project's members where the office has them (A41), plus its year (of completion for a completed project, else of expected delivery); staff can change all of them, and add photo credits and up to six videos (MP4 or WebM, up to 200 MB each). Videos are kept in the office's storage like the photos: the browser sends each straight there, as clients' uploads go (A31), with a frame of it taken in the browser as its poster, then registers it; only a file of the name the app gave it, in the portfolio's folder, is taken. The viewer plays them in the browser's own player, streamed through the app in the parts the player asks for (Range), so nothing from another service is embedded. Videos are never played on the page itself: each is a thumbnail (its poster, with a play mark) among the photos, and opens in the same full-screen viewer as the photos, whose arrows go through them all; there it plays at its own shape, a 9:16 story included. The Portfólio tab also keeps the office's social profiles (Instagram, LinkedIn, Pinterest, YouTube, Vimeo, Behance, Facebook, TikTok), "@name" or an address on that network, shown by their marks after the page's sections at the top (only where the header has room for them beside the logo and the sections: wider than 820 px, a laptop or a tablet on its side) and with their names in the footer (revised 4 Nov 2026, Fabio: "subtle but more prominent"). The footer (revised 2 Dec 2026, Fabio, from a mockup): the office's name large over its city where saved (nothing else there); "Contato", its email, WhatsApp, phone and address (opening a map), each by an icon; "Redes e explorar" ("Explorar" without networks), its networks by name, then "Projetos" and "Sobre" (the office's words, when written); under a line, "© <year> <name> • Desenvolvido com" Unio's logo, linking to myunio.app, and "Acesso da equipe". Since 3 Dec 2026 (Fabio) the two lists carry no visible titles ("Contato" and "Redes e explorar" stay for screen readers), and the office's name lines up with their first items; the ↗ marks only a link to another site (a network, WhatsApp, the map). Photos are copies the browser shrinks to a JPEG of at most 2400 px, kept in a `_portfolio` folder in the office's storage, so a project's files can change without the portfolio changing; the first is the work's cover. A work without photos isn't shown. The portfolio has a format, chosen in the tab with a small drawing of each: "Galeria" (every cover cropped to one landscape frame, in rows; a work's page its photos large, one at a time, each at its own shape and never taller than most of the screen, in a track that slides from one to the next with arrows, the keyboard or a swipe, with a count; an upright cover stands whole on a blurred copy of itself in the frame instead of being cropped) or "Mosaico" (every image in its own shape, square or upright, as the networks show them: a mosaic of covers, a work's page a grid of its images under its title, on a desktop each never wider than 72% of the screen or 1100 px nor taller than 82% of it, since 10 Nov 2026, Fabio: one image alone filled the width at twice the screen's height), for an office whose material is what it made for its posts, stories and reels. On a phone the page is a profile as the networks show one (since 5 Nov 2026, Fabio: "see how instagram has a grid and vsco has a mosaic in mobile"): Galeria three square covers across with hairline gaps, Mosaico two columns, and no titles over the covers. Photos and posters record their pixel size when added, so the page lays each out at its shape before it loads. Each is served in three sizes from Drive's thumbnails (480, 960 and 2000 px on the long side), offered to the browser as a `srcset` so a grid tile never fetches more than it shows; the largest only for a photo shown on its own or opened in the viewer. A published photo is cached a day by the CDN in front of the load balancer (A21) and an hour by the browser (10 Nov 2026, Fabio: each request otherwise made three calls to Drive, about 0.7 s); a photo removed or the portfolio unpublished can still be served from the CDN until then, at an address no longer linked anywhere. Up to 3000 pieces, a project holding up to 100 images (Fabio, 9 Nov 2026: no practical limit; the caps only stop a runaway). Staff preview an unpublished portfolio at `/?previa=1`. The page is plain HTML drawn by the server (`backend/web/portfolio_page.py`), and since 5 Nov 2026 (Fabio: "less text on the screen, focused pretty much only on images", after Rojkind's work grid and PDF portfolios that put a small title over each render) the images are the page: the office's logo, the menu of the sections that have images, in the office's order (`/?tipo=interiors`, or an own section's slug; no menu with a single section), then every piece's cover, section by section in the office's order and within a section in the office's order, in a grid with thin gaps, each carrying only its title if it has one, shown over the cover under the pointer (on a tablet always; on a phone never, the covers alone), and a small stack mark when it holds several images; no carousel, no heading, no type, place or year on the grid. The opening text comes after the grid, as "Escritório". One small script of ours (`portfolio.js`, the only script the page's policy allows) opens a work in a layer over the grid: its page fetched and shown full-screen, rising over the grid and scrolling on its own, the address following (`/?projeto=…`) so the link can be shared and the back button, × or Escape close it back to the same place in the grid; "Próximo projeto" moves on within the layer. The same script opens photos and videos large over the page and makes the menu of types switch the works in place, as tabs, keeping the address; without it a cover's link goes to the work's page, each photo opens on its own, and the menu reloads the page with that type. The page names its stylesheet and script by their content (`/brand/portfolio.css?v=…`): both are cached for an hour, and a change to the page must not meet a browser's old copy. `/?projeto={id}` shows one work, the same page the layer shows: its photos large, one at a time (since 5 Nov 2026, Fabio: "an arrow based horizontal scroll, or something like instagram", instead of one after the other down the page), each at its own shape and never taller than most of the screen, its section's name, its title when it has one (where a project without one needs a name, in the page's title or "Próximo projeto", its section's name or "Projeto" stands in), place and year over the first on a shade (in Mosaico, above its grid of images); its videos after the photos, each by its poster; then, under "Sobre o projeto", its sheet beside its text, in a reading measure of about 64 characters (the sheet above the text on a tablet or a phone), with the photo credits; and a link to the next work. Looking the office up from `/` never stops Unio's home from showing: any failure falls back to it. Open: who may publish (any staff for now), the office's own domain as the portfolio's address, and a lighter way to pick photos straight from the project page. See the [changelog](decision-changelog.md) Revised by A50 for an office once it moves to Unio's bucket: photos and videos are `portfolio` files in the bucket, not a `_portfolio` folder; the three photo sizes are the app's own thumbnails, and videos are fetched from the bucket through signed links instead of streamed through the app. |
| A46 | Before-and-after comparisons: two images named for it, one card with a slider | Proposed 5 Nov 2026 (Fabio asked for it; built by Claude for his review). Behind the `before_after` feature (A40) until 29 Nov 2026, when Fabio opened it to every office: the feature is gone from the code (as A40 has it), so every office has the "+" card and the portfolio's "Antes e depois". Two images in one stage folder or section are a comparison when their names say so, `Cozinha (antes).jpg` and `Cozinha (depois).jpg` (English offices: `(before)`, `(after)`; either is read), the way versions are (A25): nothing about it is stored, so a pair put straight into Drive is one too. A side's label is in its name, `Cozinha (antes - Projeto).jpg`, shown on the slider instead of "Antes"; each side keeps its own versions (`Cozinha (antes) v2.jpg`). Only one "before" and one "after" image (JPEG, PNG, WebP, GIF) of a title pair; anything unclear stays plain files. The page shows a comparison as one card under its title, split down the middle, tagged "Antes e depois"; it opens in the file preview on a slider (drag anywhere, or the arrow keys on its handle), both images in the "before" image's shape, each downloadable by its label. In edit mode a "+" card after a stage's or section's files offers "Enviar arquivos" (the stage's or section's file chooser) and "Comparação antes e depois"; since 10 Nov 2026 (Fabio) the "+" card also takes the place of the stage's and sections' drop areas (a stage whose folder can't be read just now keeps its drop area): files dropped anywhere on a stage or a section upload there, the place outlined while they are over it, and the "+" card is the visible way to add files. The "+" card offers: a name and two images, each labelled on it ("Antes" until renamed from its pencil), uploaded as any upload is (A31), the app writing both names; a title already compared in that folder is refused, except that a retry after only one image went up sends the other alone. A comparison's "⋯" edits its name and labels (renaming every version of both sides), sends a new version of either side, moves it or hides it, always both images, every version, and only when the app may change all of them (drive.file). Updates list a new comparison once, by its title; share links (A37) take both images. Emails still count its two files ("2 arquivos enviados"). In a portfolio work (A45), where photos are copies with rows of their own (not names in Drive): staff pick, from a photo's "Antes e depois", another of the work's photos as its "after", with optional labels and a preview; the pair is kept on the "before" photo (`compare_photo_id`, `before_label`, `after_label`, migration 0052; a photo in one comparison at most), cleared when the "after" photo is removed. The public page never shows the "after" photo alone: the "before" one is split and tagged "Antes e depois" (large in the gallery format's run of photos, a post in the mosaic's grid), and opens in the same viewer on a slider (`portfolio.js`; without it, the "before" photo alone). See section 12 and the [changelog](decision-changelog.md). Revised by A50 for an office once it moves to Unio's bucket: a pair is a `file_comparisons` row holding its title and each side's label, no longer read from names. |
| A47 | Client updates by WhatsApp, beside email | Agreed 2 Nov 2026 (Fabio), behind the `whatsapp_updates` feature (A40). The same batches as the emails (A12, A32) also go to WhatsApp, as one message per batch from one Unio number through Meta's Cloud API directly (no Twilio), with the office named in the text; offices' own numbers are left out for now. Each client chooses email, WhatsApp or both. Clients sign up on the project page, in the same "Receber atualizações" box as for email, WhatsApp chosen first (revised 29 Nov 2026, Fabio: one box with a WhatsApp/E-mail switch rather than two, WhatsApp being what clients use most) and get a welcome message; staff can add a client's number in the painel, and the client then gets one message with "Quero receber" / "Não quero" and receives updates only after "Quero receber"; with no answer, the same question goes once more after 3 days, and never again (revised 9 Nov 2026, Fabio; it was never re-sent). A number that declined is never invited again by staff; only the client can sign up again. Replying SAIR (or PARAR, CANCELAR, STOP) stops WhatsApp updates from every project of every office, since the number is shared; emails go on. Signing up again on a page, or tapping "Quero receber" on a project's question, lifts it for that project only (revised 10 Nov 2026: it lifted it for every project, so a sign-up nobody confirmed could restart other offices' messages). Messages use templates approved by Meta, with no file names (as the emails) and no promotional text; the welcome and every update end with "Para não receber mais estas mensagens, responda SAIR." (revised 26 Nov 2026, Fabio: not the question to a number staff added, which has "Não quero"; texts as submitted to Meta in whatsapp-updates.md). Revised 9 Nov 2026 (Fabio): an update opens "Olá! O projeto … foi atualizado" (reworded 26 Nov 2026 so Meta keeps it Utility), lists every stage that changed (it was the first three; only Meta's 1,024-character limit still cuts the list), gives meetings a long date ("quinta, 12/11, às 14:00") and links the page through an "Abrir o projeto" button rather than in the text; a message with a meeting scheduled or changed adds "Adicionar à agenda" (the page's calendar file). Meta lets a button vary only the end of its link, so buttons go through a short link on Unio's own address that sends the client on. The automatic reply to anything else written to the number gives the office's WhatsApp or phone and email. Phone numbers are stored per project; the SAIR list belongs to no office and keeps only a keyed hash of the number. Meta's webhook (`/api/whatsapp/webhook`, on no office's address) is checked by its signature. Locally and in tests WhatsApp messages are written to the outbox like emails; outside production only `WHATSAPP_TEST_NUMBERS` receive them. Research and costs in [whatsapp-updates.md](whatsapp-updates.md); see section 14 |
| A48 | Meeting reminders by email and WhatsApp; Unio-wide notice settings in "Configurações" | Agreed 9–10 Nov 2026 (Fabio; schema changes approved 10 Nov). Clients subscribed to a project's updates get reminders of its meetings: one on the meeting's day at 8:30 (the office's time zone), or at 18:00 the evening before when the meeting starts less than an hour after 8:30 (so a reminder never comes minutes before, or after, the start: the maintenance pass runs every 10 minutes); and, for a meeting with a video link, another 30 minutes before, whose button is "Entrar na reunião". By email in every office, to the addresses the update emails go to (A32), with the same unsubscribe link; by WhatsApp in offices with `whatsapp_updates` (A47), to the numbers updates go to, as three more templates without "responda SAIR" (`unio_lembrete_reuniao`, `unio_lembrete_video`, and `unio_lembrete_local` for the day's reminder of a meeting with a place). Revised 26 Nov 2026 (Fabio): a meeting with a place names it in the reminder, with "Ver no mapa" to Google Maps searching the place as typed (a WhatsApp button through a short link, a link in the email); the WhatsApp texts as submitted to Meta in whatsapp-updates.md. A reminder is sent once per meeting time (`meetings.reminded_day_for`, `reminded_soon_for`): a meeting moved to another time is reminded again. None for a meeting whose time was set after the reminder was due (the update tells the client), none once it has started, and when both come due together only the later one goes. Behind a page password the video button opens the page, as the calendar link does (section 6). Failures are logged and not retried: a late reminder is no use. "Configurações" in the operator dashboard (A44) gets a section "Avisos" with Unio-wide values, one row in `notice_settings`: the update batches' quiet period and maximum hold (A12's 45 minutes and 2 hours become its defaults; per-office values stay a later addition), the reminder times (morning, evening, minutes before a video meeting), the days before an unanswered WhatsApp question is asked again (A47's 3), and which news goes by WhatsApp (files, stages, project completed, meetings, reminders; all by default): a batch with none of the chosen news sends no WhatsApp message, its email goes as before. Operators change it with their own login, audited. Meta approves only the templates' fixed text: these values change without it. See [whatsapp-updates.md](whatsapp-updates.md) and the [changelog](decision-changelog.md) |
| A49 | Comments on files and stages, by clients and staff | Proposed 10 Nov 2026 (Fabio asked for it; built by Claude for his review). Behind the `comments` feature (A40) until 29 Nov 2026, when Fabio opened it to every office: the feature is gone from the code (as A40 has it). Each stage has a conversation ("Comentários", with its count) and so does each file card, beside its preview; everyone who can open the page sees every comment (a password-protected page after its password, A06; a proposal's page and supplier share links (A37) never). Clients have no accounts: a client signs with a name typed on their first comment and remembered on that device (Fabio: a name only, no email), up to 60 characters. Staff comment as their account's name. A comment is plain text, up to 2000 characters. A device may post a few comments a minute (`attempts`); an archived project takes no new comments. Removing (since 11 Nov 2026, Fabio): an owner removes any comment; a member removes only their own; a client removes their own from the device they posted it on (the page keeps, on that device, a signed receipt of each comment it posted; another device, or cleared site data, can't). Nobody edits a comment. A file's comments are kept by its identity in storage (as `project_events` are, A28) and shown on the card of any of its versions and, for a comparison (A46), of either side, so they follow a document through new versions, renames and moves made on the site; a hidden file or section takes its comments off the page, and a removed stage takes its own. A client's comments email the project's members (A41) or, with none, every staff account of the office, gathered into one email per project once quiet for a few minutes (`comments.staff_notified_at`). A staff comment is an `office_commented` event (A28): it shows in the page's updates panel and goes into the client update email (A32) as "1 comentário do escritório" under its stage. The operator dashboard counts an office's comments, clients' and staff's (A38); PostHog has a client's comment posted or taken back, and staff's posted or removed (A39). Table `comments` (migration 0056). Approvals, attachments, mentions, editing, read/unread state for staff and comments pinned to a spot on an image are later. See section 14 and the [changelog](decision-changelog.md) |
| A50 | Project files move from each office's Google Drive to one Google Cloud Storage bucket Unio owns, office by office | Agreed 9 Dec 2026 (Fabio); schema approved 14 Dec 2026; Google Cloud Storage instead of Cloudflare R2, 14 Dec 2026 (Fabio). Offices couldn't tell whether to work in the site or in Drive, the same drawings sat in two places, and the copies filled their Google storage. One private bucket per environment, in `us-east1` beside Cloud Run, offices kept apart by the tenant ID at the start of each object key (`t/<tenant id>/v/<version id>`, built only by the server); the database is the file list (`file_sections`, `files`, `file_versions`, `file_comparisons`), so renaming, hiding, archiving and moving touch no bytes. Uploads and downloads go between the browser and the bucket: after its usual checks the app starts a resumable upload session or signs a short-lived download link, as its own Cloud Run identity, with no keys to keep; at most 500 MB a file, and an interrupted upload resumes; the app makes thumbnails. Hiding and archiving set a date on the file's row, and nothing is deleted, as today: the app's identity can't delete or overwrite objects, and soft delete keeps anything deleted restorable for 30 days; share links keep the versions picked (A37). Each office has `file_store` (`drive` or `bucket`): it stays on `drive` while the bucket path is built, then switches in one planned evening, after a migration command has copied and checked every file and a page-by-page comparison shows no difference. No double write. Unio never changes or deletes anything already in an office's Drive; for a few days after each switch, a job only operators turn on (`drive_backup`) copies new files and versions into the office's Drive folder as the way back, then stops; it is not a feature offices see. The privacy policy and the terms say Unio stores the files, in Google Cloud, in the same release as the first switch. See section 15 and the [changelog](decision-changelog.md) |

Explicitly deferred: full billing automation, SMS (WhatsApp updates: A47, behind a feature), custom customer
domains (except the first office's existing domain, A23), multiple portal templates, SSO, arbitrary custom CSS/HTML, client
accounts, approvals (comments since A49), complex professional-level pricing
(hosted original-file storage was deferred here until A50), and staff roles beyond owner/member (see section 5).
These are extension points, not parallel pilot projects.

## 3. What to retain and what to replace

The current app is a useful behavior reference, not the architecture to generalize.
It has one global Drive root, office identity, language, timezone and dashboard
password. `ProjectStore` combines Drive traversal, metadata parsing, visibility,
cache management and view models. Office configuration is read from environment
variables, and some branding is hardcoded. Project metadata is parsed from
`_project` and stage text files. The dashboard uses a shared password. Downloads
already stream through Flask. The notification bell is a browser-local recent-file
indicator; it does not provide reliable email notifications.

Retain or selectively adapt:

- The client page layout, timeline, meetings, search, collapsible stages, theme
  toggle and small JavaScript components.
- Portuguese copy and translations, moved into tenant-aware/request-local rendering.
- Parsers as **legacy import tools**, with characterization tests for old inputs.
- Existing fake Drive, editable-folder simulator, generators and local backup flow.
- Small Drive HTTP utilities when their behavior fits the new adapter contract.
- Tests for hidden-file access, previews, stage behavior, mobile layouts and exports.

Replace:

- Global office configuration and in-memory project discovery as the source of truth.
- Shared dashboard passwords and signing keys derived from them.
- Filename matching as authoritative version identity.
- Request-time recursive Drive discovery and process-local background work.
- Bare provider file IDs as the application's only file identity.

Build a separate package such as `backend/` with its own application factory and
entry point. Keep `app.py` available for the legacy site until migration. Reuse
presentation components deliberately; do not maintain two permanently equivalent
products. Transfer the selected UI into the new entry point, establish parity,
then remove legacy runtime code after the rollback period. Old parsers remain
available to imports for as long as supported.

Suggested layout:

```text
backend/
  app.py                 application factory, dependency wiring
  config.py              typed deployment settings; no tenant state in env
  tenancy/               hostname resolution and tenant context
  identity/              staff accounts, sessions, password links
  projects/              project metadata, stages, access policies
  documents/             versions from names, previews
  storage/               provider contract, Google adapter, fake adapter
  connections/           OAuth lifecycle, read identities, capabilities
  sync/                  cursors, reconciliation and change normalization
  notifications/         subscriptions, batching, delivery adapters
  jobs/                  leases, retries, durable work and outbox
  branding/              validated themes and assets
  web/                   FastAPI routers, forms, Pydantic request/response models
  db/                    models and repository implementations
migrations/              reviewed Alembic migrations
frontend/             React + TypeScript: staff administration and the client page (A20), built by Vite
  src/                   screens, components, API client generated from OpenAPI
  package.json           own lockfile; Node is used to build, never at runtime
```

`backend/` serves both audiences: the client project pages (the page's shell with
its preview tags, and a public JSON API that returns only what the page may show)
and the JSON API the staff app uses, over one shared set of services, so there is
a single copy of rules such as "who may see this file". `frontend/` holds the
source of both React apps (painel and client page) and never runs as a server.

Modules call explicit services; templates do not call Google or construct SQL.
A service takes tenant context and dependencies explicitly. A background job
constructs that context from its stored tenant, never from ambient HTTP state.
Use ordinary Python classes/functions, not a generic plugin or event framework.

FastAPI dependencies provide explicit tenant, staff and service context to route
handlers; services still enforce authorization and database constraints. Pydantic
validates input and controls response fields. Keep input/output schemas separate
from SQLAlchemy persistence models, especially for credentials, password hashes
and internal IDs. Alembic still manages database schema changes. OpenAPI provides
the API contract for the staff app (A20): generate its TypeScript types from the
schema in CI, so a backend change that breaks the staff app fails the build
instead of failing in a browser. The client page uses the same generated types.

Use asynchronous HTTP calls for Drive streaming and an async SQLAlchemy/psycopg
database path in the new request handlers. Initialize reusable clients/pools
through application lifespan and close them on shutdown. Do not call blocking
legacy `requests` helpers directly inside async handlers; adapt or isolate them
during migration. CPU-heavy preview work belongs in bounded worker jobs. FastAPI
background tasks are not the durable provisioning or notification queue.

Port Flask-specific template helpers, redirects, session handling and CSRF
protection explicitly. FastAPI does not supply the application's complete browser
authentication/access policy just by declaring API models. Retain tests for both
server-rendered pages and JSON routes as these integrations change.

Staff app boundaries (A20): it talks only to the JSON API, never to Google or the
database directly, and holds no credentials in browser storage. Authentication is
the same host-only session cookie as the rest of the site; the app reads a CSRF
token from the session and sends it on every state-changing request. The current
prototype's painel (Jinja templates plus small modal scripts) is the behavioral
reference for its first screens.

## 4. Deployment shape and data flow

**POC simplification under discussion:** following the cost review, first evaluate
one web deployment with an authenticated maintenance endpoint called every 10
minutes (A09; Cloud Scheduler charges per job, not per run, and Cloud SQL is
always on, so a shorter interval costs nothing extra). The
worker below is a logical function and need not be a separate deployed service.
The fuller queue and wildcard load-balancer design remains an alternative, not
a prerequisite for the POC. Offices get subdomains behind a load balancer (A21,
below); slower refresh timing still needs agreement.
The cost comparison records those tradeoffs explicitly.

```mermaid
flowchart LR
  Client[Client or office browser] --> Web[FastAPI web application]
  Web --> DB[(PostgreSQL)]
  Web -->|authorize and stream| Read[Office-scoped Drive reader]
  Web -->|authorized uploads| Write[Office OAuth writer]
  Read --> Drive[Office-owned Google Drive]
  Write --> Drive
  Scheduler[Authenticated scheduler] --> Worker[Worker: sync, provision, notify]
  Worker --> DB
  Worker --> Read
  Worker --> Write
  Worker --> Mail[Email adapter]
```

Use one deployable codebase with web and maintenance handlers. The diagram shows
the logical recurring-work path, not a settled choice of queue technology.
Workers process bounded durable work, checkpoint long tasks, and exit before
their request deadline. Never start untracked in-process tasks and assume Cloud
Run will keep them alive.

### One origin per office: pages, staff app and API (A20)

Each office is served by the one FastAPI service, from one origin. The product
domain is `myunio.app` (A33). With office subdomains (A21) the layout is:

```text
{office}.{product-domain}/{slug}             client pages: React, shell and preview tags from the server (A20, A22)
{office}.{product-domain}/painel/...         staff app: React, static files
{office}.{product-domain}/api/...            JSON API used by the staff app
auth.{product-domain}/...                    shared Google login (section 5)
```

Because pages, staff app and API share an origin, the session cookie works
without CORS, cross-site cookies or tokens in browser storage. State-changing
API calls carry a CSRF token (section 17).

How the staff app is served:

1. `vite build` produces one `index.html` plus JavaScript/CSS files whose names
   contain a content hash.
2. FastAPI serves those files under `/painel`. Any other `/painel/...` path
   returns `index.html` and the app's router shows the screen. Unknown `/api/...`
   paths still return JSON 404s, never the app shell.
3. Hashed files are cached for a year (`immutable`); `index.html` is never cached,
   so a deploy reaches staff on their next navigation.
4. Content Security Policy for the staff app: scripts and styles from `self` only.

The image is built in two stages, so Node exists only at build time:

```dockerfile
FROM node:22-slim AS frontend            # supported Node LTS; pin exact version
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ .
RUN npm run build                        # → /frontend/dist

FROM python:3.13-slim                    # production Python target
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY backend/ backend/
COPY --from=frontend /frontend/dist backend/static/frontend
CMD ["sh", "-c", "uvicorn backend.app:create_app --factory --host 0.0.0.0 --port $PORT"]
```

Client pages, API and staff app always ship together in one revision, and a Cloud
Run rollback reverts all three at once. That does **not** keep an already-open
browser tab in step (A30): it keeps running the previous build's JavaScript, calls
the new API, and may request lazily loaded files the new revision no longer has.
So: built assets have fingerprinted names (Vite's default) and are cached for a
long time, while the app shell is never cached; every API response carries the
build ID; when the staff app sees a newer build, or fails to load one of its own
files, it offers "Nova versão disponível — recarregar" without discarding unsaved
edits; and API changes stay compatible with the previous release (add fields,
do not repurpose or remove them in the same release). Keeping the previous
build's assets available for a few days is a later option if reloads annoy. `gcloud run deploy --source` builds from
a root `Dockerfile` when one exists. **Adding that file therefore changes how the
current Flask site deploys**: introduce it with the new entry point at cutover,
or keep it outside the source-deploy path until then (section 19).

Local development: Vite's dev server serves the staff app with hot reload and
proxies `/api` to the local FastAPI process. The release check builds the bundle
and serves it through FastAPI, as production does. Only staff app work needs Node
locally; client pages and backend work do not.

### Office address: office subdomains behind a load balancer (A21)

Offices are served at `{office}.myunio.app`, behind a load balancer in front of
Cloud Run (A21, decided 17 Oct 2026). The comparison below is the analysis that
decided it; option B is not an available design.

| | A: office subdomains | B: one domain, office paths |
| --- | --- | --- |
| Example client link | `alinea.{product-domain}/casa-jardim` | `{product-domain}/alinea/casa-jardim` |
| Front door | Global external Application Load Balancer with serverless backend, wildcard DNS and Certificate Manager certificate (DNS authorization). Restrict direct Cloud Run ingress | See "B front doors" below; each has a caveat |
| Fixed cost | ~$18.25/month forwarding rule plus data processing, before traffic | None for the front door itself |
| Tenant resolution | From hostname (`tenant_domains`, section 5) | From the first path segment; every route, link builder and test carries it |
| Browser isolation between offices | Each office is its own origin: cookies, storage and any script bug stay inside one office | All offices share one origin. Cookies need tenant-bound sessions; browser storage is shared; a script bug could affect every office |
| Staff login | Shared `auth.` callback plus single-use handoff to the office host (section 5) | One callback on the one domain; simpler |
| Product feel | Each office has "its own" address; custom domains later fit naturally | Reads as a shared platform; custom domains later still need a load balancer |
| Later change | — | B → A needs permanent redirects for every shared link |

B front doors, as documented by Google
([Cloud Run domain options](https://docs.cloud.google.com/run/docs/mapping-custom-domains)):

- **Cloud Run domain mapping:** no extra charge, but Preview, "not recommended
  for production services" because of latency, limited to some regions (including
  `us-east1`), no wildcard certificates, and maps a hostname to the service root.
- **Firebase Hosting rewrite to Cloud Run:** low cost and GA, but every request
  is cut at **60 seconds**, so long file streams (A11) and slow uploads fail with
  504. Only a cookie named `__session` reaches the app, and it becomes part of the
  CDN cache key. It also needs the Blaze plan.
  ([Hosting serverless limits](https://firebase.google.com/docs/hosting/serverless-overview),
  [cookie handling](https://firebase.google.com/docs/hosting/manage-cache))
- **Default `run.app` URL with office paths:** free and GA, but a Google-branded
  address; acceptable only for an internal POC that shares no client links.

**Decided 17 Oct 2026: A** (Fabio), as recommended: every B front door either is
not production-ready or breaks large file delivery, and B's main saving is about
$18/month, covered by credits for the first three months. The balancer is built
before the second office's first client link; until then the one office is served
through Cloud Run domain mappings (`alineaarquitetos.com`, and `myunio.app` for
Unio's own pages). Staging stays on a domain mapping (`staging.myunio.app`).

The balancer's certificate map must cover every hostname moved behind it, each
authorized in Certificate Manager (DNS authorization) before its DNS changes: a
wildcard covers only first-level subdomains, not the apex or another domain. So:
`*.myunio.app` and `myunio.app` (one certificate), and `alineaarquitetos.com` and
`www.alineaarquitetos.com` (another, or one per office domain as custom domains
arrive). `.app` is HSTS-preloaded, so a gap on `myunio.app` would lock browsers out
rather than warn.

### Scheduling and queue technology: proposal under discussion

The original minute-by-minute scheduler plus PostgreSQL queue was a recommendation,
not an agreed product decision. Separate three responsibilities: a scheduler
decides when recurring work is due, a queue preserves pending work, and a worker
executes it. FastAPI itself does not replace any of these durable responsibilities.

| Option | Technology | Benefit | Main tradeoff |
| --- | --- | --- | --- |
| E: revised POC proposal | One Cloud Scheduler job (every 10 minutes) or local cron → authenticated endpoint in the web service | One deployment; no broker/managed task queue | Slower Drive discovery; bounded work shares web resources; retain retryable state and overlap protection |
| A: original proposal | Cloud Scheduler → Cloud Run worker → PostgreSQL jobs | Few services; portable; easy to exercise against local PostgreSQL | We implement leases, retries, recovery and dispatch; minute polling keeps the DB awake and adds dispatch latency |
| B: managed queue alternative | Cloud Tasks → Cloud Run worker, with Cloud Scheduler for recurring checks/recovery | Managed delivery retries, delayed tasks and dispatch limits; enqueue work promptly | Provider-specific adapter and cloud integration tests; SQL idempotency/outbox still required |
| C: established Python queue | Celery with Redis/RabbitMQ, dedicated workers and Beat for recurrence | Mature Python task ecosystem; useful for substantial continuous work | Additional broker and always-running processes to operate and fund |
| D: dedicated scheduler/worker process | APScheduler or cron plus durable PostgreSQL jobs on an always-on host | Reasonable for a small VM deployment | Own process supervision, availability and coordination; does not fit a scale-to-zero web process |

[Cloud Tasks behavior](https://docs.cloud.google.com/tasks/docs/dual-overview),
[Celery](https://docs.celeryq.dev/en/stable/getting-started/introduction.html),
[APScheduler](https://apscheduler.readthedocs.io/en/master/userguide.html).

Evaluate **E first for the POC**, subject to confirming freshness and domain
tradeoffs. Keep cursors, pending batches, provisioning progress and operation IDs
in SQL; prevent overlapping execution and safely resume partial work. No general
queue framework is necessary. Process within the HTTP request and a bounded
deadline; report unfinished work for a subsequent/manual retry. Verify the
scheduler's identity and allowed caller in the endpoint itself, since the web
service also allows public requests. **Prefer Cloud Scheduler when a free job is
available in the billing account; retain local cron as an alternative.** This
scheduling preference does not require Cloud Tasks or a separate worker service.
Use one shared job for all offices. Before setup, confirm the account-wide free
allowance rather than assuming each project receives its own. Local cron calls
the same protected endpoint with an authorized credential outside the repository,
but processing pauses while its host is asleep or disconnected. Enable only one
timer; both options still incur the same endpoint/database work. See the
[cost comparison](infrastructure-cost-comparison.md) for timer pricing and limits.
Record a last-success time so failures are visible. Check database free-tier
limits and restore needs before selecting a paid plan.

If background volume or latency later warrants a queue, **B is the preferred
Google Cloud alternative**, subject to review. In that alternative use
Cloud Tasks for provisioning steps, synchronization and delayed email delivery;
use a small number of shared scheduler jobs for recurring Drive checks, watch
renewal, reconciliation and recovery. Do not create a scheduler resource per
office/project. Queue payloads contain internal IDs, never documents or tokens.
Tasks have at-least-once delivery and no exact execution-time guarantee: show
provisioning progress and interpret an email deadline as earliest eligibility.

Commit business state and an outbox event in one SQL transaction, then attempt
dispatch after commit. A scheduled rescue pass retries undispatched events;
otherwise a crash between database commit and enqueue could lose work. Keep
application-level job state, deduplication, stale-connection rejection and
reconciliation of uncertain external side effects. Cloud Tasks owns transport
retry timing; avoid an independent SQL retry loop scheduling duplicate attempts.
Persist failure/attention state before acknowledging terminal failures, and
detect stale work if the managed queue exhausts retries.

Under A, begin with one scheduler invocation per minute and a roughly 45-second
work budget. Under B, bounded handlers run on task delivery; recurring Drive
polling remains approximately every two minutes initially. A less frequent rescue
scan can be tuned separately. Neither option lets the database sleep while we
continue frequent Drive polling. Do not claim savings from event-driven delivery
until the polling behavior actually changes.

Local tests run the same handlers using a controllable clock and an isolated
queue adapter; exercise duplicate delivery, retries and crashes after commit.
Real-cloud acceptance separately verifies IAM, delivery deadlines and retry
behavior. A local fake cannot prove the provider's configuration. Choose E, A or B
before implementing dispatch; do not build multiple production queue systems.
The [infrastructure cost comparison](infrastructure-cost-comparison.md) records
cost assumptions and free allowances for this decision.

If a separate worker is introduced, use the same immutable image for both entry
points. Maintenance must reject unauthorized calls, whether its HTTP route is
on the public web service or a separate worker. Runtime credentials have only the access needed
for its jobs. Preview processing has explicit byte/time limits so a large file
cannot monopolize synchronization or email.

Cloud Run is a proposed continuation of current hosting. Managed PostgreSQL avoids
making database maintenance a nights-and-weekends responsibility. The provider is
Cloud SQL for PostgreSQL (A16): one small instance in us-east1, next to the Cloud
Run services, with a separate database and database user each for staging and
production. The app connects through Cloud Run's Cloud SQL connector with IAM
database login, so no database password is stored. Confirm the instance price,
backup retention (daily, 7 days by default), point-in-time recovery and
connection limits when creating it, and prove a restore before it holds an
office's only project metadata. The smallest shared-core machines have no uptime
SLA and few connections: keep pools small and upgrade when the pilot grows.
Region and jurisdiction commitments remain an explicit choice; measure latency
from Brazil. A shared-core instance is always on, so frequent polling does not
change its cost the way it would for a serverless database. Later wake-up optimization is possible without
changing the durable-job model.

For the fuller Cloud Run office-subdomain design, use a global external Application Load Balancer
with a serverless backend, wildcard DNS and a Certificate Manager certificate
issued through DNS authorization. Route office hosts to the same application;
do not create a deployment per office. Cloud Run's built-in domain mapping does
not support wildcard certificates. Restrict the web service's direct ingress so
the intended front door cannot be bypassed, while keeping the worker separately
authenticated. Staging uses its own hostname/certificate coverage and services;
`*.product.com` alone does not cover `office.beta.product.com`.
[Cloud Run domain options](https://docs.cloud.google.com/run/docs/mapping-custom-domains),
[DNS-authorized certificates](https://docs.cloud.google.com/certificate-manager/docs/deploy-google-managed-dns-auth).
Quote load-balancer, certificate and transfer costs before approving infrastructure;
one forwarding-rule price is not the total hosting bill.

To avoid that fixed load-balancer cost in the POC, explicitly choose another
domain path first. A temporary `run.app` URL with tenant paths changes the agreed
URL requirement; individual subdomain mappings preserve it but are Preview and
not recommended by Google for production. Neither is approved by this proposal.
The cost comparison distinguishes a near-free constrained POC from the fuller
wildcard deployment; do not describe ~$65/month as the unavoidable pilot minimum.

Start with small connection pools and capped instances. Calculate maximum DB
connections as the sum of every process's pool across every possible instance,
plus maintenance headroom. Request-scoped sessions close promptly; no SQL
transaction or connection remains open while streaming a large file. A database
outage should yield a recoverable application error, not bypass authorization.

### FastAPI deployment and free-tier implications

The existing repository uses Cloud Run source deployment with Python 3.13 and a
Gunicorn `Procfile`. Google also documents a direct FastAPI source-deployment
workflow; Flask is not a requirement for this hosting path.
[Cloud Run FastAPI quickstart](https://docs.cloud.google.com/run/docs/quickstarts/build-and-deploy/deploy-python-fastapi-service)

For the new backend, explicitly replace the legacy WSGI startup command with an
ASGI server. Proposed command, once `backend.app:create_app` exists:

```sh
uvicorn backend.app:create_app --factory --host 0.0.0.0 --port "$PORT"
```

Declare and pin the server dependency. Start with one server process per
container and tune Cloud Run concurrency/max instances and database pools from
measurements. Keep the legacy `Procfile` unchanged until the new entry point is
implemented and release-ready. With the staff app (A20) the new service builds
from the two-stage Dockerfile above rather than buildpacks; the same caveat
applies: a root `Dockerfile` takes over source deploys of the legacy site. Maintain streaming rather than buffering file
responses; test large transfers, timeout and client-disconnect behavior through
the actual deployment path before migration.

Cloud Run free-tier eligibility depends on resource usage and billing settings,
not Flask versus FastAPI. Prefer request-based billing and zero minimum web
instances initially, accepting cold starts. There is no framework surcharge or
need for an always-running server just because FastAPI uses async. CPU/memory
use can differ, so equal application traffic does not guarantee equal cost.
Build/image storage and outbound transfer have separate charging rules. The
database, wildcard-domain infrastructure and scheduled work need their own budget.
[Cloud Run pricing](https://cloud.google.com/run/pricing)

No promise that the complete multi-tenant product stays free follows from keeping
the web service within its allowance. The framework switch itself does not
require abandoning Cloud Run, purchasing a higher hosting tier or introducing a
separate frontend deployment; neither does the React staff app (A20), which is
static files inside the same image. These are planning decisions only; no live billing
settings, deployment configuration or cloud resources were changed for this update.

## 5. Tenant routing and staff identity

Offices are served on their own subdomains (A21, option A).

Resolve the normalized hostname against a `tenant_domains` table. Accept only
configured product suffixes or explicitly verified custom domains. Reject unknown
hosts; never fall back to the first office. Handle casing, ports, trailing dots
and invalid labels deliberately. Reserve names such as `www`, `auth`, `admin`,
`api`, `beta`, `support` and `mail`. Keep office URL slugs stable and unique.

Behind a proxy, trust forwarded headers only from the actual trusted proxy path.
Do not derive OAuth callbacks or password-reset links from an arbitrary Host
header. Construct external links from stored canonical domains.

Recommended staff login: Google OpenID Connect, separate from Drive connection
consent. Someone may administer a portal without being the Google account that
owns its files. Identify users by verified provider subject, not mutable display
names. Invitations bind a verified email to an office's account; never grant
access merely because a user's email has the office's domain.

**Several staff per office, with roles: foundations now, features later.** From
the first version, an office has any number of staff accounts (`users`, each
belonging to one office, with a role), every staff action goes through one central
permission check, and audit events record who acted. A person working for two
offices has an account in each (decided 14 Oct 2026, see the changelog); a shared
identity across offices (users plus memberships) is a later migration if a real
need appears. Each person has their own login; there
is no shared office password. Owners invite more staff from the painel (A36, 20
Oct 2026): by a personal invite, or a shared office link whose joiners choose a
password at once and confirm their email with an emailed code before the account
works (revised 25 Oct 2026). For a new office's first owner, a deployment
operator runs `make owner-link TENANT=…`: no name or email is needed in advance.
The link lasts 7 days by default (`--days` on the command can change this), stores
only a token hash, and is consumed in the same transaction that creates the
owner account, so concurrent attempts cannot create two owners from one link.
The recipient chooses their name, email and password and confirms the email
with the same code before the account works. These owner links are independent
of the painel's 24-hour shared member link; the team page neither reports nor
revokes them.

Deliberately deferred as an add-on
for larger offices: role-management screens, finer roles (for
example editing projects without access to office settings or the Drive
connection, or read-only staff), and per-project permissions. Do not build these
early; when they come, they extend the permission check and the role values
rather than changing the login or the data model.

Use a maintained OAuth/OIDC library, such as Authlib, with state, nonce, PKCE and
strict callback validation. Centralize Google callbacks on an auth subdomain so
each new office does not require another registered redirect URI. Complete login
on the target office through a short-lived, single-use handoff code. Bind that
code to the initiating tenant and browser flow, store only its hash, and reject
replay, wrong-host and mismatched-browser redemption. Preserve the initiating
browser proof in a host-only cookie. Exact protocol handling gets its own tests
and security review; do not improvise a cross-subdomain token in localStorage.

**Built (26 Oct 2026): "Entrar com Google" on the painel's sign-in page**
(`backend/web/google_signin.py`, sharing `backend/operators/google_signin.py`
with the operator dashboard). The callback is on Unio's own address (the one
`GOOGLE_SIGNIN_REDIRECT_URI`, `…/api/auth/google/callback`, the same as the
operator dashboard's); it forwards the return to the office address named in
the signed `state`, only if that address is registered to that office. The
hand-off is Google's own authorization code rather than one the app mints: it
is single use and short lived, and redeemable only with the PKCE verifier kept,
with the state and nonce, in a signed cookie for the office's address alone, so
replay, another office's address and another browser are refused as this
section asks, with nothing of ours to store. Google signs in an existing
account of that office by its verified email (and confirms it, under the same
per-account lock as codes and links), never creates one, and doesn't accept a
pending invite (its link does, first); passwords keep working. Google proves
the address, not who signed up with it (anyone holding the shared link can type
a colleague's, A36): a sign-up still unconfirmed (`users.unconfirmed_signup`,
set by the signup links, cleared by the first confirmation of any kind) that
Google confirms has every session ended and its password made unusable, in the
same transaction, so only the address's owner is left signed in; a password is
set again through "Esqueceu a senha?". A password sign-in being checked
meanwhile gets no session: before making one it reads the account again under
its row lock, which Google's confirmation and a new password take first. An account confirming a changed email
("Minha conta") was the person's before, so Google only confirms it. (The emailed confirmation link stays as A36 has it: it
reaches only the address, and its email says to ignore it if the person didn't
sign up.) Code exchanges are rate-limited per device (5 failures in 15 minutes,
as passwords), for offices and operators alike; a failure's support code comes
back with the redirect. Sign-up and owner links don't offer Google yet.

Staff roles for the pilot:

| Actor | Read public project | Administer project/files | Invite staff / Drive connection / office settings |
| --- | --- | --- | --- |
| Anonymous visitor | Yes, or project password challenge | No | No |
| Office member | Yes, including password-protected projects through staff access | Yes within their office | No |
| Office owner | Yes | Yes | Yes |
| Platform operator | No automatic customer-content browsing | Explicit audited support action only | Operational tools with audit |

Keep roles small. Store an optional responsible professional and later project
assignments without making every office adopt a complex permission hierarchy.
Project members (A41) are those assignments: they organize the painel and name
the responsible on the client page, but grant or remove no access.
Owner transfer must leave at least one owner. A revoked membership invalidates
sessions or is rechecked on each administrative request.

Use random secret signing material independent of user passwords; server-side
sessions with rotation on login, secure/HttpOnly/SameSite cookies in production,
and **no parent-domain cookie** shared by every office. Staff mutations use CSRF
protection. Password attempts, login handoffs and invitations are rate-limited
(staff sign-in, built 10 Nov 2026: 5 wrong passwords for one address from one
device in 15 minutes, then 15 minutes' wait, as client pages; the slow password
hashing never runs while a database connection is held).
Local test mode uses an explicit fake identity provider and is refused in
production configuration; it must never become a hidden production bypass.

## 6. Public projects and optional passwords

Choose `access_mode = public | password`. Public means a person with the URL can
view and share the page without signing in. Default to unlisted pages with
`noindex`, no public office-wide project directory and no referrer leakage.
These reduce accidental discovery; they are not access control. Explain this
plainly when an office chooses public access. A publicly accessible project need
not make the underlying Drive folder publicly shared.

Route (A22): `https://{office address}/{project-slug}`, as the current site does.
Slugs are unique per office, readable and stable once a link is shared; renaming
a project does not change its slug. Reserved paths (`painel`, `api`, `static`,
`healthz`-style names) cannot be slugs. A slug is guessable by design: public
mode is not a secrecy promise, and projects that need privacy use a password.
Office staff can change a slug deliberately; the old one keeps redirecting so
links already sent to clients do not break. **A slug, once used, stays reserved
for its project (A29):** current and old slugs live in one table (`project_slugs`,
exactly one current per project) and share one namespace per office, so another project can never take an old slug
and receive a client's old link. This holds after a project is deleted too:
projects are soft-deleted and keep their slugs, so an old link answers "not
found" (the same as an unknown address or a draft, so none can be told apart)
instead of showing someone else's project.

For password mode, office staff set/reset the password through the panel (the
"Projeto" dialog; at least 6 characters). A device stays unlocked for 90 days;
five wrong passwords from one device make it wait 15 minutes (kept in memory
per instance, proportional to a shared link's password). As built in 2.4, the
grant is a signed cookie per project carrying its `access_version`. This
interprets “clients can add a password” as the office/customer controlling the
setting; anonymous project viewers cannot change access policy. Store an
adaptive password hash, never recoverable plaintext. A successful challenge
creates a session grant scoped to `(tenant, project, access_version)`. Password
changes and policy changes increment that version. Apply the same policy to the
page, file bytes, thumbnails, revisions, search, calendar exports and API calls.

A tenant ID and project ID on the request are never sufficient authorization.
The resolved host, session membership/access grant, database row, folder boundary
and provider connection must agree. Return a non-disclosing not-found response
for wrong-tenant resources. Cache keys include tenant, project and revision;
private/protected responses cannot enter a shared public cache. On access-mode
changes, invalidate authorization caches and purge generated preview access.
Use no-store for password challenges and protected content where browser caching
would defeat the office's intended change in access.

An office can choose public access while another chooses passwords. Email
subscriptions do not grant administrative or password-protected access. Do not
send the password alongside every notification. A future client-account mode
can extend `access_mode`; it is not required to ship the first pilot.

## 7. Data model and database boundaries

Use UUID identifiers, UTC timestamps, explicit state values, and soft deletion
where recovery/audit requires it. Render dates in each office's IANA timezone.
Use relational fields for core relationships; JSONB is appropriate for bounded
custom project details and provider-specific metadata, not for all business data.

The tables as built (checked against `backend/*/models.py` on 10 Nov 2026; the
migrations are the exact schema):

| Table | Main fields / purpose |
| --- | --- |
| `tenants` | ID, display name, slug, locale, timezone, status (active/suspended), features switched on for the office (A40) |
| `tenant_domains` | hostname unique, tenant ID, whether it is the office's primary address (one each); the others redirect to it (A23) |
| `users` | tenant, email (unique per tenant), display name, role (owner/member), password hash (none for Google-only accounts), when the email was confirmed (A36), whether it is an unconfirmed sign-up (made through a signup link and not confirmed since, A36), when the guided tour was seen, whether it is Unio's support account (A43) |
| `password_links` | tenant, user (same tenant), kind (invite, reset, email confirmation, support entry, A43), token hash, a code's hash and its tries, expiry, used time; one-time links for people to choose their own password (step 1.5b). Reset links also come from "Esqueceu a senha?" on the sign-in screen (18 Oct 2026): emailed from the office's address, built on its stored domain, with the same answer whether or not the account exists, at most one email every 2 minutes per account and 5 requests per device in 15 minutes |
| `sessions` | tenant, user (same tenant), token hash, CSRF token, last seen, expiry, revoked |
| `join_links` | tenant, who made it, role, token hash, single use, expiry, used and revoked times: the painel's shared member link and a command's one-time owner link (A36) |
| `storage_connections` | tenant (one each), kind (Google Drive, or a local folder in development only), root folder ID, the reader identity, the connected account's email, the writer's token (encrypted), separate reader and writer status, who connected it, last check (section 9) |
| `office_profiles` | tenant (one each), display name, contact email, logos (the logo, one for dark mode, and a PNG of an SVG logo for emails, A32) and the `_marca` folder holding them, address, city, phone, WhatsApp, signatory and proposal texts (A42) |
| `projects` | tenant, title, client name (≤ 30 characters entered from 18 Oct 2026; the database allows 48), cover (file, type and its `_capa` folder), status (`active` from creation, or `proposal` when created as one (A42), `completed`, `archived`; `draft` unused for now, A35; see section 10), slugs in `project_slugs`, the project folder ID, a one-time creation key (A07), description, project type (a row of `project_types`, A27, or "Outro" named per project), access mode/password hash/version, the status it was archived from, when its proposal was archived in the Propostas tab (A42), current stage (unused from 23 Oct 2026: stages complete on their own, see section 10), when its files were last scanned, last client-visible activity time (A28), row version, soft-deletion time |
| `project_slugs` | tenant, project, slug, is current, created; every address a project has had, exactly one current. Unique per tenant across current and old, so a used slug stays with its project (A29); old ones redirect. Reserved paths (`painel`, `api`, …) refused |
| `project_types` | key, order, label per language, whether hidden. Built-in rows from a migration (A26); operators edit them and add rows (A44) |
| `detail_types` | key, value type (text/area/date), order, label per language. Built-in rows from a migration; offices' own later (A27) |
| `stage_definitions` | key, order, title and a general description, each per language, whether hidden. The 15 built-in stages, from migrations (A27); operators edit them and add rows (A44) |
| `project_type_stages` | project type, stage; the stages a type lists, whether each is ticked at creation (`usual`) and the type's own description of each, per language (A27) |
| `project_details` | tenant, project, detail type (foreign key to `detail_types` by key and value type, so the database knows the value's type), order, the value in the column of its type (text, number in m², date). Pilot: built-in detail types only (A27) |
| `project_stages` | tenant, project, stable stage key, **either** a built-in stage key (title and explanations translated) **or** office-written title and explanations, order, completed time (A30), notes and when they last changed, bound folder ID |
| `project_members` | tenant, project, staff member: who works on it, named on the page as "Responsável" (A41) |
| `meetings` | tenant, project, title (≤ 40), start/end (end after start; shown in the office's time zone), location (≤ 60), link (`http`/`https` only); several per project: the client page shows the next one by date, so a past meeting stops showing on its own (agreed 15 Oct 2026) |
| `project_recipients` | tenant, project, email (unique per project), state (subscribed, or unsubscribed for good from the email's link, section 14) |
| `project_files_seen` | tenant, project, storage file ID, first seen: the files the scan has noticed, so each is news once (A10) |
| `project_events` | tenant, project, kind (file published, stage completed, stage reopened, stage advanced (before 23 Oct 2026), project completed, meeting scheduled/changed/cleared, note changed), stage position and ID, storage file ID, the title as it was then, when it happened, the email batch it went into. Client-visible activity (A28): feeds the project's last-activity time and email batching; every kind but "note changed" can start an email (A32) |
| `share_links` | tenant, project, token hash (unique) and the token encrypted (for staff to copy it), "Para quem?" label (≤ 60), optional password hash, who made it (a staff member, or none: the client), expiry, turned off, when its files were last updated, download count and last download, bytes served today (A37) |
| `share_link_files` | tenant, link, the file's storage identity, order: the exact versions it serves (A37) |
| `proposals` | tenant, project, version (from 1, unique per project), content (JSON: what staff filled in, checked when saved), who saved it, when: each saved version of a project's proposal, only ever added (A42) |
| `proposal_service_presets` | tenant, order, title (≤ 80), description (≤ 1000): the services the office offers, as new proposals list them (A42) |
| `portfolios` | tenant (one each), published, format (gallery, mosaic), opening text (≤ 1000), social profiles ({network: address}), the `_portfolio` folder holding the photos (A45) |
| `portfolio_sections` | tenant, order, a site project type's key or the office's own name (≤ 40), the slug in the page's address (unique in the office): a section of the painel's Portfólio tab and an item of the public page's menu (A45) |
| `portfolio_entries` | tenant, order, section (optional), title (≤ 80, optional), place (≤ 80), year, description (≤ 2000), photo credits (≤ 120), the project it was drawn from (optional, staff only): each piece the portfolio shows, a photo on its own or a project of several (A45) |
| `portfolio_details` | tenant, work, order, a built-in detail's key and value type (as `project_details`, never the client) or the office's own label (≤ 40, text only), the value in the column of its type: each line of a work's sheet (A45) |
| `portfolio_photos` | tenant, work, order (the first is the cover), file in the office's storage, image type, pixel size when known, the photo it is compared with and the labels (A46): copies, independent of the project's files (A45) |
| `portfolio_videos` | tenant, work, order, video file in the office's storage, video type (MP4, WebM), poster image, its type and pixel size (A45) |
| `notification_batches` | tenant, project, state (open, sending, sent, dropped), first and last change, when it closed: one email's worth of a project's changes (A12) |
| `notification_deliveries` | tenant, batch, email, status (pending, sent, failed), provider ID, attempts; one per address, so a retry never sends twice |
| `maintenance_runs` | one row for the service: when the maintenance pass last ran and last finished, and its report (section 21) |
| `office_signup_links` | who made it, token hash, expiry, used time, the office it created: an operator's one-time link to create an office (A38); no tenant |
| `operator_audit_events` | operator, action, target office and its slug, request ID, time: every operator action (A38, A44); no tenant |

Planned here earlier and **never built**: `folder_bindings` and `storage_items`
(files are listed live from storage and nothing about them is stored but what
`project_files_seen` needs, A10, A25), `operations` / `operation_steps`, `jobs`,
`outbox` and `sync_cursors` (creation is all-or-nothing within the request, A07,
and the maintenance pass does the background work, A09), a tenant-wide
`audit_events` (only operators' actions are logged, `operator_audit_events`) and
`theme_settings` (the office's logos live in `office_profiles`).

Planned for the move to Unio's bucket (A50) and not built yet: `file_sections`, `files`,
`file_versions` and `file_comparisons`, two office columns (`file_store`,
`drive_backup`), and file references as foreign keys beside today's Drive IDs.
The approved schema is in section 15.

Tenant-owned rows have non-null `tenant_id`. Use composite unique keys and
foreign keys such as `(tenant_id, project_id)` so a programming mistake cannot
attach office A's document to office B's project. Every query path requires a
tenant; code review rejects generic `get_project(id)` outside explicitly global
operations. Uniqueness includes tenant where appropriate and provider connection
for file identity. Provider IDs and filenames are not global product primary keys.
Also constrain a document's current revision to belong to that same document,
not merely the same tenant. Prevent different offices from registering identical
or overlapping Drive roots by default; any intentional shared-source arrangement
would need a separately designed ownership/publication contract.

Add PostgreSQL row-level security as a second defense on customer tables. The
runtime role is neither table owner nor a bypass role. Set tenant context locally
inside each transaction and reset it automatically at transaction end. Missing
context denies access. Migration and tightly controlled global scheduling roles
are separate from request roles. Test policies through the **runtime role**, not
only an owner connection. PostgreSQL owners/bypass roles otherwise defeat the
intended test. [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)

**Enums, reference tables and office content (A26).** If the code acts on a
value (status, access mode, role, a detail's value type), it is a Python
`StrEnum` stored as text with a CHECK built from the enum (PostgreSQL enum types
are hard to change). If the app only displays it (project types, detail types,
built-in stages and their descriptions, each type's usual stages), it is content: a row in
a reference table with its texts per language, referenced by foreign key, so the
database describes its own data and offices' own rows can join later. The code
keeps enums naming the built-in rows, and a test keeps enums and rows in step on a
database built from the migrations. Since A44 (3 Nov 2026) operators edit the
types and stages, their order and texts, and add rows that no enum names; the code
refers by enum only to rows it acts on ("Outro").
Office-written content is plain text shown as typed. Where a row can be either,
it holds exactly one of the two (a built-in key or custom text), enforced by a
CHECK.

Use optimistic row versions for simultaneous form edits: a stale update returns
a conflict with the latest values instead of silently replacing someone else's
work. External Google calls happen outside database transactions. Database
constraints, unique request keys and row locks protect concurrency; retries must
not depend on a single worker instance.

## 8. Source-of-truth and synchronization rules

| Data | Authority | Behavior when edited elsewhere |
| --- | --- | --- |
| Project title/client/status/meeting/stages/custom fields | PostgreSQL | Drive `_project` files are imported once, then ignored for product metadata |
| File bytes, physical filename/folder placement, trash | Google Drive, until the office moves to Unio's bucket (A50); then the file tables and the bucket | On Drive: the client page reads it live (A10) and works out versions from the names (A25); the sync records changes as events. On the bucket: only the site changes files, and the site never reads the Drive folder again (for a few days after the switch it gets copies of new files) |
| Client visibility | Deliverables boundary plus DB project/access state | Moving out of the boundary removes portal availability |
| Recipients, email preferences, delivery results | PostgreSQL | Drive has no authority over them |
| Office appearance and users | PostgreSQL | Never read another office's environment/global cache |

The database is an authoritative store for some data and a rebuildable index for
other data. Distinguish those roles explicitly. A “rebuild index” must not delete
project descriptions, password hashes, recipient lists or version grouping.

Binding by Drive IDs survives renames. Renaming a stage folder does not
implicitly change the official stage title/order; show its updated physical name
in the file manager and let staff update the portal title deliberately. A deleted
and recreated folder has a new identity; flag the broken binding and offer an
explicit rebind, rather than guessing from its name. Moving a file between stages
updates placement; moving it to another project requires reassessing publication
and document grouping, never merely changing the parent foreign key.

## 9. Google connection and capability contract

Fabio's experiment establishes the useful core: OAuth creates/writes app-managed
files while the service account reads files uploaded through Drive. Build around
that result. The remaining live checks refine exactly which operations to expose;
they are not a prerequisite for coding the database, UI and workflow logic.

### Hard ordering constraint: share the folder while it is empty

Establishing the reader's access is **only possible while the folder contains
nothing the writer cannot see.** `permissions.create` on an app-created folder
succeeds normally, but once a Drive-uploaded file the writer did not create is
inside it, the same call fails with `appNotAuthorizedToChild`. Verified by
experiment: sharing a fresh empty folder returned 200; the same folder with a
user-dropped file inside returned 403.

Therefore the share is part of folder creation, not a later step: create the
folder, grant the reader, and only then expose the folder to the office. A
provisioning sequence that creates folders, reports success, and reconciles
reader access afterwards will pass every test where nobody uploads in between
and fail on the first real office that does.

This also sets the recovery behaviour. If a folder exists without reader access
and already has foreign content, **our** writer cannot repair the share, but the
office owner usually can: ask them to share the existing folder with the reader in
Drive (step-by-step instructions), verify the reader now sees its contents, and
resume. Only if that fails, create a new folder, share it while empty, and rebind;
the original may hold client files, so it is never the first resort. Record this
as a `needs_attention` outcome rather than retrying the failing call. **To verify
live** before writing the recovery screen: does an owner's share of the folder
give the reader access to files others had already put inside?

**Another Google account** (18 Oct 2026, Fabio). Reconnecting keeps the office's
folder when the new grant reaches it, i.e. the same account. Another account
cannot reach anything the app made with the first one (drive.file is per
account), so it is refused unless the owner chooses "Usar outra conta" after a
clear warning that the files stay behind. That choice is offered only while the
office is disconnected (or its grant expired): then nothing else can create or
change folders, so every project and stage moves, none in the meantime. Then the office **starts afresh** in
the new account: a new root folder shared with the reader while empty, a new
empty folder for every project and stage (all-or-nothing: any failure, Drive's
or the database's, rolls back and trashes the new root; an expired old grant is
revoked only once the switch is saved), covers and the logo dropped (they were files in the
old account), and each project's next scan set to only note what is there, so
re-uploaded files don't email clients (the switch holds each project's
maintenance scan lock, so a scan of the old folders can't be saved after it).
Names, stages, notes, details, meetings,
addresses and recipients are kept. The old account's folders are left untouched.
A tool to carry files across is a future idea.

The reader has read-only scope and explicit sharing permission on the office's
designated root. The writer uses the office user's refresh token with
`drive.file`. A read permission does not confer write authorization on the other
identity. Track both health states and capabilities separately. An expired writer
can disable uploads while the reader still keeps an existing portal available.
An explicit product disconnect disables both immediately in our application.
While the office is disconnected ("Desconectar"), the painel hides its projects,
search and "Novo projeto": its empty state says Drive is disconnected and
offers the owner "Reconectar" (Fabio, 25 Oct 2026). Every page of the office
answers `503 page_unavailable` (files, downloads and uploads too): clients see
"Página indisponível", signed-in staff are told to reconnect. An expired grant
keeps the projects listed and the pages online, with its own notice; a
never-connected office has its first steps. Reconnecting the same account, or
switching accounts, brings everything back.
Evaluate write capabilities using the writer identity: capability fields fetched
as the read-only account describe that reader and cannot authorize a writer action.

Prefer an individual reader identity per office during white-glove onboarding,
using short-lived impersonation/managed identity rather than downloaded private
keys in production. This limits accidental cross-office visibility. The runtime
still needs carefully scoped permission to obtain those identities; a compromised
central runtime is not magically isolated by having many service accounts.
One shared reader can be supported as a documented temporary operational choice,
but must not weaken tenant/path checks. Store the reader identity per connection
so this choice does not change domain code.

Encrypt refresh tokens using a managed envelope key, record key version, and
keep tokens/resumable-session URLs out of logs and browser storage. As built
(P1, 15 Oct 2026): AES-GCM with a key derived from each environment's
`APP_SECRET` (Secret Manager), ciphertexts versioned so Cloud KMS can replace it
without re-connecting offices. For local
simulation use non-secret dummy credentials. Local live testing uses dedicated
credentials from ignored files, never committed samples.

Onboarding flow:

1. Create office, owner membership and provisional subdomain.
2. Owner connects the Google account; use incremental consent for file writing.
3. Create an application root or select an existing one through Picker. Confirm
   the root explicitly; do not assume OAuth folder selection authorizes every child.
4. Share that root with the assigned reader. White-glove onboarding can perform
   or guide this step; verify access with the reader rather than assuming it worked.
5. Record personal/Workspace/Shared Drive type, owner account and drive ID.
6. Verify listing, one sample read and an authorized sample write in the sandbox
   or a specifically approved onboarding test folder. Record results.
7. Establish initial sync with historical notifications suppressed.
8. Explain the deliverables boundary and visibility/password setting; preview
   the client page together before enabling notifications.

The file manager presents each item's actual available actions. App-created
files generally have the intended write path. For a Drive-uploaded file that the
writer cannot modify, say in plain words to make the change in the stage's folder
(A34) and, where validated later, offer “Authorize this file” using Picker. Do not advertise universal website rename/move/trash until
that combination is verified. Do not silently broaden OAuth scopes.

`drive.file` is a per-file, non-sensitive scope in Google's documentation; this
does not prove every organizational policy or the entire hybrid product is
exempt from review. Record the actual requested scopes and publishing
requirements. [Google scope documentation](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)

External OAuth apps left in Testing can have seven-day refresh-token expiration
for Drive access. Account/MFA setup, consent-screen publishing and any applicable
review are launch work. Do not mistake a friendly test-user list for a durable
connection strategy. [Google OAuth documentation](https://developers.google.com/identity/protocols/oauth2)

Pending live acceptance matrix:

| Scenario | Verify independently |
| --- | --- |
| Personal My Drive; Workspace My Drive; Shared Drive | Root sharing, ownership, policy restrictions and account health |
| App upload, Drive browser upload, desktop sync, another staff member | Reader discovery/download; writer create/rename/move/trash capabilities |
| Existing folder selected vs root created by app | Nested items and files moved in after connection |
| PDF/image/CAD, Google Docs/Slides, shortcut | MIME/export/preview behavior and content boundaries |
| Same file overwritten; new revision file | Revision markers, duplicate changes, revision retrieval |
| Token revoked, reader unshared, owner leaves | Honest degraded state, reconnect and disconnect |
| Large interrupted upload, quota exhausted, rate limiting | Retry/resume, no duplicate files, useful user errors |
| Shared Drive policies and pagination | `supportsAllDrives`, corpus/drive parameters, changes coverage |

The first personal-Drive pass unlocks an appropriately labeled pilot. Unsupported
account types can wait without redesigning tenant isolation or project metadata.

### Staging and production: same app, separate configuration

Staging runs the same code with no special logic for Drive: as in production,
whoever connects Drive in the painel chooses the account and folder (real
Alinea projects are fine for testing; projects created on staging create real
folders in whatever folder was chosen). Only configuration differs: each
environment has its own database, its own reader identity (`portal-staging@`
on staging) and **its own OAuth client**. That last one matters because
`drive.file` access is per (Google account, OAuth client): with a shared client,
staging's writer could see files production created for the same account. Emails
outside production go only to an allowlist of test addresses (section 14).

## 10. Project creation: atomic experience, recoverable external work

**Yes: project creation should be atomic in the database and appear complete to
the customer only when its required setup is complete.** The limitation is that
PostgreSQL and Google Drive do not share a transaction coordinator. A SQL rollback
cannot undo a folder that Google already created, and Google may succeed even
when our connection times out before receiving its response.

**Pilot, as built (step P2, 15 Oct 2026):** creation runs within the request.
It checks the form and the address first, creates the project folder in the
office's folder (so it inherits the reader's access, section 9) and one folder
per stage, then saves the project, its address and its stages in one database
transaction, which is not held open during the Drive calls. If any step fails, the project
folder is moved to the trash, which takes its stage folders with it, and nothing
is saved. The form sends a one-time creation key, so a double click or a retry
returns the project already created. What this gives up: if the server stops
between the folders and the save, or Drive also refuses the move to the trash,
an empty folder stays in the office's Drive (logged; no project is shown); the
durable operation below is the eventual design.

Do not hold a database transaction open during a sequence of network calls.
Eventually, implement a durable provisioning operation:

```text
submitted → provisioning → ready
                    ↘ retry_wait → provisioning
                    ↘ needs_attention → retry or cancel
```

1. Validate form, membership, connection, quota policy and idempotency key.
2. In **one DB transaction**, create the project as `provisioning`, its stages,
   operation record and an outbox/job record. Repeated submission with the same
   key and body returns the same operation. Same key with different body: conflict.
3. A worker claims the operation with a lease and creates the project folder,
   deliverables folder and stage folders, checkpointing every completed step.
   **Grant the reader on each folder as part of creating it**, before anything
   can be uploaded into it — see the ordering constraint in section 9. Reader
   access is not a step that can be deferred to reconciliation.
4. Tag app-created resources with opaque operation/step identifiers in Drive
   properties as recovery hints. Keep substantive project metadata in SQL.
   Use pre-generated provider IDs where supported and tested; otherwise look up
   the recorded operation marker through the creating OAuth application before
   retrying an ambiguous create response. Do not assume private app properties
   are visible through a different application identity.
5. Confirm bindings and reader access. In one DB transaction set `ready` and
   finalize the operation. Only ready projects appear in the client portal.
6. The panel shows progress or a specific recoverable error. Refreshing the page
   or clicking retry continues the same operation; it does not create a new one.

API shape: `POST /admin/projects` returns `202` and an operation URL;
`GET /admin/operations/{id}` reports progress and the ready project's URL.
Short operations may finish while the form shows progress, but a request timeout
does not erase the durable operation.

Recovery rules:

- If Google creation succeeded but saving its ID failed, reconcile before retry.
- A lease prevents normal duplicate workers; provider idempotency/reconciliation
  protects against crashes, expired leases and ambiguous responses as well.
- Partial folders may exist in Drive during provisioning. This is an explicit
  limitation of cross-system atomicity, hidden from the client portal but not
  falsely described as impossible to observe in Drive.
- Cancellation hides/cancels the pending project and queues careful cleanup.
  Only remove resources proven created by this operation and still safe to remove.
  If staff have added content or ownership is ambiguous, preserve and flag them.
- A final SQL transaction failing after Drive completed is retried; do not delete
  successful user-visible Drive work merely to simulate rollback.

Acceptance: kill the worker after every external side effect and before every
checkpoint; after retry there is one ready project and one intended folder tree.
A fault injected after database commit must not lose the creation job.

### What creation asks for, and what is edited later (A24)

Creating a project must take seconds. The form asks for the **project name** and
the **client's name** (both required, both editable later), the **project
type** (or "Outro" with its name) and the page's address, shown whole with the
office's part fixed. Since 1–2 Nov 2026 (trial), the stages, description and
details and the client's emails come after, in setup steps on the new project's
page, each skippable (a cover photo step too until 3 Nov 2026, when it went: a
new project already has a cover, and an office may have no photos of its own
yet); the stages step lists the stages that suit
the type, its usual ones ticked, any of them ticked or unticked (A27). Before,
the form asked for the stages and the client's emails itself. The client name (at most 30
characters for now, so it fits the page on a phone; the database allows 48, and a
name saved before the limit stays) is the main label in the painel. The office's
name follows the same rule at 28 characters (the database allows 80). The slug is derived from the name and editable, at most 55 characters (the name's limit plus 5; 80 until 1 Nov 2026); duplicates of an
existing name or slug in the office are refused with the conflicting project
named. The **client's email addresses** for updates (A32) are asked in the
last setup step, optionally: checked as they're typed, several at once, the
same list as the Projeto dialog's. Everything else starts empty or from office
defaults and is edited later.

Every text field's length limit is written once, in the constant the server
checks; `backend/web/limits.py` lists them. `make api-types` copies that list to
`frontend/src/api/limits.json`, which the screens' inputs and the preview page
read, and a test fails if the copy is out of date or a screen writes its own
number (20 Oct 2026). Set by Fabio the same day, for text entered from then on:
project name 50, description 600, a stage's notes 120 (one line; first set at
300 that day), a text detail 40, email
addresses 100, the page password 6 to 25. Names saved before a limit stay.

A new project is published at once (`active`, A35): its client page answers as
soon as it exists. Later `completed` (all stages done) and `archived` (still
viewable; no new uploads or emails, section 22). The `draft` status (staff only,
client page "not found") stays in the schema, unused for now. A project created
from "Nova proposta" starts as `proposal` instead (A42, below).

Editable after creation, by office staff:

| Content | Editing |
| --- | --- |
| Description | Plain paragraphs and `- ` bullet lines, as today |
| Project type | One of the built-in types (A27), chosen at creation; changing it later leaves the stages as they are |
| Project details | The client's name from creation heads them (revised 22 Oct 2026: "Cliente" is no longer a detail to add); then chosen from the built-in details (Localização, Área do terreno, Área construída, Área total (added 23 Oct 2026), Início, Previsão de entrega, Responsável), each with a fixed type (text, choice, area, date); reorder, hide empty ones. Areas and dates are formatted per language. Custom details are a later addition (A27); a portfolio work's sheet takes labels of the office's own since 4 Nov 2026 (A45) |
| Stages | Add, rename, reorder, remove (only when empty, or with explicit confirmation that its files stay in Drive); names unique within the project, case aside, at creation and on the page (`stage_name_taken`); per-stage notes; built-in stages carry a translated description, the project type's own where it has one (A27); custom stages the office's own |
| Progress | Revised 23 Oct 2026 (Fabio): stages are independent. Each stage is marked as completed ("Marcar como concluída") or reopened ("Reabrir etapa") on its own, in any order, each after a confirmation; `project_stages.completed_at` records it. The page shows the stages in two columns, without numbers (a completed one on a soft lime with a check), under a thin bar of how many are completed, and opens the first stage still open. Staff complete the project themselves: completing the last open stage of an active project asks "Concluir o projeto?" ("Concluir projeto" / "Agora não"), and "Concluir projeto" stays beside "Adicionar etapa" while every stage is completed and the project isn't; only that shows the project as completed and emails the client (Fabio, 23 Oct 2026). Reopening a stage of a completed project, or adding one, makes it active again. Completing or reopening a stage emails the subscribed clients, and both confirmations say so when someone is subscribed (A32; reopening since 25 Oct 2026, Fabio). On a phone, a closed completed stage shows a check beside its name. (It was a current-stage pointer moved by "advance" and "back", and "mark complete" for the project) |
| Meeting | Start, end (after start), subject (≤ 40), location (≤ 60), link (`http`/`https` only, so a pasted `javascript:` link can never run in a client's browser); clearing it shows "no meeting scheduled". Clients can add it to their calendar: a Google Calendar link and an `.ics` file generated by the server in the office's timezone |
| Files | Upload into a stage, send a new version of a file (section 12) |
| Cover image | Upload (JPG, PNG or WebP, up to 10 MB), replace or remove, from the project page or directly from the painel project card; or "set as cover" from an image file in the project. Either way the photo is cropped in the browser to **3:2**, the one shape covers show in everywhere (Fabio, 18 Oct 2026), and goes up as a JPEG of at most 2400 px. Shown on the painel project card and at the top of the client page |
| Access | Public or password; change slug (old slug keeps redirecting) |

Where it is edited:

- **Project page edit mode.** A staff session sees a bar on the client page with
  "Painel" (back to the project list) and "Editar". Edit mode shows the page as
  the client sees it, with controls in place: edit details, stages, progress,
  meeting, notes, and upload per stage. This is the main place for day-to-day
  updates and for uploads. Name and slug are not edited here, to keep it safe.
- **Painel.** Project list with status at a glance (stages completed of how many,
  project type, client, last client-visible activity), sortable by project type,
  client, project name, creation date or last activity, in either direction
  (sorted in the browser; office project counts are small; one dropdown holds
  the order and its direction), and filtered by project type with a chip per
  type in use (redesign, 22 Oct 2026); the search and the type stay in the
  address (`?q=…&type=…`). Completed projects show the first 8, with "Ver
  todos". Before the
  first project there is nothing to search, sort or filter: an empty state
  with "Novo projeto" instead. Project creation;
  from each card's "⋯", a menu: the cover photo (change or remove), the
  project's settings in the "Projeto" dialog (name, client, client link, access,
  client emails), and archiving after a confirmation; "Arquivados (n)" under
  the groups opens the archived projects, each with "Desarquivar projeto" (A24);
  office settings and Drive connection. Office-wide
  problems, such as a lapsed Drive connection, show as an office notice, not on
  each project.

**A new project starts with a cover** (Fabio, 3 Nov 2026; see the
[changelog](decision-changelog.md)): one of the stock photos bundled with the
app (`backend/projects/covers`), picked at random at creation and stored in the
project's `_capa` folder exactly like an uploaded photo, so the client page and
its preview tags show it too. If it cannot be stored (Drive unavailable), the
project is still created, without a cover. Wherever staff choose a cover (the
card's "⋯" and edit mode; the setup steps no longer ask for one) a dialog offers an upload of
their own, cropped to 3:2, or another of the bundled photos, set at once.
"Remover foto" leaves the project without a cover; no other photo is picked.

Without a cover, the painel shows one of the same bundled photos as a placeholder
instead of an empty box, chosen deterministically per project so it stays the
same between visits (revised 15 Oct 2026: no longer the client's name over a
blurred photo). The placeholder is a painel-only device: the client page shows
no hero without a real cover. The bundled photos must be licensed for this use
and their sources recorded next to them (`LICENSES.json`): CC0 photos from
StockSnap and rawpixel found through Openverse, photos under the Unsplash and
Pexels licenses, and four provided by Fabio. Each is a 3:2 JPEG in two sizes, the
cover itself and a small one for cards and the picker. Cover images follow the
brand-asset limits in section 16.

The cover is stored in Drive, in the project's root folder as a hidden `_capa`
file (outside the client-visible stage folders). The app creates it through the
`drive.file` grant, so it can replace or remove it later; the reader identity
serves it like any other file. "Set as cover" from an image the office added
through Drive copies its bytes (read by the reader identity) into a new `_capa`
file, because the grant cannot move or rename the original.

The client page also offers, as requirements (layout still being designed): a
"latest updates" panel listing new files, notes and meeting changes from
`project_events` (A28), with read state kept in the client's browser since clients
have no accounts; a short explanation per stage; a search over file and stage
names; and the theme choice remembered per device.

Changing a stage title or order renames/moves its Drive folder only where the
write capability allows; otherwise the change is presentation-only and staff are
told the Drive folder name stays as it was. The client page never reads the Drive
folder name as the source of truth for a stage title once it is in the database.

### Proposals (A42)

An office can send a client a proposal before the work starts, without adding a
step to creation. Every office has it (since 29 Nov 2026; before, only offices
with the `proposals` feature, A40), in its own painel tab, "Propostas"
(`/painel/propostas`):

1. "Nova proposta", in the Propostas tab, opens the same creation form titled
   "Nova proposta" and starts the project as `proposal`, then opens its
   generator. Since 2 Nov 2026 that form is the short one (A24): name, client,
   type and address, so a proposal has no stages or stage folders until it is
   accepted (its project folder is made at creation, A07).
2. The generator (`/painel/projetos/{id}/proposta`) is for writing only: no
   "Proposta aceita" or link to the page there. Staff reach it from the
   Propostas tab ("Editar proposta", or a proposal never saved) or the
   proposal page's staff bar, while it is a proposal: once accepted it is
   fixed, shown but no longer saved (Fabio, 29 Oct 2026). Its form puts what changes most first: the client and date, the fees
   and instalments, the services, then the texts (not included, opening,
   observations); last, "Dados do escritório": who signs, address, city, phone,
   an optional WhatsApp number and email. Saving a proposal fills in those the
   office lacks, so they are asked for once (any staff member). When an owner
   saves one with details different from the office's, a question asks whether
   to update the office too, naming them ("Atualizar escritório" / "Só nesta
   proposta"); members' changes stay in the proposal, and owners can also change
   them in Configurações → Escritório. A blank in the proposal never clears one.
   The services start collapsed, a line each (name and the start of its text),
   and "Editar" opens one; a removed service leaves "Desfazer" in its place until
   the proposal is saved.
3. Staff fill in the proposal beside a live preview of the PDF and "Ver PDF",
   then save it, which opens the proposal's page as the client sees it (unless
   they typed on while it saved). Amounts are typed as currency: the digits
   are centavos ("2900000" shows "29.000,00"). Saving makes a new version; staff can
   download any version. Each version is stored as its content (`proposals`),
   and the PDF is drawn from it on request, on the server (fpdf2, Helvetica: no
   browser in the image), with the office's current logo; nothing is written to
   Drive.
4. Staff send the client the page's link themselves; nothing is emailed.
5. While the project is `proposal`, the client page shows the office's branding,
   the project's name and the latest proposal, presented for the screen rather
   than as the letter (the letter is the PDF, "Baixar PDF"): the opening text
   beside a summary (fee, number of instalments, number of services), the
   services as numbered cards with those not included, the fee and instalments,
   the observations, and "Próximos passos": the office's contact as the way to
   accept (call, email, and WhatsApp: the office's WhatsApp number, else its
   phone when that is a Brazilian mobile). "Baixar proposta em PDF" is the
   page's main action, beside the title (pinned at the bottom of a phone's
   screen for clients) and again at the end. Stages,
   files, the meeting, the updates panel and email sign-up are not shown.
6. On that page staff have "Recusada" and "Proposta aceita", each asked first.
   Accepted, the same record becomes the `active` project (no new one is made)
   and its page shows the work, with the proposal as a first stage, "Proposta",
   holding its PDF. Since 2 Nov 2026 it then opens the project's setup steps,
   the stages step starting from the services, one stage each (A42); a stage
   the project already has is not added again. Declined, it is archived while a proposal: its page still
   shows the proposal, and the Propostas tab lists it under "Recusadas", where
   "Reabrir proposta" undoes it.

The Propostas tab lists the office's proposals, most recently changed first, in
three groups: "Ativas" (`proposal`), "Aceitas" (projects in progress or
completed that have one) and "Recusadas" (archived from `proposal`). Each shows
its client, latest version and date, and fee; a saved one opens its page, one
never saved opens the generator. The projects list leaves open proposals out.

What the proposal holds, following the example proposals:

| Part | Source |
| --- | --- |
| Logo; footer with address, phone and email | Office settings |
| City and date | Office's city; the day it is generated, editable |
| "Prezado(a)" and the client's name | Project's client name (no form of address) |
| Intro paragraph | Office default text, editable per proposal |
| Services ("Serviços prestados") | Numbered, each a title and description; a new proposal starts from the stages ticked in its first step, "Serviços da proposta" (its type's usual ones if skipped; from the stages ticked at creation from 30 Oct to 2 Nov 2026, A42), more of the office's presets can be added, every one editable per proposal |
| Fees ("Honorários") | An amount in reais, also written out in words |
| Payment ("Forma de pagamento") | Instalment lines, each an amount and when ("no aceite da proposta", "30 dias após"), with a quick fill for equal instalments |
| Services not included | Short lines typed per proposal |
| Observations | Office default text, editable per proposal |
| Signatures | Client's name; the signing architect |

Service presets belong to the office (`proposal_service_presets`). An office
without its own is offered a built-in list, from the translation catalogs
(briefing, schematic design, rendered images, construction documents, lighting,
plumbing, detailing; texts based on a friendly office's proposals, with
permission). A service changed in a proposal offers "Salvar como padrão", which
saves the office's whole list with it (by title: a new title is added); from then
on the office's list replaces the built-in one. A new proposal lists the project's
stages as its services, each in the preset's text where a preset has its name,
else the stage's description; a project without stages (every new proposal since 2 Nov 2026) starts from the stages chosen in its first step, or its type's usual ones, the same way. The opening and observations work
the same way, kept on the office's profile. Presets are separate from stage descriptions (A27): a stage's
text on the client page never changes because of a proposal.

Customization stays small: the office's logo, accent colour and details, its
default intro, observations and presets. One layout; no fonts, section order or
templates.

## 11. Folders, publication and the staff file manager

Proposed default layout, customizable in future through versioned templates:

```text
Office application root/
  Project name/
    Entregas ao cliente/
      01 - Proposta/
      02 - Levantamento/
      ...
```

Private working files may live outside `Entregas ao cliente`. The application
must not expose them merely because the reader can see a parent folder. Existing
offices can bind an established deliverables folder rather than move everything
immediately. Bind by ID and validate ancestry; paths are presentation, not identity.
Shortcuts outside the approved boundary are excluded in the pilot. Cycles,
duplicate sibling names, hidden/config files and missing folders have explicit
handling. Never follow shortcuts recursively without tenant/root validation.

Files publish automatically after discovery, valid in-bound placement, successful
access verification and a stable content observation. For externally changing
files, require a short settling check (proposed 30–60 seconds after the last
observed content change) before notifications. This does not guarantee that a
staff member has finished all work; the folder itself is the publishing action.
UI copy must say that placing files there shares them with project viewers.

Website uploads to the deliverables folder follow the same publication service;
they do not send emails directly from an upload route. Files removed or moved out
are withdrawn on detection. Downloads also validate current access/boundary,
so a stale listing does not authorize arbitrary files. Withdrawal cannot erase
copies someone previously downloaded; avoid promising that it can.

Uploads (A24): the pilot's primary upload path is per stage, in the project
page's edit mode: drag-and-drop or a file picker, upload progress, and the
version prompt in section 12. A stage can hold sections, one level of
subfolders made from the page (A31), each with its own drop area. A painel file manager is optional and only built
if staff need more than that: breadcrumbs, folders, filename/type/size/updated
columns, preview, upload progress, create folder, and capability-dependent
rename/move/trash.
No “Open in Google Drive” link on the project page (A34): changes are offered on the site. No attempt at copying every Drive
feature or matching its branding. Do not offer hard delete. Cross-project moves
are explicit operations with publication consequences, not casual drag/drop in
v1. A file moved to another stage leaves its version group (grouping is within one folder, A25).

Build on existing components where they fit rather than from scratch. Candidates
to evaluate in the staff app: SVAR React File Manager (MIT) for the browser view,
Uppy (MIT) for drag-and-drop uploads with progress, and the Google Picker for
adding existing Drive files, which also grants `drive.file` access to the files
the user picks. Uppy's own Google Drive plugins need its Companion server; use
the Picker directly instead. Check maintenance status and licence of each before
adopting it. The prototype's `drive` branch explores the same screen in Jinja.

UI may show cached data with its last-sync time in administration. A public
project should show unavailable content honestly; a missing preview does not
prevent an otherwise authorized original download.

## 12. Document versions and previews

Versions are worked out from the file names each time a folder is listed
(A25, revised 25 Oct 2026): the page already lists Drive live (A10), and it
groups `Planta.pdf`, `Planta v2.pdf` and `Planta v3.pdf` in one folder as one
document, the highest version current. Nothing about files is stored: no
document index and no table of staff corrections (Fabio, 25 Oct 2026). A
version's date is Drive's; there is no label per version for now (Fabio, 25 Oct 2026: "fine if we lose per-version
labels for now"). A document index can come later if labels or a version
history need one.

A filename such as `Planta_final_v2_final.pdf` is not a reliable identity
scheme, so only clear version tokens group (below). A wrong grouping is fixed
by renaming the file, in Drive where the app may not rename it (A34).
For website uploads, "Enviar nova versão" on a file names the next version
explicitly, so it always groups.

Version naming and upload flow (A25):

- The office convention is `v1, v2, v3`: `Planta v2.pdf`. Staff never have to
  type a version number. Each file offers "Enviar nova versão", which uploads
  the chosen file as the next version of that document.
- Uploading a file whose name matches an existing document in that stage asks:
  "É uma nova versão de Planta.pdf?" Yes stores it as the next `vN` and makes it
  current; No keeps both as separate documents (the new one gets a distinct name).
- The client page shows the document's clean name with a separate version badge
  ("Planta.pdf", v3). The copy saved in Drive carries the version in its name
  (`Planta v3.pdf`), so staff working directly in Drive can tell versions apart
  and synced computers do not produce "Planta (1).pdf". **Existing files are
  never renamed**: the `drive.file` grant cannot rename files the office added
  through Drive. An unnumbered original counts as v1. A card shows its version
  from v2, so v1 appears only in the file's list of versions (Fabio, 25 Oct 2026:
  "for v1 we can skip").
- Website uploads are named with the next version when the upload opens. Nothing
  reserves the number while the bytes go from the browser to Drive (A31): a
  reservation would be stored state about files, which A25 rules out. So two new
  versions of one document opened at the same moment both become v3; the listing
  flags the clash, as for any two files claiming one version, and staff rename
  one. The file's menu sends one version at a time.
- Files added directly through Drive group automatically when their name carries
  a clear version token (`v2`, `_v02`; only `v` numbers, not `rev B`: Fabio,
  25 Oct 2026, "just use v1, v2, v3") at the end of the name, before the
  extension, or exactly
  matches an existing document's name; ambiguous names stay separate.
- Grouping rules (A25): only within the same folder; two files claiming the same
  version (two "v2") are never merged, they are flagged for staff, who rename
  one; the current version is the highest number, not the latest upload.
- A file whose current version is v2 or later shows "Atualizado" for 7 days
  from that version's Drive date (Fabio, 25 Oct 2026: only for a few days),
  worked out from the listing like the rest, so nothing is stored.
- Older versions stay downloadable on the client page: "6 versões" on a file's
  card opens every version in a modal, the current one marked, each with its
  version, Drive's date and size, to open or download (Fabio, 25 Oct 2026: a list
  on the card got messy with many versions). Staff can't choose another
  version as current; to go back, remove the newer one or upload the old one
  again as the next version.
- "Ocultar do cliente" on a file hides its document: every version is renamed
  with a leading `_` (A31), and only when the app may rename all of them, so the
  client never sees an older version in place of the hidden one.

Before-and-after comparisons (A46) are worked out from names the same way:
`Cozinha (antes).jpg` and `Cozinha (depois - Obra).jpg` in one folder are the
comparison "Cozinha", whose card opens on a slider. The marker comes before any
version token (`Cozinha (antes) v2.jpg`), so each side is a document with its
own versions. A second "before" of the same title, a clash, or a side that isn't
an image leaves the files on their own cards until the names are put right:
the page never guesses which two belong together. "Comparação antes e depois"
on the "+" card uploads both images with these names; a comparison's name and
labels are changed by renaming its files, and it is moved or hidden as one.

For external Drive uploads:

- A new file is a new document unless its name carries a clear version token
  of a document in the same folder (A25).
  Other filename similarity never groups; ambiguous matches never merge
  documents silently.
- A file replaced in place in Drive keeps its ID and its place in the group,
  with the new content. Telling a content change from a rename for emails uses
  checksums and Drive's revision metadata where available, not just the
  modified time; validate with real Docs/Slides before promising exact
  content-change notifications.
- A file renamed so its name no longer matches leaves its group, and one moved
  to another folder leaves it too (grouping is within one folder).

**History metadata is not a backup of historical bytes.** Website revision
uploads should default to a new physical Drive file, preserving earlier files in
the office's Drive. If staff overwrite the same file through Drive, older content
may only be available under Google's revision rules. Preserve metadata but mark
an unavailable historical revision as unavailable; never serve today's bytes
under yesterday's revision label. Pinning provider revisions may require write
capability and has limits. Full immutable archival guarantees are a separate
feature. [Google revision behavior](https://developers.google.com/workspace/drive/api/guides/manage-revisions)

For previews, prioritize predictable originals: image thumbnails, PDF first-page
previews and browser PDF viewing, then Google-native exports where supported.
Use an adapter interface so future renderers for CAD/BIM or image galleries do
not alter project/auth code. A missing/failed preview falls back to a file-type
card with download (no “Open in Drive”, A34). Do not invent an image for a real document.

Preview keys include tenant, document/revision, renderer version and size. Async
rendering has memory, file-size, page-count and time limits. Treat filenames and
file contents as untrusted; do not render arbitrary HTML/SVG/scripts in the
portal origin. Keep credentials and provider thumbnail URLs server-side. If
persistent generated previews are introduced, use a private, size-bounded cache
with tenant-aware access and deletion; it is a derivative cache, not custody of
all original files. The initial pilot can use upstream thumbnails and ephemeral
rendering to avoid requiring that extra storage service immediately. On the bucket (A50)
the app makes and keeps its own thumbnails beside the originals (section 15).

## 13. Sync and durable jobs

**Pilot (A10, 16 Oct 2026): a scan, not the changes feed.** Each maintenance
pass lists every published project's stage folders, as the client page does
(hidden names, folders still in their project), and compares them with the files
the project has shown before; a file shown for the first time is recorded as
"file published" (A28). A project's first scan only records what is there, so
existing files never email. It costs about one Drive call per stage folder per
project per pass, cannot miss a change, and needs no cursor or repair pass. The
changes feed below replaces it when the number of projects makes scanning
costly (versions need no file followed across renames: they come from the names,
A25); the events and emails built on the scan stay as they are.

Use the read identity's changes feed when coverage is validated. Scope a cursor
to connection generation, identity and Drive corpus; Shared Drives have explicit
configuration. Initial indexing takes a start token, scans the selected tree,
then replays changes from that token to close the scan race. Suppress historical
notification events during this baseline. A reconnect establishes a new baseline
without notifying clients about every old file again.

The fuller design polls active connections approximately every two minutes.
Option E instead runs one maintenance pass every 10 minutes for the POC (A09):
each pass sends due email batches and polls Drive changes for active connections
(incremental, so cheap). The interval delays only notices (emails, "Atualizado",
the updates feed), never what a page shows: pages read Drive live (A10).
UI-triggered sync can request earlier bounded work with a rate limit. Coalesce
repeated poll requests. A scheduled daily
reconciliation compares the complete in-scope tree with indexed state and repairs
missed moves/deletes or cursor errors. For larger trees, paginate and checkpoint
scans; mark missing files only after a complete successful reconciliation.

Apply each page and persist its next cursor in the same DB transaction. A crash
before commit replays safely; a crash after commit continues from the saved token.
Deduplicate by provider identity/content marker and normalized event kind. Drive
change records reflect resource changes, not a perfect immutable business audit.
Our own publication/audit events provide the product history.
[Google changes guide](https://developers.google.com/workspace/drive/api/guides/manage-changes)

Later, push notifications can wake the same sync job. They are hints to fetch
changes, not the complete file payload. Watch registrations expire and require
renewal; duplicated or missing callbacks must not break correctness. Verify
channel/resource identifiers and secret tokens, then enqueue work and return
quickly. Periodic polling/reconciliation remains the repair path.
[Google push notifications](https://developers.google.com/workspace/drive/api/guides/push)

Job mechanics (PostgreSQL queue option A; adapt transport ownership for option B
as described in section 4, retaining the business-level guarantees):

- Claim eligible jobs with row locks and `SKIP LOCKED`, setting lease owner,
  expiry and a fencing token. Commit before work starts.
- Heartbeat/checkpoint long work. Completion checks the current lease token.
- Retry transient errors with bounded exponential backoff and jitter; honor
  provider retry hints. Treat permission/reconnect errors as actionable states.
- Store attempt count, next run time and a safe error class; no tokens/documents
  in error logs. Exhausted jobs enter an attention queue.
- Enforce dedupe keys and resource constraints in SQL. At-least-once execution
  is expected; side effects must be idempotent or reconciled.
- Queue only committed business events via the transactional outbox. An outbox
  dispatcher can be retried without creating a second logical event.
- Fair scheduling and per-office concurrency limits prevent one large office
  from delaying everyone else's notifications.
- A disconnect increments the connection generation, cancels work and makes
  workers reject stale queued jobs before making provider calls.

## 14. Notifications and recipient privacy

Email is the first delivery channel. Use a verified product sender domain, with
an office-specific display name and a validated reply-to address. Do not attempt
to impersonate an office's domain before it has configured email authentication. An
office whose own domain is verified sends from it (A32: Alinea, from
`alineaarquitetos.com`); the reply-to is the office's contact email.
Resend is the proposed adapter; keep provider-specific behavior out of batching
logic. Configure SPF/DKIM/DMARC, suppression and bounce handling before sending
to customers. Provider quotas count recipients, so a digest to ten people is not
necessarily one billable message. [Resend limits and plans](https://resend.com/pricing)

Default batching: a **trailing "settle" window**. A publication starts a pending
batch; the batch becomes due once **nothing new has been published for 45
minutes**, subject to a **maximum hold of 2 hours** from the first publication in
the batch (when the file became visible on the page, which can be later than the
upload if Drive reports it late). A due batch is *sent* by the next maintenance
run, which runs every 10 minutes (Cloud Scheduler charges per job, not per run,
so this stays free). Example: uploads at 10:00, 10:20 and 10:50 make the batch
due at 11:35; it is sent by the run at or after 11:35, at the latest about 11:45,
as one email; an upload at 11:40 starts a new batch. An office that uploads continuously all
afternoon still gets mail, because the maximum hold closes the batch regardless.

Offer an office setting with a bounded range, initially 5–120 minutes for the
quiet period, and a maximum hold bounded separately. A send-now action can close
a pending batch; it does not create duplicate deliveries.

For now (A48) both are one Unio-wide setting, not an office's: the operator
dashboard's "Configurações" → "Avisos", the quiet period 5–120 minutes and the
maximum hold from the quiet period up to 12 hours. Read by each maintenance pass.

Why trailing rather than a fixed window from the first event: a drawing set is
uploaded over tens of minutes, and a fixed window splits one delivery session
across two emails whenever the upload straddles the boundary. The architect made
one delivery and the client should get one mail. The cost is unbounded latency
without the hold cap, which is why the cap is not optional.

The window also prevents an **email about a mistake**: an upload into the wrong
project, noticed and removed within the quiet period, produces no email. It is
**not** an undo window for the file itself: files publish as soon as they are
found, so a client already viewing the page can see or download it in the
meantime. Do not describe it to offices as one. It still argues for erring
longer rather than shorter, and against letting an office configure the quiet
period down to 5 minutes without warning them what they are giving up.

45 minutes and 2 hours are both guesses. Ask a pilot office how long a typical
upload session runs before treating them as settled. Initial recipients share a
project batch, but delivery and subscription state are individual.

Pipeline:

1. Publication and outbox event commit together.
2. Batch worker deduplicates and attaches eligible events under a project lock.
3. When due, freeze the batch and create one delivery per active recipient.
4. Immediately before sending, recheck project/tenant status, subscription and
   file visibility. Remove withdrawn items; drop an empty digest. While the
   office's Drive is disconnected (its pages answer 503, section 9), a due
   digest waits, past the 2-hour hold and with no time limit, and goes whole
   after "Reconectar": nothing is dropped, and nothing links to a page that
   can't open. Each pass logs that it waits.
5. Send using a stable provider idempotency key per logical delivery. Record
   provider ID and outcome. Unknown timeout outcomes are reconciled where the
   provider permits; do not promise mathematical exactly-once email delivery.
6. Signed provider callbacks update delivery/bounce state idempotently.

Email contains a short summary and portal links, not attachments or passwords. The summary
names each stage that changed and says what changed in general terms ("3 arquivos
enviados", "marcada como concluída", "reaberta"), never file names (Fabio, 26 Oct
2026); one stage reads as a sentence, several as a list; the project and the
meeting follow as sentences.
Send recipients separately to avoid exposing the client list. Offer an
unguessable unsubscribe link scoped to that recipient/project and an office
preference control. Disabled recipients remain suppressed on retries. Initial
imports, rename-only changes, previews, metadata edits and moves within the same
published project do not create “new file” mail. What does email (A32): new files, a stage
completed or reopened, or the project completed, and a meeting scheduled, changed or removed.
A stage's note does not; it is recorded for the updates panel only. A genuinely new visible revision
does. Repeated edits in a batch are summarized once per document with the latest
still-visible state.

Comments (A49) email both ways. A staff comment is client news like the rest: it
joins the batch and the email counts it under its stage ("1 comentário do
escritório"), never quoting it. A client's comment goes the other way, to the
office: the project's members (A41), or every staff account when it has none,
in its own email per project, sent once the comments have been quiet for 5
minutes (or 30 minutes after the first, if they keep coming). That email quotes
each comment (up to 300 characters), with the name its client signed and where
it was left, since staff read it to answer. Each address's email has its own
idempotency key; a failure is retried on the next pass for a day, then logged.

Local tests use a collecting fake email provider and virtual clock; no waiting
an hour and no SMTP credentials. Staging uses an allowlisted recipient sink even
when realistic data is used. WhatsApp consumes the same publication batches
(A47): one message per batch to each subscribed number, from a template Meta
approved, recorded per number as each email is per address. SMS is not planned.

### Meeting reminders (A48)

Each maintenance pass, for each published project, its meetings still to start:

- **The day's reminder** at the morning time (8:30 by default) in the office's
  time zone, or at the evening time (18:00) the day before when the meeting
  starts less than an hour after the morning time.
- **The video reminder**, for a meeting with a link, the set minutes before it
  (30 by default), with the button "Entrar na reunião" (`/w/{code}`, action
  `join`, to the meeting's link; to the page behind a password).

Each is sent once per meeting time: `meetings.reminded_day_for` and
`reminded_soon_for` hold the start it was sent for, so moving a meeting reminds
again and editing its title does not. Not sent for a meeting whose time was set
after the reminder came due (`updated_at`; the update email tells the client),
nor once it has started; due together, only the video one goes. Recipients are
the update's: subscribed addresses (staff only outside production), and in
offices with WhatsApp the update's numbers, unless "Avisos" leaves reminders out
of WhatsApp. One attempt each: a failure is logged at ERROR and not retried, as
a late reminder is no use; the email carries an idempotency key, so a pass that
fails midway and runs again doesn't send it twice.

## 15. Downloads, uploads and costs

The existing app already streams downloads: it forwards chunks instead of
loading the entire file into memory. Keep that principle. It reduces memory and
time-to-first-byte; **it does not remove outbound bytes from our hosting**.
Cloud Run documents outbound network transfer separately from compute.
[Cloud Run pricing](https://cloud.google.com/run/pricing)

Pilot default: authenticated server-to-Drive stream after tenant/project/file
checks, for both public and password projects. This supports clients without
Google accounts while leaving original ownership with the office. Forward
supported byte ranges and relevant validators for binary files, close upstream
connections on client disconnect, bound timeouts and never buffer an entire
large file. Handle export-specific limits separately. Do not hold a database
connection open for the stream.

A `webContentLink` redirect can avoid our transfer path when the viewing user
already has Drive download access. It is not a transferable service-account
credential. Never put an OAuth token in a URL or browser response. Making a Drive
file public solely to enable redirects would change its sharing policy and could
bypass a portal password; that needs an explicit separate product choice.
[Google download methods](https://developers.google.com/workspace/drive/api/guides/manage-downloads)

Uploads use resumable sessions so a network interruption need not restart a
large file. Prefer bounded chunks through the backend initially. Do not let the app
parse a whole multi-GB multipart request into memory or temporary disk. If a
direct browser-to-Google session path is validated, it can reduce our transfer
work; the session URL is a capability and must be scoped, protected and verified
at completion. Never expose the office's broad access/refresh token to the
browser. Constrain destination and MIME/size policy and reconcile the finished
provider file before publication. [Google upload guide](https://developers.google.com/workspace/drive/api/guides/manage-uploads)

Transfer is not inherently cheaper than storage. Storage is charged per unit
**per month**; transfer is charged for bytes delivered, potentially many times.
For illustration only, using hypothetical rates of $0.02/GiB-month storage and
$0.12/GiB outbound transfer: keeping 100 GiB costs $2/month in storage, while
serving those 100 GiB three times costs $36 in transfer. These are arithmetic
assumptions, not a Google quote. Real rates depend on provider, region,
destination, allowances and other services. Compare current
[storage pricing](https://cloud.google.com/storage/pricing) and
[network pricing](https://cloud.google.com/vpc/network-pricing) for the selected setup.

Drive remained the choice here until 9 Dec 2026, when A50 moved originals to
Unio's own storage (below), since ownership, workflow and avoided original
storage all mattered. On the bucket, browsers download straight from it, so most download bytes
leave Cloud Run; "Baixar
tudo" and the portfolio's resized photos still pass through it. Downloads stay on the site (A34, no “Open in Drive”).

Track monthly per-office original-download bytes, preview bytes, upload handling,
request count, active projects and support time. Budget includes web/worker,
PostgreSQL/backups, domain/TLS/load balancing, email, secrets/keys, logs and
network. Do not price the product from storage alone or advertise unlimited
bandwidth while learning these workloads. Public links need abuse monitoring
and rate controls without forcing legitimate clients to create accounts.

### Sharing files by link (A37)

A link is a random token, looked up by its hash and kept encrypted with the
app's secret (as file keys are), so staff can copy any link again; a client
copies only the links their device made.
It is made from the file keys the page handed out, so nobody shares a file the
page didn't show them; it stores each file's storage identity, the exact
version picked. The supplier's page (`/share/{token}`, on the office's address,
`noindex`, no referrer) lists the project's files each visit, as the page does
(A10), and shows those of the link still on it, with keys that open them as the
page's keys do: checked against Drive again on every download, and streamed
through the server (this section). A link from a stage whose files can't be read
just now answers "try again", not "gone".

The creating device keeps an owner key for each link it made (signed, never
stored): with it, a client lists and turns off their own links, and updates them
to newer versions. Staff do all of that for every link of the project.

Each download counts its file's size against the link's day (UTC) before any
byte flows; past 5 GB the download is refused. That bounds a leaked link to
about a dollar a day of transfer and keeps Google from throttling the office's
files. The per-office monthly byte count and its alert come with usage metrics.

"Baixar tudo" writes the zip while it downloads, without compression (PDFs,
images and CAD files barely shrink), so its exact size is known and the browser
shows progress; a folder per stage, the files under their names in Drive, a
repeated name numbered. Its whole size counts against the day before a byte
flows. A Google format has no size beforehand, so a zip holding one is sent
without a length. A link's optional password (at least 6 characters, as a
page's) is typed once per device and lasts 90 days there; five wrong ones make
that device wait 15 minutes. Without it the supplier's page shows nothing of the
project. Cloud Run ends a request after 5 minutes, which a 300 MB zip on a slow
connection can reach.

### Moving file storage from Google Drive to Unio's bucket (A50)

Agreed with Fabio 9 Dec 2026; schema approved 14 Dec 2026; Google Cloud Storage
chosen over Cloudflare R2 the same day ([changelog](decision-changelog.md)).
Project files move from each office's Google Drive to one Google Cloud Storage
bucket that Unio owns, in three steps: build the bucket path, copy and check every file, then switch each
office over in one planned evening. No file is lost along the way.

**Why.** Offices can't tell whether to work in the site or in the Drive folder,
or which one is right; the same drawings sit in their working folders and again
in the Unio folders; and the copies clutter Drive search and count against the
office's Google storage. Done means the site is the only place project files are
managed, every file in Drive today is in the bucket and checked, and offices no longer
need to connect Google to use Unio. The Drive code (`backend/storage/google.py`,
`google_connect.py`) stays in the repo for the first days' Drive backup below.

**What changes most.** Drive is the file database today: the app stores no list
of files, each page lists the stage folders live (A10), and versions, sections,
hidden and archived files, covers and comparisons are read from names and folders
(A25). On the bucket the app keeps its own file tables, and names live only there.

| Convention in Drive | Meaning | On the bucket |
| --- | --- | --- |
| Stage folder, one level of subfolders | Stage and its sections | `stage_id`; a `file_sections` row |
| `Planta v3.pdf` | Version 3 of a document (A25) | A `file_versions` row |
| `_arquivados` subfolder, or a leading `_` (the way before 21 Nov 2026) | "Ocultar do cliente": off the page for staff and clients alike | `archived_at` and `hidden_at` |
| `_capa` | Project cover | a `cover` file; `projects.cover_file_id` points at it |
| `(antes)` / `(depois)` | Before-and-after pair (A46) | a `file_comparisons` row |

**Storage.** One private Google Cloud Storage bucket per environment (staging,
production), in `us-east1` beside Cloud Run, shared by every office and kept apart by the tenant ID at the start of each key. Object
keys are `t/<tenant id>/v/<version id>`, and thumbnails
`t/<tenant id>/thumb/<version id>/<size>.webp`, so renaming, hiding, archiving and
moving touch no bytes. The server always builds a key from the office it knows,
never from a path the browser sends, and a test holds it to that. No office needs
its files in a particular region. The app reaches the bucket as its own Cloud Run
service identity, so there is no access key to store or rotate. The bucket is an
object store (`backend/storage/objects.py`) beside the `Storage` interface
(`backend/storage/base.py`), not a fourth version of it: `Storage` lists folders,
and on the bucket the file tables are the listing. Only that module names the
provider: object keys, tables and `file_store` don't, so moving to another store
later (R2 was the first choice, and its version is in git history) means copying
the bucket, checking each file against its row and swapping the module. Tests use
a local stand-in for Cloud Storage; locally a folder on the machine will stand in
for the bucket.

**Where an office's files live** is `tenants.file_store`, beside its features
(A40), set by operators. It is apart from `storage_connections.kind`, which says
which Drive (or local folder) an office is connected to and stays for offices on
Drive and for the first days' backup.

**Uploads.** The app checks the request (as A31), starts a resumable upload
session in the bucket for the agreed size and type, and gives the browser the
session's address; the browser sends the bytes straight to the bucket, so nothing
passes through Cloud Run. At most 500 MB a file (100 MB on Drive). The browser
sends in pieces and can ask the session how much arrived, so an interrupted upload
resumes where it stopped, as Google's resumable uploads to Drive do today. A
session's address works for a week and writes only its own object. The app
starts it with the page's origin, which Cloud Storage requires before a browser
may send to it. When the
browser reports success, the app checks the object's size, sets the version's
`ready_at` (pages show ready versions only) and records the "file published"
event (A28) then and there. That event is what the maintenance pass's scan of
Drive (A10) records today, so emails, the updates feed and "Atualizado" work as
before, with no scan. The server never pulls a whole file just to check it: the
upload's SHA-256 is computed when its thumbnail is made, which reads the file anyway
(none for a file without one; Fabio,
14 Dec 2026).

**Downloads and previews.** The bucket is never public. After its usual access
check (page password, share link, staff session) the app signs a short-lived GET
URL and the browser downloads from the bucket directly, so downloads no longer
stream through Cloud Run (A11). Cloud Storage's first 100 GB of downloads a month
are free, then $0.12 a GB; both offices together downloaded about 0.2 GB a month
in Nov–Dec 2026. Portfolio videos, streamed through the app today (A45), are
fetched from the bucket the same way. Object keys carry no
name, so each signed link sets the download's file name. The app signs through Google's
signing API as its own identity, with no private key of its own, so each
signature is a call to Google. A page therefore doesn't sign its thumbnails up
front: it points them at app addresses that check access and redirect to a
signed link, so the browser fetches them as they come into view and a page with
many files doesn't wait for many signatures. Links are signed for fixed time
windows and kept per instance, so within one a page gets the same link, the
browser reuses a thumbnail it already has, and the app doesn't call Google
again. A redirect to a signed link is private and cached no longer than the
link has left to live, never by the CDN: today's long cache headers on logos
(`project_settings.py`) and portfolio videos (`portfolio.py`) would otherwise
hand out expired links. Signed links show `storage.googleapis.com`: they don't work on our own
domain. The bucket needs a CORS rule for browser uploads (approved by Fabio with
the bucket, 14 Dec 2026), and the pages' Content-Security-Policy must allow
`https://storage.googleapis.com` where they reach it: `connect-src` for uploads,
`img-src` for thumbnails (checked again after the app's redirect) and
`media-src` for videos, in the painel, client and share pages
(`backend/web/painel.py`) and the portfolio page (`portfolio_page.py`). Portfolio photos keep going
through the app's resize path and the CDN cache.

**Thumbnails.** Drive makes previews today, PDFs included; Cloud Storage makes none. The app
makes them the first time a page asks for one, at the sizes the pages ask Drive for today (480, 960 and
2000 px on the long side, WebP), which also serve covers and portfolio photos in
place of Drive's thumbnails (`serve_stored_image`): images with Pillow, PDFs from their first page with
`pypdfium2` (PyMuPDF's AGPL licence would reach the app's source). A frame of each
video comes soon after phase 1, a to-do (it needs a video tool in the app's
image). A file without one shows the file-type icon; `make thumbnails` makes a
migrated office's before its switch. The server has 512 MB, so one file is drawn
at a time, in a process of its own that is stopped after 25 seconds and holds none
of the app's settings, and only originals up to 64 MB (28 Dec 2026).

**What the Drive-only rules become.** "Only files the app created" (`drive.file`)
no longer applies, so staff rename, hide, move and archive every file (A25, A31,
A34). Versions are `file_versions` rows, not `vN` parsed from names. Hiding and
archiving set `hidden_at` or `archived_at` on the file's row; nothing moves. There
is still no delete (A31): an archived file keeps its bytes. Deleting for real
comes only with an office leaving (section 24).

**Hidden and archived after the move** (Fabio, 9 Dec 2026: two dates, a file can be both).
"Ocultar do cliente" sets `hidden_at`: clients stop seeing the file, staff still
see it, marked as hidden, and "Mostrar ao cliente" clears it. A new "Arquivar"
sets `archived_at`: the file leaves the page for everyone and its name is free
again; a list of archived files restores one. A section has only `hidden_at`:
"Ocultar seção" takes it and its files off the page for everyone, as today, and
frees its name. A cover, logo or portfolio photo that is replaced or removed,
which Drive's trash takes today, is archived. The screens are phase 1's.

**What points where.** Covers, logos and portfolio media point at the file and
get its latest version. Share links keep the exact versions picked, as today
(A37): "Atualizar link" moves them to newer ones.
Comments are stored against the version they were written on. How the page shows
them (every version's comments labelled by version, or the current version's by
default with a tab for all) is decided later and doesn't change the storage.

#### Schema

Every table follows the repo's conventions: UUID `id`, `tenant_id` under the
tenant isolation already in place, `created_at` (and `updated_at` where rows
change).

**`file_sections`**: the one level of sections inside a stage, so renaming a
section changes one row and sections have an order. The migration flags any
deeper folder in Drive rather than flattening it.

| Column | Type | Notes |
| --- | --- | --- |
| `stage_id` | uuid → `project_stages` | not null |
| `name` | text | unique within the stage among sections not hidden |
| `position` | int | display order |
| `hidden_at` | timestamptz, null | "Ocultar seção" |

**`files`**: one row per file, logos and portfolio photos included, so no file is
ever loose. Renaming, hiding, archiving or moving a file changes this one row,
whatever its number of versions.

| Column | Type | Notes |
| --- | --- | --- |
| `purpose` | enum `project`, `cover`, `logo`, `portfolio` | what the file belongs to |
| `project_id` | uuid → `projects`, null | required for `project` and `cover`, empty otherwise |
| `stage_id` | uuid → `project_stages`, null | required for `project` only |
| `section_id` | uuid → `file_sections`, null | optional, and only within its stage |
| `name` | text | display name without extension ("Planta Térreo") |
| `extension` | text | lowercase ("pdf", "dwg") |
| `hidden_at` | timestamptz, null | hidden from the client |
| `archived_at` | timestamptz, null | archived |
| `created_by` | uuid → users, null | null for files brought over by the migration |

A database check keeps stage and section empty when there is no project. Name and
extension together are unique within a stage and section among files not
archived (`Planta.pdf` and `Planta.dwg` are two files, as today), so two
"Planta.pdf" can't sit side by side. The rule is for files in a stage; logos and
portfolio media have no place to clash in. Names compare exactly: the case- and
separator-blind matching of `vN` names (A25) is Drive's way of finding versions,
which rows don't need. Hidden and archived stay two dates: hidden means clients
can't see it, archived means it's out of the way, and a file can be both.

**`file_versions`**: one row per version. Its bytes, number and key never change once ready; what is learnt later (`sha256`, the backup's `drive_id` and `drive_synced_at`) is filled in afterwards.

| Column | Type | Notes |
| --- | --- | --- |
| `file_id` | uuid → `files` | not null |
| `number` | int | 1, 2, 3; unique per file; current = highest ready |
| `object_key` | text | `t/<tenant id>/v/<version id>`, unique |
| `size` | bigint | bytes, at most 500 MB |
| `content_type` | text | |
| `sha256` | text, null | computed by the migration as it copies, and for an upload when its thumbnail is made |
| `ready_at` | timestamptz, null | null while the browser uploads; pages show ready versions only |
| `created_by` | uuid → users, null | |
| `drive_id` | text, null | the Drive file it came from, or the backup's copy |
| `drive_synced_at` | timestamptz, null | the first days' backup: when this version reached Drive |

**`file_comparisons`**: before-and-after pairs (A46).

| Column | Type | Notes |
| --- | --- | --- |
| `stage_id` | uuid | the stage both files are in, held by the foreign keys |
| `before_file_id` | uuid → `files` | the before of one pair at most |
| `after_file_id` | uuid → `files` | the after of one pair at most |
| `title` | text | "Cozinha", read from `Cozinha (antes).jpg` on Drive |
| `before_label`, `after_label` | text, null | a side's label ("Projeto" in `Cozinha (antes - Projeto).jpg`); "Antes"/"Depois" when empty |

Each side stays a file of its own name, "Cozinha (antes)" and "Cozinha (depois)"
as on Drive, so the two never clash; the pair's title is the comparison's. As
today (A46), the app refuses a title already compared in the same place.

**Office settings**: two columns on the office.

| Column | Type | Notes |
| --- | --- | --- |
| `file_store` | enum `drive`, `bucket` | default `drive`; flipped on the switch evening. Migration 0061 named the second value `r2`; 0062 renames it, so a change of provider needs no schema change |
| `drive_backup` | bool | default false; an operator turns it on for a few days after the switch |

**References that change** from a Drive ID (text) to a row. Each new column sits
beside the old one during the move; the old ones are dropped only after both
offices have switched and been stable for a while, so switching back keeps
working. Where the new column would take the old one's name (`cover_file_id`,
`file_id`, `poster_file_id`, the logos'), the naming is open (section 24).

| Where | Today | Becomes |
| --- | --- | --- |
| `comments` | `item_id` | `version_id` → `file_versions` |
| `share_link_files` | `item_id` | `file_id` → `files` and `version_id` → `file_versions`, the version picked (A37) |
| `project_events` | `item_id` | `version_id` → `file_versions`: a "file published" event names the version, as today |
| `projects` | `cover_file_id`, `cover_folder_id` | `cover_file_id` → `files`; the folder goes away |
| `projects`, `project_stages` | `folder_id` | dropped after both offices switch |
| `office_profiles` | 3 logo IDs, `brand_folder_id` | 3 IDs → `files`; the folder goes away |
| `portfolio_photos`, `portfolio_videos`, `portfolios` | `file_id`, `poster_file_id`, `folder_id` | → `files`; the folder goes away |
| `project_files_seen` | file ID | dropped: a version's `ready_at` says what's new |

#### Phase 1: build the bucket path

The file tables above, the object store, and uploads, downloads and thumbnails
on the bucket, all behind the office's `file_store`. Every office stays
on `drive` until its own switch evening, so nothing changes for anyone while this
is built.

Built in parts (28 Dec 2026), each behind `file_store`:

1. **Show and download:** a bucket office's project page is read from the file
   tables, and each file opens by a short-lived signed link after the app's own
   check. Until the parts below exist, whatever else touches a bucket office's
   files (uploads, sections, moving, comments on files, share links, new
   projects and stages) is refused with a clear message, never sent to Drive.
   Hidden files are left off the page for staff too until part 4. Covers, logos
   and the portfolio still come from Drive.
2. **Uploads, new versions and sections:** up to 500 MB, sent straight to the
   bucket. An upload has its row from the start, not ready; a new file's waits
   archived, so it holds no name, and takes a free one when it is all in. A
   version's number is given when it starts; the same file sent again after a
   break goes on with that row, so no number is skipped (another file sent
   instead takes the next one). The browser reports the end; the maintenance
   pass finishes, 5 minutes on, what arrived unreported. The "file published"
   event names the version by its id in `project_events.item_id`, so
   `version_id` can wait for the change that moves the other references.
3. **Thumbnails**, made when first asked for, and `make thumbnails` for an office
   already copied. Covers and the portfolio use them when they move to the bucket.
4. **Renaming, moving, hiding, and archiving with restore.** A name another file has
   in that place is refused; a restored file takes a free one instead. "Arquivos
   arquivados", at the end of the page in edit mode, also lists the files of hidden
   sections, which would otherwise have no way back; one whose section is hidden
   returns to the stage itself. One hidden from the client stays so when restored.
   Showing a file again is not news: no email. "Ver como cliente" leaves hidden
   files out; they are marked while editing.

Still refused for an office on the bucket, each a change of its own before the
first switch: before-and-after pairs (making, editing, hiding, moving), creating
projects and stages, comments on files, share links, covers, logo and portfolio in
the bucket, and the operator dashboard's file counts. The example project shows
what offices have today, so it gets hidden and archived files with the first switch.

There is no double write. With two active offices, both working closely with the
team, a short planned switch per office is simpler than keeping Drive and the bucket in
step (Fabio, 9 Dec 2026): no copy into Drive on every write, no nightly comparison
and no third "both" mode. The way back is the first days' Drive backup, below.

Phase 1 is done when an office switched to `bucket` on staging works end to end:
upload, new version, rename, hide, move, archive, cover, share link, comments,
portfolio and logo.

#### Phase 2: the migration command

A command (`make migrate-storage TENANT=<slug>`, with `COPY=1` to copy, in `backend/commands/`) copies
one office's Drive files into the bucket and the file tables, checks every byte, and gives
the same result however often it runs. Per office:

1. **Walk the tree** from the office's root folder: projects, stages, sections,
   `_arquivados`, `_capa`, the brand folder, portfolio folders. Hidden and
   archived items are included, since nothing may be lost.
2. **Turn names into rows** with the same rules the page uses today: stage and
   section from the folder, one file per document and a version per `vN` name,
   comparisons (title and labels) from "(antes)"/"(depois)". Anything in
   `_arquivados`, or named with a leading `_` other than the folders step 1
   reads (`_capa`, `_marca`, `_portfolio`, `_arquivados`), gets both
   `archived_at` and `hidden_at`: both are "Ocultar do cliente" today, shown to
   nobody, so restoring one later doesn't show it to the client. Old `_project`
   metadata files are not copied. Two files claiming
   the same version of a document, which the page shows apart today, stay two
   files, each with one version; of two with the same name the second gets " (2)".
   The report lists them all, to be renamed in Drive before the switch: nothing
   joins them into one history afterwards (30 Dec 2026).
3. **Copy the bytes** not already in the bucket (matched by `drive_id`), streaming from
   Drive to the bucket without holding a whole file in memory. Nothing is converted
   (Fabio, 9 Dec 2026). No files are made straight in Drive (Fabio, 14 Dec 2026),
   so there should be no Google Docs, Sheets, Slides or shortcuts: anything
   other than a plain file or folder is listed in the report and not copied.
4. **Verify** each copy: its size, Drive's MD5 against the MD5 Cloud Storage
   records for the object (each is written in one upload, never composed from
   parts, so it always has one), and a SHA-256 computed while streaming. A mismatch is
   copied again, then reported if it still fails.
5. **Fill the new references** from the Drive IDs in the tables above (comments,
   share links, events, covers, logos, portfolio). The Drive ID stays in
   `file_versions.drive_id`.
6. **Report** files found, copied, skipped (already there) and failed, and the
   bytes, per project. `--dry-run` walks and reports without writing.

The office goes on working in Drive between runs, so each run leaves the tables
saying what Drive says then (review of 28 Dec 2026): files renamed, renumbered,
split or joined since are settled, not left for a person; a file, or a version,
no longer in its place is archived and hidden, never deleted; and a version keeps
its earlier copy until its new content is safely in. A version's `created_at` is
Drive's modified date, which pages show and "Atualizado" goes by. When part of
Drive can't be read, what was copied from there stays as it was and the report
says to run again: the office isn't switched on such a run. A cover, logo or
portfolio file that also sits in a stage's folder stays the stage's and is
reported: move it back in Drive, or choose it again, before the switch. The
command refuses to copy for an office already switched, as its staff then change
the tables themselves.

It is read-only on Drive (never renames, moves or deletes a Drive file);
idempotent, so it can be stopped, resumed and run again just before the switch;
throttled and retried within Drive's limits, one office at a time; and runs on
staging, with a copy of real offices' structures, before production. Two offices
with a few projects each are small enough to run it from a developer's machine.
There it acts as the environment's app identity (`portal-<env>@`): the offices'
Drive folders are shared with that identity, not with the person running it, and
it can't delete or overwrite in the bucket. The person needs Token Creator on
that account, to grant with Fabio's approval before the first run against real
Drive folders (not granted yet; the command reads and writes as the person's own
credentials until then, which works only for folders shared with them).

#### Phase 3: the switch, one evening per office

1. Agree the evening with the office, and ask them not to upload or change files,
   on the site or in the Unio Drive folder, during it.
2. Run the migration a last time. Its report must show every file copied, every
   checksum matching and no reference left without its new row. Its comparison
   mode then builds every project page twice, from Drive and from the bucket, and lists
   any difference in files, names, versions, sections, hidden items, comments or
   share links. The office switches only when there is none.
3. Set the office's `file_store` to `bucket`, turn on `drive_backup`, and check a
   project page, a download, a share link, the comments and the portfolio.
4. Tell the office it's done and that its Unio Drive folder is no longer where
   its files live. The folder stays as it is: Unio never deletes, moves or
   cleans up anything in an office's Drive (Fabio, 9 Dec 2026).

Without a double write, confidence comes from the checks before the switch: the
staging run, the checksums, the page-by-page comparison and the smoke checks.

Every place the privacy policy (`backend/web/legal.py`) says files stay in each
office's Google Drive ("Com quem compartilhamos", "Dados do Google", in both
languages) says instead that Unio stores them in Google Cloud, and the terms say
that Unio stores the office's files, in the same release as the first switch. No
office needs a particular region, and Google Cloud already hosts the app and its
database (Fabio, 14 Dec 2026, LGPD).

Once every office is on the bucket, these go away: the Drive connect step in onboarding,
the "files added in Drive" scan
(A10), the `drive.file` limits on renaming and moving, and the reader identity's
access (A04).

#### Drive backup for the first days

For a few days after each office's switch, while we're not yet sure of the new
path, a job copies new files and versions from the bucket into the office's Unio Drive
folder, as the way back (Fabio, 14 Dec 2026). It is not a feature: offices never
see it, an operator turns it on (`drive_backup`) at the switch and off once the
office is settled. A paid "back up to Google Drive" is a [future
idea](future-ideas.md).

- **One way, bucket to Drive.** The site never reads Drive after the switch, so
  nothing done in Drive can break Unio.
- **New files and versions only.** Each maintenance pass copies the versions
  whose `drive_synced_at` is empty into their stage folder, in today's layout
  (sections as subfolders, `vN` names), and stores each copy's Drive ID on its
  version row. A failed copy is picked up next pass. Renames, hides, moves and
  archives during those days do not reach Drive.
- **Never deletes or changes anything already in Drive.**
- It reuses the Drive code in the repo (`google_connect.py`, the office's
  `drive.file` grant).

#### Risks and rollback

The largest risk is a reference left on a Drive ID: a comment, share link or cover
that no longer finds its file. The migration's report counts these, and the switch
waits until there are none.

| Risk | What guards against it |
| --- | --- |
| A file added straight into Drive after the last migration run | Re-run just before the switch; uploads paused during the switch evening |
| A copy that differs from the original | Size, MD5 and SHA-256 checks; mismatches copied again, then reported |
| Version grouping changes (names that looked like one document) | The page's own rules; dry-run report reviewed per office before the switch |
| PDF thumbnails missing or slow | File-type icon until the thumbnail exists; a backfill for migrated files |
| A signed link shared outside | Download links expire in minutes, after the app's access check; an upload session writes only its own object, which no page shows until the app marks its version ready |
| Files deleted from the bucket by a bug or a mistake, once it is the only copy | Delete protection (Fabio, 14 Dec 2026), set up with the bucket before the first switch: the app's identity may create and read objects but not delete them, and Cloud Storage needs delete permission to overwrite, so every key is written once (a copy that fails its check is written again under a new version id; making thumbnails again skips the sizes already written, and a thumbnail is never remade under its key). Soft delete keeps anything deleted, by an operator say, restorable for 30 days |

**Rollback:** setting the office's `file_store` back to `drive` returns it to
reading its Drive folder as it was at the switch, plus what the backup copied:
new files and versions of projects that already had a Drive folder. Everything
else made since the switch is lost on the way back: renames, hides, moves and
archives (a file hidden since then shows again until hidden in Drive), projects
created since, new covers, logos and portfolio media, and share links, comments
and events whose files exist only in the bucket. Comments on copied versions map back
through `file_versions.drive_id`. So the way back is for the first days only;
after that, problems are fixed in place.

## 16. Branding, accessibility and language

Office details (P1b, 15 Oct 2026): name, contact email and logo live in a
per-office `office_profiles` table (with proposals, A42, also the office's
address, city, phone, WhatsApp and signing architect, asked in the proposal generator when
missing and edited in Configurações → Escritório) (not the shared `tenants` registry, which the
app only reads); the logo is stored in the office's Drive (`_marca`) and served
so nothing in it can run. Built (18 Oct 2026): a chosen logo opens a crop dialog
with its empty margins already trimmed, any shape, and "Remover fundo" when it has
a plain background; it goes up as a PNG. The pages size a logo by area, not height
(a 4:1 wordmark at the bar's usual height, squarer ones taller up to a cap, so the
bar never grows). An optional dark mode logo ("Usar o mesmo logo no modo escuro"
until one is chosen) shows when the page is dark. Pilot branding: office name, light/dark logo, accent color, bounded neutral palette,
contact details and one versioned portal template. Keep the current Alínea design
as one office configuration. Provide a preview and publish action for theme edits.
Validate colors and contrast; do not accept arbitrary script, CSS or markup.
Brand assets need size/type limits and safe rendering. Tiny uploaded brand assets
can live in a designated office Drive folder and be indexed like other approved
assets; avoid coupling them to publicly listed deliverable folders.

Use CSS variables/design tokens and component boundaries so another layout is
possible later without replacing backend services. Template version is explicit
per tenant. Theme choice must not change authorization, semantic document IDs or
file URLs. Support mobile, keyboard navigation, meaningful empty/loading/error
states, readable filenames and accessible focus/contrast from the first pilot.

Brazilian Portuguese is the default. Preserve English capability through explicit
locale arguments; never change global environment variables per request. Each
office has a language (`tenants.locale`, an enum of the languages the product is
translated into: `pt-BR`, `en`). **Supporting a language (A26)** means translating
the product's own text (buttons, headings, messages, error codes) and its built-in
options (project types, standard details, built-in stages and their
explanations; their texts are stored per language in the reference tables, see
section 7). What an office writes itself is shown exactly as typed and never
translated: an office writes in its own language. One translation catalog per
language is shared by the server (client pages, emails, calendar files) and the
staff app; no visible text is written directly into screens. Tests fail if any
interface text or built-in row lacks a translation in a supported language, and
the database refuses a built-in row without every language. Dates and
numbers format per language (17/10/2026 and 1.240 m² in Portuguese). Before
launch, audit a fully English test office for leftover Portuguese. Timezone
is per office. Long Portuguese labels, accents, duplicate filenames and non-Latin
names belong in fixtures. Template content and default stage descriptions are
versioned: updating defaults does not overwrite an office's edited project stages.

### Interface voice and wording

Use a calm, professional and approachable voice in both languages. Brazilian
Portuguese should sound natural without slang, chatty asides or unnecessary
exclamation marks. Keep labels short; use help text to explain the consequence
of an action and what to do next. Avoid internal jargon such as “card” when
“project” describes what the person sees. Use “atualizações” for project
notifications and “Tente novamente” for retries consistently. Do not promise
immediate or successful email delivery when updates may be grouped or delivery
may fail. Access, publication and storage explanations must match the actual
behavior. Preserve office-written content and keep equivalent meanings in both
translation catalogs when changing product copy.

**An example goes in the field, as its placeholder** (Fabio, 25 Oct 2026):
"Ex.: Marcenaria Silva", "Ex.: contato@escritorio.com.br". The hint under a
field says what the field is for or what happens with it ("Opcional. Ajuda a
lembrar para quem foi o link."), never only an example. A placeholder is never
the field's only label: it disappears as soon as someone types.

### Onboarding help: the project page tour and the example project

Agreed with Fabio on 18 Oct 2026 to try. His partners may still change the
example project, so keep it easy to remove. The project page (view/edit modes,
pencils, stages, files) needs help; the painel gets a short tour on demand
(revised 19 Oct 2026, below) whose last step leads to the example project.

**The menu shows you around.** Each area that has a tour offers it from its
account menu ("Ajuda" on the project page since 25 Oct 2026, "Ver o tour do
painel"; the painel's phone drawer too). On the painel the tour and the
example project fold under "Ajuda", opened in place (Fabio, 29 Oct 2026). The "?" buttons that did this in the staff bar and the painel's top
bar were dropped on 25 Oct 2026 (Fabio): the menus already held the same thing,
and the bars had little room on phones. The painel tour never starts on its own;
an archived project page doesn't offer its tour (it works in edit mode).

**Built (PR #73): the setup tour.** A staff member's first real project page
starts a Driver.js tour in edit mode: the view/edit switch, the pencils, the
first stage still open ("Marcar como concluída"), the stage's upload area and "⋯" file menu, and the page's link.
Steps whose part isn't on the page are left out. It runs once per account:
finishing or closing it sets `users.tour_seen_at` through `POST
/api/me/tour-seen`, and `GET /api/me` reports `page_tour_seen`. The account
menu replays it, and `make reset-tour TENANT= EMAIL= [ENV=staging]` resets it for
testing. Code: `frontend/src/client/Tour.ts`.

**Built: the static example project, with an "explore" tour.** Code:
`frontend/src/client/example/` (the fixture, the in-browser API, the tour and
its page); the page reads its files' addresses from `fileSource`
(`client/format.ts`), which the example points at its bundled files. Removing
it: that folder, its lines in `client/main.tsx` and `drive/FirstSteps.tsx`, and
the reserved address (a migration).

- **What:** a project page filled with fictional data in the browser. Nothing
  is in the office's Drive, nothing is saved, and it works before Drive is
  connected. Creating an example project in the office's Drive was considered
  and rejected: it writes files people didn't ask for and must later find and
  delete.
- **Where:** a fixed address, `/tour-projeto` on the office's own address
  (not `/exemplo`, so an office can still name a project "Exemplo"; Fabio, 18 Oct
  2026). It is served by the client page bundle, which renders `ProjectPage`
  with the fixture instead of calling `/api/pages/{slug}`. `tour-projeto` must
  become a reserved slug: add it to `RESERVED_SLUGS`, plus a migration for the
  `slug_not_reserved` check, as `0023_reserve_legal_slugs` did. Check first that
  no project already uses it. Revised 30 Oct 2026 (Fabio): Unio's home links to
  it, so it also opens on Unio's own address, `myunio.app/tour-projeto`, which
  belongs to no office: the page, and the link "shared" from it
  (`/share/exemplo`), are served without a tenant (`backend/web/home.py`) and
  show a fictional office, "Estúdio Vale Arquitetura"; on an office's address
  they show that office.
- **Kept up to date (Fabio, 30 Oct 2026):** the example shows everything a
  project page can show, so a feature added to the page is added to the example
  in the same pull request. `client/example/coverage.test.ts` fails when the
  page's API gains a field the example leaves empty, unless listed there with
  the reason; features that add no field (a new way to show something) are on
  the author and reviewer.
- **Who:** signed-in staff see the staff bar, with "Ver como cliente / Editar",
  so they can try edit mode. Revised 30 Oct 2026 (Fabio): visitors too (from
  Unio's home, signed out), without the bar's "Painel" link; edit mode offers
  them the built-in types, stages and details from a copy in the example
  (`builtins.json`, kept equal to the server's by a test).
- **Data:** a Portuguese fixture (AGENTS.md: demo data in Brazilian Portuguese)
  in `frontend/src/client/example/`. It has a name and type, description,
  details, who is responsible (A41), the accepted proposal's PDF (A42), a
  meeting, six stages with notes, and files in some stages: images from the
  bundled placeholder covers, PDFs shown with the sheet thumbnail, one DWG, and
  a document in its second version, "Atualizado", with the first kept (A25).
  Updates for the bell. A bundled cover.
- **Edits:** the page's calls go to an in-browser fake of the API, like the
  tests' `fakeApi`. Pencils, "Marcar etapa como concluída", the file menu and uploads change the
  page in memory, and a reload resets it. A banner says "Projeto de exemplo:
  nada é salvo". Downloads and "Abrir original" use the bundled files.
  Anything that needs the server (publishing, emails, the real cover upload) is
  disabled or shown as an example.
- **Tour ("explore"):** it starts on every visit and can be skipped (×, Esc,
  "Pular"). It shows where things appear for the client: the title and type,
  the description, the details, the meeting, the stage timeline, a stage's files
  and their preview, and the updates bell. For staff it ends by pointing back to
  Primeiros passos; a visitor has no painel, so their tour ends on "Experimente
  editar" (Fabio, 30 Oct 2026). It stores nothing.
- **Entry (revised 19 Oct 2026):** an invitation at the top of Primeiros passos,
  above the steps, with the example's cover: "Antes de começar, veja como fica a
  página de um projeto pronto" and "Ver o exemplo". It is not one of the steps
  the progress counts; at the top, a phone shows it on the first screen (the
  steps fill it). Once the steps are done, "Ver um projeto de exemplo" stays
  in the account menu and the phone's drawer (moved from the projects page,
  Fabio, 26 Oct 2026). The painel tour's last step also leads there. An empty
  projects list was considered and rejected: while there are no projects, the
  steps are on screen too, above it.

**Built: the painel tour.** "Ver o tour do painel" in the account menu and the
phone's drawer starts a short Driver.js tour: "Novo projeto", a project's card and its "⋯"
menu, Configurações and Primeiros passos, each left out when it isn't on the
screen. Its last step, "Ver o exemplo", opens the example project, whose own
tour then starts. It stores nothing and never starts on its own. Code:
`frontend/src/app/PainelTour.ts`; the tours share their look in
`frontend/src/ui/tour.css`.
- **Tests:** the fixture renders without network; edits change the page and not
  the server (no request leaves); the tour starts on each visit and can be
  skipped; `/tour-projeto` is reserved (a project can't take it) and is served on
  every office's address.

## 17. API and error conventions

Client-facing routes serve the client page's shell, with its preview tags and
status (A20); the page reads a public JSON API (`/api/pages/...`) that returns
only what that page may show, behind its password.
Staff administration is the React staff app (A20), which uses JSON endpoints under
`/api/` for everything: project editing, file browsing, uploads, operation
progress and settings. Administrative endpoints require a staff session and a
CSRF token on every state-changing request, even when a project is public.
Staff-app routes under `/painel` only return the app shell; they never carry data
or authorization decisions of their own.

The main groups of routes (checked against the code on 10 Nov 2026). The full
contract of the JSON API is `frontend/src/api/openapi.json`, regenerated by
`make api-types`; routes that serve files or pages rather than JSON are left out
of it (the main ones are below; all are in `backend/web/`). An office's routes
resolve the office from the host.

| Routes | Behavior |
| --- | --- |
| `GET /{slug}` | The client page's shell: resolve the project from the slug (an old address redirects), with its preview tags; "not found" for drafts and unknown addresses (A20). Staff get the edit bar (A24) |
| `GET /api/pages/{slug}`, `POST /api/pages/{slug}/unlock` | The page's content, only what it may show (its `last_update` from the project's events, A28); the password check issues a cookie scoped to that project (section 6) |
| `GET /api/pages/{slug}/files`, `…/files/{key}`, `…/files/{key}/thumb` | The stages' files listed live from storage (A10), then one file streamed (in parts, with Range) or its thumbnail, each after checking the project, access and that the file is still listed; an older version is a file like any other |
| `GET /api/pages/{slug}/meeting.ics`, `…/cover`, `…/proposal.pdf` | The meeting as a calendar file in the office's time zone, the cover, the accepted proposal; same access checks |
| `POST /api/pages/{slug}/files/{key}/hide`, `…/move`, `…/comparisons/{key}/…` | Staff file actions from the page: "Ocultar do cliente" (A31), move to another stage or section, comparisons |
| `POST /api/pages/{slug}/subscribe`, `…/shares…`, `GET /api/share/{token}…` | Client email sign-up (A32); share links, their files and "Baixar tudo" (A37) |
| `GET, POST /api/projects`, `GET /api/project-types` | The painel's list; all-or-nothing creation with a creation key (A07); the creation dialog's types and stages (A27, A44) |
| `PATCH /api/projects/{id}`, `PATCH …/content`, `PUT, DELETE …/meeting`, `PUT, DELETE …/cover` | Tenant-bound edits with row-version conflict detection: settings (name, address, access, recipients), description and details, the meeting, the cover |
| `POST …/stages`, `PATCH, DELETE …/stages/{n}`, `…/move`, `PUT …/stages/order`, `PUT …/stages/{n}/completion`, `PUT …/completion`, `PUT …/stages/{n}/notes` | Stages: add, rename, remove, reorder, complete or reopen one (A30), complete the project, notes. `POST …/progress`, the pre-23 Oct 2026 route kept for one release for tabs on the old build (A30), is removed since: see the [changelog](decision-changelog.md) |
| `POST …/stages/{n}/uploads`, `…/uploads/check`, `…/uploads/failed`, `…/folders`, `…/folders/rename`, `…/folders/hide` | Uploads straight from the browser to Google (A31), the "nova versão de…?" check (A25), a failed send logged with its context; a stage's sections |
| `…/proposal…`, `/api/proposals`, `/api/proposal-presets`, `/api/proposal-defaults` | Proposals (A42) |
| `/api/portfolio…` | The office's portfolio (A45) |
| `/api/session`, `/api/me…`, `/api/password…`, `/api/auth/google/…`, `/api/email-confirmation`, `/api/join…`, `/api/support-session` | Staff sign-in, account, password reset, Google sign-in, joining (section 5, A36) |
| `/api/office…`, `/api/team…`, `/api/drive…`, `/api/onboarding`, `/api/tenant` | Office settings and logos, the team and its invites, the storage connection (section 9) |
| `/api/admin/…`, `/api/office-signup/…` | Unio's operator dashboard on Unio's own address (A38, A44) and office signup links |
| `POST /internal/maintenance`, `GET /health` | The maintenance pass Cloud Scheduler calls every 10 minutes (A09), the health check |

Never built: a durable provisioning operation (creation is all-or-nothing within the
request, A07), operation progress, a manual sync request, and Drive or email
webhooks (`/integrations/…`): files are listed live (A10) and the maintenance pass
scans for new ones.

Never accept a caller-supplied tenant as authority. Resolve it from the host/session
and verify every resource. Use consistent error codes: validation, conflict,
connection needs attention, quota exceeded, provider unavailable, file unavailable.
Show clear messages in the office's language and a support/request ID. The API
returns only the error code (`{"error": "<code>"}`, every code listed in the
OpenAPI schema; a conflict over office content may add `conflict_name`, such as
the project that has an address) and the request ID in `X-Request-ID`; the staff app translates the
code and never builds its own text from provider details. Redact provider details
that contain credentials or private filenames from shared logs.

## 18. Local testing now and in the new architecture

### Current repository: runnable without Google

The current suite has 80 Python tests and eight browser test files. The initial
review found the local environment missing declared PyMuPDF and undeclared
Playwright/browser setup. This work adds pinned Playwright tooling, a lockfile,
and a combined isolated runner:

```bash
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt
npm ci
npm run browsers:install
.venv/bin/python -m tools.test_local
```

The runner ignores `.env`, uses fictional in-memory data and temporary folders,
and starts/stops its browser-test servers on available ports. Python integration
fixtures also select available ports. It preserves manually running servers and
`local-test-data/`. Browser tests include a realistic in-progress standard project
and custom office logo. Subsets: `--python-only` and `--browser-only`.

Manual UI testing still follows `run_local.py test --reuse-data` or authorized
`--regenerate-data`. Existing data is backed up before regeneration. This manual
workflow and its Portuguese/English intent instructions are in `docs/old-app.md`.
Automated tests never prompt for regeneration or alter a developer's dataset.

The suite is for the **current** app. It does not yet test a multi-tenant database,
Google user OAuth writes, job queue or real email delivery because those features
have not been implemented. Browser tests deliberately block external webfonts
and test fallback layout. Live-font rendering is a separate visual check.

### Target: all application behavior locally, real provider proof separately

Use PostgreSQL of the selected production major version in a local container
(or a dedicated local installation), migrations, fake Google/OIDC endpoints,
collecting email adapter, virtual clock and deterministic worker drain command.
The first backend slice adds a single local orchestration command. Do not claim
that proposed command exists until implemented. Local environments have unique
DB names/volumes; a test safety check refuses a production URL or a nonlocal DB
unless an explicitly designated disposable-test configuration is provided.

Staff app (A20): component tests with Vitest, type checks against the generated
OpenAPI client, and Playwright tests against the **built** bundle served by
FastAPI, not only Vite's dev server. The local orchestration command starts both.

Run the actual FastAPI services, SQL repositories and worker code against those
local components. Mock at provider boundaries, not every internal service call.
The fake should implement both read and write identities and deliberately deny
external-file writes when the selected capability scenario requires it. Include
pagination, duplicate/out-of-order events, quotas, token refresh errors, timeouts
before/after provider side effects, moved-out files and missing revision bytes.

A local fake proves our behavior under a stated Google contract. It cannot prove
that Google's servers grant a scope, emit a particular change, permit a download,
or enforce an organization's sharing policy. Keep those live tests clearly
separate and opt-in, with dedicated sandbox accounts and folders. Fabio's current
account/MFA delay blocks those tests, not the local design/implementation stream.

Required acceptance matrix for the new backend:

| Area | Local scenarios and assertions |
| --- | --- |
| Tenant boundary | Two offices, same project/file names; wrong host/IDs/cookies, API, download, thumbnail, export, search, worker and cache all deny cross-office access |
| PostgreSQL | Runtime-role RLS, composite FKs, missing context, connection reuse, migrations from empty and prior schema, constraints and concurrent updates |
| Public/password | Public works anonymously; password applies to every content path; rotation/revocation, CSRF and rate limits |
| Staff login | Fake OIDC state/nonce/PKCE, invitation match, replay, wrong tenant, revoked member, multiple offices |
| Provisioning | Failure after each side effect/checkpoint; retry, double submit, cancellation with user-added files, lease expiry |
| Drive capabilities | Reader sees external upload but writer denied; shared-drive flags; reconnect; both paths disabled on disconnect |
| Sync | Baseline race, pagination, cursor replay, partial scan, move/rename/delete, shortcut escape, daily repair |
| Versions | Explicit upload revision, external grouping suggestion, duplicate names, old bytes unavailable, current pointer and concurrent edits |
| Preview/download | Range requests, large streams, client disconnect, unsafe MIME, upstream timeout, unavailable preview and authorized fallback |
| Notifications | Virtual-hour batching, dedupe, withdrawn file, unsubscribe before retry, ambiguous provider response, bounce, import suppression |
| UI | Two different brands/locales, mobile 320px+, keyboard, upload progress/errors, reconnect banner, public/password forms; staff app deep links and reload on any `/painel` path, stale-bundle behavior after a deploy |
| Recovery | DB restore to isolated environment, job replay, kill worker, retry without duplicate published project/mail |
| Operations | Spending/usage metrics, failure redaction, no real credentials/recipients in test mode |

Keep generator scripts as the source of fictional defaults. Add two visibly
different offices and edge-case projects as the architecture is introduced.
Update generator, exporter, regeneration version inputs, folder adapter and tests
when required. Do not copy real customer documents into fixtures or recorded HTTP
responses. Contract fixtures derived from real sandbox tests must be sanitized.

### Visual variants: the preview page

Agreed with Fabio (20 Oct 2026). The client project page's preview is built:
`/painel/previa` (`frontend/src/client/preview`, served by
`backend/web/painel.py`). Other pages can get one later. For UI review, one page shows
the real client project page with fictional data and a control panel to change
that data live, so anyone can see how each combination looks without creating
projects. It checks looks only: nothing touches the server, Drive or the
database.

- **Reuse the example project** (`frontend/src/client/example`: `fixture.ts`,
  `exampleApi.ts`, `ExampleApp.tsx`): it already renders the real page from
  data in the browser. The preview page builds its data from that fixture plus
  the panel's settings; the page components themselves are not forked.
- **Controls, at least:** cover photo on/off; description none, short, long
  (with a length slider); meeting none, short name, long name; number of
  stages, of files per stage and of project details; long file and stage names; client emails
  present or missing; staff view vs client view; light/dark; phone/desktop
  width. Adding a control later is a small change in one place.
- **Where it runs:** locally (`make dev`) and on staging, not in production
  (404 there). Staff only on staging: others go to the sign-in.
- **Phone width:** the page is drawn in a frame of the same address
  (`?frame`), which the panel sends each change to. Only this address may be
  framed, and only by its own site.
- Shareable: the settings live in the address, so a link reproduces a
  combination. `make screenshots` shoots a few (`08-previa-*`) by address.

## 19. Build, review and release process

Recommended flow:

```text
feature branch → reviewed pull request → protected main
             → immutable build → isolated staging verification
             → Fabio approval → promote same build to production
```

Use `codex/` branches for implementation. Require PR approval from Fabio for
changes authored by his friend or an AI agent, and required status checks before
merge. Add CODEOWNERS for tenancy, identity, migrations, storage and deployment.
Verify that the repository's GitHub plan actually supports the required private
repository/environment approval features. A label saying “protected” is not a
substitute for configured protections and permissions.

Permanent beta/release branches are optional, not necessary for beta and live
websites. Prefer a production tag or release record pointing to the approved
artifact. If a separate release branch is useful organizationally, it should
point to the already-tested commit; avoid merging new changes during promotion.
Staging fixes return through main. Never build a different artifact for release
and assume staging's test result applies to it.

CI for every PR: dependency install from reviewed lockfiles, Python tests,
Chromium tests, target PostgreSQL integration tests, migration checks and a
production-image build/start smoke test. Pin Python to the production 3.13 line
and use a supported Node LTS for test tooling. Introduce a Python dependency lock
as the new backend is scaffolded; the current broad requirements are not yet a
fully reproducible production dependency set. Node builds the staff app (A20)
and runs browser tests; it is never part of the production image. CI also runs
the staff app's lockfile install, type check, unit tests and production build,
and fails when the generated API client is out of date. Build/start checks must
exercise the new Uvicorn entry point, the served staff app bundle and streaming
behavior rather than reuse a passing legacy Gunicorn check as evidence for the
FastAPI deployment. The new service's `Dockerfile` must not change how the legacy
site deploys before cutover (section 4).

Staging is a distinct service, database, Google connection and email sink.
It must not share production refresh tokens, Drive roots or job queues.
Use explicit environment identifiers in configuration and visible staff banners.
Database migrations run once in a release step, never opportunistically in every
web process. Use additive expand/migrate/contract changes and keep the previous
application version compatible during the rollback window. Destructive migration
steps require separate review and a verified recovery plan.

Tests, approvals and staging verification can be automated. Deploying, merging
and pushing still require the user's explicit authorization under `AGENTS.md`.
No direct ad-hoc Google Cloud deployment from a development session.

## 20. Migration of the existing office

1. Inventory legacy folders, `_project` metadata, stage notes, meeting fields,
   public URLs, file IDs and current visibility. Produce a read-only dry-run report.
2. Resolve duplicate slugs, missing configuration, broken shortcuts and incomplete
   stage definitions with the office. Do not guess away meaningful data.
3. Create the tenant, map `alineaarquitetos.com` to it (A23) and bind its existing
   Drive folders. Import metadata; current `/{slug}` links keep their slugs (A22),
   so they work unchanged. Keep original files in place for the first migration.
4. Import filename-based grouping as proposed document associations; review
   ambiguities. Preserve old labels but do not fabricate historical file contents.
5. Run initial indexing with all historical notifications suppressed. Compare
   project/file counts and a sample of actual authorized downloads/previews.
6. Run new backend as a shadow/staging view, with its own DB and no customer email.
   For real data, obtain an explicitly approved read-only test connection.
7. Agree a short metadata-edit freeze; import final changes and check parity.
   Do not dual-write `_project` files and SQL indefinitely.
8. Switch the office only after owner review. Preserve/redirect old URLs, keep a
   snapshot of imported metadata and retain the old deployment temporarily.
9. Observe sync/download/auth/notification health; enable real notifications only
   after baseline is established and recipients confirmed.

Rollback has two cases. Before any new-backend writes, reverting traffic to the
old deployment is relatively simple. After SQL-only metadata or new revision
associations have changed, the old app is no longer a lossless representation.
Freeze mutations, export/reconcile those changes or roll back to a compatible
new-backend build; do not blindly point customers to stale metadata. Raw Drive
files remaining intact does not mean the whole product is safely rolled back.

Moving an office's files from Drive to the bucket (A50) is a separate migration with its
own command, checks, switch evening and rollback: see section 15.

## 21. Operations, privacy and recovery

Expose office-facing read/write connection health, last successful sync, pending
creation operations, notification failures, and storage/quota information when
Google supplies it. Missing quota data means “unavailable”, not zero or unlimited.
A 403 may be permissions, policy or quota; show a useful action without claiming
every failure is an expired login. Office owners can reconnect, pause notifications
or request support. Platform operators can inspect redacted operational state.

Track request/operation IDs, tenant IDs, job age/retries, sync lag, downloads,
email acceptance/bounce, errors and bandwidth. Do not log file bytes, passwords,
OAuth/session tokens, entire provider responses or unnecessary client names.
Audit sensitive actions and explicit support access. Start with short documented
log retention and review it before paid onboarding.

Built (22 Oct 2026, Fabio): email alerts for the live site, applied from
`deploy/production/monitoring/` with `make alerts` (README, "Alerts"): any ERROR
in its logs (one email an hour at most), and no maintenance pass finished
for 30 minutes. Both rely on Cloud Monitoring's free allowances. Not yet: uptime
checks, a 5xx-rate alert, a billing budget alert, bounce tracking, and showing
notification failures to the office.

**Operator dashboard (A38, agreed 26 Oct 2026).** The "Platform operator" of
section 5's role table gets its tools at `myunio.app/admin`:

- **Access.** Google sign-in; an email outside the deployment's allowlist
  (`OPERATOR_EMAILS`) is refused. Operator sessions are separate from office
  staff sessions (another cookie, never valid on an office's address), short
  lived, and every request is checked against the allowlist again. The pages
  answer only on Unio's own host.
- **Data access.** The app's database login stays bound to one office by the
  isolation policy, and the dashboard reads with it office by office, each read
  scoped to that office as a request is (revised 26 Oct 2026: stricter than a
  login that sees every office, and needs no new privileges). The lifecycle
  actions (creating, suspending, deleting offices) use a separate database
  login with only the privileges they need (a schema and infrastructure change,
  approved separately before it is built). Counts and
  health only: no file names, project texts, client names or email addresses
  of clients.
- **Slice 1, read-only.** Offices: name, addresses, created, owners and staff
  (confirmed or not), projects (active, archived), Drive connection state, last
  staff activity, client emails sent, share links and downloads. An office's
  page adds Drive health, pending invites and its recent errors from the logs.
  A support-ID lookup finds the log line behind the code a client sees.
- **Slice 2, actions.** Create an office (name, address) and print its owner
  link; a new owner link; suspend an office (its painel and pages answer as
  unavailable; reversible); delete a suspended office, typing its name to
  confirm, which removes its data on our side and never its Drive files. Every
  action is written to an operator audit log (who, what, which office, when).
- **Site settings (A44, Fabio, 3 Nov 2026).** A "Configurações" tab beside
  "Escritórios", with a side list of sections, holds what is set for the whole
  site rather than per office: for now the built-in project types and stages,
  their names and descriptions (Portuguese and English), which stages each type
  lists and ticks, their order, new ones, and hiding. A change that reaches
  existing projects is confirmed after a red warning with how many it changes.
  Written with the operator login (rights on `project_types`,
  `stage_definitions` and `project_type_stages` only) and audited with no office.
- **Usage additions (Fabio, 26 Oct 2026).** Show current project completeness,
  setup and share-link status/usage from existing tables, without link tokens,
  labels or client content. File statistics load only on an explicit button:
  current client-visible files (all listed versions, including archived projects),
  known bytes, unknown-size count and type breakdown; Google account quota is
  separate. Show the measurement time, do not persist summaries, and do not
  silently present partial scans as complete. File types describe current files,
  not historical successful uploads. PostHog links open office-filtered views;
  transfer events count application-served bytes, with previews and downloads
  distinguished, and no file names. No usage tables. Lifecycle actions require
  an audit event in the same transaction; the audit browsing UI can follow later.
  The audit table and limited lifecycle permissions are approved for implementation;
  deploying them was approved on 26 Oct 2026 (Fabio): one operator login per
  environment, reached through a second proxy (docs/infrastructure.md).
- **Slice 3, PostHog.** Offices as PostHog groups for usage trends (building on
  PR #106); the office page links to its PostHog view.
- **Built, slice 1 (26 Oct 2026):** `backend/web/admin.py`,
  `backend/operators/` and `frontend/src/admin/` (its own bundle, `admin.html`).
  `OPERATOR_HOST` is `myunio.app` in production and `staging.myunio.app` on
  staging, where that address also serves Alinea (only `/admin`,
  `/api/admin/*` and the sign-in return skip the office there). Sign-in is Google
  OpenID Connect with state, nonce and PKCE kept in a signed cookie of the
  browser that started, through the Drive OAuth client for now (its return
  address `…/api/auth/google/callback` registered on both clients). The operator
  session is a signed cookie for that host (8 hours, its own CSRF token),
  checked against `OPERATOR_EMAILS` on every request; there is no session
  table, so signing out ends it in that browser and removing an email ends it
  everywhere. Counts are read office by office with the app's login, scoped like
  a request: no login that sees every office. Logs open in Cloud Logging's
  console with the search filled in (a support code, or an office's errors by its slug or ID),
  read with the operator's own Google access; the app gets no log permissions.
  Locally (and in the browser tests), `localhost/admin` offers an allowlisted
  email without Google; the server refuses that anywhere deployed.
- **Support access (A43, 30 Oct 2026).** From an office's page, "Entrar como
  administrador(a)" or "Entrar como equipe" signs the operator's browser in to that office's
  painel as its hidden "Suporte Unio" account for that role, for 1 hour, after
  auditing the entry. This is section 5's "explicit audited support action": the
  only way an operator sees an office's content. The audit is written with the
  operator login; the account and its one-time link are written with the app's
  login, scoped to the office like a request, so the operator login gains no
  privileges on office tables.
- **Then, Google sign-in for offices** (Fabio, 26 Oct 2026: right after the
  dashboard's, reusing its Google client): the shared return address on Unio's
  host and the single-use hand-off to the office's own address described in
  section 5, so one registered address serves every office and domain. Accounts
  stay per office; Google signs in an existing account by its verified email
  and never creates one by itself. Sign-up and owner links may offer "Continuar
  com Google" instead of a password and the code. Passwords keep working. It
  asks Google only for name and email; connecting Drive stays separate.

Managed DB backups and point-in-time recovery must be enabled on a suitable plan.
Initial proposed objectives: recover at most 24 hours of metadata loss for the
friendly pilot and restore within one working day; tighten to at most one hour
of metadata loss and four hours recovery before paid rollout if the chosen
provider/configuration and staffing can support it. These are internal targets,
not customer SLA promises. Prove restoration into an isolated environment before
first customer migration. Encrypt backups and include project/access/version data,
not just the rebuildable file index.

Drive is the office's file store, not an application-controlled backup guarantee.
Document what an office should retain and what happens if it deletes files,
loses its Google account or removes sharing. Export project metadata and folder
bindings in a usable format so an office can leave without losing product-owned
information. Avoid claims that we “never process customer files”: streaming and
previewing still process their content.

Disconnect immediately blocks our application access and cancels queued work;
revoking OAuth and removing the reader's sharing grant are distinct cleanup
steps. Offboarding must not delete office-owned originals by default. Define
retention and removal of metadata, previews, logs, tokens and backup copies;
explain delayed backup expiry. Have a human-reviewed privacy/data-processing
agreement suitable for the actual customers and jurisdictions, including Brazil.

Unio's public homepage is at `/`, with the product logo, a description of the
project portal, a link to the example project and a short note on Google Drive
(the files stay in the office's Drive; Unio creates and organises the project
folders), linking to the privacy policy, which explains the access in full
(revised 30 Oct 2026, Fabio: a line, not a section). It is served as
static HTML and CSS without sign-in, JavaScript, tracking or a tenant lookup
(`backend/web/home.py`). Its two named assets also bypass tenant resolution;
staff and project routes still require it. The page links to the existing legal
pages and contact address. Before submitting Google's OAuth verification,
publish it on `https://myunio.app/`, verify domain ownership, and set that exact
homepage and `https://myunio.app/privacidade` on the consent screen. The public
page alone does not configure OAuth, publish a deployment or guarantee approval.

Unio's privacy policy and terms of use are at `/privacidade` and `/termos` on every
address, `myunio.app` included (`backend/web/legal.py`; Google's OAuth consent
screen links them). Each office is the controller of what it publishes about its
clients and Unio processes it on the office's behalf; Unio is the controller of
staff accounts, logs and the Google grant. Unio is run informally for now (no
company); the texts still need the human review above before more offices join.

Operational runbooks should cover: revoked writer, unshared reader, missing root,
quota full, sync lag, stuck provisioning, duplicate-send investigation, provider
outage, compromised token, restore, tenant suspension and migration rollback.
Include a system-wide and per-tenant pause for notifications/writes while preserving
safe reading where possible. Make those operational controls audited and explicit.

## 22. Pricing and pilot feedback

Start with a small number of understandable project-count tiers. Define an active
project as one that accepts new work and updates; archived projects remain
viewable under their existing access policy but cannot upload/send updates until
reactivated. Confirm this definition with pilot offices before tying it to billing.
Archive is not deletion, and it should not surprise clients with broken links.

Store plan entitlements centrally and enforce them in services, not scattered
UI conditions. Keep manual plan assignment and invoicing for the pilot. Track
responsible professionals from the start if useful, but defer charging separately
for that dimension until demand makes it worthwhile. Do not build billing,
seat management and a complex permission product merely to support hypothetical
tiers. Bandwidth/support may influence margins even if project count remains the
customer-facing price axis.

Measure time to onboard, reconnect incidents, weekly active staff, client visits,
repeat project use, uploads from website versus Drive, support minutes, download
volume and willingness to pay. Friendly free users are useful for usability and
reliability; they do not alone validate pricing. The 10–20 paid early users provide
that next experiment. Ask what caused confusion, what work the portal replaced,
and whether the office would be disappointed to lose it.

## 23. Implementation slices and rollout gates

Use small end-to-end slices with reviewable PRs. The step-by-step breakdown of
these slices, with each step's engineering decisions, is
[`rewrite-steps.md`](rewrite-steps.md); product decisions stay in section 2. Effort ranges below are planning
hypotheses for AI-assisted work, not a promise about calendar availability.
Several steps can happen in one focused session; permission setup, observation
and external failures do not shrink simply because code generation is fast.

| Slice | Concrete deliverable | Exit evidence | Rough focused effort |
| --- | --- | --- | --- |
| 0. Baseline | This decision doc and repeatable current local tests | Python/browser suite runs without Google; open issues recorded | Current work |
| 1. New foundation | New FastAPI factory and Uvicorn entry point, local PostgreSQL, migrations, tenant routing, fake identity, two offices; staff app skeleton (Vite + React + TypeScript) served at `/painel` from the two-stage image | Wrong-host/ID tests; runtime-role isolation; production image boots locally and serves the staff app shell | 1–2 days |
| 2. First useful vertical slice | Public/password project page at `/{slug}`, DB metadata, reused UI, read adapter and legacy import; staff bar on the page | Two branded offices; password protects every content endpoint; migration dry run; `alineaarquitetos.com` resolves to its office | 2–3 days |
| 3. Project creation + editing | Minimal creation (pilot: within the request, A07); painel project list/settings and page edit mode for details, stages, progress, meeting (A24) | Crash/retry matrix; no duplicate creation; edits visible on the client page; row-version conflicts handled | 2–3 days |
| 3b. Uploads + versions | Per-stage upload on the project page, resumable upload, version prompt and "send new version" (A25), capability-aware listing | Same-name upload becomes next `vN`; originals untouched; progress and failure UI | 1–2 days |
| 4. Sync + versions | Versions from names, "Enviar nova versão", preview fallback | External upload/overwrite/move scenarios; old-content honesty | 2–3 days |
| 5. Notifications + operations | Outbox, batching, recipients, email sink, health panel, restore runbook | Virtual-clock/retry tests; restore exercise; no historical spam | 1–2 days |
| 6. Live Google + staging | Real OIDC/OAuth, read/write matrix, sandbox files, build promotion | Documented pass per supported account type; correct degraded modes | 1–3 days plus account wait |
| 7. First office then five | Migration, monitored first office, sequential friendly onboarding | Owner approval, stable behavior, feedback addressed before broadening | Observation-dependent |

These total roughly 9–16 focused engineering days after the baseline if most
assumptions hold. They can compress with effective AI and overlap where safe;
re-estimate after slices 1–2 using actual progress. At variable part-time capacity,
calendar duration may differ substantially. Prefer an earlier read-first pilot
if the useful client experience is ready before website editing of external
Drive files. That is a conscious scope choice, not hiding unfinished management.

Design input: a clickable prototype of the painel and the page edit mode
(14 Oct 2026, carte-blanche design pass) is the reference for slices 2–3b;
record its decisions here once reviewed.

Immediate implementation order while Google access is blocked:

1. Review this decision register and choose any changes to product defaults.
2. Scaffold new backend and real local PostgreSQL; establish two-tenant tests.
3. Port a single client project page using DB metadata and the fake storage adapter.
4. Add optional-password access across every resource path.
5. Implement project provisioning with fault injection, then explicit revisions.
6. Add sync/publication and the virtual-clock email pipeline.
7. Once Google access returns, run the live matrix and adjust only the adapter or
   unsupported UI capabilities where possible.

Release gates:

- **Local foundation:** both offices isolated under realistic DB roles; no hidden
  production credentials; current UI parity and happy/failure paths automated.
- **First office:** one supported real Google configuration, verified client
  download flow, approved migration, backups/restoration, notification sink,
  clean build and reviewed release.
- **Five friendly offices:** demonstrated stable sync/reconnect, usable support
  diagnostics, correct digest behavior and known download cost per office.
- **Paid early users:** measured usage/pricing, repeatable onboarding, retention
  terms, stronger recovery target proven, billing process, release protections,
  support ownership and no unresolved tenant-boundary defects.

## 24. Remaining decisions that should stay explicit

The architecture can proceed without reopening the agreed core. These smaller
choices need an owner before their corresponding feature ships:

| Question | Proposed default | Needed by |
| --- | --- | --- |
| Database instance size/backup retention | Cloud SQL, smallest shared-core instance (A16); confirm price, backups and point-in-time recovery at creation, then prove a restore | Infrastructure purchase |
| Background dispatch technology and refresh interval | In-app maintenance every 10 minutes for the POC (A09); add a queue/worker when needed | Maintenance implementation |
| Timer setup | Prefer Cloud Scheduler within account-wide free allowance; local cron is the alternative | Confirm allowance and cadence before setup |
| Detail presets and stages | Built in (A26, A27): Localização, Área do terreno, Área construída, Área total, Início, Previsão de entrega, Responsável; 15 built-in stages, each project type ticking its usual ones, with descriptions per type (operators edit them since A44) | Slice 3 |
| Custom project details and types | Not in the pilot (A27). Before migrating the first office, list the detail labels its existing `_project` files use; any outside the built-in list becomes a built-in or is mapped, so migration drops nothing | Before migration (section 20); custom details after pilot feedback |
| Editing on the project page and in the painel | Build editing components once in React and load them onto the client page for signed-in staff only, sharing the painel's components and API validation, rather than implementing both editing experiences separately | Step 1.6 (affects how `frontend/` is built) |
| "Precisa de você" (projects needing staff action) | Left out of the pilot; re-evaluate project-level triggers later (broken folder binding, bounced client email, version clash, unreadable file). Office-wide problems such as a lapsed Drive connection are an office notice, and failed creation is part of the creation flow (A07) | After pilot feedback |
| Office tagline | Optional office setting (e.g. "Do primeiro traço ao espaço vivido."); can be left out at first | Branding settings |
| Painel file manager | Not in the pilot unless per-stage uploads prove insufficient (A24) | After pilot feedback |
| Staff app building blocks | Evaluate SVAR React File Manager, Uppy and the Google Picker (section 11) against a custom screen | Slice 3 |
| Password setter | Office owner/member; viewers cannot change it | Access UI implementation |
| Digest semantics | Trailing 45-minute quiet period with a 2-hour maximum hold; quiet period configurable 5–120 minutes | Confirmed for the pilot by Fabio, 16 Oct 2026 (A32); revisit with the first office's real upload sessions. The per-office setting is deferred: the pilot uses one value for every office, set in the operator dashboard's "Configurações" → "Avisos" (A48; 45 minutes and 2 hours by default) |
| External file write limitations | Settled by A50: on the bucket staff change every file; until an office's switch, say where to make the change (A34) | Each office's switch |
| Revision retention promise | Settled by A50: every version is its own `file_versions` row and object, never changed once ready; overwritten Drive history was never promised | Versioning UI copy |
| Download model | Settled by A50: a short-lived signed link to the bucket after the app's access check; the streaming proxy (A11) only while an office is on Drive | Phase 1 of the move |
| Cloud identity operations | Settled by A50: the app reaches the bucket as its own Cloud Run identity, with no access key and no reader identity; an office with the Drive backup uses its own grant | Each office's switch |
| Account configurations officially supported | Personal My Drive first, each Workspace type after proof; no longer needed once offices are on the bucket (A50) | Each office onboarded before the move |
| Paid tier limits and archive behavior | Active projects primary; manual billing initially | Paid rollout |
| Who may generate proposals and see fees | Every staff member for now (A42); owners only may come later | After pilot feedback |
| How a file's comments show across versions | Stored against a version (A50); the page shows every version's comments labelled by version, or the current version's with a tab for all | Phase 1 of the move to Unio's bucket |
| When the old Drive ID columns are dropped | After both offices have been on the bucket and stable for a while (A50) | After the second switch |
| Removing a stage whose files are in the bucket | The database refuses while it has files or sections. Proposed: its files and sections are archived with it, as Drive keeps a removed stage's folder | Phase 1 of the move to Unio's bucket |
| Names of the new file references beside today's Drive-ID columns | Today's text columns renamed `<name>_drive_id` (e.g. `cover_drive_id`) in the change that adds the new ones, so the new columns take the final names and nothing is renamed again when the old ones go | The first change that adds a reference (phase 1) |
| An office's files when it leaves | They are no longer in its own Drive (A50): an export of all its files, then deletion by an operator (soft delete keeps them restorable for 30 more days). The terms say Unio stores them | Before an office leaves; at the latest the paid rollout |

A completed plan is not proof of these features. Keep a release checklist with
links to test results, live sandbox evidence, migration reports and approval for
the exact build being promoted.

## 25. Verification of this planning/local-test change

Completed locally on 13 October 2026:

- Combined runner: **80 Python tests passed; eight Chromium browser tests passed**.
- After replacing fixed Python fixture ports with available ports, the 80 Python
  tests passed again. Temporary servers were stopped; manual datasets preserved.
- Gunicorn configuration check and startup/project-page smoke check passed using
  fictional Drive data. No real Google request was required for these checks.
- Browser checks exposed and verified a small CSS correction for custom office
  logos overflowing the header at 320px. Existing fictional logo data was
  sufficient; default dataset generation did not need to change for that fix.
- GitHub `main` remained at `8a21b5b` at the end of this work; no incoming change
  or merge conflict was detected. Work remains uncommitted for review.

Verification used the existing Python **3.11.6** environment and Node **21.5.0**
with pinned Playwright **1.64.0**. The repository's production target is Python
**3.13**. That interpreter and a local container builder were not available in
this session, so a target-runtime/container production build was **not** performed.
There is no frontend bundle build in the current Flask application. Use the
production Python target and a supported Node LTS in the planned CI setup.

No real OAuth-write integration, live Google account-policy matrix, customer
email delivery, migration, deployment or infrastructure change was performed.
Those are named rollout gates, not results implied by the local test pass.
