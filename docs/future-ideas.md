# Future ideas

A running list of possibilities to explore, started 15 October 2026. Add ideas
here as they come up; they do not need a full specification or a delivery date.
This is not committed scope or a second implementation plan. When an idea is
selected for implementation, record the decision in the
[implementation plan](multi-tenant-implementation-plan.md) and any changed
decision in the [decision changelog](decision-changelog.md).

## Project-page templates and branding

- Let each office choose from different project-page templates and select a
  colour scheme that matches its branding.
- Basic branding is already in the implementation plan; this idea extends it
  with more layouts and customization choices.
- More advanced customization might be a premium feature. Which options belong
  in the base product versus a paid tier remains open.

## Multiple users and more granular permissions

- Support teams working within one office, with different responsibilities and
  access levels. The current plan already includes basic owner/member roles;
  this extends that model rather than postponing basic multi-user support.
- Contractors might only access assigned projects or upload into specific
  stages, without access to all project files.
- Financial documents, such as invoices and monetary proposals, may need
  restricted access even within the same office.
- Explore how restricted content appears: show a locked item or an indication
  that content is unavailable, versus hide it entirely. Decide what information
  can be shown without revealing confidential document names or details.
- Portal restrictions and permissions in the office's own Google Drive need to
  be considered together; hiding something in the portal does not remove direct
  Drive access.

## Organizing projects across a team

- Make it easier to find and organize projects when several architects work in
  the same office.
- Possibilities include tabs per architect, filters by responsible professional,
  and saved searches or default views such as "my projects".
- Keep organization separate from authorization: a default view can help someone
  focus on their work without necessarily restricting access to other projects.
- Built 28 Oct 2026 (PR for review): the painel's "Responsável" chips. Each
  person named in a project's "Responsável" detail gets a chip (the same name
  however it's written: titles, accents, case). "Meus projetos" appears when the
  signed-in person's name is among them. The choice stays in the address, like
  the type. It filters only: everyone still sees every project.
- Built 28 Oct 2026 in the same PR, behind a feature switched on per office
  (A40): project members (A41). "Responsável" becomes the office's staff ticked
  in the Projeto dialog, and the chips filter by account.
- Still open: remembering a default view per person; whether to switch project
  members on for every office (then the typed detail goes).

## Usage metrics

- Record how offices use the features (for example uploads: how many, how
  large, from which screen) to see what people rely on and where limits such
  as the 100 MB upload cap (A31) should move.
- Raised by Fabio, 16 Oct 2026, while deciding uploads. Choose what to record,
  and keep clients' personal data out of it, before building.

## Searchable project themes and tags

- Let staff add `#tags` or keywords to a project's description so projects
  with related themes can be grouped, searched and filtered across the painel.
- Suggest existing terms while editing to avoid several spellings for the same
  theme (for example, natural materials or integrated spaces).
- Explore inline hashtags versus a separate keyword field. Keep the project
  description readable while making the themes reusable for search and filters.

## WhatsApp updates

- Add project-update notifications through WhatsApp alongside email.
- **Interest: potentially soon**, rather than a distant enhancement; timing is
  still undecided.
- Explore recipient preferences, batching, delivery costs and the provider's
  consent/template requirements before choosing an implementation.
- Research done 28 Oct 2026: [whatsapp-updates.md](whatsapp-updates.md)
  (costs, provider, whose number, consent, effort).
- **Agreed 2 Nov 2026 as A47** and built behind the `whatsapp_updates` feature
  (A40). Still open here: offices' own numbers, and the file bot below.
- Decide whether recipients choose one channel or can receive both, and how to
  avoid unwanted duplicate notifications.
- A **file bot** on the same number: staff forward files they received in other
  WhatsApp chats to Unio, pick the project and stage, and the files land in the
  office's Drive. Raised by Fabio, 1 Nov 2026; how it would work and its cost
  are in [whatsapp-updates.md](whatsapp-updates.md#the-file-bot).


## What an office's own address shows at its root

- Today `/` shows Unio's public landing page on every address, an office's own
  domain included (`alineaarquitetos.com/`), because the page needs no office.
- On an office's address, `/` could instead belong to the office: options, from
  simplest, are a redirect to the office's own website (a new "site do
  escritório" setting), a redirect to the painel sign-in, or a simple page with
  the office's name and logo (later perhaps its public projects).
- `myunio.app` itself keeps the Unio landing page. Raised by Fabio, 17 Oct 2026;
  not urgent.
- Built 31 Oct 2026 (PR for review), behind the `portfolio` feature, and every
  office's since 11 Nov 2026: a published portfolio at `/` (A45). The same day,
  the simple page: until the portfolio is published, the address shows a card of
  the office (logo or name, contacts, networks, the staff's way in). The
  redirects above were set aside: most offices come for the portfolio because
  they have no site, and clients can't use the painel's sign-in.
- Since 5 Nov 2026 the images are the page: a grid of covers, a work opening
  over it as its photos large, the words after them (A45).
- Material made for the social networks: a "Mosaico" format since 4 Nov 2026 (A45).
  Still open: a caption per image; posts as entries of their own, with a date and a
  link to the original (dropped for now: offices only make the media for their
  posts, not the text); bringing posts in from Instagram. The last needs the
  Instagram Graph API through Facebook Login, a professional account linked to a
  Facebook page and Meta's app review, or reading the office's "download your
  information" export from Meta. Embedding posts would contradict keeping the
  media in the office's storage (A45). Too much for now (Fabio, 4 Nov 2026).


## Account settings in the phone menu

- The painel's ☰ drawer on phones (greeting, Modo escuro, Sair) is the natural
  home for a staff member's own account: change password, change email, maybe
  notification preferences. Fabio, 18 Oct 2026: "later".
- Built 28 Oct 2026 (PR for review): "Minha conta" (`/painel/conta`), from the
  account menu and the phone drawer.
  - Your name.
  - Your password: the current one first; it ends every other sign-in and keeps
    this device.
  - Your email: with the current password, the new address must be confirmed
    with a code before the account works again, and the old address is told.
  - Five wrong current passwords in 15 minutes, then a wait.
- Still open: notification preferences.


## A file's link that survives renames

- "Enviar" on a file shares the page at that file by its stage, subfolder and
  name (`/casa-jardim?etapa=3&pasta=Renders&arquivo=Fachada.jpg`), since pages
  read Drive live and keep no file rows (A10); a renamed or moved file's link
  opens the page as usual, and where Drive holds two of the same name in one
  place, the link opens the first. With versions (A25) the page names a document
  by its clean name ("Planta.pdf" for `Planta v3.pdf`), so such a link opens the
  current version. Fabio, 18 Oct 2026:
  "we can wait for A25".
- On Unio's bucket (A50, 14 Dec 2026) every file has a lasting ID in the `files` table, so
  such a link can name the file itself and survive renames and moves.

## Sharing files with a supplier by link

Agreed 25 Oct 2026 and moved to the plan: A37 and section 15. Still open: a
link that takes in a stage's future files.

## Moving projects to another cloud account

- Switching an office's Drive account starts it fresh in the new account (the
  old account's files stay where they are; see the plan's section 9). A tool
  could later carry projects across: copy each project's files into the new
  account's folders, through the site, so the new grant can reach them. Fabio,
  18 Oct 2026: "We could also plan a migration tool for later".
- Wider (Fabio, 25 Oct 2026): move between any two storage accounts the portal
  supports, not only two Google Drive accounts, e.g. Google Drive to Dropbox,
  carrying the files along. That needs the other providers first (today the
  storage layer has Google Drive and local folders), and both accounts
  connected at once while the copy runs. Things to work out: large offices
  (a background job with progress), hidden files and versions keeping their
  meaning, and what clients see while it runs.

## Back up to Google Drive

- A paid add-on: copy an office's files from Unio's storage (Google Cloud Storage, A50) into a
  folder of its Google Drive, one way, so it keeps its own copy. Fabio, 9 and 14
  Dec 2026: the move to Unio's bucket uses such a copy only for a few days after each
  switch, as the way back; as a feature for offices it comes later.
- The first days' job copies only new files and versions. A feature would also
  mirror renames, hides, moves and archives, which Google allows the app only on
  files it created, so it may need its own folder that the app made.

## Signup links for new offices

- Built (25 Oct 2026, A36): after `make tenant` creates the office and its
  address, `make owner-link TENANT=…` prints a one-time owner signup link,
  valid for 7 days by default. The operator need not know the person's name or
  email. The recipient chooses their name, email and password and confirms the
  email with the existing 6-digit code before the account works. Fabio chose
  links we generate, not an open signup page.
- Since built: the operator dashboard (A38) creates the office with its owner
  link in one step, and new owners get "Primeiros passos" in the painel.
- Still proposed: a signup page that also asks the office name clients see and a
  contact email (prefilled with theirs).
- Why this shape: the app never needs permission to create offices or
  addresses (the registry stays read-only for it, as today); it already edits
  the office profile. Trade-off: the office cannot pick its own address; we
  agree it before running the command.
- Existing pieces: `make tenant` (`backend/commands/tenants.py`),
  `make owner-link` and `make staff ROLE=owner` (`backend/commands/staff.py`),
  `SettingsOfficePage.tsx`, `SettingsDrivePage.tsx`, `SettingsTeamPage.tsx`.
- Proposed 28 Oct 2026 (A38, PR for review): a one-time link with which the
  person creates their own office (name and address) and then their owner
  account (`/criar-escritorio`); the base for a public signup page.

## Guided tours and an example project

- Agreed and designed: see the plan, section 16, "Onboarding help". Kept here
  as a reminder that Fabio's partners may still weigh in.

- Agreed to try (Fabio, 18 Oct 2026; may be rediscussed with his partners): an
  example project that is static (fictional data in the browser, nothing in
  the office's Drive, nothing saved), offered in Primeiros passos, with a tour
  that shows where things appear (files, description, details…) every time it
  opens, skippable. The first real project page has its own tour, focused on
  setting the project up, once per account (built: Driver.js,
  `users.tour_seen_at`, the account menu replays it).

## Sign in with Apple

- Raised by Fabio, 26 Oct 2026, after Google sign-in was planned (A38, section
  21). Not now: Google works on Apple devices, and Apple requires its sign-in
  only in App Store apps that offer other social logins.
- About 1-2 days on top of Google's hand-off between domains, plus:
  - a paid Apple Developer account, a Services ID, domain verification and a
    signing key whose client secret must be renewed at least every 6 months;
  - "Hide My Email": Apple may give a relay address that matches no invited
    account, so an account would have to be linked to its Apple ID on first use
    (a schema change and screens), and our sending domains registered with
    Apple for mail to reach relay addresses;
  - Apple returns by form POST (cookies behave differently on that hop) and
    gives the name only the first time.


## Other professions

- Raised by Fabio, 30 Oct 2026: offer the product to other kinds of offices,
  each with a very different interface. Examples: nutritionists who upload a
  plan every week while the patient uploads measurements and photos; designers
  with projects that never finish; engineers leading projects.
- The profession belongs to the office (a `vertical` on `Tenant`, chosen when
  the office is created), not to each login: everyone in an office does the same
  work, and a login already belongs to one office. It sets which modules are on
  by default, like the features switched on per office (A40).
- One app with a shared core, not a copy per profession. Shared: office, users,
  roles, the client portal at `/{slug}`, files, events, notifications, share
  links and proposals. Per profession: project types, stages and details (already
  stored as data; each would be tied to a profession), the home page, the menu
  and the wording ("Paciente", "Acompanhamento", "Obra"). Code keeps saying
  "project", as it says "tenant" for "escritório".
- What the current model lacks:
  - A client as a record of its own (today `Project.client_name`, one password
    per project): a patient returns over years, has several projects and needs a
    login of their own to upload. `Project.client_id` would replace
    `client_name`. Useful for architects too (one client, several projects), and
    the base for the rest.
  - Clients sending things: measurements (client, metric, value, unit, when,
    entered by client or staff; the metrics defined per profession) and their
    own uploads, kept apart in the project's folder.
  - Deliverables published over and over: a weekly plan is a series of versions,
    not a stage. A generalisation of the proposal's versions.
  - Projects that never end: a `lifecycle` on the project, `staged` (today) or
    `ongoing` (a timeline of deliveries and requests, no stages, no completion).
  - Engineers mostly need what exists (stages, members A41, meetings) plus tasks
    or milestones with someone responsible.
- Health data (measurements, body photos) is sensitive personal data under the
  LGPD: explicit consent, a record of who opened it, deletion on request, and
  probably a store other than the office's own Google Drive. To be decided
  before building nutrition.
- Research done 30 Oct 2026: [other-professions-research.md](other-professions-research.md).
  It revises the order above. Unio fits professions that work in projects with
  stages and an end: interior designers (38k firms, no Brazilian studio tool
  found), landscape offices led by architects and offices designing structures
  and building systems (no client-facing tool found; architects already hire
  them). Event planners and consulting law firms fit partly. Accountants,
  photographers, nutritionists, trainers and psychologists do not: ongoing work,
  cheap specialist tools (R$ 0-140/month) and, for health, LGPD sensitive data.
- Suggested order after the research: `vertical` with built-in types per
  profession; `Client` with login as an option next to the project password;
  client uploads and approval of each file version (R0/R1, "emitido para
  aprovação"); then for engineers ART/RRT records, a pending-issues list and
  guest collaborators inside the architect's project (a way to reach them).
  `lifecycle` and measurements come last, if at all; tasks are replaced by the
  pending-issues list. Validate with 3-5 interior and 2-3 engineering offices
  first (questions in the research).
